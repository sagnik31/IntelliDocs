package db

import "time"

// Summary is a folder's summary and its job status.
type Summary struct {
	HTML      *string
	Status    *string // "processing", "completed" or "failed"; nil if never requested
	Error     *string // set when Status is "failed"
	UpdatedAt *time.Time
	TraceID   *string // the last finished build's trace
}

// PackDomains are the domains a pack reads, and so the domains an entity
// folder can have (db/schema.sql checks the same).
var PackDomains = []string{"medical", "finance"}

// KnownPackDomain reports whether a pack reads this domain.
func KnownPackDomain(domain string) bool {
	for _, d := range PackDomains {
		if d == domain {
			return true
		}
	}
	return false
}
