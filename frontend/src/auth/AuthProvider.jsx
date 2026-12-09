// src/auth/AuthProvider.jsx
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  desktopLaunch,
  fetchMe,
  fetchMode,
  login as apiLogin,
  logout as apiLogout,
  onUnauthorized,
} from "../api/client.js";
import { hashWithoutLaunch, launchTokenFromHash } from "../desktop.js";
import { AuthContext } from "./context.js";
import { unauthorizedChecks } from "./unauthorized.js";

const SIGNED_OUT = { status: "out", user: null };

// Tells the browser's other tabs, which share the session cookie, that the
// login changed: "in" or "out".
const CHANNEL = "intellidocs-auth";

// The same account again keeps the same object, so nothing reloads.
function signedIn(prev, user) {
  if (prev.status === "in" && JSON.stringify(prev.user) === JSON.stringify(user)) return prev;
  return { status: "in", user };
}

// The desktop launcher opens /#launch=<token>. The token is taken out of
// the address at once, so a reload or the history can't send it again, and
// sent once per page load (React's development mode runs effects twice).
let launchSent = null;

function sendLaunchToken() {
  if (launchSent) return launchSent;
  const token = launchTokenFromHash(window.location.hash);
  if (!token) return (launchSent = Promise.resolve(null));
  const { pathname, search } = window.location;
  window.history.replaceState(window.history.state, "", pathname + search + hashWithoutLaunch(window.location.hash));
  launchSent = desktopLaunch(token).then(
    () => null,
    (err) => err.message || "Signing in failed."
  );
  return launchSent;
}

// Holds the logged-in account. The session itself is an HttpOnly cookie,
// so the only way to know whether one exists is to ask the API.
function AuthProvider({ children }) {
  const [state, setState] = useState({ status: "loading", user: null });
  // "desktop" or "standard" (GET /auth/mode); null until known.
  const [mode, setMode] = useState(null);
  // Why the launcher's sign-in failed, for the login page.
  const [launchError, setLaunchError] = useState("");
  // Counts logins and logouts: a check sent before one says nothing after it.
  const changes = useRef(0);
  const channel = useRef(null);

  // The status as a 401 finds it (the handler outlives each render).
  const status = useRef(state.status);
  useEffect(() => {
    status.current = state.status;
  }, [state.status]);

  // `background`: a check the app makes on its own, which is not activity.
  // `keepOnError`: an unreachable API leaves things as they are.
  const refresh = useCallback(async ({ background = false, keepOnError = false } = {}) => {
    const asked = changes.current;
    let user = null;
    try {
      user = await fetchMe({ background });
    } catch {
      // The API is unreachable; treat it as logged out so the login page
      // can show the error when the user tries.
      if (keepOnError) return;
    }
    if (asked !== changes.current) return;
    // A check that found no session is known to the 401 handler at once, not
    // after the next render, so a 401 that came during it starts no second
    // check (a logout under way is left alone either way: both are ignored).
    if (!user) status.current = "out";
    setState((prev) => {
      if (!user) return SIGNED_OUT;
      // A logout that is not finished is not undone by its session still
      // being alive.
      if (prev.status === "leaving" || prev.status === "leave_failed") return prev;
      return signedIn(prev, user);
    });
  }, []);

  useEffect(() => {
    let live = true;
    (async () => {
      const found = await fetchMode().catch(() => "standard");
      if (!live) return;
      setMode(found);
      if (found === "desktop") {
        const failed = await sendLaunchToken();
        if (!live) return;
        if (failed) setLaunchError(failed);
        changes.current += 1;
      }
      refresh();
    })();
    return () => {
      live = false;
    };
  }, [refresh]);

  const signOutHere = useCallback(() => {
    changes.current += 1;
    setState(SIGNED_OUT);
  }, []);

  // A 401 means the session a request carried is gone (expired, logged out
  // elsewhere, account disabled), but that request may have been sent
  // before a new login. So a 401 checks the session, one check at a time
  // however many 401s come, and only a check that finds none signs out
  // (refresh). An API that can't be reached leaves things as they are.
  useEffect(() => {
    const handle = unauthorizedChecks(
      () => refresh({ background: true, keepOnError: true }),
      () => status.current
    );
    return onUnauthorized(() => {
      handle();
    });
  }, [refresh]);

  // A logout in another tab ends this one's session too, and a login there
  // may be someone else's. A tab that missed it checks when it is shown.
  useEffect(() => {
    const check = () => {
      if (document.visibilityState === "visible") refresh({ background: true, keepOnError: true });
    };
    document.addEventListener("visibilitychange", check);
    window.addEventListener("focus", check);
    if (typeof BroadcastChannel !== "undefined") {
      channel.current = new BroadcastChannel(CHANNEL);
      channel.current.onmessage = (e) => {
        if (e.data === "out") signOutHere();
        else {
          changes.current += 1;
          refresh({ background: true });
        }
      };
    }
    return () => {
      document.removeEventListener("visibilitychange", check);
      window.removeEventListener("focus", check);
      channel.current?.close();
      channel.current = null;
    };
  }, [refresh, signOutHere]);

  const login = useCallback(async (email, password) => {
    const user = await apiLogin(email, password);
    changes.current += 1;
    setState({ status: "in", user });
    channel.current?.postMessage("in");
    return user;
  }, []);

  // Hides everything at once ("leaving"), but is signed out only when the
  // API has ended the session. Until then the cookie still works, so a
  // failure is shown ("leave_failed") with a way to try again. Resolves to
  // whether the session ended.
  const logout = useCallback(async () => {
    changes.current += 1;
    setState({ status: "leaving", user: null });
    try {
      await apiLogout();
    } catch {
      setState({ status: "leave_failed", user: null });
      return false;
    }
    signOutHere();
    channel.current?.postMessage("out");
    return true;
  }, [signOutHere]);

  const desktop = mode === "desktop";
  const value = useMemo(
    () => ({ ...state, login, logout, refresh, desktop, launchError }),
    [state, login, logout, refresh, desktop, launchError]
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export default AuthProvider;
