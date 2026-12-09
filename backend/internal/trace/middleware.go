package trace

import (
	"net/http"
)

// Middleware starts a server span for every request, the root of a new
// trace: a traceparent sent by a browser is not trusted, so it is ignored.
// The span keeps the method, the route pattern the mux matched and the
// status, never the path's query string or a body.
func Middleware(t *Tracer, next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		ctx, span := t.Start(r.Context(), "HTTP "+r.Method, KindServer)
		span.Set("http.request.method", r.Method)
		rec := &statusRecorder{ResponseWriter: w, status: http.StatusOK}
		r = r.WithContext(ctx)
		defer func() {
			span.Set("http.response.status_code", rec.status)
			span.Error = rec.status >= 500
			t.End(span)
		}()
		next.ServeHTTP(rec, r)
	})
}

// Route records the pattern the mux matched on the request's span (its
// name and http.route). It wraps the mux itself, the only place the pattern
// is known: ServeMux sets it on the request it is given.
func Route(mux http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mux.ServeHTTP(w, r)
		if span := FromContext(r.Context()); span != nil && r.Pattern != "" {
			span.Set("http.route", r.Pattern)
			span.mu.Lock()
			span.Name = r.Method + " " + r.Pattern
			span.mu.Unlock()
		}
	})
}

// statusRecorder keeps the status a handler writes.
type statusRecorder struct {
	http.ResponseWriter
	status      int
	wroteHeader bool
}

func (w *statusRecorder) WriteHeader(code int) {
	if !w.wroteHeader {
		w.status, w.wroteHeader = code, true
	}
	w.ResponseWriter.WriteHeader(code)
}

func (w *statusRecorder) Write(b []byte) (int, error) {
	w.wroteHeader = true
	return w.ResponseWriter.Write(b)
}

// Unwrap lets http.ResponseController reach the writer underneath.
func (w *statusRecorder) Unwrap() http.ResponseWriter { return w.ResponseWriter }
