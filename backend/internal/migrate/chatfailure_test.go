package migrate

import (
	"context"
	"path/filepath"
	"testing"
)

// Migration 0009 renames the chat's failure for a reply that names someone
// outside the scope in turns an earlier release stored, and leaves every
// other failure as it was.
func TestTheChatFailureRenameReachesStoredTurns(t *testing.T) {
	files := mustLoad(t, filepath.Join(repoDB(t), "migrations"))
	var before []File
	for _, f := range files {
		if f.Version < 9 {
			before = append(before, f)
		}
	}
	conn := throwaway(t)
	ctx := context.Background()
	if _, err := Run(ctx, conn, before, nil); err != nil {
		t.Fatalf("migrate to 0008: %v", err)
	}
	// The turns alone, without the conversation, patient and owner they
	// would belong to: foreign keys are not checked in replica mode.
	if _, err := conn.Exec(ctx, `
SET session_replication_role = replica;
INSERT INTO chat_turns (conversation_id, seq, question, status, answer, ended_at, failure)
VALUES (gen_random_uuid(), 1, 'q', 'failed', NULL, now(), 'names_other_patient'),
       (gen_random_uuid(), 1, 'q', 'failed', NULL, now(), 'unknown_number'),
       (gen_random_uuid(), 1, 'q', 'answered', 'a', now(), NULL);
SET session_replication_role = DEFAULT;`); err != nil {
		t.Fatal(err)
	}
	if _, err := Run(ctx, conn, files, nil); err != nil {
		t.Fatalf("upgrade: %v", err)
	}
	rows, err := conn.Query(ctx, `SELECT coalesce(failure, '-') FROM chat_turns ORDER BY 1`)
	if err != nil {
		t.Fatal(err)
	}
	var got []string
	for rows.Next() {
		var s string
		if err := rows.Scan(&s); err != nil {
			t.Fatal(err)
		}
		got = append(got, s)
	}
	want := []string{"-", "names_outside_scope", "unknown_number"}
	if len(got) != len(want) || got[0] != want[0] || got[1] != want[1] || got[2] != want[2] {
		t.Errorf("failures after the upgrade: %v, want %v", got, want)
	}
}
