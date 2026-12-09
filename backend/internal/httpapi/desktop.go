package httpapi

import (
	"context"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"sync"
	"time"

	"backend/internal/auth"
	"backend/internal/db"
)

// Desktop mode (INTELLIDOCS_MODE=desktop) is the Windows build: one owner
// account on the user's own machine, signed in by the launcher instead of
// a password. See docs/adr/0014-desktop-release.md.
//
//   - The launcher asks for a launch token on POST
//     /internal/desktop/launch-token, with the internal token, and opens
//     the browser at /#launch=<token>. A fragment never reaches a server,
//     so the token is in no log.
//   - The page swaps it for the usual session on POST /auth/desktop-launch.
//     A token works once and only within launchTokenTTL; only its hash is
//     kept, in memory.
//   - Password login, setup and reset links and password changes are off:
//     nobody knows the owner's password, and there is no one to invite.
//
// Outside desktop mode both routes answer 404.
const (
	ModeDesktop = "desktop"

	launchTokenTTL = 60 * time.Second
	// maxLaunchTokens bounds the tokens waiting to be used; the oldest is
	// dropped past it. The launcher asks for one per browser it opens.
	maxLaunchTokens = 8
)

// desktopOffRoutes are refused in desktop mode, by method and path.
var desktopOffRoutes = map[string]bool{
	"POST /auth/login":      true,
	"POST /auth/setup/info": true,
	"POST /auth/setup":      true,
	"POST /auth/password":   true,
	"POST /admin/users":     true, // inviting someone issues a setup link
}

type launchTokens struct {
	mu     sync.Mutex
	issued map[[32]byte]time.Time // hash -> expiry
}

func newLaunchTokens() *launchTokens {
	return &launchTokens{issued: map[[32]byte]time.Time{}}
}

func (l *launchTokens) issue(now time.Time) (string, error) {
	token, _, err := auth.NewToken()
	if err != nil {
		return "", err
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	for h, exp := range l.issued {
		if !now.Before(exp) {
			delete(l.issued, h)
		}
	}
	for len(l.issued) >= maxLaunchTokens {
		var oldest [32]byte
		var at time.Time
		for h, exp := range l.issued {
			if at.IsZero() || exp.Before(at) {
				oldest, at = h, exp
			}
		}
		delete(l.issued, oldest)
	}
	l.issued[sha256.Sum256([]byte(token))] = now.Add(launchTokenTTL)
	return token, nil
}

// use reports whether token was issued and hasn't expired, and spends it
// either way.
func (l *launchTokens) use(token string, now time.Time) bool {
	if token == "" || len(token) > 256 {
		return false
	}
	h := sha256.Sum256([]byte(token))
	l.mu.Lock()
	defer l.mu.Unlock()
	exp, ok := l.issued[h]
	delete(l.issued, h)
	return ok && now.Before(exp)
}

func (s *Server) desktop() bool { return s.mode == ModeDesktop }

// withDesktopRoutes refuses the password and invitation routes in desktop
// mode.
func (s *Server) withDesktopRoutes(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if s.desktop() && (desktopOffRoutes[r.Method+" "+r.URL.Path] || isResetLinkRoute(r)) {
			http.Error(w, "not in the desktop app: it signs you in from the tray or the Start menu", http.StatusNotFound)
			return
		}
		next.ServeHTTP(w, r)
	})
}

func isResetLinkRoute(r *http.Request) bool {
	const prefix, suffix = "/admin/users/", "/reset-link"
	p := r.URL.Path
	return r.Method == http.MethodPost && len(p) > len(prefix)+len(suffix) &&
		p[:len(prefix)] == prefix && p[len(p)-len(suffix):] == suffix
}

// ----- GET /auth/mode -----

// handleMode tells the login page, before anyone is signed in, whether this
// is the desktop app, so it can say how to reopen it instead of asking for
// a password. It says nothing else.
func (s *Server) handleMode(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		w.WriteHeader(http.StatusMethodNotAllowed)
		return
	}
	mode := "standard"
	if s.desktop() {
		mode = ModeDesktop
	}
	writeJSON(w, http.StatusOK, map[string]string{"mode": mode})
}

// ----- POST /internal/desktop/launch-token -----

