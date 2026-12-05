package httpapi

import (
	"fmt"
	"log"
	"os"
	"runtime"
)

// PrepareUploadsDir creates the uploads directory readable only by the
// service's own account, and narrows one left wider by an earlier version.
// Uploaded originals are patient documents: other local accounts must not
// read them. On Windows the profile's ACLs do this and modes are not used.
// See docs/adr/0008-patient-data-protection.md.
func PrepareUploadsDir(dir string) error {
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return err
	}
	if runtime.GOOS == "windows" {
		return nil
	}
	fi, err := os.Stat(dir)
	if err != nil {
		return err
	}
	if fi.Mode().Perm()&0o077 != 0 {
		if err := os.Chmod(dir, 0o700); err != nil {
			return fmt.Errorf("narrow the uploads directory: %w", err)
		}
		log.Printf("uploads directory was readable by other accounts (mode %o); narrowed to 0700", fi.Mode().Perm())
	}
	return nil
}
