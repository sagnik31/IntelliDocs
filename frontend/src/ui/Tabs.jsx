// src/ui/Tabs.jsx
//
// Tabs: a row of buttons with the ARIA tab roles; arrow keys move between
// them. The caller keeps which one is open and renders its panel.
import React, { useRef } from "react";

export default function Tabs({ tabs, value, onChange, label }) {
  const refs = useRef({});
  function onKey(e, i) {
    const n = tabs.length;
    const j = e.key === "ArrowRight" ? (i + 1) % n : e.key === "ArrowLeft" ? (i - 1 + n) % n : null;
    if (j === null) return;
    e.preventDefault();
    onChange(tabs[j].id);
    refs.current[tabs[j].id]?.focus();
  }
  return (
    <div role="tablist" aria-label={label} className="flex gap-1 overflow-x-auto border-b border-line">
      {tabs.map((t, i) => {
        const on = t.id === value;
        return (
          <button
            key={t.id}
            ref={(el) => (refs.current[t.id] = el)}
            type="button"
            role="tab"
            aria-selected={on}
            tabIndex={on ? 0 : -1}
            onClick={() => onChange(t.id)}
            onKeyDown={(e) => onKey(e, i)}
            className={`-mb-px whitespace-nowrap border-b-2 px-3 py-2 text-sm font-medium ${
              on ? "border-primary text-fg" : "border-transparent text-muted hover:text-fg"
            }`}
          >
            {t.label}
            {t.count !== undefined && t.count !== null && (
              <span className="ml-1.5 rounded-full bg-sunken px-1.5 py-0.5 text-xs text-muted">{t.count}</span>
            )}
          </button>
        );
      })}
    </div>
  );
}
