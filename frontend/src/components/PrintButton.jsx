// src/components/PrintButton.jsx
//
// Print: asks the API for the page's print layout (built by code, with
// every value's page and lines and a header with the version, the date and
// each document's state), loads it in a hidden frame that runs no script,
// and opens the print dialog on it, which can also save it as a PDF.
// See docs/adr/0015-patient-records-on-the-desktop.md.
import React, { useEffect, useState } from "react";
import { PRINT_SANDBOX, framedDocument } from "../record/print.js";
import ApiErrorNotice from "./ApiErrorNotice.jsx";

function PrintButton({ load, title, onBusyChange }) {
  const [html, setHtml] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  // Tells the page while a print is being prepared, so it can hold back
  // anything that would change it meanwhile.
  useEffect(() => {
    onBusyChange?.(busy);
  }, [busy, onBusyChange]);

  async function start() {
    setBusy(true);
    setError(null);
    setHtml(null);
    try {
      const out = await load();
      setHtml(out.html);
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  function printNow(event) {
    const win = event.currentTarget.contentWindow;
    setBusy(false);
    if (!win) return;
    win.focus();
    win.print();
  }

  return (
    <span className="inline-flex flex-col items-end">
      <button
        type="button"
        onClick={start}
        disabled={busy}
        className="px-3 py-1 text-sm rounded-md border bg-white text-slate-700 hover:bg-slate-50 disabled:opacity-60"
      >
        {busy ? "Preparing..." : "Print"}
      </button>
      <ApiErrorNotice error={error} />
      {html && (
        <iframe
          title={`${title} (print layout)`}
          srcDoc={framedDocument(html)}
          sandbox={PRINT_SANDBOX}
          onLoad={printNow}
          aria-hidden="true"
          tabIndex={-1}
          style={{ position: "fixed", width: 0, height: 0, border: 0, left: -10000 }}
        />
      )}
    </span>
  );
}

export default PrintButton;
