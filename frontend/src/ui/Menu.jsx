// src/ui/Menu.jsx
//
// An actions menu: a button that opens a list of actions. Arrow keys, Home
// and End move between them (disabled ones skipped), Escape closes it and
// returns focus to the button, and a click outside closes it. Items:
// { label, onSelect, disabled?, danger? }. The list is placed on the screen,
// not in its parent, so a table that scrolls sideways doesn't cut it off.
import React, { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import Icon from "./Icon.jsx";
import { buttonClasses } from "./classes.js";
import { menuKey, menuPlace } from "./logic.js";

export default function Menu({ label = "Actions", items, align = "right", variant = "secondary", size = "md" }) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const button = useRef(null);
  const list = useRef(null);
  const refs = useRef([]);
  const id = useId();

  useEffect(() => {
    if (!open) return undefined;
    function away(e) {
      if (!list.current?.contains(e.target) && !button.current?.contains(e.target)) setOpen(false);
    }
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);

  useLayoutEffect(() => {
    if (!open) return undefined;
    function place() {
      const el = list.current;
      if (!el || !button.current) return;
      const size = { width: el.offsetWidth, height: el.offsetHeight };
      const screen = { width: document.documentElement.clientWidth, height: window.innerHeight };
      const { left, top } = menuPlace(button.current.getBoundingClientRect(), size, screen, align);
      el.style.left = `${left}px`;
      el.style.top = `${top}px`;
    }
    place();
    window.addEventListener("scroll", place, true);
    window.addEventListener("resize", place);
    return () => {
      window.removeEventListener("scroll", place, true);
      window.removeEventListener("resize", place);
    };
  }, [open, align, items]);

  useEffect(() => {
    if (open && active >= 0) refs.current[active]?.focus();
  }, [open, active]);

  function openWith(index) {
    setOpen(true);
    setActive(index);
  }

  function close(returnFocus) {
    setOpen(false);
    setActive(-1);
    if (returnFocus) button.current?.focus();
  }

  function onKey(e) {
    if (e.key === "Escape") {
      e.preventDefault();
      close(true);
      return;
    }
    if (e.key === "Tab") {
      close(false);
      return;
    }
    const next = menuKey(e.key, active, items);
    if (next !== null) {
      e.preventDefault();
      setActive(next);
    }
  }

  return (
    <div className="relative inline-block">
      <button
        ref={button}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        className={buttonClasses({ variant, size })}
        onClick={() => (open ? close(false) : openWith(menuKey("ArrowDown", -1, items) ?? -1))}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown" || e.key === "ArrowUp") {
            e.preventDefault();
            openWith(menuKey(e.key, -1, items) ?? -1);
          }
        }}
      >
        {label}
        <Icon name="chevronDown" className="h-3.5 w-3.5" />
      </button>
      {open && (
        <ul
          ref={list}
          id={id}
          role="menu"
          onKeyDown={onKey}
          className="fixed left-0 top-0 z-30 min-w-[12rem] rounded-md border border-line bg-surface py-1 shadow-pop"
        >
          {items.map((it, i) => (
            <li key={it.label} role="none">
              <button
                ref={(el) => (refs.current[i] = el)}
                type="button"
                role="menuitem"
                tabIndex={i === active ? 0 : -1}
                disabled={it.disabled}
                onClick={() => {
                  close(true);
                  it.onSelect?.();
                }}
                className={`block w-full px-3 py-1.5 text-left text-sm hover:bg-subtle focus:bg-subtle disabled:opacity-50 ${
                  it.danger ? "text-danger" : "text-fg"
                }`}
              >
                {it.label}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
