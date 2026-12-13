package httpapi

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"mime/multipart"
	"net/http"
	"net/netip"
	"os"
	"path/filepath"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"

	"backend/internal/auth"
	"backend/internal/authz"
	"backend/internal/db"
	"backend/internal/trace"

	"github.com/jackc/pgx/v5/pgtype"
)

// Store is the data access the handlers use. *db.Store implements it; tests
// use an in-memory fake.
type Store interface {
	// Accounts and sessions
	GetUserByEmail(ctx context.Context, email string) (*db.User, error)
	GetUserByID(ctx context.Context, id string) (*db.User, error)
	GetOrgUser(ctx context.Context, orgID, id string) (*db.User, error)
	RecordLoginFailure(ctx context.Context, userID, checkedHash string, maxFailures int, lockUntil time.Time, ev *db.AuditEvent) (*time.Time, error)
	RecordLogin(ctx context.Context, l db.Login, ev *db.AuditEvent) error
	ChangePassword(ctx context.Context, userID, verifiedHash, newHash string, keep []byte, now time.Time, ev *db.AuditEvent) error
	GetSession(ctx context.Context, tokenHash []byte) (*db.SessionWithUser, error)
	TouchSession(ctx context.Context, tokenHash []byte, now time.Time) error
	DeleteSession(ctx context.Context, tokenHash []byte, ev *db.AuditEvent) error
	DeleteUserSessions(ctx context.Context, userID string, keep []byte, ev *db.AuditEvent) error
	DeleteExpiredSessions(ctx context.Context, now time.Time, idle time.Duration) (int64, error)
	ListUserSessions(ctx context.Context, userID string) ([]db.Session, error)
	DeleteUserSession(ctx context.Context, userID, sessionID string, ev *db.AuditEvent) (bool, error)
	GetUsableToken(ctx context.Context, tokenHash []byte, now time.Time) (*db.User, error)
	CompletePasswordSetup(ctx context.Context, tokenHash []byte, passwordHash string, now time.Time, ev *db.AuditEvent) (string, error)
	CreateOneTimeToken(ctx context.Context, t db.OneTimeToken, ev *db.AuditEvent) error

	// Staff management, always within one organisation
	ListUsers(ctx context.Context, orgID string) ([]db.User, error)
	CreateUser(ctx context.Context, nu db.NewUser, ev *db.AuditEvent) (*db.User, error)
	UpdateUser(ctx context.Context, upd db.UserUpdate, ev *db.AuditEvent) (*db.User, error)

	// The audit log. A method that changes something takes the event to
	// write in its own transaction (nil only on maintenance paths);
	// RecordAudit writes one on its own, for reads.
	RecordAudit(ctx context.Context, ev db.AuditEvent) error
	ListAuditEvents(ctx context.Context, orgID string, f db.AuditFilter) ([]db.AuditEvent, error)

	// Folder summaries. Every method takes the caller's organisation and
	// filters on it.
	GetFolderSummary(ctx context.Context, orgID, folderID string) (*db.Summary, error)
	FolderStatuses(ctx context.Context, orgID, folderID string) (map[string]string, error)

	// Folders (the new model; docs/adr/0019-intellidocs-routing-filing-and-folders.md).
	// Each takes the caller's organisation and filters on it.
	CreateFolder(ctx context.Context, orgID, createdBy string, nf db.NewFolder, ev *db.AuditEvent) (*db.Folder, error)
	GetFolder(ctx context.Context, orgID, folderID string) (*db.Folder, error)
	ListFolders(ctx context.Context, orgID, kind, domain string) ([]db.Folder, error)
	OrgDomains(ctx context.Context, orgID string) ([]string, error)
	UpdateFolder(ctx context.Context, orgID, folderID string, u db.FolderUpdate, ev *db.AuditEvent) (*db.Folder, error)
	SoftDeleteFolder(ctx context.Context, orgID, folderID, deletedBy string, now time.Time, ev *db.AuditEvent) (bool, error)
	ListFolderNames(ctx context.Context, orgID, folderID string) ([]db.FolderName, error)
	DocumentFolders(ctx context.Context, orgID, docID string) (*db.FolderRef, []db.FolderRef, error)
	AddFolderName(ctx context.Context, orgID, folderID, key, name, addedBy string, ev *db.AuditEvent) (bool, error)
	RemoveFolderName(ctx context.Context, orgID, folderID, key string, ev *db.AuditEvent) (bool, error)
	AddFolderDocuments(ctx context.Context, orgID, folderID string, docIDs []string, addedBy string, ev *db.AuditEvent) (bool, int, error)
	RemoveFolderDocument(ctx context.Context, orgID, folderID, docID string, ev *db.AuditEvent) (bool, error)
	MoveDocument(ctx context.Context, orgID string, m db.MoveRequest, ev *db.AuditEvent) (*string, error)
	MergeFolders(ctx context.Context, orgID, fromID, intoID, actorID string, now time.Time, ev *db.AuditEvent) (*db.FolderEffect, error)
	SplitFolder(ctx context.Context, orgID string, sr db.SplitRequest, ev *db.AuditEvent) (*db.Folder, *db.FolderEffect, error)
	DeleteFolder(ctx context.Context, orgID, folderID, actorID string, now time.Time, ev *db.AuditEvent) (bool, error)
	CreateDocument(ctx context.Context, orgID string, nd db.NewDocument, ev *db.AuditEvent) (*db.Document, error)
	GetDocument(ctx context.Context, orgID, docID string) (*db.Document, error)
	SoftDeleteDocument(ctx context.Context, orgID, docID, deletedBy string, now time.Time, ev *db.AuditEvent) (bool, error)
	PlacedDocuments(ctx context.Context, orgID, folderID string) ([]string, error)
	GetInsightByDocumentID(ctx context.Context, orgID, docID string) (*db.Insight, error)
	GetDocumentRecord(ctx context.Context, orgID, docID string) (*db.DocumentRecord, error)
	GetOpenAudit(ctx context.Context, orgID, docID string) (*db.OpenAudit, error)

	GetProcessing(ctx context.Context, orgID, docID string) (*db.ProcessingRun, error)
	GetDocumentTrace(ctx context.Context, docID, runID string) (*db.DocumentTrace, bool, error)
	StepOfDocument(ctx context.Context, docID, stepID string) (found, replayable bool, err error)
	GetMetrics(ctx context.Context, orgID string, since time.Time) (*db.Metrics, error)
	ListTraces(ctx context.Context, orgID string, f db.TraceFilter) ([]db.TraceSummary, bool, error)
	GetTrace(ctx context.Context, orgID, traceID string) ([]db.TraceSpan, bool, error)
	DeleteSpansBefore(ctx context.Context, before time.Time) (int64, error)
	ListOrgRuns(ctx context.Context, orgID string, before *db.RunCursor) ([]db.OrgRun, error)
	GetOrgRun(ctx context.Context, orgID, runID string) (*db.OrgRun, []db.OrgStep, error)

	// Review (review.go)
	ListDocuments(ctx context.Context, orgID string, f db.DocumentFilter) ([]db.DocumentEntry, error)
	CountNeeds(ctx context.Context, orgID string) (db.NeedsCounts, error)
	ListDecisions(ctx context.Context, orgID, docID string) ([]db.Decision, error)
	ListFolderDocumentsForExport(ctx context.Context, orgID, folderID string) ([]db.Document, error)
	ListDocumentsByID(ctx context.Context, orgID string, ids []string) ([]db.Document, error)
	ConfirmDomain(ctx context.Context, orgID, docID string, c db.DomainConfirmation, ev *db.AuditEvent) (*string, error)
	ChooseDomain(ctx context.Context, orgID, docID, domain, actorID string, ev *db.AuditEvent) (*string, error)
	DocumentEvents(ctx context.Context, orgID string, since time.Time) ([]db.DocumentEvent, time.Time, error)
	ApplyReview(ctx context.Context, orgID, docID string, recordUpdatedAt time.Time, rv db.RecordReview, ev *db.AuditEvent) (time.Time, error)
	CompleteAudit(ctx context.Context, orgID, docID, userID string, at time.Time, ev *db.AuditEvent) error
	SignOff(ctx context.Context, orgID, docID string, recordUpdatedAt, at time.Time, ev *db.AuditEvent) error

	// Questions about a folder's or picked documents (chat.go)
	AskChat(ctx context.Context, orgID string, owner db.ChatOwner, userID string, conversationID, documentID *string, question string, now time.Time) (*db.ChatConversation, string, error)
	StartChatSelection(ctx context.Context, orgID, userID string, documentIDs []string, question string, now time.Time) (*db.ChatConversation, string, error)
	ListChatConversations(ctx context.Context, orgID string, owner db.ChatOwner, userID string) ([]db.ChatConversation, error)
	GetChatConversation(ctx context.Context, orgID, id string) (*db.ChatConversation, []db.ChatTurn, error)
	ExpireChatTurns(ctx context.Context, conversationID string, stale, now time.Time) error
	EndChatTurn(ctx context.Context, turnID, status, failure string, now time.Time) error
	CancelChatTurn(ctx context.Context, conversationID, turnID string, now time.Time) (bool, error)
	DeliverChatTurn(ctx context.Context, turnID string, now time.Time, ev *db.AuditEvent) (bool, error)
	SoftDeleteChatConversation(ctx context.Context, orgID, id, deletedBy string, now time.Time, ev *db.AuditEvent) (bool, error)
}

