// src/record/folders.js
//
// The folders screens' plain rules, tested without a browser: how the
// folder list groups and searches, what each folder allows, which folders
// a document can move into or be labelled with, the sentence each action's
// dialog says before it runs, and an entity's details as a form and as the
// API takes them. The API enforces every rule; this only shows them. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.
import { FINANCE, MEDICAL } from "./cases.js";

export const ENTITY = "entity";
export const CUSTOM = "custom";
export const SYSTEM = "system";

// The groups of the folder list, in order.
export const FOLDER_GROUPS = [
  { id: "patients", label: "Patients", kind: ENTITY, domain: MEDICAL },
  { id: "vendors", label: "Vendors", kind: ENTITY, domain: FINANCE },
  { id: "custom", label: "Custom folders", kind: CUSTOM },
  { id: "system", label: "Not filed by name", kind: SYSTEM },
];

const ENTITY_WORDS = { [MEDICAL]: "patient", [FINANCE]: "vendor" };

// The group a folder belongs to, or "" for one no group takes.
export function groupOf(folder) {
  const g = FOLDER_GROUPS.find((x) => x.kind === folder?.kind && (!x.domain || x.domain === folder.domain));
  return g ? g.id : "";
}

// What a folder is, in a word or two ("Patient", "Vendor", "Custom
// folder", "System folder").
export function kindWord(folder) {
  if (folder?.kind === ENTITY) {
    const w = ENTITY_WORDS[folder.domain] || "entity";
    return w[0].toUpperCase() + w.slice(1);
  }
  return folder?.kind === CUSTOM ? "Custom folder" : "System folder";
}

// The word an entity folder of the domain stands for ("patient", "vendor").
export function entityWord(domain) {
  return ENTITY_WORDS[domain] || "entity";
}

// Whether a folder's name contains the search text (case and spacing
// folded); every folder for no text.
export function folderMatches(folder, q) {
  const fold = (s) => (s || "").toLowerCase().replace(/\s+/g, " ").trim();
  const text = fold(q);
  return !text || fold(folder?.name).includes(text);
}

// Whether a folder is a patient's or vendor's that holds no document, as a
// merge, a move or a delete can leave one.
function isEmptyEntity(folder) {
  return folder.kind === ENTITY && !(folder.documents > 0);
}

// The folder list as its groups ({ id, label, folders, empty }), each
// folder matching the search; a group with neither is left out, and system
// folders show only when they hold a document (the API leaves the empty
// ones out too). `empty` is the group's patients or vendors with no
// document, which the page folds away; a search lists them with the others.
export function groupFolders(folders, q = "") {
  const list = Array.isArray(folders) ? folders : [];
  const searching = q.trim() !== "";
  return FOLDER_GROUPS.map((g) => {
    const found = list
      .filter((f) => groupOf(f) === g.id && folderMatches(f, q))
      .filter((f) => f.kind !== SYSTEM || (f.documents || 0) > 0)
      .sort((a, b) => a.name.localeCompare(b.name));
    const folded = (f) => !searching && isEmptyEntity(f);
    return { id: g.id, label: g.label, folders: found.filter((f) => !folded(f)), empty: found.filter(folded) };
  }).filter((g) => g.folders.length + g.empty.length > 0);
}

// The groups the Documents page's folder filter offers: no empty patient or
// vendor, which would filter to nothing, unless it is the one in use.
export function filterGroups(folders, inUse = "") {
  const list = Array.isArray(folders) ? folders : [];
  return FOLDER_GROUPS.map((g) => ({
    id: g.id,
    label: g.label,
    folders: list
      .filter((f) => groupOf(f) === g.id && (f.id === inUse || !isEmptyEntity(f)))
      .filter((f) => f.kind !== SYSTEM || (f.documents || 0) > 0)
      .sort((a, b) => a.name.localeCompare(b.name)),
  })).filter((g) => g.folders.length > 0);
}

// What a folder allows a person to do. System folders are never renamed,
// merged or deleted; only entity folders have details and filing names
// and can be split; an entity folder is deleted only when empty.
export function folderActions(folder) {
  const kind = folder?.kind;
  const entity = kind === ENTITY;
  const docs = folder?.documents || 0;
  return {
    rename: kind === ENTITY || kind === CUSTOM,
    details: entity,
    names: entity,
    merge: kind === ENTITY || kind === CUSTOM,
    split: entity && docs > 0,
    delete: kind === CUSTOM || (entity && docs === 0),
    deleteBlocked: entity && docs > 0 ? "It still holds documents: merge it into another folder, or move them, first." : "",
  };
}

// The folders a folder can be merged into: the others of its kind and,
// for an entity folder, its domain. Never a system folder.
export function mergeTargets(folders, folder) {
  if (!folder || folder.kind === SYSTEM) return [];
  return (folders || [])
    .filter((f) => f.id !== folder.id && f.kind === folder.kind && (f.domain || "") === (folder.domain || ""))
    .sort((a, b) => a.name.localeCompare(b.name));
}

function count(n, one, many) {
  return `${n} ${n === 1 ? one : many}`;
}

// What a merge will do, as the dialog says it before it runs. `names` is
// how many filing names the folder has (entity folders).
export function mergeSentence(folder, into, names = 0) {
  if (!folder || !into) return "";
  const docs = folder.documents || 0;
  if (folder.kind === CUSTOM) {
    return `The ${count(docs, "document", "documents")} labelled "${folder.name}" will be labelled "${into.name}" too, and "${folder.name}" will be deleted.`;
  }
  const moving = names > 0 ? `${count(docs, "document", "documents")} and ${count(names, "name", "names")}` : count(docs, "document", "documents");
  return `${moving} will move into "${into.name}", which keeps its own name and details, and "${folder.name}" will be deleted.`;
}

