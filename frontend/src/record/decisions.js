// src/record/decisions.js
//
// A document's decision trail (GET /documents/{id}/decisions) as sentences:
// how its domain was decided and how it was filed, by whom and when. Only
// the evidence fields named here are read (the rules matched, the scores,
// a person's source, the upload hint, a re-filing after a correction);
// none of them holds a value of the document, and any other field is never
// shown. See docs/adr/0019-intellidocs-routing-filing-and-folders.md.
import { domainWord, routeSentence } from "./routing.js";

// A rule's name ("finance.gstin") in plain words ("GSTIN").
const RULE_WORDS = { gstin: "GSTIN", mrn: "MRN", hsn: "HSN code", upi: "UPI" };

export function ruleWord(name) {
  const id = String(name || "").split(".").pop();
  if (RULE_WORDS[id]) return RULE_WORDS[id];
  return id.replace(/_/g, " ");
}

function entityName(evidence) {
  return evidence?.entity === "vendor" ? "vendor" : evidence?.entity === "patient" ? "patient" : "patient's or vendor's";
}

// The folder a filing decision put the document in, by name when the page
// knows it (folders: { id: name }).
function folderName(decision, folders) {
  const name = decision.target_id && folders ? folders[decision.target_id] : "";
  return name ? `"${name}"` : "a folder";
}

// One decision as a sentence.
export function decisionSentence(decision, folders = {}) {
  const ev = decision?.evidence || {};
  const who = decision?.actor_name || "a person";
  if (decision?.kind === "route") {
    if (decision.decided_by === "rule" && Array.isArray(ev.rules) && ev.rules.length > 0 && decision.outcome !== "undecided" && decision.outcome !== "mixed") {
      const rules = [...new Set(ev.rules.map(ruleWord))].join(", ");
      return `Routed to ${domainWord(decision.outcome)} by the rules (${rules})`;
    }
    return routeSentence(decision);
  }
  const again = ev.after_correction ? ", after its printed name was corrected" : "";
  if (decision?.decided_by === "user") {
    if (ev.source === "moved") return `Moved into ${folderName(decision, folders)} by ${who}`;
    if (ev.source === "hint") return `Filed into ${folderName(decision, folders)}, the folder it was uploaded to`;
    return `Filed into ${folderName(decision, folders)} by ${who}`;
  }
  switch (decision?.outcome) {
    case "folder":
      return `Filed into ${folderName(decision, folders)} by the printed ${entityName(ev)} name${again}`;
    case "new_folder":
      return `Filed into a new folder by the printed ${entityName(ev)} name${again}`;
    case "unassigned":
      return `Not filed: no ${entityName(ev)} name could be read${again}. Move it into its folder.`;
    case "other":
      return "Kept with Other documents: no pack reads it";
    default:
      return "Filed";
  }
}

// "9 Dec 2026, 14:05" in the given time zone (the browser's by default).
export function decisionWhen(iso, timeZone) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: false, timeZone });
}

// Who decided, in a word: "Rules", "Embedding model", or the person.
export function decidedBy(decision) {
  if (decision?.decided_by === "rule") return "Rules";
  if (decision?.decided_by === "model") return "Embedding model";
  return decision?.actor_name || "A person";
}

// The trail as rows, newest first: { id, sentence, when, by, superseded }.
// A decision a later one replaced is marked.
export function decisionRows(trail, folders = {}, timeZone) {
  const list = Array.isArray(trail) ? trail : [];
  const replaced = new Set(list.map((d) => d.supersedes).filter(Boolean));
  return list
    .map((d) => ({
      id: d.id,
      kind: d.kind,
      sentence: decisionSentence(d, folders),
      when: decisionWhen(d.created_at, timeZone),
      by: decidedBy(d),
      superseded: replaced.has(d.id),
    }))
    .reverse();
}