// Config is what the server needs besides its store.
type Config struct {
	UploadsDir     string   // absolute, so the AI service can open stored paths
	InsightsURL    string   // AI service base URL
	InternalToken  string   // shared secret the AI service requires
	AllowedOrigins []string // browser origins allowed to call the API
	CookieSecure   bool     // false only for plain-HTTP local development
	AppURL         string   // where the frontend is served; setup links point there
	Hasher         *auth.Hasher
	Now            func() time.Time // the clock; time.Now when nil
	// How long a review waits for the AI service to apply it
	// (DefaultReviewApplyTimeout when zero). Longer than the queue calls'
	// timeout: it validates the record and rebuilds the page while the
	// models may be using the same CPU.
	ReviewApplyTimeout time.Duration
	// INTELLIDOCS_ENV as the server was started with ("dev" where every
	// document is synthetic). GET /environment reports it.
	Environment string
	// The addresses of the reverse proxies in front of the API (the Vite
	// dev server's, 127.0.0.1, in the documented setup). A request from
	// one of them is taken to come from the address it names last in
	// X-Forwarded-For; any other request's own address is used, whatever
	// it sends. See clientIP.
	TrustedProxies []netip.Addr
	// The built frontend (STATIC_DIR). When set, the server serves it at /
	// and the API under /api/ (static.go); when empty, only the API, at /.
	StaticDir string
	// The Host values a request may carry (ALLOWED_HOSTS, host:port, any
	// case). Empty allows any; the desktop build names its own loopback
	// address and port.
	AllowedHosts []string
	// INTELLIDOCS_MODE: "desktop" for the Windows build (desktop.go), else "".
	Mode string
	// In desktop mode: the owner account's email, which a launch token
	// signs in as (INTELLIDOCS_DESKTOP_OWNER); the data folder and the release
	// version, which /environment reports for the About page.
	DesktopOwner string
	DataDir      string
	Version      string
	// Where the API's spans go (internal/trace); nil discards them.
	SpanExporter trace.Exporter
	// ExportHealth is the exporter's queue and losses, for the metrics page;
	// nil when there is no exporter.
	ExportHealth func() trace.Health
}

