// Uploads and the one-line progress of a document being processed. Plain
// functions, so they are tested without a browser.

// The file types the API accepts (backend/internal/httpapi/server.go,
// allowedTypes).
export const ACCEPTED_EXTENSIONS = [".pdf", ".jpg", ".jpeg", ".png"];

function extensionOf(name) {
  const dot = String(name).lastIndexOf(".");
  return dot < 0 ? "" : String(name).slice(dot).toLowerCase();
}

// Splits picked or dropped files into those the API takes and the names of
// the others, which are never sent.
export function splitFiles(files) {
  const accepted = [];
  const refused = [];
  for (const f of Array.from(files ?? [])) {
    if (ACCEPTED_EXTENSIONS.includes(extensionOf(f.name))) accepted.push(f);
    else refused.push(f.name);
  }
  return { accepted, refused };
}

// What the upload line says after a batch: each file is its own request,
// so some may have been stored while others failed.
export function uploadSummary({ uploaded = 0, failed = [], refused = [] }) {
  const parts = [];
  if (uploaded > 0) parts.push(`${uploaded} ${uploaded === 1 ? "file" : "files"} uploaded.`);
  if (failed.length > 0) parts.push(`Not uploaded: ${failed.join(", ")}.`);
  if (refused.length > 0) parts.push(`Only PDF, JPEG and PNG files can be uploaded: ${refused.join(", ")}.`);
  return parts.join(" ");
}

const STEP_WORDS = {
  open: "Opening the file",
  classify: "Working out what kind of document it is",
  parse: "Picking out the values",
  repair: "Picking out the values again",
  fallback: "Picking out the values with the fallback model",
  validate: "Checking the values",
  render: "Building the page",
  finish: "Building the page",
};

// The one line shown under a document being processed, from the latest
// step of its run (the API's `progress`): "Reading page 2 of 5". Code
// writes it from the step's name and page, never from model output.
export function progressLine(doc) {
  if (doc?.insight_status !== "processing" && doc?.insight_status !== "not_started") return "";
  const p = doc.progress;
  if (!p) return "Waiting to start";
  const of = p.page && p.pages ? ` of ${p.pages}` : "";
  if (p.step === "transcribe") return p.page ? `Reading page ${p.page}${of}` : "Reading the pages";
  const words = STEP_WORDS[p.step] || "Processing";
  return p.page && (p.step === "parse" || p.step === "repair") ? `${words} (page ${p.page}${of})` : words;
}
