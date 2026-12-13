// src/ui/Icon.jsx
//
// The app's small icon set, inline SVG paths on a 20x20 grid (no icon
// library, nothing fetched). Decorative unless given a label.
import React from "react";

const PATHS = {
  file: "M5 2.5h6.5L15.5 6.5V17a.5.5 0 0 1-.5.5H5a.5.5 0 0 1-.5-.5V3a.5.5 0 0 1 .5-.5ZM11.5 2.5V6.5h4",
  files: "M7 4.5h6l3 3V17H7ZM13 4.5v3h3M4 7v11h9",
  folder: "M2.5 5.5a1 1 0 0 1 1-1h4l1.5 2h7.5a1 1 0 0 1 1 1V15a1 1 0 0 1-1 1h-13a1 1 0 0 1-1-1Z",
  users: "M7.5 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM2 17c0-3 2.5-5 5.5-5s5.5 2 5.5 5M13.5 3.2a3 3 0 0 1 0 5.6M15 12.3c1.8.6 3 2.4 3 4.7",
  receipt: "M5 2.5h10v15l-2-1.3-1.5 1.3-1.5-1.3-1.5 1.3L7 16.2l-2 1.3ZM7.5 7h5M7.5 10h5M7.5 13h3",
  heart: "M10 16.5s-6.5-3.8-6.5-8.3A3.5 3.5 0 0 1 10 6a3.5 3.5 0 0 1 6.5 2.2c0 4.5-6.5 8.3-6.5 8.3Z",
  inbox: "M3 11.5 5 4h10l2 7.5V16H3ZM3 11.5h4l1 2h4l1-2h4",
  chart: "M3 17h14M5.5 14v-4M10 14V4M14.5 14V7.5",
  activity: "M2.5 10h3l2-5 4 10 2-5h4",
  shield: "M10 2.5 16 5v5c0 3.6-2.6 6.3-6 7.5-3.4-1.2-6-3.9-6-7.5V5Z",
  settings:
    "M10 12.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5ZM10 2.5v2M10 15.5v2M17.5 10h-2M4.5 10h-2M15.3 4.7l-1.4 1.4M6.1 13.9l-1.4 1.4M15.3 15.3l-1.4-1.4M6.1 6.1 4.7 4.7",
  user: "M10 9.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7ZM3.5 17.5c0-3.3 2.9-5.5 6.5-5.5s6.5 2.2 6.5 5.5",
  logout: "M8 3.5H4.5v13H8M12.5 6.5 16 10l-3.5 3.5M16 10H8",
  menu: "M3 5.5h14M3 10h14M3 14.5h14",
  close: "M5 5l10 10M15 5 5 15",
  check: "M4 10.5 8 14.5 16 6",
  checkBadge: "M10 2.5 12 4h2.5v2.5L16 8.5 14.5 10.5V13H12l-2 1.5L8 13H5.5v-2.5L4 8.5l1.5-2V4H8ZM7.5 9.5l2 2 3.5-3.5",
  flag: "M4.5 17.5v-14M4.5 3.5h10l-2 3.5 2 3.5h-10",
  alert: "M10 3 18 17H2ZM10 8v4M10 14.5v.5",
  clock: "M10 17.5a7.5 7.5 0 1 0 0-15 7.5 7.5 0 0 0 0 15ZM10 6v4l2.5 2.5",
  question: "M10 17.5a7.5 7.5 0 1 0 0-15 7.5 7.5 0 0 0 0 15ZM7.8 7.8A2.3 2.3 0 1 1 10 10.5V12M10 14.5v.5",
  dot: "M10 12a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z",
  stop: "M10 17.5a7.5 7.5 0 1 0 0-15 7.5 7.5 0 0 0 0 15ZM7.5 7.5h5v5h-5Z",
  spinner: "M10 2.5a7.5 7.5 0 1 1-7.5 7.5",
  upload: "M10 13.5v-10M6 7.5l4-4 4 4M3.5 13.5v3h13v-3",
  search: "M8.5 14.5a6 6 0 1 0 0-12 6 6 0 0 0 0 12ZM13 13l4.5 4.5",
  chevronDown: "M5 7.5l5 5 5-5",
  chevronRight: "M7.5 5l5 5-5 5",
  more: "M4.5 10h.01M10 10h.01M15.5 10h.01",
  sun: "M10 13.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7ZM10 1.5v2M10 16.5v2M18.5 10h-2M3.5 10h-2M16 4l-1.4 1.4M5.4 14.6 4 16M16 16l-1.4-1.4M5.4 5.4 4 4",
  moon: "M16.5 12.5A7 7 0 0 1 7.5 3.5a7 7 0 1 0 9 9Z",
  info: "M10 17.5a7.5 7.5 0 1 0 0-15 7.5 7.5 0 0 0 0 15ZM10 9v5M10 6v.5",
};

export default function Icon({ name, label, className = "h-4 w-4" }) {
  const d = PATHS[name] || PATHS.dot;
  const spin = name === "spinner" ? " animate-spin" : "";
  return (
    <svg
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={`shrink-0 ${className}${spin}`}
      role={label ? "img" : undefined}
      aria-label={label || undefined}
      aria-hidden={label ? undefined : true}
      focusable="false"
    >
      <path d={d} />
    </svg>
  );
}