// DefaultReviewApplyTimeout is the review-apply call's timeout unless
// REVIEW_APPLY_TIMEOUT sets another.
const DefaultReviewApplyTimeout = 60 * time.Second

type Server struct {
	db             Store
	uploadsDir     string
	insightsURL    string
	internalToken  string
	allowedOrigins map[string]bool
	cookieSecure   bool
	appURL         string
	hasher         *auth.Hasher
	now            func() time.Time
	httpClient     *http.Client
	reviewClient   *http.Client // for /internal/review-apply
	environment    string
	trustedProxies map[netip.Addr]bool
	mux            *http.ServeMux
	handler        http.Handler
	authLimiter    *rateLimiter
	mode           string
	desktopOwner   string
	dataDir        string
	version        string
	launch         *launchTokens
	tracer         *trace.Tracer
	exportHealth   func() trace.Health
}

func NewServer(store Store, cfg Config) *Server {
	s := &Server{
		db:             store,
		uploadsDir:     cfg.UploadsDir,
		insightsURL:    strings.TrimRight(cfg.InsightsURL, "/"),
		internalToken:  cfg.InternalToken,
		allowedOrigins: map[string]bool{},
		cookieSecure:   cfg.CookieSecure,
		appURL:         strings.TrimRight(cfg.AppURL, "/"),
		hasher:         cfg.Hasher,
		now:            cfg.Now,
		httpClient:     &http.Client{Timeout: 10 * time.Second},
		reviewClient:   &http.Client{Timeout: cfg.ReviewApplyTimeout},
		environment:    cfg.Environment,
		trustedProxies: map[netip.Addr]bool{},
		mux:            http.NewServeMux(),
		authLimiter:    newRateLimiter(authAttemptsPerWindow, authWindow),
		mode:           cfg.Mode,
		desktopOwner:   cfg.DesktopOwner,
		dataDir:        cfg.DataDir,
		version:        cfg.Version,
		launch:         newLaunchTokens(),
		tracer:         trace.New(cfg.SpanExporter),
		exportHealth:   cfg.ExportHealth,
	}
	if s.now == nil {
		s.now = time.Now
	}
	if s.reviewClient.Timeout <= 0 {
		s.reviewClient.Timeout = DefaultReviewApplyTimeout
	}
	for _, o := range cfg.AllowedOrigins {
		s.allowedOrigins[o] = true
	}
	for _, a := range cfg.TrustedProxies {
		s.trustedProxies[a.Unmap()] = true
	}

	// Public
	s.mux.HandleFunc("/healthz", s.handleHealth)
	s.mux.HandleFunc("/auth/login", s.handleLogin)
	s.mux.HandleFunc("/auth/logout", s.handleLogout)
	s.mux.HandleFunc("/auth/setup/info", s.handleSetupInfo)
	s.mux.HandleFunc("/auth/setup", s.handleSetup)
	// The desktop build's sign-in (desktop.go); 404 in any other mode.
	s.mux.HandleFunc("/auth/mode", s.handleMode)
	s.mux.HandleFunc("/auth/desktop-launch", s.handleDesktopLaunch)
	s.mux.HandleFunc("/internal/desktop/launch-token", s.handleLaunchToken)
	s.mux.HandleFunc("/internal/desktop/document-events", s.handleDocumentEvents)

	// Logged in
	s.mux.HandleFunc("/auth/me", s.withSession(s.handleMe))
	s.mux.HandleFunc("/environment", s.withSession(s.handleEnvironment))
	s.mux.HandleFunc("/models", s.withSession(s.handleModels))
	s.mux.HandleFunc("/auth/password", s.withSession(s.handleChangePassword))
	// /auth/sessions (GET = list mine, DELETE = end all but this one) and
	// /auth/sessions/{id} (DELETE = end one of mine)
	s.mux.HandleFunc("/auth/sessions", s.withSession(s.handleSessions))
	s.mux.HandleFunc("/auth/sessions/", s.withSession(s.handleSessionByID))

	// Staff management (admins)
	s.mux.HandleFunc("/admin/users", s.withSession(s.byMethod(map[string]methodRoute{
		http.MethodGet:  {authz.StaffManage, s.handleListStaff},
		http.MethodPost: {authz.StaffManage, s.handleCreateStaff},
	})))
	s.mux.HandleFunc("/admin/users/", s.withSession(s.handleStaffByID))
	s.mux.HandleFunc("/admin/audit", s.withSession(s.byMethod(map[string]methodRoute{
		http.MethodGet: {authz.AuditRead, s.handleListAudit},
	})))
	// The organisation's pipeline runs without content (trace.go)
	s.mux.HandleFunc("/admin/runs", s.withSession(s.byMethod(map[string]methodRoute{
		http.MethodGet: {authz.RunsRead, s.handleListRuns},
	})))
	s.mux.HandleFunc("/admin/runs/", s.withSession(s.handleRunByID))
	// The organisation's metrics over a window, without content (metrics.go)
	s.mux.HandleFunc("/admin/metrics", s.withSession(s.byMethod(map[string]methodRoute{
		http.MethodGet: {authz.RunsRead, s.handleMetrics},
	})))

	// The organisation's traces, without content (traces.go)
	s.mux.HandleFunc("/admin/traces", s.withSession(s.byMethod(map[string]methodRoute{
		http.MethodGet: {authz.RunsRead, s.handleListTraces},
	})))
	s.mux.HandleFunc("/admin/traces/", s.withSession(s.handleTraceByID))

	// App-made folders (folders.go, folder_actions.go): the list, a new
	// folder, /folders/{id} and its /documents, /names, /merge, /split
	s.mux.HandleFunc("/folders", s.withSession(s.byMethod(map[string]methodRoute{
		http.MethodGet:  {authz.FolderRead, s.handleListFolders},
		http.MethodPost: {authz.FolderWrite, s.handleCreateFolder},
	})))
	s.mux.HandleFunc("/folders/", s.withSession(s.handleFolderByID))
	// The finance pack's spend view over the organisation (spend.go).
	s.mux.HandleFunc("/spend", s.withSession(s.byMethod(map[string]methodRoute{
		http.MethodGet: {authz.SummaryRead, s.handleSpend},
	})))
	// Every document, with filters (documents_list.go), and an upload to
	// the organisation (domain.go); /documents/{id} (GET, DELETE) and its
	// /insight, /record, /reprocess, /review, /decisions, /domain
	s.mux.HandleFunc("/documents", s.withSession(s.byMethod(map[string]methodRoute{
		http.MethodGet:  {authz.DocumentRead, s.handleListDocuments},
		http.MethodPost: {authz.DocumentUpload, s.handleUploadOrgDocument},
	})))
	s.mux.HandleFunc("/documents/", s.withSession(s.handleDocumentByID))
	// The documents picked in the list, together (bulk.go); registered on
	// their own so neither path is read as a document id.
	s.mux.HandleFunc("/documents/delete", s.withSession(s.byMethod(map[string]methodRoute{
		http.MethodPost: {authz.DocumentDelete, s.handleDeleteDocuments},
	})))
	s.mux.HandleFunc("/documents/stop", s.withSession(s.byMethod(map[string]methodRoute{
		http.MethodPost: {authz.DocumentReprocess, s.handleStopDocuments},
	})))
	// Questions about a folder's or picked documents (chat.go): /chat/{id} and its turns
	s.mux.HandleFunc("/chat/", s.withSession(s.handleChatByID))
	s.mux.HandleFunc("/export", s.withSession(s.byMethod(map[string]methodRoute{
		http.MethodPost: {authz.DocumentRead, s.handleExportSelection},
	})))
	s.mux.HandleFunc("/chats", s.withSession(s.byMethod(map[string]methodRoute{
		http.MethodPost: {authz.DocumentRead, func(w http.ResponseWriter, r *http.Request) {
			s.handleAskChat(w, r, db.ChatOwner{Selection: true})
		}},
	})))

	api := s.withSecurityHeaders(s.withOrigins(s.withAuthRateLimit(s.withDesktopRoutes(trace.Route(s.mux)))))
	if cfg.StaticDir != "" {
		api = withApp(cfg.StaticDir, api)
	}
	hosts := map[string]bool{}
	for _, h := range cfg.AllowedHosts {
		hosts[strings.ToLower(h)] = true
	}
	// Every request is a span, the root of its trace (internal/trace).
	s.handler = trace.Middleware(s.tracer, withHosts(hosts, api))
	return s
}

