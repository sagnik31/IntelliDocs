// src/main.jsx
import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router";
import App from "./App.jsx";
import AuthProvider from "./auth/AuthProvider.jsx";
import { ToastProvider } from "./ui/Toast.jsx";
import { applyTheme, readTheme } from "./ui/theme.js";
import "./index.css";

// The person's chosen theme, before the first paint of the app.
try {
  applyTheme(document.documentElement, readTheme(window.localStorage));
} catch {
  // storage blocked: the computer's theme applies
}

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <ToastProvider>
          <App />
        </ToastProvider>
      </AuthProvider>
    </BrowserRouter>
  </React.StrictMode>
);