func (s *Server) handleLaunchToken(w http.ResponseWriter, r *http.Request) {
	if !s.desktop() {
		http.NotFound(w, r)
		return
	}
	if r.Method != http.MethodPost {
		w.WriteHeader(http.StatusMethodNotAllowed)
		return
	}
	if !s.internalCaller(w, r) {
		return
	}
	token, err := s.launch.issue(s.now())
	if err != nil {
		log.Printf("launch token error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"token": token, "expires_in": int(launchTokenTTL / time.Second)})
}

// ----- POST /auth/desktop-launch -----

type desktopLaunchRequest struct {
	Token string `json:"token"`
}

func (s *Server) handleDesktopLaunch(w http.ResponseWriter, r *http.Request) {
	if !s.desktop() {
		http.NotFound(w, r)
		return
	}
	if r.Method != http.MethodPost {
		w.WriteHeader(http.StatusMethodNotAllowed)
		return
	}
	var req desktopLaunchRequest
	if !decodeAuthBody(w, r, &req) {
		return
	}
	const expired = "this link has expired or was used already: open IntelliDocs again from the tray or the Start menu"
	now := s.now()
	if !s.launch.use(req.Token, now) {
		ev := with(s.auditEvent(r, actLoginFailed), map[string]any{"reason": "launch_token", "method": "desktop"})
		ev.Outcome = db.OutcomeFailure
		if s.recordAudit(w, r, ev) {
			http.Error(w, expired, http.StatusUnauthorized)
		}
		return
	}
	ctx := r.Context()
	user, err := s.db.GetUserByEmail(ctx, s.desktopOwner)
	if err != nil {
		log.Printf("GetUserByEmail error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	if user == nil || user.Status != db.StatusActive || user.PasswordHash == nil {
		// The launcher creates the owner before it starts the API.
		log.Print("desktop launch: the owner account is missing or not active")
		http.Error(w, "the owner account is missing; restart IntelliDocs", http.StatusConflict)
		return
	}
	sess, token, err := s.newSession(r, user.ID)
	if err != nil {
		log.Printf("newSession error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	ev := with(on(s.auditEvent(r, actLoginSucceeded), targetStaff, user.ID), map[string]any{"method": "desktop"})
	ev.ActorID, ev.OrgID = &user.ID, &user.OrgID
	// The stored hash is the one just read, so a login can't land after
	// the account changed, as with a password login.
	login := db.Login{UserID: user.ID, VerifiedHash: *user.PasswordHash, Session: sess, At: now}
	if err := s.db.RecordLogin(ctx, login, ev); err != nil {
		if errors.Is(err, db.ErrCredentialsChanged) {
			http.Error(w, expired, http.StatusUnauthorized)
			return
		}
		log.Printf("RecordLogin error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	s.setSessionCookie(w, token)
	writeJSON(w, http.StatusOK, s.withDomains(r, meFromUser(user)))
}

// ----- GET /models -----

// handleModels says which builds of the two models Ollama has, and whether
// each is the build the evals measured, for the About page. It holds no
// patient data, so it needs a session and no permission.
func (s *Server) handleModels(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		w.WriteHeader(http.StatusMethodNotAllowed)
		return
	}
	var out json.RawMessage
	if err := s.getInsights(r.Context(), "/internal/models", &out); err != nil {
		log.Printf("models: %v", err)
		http.Error(w, "the AI service is not answering", http.StatusBadGateway)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	_, _ = w.Write(out)
}

// errInsightsNotFound is an internal AI service route's 404.
var errInsightsNotFound = errors.New("insights service: not found")

// getInsights GETs an internal AI service route and decodes its JSON.
func (s *Server) getInsights(ctx context.Context, path string, out any) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, s.insightsURL+path, nil)
	if err != nil {
		return err
	}
	req.Header.Set("X-Internal-Token", s.internalToken)
	resp, err := s.doInsights(s.httpClient, req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode == http.StatusNotFound {
		return errInsightsNotFound
	}
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("insights service returned %s", resp.Status)
	}
	raw, err := io.ReadAll(io.LimitReader(resp.Body, 1<<20))
	if err != nil {
		return err
	}
	return json.Unmarshal(raw, out)
}

// internalCaller checks the internal token of a launcher's request, and
// answers 401 when it is wrong.
func (s *Server) internalCaller(w http.ResponseWriter, r *http.Request) bool {
	got := r.Header.Get("X-Internal-Token")
	if s.internalToken == "" || subtle.ConstantTimeCompare([]byte(got), []byte(s.internalToken)) != 1 {
		http.Error(w, "invalid internal token", http.StatusUnauthorized)
		return false
	}
	return true
}

// ----- GET /internal/desktop/document-events?since= -----

// handleDocumentEvents answers the launcher's notifications: the owner's
// organisation's documents whose processing ended after since (RFC 3339),
// as ids and statuses only, and the time to ask from next. Without since
// it lists none and gives only that time. It is not audited: it reads no
// patient data, and a notification names no patient and no document. See
// docs/adr/0014-desktop-release.md (a notification when a document is
// done).
func (s *Server) handleDocumentEvents(w http.ResponseWriter, r *http.Request) {
	if !s.desktop() {
		http.NotFound(w, r)
		return
	}
	if r.Method != http.MethodGet {
		w.WriteHeader(http.StatusMethodNotAllowed)
		return
	}
	if !s.internalCaller(w, r) {
		return
	}
	since := time.Time{}
	if v := r.URL.Query().Get("since"); v != "" {
		t, err := time.Parse(time.RFC3339Nano, v)
		if err != nil {
			http.Error(w, "since must be an RFC 3339 time", http.StatusBadRequest)
			return
		}
		since = t
	}
	ctx := r.Context()
	owner, err := s.db.GetUserByEmail(ctx, s.desktopOwner)
	if err != nil {
		log.Printf("GetUserByEmail error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	if owner == nil {
		http.Error(w, "no owner account", http.StatusServiceUnavailable)
		return
	}
	events, now, err := s.db.DocumentEvents(ctx, owner.OrgID, since)
	if err != nil {
		log.Printf("DocumentEvents error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	if since.IsZero() {
		events = []db.DocumentEvent{}
	}
	writeJSON(w, http.StatusOK, map[string]any{"events": events, "now": now})
}
