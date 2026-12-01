package desktop

import (
	"crypto/ed25519"
	_ "embed"
	"encoding/base64"
	"errors"
	"fmt"
	"strings"
)

// A release's SHA256SUMS is signed with the project's Ed25519 key, and the
// launcher checks the signature with the public key it was built with
// before it trusts any checksum in it. See
// docs/adr/0016-updates-from-the-app.md.

//go:embed update_key.txt
var updateKeyFile string

// ReleaseKey is the public key this build checks updates against, or nil
// when it was built without one.
func ReleaseKey() ed25519.PublicKey {
	k, err := ParsePublicKey(updateKeyFile)
	if err != nil {
		return nil
	}
	return k
}

// ParsePublicKey reads a public key file: lines starting with # are
// comments, and the one other line is the key in base64. An empty file
// (comments only) is an error.
func ParsePublicKey(text string) (ed25519.PublicKey, error) {
	var key string
	for _, line := range strings.Split(text, "\n") {
		line = strings.TrimSpace(line)
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		if key != "" {
			return nil, errors.New("more than one key")
		}
		key = line
	}
	if key == "" {
		return nil, errors.New("no key")
	}
	b, err := base64.StdEncoding.DecodeString(key)
	if err != nil || len(b) != ed25519.PublicKeySize {
		return nil, errors.New("not an Ed25519 public key in base64")
	}
	return ed25519.PublicKey(b), nil
}

// ParsePrivateKey reads a private key: the 32-byte seed in base64.
func ParsePrivateKey(text string) (ed25519.PrivateKey, error) {
	b, err := base64.StdEncoding.DecodeString(strings.TrimSpace(text))
	if err != nil || len(b) != ed25519.SeedSize {
		return nil, errors.New("not an Ed25519 private key (a 32-byte seed in base64)")
	}
	return ed25519.NewKeyFromSeed(b), nil
}

// SignRelease is the signature file's text for data.
func SignRelease(priv ed25519.PrivateKey, data []byte) string {
	return base64.StdEncoding.EncodeToString(ed25519.Sign(priv, data)) + "\n"
}

// VerifyRelease checks a signature file's text over data.
func VerifyRelease(pub ed25519.PublicKey, data []byte, sig string) error {
	if len(pub) != ed25519.PublicKeySize {
		return errors.New("no key to check the signature with")
	}
	b, err := base64.StdEncoding.DecodeString(strings.TrimSpace(sig))
	if err != nil || len(b) != ed25519.SignatureSize {
		return errors.New("the signature is unreadable")
	}
	if !ed25519.Verify(pub, data, b) {
		return errors.New("the signature doesn't match the project's key")
	}
	return nil
}

// SumFor is the SHA-256 that a SHA256SUMS file gives for name, in lower
// case: lines of "<64 hex digits>  <name>" (or " *<name>").
func SumFor(sums, name string) (string, error) {
	for _, line := range strings.Split(sums, "\n") {
		line = strings.TrimRight(line, "\r")
		hash, file, ok := strings.Cut(line, " ")
		if !ok {
			continue
		}
		file = strings.TrimPrefix(strings.TrimLeft(file, " "), "*")
		if file != name {
			continue
		}
		hash = strings.ToLower(hash)
		if len(hash) != 64 || strings.Trim(hash, "0123456789abcdef") != "" {
			return "", fmt.Errorf("the checksum for %s is unreadable", name)
		}
		return hash, nil
	}
	return "", fmt.Errorf("SHA256SUMS has no checksum for %s", name)
}
