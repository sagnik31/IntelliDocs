package db

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
)

// Session maps to the `sessions` table. TokenHash is the SHA-256 of the
// cookie value; the value itself is never stored.
type Session struct {
	TokenHash  []byte
	ID         string // set by the database; names the session to its owner
	UserID     string
	CreatedAt  time.Time
	LastSeenAt time.Time
	ExpiresAt  time.Time
	IP         string
	UserAgent  string
}

// SessionWithUser is a session and the account it belongs to.
type SessionWithUser struct {
	Session
	User User
}

// insertSession inserts a session, in RecordLogin's transaction.
func insertSession(ctx context.Context, tx pgx.Tx, sess Session) error {
	_, err := tx.Exec(ctx, `
INSERT INTO sessions (token_hash, user_id, created_at, last_seen_at, expires_at, ip, user_agent)
VALUES ($1, $2, $3, $4, $5, $6, $7)`,
		sess.TokenHash, sess.UserID, sess.CreatedAt, sess.LastSeenAt, sess.ExpiresAt, sess.IP, sess.UserAgent)
	return err
}

// GetSession returns the session with that token hash and its account, or
// nil. It does not check expiry; the caller does, against its own clock.
func (s *Store) GetSession(ctx context.Context, tokenHash []byte) (*SessionWithUser, error) {
	const q = `
SELECT s.token_hash, s.id, s.user_id, s.created_at, s.last_seen_at, s.expires_at,
       COALESCE(s.ip, ''), COALESCE(s.user_agent, ''), ` + userColumns + `
FROM sessions s
JOIN staff_users u ON u.id = s.user_id
JOIN organizations o ON o.id = u.org_id
WHERE s.token_hash = $1;
`
	var r SessionWithUser
	u := &r.User
	err := s.pool.QueryRow(ctx, q, tokenHash).Scan(
		&r.TokenHash, &r.ID, &r.UserID, &r.CreatedAt, &r.LastSeenAt, &r.ExpiresAt, &r.IP, &r.UserAgent,
		&u.ID, &u.OrgID, &u.OrgName, &u.Email, &u.FullName, &u.RegistrationNo, &u.Roles,
		&u.Status, &u.PasswordHash, &u.FailedLogins, &u.LockedUntil, &u.CreatedAt, &u.LastLoginAt)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return &r, nil
}

// TouchSession records activity on a session.
func (s *Store) TouchSession(ctx context.Context, tokenHash []byte, now time.Time) error {
	_, err := s.pool.Exec(ctx, `UPDATE sessions SET last_seen_at = $2 WHERE token_hash = $1`, tokenHash, now)
	return err
}

// DeleteSession removes one session (logout, or an expired session) and
// writes ev in the same transaction (nil for an expired session).
//
// The event's actor is the session's account, since a logout can come
// without a usable session; nothing is written when there was no session.
func (s *Store) DeleteSession(ctx context.Context, tokenHash []byte, ev *AuditEvent) error {
	return pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		var userID, orgID string
		err := tx.QueryRow(ctx, `
DELETE FROM sessions s USING staff_users u
WHERE s.token_hash = $1 AND u.id = s.user_id
RETURNING u.id::text, u.org_id::text`, tokenHash).Scan(&userID, &orgID)
		if errors.Is(err, pgx.ErrNoRows) || (err == nil && ev == nil) {
			return nil
		}
		if err != nil {
			return err
		}
		ev.ActorID, ev.OrgID = &userID, &orgID
		return writeAudit(ctx, tx, ev)
	})
}

// DeleteUserSessions removes every session of the account except the one
// whose hash is keep (nil keeps none), and writes ev in the same
// transaction.
func (s *Store) DeleteUserSessions(ctx context.Context, userID string, keep []byte, ev *AuditEvent) error {
	return pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		if err := deleteOtherSessions(ctx, tx, userID, keep); err != nil {
			return err
		}
		return writeAudit(ctx, tx, ev)
	})
}

// deleteOtherSessions removes the account's sessions except the one whose
// hash is keep (nil keeps none).
func deleteOtherSessions(ctx context.Context, tx pgx.Tx, userID string, keep []byte) error {
	_, err := tx.Exec(ctx,
		`DELETE FROM sessions WHERE user_id = $1 AND ($2::bytea IS NULL OR token_hash <> $2)`, userID, keep)
	return err
}

// ListUserSessions returns the account's sessions, most recently used
// first. Expired ones may be among them until the next purge.
func (s *Store) ListUserSessions(ctx context.Context, userID string) ([]Session, error) {
	rows, err := s.pool.Query(ctx, `
SELECT token_hash, id, user_id, created_at, last_seen_at, expires_at, COALESCE(ip, ''), COALESCE(user_agent, '')
FROM sessions WHERE user_id = $1
ORDER BY last_seen_at DESC, created_at DESC`, userID)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(r pgx.CollectableRow) (Session, error) {
		var x Session
		err := r.Scan(&x.TokenHash, &x.ID, &x.UserID, &x.CreatedAt, &x.LastSeenAt, &x.ExpiresAt, &x.IP, &x.UserAgent)
		return x, err
	})
}

// DeleteUserSession removes one session by id, if it belongs to the
// account, and reports whether it did; ev is written in the same
// transaction when it did. A malformed id removes nothing.
func (s *Store) DeleteUserSession(ctx context.Context, userID, sessionID string, ev *AuditEvent) (bool, error) {
	var deleted bool
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		tag, err := tx.Exec(ctx,
			`DELETE FROM sessions WHERE user_id = $1 AND id::text = $2`, userID, sessionID)
		if err != nil {
			return err
		}
		if deleted = tag.RowsAffected() > 0; !deleted {
			return nil
		}
		return writeAudit(ctx, tx, ev)
	})
	if err != nil {
		return false, err
	}
	return deleted, nil
}