func (s *Server) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	s.handler.ServeHTTP(w, r)
}

// Simple helper for JSON responses
func writeJSON(w http.ResponseWriter, status int, v interface{}) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	if v != nil {
		_ = json.NewEncoder(w).Encode(v)
	}
}

// ============
// Handlers
// ============

func (s *Server) handleHealth(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		w.WriteHeader(http.StatusMethodNotAllowed)
		return
	}
	w.WriteHeader(http.StatusOK)
	_, _ = w.Write([]byte("ok"))
}

// handleEnvironment says which environment the API runs in, to a logged-in
// caller: the MCP server asks it before serving, since what its tools return
// may go to a cloud model, and only a dev API (synthetic documents only) may
// be served that way. The API's own setting decides, not the client's. See
// docs/adr/0012-shared-tool-layer.md.
func (s *Server) handleEnvironment(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		w.WriteHeader(http.StatusMethodNotAllowed)
		return
	}
	env := s.environment
	if env == "" {
		env = "unset"
	}
	out := map[string]any{"environment": env, "desktop": s.desktop()}
	if s.desktop() {
		// For the About page: which release, and where its data is.
		out["version"] = s.version
		out["data_folder"] = s.dataDir
	}
	writeJSON(w, http.StatusOK, out)
}

// ----- Upload: POST /documents -----

const (
	maxUploadSize = 20 << 20 // the file, 20 MB
	// maxUploadOverhead is what the rest of the request may take: the form's
	// boundaries and headers.
	maxUploadOverhead = 1 << 20
)

