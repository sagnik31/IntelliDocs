package main

import (
	"bytes"
	"image/png"
	"strings"
	"testing"

	"backend/internal/desktop/webview"
)

func TestParseFlags(t *testing.T) {
	f, err := parseFlags([]string{"--data-dir", `C:\d`, "--no-browser", "--ollama-exe=none", "--selftest"})
	if err != nil || f.dataDir != `C:\d` || !f.noBrowser || f.ollamaExe != "none" || !f.selftest {
		t.Fatalf("%+v %v", f, err)
	}
	if _, err := parseFlags([]string{"--bogus"}); err == nil {
		t.Fatal("an unknown flag was accepted")
	}
	if _, err := parseFlags([]string{"extra"}); err == nil {
		t.Fatal("a stray argument was accepted")
	}
	if f, _ := parseFlags(nil); f.dataDir != "" || f.noBrowser || f.selftest {
		t.Fatalf("defaults %+v", f)
	}
}

func TestANotificationsClickOpensItsPage(t *testing.T) {
	f, err := parseFlags([]string{"intellidocs:open?path=%2Finsights%2Fd-1"})
	if err != nil || f.open != "/insights/d-1" {
		t.Fatalf("%+v %v", f, err)
	}
	if _, err := parseFlags([]string{"intellidocs:open?path=/x", "--selftest"}); err == nil {
		t.Fatal("a click with flags was accepted")
	}
}

func TestInstanceNameIsPerDataFolder(t *testing.T) {
	a, b := instanceName(`C:\Users\x\AppData\Local\IntelliDocs`), instanceName(`c:\users\X\appdata\local\intellidocs`)
	if a != b {
		t.Fatalf("case changed the name: %q %q", a, b)
	}
	if a == instanceName(`D:\tmp\intellidocs-data`) || strings.ContainsAny(a, `\:`) {
		t.Fatalf("name %q", a)
	}
}

func TestDesktopIconSizes(t *testing.T) {
	for _, want := range []int{16, 20, 24, 28, 32, 40, 48, 64, 96, 128, 256} {
		data, got, err := webview.IconImage(icon, want)
		if err != nil || got != want {
			t.Fatalf("requested %d px, got %d px: %v", want, got, err)
		}
		img, err := png.Decode(bytes.NewReader(data))
		if err != nil {
			t.Fatalf("%d px: %v", want, err)
		}
		if b := img.Bounds(); b.Dx() != want || b.Dy() != want {
			t.Errorf("%d px: wrong dimensions %v", want, b)
		}
	}
}

func TestReplayTakesOneStepIDAndTheDataFolder(t *testing.T) {
	f, step, err := parseReplay([]string{"--data-dir", `D:\x`, "3f1e"})
	if err != nil || step != "3f1e" || f.dataDir != `D:\x` {
		t.Errorf("parseReplay = %+v, %q, %v", f, step, err)
	}
	for _, bad := range [][]string{{}, {"a", "b"}, {"--live", "a"}} {
		if _, _, err := parseReplay(bad); err == nil {
			t.Errorf("%v accepted", bad)
		}
	}
}

func TestUpgradeFromGoesWithTheSelfTestInATemporaryFolder(t *testing.T) {
	f, err := parseFlags([]string{"--selftest", "--upgrade-from", `C:\repo\db\upgrade-fixtures\0001_baseline.sql`})
	if err != nil || !f.selftest || f.upgradeFrom == "" {
		t.Fatalf("got %+v, %v", f, err)
	}
	if _, err := parseFlags([]string{"--upgrade-from", "x.sql"}); err == nil {
		t.Error("--upgrade-from without --selftest was accepted")
	}
	if _, err := parseFlags([]string{"--selftest", "--data-dir", `C:\d`, "--upgrade-from", "x.sql"}); err == nil {
		t.Error("--upgrade-from with --data-dir was accepted: it would seed a folder the person may use")
	}
}
