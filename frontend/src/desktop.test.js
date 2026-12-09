import { test } from "node:test";
import assert from "node:assert/strict";
import {
  NOTICE_KEY,
  anyUnevaluated,
  buildStatus,
  hashWithoutLaunch,
  launchTokenFromHash,
  markNoticeSeen,
  noticeSeen,
  shortDigest,
} from "./desktop.js";

test("the launch token comes from the fragment only", () => {
  assert.equal(launchTokenFromHash("#launch=abc123"), "abc123");
  assert.equal(launchTokenFromHash("launch=abc123"), "abc123");
  assert.equal(launchTokenFromHash("#token=setup&launch=x_y-z"), "x_y-z");
  assert.equal(launchTokenFromHash(""), "");
  assert.equal(launchTokenFromHash(undefined), "");
  assert.equal(launchTokenFromHash("#token=setup"), "");
});

test("the token is taken out of the address after use", () => {
  assert.equal(hashWithoutLaunch("#launch=abc"), "");
  assert.equal(hashWithoutLaunch("#launch=abc&page=2"), "#page=2");
  assert.equal(hashWithoutLaunch(""), "");
});

function memoryStorage() {
  const data = new Map();
  return { getItem: (k) => data.get(k) ?? null, setItem: (k, v) => data.set(k, v), data };
}

test("the first-run notice is shown until acknowledged", () => {
  const storage = memoryStorage();
  assert.equal(noticeSeen(storage), false);
  markNoticeSeen(storage);
  assert.equal(noticeSeen(storage), true);
  assert.equal(storage.data.get(NOTICE_KEY), "seen");
});

test("blocked storage shows the notice and never throws", () => {
  const blocked = {
    getItem() {
      throw new Error("SecurityError");
    },
    setItem() {
      throw new Error("SecurityError");
    },
  };
  assert.equal(noticeSeen(blocked), false);
  markNoticeSeen(blocked);
  assert.equal(noticeSeen(null), false);
});

test("each model's build is described, never hidden", () => {
  assert.equal(buildStatus({ installed: false }).label, "Not installed");
  assert.equal(buildStatus({ installed: true, evaluated_build: true }).label, "The evaluated build");
  assert.equal(buildStatus({ installed: true, evaluated_build: false }).label, "Not the evaluated build");
  assert.equal(buildStatus({ installed: true, evaluated_build: null }).label, "Evaluated build not known");
  assert.equal(buildStatus(undefined).label, "Not installed");
});

test("a build the evals didn't measure is noticed", () => {
  assert.equal(anyUnevaluated([{ installed: true, evaluated_build: true }]), false);
  assert.equal(anyUnevaluated([{ installed: false, evaluated_build: false }]), false);
  assert.equal(anyUnevaluated([{ installed: true, evaluated_build: true }, { installed: true, evaluated_build: false }]), true);
  assert.equal(anyUnevaluated(undefined), false);
});

test("digests are shortened for reading", () => {
  assert.equal(shortDigest("sha256:d8b0f5e9760cd1682034"), "d8b0f5e9760c");
  assert.equal(shortDigest("d8b0f5e9760cd1682034"), "d8b0f5e9760c");
  assert.equal(shortDigest(null), "");
});

test("the window is asked for the status page; a browser tab has none", async () => {
  const { askWindowForStatus } = await import("./desktop.js");
  const posted = [];
  const win = { chrome: { webview: { postMessage: (m) => posted.push(m) } } };
  assert.equal(askWindowForStatus({}), false);
  assert.equal(askWindowForStatus(win), true);
  assert.deepEqual(posted, ["intellidocs:status"]);
});

test("Check for updates asks the app's window, and only it", async () => {
  const { askWindowForUpdates } = await import("./desktop.js");
  const posted = [];
  const win = { chrome: { webview: { postMessage: (m) => posted.push(m) } } };
  assert.equal(askWindowForUpdates({}), false);
  assert.equal(askWindowForUpdates(win), true);
  assert.deepEqual(posted, ["intellidocs:updates"]);
});

test("only the app's own window is asked to sign in again, once", async () => {
  const { appWindow, askWindowToSignIn, resetSignInAsked, signInMessage } = await import("./desktop.js");
  assert.equal(appWindow({}), null);
  assert.equal(appWindow(undefined), null);
  const posted = [];
  const win = { chrome: { webview: { postMessage: (m) => posted.push(m) } } };
  assert.ok(appWindow(win));
  assert.equal(signInMessage("/patients/p1"), "intellidocs:sign-in /patients/p1");
  assert.equal(signInMessage("//evil.example"), "intellidocs:sign-in /");
  resetSignInAsked();
  assert.equal(askWindowToSignIn({}, "/x"), false);
  assert.equal(askWindowToSignIn(win, "/patients"), true);
  assert.equal(askWindowToSignIn(win, "/patients"), false);
  assert.deepEqual(posted, ["intellidocs:sign-in /patients"]);
});
