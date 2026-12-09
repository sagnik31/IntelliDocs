// src/components/FolderDialogs.jsx
//
// The dialogs of the folders screens: a new folder, rename, add a filing
// name, merge, split and delete, and an entity's details form. Each says
// in a plain sentence what will happen before it runs (record/folders.js)
// and shows the API's refusal in its own words. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.
import React, { useState } from "react";
import { Link } from "react-router";
import {
  addFolderName,
  createFolder,
  deleteFolder,
  mergeFolder,
  splitFolder,
  updateFolder,
} from "../api/client.js";
import { FINANCE, MEDICAL } from "../record/cases.js";
import {
  SEX_WORDS,
  deleteSentence,
  detailClashes,
  detailFields,
  detailsForm,
  detailsPayload,
  entityWord,
  folderLink,
  mergeSentence,
  mergeTargets,
  splitSentence,
  takenBy,
} from "../record/folders.js";
import Button from "../ui/Button.jsx";
import Dialog from "../ui/Dialog.jsx";
import { Checkbox, Field, Input, Select } from "../ui/Field.jsx";
import ApiErrorNotice from "./ApiErrorNotice.jsx";

// A refusal the API answered: a filing name another folder holds names that
// folder, with a link to it; any other error as it came.
function Refusal({ error }) {
  const taken = takenBy(error);
  if (taken) {
    return (
      <p role="alert" className="rounded-md border border-warning-line bg-warning-soft px-3 py-2 text-sm text-fg">
        {taken.message.charAt(0).toUpperCase() + taken.message.slice(1)}.{" "}
        <Link to={folderLink(taken.folderId)} className="text-link underline">
          Open that folder
        </Link>
      </p>
    );
  }
  return <ApiErrorNotice error={error} />;
}

// Runs an action with a busy flag and its error; `done` after success.
function useAction(done) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  async function run(call) {
    setBusy(true);
    setError(null);
    try {
      const out = await call();
      setBusy(false);
      done(out);
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }
  return { busy, error, setError, run };
}

function footer(onClose, busy, label, onClick, disabled, danger = false) {
  return (
    <>
      <Button onClick={onClose} disabled={busy}>
        Cancel
      </Button>
      <Button variant={danger ? "danger" : "primary"} onClick={onClick} loading={busy} disabled={disabled}>
        {label}
      </Button>
    </>
  );
}

// An entity's details: a patient's MRN, date of birth or age and sex, a
// vendor's GSTIN. `form` holds strings; `onChange(form)`.
export function DetailsFields({ domain, form, onChange }) {
  const set = (key) => (e) => onChange({ ...form, [key]: e.target.value });
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
      {detailFields(domain).map((f) => (
        <Field key={f.key} label={f.label}>
          {f.type === "sex" ? (
            <Select value={form[f.key] || ""} onChange={set(f.key)}>
              <option value="">Not recorded</option>
              {Object.entries(SEX_WORDS).map(([v, w]) => (
                <option key={v} value={v}>
                  {w}
                </option>
              ))}
            </Select>
          ) : (
            <Input
              type={f.type === "number" ? "number" : f.type === "date" ? "date" : "text"}
              min={f.type === "number" ? 0 : undefined}
              max={f.type === "number" ? 130 : undefined}
              maxLength={f.type === "text" ? 64 : undefined}
              value={form[f.key] || ""}
              onChange={set(f.key)}
            />
          )}
        </Field>
      ))}
    </div>
  );
}

const NEW_KINDS = [
  { id: "custom", label: "Custom folder", hint: "A label for documents of any kind. Each document stays filed where it is." },
  { id: MEDICAL, label: "Patient", hint: "Medical documents whose printed patient has this name will be filed here." },
  { id: FINANCE, label: "Vendor", hint: "Invoices whose printed vendor has this name will be filed here." },
];