// The details of two entity folders a merge brings together, when they
// differ: [{ label, kept, dropped }] for each detail both have and that
// differ, so the dialog shows both before the surviving folder's stay.
export function detailClashes(folder, into) {
  if (!folder || !into || folder.kind !== ENTITY) return [];
  return detailFields(folder.domain)
    .filter((f) => folder[f.key] != null && into[f.key] != null && String(folder[f.key]) !== String(into[f.key]))
    .map((f) => ({ label: f.label, kept: shownDetail(f, into[f.key]), dropped: shownDetail(f, folder[f.key]) }));
}

// What a split will do.
export function splitSentence(folder, name, docs, names) {
  if (!folder) return "";
  const who = name.trim() ? `"${name.trim()}"` : "a new folder";
  const what = count(docs, "document", "documents");
  const keys =
    names > 0
      ? ` and ${count(names, "name", "names")} (later documents with ${names === 1 ? "it" : "them"} will file there)`
      : `; later documents named as "${folder.name}" keep filing into "${folder.name}"`;
  return `${who} will be made, a ${entityWord(folder.domain)} of its own, with ${what}${keys}.`;
}

// What deleting a folder will do.
export function deleteSentence(folder) {
  if (!folder) return "";
  if (folder.kind === CUSTOM) {
    return `"${folder.name}" and its labels will be deleted. The documents stay where they are filed.`;
  }
  return `"${folder.name}" will be deleted, and its names will no longer file documents.`;
}

// Where a document can be moved: the entity folders of its domain other
// than the one it is in. Only a document of a decided medical or finance
// domain moves, once it isn't being read.
export function moveTargets(folders, entry) {
  if (!canMove(entry)) return [];
  return (folders || [])
    .filter((f) => f.kind === ENTITY && f.domain === entry.domain && f.id !== entry.folder_id)
    .sort((a, b) => a.name.localeCompare(b.name));
}

// Whether a document can be moved at all: one of a decided domain a pack
// reads, not being processed.
export function canMove(entry) {
  return Boolean(
    entry && (entry.domain === MEDICAL || entry.domain === FINANCE) && entry.status !== "processing"
  );
}

// The custom folders a document can be labelled with.
export function labelTargets(folders) {
  return (folders || []).filter((f) => f.kind === CUSTOM).sort((a, b) => a.name.localeCompare(b.name));
}

// An entity's details by domain: { key, label, type }.
const DETAIL_FIELDS = {
  [MEDICAL]: [
    { key: "mrn", label: "MRN (hospital patient ID)", short: "MRN", type: "text", id: true },
    { key: "date_of_birth", label: "Date of birth", short: "Born", type: "date" },
    { key: "age_years", label: "Age in years (if no date of birth)", short: "Age", type: "number" },
    { key: "sex", label: "Sex", short: "Sex", type: "sex" },
  ],
  [FINANCE]: [{ key: "gstin", label: "GSTIN", short: "GSTIN", type: "text", id: true }],
};

export const SEX_WORDS = { F: "Female", M: "Male", O: "Other" };

export function detailFields(domain) {
  return DETAIL_FIELDS[domain] || [];
}

function shownDetail(field, value) {
  if (value == null || value === "") return "";
  if (field.type === "date") return String(value).slice(0, 10);
  if (field.type === "sex") return SEX_WORDS[value] || String(value);
  return String(value);
}

// A folder's details as the side card lists them: [{ label, value, id }]
// for the ones it has, with short labels; `id` for an identifier.
export function shownDetails(folder) {
  return detailFields(folder?.domain)
    .map((f) => ({ label: f.short, value: shownDetail(f, folder[f.key]), id: Boolean(f.id) }))
    .filter((d) => d.value !== "");
}

// A folder's details as the form's strings.
export function detailsForm(folder) {
  const form = {};
  for (const f of detailFields(folder?.domain)) form[f.key] = shownDetail(f.type === "sex" ? { type: "text" } : f, folder?.[f.key]);
  return form;
}

// The form's strings as the API takes them ({ details }), or { error } for
// what the API would refuse anyway, said before it is sent.
export function detailsPayload(domain, form) {
  const out = {};
  for (const f of detailFields(domain)) {
    const raw = (form?.[f.key] ?? "").toString().trim();
    if (raw === "") continue;
    if (f.type === "number") {
      const n = Number(raw);
      if (!Number.isInteger(n) || n < 0 || n > 130) return { error: "The age is a whole number from 0 to 130." };
      out[f.key] = n;
    } else if (f.key === "gstin") {
      const g = raw.replace(/\s+/g, "").toUpperCase();
      if (!/^[0-9A-Z]{15}$/.test(g)) return { error: "A GSTIN is 15 letters and digits." };
      out[f.key] = g;
    } else {
      out[f.key] = raw;
    }
  }
  if (out.date_of_birth && out.age_years != null) return { error: "Give a date of birth or an age, not both." };
  return { details: out };
}

// The folder another folder's filing name is taken by, from a 409 the API
// answered with { error, folder_id }; null for any other error.
export function takenBy(err) {
  if (err?.status !== 409) return null;
  try {
    const body = JSON.parse(err.message);
    return body?.folder_id ? { folderId: body.folder_id, message: body.error || "" } : null;
  } catch {
    return null;
  }
}

// The folder page's address.
export function folderLink(id) {
  return `/folders/${encodeURIComponent(id)}`;
}
