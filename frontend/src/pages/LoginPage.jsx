// src/pages/LoginPage.jsx
import React, { useEffect, useState } from "react";
import { Navigate, useLocation, useNavigate } from "react-router";
import { useAuth } from "../auth/context.js";
import { safeNext } from "../auth/links.js";
import ReopenNotice from "../components/ReopenNotice.jsx";
import { askWindowToSignIn } from "../desktop.js";

export const inputClass =
  "w-full border rounded-md px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-focus";

function LoginPage() {
  const { status, login, desktop, launchError } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  // Where RequireAuth sent the user from (?next=), if anywhere.
  const from = safeNext(new URLSearchParams(location.search).get("next"));
  // In the app's own window a session that ended (its 12 hours, or the API
  // restarted) is signed in again by the launcher, unasked.
  const [renewing, setRenewing] = useState(false);
  useEffect(() => {
    if (desktop && status === "out" && !launchError && askWindowToSignIn(window, from)) setRenewing(true);
  }, [desktop, status, launchError, from]);

  if (status === "in") {
    return <Navigate to={from} replace />;
  }
  // The desktop app has no password: it signs its owner in when opened.
  if (desktop) {
    return (
      <ReopenNotice
        title={status === "loading" || renewing ? "Signing in..." : "You are signed out"}
        error={launchError}
      />
    );
  }

  async function handleLogin(e) {
    e.preventDefault();
    setError("");
    if (!email || !password) {
      setError("Enter your email and password.");
      return;
    }
    setLoading(true);
    try {
      await login(email, password);
      navigate(from, { replace: true });
    } catch (err) {
      setError(err.message || "Login failed. Please try again.");
      setPassword("");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="bg-surface rounded-lg border border-line shadow-card p-6 max-w-md">
      <h1 className="text-xl font-semibold mb-2">Log in</h1>
      <p className="text-sm text-muted mb-4">
        For your organisation&apos;s staff. Your administrator creates your account and gives
        you a link to set your password.
      </p>

      {error && (
        <div
          role="alert"
          className="mb-3 text-sm text-danger bg-danger-soft border border-danger-line rounded-md px-3 py-2"
        >
          {error}
        </div>
      )}

      <form onSubmit={handleLogin} className="space-y-3">
        <div>
          <label htmlFor="email" className="block text-sm font-medium text-fg mb-1">
            Email
          </label>
          <input
            id="email"
            type="email"
            autoComplete="username"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className={inputClass}
          />
        </div>

        <div>
          <label htmlFor="password" className="block text-sm font-medium text-fg mb-1">
            Password
          </label>
          <input
            id="password"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className={inputClass}
          />
        </div>

        <button
          type="submit"
          disabled={loading || status === "loading"}
          className="w-full mt-2 px-4 py-2 text-sm rounded-md bg-primary text-on-primary disabled:opacity-60"
        >
          {loading ? "Logging in..." : "Log in"}
        </button>
      </form>

      <p className="mt-4 text-xs text-faint">
        Forgot your password? Ask your administrator for a reset link.
      </p>
    </div>
  );
}

export default LoginPage;
