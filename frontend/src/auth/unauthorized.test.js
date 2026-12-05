// Run with `npm test`.
import { test } from "node:test";
import assert from "node:assert/strict";
import { unauthorizedAction, unauthorizedChecks } from "./unauthorized.js";

test("a 401 while signed in starts a check, never a sign-out", () => {
  assert.equal(unauthorizedAction({ status: "in", checking: false }), "check");
});

test("a 401 while a check runs asks for one more check after it", () => {
  assert.equal(unauthorizedAction({ status: "in", checking: true }), "again");
});

test("a 401 is ignored when signed out, starting up or logging out", () => {
  for (const status of ["out", "loading", "leaving", "leave_failed"]) {
    for (const checking of [false, true]) {
      assert.equal(unauthorizedAction({ status, checking }), "ignore", status);
    }
  }
});

// A check that waits until the test lets it finish.
function gatedCheck() {
  const calls = [];
  const check = () =>
    new Promise((resolve) => {
      calls.push(resolve);
    });
  return { check, calls };
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

test("a burst of 401s makes one check at a time, and one more after it", async () => {
  const { check, calls } = gatedCheck();
  const handle = unauthorizedChecks(check, () => "in");
  assert.equal(handle(), "check");
  assert.deepEqual([handle(), handle(), handle()], ["again", "again", "again"]);
  await tick();
  assert.equal(calls.length, 1); // never two at once
  calls[0]();
  await tick();
  assert.equal(calls.length, 2); // the burst asked for one more, not three
  calls[1]();
  await tick();
  assert.equal(calls.length, 2);
  assert.equal(handle(), "check"); // done: the next 401 starts a new check
});

test("no check follows once the first one signed out", async () => {
  let status = "in";
  const { check, calls } = gatedCheck();
  const handle = unauthorizedChecks(check, () => status);
  handle();
  handle(); // "again"
  status = "out"; // the running check found no session
  calls[0]();
  await tick();
  assert.equal(calls.length, 1);
  assert.equal(handle(), "ignore");
});

test("a check that fails leaves the next 401 free to check again", async () => {
  let n = 0;
  const handle = unauthorizedChecks(async () => {
    n += 1;
    throw new Error("unreachable");
  }, () => "in");
  assert.equal(handle(), "check");
  await tick();
  assert.equal(handle(), "check");
  await tick();
  assert.equal(n, 2);
});
