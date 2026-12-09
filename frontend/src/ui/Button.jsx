// src/ui/Button.jsx
import React from "react";
import Icon from "./Icon.jsx";
import { buttonClasses } from "./classes.js";

// A button; `loading` disables it and shows a spinner beside its words.
export default function Button({
  variant = "secondary",
  size = "md",
  icon,
  loading = false,
  disabled,
  className = "",
  children,
  type = "button",
  ...rest
}) {
  return (
    <button
      type={type}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      className={buttonClasses({ variant, size, className })}
      {...rest}
    >
      {loading ? <Icon name="spinner" /> : icon ? <Icon name={icon} /> : null}
      {children}
    </button>
  );
}

// A button that is only an icon: its label is what a screen reader says
// and the tooltip shows.
export function IconButton({ icon, label, className = "", ...rest }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      className={`inline-flex items-center justify-center rounded-md p-1.5 text-muted hover:bg-sunken hover:text-fg ${className}`}
      {...rest}
    >
      <Icon name={icon} />
    </button>
  );
}
