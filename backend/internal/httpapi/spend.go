package httpapi

import (
	"log"
	"net/http"
	"time"
)

// The spend view: every finance document of the caller's organisation,
// totalled by month, vendor or tax head. The finance pack builds it by
// code with no model (`POST /internal/org-view`, scoped to the
// organisation in its SQL); the API checks the parameters, passes the
// answer on and audits the read with counts only. Currencies are never
// added together, a document in review is counted and marked, and the
// later of a flagged duplicate pair is left out and listed. See
// docs/finance.md#spend.

const (
	actSpendViewed = "spend_viewed"
	targetSpend    = "spend"
)

var spendGroups = map[string]bool{"month": true, "vendor": true, "tax": true}

// ----- GET /spend?group=&from=&to= -----

func (s *Server) handleSpend(w http.ResponseWriter, r *http.Request) {
	q := r.URL.Query()
	group := q.Get("group")
	if group == "" {
		group = "month"
	}
	if !spendGroups[group] {
		http.Error(w, "group must be month, vendor or tax", http.StatusBadRequest)
		return
	}
	params := map[string]string{"group": group}
	var from, to time.Time
	for _, name := range []string{"from", "to"} {
		v := q.Get(name)
		if v == "" {
			continue
		}
		t, err := time.Parse("2006-01-02", v)
		if err != nil {
			http.Error(w, name+" must be a date, YYYY-MM-DD", http.StatusBadRequest)
			return
		}
		if name == "from" {
			from = t
		} else {
			to = t
		}
		params[name] = v
	}
	if !from.IsZero() && !to.IsZero() && to.Before(from) {
		http.Error(w, "to must not be before from", http.StatusBadRequest)
		return
	}

	var view map[string]any
	status, detail, err := s.callInsightsServiceJSON(r.Context(), "/internal/org-view", map[string]any{
		"domain": "finance", "view": "spend", "org_id": callerOrg(r.Context()), "params": params,
	}, &view)
	if err != nil {
		log.Printf("org-view error: %v", err)
		http.Error(w, "the spend view can't be built now; try again shortly", http.StatusServiceUnavailable)
		return
	}
	if status != http.StatusOK {
		http.Error(w, detail, http.StatusBadRequest)
		return
	}
	rows, _ := view["rows"].([]any)
	leftOut, _ := view["left_out"].([]any)
	counted, _ := view["counted"].(float64)
	ev := with(on(s.auditEvent(r, actSpendViewed), targetSpend, ""), map[string]any{
		"group": group, "rows": len(rows), "documents": int(counted), "left_out": len(leftOut),
	})
	if !s.recordAudit(w, r, ev) {
		return
	}
	writeJSON(w, http.StatusOK, view)
}
