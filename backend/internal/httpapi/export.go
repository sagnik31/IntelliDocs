package httpapi

import (
	"archive/zip"
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"time"

	"backend/internal/db"
)

const actPatientExported = "patient_exported"

// missingOriginalsHeader carries how many documents' originals couldn't be
// read when the export was made: a count, never a name, so the app can say
// the export is not complete.
const missingOriginalsHeader = "X-Medsum-Missing-Originals"

// ----- GET /patients/{id}/export -----
//
// One patient's records as a zip the person saves where they choose: each
// live document's original file, its page and the patient summary in their
// print layouts (self-contained HTML, every value with its page and lines),
// each reviewed record as JSON (the clinicians' corrections applied), and
// an index. Deleted documents are left out. Once saved, the file is outside
// the app's protection (no audit, no delete), which the app says before it
// asks for it. The export is audited with counts, never names or values,
// before a byte is sent. See docs/adr/0015-patient-records-on-the-desktop.md.

// exportEntry is one document's line in the export's index.
type exportEntry struct {
	Folder       string    `json:"folder"`
	DocumentID   string    `json:"document_id"`
	OriginalName string    `json:"original_name"`
	ContentType  string    `json:"content_type"`
	UploadedAt   time.Time `json:"uploaded_at"`
	Status       string    `json:"status"`
	Original     string    `json:"original,omitempty"` // file names inside the folder; empty when absent
	// OriginalMissing marks a document whose original file couldn't be read
	// when the export was made: kept in the export, but not complete.
	OriginalMissing bool   `json:"original_missing,omitempty"`
	Page            string `json:"page,omitempty"`
	Record          string `json:"record,omitempty"`
}

// exportDoc is a document ready to be written: its open original (nil when
// the file is missing) and its page and record, when it has a record.
type exportDoc struct {
	entry  exportEntry
	file   *os.File
	ext    string
	page   string
	record json.RawMessage
}