export function NewFolderDialog({ onClose, onDone, initialKind = "custom" }) {
  const [kind, setKind] = useState(initialKind);
  const [name, setName] = useState("");
  const [form, setForm] = useState({});
  const { busy, error, setError, run } = useAction(onDone);
  function save() {
    const body = { name };
    if (kind !== "custom") {
      const out = detailsPayload(kind, form);
      if (out.error) {
        setError(new Error(out.error));
        return;
      }
      body.domain = kind;
      if (Object.keys(out.details).length > 0) body.details = out.details;
    }
    run(() => createFolder(body));
  }
  const chosen = NEW_KINDS.find((k) => k.id === kind);
  return (
    <Dialog open onClose={() => !busy && onClose()} title="New folder" wide footer={footer(onClose, busy, "Make the folder", save, !name.trim())}>
      <div className="flex flex-col gap-4 text-sm">
        <Refusal error={error} />
        <fieldset className="flex flex-wrap gap-2">
          <legend className="mb-1 text-sm font-medium text-fg">Kind</legend>
          {NEW_KINDS.map((k) => (
            <label key={k.id} className={`cursor-pointer rounded-md border px-3 py-1.5 ${kind === k.id ? "border-primary bg-info-soft" : "border-line-strong"}`}>
              <input type="radio" name="kind" className="sr-only" checked={kind === k.id} onChange={() => setKind(k.id)} />
              {k.label}
            </label>
          ))}
        </fieldset>
        <p className="text-muted">{chosen.hint}</p>
        <Field label="Name">
          <Input value={name} maxLength={200} onChange={(e) => setName(e.target.value)} autoFocus />
        </Field>
        {kind !== "custom" && (
          <>
            <p className="text-muted">Details are optional. {kind === MEDICAL ? "The patient-match check compares each document with them." : ""}</p>
            <DetailsFields domain={kind} form={form} onChange={setForm} />
          </>
        )}
      </div>
    </Dialog>
  );
}

export function RenameDialog({ folder, onClose, onDone }) {
  const [name, setName] = useState(folder.name);
  const [alsoFile, setAlsoFile] = useState(false);
  const { busy, error, run } = useAction(onDone);
  const entity = folder.kind === "entity";
  function save() {
    run(async () => {
      await updateFolder(folder.id, { name });
      if (entity && alsoFile) await addFolderName(folder.id, name);
    });
  }
  return (
    <Dialog open onClose={() => !busy && onClose()} title="Rename the folder" footer={footer(onClose, busy, "Rename", save, !name.trim() || name.trim() === folder.name)}>
      <div className="flex flex-col gap-3 text-sm">
        <Refusal error={error} />
        <Field label="Name">
          <Input value={name} maxLength={200} onChange={(e) => setName(e.target.value)} autoFocus />
        </Field>
        {entity && (
          <>
            <p className="text-muted">Renaming changes only the name shown. Documents are filed by the folder&apos;s names, listed on its page.</p>
            <Checkbox label="Also file documents named this" checked={alsoFile} onChange={(e) => setAlsoFile(e.target.checked)} />
          </>
        )}
      </div>
    </Dialog>
  );
}

export function AddNameDialog({ folder, onClose, onDone }) {
  const [name, setName] = useState("");
  const { busy, error, run } = useAction(onDone);
  const word = folder.domain === FINANCE ? "vendor" : "patient";
  return (
    <Dialog
      open
      onClose={() => !busy && onClose()}
      title="Add a name"
      footer={footer(onClose, busy, "Add the name", () => run(() => addFolderName(folder.id, name)), !name.trim())}
    >
      <div className="flex flex-col gap-3 text-sm">
        <Refusal error={error} />
        <p className="text-muted">
          Later documents whose printed {word} has this name will be filed into &ldquo;{folder.name}&rdquo;. Case, spacing, punctuation{" "}
          {folder.domain === FINANCE ? "and a company suffix such as Pvt. Ltd." : "and a title such as Mr or Dr"} don&apos;t matter.
        </p>
        <Field label="Name">
          <Input value={name} maxLength={200} onChange={(e) => setName(e.target.value)} autoFocus />
        </Field>
      </div>
    </Dialog>
  );
}

export function DetailsDialog({ folder, onClose, onDone }) {
  const [form, setForm] = useState(detailsForm(folder));
  const { busy, error, setError, run } = useAction(onDone);
  function save() {
    const out = detailsPayload(folder.domain, form);
    if (out.error) {
      setError(new Error(out.error));
      return;
    }
    run(() => updateFolder(folder.id, { details: out.details }));
  }
  return (
    <Dialog open onClose={() => !busy && onClose()} title={`The ${entityWord(folder.domain)}'s details`} wide footer={footer(onClose, busy, "Save", save, false)}>
      <div className="flex flex-col gap-3 text-sm">
        <Refusal error={error} />
        <DetailsFields domain={folder.domain} form={form} onChange={setForm} />
        <p className="text-muted">An empty field clears that detail.</p>
      </div>
    </Dialog>
  );
}

