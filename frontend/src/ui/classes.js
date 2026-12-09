// src/ui/classes.js
//
// Class strings shared by components that render the same look (a
// button, and the Menu's button).

const VARIANTS = {
  primary: "bg-primary text-on-primary hover:bg-primary-hover border border-transparent",
  secondary: "bg-surface text-fg border border-line-strong hover:bg-subtle",
  quiet: "bg-transparent text-fg border border-transparent hover:bg-sunken",
  danger: "bg-surface text-danger border border-danger-line hover:bg-danger-soft",
};

const SIZES = {
  sm: "px-2.5 py-1 text-xs gap-1",
  md: "px-3.5 py-1.5 text-sm gap-1.5",
};

export function buttonClasses({ variant = "secondary", size = "md", className = "" } = {}) {
  return [
    "inline-flex items-center justify-center rounded-md font-medium transition-colors",
    "disabled:opacity-60 disabled:cursor-not-allowed",
    VARIANTS[variant] || VARIANTS.secondary,
    SIZES[size] || SIZES.md,
    className,
  ].join(" ");
}

