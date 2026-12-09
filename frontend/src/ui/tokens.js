// src/ui/tokens.js
//
// The design tokens: every colour the app uses, in a light and a dark
// theme, as the one source the CSS custom properties are written from
// (vite.config.js puts themeCss() into the page's <head>, so there is no
// flash and no build step a test needs). Tailwind maps each name to
// rgb(var(--color-<name>) / <alpha-value>) (tailwind.config.js), and
// components use those semantic names (bg-surface, text-muted,
// border-line, text-danger), never a raw palette class. tokens.test.js
// checks every text and background pair for contrast in both themes.

export const THEMES = ["light", "dark"];

export const COLORS = {
  light: {
    // Backgrounds.
    canvas: "#f3f5f8",
    surface: "#ffffff",
    subtle: "#f6f8fa",
    sunken: "#e9edf2",
    scrim: "#0f172a",
    // Text.
    fg: "#111827",
    muted: "#475467",
    faint: "#5d6b7e",
    link: "#1d4ed8",
    // Lines. line-strong outlines controls (3:1 against the surface).
    line: "#e1e6ec",
    "line-strong": "#7d889a",
    focus: "#2563eb",
    // The main action.
    primary: "#1e3a8a",
    "primary-hover": "#1e40af",
    "on-primary": "#ffffff",
    // Tones: text, a soft background, a line.
    danger: "#b42318",
    "danger-soft": "#fef3f2",
    "danger-line": "#fecdca",
    warning: "#93370d",
    "warning-soft": "#fffaeb",
    "warning-line": "#fedf89",
    success: "#067647",
    "success-soft": "#ecfdf3",
    "success-line": "#abefc6",
    info: "#175cd3",
    "info-soft": "#eff8ff",
    "info-line": "#b2ddff",
    // A document's status (record/review.js STATUS_LABELS), always shown
    // with its icon and word.
    "status-processing": "#344054",
    "status-processing-soft": "#f2f4f7",
    "status-passed": "#175cd3",
    "status-passed-soft": "#eff8ff",
    "status-verified": "#067647",
    "status-verified-soft": "#ecfdf3",
    "status-review": "#93370d",
    "status-review-soft": "#fffaeb",
    "status-failed": "#b42318",
    "status-failed-soft": "#fef3f2",
    // A document's domain, always shown with its icon and word.
    "domain-medical": "#9f1239",
    "domain-medical-soft": "#fff1f3",
    "domain-finance": "#5b21b6",
    "domain-finance-soft": "#f5f3ff",
    "domain-other": "#344054",
    "domain-other-soft": "#f2f4f7",
    "domain-undecided": "#93370d",
    "domain-undecided-soft": "#fffaeb",
  },
  dark: {
    canvas: "#0b1120",
    surface: "#111a2c",
    subtle: "#152036",
    sunken: "#1c2840",
    scrim: "#000000",
    fg: "#e8edf4",
    muted: "#b4bfcd",
    faint: "#97a3b6",
    link: "#8fb3ff",
    line: "#26324a",
    "line-strong": "#6b7a93",
    focus: "#7aa2ff",
    primary: "#a9c1ff",
    "primary-hover": "#c3d4ff",
    "on-primary": "#0b1120",
    danger: "#fda29b",
    "danger-soft": "#2a1416",
    "danger-line": "#7a271a",
    warning: "#fec84b",
    "warning-soft": "#2a2010",
    "warning-line": "#7a4a0b",
    success: "#75e0a7",
    "success-soft": "#0f2a1f",
    "success-line": "#085d3a",
    info: "#84caff",
    "info-soft": "#0f2338",
    "info-line": "#1849a9",
    "status-processing": "#d0d5dd",
    "status-processing-soft": "#1f2a3f",
    "status-passed": "#84caff",
    "status-passed-soft": "#0f2338",
    "status-verified": "#75e0a7",
    "status-verified-soft": "#0f2a1f",
    "status-review": "#fec84b",
    "status-review-soft": "#2a2010",
    "status-failed": "#fda29b",
    "status-failed-soft": "#2a1416",
    "domain-medical": "#fda4af",
    "domain-medical-soft": "#2b1520",
    "domain-finance": "#c4b5fd",
    "domain-finance-soft": "#1f1a3a",
    "domain-other": "#d0d5dd",
    "domain-other-soft": "#1f2a3f",
    "domain-undecided": "#fec84b",
    "domain-undecided-soft": "#2a2010",
  },
};

