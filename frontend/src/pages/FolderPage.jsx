// src/pages/FolderPage.jsx
//
// One folder: its name, kind and domain; an entity folder's details and the
// names it files documents by, each editable; its documents (the documents
// table, scoped); a patient's or vendor's folder summary, in its own tab;
// questions about its documents (Ask; a custom folder's may name several
// patients and vendors, each value naming whose it is);
// and what a person can do to it (rename, add a name,
// merge, split, delete), each in a dialog that says what will happen. A
// link to a patient's or invoice folder of the old kind finds no folder
// here, and says where those records are. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.
import React, { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { fetchDocuments, fetchFolder, fetchFolders, removeFolderName } from "../api/client.js";
import { useAuth } from "../auth/context.js";
import { PERM, can } from "../auth/permissions.js";
import ApiErrorNotice from "../components/ApiErrorNotice.jsx";
import ChatPanel from "../components/ChatPanel.jsx";
import DocumentsTable from "../components/DocumentsTable.jsx";
import ExportButton from "../components/ExportButton.jsx";
import SummaryView from "../components/SummaryView.jsx";
import {
  AddNameDialog,
  DeleteDialog,
  DetailsDialog,
  MergeDialog,
  RenameDialog,
  SplitDialog,
} from "../components/FolderDialogs.jsx";
import { anyProcessing, nextPageSearch } from "../record/documents.js";
import { CUSTOM, ENTITY, SYSTEM, entityWord, folderActions, folderLink, kindWord, shownDetails } from "../record/folders.js";
import { UPLOADED_EVENT } from "../shell/UploadDialog.jsx";
import { DomainBadge } from "../ui/Badge.jsx";
import Button from "../ui/Button.jsx";
import { Card, Notice, PageHeader, Skeleton } from "../ui/Card.jsx";
import Menu from "../ui/Menu.jsx";
import Tabs from "../ui/Tabs.jsx";

const POLL_MS = 4000;

function SideCard({ folder, canWrite, onEdit, onAddName, onRemoved, onError }) {
  const details = shownDetails(folder);
  const [removing, setRemoving] = useState("");
  async function remove(key) {
    setRemoving(key);
    onError(null);
    try {
      await removeFolderName(folder.id, key);
      onRemoved();
    } catch (err) {
      onError(err);
    } finally {
      setRemoving("");
    }
  }
  return (
    <Card className="flex flex-col gap-4 text-sm">
      <div>
        <div className="mb-2 flex items-center justify-between">
          <h2 className="font-semibold text-fg">Details</h2>
          {canWrite && (
            <Button size="sm" onClick={onEdit}>
              Edit
            </Button>
          )}
        </div>
        {details.length === 0 ? (
          <p className="text-muted">
            None recorded. {folder.domain === "medical" ? "With an MRN, the patient-match check compares the ID printed on each document." : ""}
          </p>
        ) : (
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
            {details.map((d) => (
              <React.Fragment key={d.label}>
                <dt className="text-muted">{d.label}</dt>
                <dd className={`min-w-0 break-words text-fg${d.id ? " font-mono" : ""}`}>{d.value}</dd>
              </React.Fragment>
            ))}
          </dl>
        )}
      </div>
      <div>
        <div className="mb-2 flex items-center justify-between">
          <h2 className="font-semibold text-fg">Files documents named</h2>
          {canWrite && (
            <Button size="sm" onClick={onAddName}>
              Add a name
            </Button>
          )}
        </div>
        {folder.names.length === 0 ? (
          <p className="text-muted">No name: only documents you move here are filed here.</p>
        ) : (
          <ul className="flex flex-col gap-1">
            {folder.names.map((n) => (
              <li key={n.key} className="flex items-center justify-between gap-2">
                <span className="text-fg">{n.name}</span>
                {canWrite && (
                  <Button size="sm" variant="quiet" loading={removing === n.key} onClick={() => remove(n.key)} aria-label={`Stop filing documents named ${n.name}`}>
                    Remove
                  </Button>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </Card>
  );
}

function FolderPage() {
  const { id } = useParams();
  const { user } = useAuth();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const [folder, setFolder] = useState(null);
  const [missing, setMissing] = useState(false);
  const [entries, setEntries] = useState(null);
  const [next, setNext] = useState(null);
  const [siblings, setSiblings] = useState([]);
  const [error, setError] = useState(null);
  const [actionError, setActionError] = useState(null);
  const [dialog, setDialog] = useState("");
  const shown = useRef(id);
  shown.current = id;
  const search = `?folder=${encodeURIComponent(id)}`;

  const loadFolder = useCallback(async () => {
    try {
      const f = await fetchFolder(id);
      if (shown.current !== id) return;
      setFolder(f);
      setMissing(false);
      if (f.kind !== SYSTEM) {
        fetchFolders({ kind: f.kind, domain: f.domain || "" })
          .then((list) => shown.current === id && setSiblings(Array.isArray(list) ? list : []))
          .catch(() => {});
      }
    } catch (err) {
      if (shown.current !== id) return;
      if (err?.status === 404 || err?.status === 400) setMissing(true);
      else setError(err);
    }
  }, [id]);

  const loadDocuments = useCallback(
    async (background = false) => {
      try {
        const data = await fetchDocuments(search, { background });
        if (shown.current !== id) return;
        setEntries(data.documents);
        setNext(nextPageSearch(search, data));
      } catch (err) {
        if (!background && shown.current === id && err?.status !== 400) setError(err);
      }
    },
    [id, search]
  );

  useEffect(() => {
    setFolder(null);
    setEntries(null);
    setMissing(false);
    setError(null);
    setDialog("");
    loadFolder();
    loadDocuments();
  }, [loadFolder, loadDocuments]);

  useEffect(() => {
    if (!anyProcessing(entries)) return undefined;
    const t = setTimeout(() => loadDocuments(true), POLL_MS);
    return () => clearTimeout(t);
  }, [entries, loadDocuments]);

  useEffect(() => {
    const again = () => loadDocuments(true);
    window.addEventListener(UPLOADED_EVENT, again);
    return () => window.removeEventListener(UPLOADED_EVENT, again);
  }, [loadDocuments]);

  async function loadOlder() {
    try {
      const data = await fetchDocuments(next);
      setEntries((prev) => [...(prev || []), ...data.documents]);
      setNext(nextPageSearch(search, data));
    } catch (err) {
      setError(err);
    }
  }

  if (missing) {
    return (
      <div className="flex flex-col gap-4">
        <PageHeader title="Folder not found" />
        <Notice title="There is no such folder">
          It may have been merged into another or deleted. A patient or invoice folder of the old kind isn&apos;t a folder here: its records stay where they
          were until the database is reset.{" "}
          <Link to="/folders" className="text-link underline">
            All folders
          </Link>
        </Notice>
      </div>
    );
  }
  if (!folder) {
    return (
      <div className="flex flex-col gap-4">
        <ApiErrorNotice error={error} />
        {!error && (
          <Card>
            <Skeleton className="h-6 w-1/3" />
            <Skeleton className="mt-3 h-4 w-1/2" />
          </Card>
        )}
      </div>
    );
  }

  const counted = { ...folder, documents: entries ? entries.length : 0 };
  const allowed = folderActions(counted);
  const canWrite = can(user, PERM.folderWrite);
  const canDelete = can(user, PERM.folderDelete);
  const items = [];
  if (canWrite && allowed.rename) items.push({ label: "Rename…", onSelect: () => setDialog("rename") });
  if (canWrite && allowed.names) items.push({ label: "Add a name…", onSelect: () => setDialog("name") });
  if (canWrite && allowed.merge) items.push({ label: "Merge into…", onSelect: () => setDialog("merge") });
  if (canWrite && allowed.split) items.push({ label: "Split…", onSelect: () => setDialog("split") });
  if (canDelete && (allowed.delete || allowed.deleteBlocked)) {
    items.push({ label: allowed.delete ? "Delete…" : "Delete (empty it first)", danger: true, disabled: !allowed.delete, onSelect: () => setDialog("delete") });
  }
  const done = () => {
    setDialog("");
    loadFolder();
    loadDocuments(true);
  };
  // A patient's or vendor's folder has a summary, for those who may read it.
  const summarised = folder.kind === ENTITY && can(user, PERM.summaryRead);
  // A patient's, vendor's or custom folder can be asked about; a system
  // folder holds documents no one is filed under yet, or no pack reads.
  const askable = folder.kind !== SYSTEM && can(user, PERM.documentRead);
  // Every folder's documents can be exported by whoever may read them.
  const exportable = can(user, PERM.documentRead) && can(user, PERM.folderRead);
  const asked = params.get("tab");
  const tab = summarised && asked === "summary" ? "summary" : askable && asked === "ask" ? "ask" : "documents";
  const subtitle =
    folder.kind === ENTITY
      ? `Documents whose printed ${entityWord(folder.domain)} has one of this folder's names are filed here.`
      : folder.kind === CUSTOM
        ? "A label: each document here is also filed in its own patient's or vendor's folder."
        : folder.system_key === "unassigned"
          ? "No name could be read to file these documents. Move each into its folder."
          : "Documents no pack reads. They are kept with their pages.";

  return (
    <div className="flex flex-col gap-4">
      <Link to="/folders" className="text-sm text-link hover:underline">
        ← All folders
      </Link>
      <PageHeader
        title={folder.name}
        subtitle={subtitle}
        actions={
          (exportable || items.length > 0) && (
            <div className="flex items-center gap-2">
              {exportable && <ExportButton owner={{ folderId: folder.id }} />}
              {items.length > 0 && <Menu label="Actions" items={items} />}
            </div>
          )
        }
      >
        <div className="mt-2 flex items-center gap-2 text-sm text-muted">
          <span>{kindWord(folder)}</span>
          {folder.domain && <DomainBadge domain={folder.domain} />}
        </div>
      </PageHeader>
      <div className="flex flex-col gap-2">
        <ApiErrorNotice error={error} />
        <ApiErrorNotice error={actionError} />
      </div>
      <div className={folder.kind === ENTITY ? "grid gap-4 lg:grid-cols-[1fr_18rem]" : ""}>
        <Card padded={false} className="min-w-0">
          {summarised || askable ? (
            <div className="px-2 pt-1">
              <Tabs
                label={`${folder.name}: documents${summarised ? ", summary" : ""} and questions`}
                tabs={[
                  { id: "documents", label: "Documents", count: entries ? entries.length : undefined },
                  summarised && { id: "summary", label: "Summary" },
                  askable && { id: "ask", label: "Ask" },
                ].filter(Boolean)}
                value={tab}
                onChange={(t) => setParams(t === "documents" ? {} : { tab: t }, { replace: true })}
              />
            </div>
          ) : (
            <div className="border-b border-line px-4 py-3">
              <h2 className="font-semibold text-fg">Documents</h2>
            </div>
          )}
          {tab === "summary" ? (
            <SummaryView id={folder.id} title={`${folder.name}: summary`} />
          ) : tab === "ask" ? (
            <div className="p-4">
              <ChatPanel key={folder.id} owner={{ folderId: folder.id, domain: folder.kind === ENTITY ? folder.domain : null }} startOpen />
            </div>
          ) : (
            <>
              <DocumentsTable
                caption={`Documents in ${folder.name}`}
                entries={entries}
                loading={!entries && !error}
                empty={folder.kind === CUSTOM ? "No document has this label yet. Add one from a document's row: More, then Add to custom folders." : "No documents here."}
                onChanged={() => {
                  loadDocuments(true);
                  loadFolder();
                }}
                onError={setActionError}
                inCustom={folder.kind === CUSTOM ? folder.id : ""}
                hideFolder={folder.kind !== CUSTOM}
              />
              {entries && next && (
                <div className="px-4 py-3">
                  <Button size="sm" onClick={loadOlder}>
                    Older documents
                  </Button>
                </div>
              )}
            </>
          )}
        </Card>
        {folder.kind === ENTITY && (
          <SideCard
            folder={folder}
            canWrite={canWrite}
            onEdit={() => setDialog("details")}
            onAddName={() => setDialog("name")}
            onRemoved={loadFolder}
            onError={setActionError}
          />
        )}
      </div>
      {dialog === "rename" && <RenameDialog folder={folder} onClose={() => setDialog("")} onDone={done} />}
      {dialog === "name" && <AddNameDialog folder={folder} onClose={() => setDialog("")} onDone={done} />}
      {dialog === "details" && <DetailsDialog folder={folder} onClose={() => setDialog("")} onDone={done} />}
      {dialog === "merge" && (
        <MergeDialog
          folder={counted}
          folders={siblings}
          names={folder.names.length}
          onClose={() => setDialog("")}
          onDone={(effect) => (effect?.folder_id ? navigate(folderLink(effect.folder_id)) : navigate("/folders"))}
        />
      )}
      {dialog === "split" && (
        <SplitDialog
          folder={folder}
          documents={entries}
          names={folder.names}
          onClose={() => setDialog("")}
          onDone={(out) => (out?.folder?.id ? navigate(folderLink(out.folder.id)) : done())}
        />
      )}
      {dialog === "delete" && <DeleteDialog folder={counted} onClose={() => setDialog("")} onDone={() => navigate("/folders")} />}
    </div>
  );
}

export default FolderPage;
