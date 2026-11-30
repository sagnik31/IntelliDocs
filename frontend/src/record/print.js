// src/record/print.js
//
// Pages built by code, shown and printed in a frame of their own.
// See docs/adr/0015-patient-records-on-the-desktop.md (pages print with
// their citations) and docs/adr/0007-pages-built-by-code.md.

// Model output is untrusted: a document could carry instructions that make
// the model emit, say, an <img> pointing at another server with patient data
// in its URL. This policy lets the frame use its own inline styles and
// nothing else, so it cannot load images, fonts, styles or frames from
// anywhere. Placed before the document, the parser puts it in <head>.
export const CONTENT_POLICY =
  '<meta http-equiv="Content-Security-Policy" ' +
  "content=\"default-src 'none'; style-src 'unsafe-inline'\">";

// The frame's document for a page: the policy first, then the page.
export function framedDocument(html) {
  return CONTENT_POLICY + (html || "");
}

// The sandbox of the frame a print layout is printed from: no scripts, as
// for the page on screen; same origin so the app can call its print(), and
// modals so the print dialog may open.
export const PRINT_SANDBOX = "allow-same-origin allow-modals";
