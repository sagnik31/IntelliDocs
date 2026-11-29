package httpapi

import (
	"net/http"
	"os"
	"path"
	"path/filepath"
	"strings"
)

// AppPolicy is the built app's content security policy: the same text as
// APP_POLICY in frontend/vite.config.js, which a test compares it with. The
// app runs only its own scripts, talks only to its own origin and frames
// only its own pages (a document's original file).
const AppPolicy = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; " +
	"img-src 'self'; frame-src 'self'; connect-src 'self'; object-src 'none'; " +
	"base-uri 'none'; form-action 'self'; frame-ancestors 'none'"

// apiPrefix is where the API is reached when the server also serves the
// app, as the Vite dev server proxies it: /api/patients is /patients.
const apiPrefix = "/api"

// withApp serves the built frontend from dir at / and sends everything
// under /api/ to api with the prefix stripped. A path with no file behind
// it and no extension is one of the app's own routes (/patients/123), so
// it gets index.html; a missing asset (/assets/x.js) is a 404. Only the
// API's routes are under /api, so an app route never reaches a handler.
// See docs/adr/0014-desktop-release.md.
func withApp(dir string, api http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == apiPrefix || strings.HasPrefix(r.URL.Path, apiPrefix+"/") {
			r2 := r.Clone(r.Context())
			r2.URL.Path = strings.TrimPrefix(r.URL.Path, apiPrefix)
			if r2.URL.Path == "" {
				r2.URL.Path = "/"
			}
			if r.URL.RawPath != "" {
				r2.URL.RawPath = strings.TrimPrefix(r.URL.RawPath, apiPrefix)
			}
			r2.RequestURI = r2.URL.RequestURI()
			api.ServeHTTP(w, r2)
			return
		}
		serveStatic(w, r, dir)
	})
}

func serveStatic(w http.ResponseWriter, r *http.Request, dir string) {
	h := w.Header()
	h.Set("Content-Security-Policy", AppPolicy)
	h.Set("X-Content-Type-Options", "nosniff")
	h.Set("X-Frame-Options", "DENY")
	h.Set("Referrer-Policy", "no-referrer")
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		h.Set("Allow", "GET, HEAD")
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}
	clean := path.Clean("/" + r.URL.Path)
	name := clean
	if name == "/" {
		name = "/index.html"
	}
	f, info, ok := openFile(dir, name)
	if !ok {
		if path.Ext(clean) != "" {
			http.NotFound(w, r)
			return
		}
		name = "/index.html"
		if f, info, ok = openFile(dir, name); !ok {
			http.Error(w, "the app is not built", http.StatusNotFound)
			return
		}
	}
	defer f.Close()
	if strings.HasPrefix(name, "/assets/") {
		// Vite names each built asset by its content hash.
		h.Set("Cache-Control", "public, max-age=31536000, immutable")
	} else {
		h.Set("Cache-Control", "no-cache")
	}
	http.ServeContent(w, r, name, info.ModTime(), f)
}

// openFile opens dir+name if it is a regular file inside dir.
func openFile(dir, name string) (*os.File, os.FileInfo, bool) {
	full := filepath.Join(dir, filepath.FromSlash(name))
	if !insideDir(dir, full) {
		return nil, nil, false
	}
	f, err := os.Open(full)
	if err != nil {
		return nil, nil, false
	}
	info, err := f.Stat()
	if err != nil || !info.Mode().IsRegular() {
		f.Close()
		return nil, nil, false
	}
	return f, info, true
}

// withHosts answers 421 to a request whose Host isn't one of hosts (when
// any are set). A page on another site that rebinds its own name to
// 127.0.0.1 reaches the API with that name as its Host, so this keeps it
// out even though the browser thinks it is same-origin. Hosts compare
// without case and with their port.
func withHosts(hosts map[string]bool, next http.Handler) http.Handler {
	if len(hosts) == 0 {
		return next
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if !hosts[strings.ToLower(r.Host)] {
			http.Error(w, "unknown host", http.StatusMisdirectedRequest)
			return
		}
		next.ServeHTTP(w, r)
	})
}