func (s *Server) handleExportPatient(w http.ResponseWriter, r *http.Request, id string) {
	p, _ := principalFromContext(r.Context())
	patient := s.loadPatient(w, r, id)
	if patient == nil {
		return
	}
	ctx := r.Context()
	docs, err := s.db.ListPatientDocuments(ctx, p.OrgID, id)
	if err != nil {
		log.Printf("export of patient %s: %v", id, err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}

	// Everything that can fail is gathered before the audit row and the
	// first byte, so a refused export sends nothing and records nothing.
	prepared := make([]*exportDoc, 0, len(docs))
	defer func() {
		for _, d := range prepared {
			if d.file != nil {
				d.file.Close()
			}
		}
	}()
	counts := map[string]any{"documents": len(docs), "originals": 0, "pages": 0, "records": 0, "missing_files": 0}
	inc := func(k string) { counts[k] = counts[k].(int) + 1 }
	for i := range docs {
		doc := &docs[i]
		d := &exportDoc{entry: exportEntry{
			Folder: fmt.Sprintf("documents/%02d", i+1), DocumentID: doc.ID, OriginalName: doc.OriginalName,
			ContentType: doc.ContentType, UploadedAt: doc.UploadedAt, Status: doc.InsightStatus,
		}}
		prepared = append(prepared, d)
		if f := s.openUpload(doc); f != nil {
			d.file, d.ext = f, strings.ToLower(filepath.Ext(doc.StoragePath))
			d.entry.Original = "original" + d.ext
			inc("originals")
		} else {
			d.entry.OriginalMissing = true
			inc("missing_files")
		}
		rec, err := s.db.GetDocumentRecord(ctx, callerOrg(ctx), doc.ID)
		if err != nil {
			log.Printf("export of patient %s: record of %s: %v", id, doc.ID, err)
			http.Error(w, "internal error", http.StatusInternalServerError)
			return
		}
		if rec == nil {
			continue // not read yet, or could not be read: the original only
		}
		// The record read once, and the listed status, for both the page and
		// record.json: a review or reprocess saved meanwhile can't make the
		// two disagree.
		if d.page, err = s.printDocumentFromRecord(ctx, rec, doc.InsightStatus); err != nil {
			exportFailed(w, id, err)
			return
		}
		if d.record, err = s.reviewedRecord(ctx, rec.Record); err != nil {
			exportFailed(w, id, err)
			return
		}
		d.entry.Page, d.entry.Record = "page.html", "record.json"
		inc("pages")
		inc("records")
	}
	summary, err := s.summaryPrintHTML(ctx, p.OrgID, id)
	if err != nil && !errors.Is(err, errNothingToPrint) {
		exportFailed(w, id, err)
		return
	}
	counts["summary"] = summary != ""

	if !s.recordAudit(w, r, with(s.patientEvent(r, actPatientExported, id), counts)) {
		return
	}
	now := s.now()
	h := w.Header()
	h.Set("Content-Type", "application/zip")
	// A generic name: the patient's name stays inside the file.
	h.Set("Content-Disposition", `attachment; filename="med-sum-export-`+now.Format("2006-01-02")+`.zip"`)
	h.Set(missingOriginalsHeader, fmt.Sprint(counts["missing_files"]))
	if err := s.writeExport(w, now, patient, prepared, summary); err != nil {
		// Too late for a status: the zip is cut short, and a cut zip doesn't open.
		log.Printf("export of patient %s: writing: %v", id, err)
	}
}

// openUpload opens a document's stored file when it is an upload in the
// uploads directory that is still there, as GET /documents/{id}/file does.
func (s *Server) openUpload(doc *db.Document) *os.File {
	if _, ok := allowedTypes[strings.ToLower(filepath.Ext(doc.StoragePath))]; !ok || !insideDir(s.uploadsDir, doc.StoragePath) {
		return nil
	}
	f, err := os.Open(doc.StoragePath)
	if err != nil {
		log.Printf("document %s: file not readable for export: %v", doc.ID, err)
		return nil
	}
	if info, err := f.Stat(); err != nil || info.IsDir() {
		f.Close()
		return nil
	}
	return f
}

func exportFailed(w http.ResponseWriter, patientID string, err error) {
	log.Printf("export of patient %s: %v", patientID, err)
	http.Error(w, "the export can't be made right now; try again shortly", http.StatusServiceUnavailable)
}

// exportReadme opens every export: what it holds, and what it no longer has.
const exportReadme = `Med-Sum export
==============

This file holds one patient's records, saved from Med-Sum %s on %s.

Once saved, it is outside Med-Sum: no audit log records who opens it,
and deleting the patient in the app does not delete it. Keep it where
patient records may be kept, and delete it when it is no longer needed.

  patient.json        the patient's details
  summary.html        the patient summary, if one was generated
  documents.json      every document: its folder, name, upload time and state
  documents/NN/       one folder per document:
    original.*          the file as it was uploaded
    page.html           the document's page, every value with its page and lines
    record.json         the record as read, with clinicians' corrections applied

A document that has not been read, or could not be read, has only its
original. A document marked "original_missing": true in documents.json
had no readable original file when this was exported, so its folder has
no original.*. Values a model read and no person checked are marked so on
each page. Med-Sum is not a medical device.
`

// writeExport writes the zip.
func (s *Server) writeExport(w io.Writer, now time.Time, patient *db.Patient, docs []*exportDoc, summary string) error {
	z := zip.NewWriter(w)
	add := func(name string, write func(io.Writer) error) error {
		f, err := z.CreateHeader(&zip.FileHeader{Name: name, Method: zip.Deflate, Modified: now})
		if err != nil {
			return err
		}
		return write(f)
	}
	text := func(name, body string) error {
		return add(name, func(f io.Writer) error { _, err := io.WriteString(f, body); return err })
	}
	jsonFile := func(name string, v any) error {
		return add(name, func(f io.Writer) error {
			enc := json.NewEncoder(f)
			enc.SetIndent("", "  ")
			return enc.Encode(v)
		})
	}

	if err := text("README.txt", fmt.Sprintf(exportReadme, s.printVersion(), now.UTC().Format("2006-01-02 15:04 UTC"))); err != nil {
		return err
	}
	if err := jsonFile("patient.json", patient); err != nil {
		return err
	}
	if summary != "" {
		if err := text("summary.html", summary); err != nil {
			return err
		}
	}
	index := make([]exportEntry, 0, len(docs))
	for _, d := range docs {
		index = append(index, d.entry)
	}
	if err := jsonFile("documents.json", index); err != nil {
		return err
	}
	for _, d := range docs {
		if d.file != nil {
			if err := add(d.entry.Folder+"/"+d.entry.Original, func(f io.Writer) error { _, err := io.Copy(f, d.file); return err }); err != nil {
				return err
			}
		}
		if d.entry.Page != "" {
			if err := text(d.entry.Folder+"/page.html", d.page); err != nil {
				return err
			}
			// Indented as stored: numbers keep their exact text.
			var pretty bytes.Buffer
			if err := json.Indent(&pretty, d.record, "", "  "); err != nil {
				return err
			}
			pretty.WriteString("\n")
			if err := add(d.entry.Folder+"/record.json", func(f io.Writer) error { _, err := pretty.WriteTo(f); return err }); err != nil {
				return err
			}
		}
	}
	return z.Close()
}
