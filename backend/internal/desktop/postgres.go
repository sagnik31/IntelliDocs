package desktop

import (
	"context"
	"errors"
	"fmt"
	"net/url"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

// DatabaseName is the application's database in the bundled cluster.
const DatabaseName = "intellidocs"

// Postgres is the bundled PostgreSQL cluster in the data folder. It only
// listens on 127.0.0.1, on its own port, with scram-sha-256 passwords, so
// it never meets a PostgreSQL already on the machine.
type Postgres struct {
	L        Layout
	Port     int
	Password string // the postgres superuser's
	Run      Runner
	Env      []string // the clean child environment
}

func (p *Postgres) logWriter() (*os.File, error) { return openLog(p.L.Log("postgres-tools.log")) }

func (p *Postgres) tool(ctx context.Context, name string, args ...string) error {
	logf, err := p.logWriter()
	if err != nil {
		return err
	}
	defer logf.Close()
	fmt.Fprintf(logf, "\n[%s] %s %s\n", time.Now().Format(time.RFC3339), name, strings.Join(redactArgs(args), " "))
	return p.Run.Run(ctx, Cmd{Path: p.L.pgTool(name), Args: args, Env: p.Env, Log: logf, Dir: p.L.DataDir})
}

// redactArgs hides the value after a password flag in what is logged.
func redactArgs(args []string) []string {
	out := append([]string(nil), args...)
	for i, a := range out {
		if strings.HasPrefix(a, "--pwfile=") {
			out[i] = "--pwfile=<file>"
		}
	}
	return out
}

// Initialized reports whether the cluster exists.
func (p *Postgres) Initialized() bool {
	return fileExists(filepath.Join(p.L.PGData(), "PG_VERSION"))
}

// Init creates the cluster: UTF-8 with the built-in C.UTF-8 locale (the
// same on every Windows language), scram-sha-256 for every connection, the
// superuser's password from a file that is deleted straight after.
func (p *Postgres) Init(ctx context.Context) error {
	pw := filepath.Join(p.L.DataDir, ".pwfile")
	if err := os.WriteFile(pw, []byte(p.Password+"\n"), 0o600); err != nil {
		return Failure(FixDataFolder, err)
	}
	defer os.Remove(pw)
	err := p.tool(ctx, "initdb", "-D", p.L.PGData(), "-U", "postgres", "--pwfile="+pw,
		"--auth=scram-sha-256", "--encoding=UTF8", "--locale-provider=builtin", "--builtin-locale=C.UTF-8",
		"--locale=C", "--no-instructions")
	if err != nil {
		// A half-made cluster would make the next start think it exists.
		_ = os.RemoveAll(p.L.PGData())
		return Failure(FixDatabase, fmt.Errorf("initdb: %w", err))
	}
	return nil
}

// configure writes the settings the launcher owns into intellidocs.conf, which
// postgresql.conf includes: the loopback address and this run's port. Errors
// are logged tersely because postgres.log is kept: a unique violation's DETAIL
// line prints the key it collided on, which for patients is an MRN. Statement
// text is parameterised, so the statement logged with an error holds no values.
// See docs/adr/0008-patient-data-protection.md.
func (p *Postgres) configure() error {
	conf := filepath.Join(p.L.PGData(), "postgresql.conf")
	data, err := os.ReadFile(conf)
	if err != nil {
		return Failure(FixDatabase, err)
	}
	const include = "include_if_exists = 'intellidocs.conf'"
	if !strings.Contains(string(data), include) {
		data = append(data, []byte("\n# IntelliDocs's own settings, rewritten on every start.\n"+include+"\n")...)
		if err := os.WriteFile(conf, data, 0o600); err != nil {
			return Failure(FixDatabase, err)
		}
	}
	own := fmt.Sprintf("listen_addresses = '127.0.0.1'\nport = %d\nmax_connections = 40\npassword_encryption = 'scram-sha-256'\nlog_error_verbosity = terse\n", p.Port)
	return os.WriteFile(filepath.Join(p.L.PGData(), "intellidocs.conf"), []byte(own), 0o600)
}

// Start starts the cluster and waits until it accepts connections, then
// puts the postmaster in the launcher's job.
func (p *Postgres) Start(ctx context.Context) error {
	if err := p.configure(); err != nil {
		return err
	}
	if err := p.tool(ctx, "pg_ctl", "start", "-D", p.L.PGData(), "-l", p.L.Log("postgres.log"), "-w", "-t", "120"); err != nil {
		return Failure(FixDatabase, fmt.Errorf("pg_ctl start: %w", err))
	}
	if pid, err := postmasterPID(p.L.PGData()); err == nil {
		_ = p.Run.Adopt(pid)
	}
	return nil
}

// Stop shuts the cluster down: fast mode ends sessions and checkpoints.
func (p *Postgres) Stop(ctx context.Context) error {
	if !fileExists(filepath.Join(p.L.PGData(), "postmaster.pid")) {
		return nil
	}
	return p.tool(ctx, "pg_ctl", "stop", "-D", p.L.PGData(), "-m", "fast", "-w", "-t", "60")
}

func postmasterPID(pgdata string) (int, error) {
	data, err := os.ReadFile(filepath.Join(pgdata, "postmaster.pid"))
	if err != nil {
		return 0, err
	}
	first, _, _ := strings.Cut(string(data), "\n")
	return strconv.Atoi(strings.TrimSpace(first))
}

// URL is a connection to database as user.
func (p *Postgres) URL(user, password, database string) string {
	u := url.URL{Scheme: "postgres", User: url.UserPassword(user, password),
		Host: fmt.Sprintf("127.0.0.1:%d", p.Port), Path: "/" + database, RawQuery: "sslmode=disable"}
	return u.String()
}

func (p *Postgres) SuperURL(database string) string {
	return p.URL("postgres", p.Password, database)
}

// EnsureDatabase creates intellidocs when it doesn't exist; created reports it.
func (p *Postgres) EnsureDatabase(ctx context.Context) (created bool, err error) {
	conn, err := pgx.Connect(ctx, p.SuperURL("postgres"))
	if err != nil {
		return false, Failure(FixDatabase, err)
	}
	defer conn.Close(context.Background())
	var exists bool
	if err := conn.QueryRow(ctx, `SELECT EXISTS (SELECT 1 FROM pg_database WHERE datname = $1)`, DatabaseName).Scan(&exists); err != nil {
		return false, Failure(FixDatabase, err)
	}
	if exists {
		return false, nil
	}
	if _, err := conn.Exec(ctx, `CREATE DATABASE `+DatabaseName+` ENCODING 'UTF8' TEMPLATE template0`); err != nil {
		return false, Failure(FixDatabase, err)
	}
	return true, nil
}

// Backup writes a pg_dump of intellidocs (custom format) to the backups folder
// as <date>-v<version>.dump and keeps the newest keep of them.
func (p *Postgres) Backup(ctx context.Context, version string, now time.Time, keep int) (string, error) {
	if version == "" {
		version = "unknown"
	}
	name := fmt.Sprintf("%s-v%s.dump", now.Format("2006-01-02-150405"), sanitize(strings.TrimPrefix(version, "v")))
	out := filepath.Join(p.L.Backups(), name)
	if err := p.Dump(ctx, out); err != nil {
		return "", Failure(FixMigrationFailed, fmt.Errorf("backup before upgrading: %w", err))
	}
	return out, PruneBackups(p.L.Backups(), keep)
}

// superTool runs a PostgreSQL client program as the superuser against the
// cluster, the password in its environment rather than its arguments.
func (p *Postgres) superTool(ctx context.Context, name string, args ...string) error {
	env := append(append([]string{}, p.Env...), "PGPASSWORD="+p.Password)
	logf, err := p.logWriter()
	if err != nil {
		return err
	}
	defer logf.Close()
	fmt.Fprintf(logf, "\n[%s] %s %s\n", time.Now().Format(time.RFC3339), name, strings.Join(args, " "))
	return p.Run.Run(ctx, Cmd{Path: p.L.pgTool(name), Env: env, Log: logf, Dir: p.L.DataDir,
		Args: append([]string{"-h", "127.0.0.1", "-p", strconv.Itoa(p.Port), "-U", "postgres"}, args...)})
}

// Dump writes a pg_dump of intellidocs (custom format) to out; nothing is left
// at out when it fails.
func (p *Postgres) Dump(ctx context.Context, out string) error {
	if err := p.superTool(ctx, "pg_dump", "-Fc", "-f", out, DatabaseName); err != nil {
		_ = os.Remove(out)
		return fmt.Errorf("pg_dump: %w", err)
	}
	return nil
}

// CheckDump reads a custom-format dump's table of contents through, without
// a connection: a truncated or corrupt file fails here, before a restore
// empties the database.
func (p *Postgres) CheckDump(ctx context.Context, dump string) error {
	if err := p.tool(ctx, "pg_restore", "--list", "-f", os.DevNull, dump); err != nil {
		return fmt.Errorf("pg_restore --list: %w", err)
	}
	return nil
}

// RestoreDump loads a custom-format dump into the (empty) intellidocs in one
// transaction: all of it, or nothing.
func (p *Postgres) RestoreDump(ctx context.Context, dump string) error {
	if err := p.superTool(ctx, "pg_restore", "--exit-on-error", "--single-transaction", "-d", DatabaseName, dump); err != nil {
		return fmt.Errorf("pg_restore: %w", err)
	}
	return nil
}

func sanitize(s string) string {
	return strings.Map(func(r rune) rune {
		if r >= 'a' && r <= 'z' || r >= 'A' && r <= 'Z' || r >= '0' && r <= '9' || r == '.' || r == '-' || r == '_' {
			return r
		}
		return '_'
	}, s)
}

// PruneBackups keeps the newest keep .dump files in dir (by name, which
// starts with the date) and deletes the rest.
func PruneBackups(dir string, keep int) error {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return err
	}
	var dumps []string
	for _, e := range entries {
		if !e.IsDir() && strings.HasSuffix(e.Name(), ".dump") {
			dumps = append(dumps, e.Name())
		}
	}
	sort.Strings(dumps)
	var errs []error
	for len(dumps) > keep {
		if err := os.Remove(filepath.Join(dir, dumps[0])); err != nil {
			errs = append(errs, err)
		}
		dumps = dumps[1:]
	}
	return errors.Join(errs...)
}
