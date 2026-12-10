package migrate

import (
	"context"
	"path/filepath"
	"testing"
)

// Migration 0010 renames the invoice pack the finance pack in a database
// an earlier release left: its folders, the records it built and the runs
// that read them name the new pack, a run's recorded pack version stays,
// and the medical rows are left as they were.
func TestTheFinanceRenameReachesStoredFoldersRecordsAndRuns(t *testing.T) {
	files := mustLoad(t, filepath.Join(repoDB(t), "migrations"))
	conn := throwaway(t)
	ctx := context.Background()
	if _, err := Run(ctx, conn, before(files, 10), nil); err != nil {
		t.Fatalf("migrate to 0009: %v", err)
	}
	// A folder with one invoice, its record and its run, and a patient's
	// document with its own; the organisation, users and patient they
	// would belong to are left out: foreign keys are not checked in
	// replica mode.
	if _, err := conn.Exec(ctx, `
SET session_replication_role = replica;
INSERT INTO cases (id, org_id, domain, name)
VALUES ('00000000-0000-0000-0000-0000000000c1', gen_random_uuid(), 'invoices', 'Office');
INSERT INTO documents (id, case_id, original_name, content_type, storage_path)
VALUES ('00000000-0000-0000-0000-0000000000d1', '00000000-0000-0000-0000-0000000000c1', 'a.pdf', 'application/pdf', '/x/a.pdf');
INSERT INTO documents (id, patient_id, original_name, content_type, storage_path)
VALUES ('00000000-0000-0000-0000-0000000000d2', gen_random_uuid(), 'b.pdf', 'application/pdf', '/x/b.pdf');
INSERT INTO pipeline_runs (document_id, graph_version, pack, pack_version)
VALUES ('00000000-0000-0000-0000-0000000000d1', 'g', 'invoices', 'invoices-1'),
       ('00000000-0000-0000-0000-0000000000d2', 'g', 'medical', NULL);
INSERT INTO document_records (document_id, schema_version, record)
VALUES ('00000000-0000-0000-0000-0000000000d1', 1, '{"schema_version": 1, "domain": "invoices", "line_items": []}'),
       ('00000000-0000-0000-0000-0000000000d2', 1, '{"schema_version": 1, "results": []}');
SET session_replication_role = DEFAULT;`); err != nil {
		t.Fatal(err)
	}
	// Migration 0020 deletes the old model's rows; the rename is checked
	// on the migrations before it.
	if _, err := Run(ctx, conn, before(files, oldModelRetired), nil); err != nil {
		t.Fatalf("upgrade: %v", err)
	}

	var domain string
	if err := conn.QueryRow(ctx, `SELECT domain FROM cases`).Scan(&domain); err != nil || domain != "finance" {
		t.Errorf("case domain after the upgrade: %q (%v), want finance", domain, err)
	}
	var invoice, medical string
	if err := conn.QueryRow(ctx, `SELECT record::text FROM document_records WHERE document_id = '00000000-0000-0000-0000-0000000000d1'`).Scan(&invoice); err != nil {
		t.Fatal(err)
	}
	if invoice != `{"domain": "finance", "line_items": [], "schema_version": 1}` {
		t.Errorf("invoice record after the upgrade: %s", invoice)
	}
	if err := conn.QueryRow(ctx, `SELECT record::text FROM document_records WHERE document_id = '00000000-0000-0000-0000-0000000000d2'`).Scan(&medical); err != nil {
		t.Fatal(err)
	}
	if medical != `{"results": [], "schema_version": 1}` {
		t.Errorf("medical record after the upgrade: %s", medical)
	}
	rows, err := conn.Query(ctx, `SELECT pack || ' ' || coalesce(pack_version, '-') FROM pipeline_runs ORDER BY 1`)
	if err != nil {
		t.Fatal(err)
	}
	var runs []string
	for rows.Next() {
		var s string
		if err := rows.Scan(&s); err != nil {
			t.Fatal(err)
		}
		runs = append(runs, s)
	}
	if len(runs) != 2 || runs[0] != "finance invoices-1" || runs[1] != "medical -" {
		t.Errorf("runs after the upgrade: %v", runs)
	}
	// The old domain can't be stored again.
	if _, err := conn.Exec(ctx, `SET session_replication_role = replica;
INSERT INTO cases (org_id, domain, name) VALUES (gen_random_uuid(), 'invoices', 'X')`); err == nil {
		t.Error("a case of the old domain was stored after the upgrade")
	}
}

// oldModelRetired is the migration that drops patients and cases.
const oldModelRetired = 20

// before is the migrations numbered below version.
func before(files []File, version int) []File {
	var out []File
	for _, f := range files {
		if f.Version < version {
			out = append(out, f)
		}
	}
	return out
}