// Text on a background, each pair at least 4.5:1, and the outlines a
// control or focus ring draws, at least 3:1, in both themes.
const BACKGROUNDS = ["canvas", "surface", "subtle"];
const TEXTS = ["fg", "muted", "faint", "link", "danger", "warning", "success", "info", "primary"];
const TONES = ["danger", "warning", "success", "info"];
const STATUSES = ["processing", "passed", "verified", "review", "failed"];
const DOMAINS = ["medical", "finance", "other", "undecided"];

export function textPairs() {
  const pairs = [];
  for (const text of TEXTS) for (const bg of BACKGROUNDS) pairs.push([text, bg]);
  pairs.push(["fg", "sunken"], ["muted", "sunken"], ["on-primary", "primary"], ["on-primary", "primary-hover"]);
  for (const t of TONES) pairs.push([t, `${t}-soft`]);
  for (const s of STATUSES) pairs.push([`status-${s}`, `status-${s}-soft`]);
  for (const d of DOMAINS) pairs.push([`domain-${d}`, `domain-${d}-soft`]);
  return pairs;
}

export function outlinePairs() {
  const pairs = [];
  for (const bg of BACKGROUNDS) pairs.push(["line-strong", bg], ["focus", bg]);
  return pairs;
}

export const SPACE = { 1: "0.25rem", 2: "0.5rem", 3: "0.75rem", 4: "1rem", 6: "1.5rem", 8: "2rem" };
export const RADIUS = { sm: "0.375rem", md: "0.5rem", lg: "0.75rem", full: "9999px" };
export const SHADOW = {
  light: { card: "0 1px 2px rgb(16 24 40 / 0.06), 0 1px 3px rgb(16 24 40 / 0.08)", pop: "0 12px 32px rgb(16 24 40 / 0.18)" },
  dark: { card: "0 1px 2px rgb(0 0 0 / 0.4)", pop: "0 12px 32px rgb(0 0 0 / 0.6)" },
};
export const FONT = {
  sans: 'system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif',
  mono: 'ui-monospace, "Cascadia Mono", "Segoe UI Mono", Consolas, monospace',
};

// "#1e3a8a" -> "30 58 138": the channels Tailwind's <alpha-value> needs.
export function channels(hex) {
  const n = parseInt(hex.replace("#", ""), 16);
  return `${(n >> 16) & 255} ${(n >> 8) & 255} ${n & 255}`;
}

// WCAG 2 contrast ratio of two "#rrggbb" colours.
export function contrast(a, b) {
  const lum = (hex) => {
    const n = parseInt(hex.replace("#", ""), 16);
    const [r, g, bl] = [(n >> 16) & 255, (n >> 8) & 255, n & 255].map((c) => {
      const s = c / 255;
      return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * bl;
  };
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

function block(theme) {
  const lines = Object.entries(COLORS[theme]).map(([k, v]) => `--color-${k}:${channels(v)};`);
  for (const [k, v] of Object.entries(SHADOW[theme])) lines.push(`--shadow-${k}:${v};`);
  lines.push(`color-scheme:${theme};`);
  return lines.join("");
}

function common() {
  const lines = [];
  for (const [k, v] of Object.entries(SPACE)) lines.push(`--space-${k}:${v};`);
  for (const [k, v] of Object.entries(RADIUS)) lines.push(`--radius-${k}:${v};`);
  for (const [k, v] of Object.entries(FONT)) lines.push(`--font-${k}:${v};`);
  return lines.join("");
}

// The stylesheet: light by default, dark when the system asks for it, and
// either when the person chose one (data-theme on <html>, src/ui/theme.js).
export function themeCss() {
  return [
    `:root{${common()}${block("light")}}`,
    `@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){${block("dark")}}}`,
    `:root[data-theme="dark"]{${block("dark")}}`,
  ].join("\n");
}

// The Tailwind colour map: every token as a utility colour.
export function tailwindColors() {
  const out = { transparent: "transparent", current: "currentColor", inherit: "inherit" };
  for (const name of Object.keys(COLORS.light)) out[name] = `rgb(var(--color-${name}) / <alpha-value>)`;
  return out;
}
