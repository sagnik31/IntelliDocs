// src/ui/Field.jsx
//
// A form control with its label, an optional hint and an error, tied
// together for screen readers.
import React, { useId } from "react";

export const controlClasses =
  "w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm text-fg placeholder:text-faint disabled:opacity-60";

export function Field({ label, hint, error, children, className = "" }) {
  const id = useId();
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const control = React.Children.only(children);
  const described = [hintId, errorId].filter(Boolean).join(" ") || undefined;
  return (
    <div className={className}>
      <label htmlFor={id} className="mb-1 block text-sm font-medium text-fg">
        {label}
      </label>
      {React.cloneElement(control, {
        id,
        "aria-describedby": described,
        "aria-invalid": error ? true : undefined,
      })}
      {hint && (
        <p id={hintId} className="mt-1 text-xs text-faint">
          {hint}
        </p>
      )}
      {error && (
        <p id={errorId} className="mt-1 text-xs text-danger">
          {error}
        </p>
      )}
    </div>
  );
}

export function Input({ className = "", ...rest }) {
  return <input className={`${controlClasses} ${className}`} {...rest} />;
}

export function Select({ className = "", children, ...rest }) {
  return (
    <select className={`${controlClasses} ${className}`} {...rest}>
      {children}
    </select>
  );
}

export function Textarea({ className = "", ...rest }) {
  return <textarea className={`${controlClasses} ${className}`} {...rest} />;
}

export function Checkbox({ label, className = "", ...rest }) {
  return (
    <label className={`inline-flex items-center gap-2 text-sm text-fg ${className}`}>
      <input type="checkbox" className="h-4 w-4 rounded border-line-strong accent-primary" {...rest} />
      {label}
    </label>
  );
}
