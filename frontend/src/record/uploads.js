// Uploads and the one-line progress of a document being processed. Plain
// functions, so they are tested without a browser.

// The file types the API accepts (backend/internal/httpapi/server.go,
// allowedTypes).
export const ACCEPTED_EXTENSIONS = [".pdf", ".jpg", ".jpeg", ".png"];

function extensionOf(name) {
  const dot = String(name).lastIndexOf(".");
  return dot < 0 ? "" : String(name).slice(dot).toLowerCase();
}

// The largest file the API takes (backend/internal/httpapi/server.go,
// maxUploadSize): 20 MB.
export const MAX_UPLOAD_BYTES = 20 * 1024 * 1024;

// Why a file can't be uploaded, in plain words, or "" when it can. Checked
// before sending, so a file the API would refuse is never sent.
export function fileProblem(file) {
  if (!ACCEPTED_EXTENSIONS.includes(extensionOf(file?.name ?? ""))) return "Only PDF, JPEG and PNG files can be uploaded";
  if (typeof file.size === "number" && file.size > MAX_UPLOAD_BYTES) return "Larger than 20 MB";
  if (file.size === 0) return "The file is empty";
  return "";
}

// The upload dialog's rows: every picked or dropped file, each "ready" or
// "refused" with its reason. Files are sent one at a time; each row then
// moves through "uploading" to "uploaded" or "failed".
export function uploadRows(files, start = 0) {
  return Array.from(files ?? []).map((file, i) => {
    const problem = fileProblem(file);
    return { key: `${start + i}:${file.name}`, file, name: file.name, state: problem ? "refused" : "ready", message: problem };
  });
}

// What the dialog's footer says of its rows.
export function rowsSummary(rows) {
  const count = (s) => rows.filter((r) => r.state === s).length;
  const uploaded = count("uploaded");
  const parts = [];
  if (uploaded) parts.push(`${uploaded} uploaded`);
  if (count("uploading") || count("ready")) parts.push(`${count("uploading") + count("ready")} to go`);
  if (count("failed")) parts.push(`${count("failed")} failed`);
  if (count("refused")) parts.push(`${count("refused")} can't be uploaded`);
  return parts.join(" · ");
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
  route: "Working out its domain",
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
