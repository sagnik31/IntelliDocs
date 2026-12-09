// src/ui/Dialog.jsx
//
// A modal dialog on the native <dialog> element: the browser traps focus
// inside it and closes it on Escape; on close, focus returns to what had it
// before it opened.
import React, { useEffect, useId, useRef } from "react";
import { IconButton } from "./Button.jsx";

export default function Dialog({ open, onClose, title, children, footer, wide = false }) {
  const ref = useRef(null);
  const opener = useRef(null);
  const titleId = useId();

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (open && !el.open) {
      opener.current = document.activeElement;
      el.showModal();
    } else if (!open && el.open) {
      el.close();
    }
  }, [open]);

  useEffect(() => {
    const el = ref.current;
    if (!el) return undefined;
    function closed() {
      opener.current?.focus?.();
      opener.current = null;
    }
    function cancel(e) {
      e.preventDefault();
      onClose?.();
    }
    el.addEventListener("close", closed);
    el.addEventListener("cancel", cancel);
    return () => {
      el.removeEventListener("close", closed);
      el.removeEventListener("cancel", cancel);
    };
  }, [onClose]);

  return (
    <dialog
      ref={ref}
      aria-labelledby={titleId}
      className={`w-[calc(100%-2rem)] ${wide ? "max-w-2xl" : "max-w-md"} rounded-lg border border-line bg-surface p-0 text-fg shadow-pop`}
    >
      {open && (
        <div className="flex max-h-[85vh] flex-col">
          <div className="flex items-center justify-between gap-3 border-b border-line px-5 py-3">
            <h2 id={titleId} className="text-base font-semibold">
              {title}
            </h2>
            <IconButton icon="close" label="Close" onClick={() => onClose?.()} />
          </div>
          <div className="overflow-y-auto px-5 py-4 text-sm">{children}</div>
          {footer && <div className="flex justify-end gap-2 border-t border-line px-5 py-3">{footer}</div>}
        </div>
      )}
    </dialog>
  );
}
