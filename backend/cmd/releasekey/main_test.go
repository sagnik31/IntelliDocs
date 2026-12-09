package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"backend/internal/desktop"
)

func TestKeygenSignAndTheSignatureVerifies(t *testing.T) {
	dir := t.TempDir()
	keyFile := filepath.Join(dir, "release.key")
	var out strings.Builder
	if err := run([]string{"keygen", keyFile}, nil, &out); err != nil {
		t.Fatal(err)
	}
	pub, err := desktop.ParsePublicKey(out.String())
	if err != nil {
		t.Fatalf("printed %q: %v", out.String(), err)
	}
	if err := run([]string{"keygen", keyFile}, nil, &out); err == nil {
		t.Fatal("keygen overwrote a private key")
	}
	priv, _ := os.ReadFile(keyFile)
	sums := filepath.Join(dir, "SHA256SUMS")
	if err := os.WriteFile(sums, []byte(strings.Repeat("a", 64)+"  IntelliDocs-Setup-2026.12.1.exe\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	env := func(k string) string {
		if k == "INTELLIDOCS_RELEASE_KEY" {
			return string(priv)
		}
		return ""
	}
	if err := run([]string{"sign", sums}, env, &out); err != nil {
		t.Fatal(err)
	}
	data, _ := os.ReadFile(sums)
	sig, _ := os.ReadFile(sums + ".sig")
	if err := desktop.VerifyRelease(pub, data, string(sig)); err != nil {
		t.Fatal(err)
	}
	if err := desktop.VerifyRelease(pub, append(data, 'x'), string(sig)); err == nil {
		t.Fatal("a changed file verified")
	}
	if err := run([]string{"sign", sums}, func(string) string { return "" }, &out); err == nil {
		t.Fatal("signed without a key")
	}
}
