// src/pages/FoldersPage.jsx
//
// The organisation's folders, in groups: patients and vendors (filed into
// by their names), custom folders (labels), and Unassigned and Other
// documents when they hold anything. Each shows how many documents it
// holds and how many need attention. Search by name, and make a new
// folder. See docs/adr/0019-intellidocs-routing-filing-and-folders.md.
import React, { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { fetchFolders } from "../api/client.js";
import { useAuth } from "../auth/context.js";
import { PERM, can } from "../auth/permissions.js";
import ApiErrorNotice from "../components/ApiErrorNotice.jsx";
import { NewFolderDialog } from "../components/FolderDialogs.jsx";
import { folderLink, groupFolders, shownDetails } from "../record/folders.js";
import { UPLOADED_EVENT } from "../shell/UploadDialog.jsx";
import { Badge } from "../ui/Badge.jsx";
import Button from "../ui/Button.jsx";
import { Card, EmptyState, PageHeader, Skeleton } from "../ui/Card.jsx";
import { Input } from "../ui/Field.jsx";
import Icon from "../ui/Icon.jsx";

const GROUP_HINTS = {
  patients: "Medical documents are filed by the patient's printed name.",
  vendors: "Invoices are filed by the vendor's printed name.",
  custom: "Labels you put on documents of any kind.",
  system: "Documents no name could file, and documents no pack reads.",
};

function FolderRow({ folder }) {
  const details = shownDetails(folder);
  return (
    <li>
      <Link to={folderLink(folder.id)} className="flex items-center gap-3 px-4 py-2.5 hover:bg-subtle">
        <Icon name="folder" className="h-4 w-4 shrink-0 text-faint" />
        <span className="min-w-0 flex-1">
          <span className="block truncate font-medium text-fg">{folder.name}</span>
          {details.length > 0 && <span className="block truncate text-xs text-faint">{details.map((d) => d.value).join(" · ")}</span>}
        </span>
        {folder.attention > 0 && (
          <Badge tone="warning" icon="flag" title="Documents that need attention">
            {folder.attention}
          </Badge>
        )}
        <span className="w-24 text-right text-sm text-muted">
          {folder.documents || 0} {folder.documents === 1 ? "document" : "documents"}
        </span>
      </Link>
    </li>
  );
}

function FoldersPage() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const q = params.get("q") || "";
  const [folders, setFolders] = useState(null);
  const [error, setError] = useState(null);
  const [making, setMaking] = useState(false);

  const load = useCallback(async () => {
    try {
      const list = await fetchFolders();
      setFolders(Array.isArray(list) ? list : []);
      setError(null);
    } catch (err) {
      setError(err);
    }
  }, []);

  useEffect(() => {
    load();
    window.addEventListener(UPLOADED_EVENT, load);
    return () => window.removeEventListener(UPLOADED_EVENT, load);
  }, [load]);

  const groups = groupFolders(folders, q);
  const canWrite = can(user, PERM.folderWrite);
  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="Folders"
        subtitle="Patients, vendors and your own folders. Documents are filed into them as they are read."
        actions={
          canWrite && (
            <Button variant="primary" icon="folder" onClick={() => setMaking(true)}>
              New folder
            </Button>
          )
        }
      />
      <div className="flex items-center gap-2">
        <Input
          type="search"
          placeholder="Search folders"
          aria-label="Search folders"
          className="w-64"
          value={q}
          onChange={(e) => setParams(e.target.value ? { q: e.target.value } : {}, { replace: true })}
        />
      </div>
      <ApiErrorNotice error={error} />
      {!folders && !error && (
        <Card>
          <Skeleton className="h-5 w-1/3" />
          <Skeleton className="mt-3 h-4 w-2/3" />
        </Card>
      )}
      {folders && groups.length === 0 && (
        <Card>
          <EmptyState icon="folder" title={q ? `No folder is named like "${q}".` : "No folders yet"}>
            {q ? "" : "Upload documents with the Upload button: they are filed into folders as they are read."}
          </EmptyState>
        </Card>
      )}
      {groups.map((g) => (
        <Card key={g.id} padded={false}>
          <div className="border-b border-line px-4 py-3">
            <h2 className="font-semibold text-fg">
              {g.label} <span className="ml-1 text-sm font-normal text-muted">{g.folders.length}</span>
            </h2>
            <p className="text-xs text-muted">{GROUP_HINTS[g.id]}</p>
          </div>
          <ul className="divide-y divide-line">
            {g.folders.map((f) => (
              <FolderRow key={f.id} folder={f} />
            ))}
          </ul>
        </Card>
      ))}
      {making && (
        <NewFolderDialog
          onClose={() => setMaking(false)}
          onDone={(f) => {
            setMaking(false);
            if (f?.id) navigate(folderLink(f.id));
            else load();
          }}
        />
      )}
    </div>
  );
}

export default FoldersPage;
