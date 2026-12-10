import { test } from "node:test";
import assert from "node:assert/strict";

import {
  FOLDER_EXPORT_WARNING,
  SELECTION_EXPORT_WARNING,
  exportDialog,
  chooseSaveTarget,
  exportFileName,
  exportSavedMessage,
  missingOriginalsOf,
  saveFile,
} from "./download.js";

test("the count of missing originals is read from the export's header", () => {
  assert.equal(missingOriginalsOf("2"), 2);
  assert.equal(missingOriginalsOf("0"), 0);
  assert.equal(missingOriginalsOf(null), 0);
  assert.equal(missingOriginalsOf("x"), 0);
  assert.equal(missingOriginalsOf("-1"), 0);
});

test("a saved export says when originals were missing", () => {
  assert.equal(exportSavedMessage(0), "Export saved.");
  assert.equal(exportSavedMessage(1), "Export saved, but 1 original file was missing.");
  assert.equal(exportSavedMessage(3), "Export saved, but 3 original files were missing.");
});

test("the export is named by the local date, never the patient", () => {
  assert.equal(exportFileName(new Date(2026, 0, 5, 23, 59)), "intellidocs-export-2026-01-05.zip");
});

test("the warning says the file leaves the app's protection", () => {
  assert.match(FOLDER_EXPORT_WARNING, /outside IntelliDocs's protection/);
  assert.match(SELECTION_EXPORT_WARNING, /outside IntelliDocs's protection/);
});

test("a folder's export speaks of the folder, a selection's of the picked documents", () => {
  assert.deepEqual(exportDialog({ folderId: "f1" }), {
    title: "Export this folder's documents",
    warning: FOLDER_EXPORT_WARNING,
  });
  assert.deepEqual(exportDialog({ documentIds: ["a", "b"] }), {
    title: "Export 2 picked documents",
    warning: SELECTION_EXPORT_WARNING,
  });
  assert.equal(exportDialog({ documentIds: ["a"] }).title, "Export 1 picked document");
  assert.doesNotMatch(SELECTION_EXPORT_WARNING, /folder's|summary/);
});

test("the save dialog: a handle, null on cancel, undefined without one", async () => {
  const handle = {};
  let asked;
  const win = {
    showSaveFilePicker: async (opts) => {
      asked = opts;
      return handle;
    },
  };
  assert.equal(await chooseSaveTarget(win, "a.zip"), handle);
  assert.equal(asked.suggestedName, "a.zip");

  const cancel = new Error("cancelled");
  cancel.name = "AbortError";
  assert.equal(await chooseSaveTarget({ showSaveFilePicker: async () => Promise.reject(cancel) }, "a.zip"), null);
  assert.equal(await chooseSaveTarget({}, "a.zip"), undefined);
  await assert.rejects(chooseSaveTarget({ showSaveFilePicker: async () => Promise.reject(new Error("x")) }, "a.zip"));
});

test("a chosen file gets the whole blob and is closed", async () => {
  const written = [];
  let closed = false;
  const handle = {
    createWritable: async () => ({
      write: async (b) => written.push(b),
      close: async () => {
        closed = true;
      },
    }),
  };
  const blob = new Blob(["PK"]);
  await saveFile(handle, blob, "a.zip", null);
  assert.deepEqual(written, [blob]);
  assert.ok(closed);
});

test("without a handle the browser downloads it under the name", async () => {
  const clicked = [];
  const doc = {
    body: { appendChild() {} },
    createElement: () => {
      const a = { click: () => clicked.push({ href: a.href, download: a.download }), remove() {} };
      return a;
    },
  };
  await saveFile(undefined, new Blob(["PK"]), "a.zip", doc);
  assert.equal(clicked.length, 1);
  assert.equal(clicked[0].download, "a.zip");
  assert.match(clicked[0].href, /^blob:/);
});
