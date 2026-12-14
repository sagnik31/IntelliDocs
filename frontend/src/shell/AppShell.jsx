// src/shell/AppShell.jsx
//
// The app's frame: a navigation rail on the left (a top bar with a menu
// below 900 px), a top bar with the current section and the theme switch,
// and the page. Which items show is nav.js's decision.
import React, { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { useAuth } from "../auth/context.js";
import { PERM, can } from "../auth/permissions.js";
import Button from "../ui/Button.jsx";
import UploadDialog from "./UploadDialog.jsx";
import Icon from "../ui/Icon.jsx";
import { activeItem, footerItems, navItems } from "./nav.js";
import { THEME_CHOICES, THEME_LABELS, applyTheme, readTheme, saveTheme } from "../ui/theme.js";

function storage() {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

function ThemeSwitch() {
  const [choice, setChoice] = useState(() => readTheme(storage()));
  useEffect(() => applyTheme(document.documentElement, choice), [choice]);
  const next = THEME_CHOICES[(THEME_CHOICES.indexOf(choice) + 1) % THEME_CHOICES.length];
  const icon = choice === "dark" ? "moon" : choice === "light" ? "sun" : "settings";
  return (
    <button
      type="button"
      onClick={() => setChoice(saveTheme(storage(), next))}
      className="inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-xs text-muted hover:bg-sunken hover:text-fg"
      title={`Theme: ${THEME_LABELS[choice]}. Switch to ${THEME_LABELS[next]}.`}
    >
      <Icon name={icon} className="h-3.5 w-3.5" />
      <span>{THEME_LABELS[choice]}</span>
    </button>
  );
}

function RailLink({ item, active, onNavigate }) {
  const on = item.id === active;
  return (
    <Link
      to={item.to}
      onClick={onNavigate}
      aria-current={on ? "page" : undefined}
      className={`flex items-center gap-2.5 rounded-md px-2.5 py-1.5 text-sm ${
        on ? "bg-sunken font-medium text-fg" : "text-muted hover:bg-subtle hover:text-fg"
      }`}
    >
      <Icon name={item.icon} />
      {item.label}
    </Link>
  );
}

function Brand({ compact = false }) {
  return (
    <span className="flex items-center gap-2 font-semibold">
      <img src="/favicon.svg" alt="" width="28" height="28" />
      <span className={compact ? "max-[399px]:sr-only" : undefined}>IntelliDocs</span>
    </span>
  );
}

function Rail({ items, footer, active, onNavigate, onLogout }) {
  return (
    <nav aria-label="Main" className="flex h-full flex-col gap-1 p-3">
      <Link to="/" onClick={onNavigate} className="mb-4 px-2.5 py-1 text-base text-fg">
        <Brand />
      </Link>
      {items.map((it) => (
        <RailLink key={it.id} item={it} active={active} onNavigate={onNavigate} />
      ))}
      <div className="mt-auto flex flex-col gap-1 border-t border-line pt-3">
        {footer.map((it) =>
          it.action === "logout" ? (
            <button
              key={it.id}
              type="button"
              onClick={onLogout}
              className="flex items-center gap-2.5 rounded-md px-2.5 py-1.5 text-left text-sm text-muted hover:bg-subtle hover:text-fg"
            >
              <Icon name={it.icon} />
              {it.label}
            </button>
          ) : (
            <RailLink key={it.id} item={it} active={active} onNavigate={onNavigate} />
          )
        )}
        <div className="px-1">
          <ThemeSwitch />
        </div>
      </div>
    </nav>
  );
}

export default function AppShell({ children, actions }) {
  const { status, user, desktop, logout } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [uploading, setUploading] = useState(false);
  const signedIn = status === "in";
  const items = signedIn ? navItems(user, desktop) : [];
  const footer = signedIn ? footerItems(user, desktop) : [];
  const active = activeItem([...items, ...footer], location.pathname, location.search);
  const section = [...items, ...footer].find((it) => it.id === active)?.label || "";

  useEffect(() => setOpen(false), [location.pathname, location.search]);

  async function handleLogout() {
    if (await logout()) navigate("/login", { replace: true });
  }

  if (!signedIn) {
    // Signed out (or not yet known): no rail, only the name and the theme.
    return (
      <div className="min-h-screen bg-canvas text-fg">
        <header className="border-b border-line bg-surface">
          <div className="mx-auto flex max-w-5xl items-center justify-between px-4 py-3">
            <Link to="/" className="text-base">
              <Brand />
            </Link>
            <div className="flex items-center gap-3 text-sm">
              {status === "out" && !desktop && (
                <Link to="/login" className="text-link hover:underline">
                  Log in
                </Link>
              )}
              <ThemeSwitch />
            </div>
          </div>
        </header>
        <main className="mx-auto max-w-5xl px-4 py-8">{children}</main>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-canvas text-fg min-[900px]:grid min-[900px]:grid-cols-[14rem_1fr]">
      <aside className="hidden border-r border-line bg-surface min-[900px]:sticky min-[900px]:top-0 min-[900px]:block min-[900px]:h-screen">
        <Rail items={items} footer={footer} active={active} onLogout={handleLogout} />
      </aside>

      {open && (
        <div className="fixed inset-0 z-40 min-[900px]:hidden">
          <button type="button" aria-label="Close the menu" className="absolute inset-0 bg-scrim/40" onClick={() => setOpen(false)} />
          <aside className="absolute inset-y-0 left-0 w-64 border-r border-line bg-surface shadow-pop">
            <Rail items={items} footer={footer} active={active} onNavigate={() => setOpen(false)} onLogout={handleLogout} />
          </aside>
        </div>
      )}

      <div className="min-w-0">
        <header className="sticky top-0 z-20 border-b border-line bg-surface/95 backdrop-blur">
          <div className="flex items-center gap-3 px-4 py-2.5 min-[900px]:px-6">
            <button
              type="button"
              aria-label="Open the menu"
              aria-expanded={open}
              className="rounded-md p-1.5 text-muted hover:bg-sunken min-[900px]:hidden"
              onClick={() => setOpen(true)}
            >
              <Icon name="menu" />
            </button>
            <span className="min-[900px]:hidden">
              <Brand compact />
            </span>
            <span className="hidden text-sm text-muted min-[900px]:inline">{section}</span>
            <div className="ml-auto flex items-center gap-2">
              {actions}
              {can(user, PERM.documentUpload) && (
                <Button variant="primary" size="sm" icon="upload" onClick={() => setUploading(true)}>
                  Upload
                </Button>
              )}
            </div>
          </div>
        </header>
        <main className="mx-auto w-full max-w-6xl px-4 py-6 min-[900px]:px-6">{children}</main>
      </div>
      <UploadDialog open={uploading} onClose={() => setUploading(false)} />
    </div>
  );
}
