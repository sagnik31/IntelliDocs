// src/desktop.js
//
// The desktop app's variant of the frontend, as plain functions so Node's
// test runner covers them (desktop.test.js). In the desktop build
// (GET /auth/mode says "desktop") there is one owner account, signed in by
// the launcher instead of a password, so the password pages and the Staff
// page don't apply. See docs/adr/0014-desktop-release.md.

import { safeNext } from "./auth/links.js";

// What every page that would ask for a password says instead.
export const REOPEN =
  "IntelliDocs signs you in when you open it. Open it again from its tray icon (Open IntelliDocs) or from the Start menu.";

// The launch token the launcher put in the URL's fragment
// (/#launch=<token>), which browsers never send to a server; "" when there
// is none.
export function launchTokenFromHash(hash) {
  const params = new URLSearchParams((hash || "").replace(/^#/, ""));
  return params.get("launch") || "";
}

// The fragment without the launch token, so it can't be bookmarked, shared
// or reused from the history: "" when nothing else was in it.
export function hashWithoutLaunch(hash) {
  const params = new URLSearchParams((hash || "").replace(/^#/, ""));
  params.delete("launch");
  const rest = params.toString();
  return rest ? `#${rest}` : "";
}

// The first-run notice is shown until it is acknowledged once, per browser.
// Its key carries a version, so a changed notice is shown again.
export const NOTICE_KEY = "intellidocs.desktop.notice.v2";

export function noticeSeen(storage) {
  try {
    return storage?.getItem(NOTICE_KEY) === "seen";
  } catch {
    return false; // storage blocked: show it, every time
  }
}

export function markNoticeSeen(storage) {
  try {
    storage?.setItem(NOTICE_KEY, "seen");
  } catch {
    // nothing to keep it in; it shows again next time
  }
}

// What the Settings page says of one model from GET /models: whether Ollama
// has it, and whether its build is the one the evals measured. A different
// build is shown, never blocked.
export function buildStatus(model) {
  if (!model?.installed) return { label: "Not installed", tone: "bad" };
  if (model.evaluated_build === true) return { label: "The evaluated build", tone: "good" };
  if (model.evaluated_build === false) {
    return { label: "Not the evaluated build", tone: "warn" };
  }
  return { label: "Evaluated build not known", tone: "warn" };
}

// Whether any installed model is a build the evals didn't measure: the
// notice and the Settings page say so.
export function anyUnevaluated(models) {
  return (models || []).some((m) => m?.installed && m.evaluated_build === false);
}

// A digest as people compare them: its first 12 characters.
export function shortDigest(digest) {
  if (!digest) return "";
  return digest.replace(/^sha256:/, "").slice(0, 12);
}

// The app's own window (WebView2, ADR 0014) gives its pages
// chrome.webview; a browser tab has none.
export function appWindow(win) {
  return win?.chrome?.webview ?? null;
}

// What a page in the window posts when its session has ended: the
// launcher signs the window in again and shows `next`. Only the launcher
// can mint a launch token (it holds the internal token), so the page asks.
export const SIGN_IN_MESSAGE = "intellidocs:sign-in";

export function signInMessage(next) {
  return `${SIGN_IN_MESSAGE} ${safeNext(next)}`;
}

// Asks the window once per page load, so a launcher that can't sign it in
// (the API stopped) doesn't make the page ask again and again. True when
// it asked.
let asked = false;

export function askWindowToSignIn(win, next) {
  const webview = appWindow(win);
  if (!webview || asked) return false;
  asked = true;
  webview.postMessage(signInMessage(next));
  return true;
}

// What a page in the window posts to show the launcher's status page
// (backups, models, Quit): only the launcher knows its address and key.
export const STATUS_MESSAGE = "intellidocs:status";

export function askWindowForStatus(win) {
  const webview = appWindow(win);
  if (!webview) return false;
  webview.postMessage(STATUS_MESSAGE);
  return true;
}

// What Settings' Check for updates posts: the launcher checks GitHub for a
// newer release and shows its status page's Updates section, where it can
// be installed (docs/adr/0016-updates-from-the-app.md). The app's own
// server never goes online.
export const UPDATES_MESSAGE = "intellidocs:updates";

export function askWindowForUpdates(win) {
  const webview = appWindow(win);
  if (!webview) return false;
  webview.postMessage(UPDATES_MESSAGE);
  return true;
}

// For the tests.
export function resetSignInAsked() {
  asked = false;
}
