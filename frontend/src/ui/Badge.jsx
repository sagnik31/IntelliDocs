// src/ui/Badge.jsx
import React from "react";
import Icon from "./Icon.jsx";
import { domainLook, pillClasses, statusLook } from "./tones.js";

const TONES = {
  neutral: "bg-sunken text-fg",
  info: "bg-info-soft text-info",
  success: "bg-success-soft text-success",
  warning: "bg-warning-soft text-warning",
  danger: "bg-danger-soft text-danger",
};

export function Badge({ tone = "neutral", icon, title, children, className = "" }) {
  return (
    <span
      title={title}
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ${TONES[tone] || TONES.neutral} ${className}`}
    >
      {icon && <Icon name={icon} className="h-3.5 w-3.5" />}
      {children}
    </span>
  );
}

// A document's status: icon, short word, and the full label as its title.
export function StatusPill({ status, label, className = "" }) {
  const look = statusLook(status);
  return (
    <span
      title={look.label}
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ${pillClasses("status", look.tone)} ${className}`}
    >
      <Icon name={look.icon} className="h-3.5 w-3.5" />
      {label || look.short}
    </span>
  );
}

// A document's domain: icon and word.
export function DomainBadge({ domain, className = "" }) {
  const look = domainLook(domain);
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ${pillClasses("domain", look.tone)} ${className}`}
    >
      <Icon name={look.icon} className="h-3.5 w-3.5" />
      {look.label}
    </span>
  );
}
