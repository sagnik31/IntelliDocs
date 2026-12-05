// src/auth/unauthorized.js
//
// What the app does when the API answers 401. A 401 says the session a
// request carried is gone, but a request sent before a new login can come
// back after it, and that 401 says nothing about the new session. So a 401
// never signs out by itself: it starts a check of the session (GET
// /auth/me), and only a check that finds no session signs out
// (AuthProvider's refresh). A burst of 401s makes one check at a time: a
// 401 that comes while a check is running asks for one more check after
// it, never a second one at once. Plain JavaScript, so Node's test runner
// can test it (unauthorized.test.js).

// What a 401 does, given the app's sign-in status and whether a check is
// running:
// - "ignore": signed out already, still finding out at start-up (that
//   first check is running), or logging out (a logout under way is never
//   undone or hurried by a 401);
// - "again": a check is running; check once more when it is done;
// - "check": start a check.
export function unauthorizedAction({ status, checking }) {
  if (status !== "in") return "ignore";
  return checking ? "again" : "check";
}

// One check at a time for a stream of 401s. `check` is an async function
// that checks the session (and signs out if there is none); `status` gives
// the current sign-in status when a 401 comes. Returns the handler for each
// 401, which answers the action it took.
export function unauthorizedChecks(check, status) {
  let checking = false;
  let again = false;

  async function run() {
    checking = true;
    try {
      do {
        again = false;
        try {
          await check();
        } catch {
          // A failed check leaves things as they are; the next 401 asks again.
        }
      } while (again && status() === "in");
    } finally {
      checking = false;
      again = false;
    }
  }

  return function onUnauthorized() {
    const action = unauthorizedAction({ status: status(), checking });
    if (action === "check") run();
    else if (action === "again") again = true;
    return action;
  };
}