// upload stores a file uploaded to the organisation (the form's optional
// for_folder is the patient folder it is uploaded for), records it with
// ev, and starts processing.
func (s *Server) upload(w http.ResponseWriter, r *http.Request, ev *db.AuditEvent) {
	p, _ := principalFromContext(r.Context())

	// ParseMultipartForm's argument only limits memory and spills the rest
	// to temp files; MaxBytesReader is what caps the request size.
	r.Body = http.MaxBytesReader(w, r.Body, maxUploadSize+maxUploadOverhead)
	if err := r.ParseMultipartForm(maxUploadSize); err != nil {
		var tooLarge *http.MaxBytesError
		if errors.As(err, &tooLarge) {
			http.Error(w, "file too large (max 20 MB)", http.StatusRequestEntityTooLarge)
			return
		}
		http.Error(w, "failed to parse form", http.StatusBadRequest)
		return
	}

	hint := strings.TrimSpace(r.FormValue("for_folder"))
	if hint != "" && !validUUID(hint) {
		http.Error(w, "for_folder is not a folder id", http.StatusUnprocessableEntity)
		return
	}

	file, header, err := r.FormFile("file")
	if err != nil {
		http.Error(w, "file field is required", http.StatusBadRequest)
		return
	}
	defer file.Close()
	if header.Size > maxUploadSize {
		http.Error(w, "file too large (max 20 MB)", http.StatusRequestEntityTooLarge)
		return
	}

	contentType, err := checkFileType(file, header.Filename)
	if err != nil {
		http.Error(w, err.Error(), http.StatusUnsupportedMediaType)
		return
	}

	// Store under a random name: original names collide across users, and a
	// collision would point one patient's document at another's file.
	storagePath, err := newStoragePath(s.uploadsDir, header.Filename)
	if err != nil {
		log.Printf("newStoragePath error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}

	dst, err := os.OpenFile(storagePath, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o600)
	if err != nil {
		http.Error(w, "failed to save file", http.StatusInternalServerError)
		return
	}
	// Hashed as it is written, so an exact copy of an earlier upload can be
	// flagged.
	hash := sha256.New()
	_, err = dst.ReadFrom(io.TeeReader(file, hash))
	if closeErr := dst.Close(); err == nil {
		err = closeErr
	}
	if err != nil {
		_ = os.Remove(storagePath)
		http.Error(w, "failed to write file", http.StatusInternalServerError)
		return
	}

	doc, err := s.db.CreateDocument(r.Context(), p.OrgID, db.NewDocument{
		HintFolderID: hint,
		UploadedBy:   p.UserID,
		OriginalName: cleanFileName(header.Filename),
		ContentType:  contentType, // the type the content was checked to be
		StoragePath:  storagePath,
		SHA256:       hex.EncodeToString(hash.Sum(nil)),
	}, ev)
	if err != nil || doc == nil {
		// Not when the row may be there: a file no row names is listed by
		// intellidocsctl orphan-uploads, but a lost original is lost.
		if !errors.Is(err, db.ErrCommitUnknown) {
			_ = os.Remove(storagePath)
		}
		if errors.Is(err, db.ErrHintFolder) {
			http.Error(w, "for_folder is not a patient folder of your organisation", http.StatusUnprocessableEntity)
			return
		}
		if err != nil {
			log.Printf("CreateDocument error: %v", err)
			http.Error(w, "internal error", http.StatusInternalServerError)
		} else {
			http.Error(w, "not found", http.StatusNotFound)
		}
		return
	}

	// Start processing now instead of when the document is first opened. The
	// upload still succeeds if the AI service is down: opening the document
	// requests processing again.
	if err := s.requestInsight(r.Context(), doc.ID); err != nil {
		log.Printf("could not start processing for document %s: %v", doc.ID, err)
	}

	writeJSON(w, http.StatusCreated, doc)
}

// allowedTypes maps the upload extensions the AI service can read to the
// content type their first bytes must have.
var allowedTypes = map[string]string{
	".pdf":  "application/pdf",
	".jpg":  "image/jpeg",
	".jpeg": "image/jpeg",
	".png":  "image/png",
}

// checkFileType accepts PDF, JPEG and PNG files whose content matches their
// extension, then rewinds the file for saving. It returns the content type
// the file was checked to be, which is what gets stored: the browser's own
// Content-Type header is never trusted.
func checkFileType(file multipart.File, name string) (string, error) {
	want, ok := allowedTypes[strings.ToLower(filepath.Ext(name))]
	if !ok {
		return "", errors.New("unsupported file type: upload a PDF, JPG or PNG")
	}
	head := make([]byte, 512)
	n, err := io.ReadFull(file, head)
	if err != nil && !errors.Is(err, io.ErrUnexpectedEOF) {
		return "", errors.New("could not read the uploaded file")
	}
	if http.DetectContentType(head[:n]) != want {
		return "", errors.New("file content does not match its extension")
	}
	if _, err := file.Seek(0, io.SeekStart); err != nil {
		return "", errors.New("could not read the uploaded file")
	}
	return want, nil
}

// maxFileNameRunes caps the stored original name, which lists and the review
// queue show.
const maxFileNameRunes = 255

// cleanFileName is the upload's name as stored and shown: control characters
// (newlines, tabs, escapes, bidi overrides are format characters and go too)
// removed, surrounding space trimmed, and at most maxFileNameRunes runes, cut
// from the stem so the extension stays. An empty result becomes "upload" plus
// the extension.
func cleanFileName(name string) string {
	name = strings.TrimSpace(strings.Map(func(r rune) rune {
		if unicode.IsControl(r) || unicode.Is(unicode.Cf, r) || r == utf8.RuneError {
			return -1
		}
		return r
	}, name))
	ext := filepath.Ext(name) // one of allowedTypes: checkFileType ran first
	stem := []rune(strings.TrimSuffix(name, ext))
	if room := maxFileNameRunes - len([]rune(ext)); len(stem) > room {
		stem = stem[:room]
	}
	if strings.TrimSpace(string(stem)) == "" {
		return "upload" + ext
	}
	return string(stem) + ext
}

// newStoragePath returns a fresh random path in dir. It keeps the upload's
// extension because the AI service picks image vs PDF handling by it.
func newStoragePath(dir, originalName string) (string, error) {
	b := make([]byte, 16)
	if _, err := rand.Read(b); err != nil {
		return "", err
	}
	name := hex.EncodeToString(b) + strings.ToLower(filepath.Ext(originalName))
	return filepath.Join(dir, name), nil
}

// ----- Single document routes: /documents/{id} and /documents/{id}/insight -----

func (s *Server) handleDocumentByID(w http.ResponseWriter, r *http.Request) {
	// Path is /documents/{id}, /documents/{id}/insight, /documents/{id}/record
	// or /documents/{id}/reprocess
	path := strings.TrimPrefix(r.URL.Path, "/documents/")
	if path == "" {
		w.WriteHeader(http.StatusNotFound)
		return
	}

	parts := strings.Split(path, "/")
	docID := parts[0]

	// Reject malformed IDs here; Postgres would fail on the uuid cast (500).
	var parsed pgtype.UUID
	if err := parsed.Scan(docID); err != nil {
		http.Error(w, "invalid document id", http.StatusBadRequest)
		return
	}

	// /documents/{id}/insight
	if len(parts) == 2 && parts[1] == "insight" {
		switch r.Method {
		case http.MethodGet:
			if s.permit(w, r, authz.DocumentRead) {
				s.handleGetDocumentInsight(w, r, docID)
			}
		case http.MethodPost:
			if s.permit(w, r, authz.DocumentReprocess) {
				s.handleGenerateDocumentInsight(w, r, docID)
			}
		default:
			w.WriteHeader(http.StatusMethodNotAllowed)
		}
		return
	}

	// /documents/{id}/decisions: the decision trail (domain.go)
	if len(parts) == 2 && parts[1] == "decisions" {
		if r.Method != http.MethodGet {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		if s.permit(w, r, authz.DocumentRead) {
			s.handleDocumentDecisions(w, r, docID)
		}
		return
	}

	// /documents/{id}/domain: confirm or choose its domain (domain.go)
	if len(parts) == 2 && parts[1] == "domain" {
		if r.Method != http.MethodPost {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		if s.permit(w, r, authz.ReviewWrite) {
			s.handleDocumentDomain(w, r, docID)
		}
		return
	}

	// /documents/{id}/move: a person puts it into a folder (folder_actions.go)
	if len(parts) == 2 && parts[1] == "move" {
		if r.Method != http.MethodPost {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		if s.permit(w, r, authz.FolderWrite) {
			s.handleMoveDocument(w, r, docID)
		}
		return
	}

	// /documents/{id}/print: the page in its print layout (print.go)
	if len(parts) == 2 && parts[1] == "print" {
		if r.Method != http.MethodGet {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		if s.permit(w, r, authz.DocumentRead) {
			s.handlePrintDocument(w, r, docID)
		}
		return
	}

	// /documents/{id}/record: the structured record with its citations
	if len(parts) == 2 && parts[1] == "record" {
		if r.Method != http.MethodGet {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		if s.permit(w, r, authz.DocumentRead) {
			s.handleGetDocumentRecord(w, r, docID)
		}
		return
	}

	// /documents/{id}/processing: how the latest run went, step by step
	if len(parts) == 2 && parts[1] == "processing" {
		if r.Method != http.MethodGet {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		if s.permit(w, r, authz.DocumentRead) {
			s.handleGetProcessing(w, r, docID)
		}
		return
	}

	// /documents/{id}/trace/replay: replay a step, and its result (trace.go)
	if len(parts) == 3 && parts[1] == "trace" && parts[2] == "replay" {
		if r.Method != http.MethodGet && r.Method != http.MethodPost {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		if s.permit(w, r, authz.DocumentRead) {
			s.handleReplay(w, r, docID)
		}
		return
	}

	// /documents/{id}/trace: every run, and one in full (trace.go)
	if len(parts) == 2 && parts[1] == "trace" {
		if r.Method != http.MethodGet {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		if s.permit(w, r, authz.DocumentRead) {
			s.handleGetTrace(w, r, docID)
		}
		return
	}

	// /documents/{id}/file: the original upload, for checking values against
	if len(parts) == 2 && parts[1] == "file" {
		if r.Method != http.MethodGet && r.Method != http.MethodHead {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		if s.permit(w, r, authz.DocumentRead) {
			s.handleGetDocumentFile(w, r, docID)
		}
		return
	}

	// /documents/{id}/review: a reviewer confirms or corrects a value
	if len(parts) == 2 && parts[1] == "review" {
		if r.Method != http.MethodPost {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		if s.permit(w, r, authz.ReviewWrite) {
			s.handleReviewDocument(w, r, docID)
		}
		return
	}

	// /documents/{id}/audit-complete: a reviewer finishes an audit sample
	if len(parts) == 2 && parts[1] == "audit-complete" {
		if r.Method != http.MethodPost {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		if s.permit(w, r, authz.ReviewWrite) {
			s.handleCompleteAudit(w, r, docID)
		}
		return
	}

	// /documents/{id}/sign-off: a reviewer signs off a document that
	// passed every check, or whose flagged values are all reviewed
	if len(parts) == 2 && parts[1] == "sign-off" {
		if r.Method != http.MethodPost {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		if s.permit(w, r, authz.ReviewWrite) {
			s.handleSignOff(w, r, docID)
		}
		return
	}

	// /documents/{id}/stop: stop its processing without deleting it
	if len(parts) == 2 && parts[1] == "stop" {
		if r.Method != http.MethodPost {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		if s.permit(w, r, authz.DocumentReprocess) {
			s.handleStopDocument(w, r, docID)
		}
		return
	}

	// /documents/{id}/reprocess: process again, from the start, as a new run
	if len(parts) == 2 && parts[1] == "reprocess" {
		if r.Method != http.MethodPost {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		if s.permit(w, r, authz.DocumentReprocess) {
			s.handleReprocessDocument(w, r, docID)
		}
		return
	}

	// /documents/{id} only (no further segments)
	if len(parts) > 1 {
		w.WriteHeader(http.StatusNotFound)
		return
	}

	switch r.Method {
	case http.MethodGet:
		if s.permit(w, r, authz.DocumentRead) {
			s.handleGetDocument(w, r, docID)
		}
	case http.MethodDelete:
		if s.permit(w, r, authz.DocumentDelete) {
			s.handleDeleteDocument(w, r, docID)
		}
	default:
		w.WriteHeader(http.StatusMethodNotAllowed)
	}
}

// documentResponse is a document with the folder it is filed in and the
// custom folders it is labelled with, for its page's header.
type documentResponse struct {
	*db.Document
	Folder *db.FolderRef  `json:"folder"`
	Labels []db.FolderRef `json:"labels"`
}

// handleGetDocument returns a document of the caller's organisation, its
// folder and labels; audited (document_viewed).
func (s *Server) handleGetDocument(w http.ResponseWriter, r *http.Request, docID string) {
	doc := s.loadDocument(w, r, docID)
	if doc == nil {
		return
	}
	folder, labels, err := s.db.DocumentFolders(r.Context(), callerOrg(r.Context()), docID)
	if err != nil {
		log.Printf("DocumentFolders error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	if s.recordAudit(w, r, s.documentEvent(r, actDocumentViewed, doc)) {
		writeJSON(w, http.StatusOK, documentResponse{Document: doc, Folder: folder, Labels: labels})
	}
}

// callerOrg is the signed-in caller's organisation, or "" (which no query
// matches) when there is none.
func callerOrg(ctx context.Context) string {
	if p, ok := principalFromContext(ctx); ok && p != nil {
		return p.OrgID
	}
	return ""
}

// loadDocument returns a live document of the caller's organisation, or
// answers 404 (or 500) and returns nil. Every document route starts here,
// so a document of another organisation is never found.
func (s *Server) loadDocument(w http.ResponseWriter, r *http.Request, docID string) *db.Document {
	p, _ := principalFromContext(r.Context())
	doc, err := s.db.GetDocument(r.Context(), p.OrgID, docID)
	if err != nil {
		log.Printf("GetDocument error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return nil
	}
	if doc == nil {
		http.Error(w, "not found", http.StatusNotFound)
		return nil
	}
	return doc
}

// handleDeleteDocument deletes a document, softly: it is hidden from every
// list, page and summary, while its row and file stay so the deletion
// stays accountable. Only the reviewer who uploaded it may delete it.
// See docs/adr/0010-staff-access-and-security.md.
func (s *Server) handleDeleteDocument(w http.ResponseWriter, r *http.Request, docID string) {
	p, _ := principalFromContext(r.Context())
	doc := s.loadDocument(w, r, docID)
	if doc == nil {
		return
	}
	// Any reviewer of the organisation may delete any of its documents,
	// not only the one who uploaded it; the delete is soft and audited. See
	// docs/adr/0010-staff-access-and-security.md.
	ok, err := s.db.SoftDeleteDocument(r.Context(), p.OrgID, docID, p.UserID, s.now(),
		s.documentEvent(r, actDocumentDeleted, doc))
	if err != nil {
		log.Printf("SoftDeleteDocument error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	if !ok {
		http.Error(w, "not found", http.StatusNotFound) // deleted meanwhile
		return
	}
	// Another document's duplicate finding may have named this one.
	s.requestRecheck(r.Context(), docID, recheckDeleted)
	// The folder's summary still shows the document's values: rebuild it
	// if it has one. The deletion stands if that fails.
	s.refreshFolderSummaries(r, callerOrg(r.Context()), deref(doc.FolderID))
	w.WriteHeader(http.StatusNoContent)
}

// ----- Get insights for a document: GET /documents/{id}/insight -----

type insightResponse struct {
	DocumentID   string  `json:"document_id"`
	Status       string  `json:"status"`                  // "not_started" | "processing" | "checks_passed" | "verified" | "needs_review" | "failed" | "stopped"
	InsightsHTML *string `json:"insights_html,omitempty"` // present when checks_passed, verified or needs_review
	ErrorMessage *string `json:"error_message,omitempty"` // present when failed
}

func (s *Server) handleGetDocumentInsight(w http.ResponseWriter, r *http.Request, docID string) {
	ctx := r.Context()
	doc := s.loadDocument(w, r, docID)
	if doc == nil {
		return
	}

	// 2) Try to fetch insight for this document
	ins, err := s.db.GetInsightByDocumentID(ctx, callerOrg(ctx), docID)
	if err != nil {
		log.Printf("GetInsightByDocumentID error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}

	// No insight row: no job has claimed this document yet. The client
	// requests processing (POST); a request that races a queued job is
	// harmless because the AI service claims each document once.
	if !s.recordAudit(w, r, s.documentEvent(r, actInsightViewed, doc)) {
		return
	}
	if ins == nil {
		resp := insightResponse{
			DocumentID: docID,
			Status:     "not_started",
		}
		writeJSON(w, http.StatusOK, resp)
		return
	}

	// Map DB insight fields to API response
	resp := insightResponse{
		DocumentID:   docID,
		Status:       ins.Status, // e.g. "verified", "failed"
		InsightsHTML: nil,
		ErrorMessage: nil,
	}

	if insightEnded(ins.Status) {
		resp.InsightsHTML = &ins.HTMLInsights
	} else if ins.Status == "failed" && ins.ErrorMessage != nil {
		resp.ErrorMessage = ins.ErrorMessage
	}

	writeJSON(w, http.StatusOK, resp)
}

// insightEnded reports whether a document's processing reached an end
// state with a result to show: checks_passed (awaiting a reviewer's
// sign-off), verified, or needs_review (some values await a reviewer's
// review; the page is shown with that warning).
func insightEnded(status string) bool {
	return status == "checks_passed" || status == "verified" || status == "needs_review"
}

// ----- Start insight generation: POST /documents/{id}/insight -----

// The AI service trusts whatever document ID it is given, so the browser
// never calls it directly: requests come through here, where the organisation is
// checked, and carry the shared internal token.
func (s *Server) handleGenerateDocumentInsight(w http.ResponseWriter, r *http.Request, docID string) {
	doc := s.loadDocument(w, r, docID)
	if doc == nil {
		return
	}
	// Recorded before the AI service is asked, as it writes no audit row.
	if !s.recordAudit(w, r, s.documentEvent(r, actInsightRequested, doc)) {
		return
	}

	if err := s.requestInsight(r.Context(), docID); err != nil {
		writeInsightsError(w, err)
		return
	}

	writeJSON(w, http.StatusAccepted, map[string]string{"status": "accepted", "document_id": docID})
}

// ----- Reprocess: POST /documents/{id}/reprocess -----

// Processing again replaces the document's record with a new run's, for
// when the pipeline has changed. A document with a job already queued or
// running is left to it.
func (s *Server) handleReprocessDocument(w http.ResponseWriter, r *http.Request, docID string) {
	doc := s.loadDocument(w, r, docID)
	if doc == nil {
		return
	}
	if !s.recordAudit(w, r, s.documentEvent(r, actDocumentReprocess, doc)) {
		return
	}
	err := s.callInsightsService(r.Context(), "/internal/reprocess-document", map[string]string{"document_id": docID})
	if err != nil {
		writeInsightsError(w, err)
		return
	}
	writeJSON(w, http.StatusAccepted, map[string]string{"status": "accepted", "document_id": docID})
}

// ----- Stop: POST /documents/{id}/stop -----

// Each document's outcome of a stop, as the AI service names it.
const (
	stopStopped    = "stopped"     // it was queued, and is stopped
	stopStopping   = "stopping"    // it is running; its worker ends it within seconds
	stopNotRunning = "not_running" // nothing was processing it
	stopNoDocument = "no_such_document"
)

// handleStopDocument stops a document's processing without deleting it: a
// queued document is stopped at once, a running one within seconds, with
// the model call in flight cut off. It keeps its upload, its status
// becomes stopped, and a person processes it again when they choose
// (POST /documents/{id}/insight). Audited before the AI service is asked,
// with ids only. See docs/adr/0006-durable-traceable-runs.md.
func (s *Server) handleStopDocument(w http.ResponseWriter, r *http.Request, docID string) {
	doc := s.loadDocument(w, r, docID)
	if doc == nil {
		return
	}
	if !s.recordAudit(w, r, s.documentEvent(r, actDocumentStopped, doc)) {
		return
	}
	outcomes, err := s.stopProcessing(r.Context(), []string{docID})
	if err != nil {
		writeInsightsError(w, err)
		return
	}
	outcome := outcomes[docID]
	if outcome == stopNoDocument || outcome == "" {
		http.Error(w, "not found", http.StatusNotFound) // deleted meanwhile
		return
	}
	writeJSON(w, http.StatusAccepted, map[string]string{"status": "accepted", "document_id": docID, "result": outcome})
}

// stopProcessing asks the AI service to stop the processing of documents
// the caller has loaded (it acts on any id it is given): each id's outcome.
func (s *Server) stopProcessing(ctx context.Context, ids []string) (map[string]string, error) {
	var out struct {
		Results map[string]string `json:"results"`
	}
	code, _, err := s.callInsightsServiceJSON(ctx, "/internal/stop-document", map[string]any{"document_ids": ids}, &out)
	if err != nil {
		return nil, err
	}
	if code != http.StatusOK {
		return nil, fmt.Errorf("insights service returned %d", code)
	}
	return out.Results, nil
}

// documentEvent is an audit event about one document, and so the folder
// it is filed in.
func (s *Server) documentEvent(r *http.Request, action string, doc *db.Document) *db.AuditEvent {
	ev := on(s.auditEvent(r, action), targetDocument, doc.ID)
	ev.FolderID = doc.FolderID
	return ev
}

// requestInsight asks the AI service to process a document. The AI service
// acts on any document ID it is given, so callers load the document first (loadDocument).
func (s *Server) requestInsight(ctx context.Context, docID string) error {
	return s.callInsightsService(ctx, "/internal/generate-insights", map[string]string{"document_id": docID})
}

// Why a document is re-checked (the AI service's /internal/recheck).
const (
	recheckCorrected = "corrected"
	recheckFiled     = "filed"
	recheckDeleted   = "deleted"
	recheckDetails   = "details"
)

// requestRecheck asks the AI service to re-check, without a model, the
// checks of a document that depend on more than the document (the
// duplicate check across the organisation's invoices, the patient-match
// check against its folder) after reason changed their inputs. The change
// that asked stands if the request fails: it is logged, never answered.
func (s *Server) requestRecheck(ctx context.Context, docID, reason string) {
	err := s.callInsightsService(ctx, "/internal/recheck",
		map[string]string{"document_id": docID, "reason": reason})
	if err != nil && !errors.Is(err, errInsightsNotFound) {
		log.Printf("could not queue a re-check of document %s: %v", docID, err)
	}
}

// writeInsightsError answers a request whose AI service call failed: 404
// when the service found the document gone (errInsightsNotFound), e.g.
// deleted after this API loaded it and before the service queued it, since
// the service queues only a live document; else 502.
func writeInsightsError(w http.ResponseWriter, err error) {
	if errors.Is(err, errInsightsNotFound) {
		http.Error(w, "not found", http.StatusNotFound)
		return
	}
	log.Printf("insights service error: %v", err)
	http.Error(w, "insights service unavailable", http.StatusBadGateway)
}

// doInsights sends a request to the AI service as a client span of the
// request's trace, with the traceparent header that makes the service's
// work (its job, run and model calls) part of the same trace. The span
// keeps the method, the route and the status, never the body.
// See docs/adr/0006-durable-traceable-runs.md.
func (s *Server) doInsights(client *http.Client, req *http.Request) (*http.Response, error) {
	ctx, span := s.tracer.Start(req.Context(), req.Method+" "+req.URL.Path, trace.KindClient)
	span.Set("http.request.method", req.Method)
	span.Set("http.route", req.URL.Path)
	req = req.WithContext(ctx)
	req.Header.Set(trace.Header, span.Traceparent())
	defer s.tracer.End(span)
	resp, err := client.Do(req)
	if err != nil {
		span.Error = true
		return nil, err
	}
	span.Set("http.response.status_code", resp.StatusCode)
	span.Error = resp.StatusCode >= 500
	return resp, nil
}

// callInsightsService POSTs payload as JSON to an internal AI service route,
// with the shared token. The AI service queues the work and replies at once.
func (s *Server) callInsightsService(ctx context.Context, path string, payload any) error {
	body, err := json.Marshal(payload)
	if err != nil {
		return err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, s.insightsURL+path, bytes.NewReader(body))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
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
	return nil
}
