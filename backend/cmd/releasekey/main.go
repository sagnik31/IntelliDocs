// Command releasekey makes and uses the key that signs IntelliDocs's releases,
// so the desktop app installs only an update this project published.
// See docs/adr/0016-updates-from-the-app.md.
//
//	releasekey keygen <private-key-file>   write a new private key to the file (never overwriting one)
//	                                       and print its public key, for internal/desktop/update_key.txt
//	releasekey sign <file>                 write <file>.sig with the private key in $INTELLIDOCS_RELEASE_KEY
//	releasekey verify <file>               check <file>.sig against the public key this build carries
package main

import (
	"crypto/ed25519"
	"crypto/rand"
	"encoding/base64"
	"errors"
	"fmt"
	"io"
	"os"

	"backend/internal/desktop"
)

func main() {
	if err := run(os.Args[1:], os.Getenv, os.Stdout); err != nil {
		fmt.Fprintln(os.Stderr, "releasekey:", err)
		os.Exit(1)
	}
}

func run(args []string, getenv func(string) string, out io.Writer) error {
	if len(args) != 2 {
		return errors.New("usage: releasekey keygen <private-key-file> | sign <file> | verify <file>")
	}
	switch args[0] {
	case "keygen":
		pub, priv, err := ed25519.GenerateKey(rand.Reader)
		if err != nil {
			return err
		}
		f, err := os.OpenFile(args[1], os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o600)
		if err != nil {
			return err
		}
		_, err = f.WriteString(base64.StdEncoding.EncodeToString(priv.Seed()) + "\n")
		if cerr := f.Close(); err == nil {
			err = cerr
		}
		if err != nil {
			return err
		}
		_, err = fmt.Fprintln(out, base64.StdEncoding.EncodeToString(pub))
		return err
	case "sign":
		key := getenv("INTELLIDOCS_RELEASE_KEY")
		if key == "" {
			return errors.New("INTELLIDOCS_RELEASE_KEY is not set")
		}
		priv, err := desktop.ParsePrivateKey(key)
		if err != nil {
			return err
		}
		data, err := os.ReadFile(args[1])
		if err != nil {
			return err
		}
		return os.WriteFile(args[1]+".sig", []byte(desktop.SignRelease(priv, data)), 0o644)
	case "verify":
		pub := desktop.ReleaseKey()
		if pub == nil {
			return errors.New("this build has no public key in internal/desktop/update_key.txt")
		}
		data, err := os.ReadFile(args[1])
		if err != nil {
			return err
		}
		sig, err := os.ReadFile(args[1] + ".sig")
		if err != nil {
			return err
		}
		if err := desktop.VerifyRelease(pub, data, string(sig)); err != nil {
			return err
		}
		_, err = fmt.Fprintln(out, "ok: "+args[1]+" is signed by the key in update_key.txt")
		return err
	}
	return fmt.Errorf("unknown command %q", args[0])
}