export function MergeDialog({ folder, folders, names, onClose, onDone }) {
  const targets = mergeTargets(folders, folder);
  const [into, setInto] = useState("");
  const { busy, error, run } = useAction(onDone);
  const target = targets.find((f) => f.id === into);
  const clashes = detailClashes(folder, target);
  return (
    <Dialog
      open
      onClose={() => !busy && onClose()}
      title={`Merge "${folder.name}" into another folder`}
      wide
      footer={footer(onClose, busy, "Merge", () => run(() => mergeFolder(folder.id, into)), !into)}
    >
      <div className="flex flex-col gap-3 text-sm">
        <Refusal error={error} />
        {targets.length === 0 ? (
          <p className="text-muted">There is no other folder of this kind to merge it into.</p>
        ) : (
          <Field label="Merge into">
            <Select value={into} onChange={(e) => setInto(e.target.value)}>
              <option value="">Choose a folder</option>
              {targets.map((f) => (
                <option key={f.id} value={f.id}>
                  {f.name}
                </option>
              ))}
            </Select>
          </Field>
        )}
        {target && <p className="text-fg">{mergeSentence(folder, target, names)}</p>}
        {clashes.length > 0 && (
          <div className="rounded-md border border-line-strong p-3">
            <p className="mb-2 font-medium text-fg">The two folders&apos; details differ. &ldquo;{target.name}&rdquo; keeps its own:</p>
            <ul className="flex flex-col gap-1">
              {clashes.map((c) => (
                <li key={c.label}>
                  {c.label}: <span className="font-medium">{c.kept}</span> is kept; <span className="line-through text-muted">{c.dropped}</span> goes.
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </Dialog>
  );
}

export function SplitDialog({ folder, documents, names, onClose, onDone }) {
  const [name, setName] = useState("");
  const [docs, setDocs] = useState([]);
  const [keys, setKeys] = useState([]);
  const { busy, error, run } = useAction(onDone);
  const toggle = (list, set, id) => (e) => set(e.target.checked ? [...list, id] : list.filter((x) => x !== id));
  return (
    <Dialog
      open
      onClose={() => !busy && onClose()}
      title={`Split "${folder.name}"`}
      wide
      footer={footer(onClose, busy, "Split", () => run(() => splitFolder(folder.id, { name, document_ids: docs, keys })), !name.trim() || docs.length === 0)}
    >
      <div className="flex flex-col gap-4 text-sm">
        <Refusal error={error} />
        <p className="text-muted">When two {entityWord(folder.domain)}s share a folder, move one&apos;s documents into a folder of its own.</p>
        <Field label="The new folder's name">
          <Input value={name} maxLength={200} onChange={(e) => setName(e.target.value)} autoFocus />
        </Field>
        <fieldset className="flex flex-col gap-1.5">
          <legend className="mb-1 font-medium text-fg">Documents to move</legend>
          {(documents || []).map((d) => (
            <Checkbox key={d.document_id} label={d.original_name} checked={docs.includes(d.document_id)} onChange={toggle(docs, setDocs, d.document_id)} />
          ))}
        </fieldset>
        {names.length > 0 && (
          <fieldset className="flex flex-col gap-1.5">
            <legend className="mb-1 font-medium text-fg">Names to move with them (optional)</legend>
            {names.map((n) => (
              <Checkbox key={n.key} label={n.name} checked={keys.includes(n.key)} onChange={toggle(keys, setKeys, n.key)} />
            ))}
          </fieldset>
        )}
        <p className="text-fg">{splitSentence(folder, name, docs.length, keys.length)}</p>
      </div>
    </Dialog>
  );
}

export function DeleteDialog({ folder, onClose, onDone }) {
  const { busy, error, run } = useAction(onDone);
  return (
    <Dialog
      open
      onClose={() => !busy && onClose()}
      title="Delete the folder"
      footer={footer(onClose, busy, "Delete", () => run(() => deleteFolder(folder.id)), false, true)}
    >
      <div className="flex flex-col gap-3 text-sm">
        <Refusal error={error} />
        <p className="text-fg">{deleteSentence(folder)}</p>
      </div>
    </Dialog>
  );
}
