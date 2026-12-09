// src/ui/Toast.jsx
//
// Short messages after an action ("3 files uploaded"), in one live region
// at the corner of the window. useToast().show(text, tone) from any page
// inside <ToastProvider>.
import React, { useCallback, useMemo, useRef, useState } from "react";
import { ToastContext } from "./toastContext.js";
import Icon from "./Icon.jsx";

const TONES = {
  info: "border-info-line",
  success: "border-success-line",
  danger: "border-danger-line",
};

export function ToastProvider({ children }) {
  const [toasts, setToasts] = useState([]);
  const nextId = useRef(1);

  const dismiss = useCallback((id) => setToasts((t) => t.filter((x) => x.id !== id)), []);
  const show = useCallback(
    (text, tone = "info") => {
      const id = nextId.current++;
      setToasts((t) => [...t.slice(-3), { id, text, tone }]);
      setTimeout(() => dismiss(id), tone === "danger" ? 10000 : 5000);
    },
    [dismiss]
  );
  const value = useMemo(() => ({ show }), [show]);

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div aria-live="polite" role="status" className="pointer-events-none fixed bottom-4 right-4 z-50 flex w-80 max-w-[calc(100%-2rem)] flex-col gap-2">
        {toasts.map((t) => (
          <div key={t.id} className={`pointer-events-auto flex items-start gap-2 rounded-md border bg-surface px-3 py-2 text-sm text-fg shadow-pop ${TONES[t.tone] || TONES.info}`}>
            <Icon name={t.tone === "danger" ? "alert" : t.tone === "success" ? "check" : "info"} className={`mt-0.5 h-4 w-4 ${t.tone === "danger" ? "text-danger" : t.tone === "success" ? "text-success" : "text-info"}`} />
            <span className="min-w-0 flex-1">{t.text}</span>
            <button type="button" aria-label="Dismiss" className="text-faint hover:text-fg" onClick={() => dismiss(t.id)}>
              <Icon name="close" className="h-3.5 w-3.5" />
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}
