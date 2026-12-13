// src/components/DocumentsTable.jsx
//
// The documents table the Documents page and each folder's page share:
// the document with its type, its domain, the folder it is filed in, its
// status and upload day, and what a person can do on the row. A domain
// waiting for a person offers Confirm or Choose; a document of a decided
// domain can be moved into another patient's or vendor's folder, and any
// document labelled with custom folders. On a custom folder's page a row
// can also drop that folder's label. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.
import React, { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { chooseDomain, confirmDomain, fetchFolders, labelDocuments, moveDocument, unlabelDocument } from "../api/client.js";
import { useAuth } from "../auth/context.js";
import { PERM, can } from "../auth/permissions.js";
import { entryLabel, entryLink, entryOwner, entryType, uploadDay } from "../record/documents.js";
import { CUSTOM, canMove, entityWord, labelTargets, moveTargets } from "../record/folders.js";
import { CHOOSABLE_DOMAINS, domainWord, needOf } from "../record/routing.js";
import { DomainBadge, StatusPill } from "../ui/Badge.jsx";
import Button from "../ui/Button.jsx";
import Dialog from "../ui/Dialog.jsx";
import { Checkbox, Field, Select } from "../ui/Field.jsx";
import Menu from "../ui/Menu.jsx";
import Table from "../ui/Table.jsx";
import ApiErrorNotice from "./ApiErrorNotice.jsx";

// Move one document into a patient's or vendor's folder of its domain.
export function MoveDialog({ entry, onClose, onDone }) {
  const [folders, setFolders] = useState(null);
  const [target, setTarget] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  React.useEffect(() => {
    let live = true;
    fetchFolders({ kind: "entity", domain: entry.domain })
      .then((list) => live && setFolders(moveTargets(list, entry)))
      .catch((err) => live && setError(err));
    return () => {
      live = false;
    };
  }, [entry]);
  async function move() {
    setBusy(true);
    setError(null);
    try {
      await moveDocument(entry.document_id, target);
      onDone();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }
  const word = entityWord(entry.domain);
  const chosen = folders?.find((f) => f.id === target);
  return (
    <Dialog
      open
      onClose={() => !busy && onClose()}
      title={`Move to another ${word}`}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="primary" onClick={move} loading={busy} disabled={!target}>
            Move
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-3 text-sm">
        <ApiErrorNotice error={error} />
        {folders && folders.length === 0 && <p className="text-muted">There is no other {word} folder to move it to. Make one on the Folders page.</p>}
        {folders && folders.length > 0 && (
          <Field label={`${word[0].toUpperCase()}${word.slice(1)} folder`}>
            <Select value={target} onChange={(e) => setTarget(e.target.value)}>
              <option value="">Choose a folder</option>
              {folders.map((f) => (
                <option key={f.id} value={f.id}>
                  {f.name}
                </option>
              ))}
            </Select>
          </Field>
        )}
        <p className="text-muted">
          {chosen
            ? `"${entry.original_name}" will be filed in "${chosen.name}", and won't be filed by its printed name again.`
            : "A document you move stays where you put it: it isn't filed by its printed name again."}
        </p>
      </div>
    </Dialog>
  );
}

// Label one document with custom folders.
export function LabelsDialog({ entry, onClose, onDone }) {
  const [folders, setFolders] = useState(null);
  const [chosen, setChosen] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  React.useEffect(() => {
    let live = true;
    fetchFolders({ kind: CUSTOM })
      .then((list) => live && setFolders(labelTargets(list)))
      .catch((err) => live && setError(err));
    return () => {
      live = false;
    };
  }, []);
  async function save() {
    setBusy(true);
    setError(null);
    try {
      for (const id of chosen) await labelDocuments(id, [entry.document_id]);
      onDone();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }
  return (
    <Dialog
      open
      onClose={() => !busy && onClose()}
      title="Add to custom folders"
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="primary" onClick={save} loading={busy} disabled={chosen.length === 0}>
            Add
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-2 text-sm">
        <ApiErrorNotice error={error} />
        <p className="text-muted">A custom folder is a label: the document stays filed where it is, and shows in each folder you choose.</p>
        {folders && folders.length === 0 && <p className="text-muted">There is no custom folder yet. Make one on the Folders page.</p>}
        {(folders || []).map((f) => (
          <Checkbox
            key={f.id}
            label={f.name}
            checked={chosen.includes(f.id)}
            onChange={(e) => setChosen((c) => (e.target.checked ? [...c, f.id] : c.filter((x) => x !== f.id)))}
          />
        ))}
      </div>
    </Dialog>
  );
}

function RowActions({ entry, user, inCustom, onDone, onError }) {
  const need = can(user, PERM.reviewWrite) ? needOf(entry) : null;
  const write = can(user, PERM.folderWrite);
  const [busy, setBusy] = useState(false);
  const [dialog, setDialog] = useState("");
  async function run(call) {
    setBusy(true);
    onError(null);
    try {
      await call();
      onDone();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }
  const choices = CHOOSABLE_DOMAINS.filter((d) => need === "choose" || d !== entry.route_outcome).map((d) => ({
    label: domainWord(d),
    onSelect: () => run(() => chooseDomain(entry.document_id, d)),
  }));
  const more = [];
  if (write && canMove(entry)) more.push({ label: `Move to another ${entityWord(entry.domain)}…`, onSelect: () => setDialog("move") });
  if (write) more.push({ label: "Add to custom folders…", onSelect: () => setDialog("labels") });
  if (write && inCustom) {
    more.push({ label: "Remove from this folder", onSelect: () => run(() => unlabelDocument(inCustom, entry.document_id)) });
  }
  const finished = () => {
    setDialog("");
    onDone();
  };
  return (
    <div className="flex items-center justify-end gap-1.5 whitespace-nowrap">
      {need === "confirm" && (
        <Button size="sm" variant="primary" icon="check" loading={busy} onClick={() => run(() => confirmDomain(entry.document_id))}>
          Confirm {domainWord(entry.route_outcome)}
        </Button>
      )}
      {need && <Menu label={need === "choose" ? "Choose domain" : "Change"} items={choices} size="sm" variant={need === "choose" ? "primary" : "secondary"} />}
      {more.length > 0 && <Menu label="More" items={more} size="sm" />}
      <Link to={entryLink(entry)} className="rounded-md px-2 py-1 text-sm text-link hover:bg-subtle">
        Open
      </Link>
      {/* The dialogs sit in the row's cell: undo its right-aligned, unwrapped text. */}
      <div className="whitespace-normal text-left">
        {dialog === "move" && <MoveDialog entry={entry} onClose={() => setDialog("")} onDone={finished} />}
        {dialog === "labels" && <LabelsDialog entry={entry} onClose={() => setDialog("")} onDone={finished} />}
      </div>
    </div>
  );
}

// The header's box: checked, indeterminate (some picked) or off with why.
function SelectAllBox({ state, onChange }) {
  const ref = useRef(null);
  useEffect(() => {
    if (ref.current) ref.current.indeterminate = state.indeterminate;
  }, [state.indeterminate]);
  return (
    <input
      ref={ref}
      type="checkbox"
      className="h-4 w-4 rounded border-line-strong accent-primary"
      aria-label={state.label}
      title={state.label}
      checked={state.checked}
      disabled={state.disabled}
      onChange={onChange}
    />
  );
}

// The table. `inCustom` is the custom folder whose page shows it, if any;
// `hideFolder` drops the "Filed in" column on an entity folder's page.
// With `picked` (document ids) and `onPick(id, on)`, each row has a box to
// pick it, to act on the picked documents together; with `selectAll` (its
// state, from record/picks.js) and `onSelectAll()`, the header has a box
// that picks every row shown.
export default function DocumentsTable({ entries, loading, empty, onChanged, onError, inCustom = "", hideFolder = false, caption = "Documents", picked = null, onPick = null, selectAll = null, onSelectAll = null }) {
  const { user } = useAuth();
  const columns = [
    picked && {
      key: "pick",
      header: selectAll ? <SelectAllBox state={selectAll} onChange={onSelectAll} /> : <span className="sr-only">Pick</span>,
      className: "w-8",
      render: (e) => (
        <input
          type="checkbox"
          className="h-4 w-4 rounded border-line-strong accent-primary"
          aria-label={`Pick ${e.original_name}`}
          checked={picked.includes(e.document_id)}
          onChange={(ev) => onPick(e.document_id, ev.target.checked)}
        />
      ),
    },
    {
      key: "name",
      header: "Document",
      render: (e) => (
        <div className="min-w-0">
          <Link to={entryLink(e)} className="font-medium text-link hover:underline">
            {e.original_name}
          </Link>
          <div className="text-xs text-faint">
            {entryType(e)}
            {e.document_date ? ` · ${e.document_date}` : ""}
          </div>
        </div>
      ),
    },
    { key: "domain", header: "Domain", render: (e) => <DomainBadge domain={e.domain || e.route_outcome} /> },
    !hideFolder && {
      key: "owner",
      header: "Filed in",
      render: (e) => {
        const owner = entryOwner(e);
        return (
          <div>
            {owner.to ? (
              <Link to={owner.to} className="text-link hover:underline">
                {owner.name}
              </Link>
            ) : (
              <span className="text-muted">{owner.name}</span>
            )}
            {owner.detail && <div className="text-xs text-faint">{owner.detail}</div>}
          </div>
        );
      },
    },
    {
      key: "status",
      header: "Status",
      render: (e) => (
        <div>
          <StatusPill status={e.status} className="whitespace-nowrap" />
          {e.status !== "processing" && e.status !== "not_started" && <div className="mt-0.5 text-xs text-muted">{entryLabel(e)}</div>}
        </div>
      ),
    },
    { key: "uploaded", header: "Uploaded", className: "hidden whitespace-nowrap sm:table-cell", render: (e) => uploadDay(e.uploaded_at) },
    {
      key: "actions",
      header: <span className="sr-only">Actions</span>,
      className: "text-right",
      render: (e) => <RowActions entry={e} user={user} inCustom={inCustom} onDone={onChanged} onError={onError} />,
    },
  ].filter(Boolean);
  return <Table caption={caption} columns={columns} rows={entries || []} rowKey={(e) => e.document_id} loading={loading} empty={empty} />;
}
