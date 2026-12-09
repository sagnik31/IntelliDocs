// src/pages/SettingsPage.jsx
//
// The desktop app's Settings page: which release this is, where its data
// is, which builds of the two models Ollama has beside the builds the evals
// measured (a different build is shown, never blocked), and the way to the
// backups and the updates on the launcher's status page
// (docs/adr/0014-desktop-release.md, docs/adr/0016-updates-from-the-app.md).
import React, { useEffect, useState } from "react";
import { fetchEnvironment, fetchModels } from "../api/client.js";
import {
  anyUnevaluated,
  appWindow,
  askWindowForStatus,
  askWindowForUpdates,
  buildStatus,
  shortDigest,
} from "../desktop.js";
import ApiErrorNotice from "../components/ApiErrorNotice.jsx";

const TONES = {
  good: "text-emerald-700",
  warn: "text-amber-700",
  bad: "text-red-700",
};

export const NOT_A_DEVICE =
  "IntelliDocs is a research demo, not a medical device. A document that passed every check has not been read by a person and may still hold a wrong value: check its values against the original before you use them. A document with flagged values needs a person to review them and sign it off.";

function SettingsPage() {
  const [env, setEnv] = useState(null);
  const [models, setModels] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    let live = true;
    fetchEnvironment()
      .then((e) => live && setEnv(e))
      .catch((e) => live && setError(e));
    fetchModels()
      .then((m) => live && setModels(m))
      .catch((e) => live && setError(e));
    return () => {
      live = false;
    };
  }, []);

  return (
    <div className="bg-white rounded-xl shadow p-6 space-y-5">
      <h1 className="text-xl font-semibold">Settings</h1>
      <p className="text-sm text-slate-700">{NOT_A_DEVICE}</p>
      {error && <ApiErrorNotice error={error} />}

      <section>
        <h2 className="text-lg font-semibold mb-2">This copy</h2>
        <dl className="text-sm grid grid-cols-[10rem_1fr] gap-y-1">
          <dt className="text-slate-500">Version</dt>
          <dd>{env?.version || "..."}</dd>
          <dt className="text-slate-500">Data folder</dt>
          <dd className="break-all font-mono text-xs">{env?.data_folder || "..."}</dd>
        </dl>
        <p className="text-xs text-slate-500 mt-2">
          The data folder holds the database, the uploaded documents, the logs and the backups. Uninstalling keeps
          it unless you ask for it to be deleted.
        </p>
      </section>

      <section>
        <h2 className="text-lg font-semibold mb-2">Updates</h2>
        <p className="text-sm text-slate-700 mb-2">
          Checking asks GitHub for the latest published release of IntelliDocs; IntelliDocs goes online for nothing else, and
          only when you ask. A newer release is installed from IntelliDocs&apos;s status page: it is checked against the
          project&apos;s signature, everything is backed up first, and IntelliDocs starts again by itself.
        </p>
        {appWindow(window) ? (
          <button
            type="button"
            onClick={() => askWindowForUpdates(window)}
            className="px-3 py-1.5 text-sm rounded-md border bg-white text-slate-700 hover:bg-slate-50"
          >
            Check for updates
          </button>
        ) : (
          <p className="text-sm text-slate-500">
            Choose Status and setup in the menu of IntelliDocs&apos;s tray icon, then Check for updates.
          </p>
        )}
      </section>

      <section>
        <h2 className="text-lg font-semibold mb-2">Backups</h2>
        <p className="text-sm text-slate-700 mb-2">
          Back up every patient and document, or restore a backup, on IntelliDocs&apos;s status page. A backup is kept in the
          data folder until you delete it; restoring one replaces everything here with the backup&apos;s, after backing up
          what is here first.
        </p>
        {appWindow(window) ? (
          <button
            type="button"
            onClick={() => askWindowForStatus(window)}
            className="px-3 py-1.5 text-sm rounded-md border bg-white text-slate-700 hover:bg-slate-50"
          >
            Open backups
          </button>
        ) : (
          <p className="text-sm text-slate-500">Choose Status in the menu of IntelliDocs&apos;s tray icon.</p>
        )}
      </section>

      <section>
        <h2 className="text-lg font-semibold mb-2">Models</h2>
        {models && !models.ollama_reachable && (
          <p role="alert" className="text-sm text-red-700 mb-2">
            Ollama is not answering, so documents can&apos;t be read. Start Ollama, or restart IntelliDocs from its tray icon.
          </p>
        )}
        {models && anyUnevaluated(models.models) && (
          <p role="alert" className="text-sm text-amber-800 bg-amber-50 border border-amber-200 rounded-md px-3 py-2 mb-2">
            Not the evaluated build: Ollama has a build of a model that differs from the one the evals measured. Results
            are still shown and still checked, but the published scores don&apos;t describe this build.
          </p>
        )}
        <table className="text-sm w-full">
          <thead>
            <tr className="text-left text-slate-500">
              <th className="py-1 pr-3 font-normal">Role</th>
              <th className="py-1 pr-3 font-normal">Model</th>
              <th className="py-1 pr-3 font-normal">Installed build</th>
              <th className="py-1 pr-3 font-normal">Evaluated build</th>
              <th className="py-1 font-normal">Status</th>
            </tr>
          </thead>
          <tbody>
            {(models?.models || []).map((m) => {
              const s = buildStatus(m);
              return (
                <tr key={m.role} className="border-t">
                  <td className="py-1 pr-3">{m.role}</td>
                  <td className="py-1 pr-3 font-mono text-xs">{m.name}</td>
                  <td className="py-1 pr-3 font-mono text-xs" title={m.digest || ""}>
                    {shortDigest(m.digest) || "-"}
                  </td>
                  <td className="py-1 pr-3 font-mono text-xs" title={m.evaluated_digest || ""}>
                    {shortDigest(m.evaluated_digest) || "-"}
                  </td>
                  <td className={`py-1 ${TONES[s.tone]}`}>{s.label}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </section>
    </div>
  );
}

export default SettingsPage;