// DeleteExpiredSessions removes sessions past their absolute expiry or
// idle for longer than idle, and returns how many it removed.
func (s *Store) DeleteExpiredSessions(ctx context.Context, now time.Time, idle time.Duration) (int64, error) {
	tag, err := s.pool.Exec(ctx,
		`DELETE FROM sessions WHERE expires_at <= $1 OR last_seen_at <= $2`, now, now.Add(-idle))
	if err != nil {
		return 0, err
	}
	return tag.RowsAffected(), nil
}

// Purposes of a one-time token.
const (
	PurposeSetup = "setup" // first password, for an invited account
	PurposeReset = "reset" // a new password, issued by an admin
)

// OneTimeToken maps to the `one_time_tokens` table.
type OneTimeToken struct {
	TokenHash []byte
	UserID    string
	Purpose   string
	CreatedAt time.Time
	ExpiresAt time.Time
	CreatedBy *string
}

// ErrAccountDisabled means the account is disabled, so it gets no link.
var ErrAccountDisabled = errors.New("the account is disabled")

// CreateOneTimeToken stores a setup or reset token for an account and
// removes the account's earlier unused ones, so only the newest link
// works: the account's row is locked first, so of two requests at once the
// second removes the first's link. ev is written in the same transaction.
// The status is read under that lock: a disable that commits first makes it
// ErrAccountDisabled, storing nothing, whatever the caller saw before.
func (s *Store) CreateOneTimeToken(ctx context.Context, t OneTimeToken, ev *AuditEvent) error {
	return pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		var status string
		if err := tx.QueryRow(ctx, `SELECT status FROM staff_users WHERE id = $1 FOR UPDATE`,
			t.UserID).Scan(&status); err != nil {
			return err
		}
		if status == StatusDisabled {
			return ErrAccountDisabled
		}
		if _, err := tx.Exec(ctx,
			`DELETE FROM one_time_tokens WHERE user_id = $1 AND used_at IS NULL`, t.UserID); err != nil {
			return err
		}
		if _, err := tx.Exec(ctx, `
INSERT INTO one_time_tokens (token_hash, user_id, purpose, created_at, expires_at, created_by)
VALUES ($1, $2, $3, $4, $5, $6)`, t.TokenHash, t.UserID, t.Purpose, t.CreatedAt, t.ExpiresAt, t.CreatedBy); err != nil {
			return err
		}
		return writeAudit(ctx, tx, ev)
	})
}

// GetUsableToken returns the account a token can set the password of: the
// token is unused and unexpired at now, and the account isn't disabled.
// It returns nil otherwise.
func (s *Store) GetUsableToken(ctx context.Context, tokenHash []byte, now time.Time) (*User, error) {
	return scanUser(s.pool.QueryRow(ctx, `
SELECT `+userColumns+`
FROM one_time_tokens t
JOIN staff_users u ON u.id = t.user_id
JOIN organizations o ON o.id = u.org_id
WHERE t.token_hash = $1 AND t.used_at IS NULL AND t.expires_at > $2 AND u.status <> 'disabled'`,
		tokenHash, now))
}

// ErrTokenUnusable means a setup or reset token is unknown, used, expired,
// or for a disabled account.
var ErrTokenUnusable = errors.New("this link is invalid or has expired")

// CompletePasswordSetup uses a setup or reset token: in one transaction it
// marks the token used, sets the password hash, activates an invited
// account, clears any lock and removes the account's sessions. ev is
// written in the same transaction, with the account as its actor.
func (s *Store) CompletePasswordSetup(ctx context.Context, tokenHash []byte, passwordHash string, now time.Time, ev *AuditEvent) (string, error) {
	var userID string
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		// The account before the token, the order every other method that
		// touches both takes them in, so they can't deadlock.
		if _, err := tx.Exec(ctx, `
SELECT 1 FROM staff_users u
WHERE u.id = (SELECT t.user_id FROM one_time_tokens t WHERE t.token_hash = $1)
FOR UPDATE`, tokenHash); err != nil {
			return err
		}
		err := tx.QueryRow(ctx, `
UPDATE one_time_tokens SET used_at = $2
WHERE token_hash = $1 AND used_at IS NULL AND expires_at > $2
RETURNING user_id`, tokenHash, now).Scan(&userID)
		if errors.Is(err, pgx.ErrNoRows) {
			return ErrTokenUnusable
		}
		if err != nil {
			return err
		}
		var orgID string
		err = tx.QueryRow(ctx, `
UPDATE staff_users SET
    password_hash = $2, password_changed_at = $3,
    status = CASE WHEN status = 'invited' THEN 'active' ELSE status END,
    failed_logins = 0, locked_until = NULL
WHERE id = $1 AND status <> 'disabled'
RETURNING org_id::text`, userID, passwordHash, now).Scan(&orgID)
		if errors.Is(err, pgx.ErrNoRows) {
			return ErrTokenUnusable
		}
		if err != nil {
			return err
		}
		if _, err = tx.Exec(ctx, `DELETE FROM sessions WHERE user_id = $1`, userID); err != nil {
			return err
		}
		if ev != nil {
			ev.ActorID, ev.OrgID = &userID, &orgID
		}
		return writeAudit(ctx, tx, ev.about(userID, ""))
	})
	if err != nil {
		return "", err
	}
	return userID, nil
}
