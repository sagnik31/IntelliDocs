// src/ui/Card.jsx
import React from "react";
import Icon from "./Icon.jsx";

export const cardClasses = "rounded-lg border border-line bg-surface shadow-card";

export function Card({ as: Tag = "section", padded = true, className = "", children, ...rest }) {
  return (
    <Tag className={`${cardClasses} ${padded ? "p-5" : ""} ${className}`} {...rest}>
      {children}
    </Tag>
  );
}

// A page's heading row: title, an optional line under it, and actions.
export function PageHeader({ title, subtitle, actions, children }) {
  return (
    <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0">
        <h1 className="text-xl font-semibold text-fg">{title}</h1>
        {subtitle && <p className="mt-1 text-sm text-muted">{subtitle}</p>}
        {children}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function EmptyState({ icon = "inbox", title, children, action }) {
  return (
    <div className="flex flex-col items-center px-6 py-10 text-center">
      <span className="mb-3 rounded-full bg-sunken p-3 text-muted">
        <Icon name={icon} className="h-6 w-6" />
      </span>
      <p className="font-medium text-fg">{title}</p>
      {children && <div className="mt-1 max-w-md text-sm text-muted">{children}</div>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function Spinner({ label = "Loading" }) {
  return (
    <span role="status" className="inline-flex items-center gap-2 text-sm text-muted">
      <Icon name="spinner" />
      {label}
    </span>
  );
}

export function Skeleton({ className = "h-4 w-full" }) {
  return <span aria-hidden="true" className={`block animate-pulse rounded bg-sunken ${className}`} />;
}

// A one-line message in a tone, for errors and notices inside a page.
export function Notice({ tone = "info", title, children, className = "" }) {
  const look = {
    info: "bg-info-soft text-info border-info-line",
    success: "bg-success-soft text-success border-success-line",
    warning: "bg-warning-soft text-warning border-warning-line",
    danger: "bg-danger-soft text-danger border-danger-line",
  }[tone];
  const icon = { info: "info", success: "check", warning: "alert", danger: "alert" }[tone];
  return (
    <div role={tone === "danger" ? "alert" : undefined} className={`flex gap-2 rounded-md border px-3 py-2 text-sm ${look} ${className}`}>
      <Icon name={icon} className="mt-0.5 h-4 w-4" />
      <div className="min-w-0">
        {title && <p className="font-medium">{title}</p>}
        {children}
      </div>
    </div>
  );
}
