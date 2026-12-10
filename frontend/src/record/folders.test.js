// Run with `npm test`.
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  canMove,
  deleteSentence,
  detailClashes,
  detailsForm,
  detailsPayload,
  filterGroups,
  folderActions,
  groupFolders,
  kindWord,
  labelTargets,
  mergeSentence,
  mergeTargets,
  moveTargets,
  shownDetails,
  splitSentence,
  takenBy,
} from "./folders.js";

const patient = (id, name, extra = {}) => ({ id, name, kind: "entity", domain: "medical", documents: 2, ...extra });
const vendor = (id, name, extra = {}) => ({ id, name, kind: "entity", domain: "finance", documents: 1, ...extra });
const custom = (id, name, extra = {}) => ({ id, name, kind: "custom", domain: null, documents: 0, ...extra });
const system = (id, name, documents) => ({ id, name, kind: "system", domain: null, system_key: "unassigned", documents });

test("the folder list groups patients, vendors, custom and system folders, and searches names", () => {
  const all = [vendor("v1", "Lotus Print"), patient("p2", "Ravi"), patient("p1", "Asha Rao"), custom("c1", "Tax"), system("s1", "Unassigned", 3), system("s2", "Other documents", 0)];
  const groups = groupFolders(all);
  assert.deepEqual(
    groups.map((g) => [g.id, g.folders.map((f) => f.id)]),
    [["patients", ["p1", "p2"]], ["vendors", ["v1"]], ["custom", ["c1"]], ["system", ["s1"]]]
  );
  assert.deepEqual(groupFolders(all, "  asha  ").map((g) => g.id), ["patients"]);
  assert.deepEqual(groupFolders(all, "nobody"), []);
  assert.deepEqual(groupFolders(null), []);
  assert.equal(kindWord(all[0]), "Vendor");
  assert.equal(kindWord(all[3]), "Custom folder");
  assert.equal(kindWord(all[4]), "System folder");
});

test("empty patients and vendors are folded away, and a search shows them", () => {
  const gone = { documents: 0 };
  const all = [patient("p1", "Asha"), patient("p2", "Ravi", gone), vendor("v1", "Lotus", gone), custom("c1", "Tax"), system("s1", "Unassigned", 0)];
  const ids = (groups) => groups.map((g) => [g.id, g.folders.map((f) => f.id), g.empty.map((f) => f.id)]);
  // A group of only empty folders still appears; a custom folder is never folded.
  assert.deepEqual(ids(groupFolders(all)), [["patients", ["p1"], ["p2"]], ["vendors", [], ["v1"]], ["custom", ["c1"], []]]);
  assert.deepEqual(ids(groupFolders(all, "ravi")), [["patients", ["p2"], []]]);
  assert.deepEqual(ids(groupFolders(all, "  ")), ids(groupFolders(all)));
  // A merge or a move can still choose an empty one.
  assert.deepEqual(mergeTargets(all, all[0]).map((f) => f.id), ["p2"]);
  assert.deepEqual(moveTargets(all, { domain: "medical", folder_id: "p1", status: "verified" }).map((f) => f.id), ["p2"]);
});

test("the documents filter leaves empty patients and vendors out, unless in use", () => {
  const all = [patient("p1", "Asha"), patient("p2", "Ravi", { documents: 0 }), vendor("v1", "Lotus", { documents: 0 }), custom("c1", "Tax")];
  const ids = (groups) => groups.map((g) => [g.id, g.folders.map((f) => f.id)]);
  assert.deepEqual(ids(filterGroups(all)), [["patients", ["p1"]], ["custom", ["c1"]]]);
  assert.deepEqual(ids(filterGroups(all, "p2")), [["patients", ["p1", "p2"]], ["custom", ["c1"]]]);
  assert.deepEqual(filterGroups(null), []);
});

test("each kind of folder allows its own actions", () => {
  assert.deepEqual(folderActions(patient("p", "A")), {
    rename: true, details: true, names: true, merge: true, split: true, delete: false,
    deleteBlocked: "It still holds documents: merge it into another folder, or move them, first.",
  });
  const empty = folderActions(patient("p", "A", { documents: 0 }));
  assert.equal(empty.delete, true);
  assert.equal(empty.split, false);
  const label = folderActions(custom("c", "Tax", { documents: 4 }));
  assert.equal(label.delete, true);
  assert.equal(label.details || label.names || label.split, false);
  const sys = folderActions(system("s", "Unassigned", 2));
  assert.equal(sys.rename || sys.merge || sys.delete || sys.split, false);
});

test("a folder merges only into another of its kind and domain, and the dialog says what moves", () => {
  const a = vendor("a", "Lotus Print House", { documents: 3 });
  const all = [a, vendor("b", "Lotus Print House Traders"), patient("p", "Asha"), custom("c", "Tax"), system("s", "Unassigned", 1)];
  assert.deepEqual(mergeTargets(all, a).map((f) => f.id), ["b"]);
  assert.deepEqual(mergeTargets(all, all[4]), []);
  assert.equal(
    mergeSentence(a, all[1], 2),
    '3 documents and 2 names will move into "Lotus Print House Traders", which keeps its own name and details, and "Lotus Print House" will be deleted.'
  );
  assert.equal(
    mergeSentence(custom("c", "Tax", { documents: 1 }), custom("d", "Tax 2026")),
    'The 1 document labelled "Tax" will be labelled "Tax 2026" too, and "Tax" will be deleted.'
  );
});

test("two entity folders' differing details are shown before the surviving one's stay", () => {
  const from = vendor("a", "A", { gstin: "29ABCDE1234F1Z5" });
  const into = vendor("b", "B", { gstin: "27ABCDE1234F1Z5" });
  assert.deepEqual(detailClashes(from, into), [{ label: "GSTIN", kept: "27ABCDE1234F1Z5", dropped: "29ABCDE1234F1Z5" }]);
  assert.deepEqual(detailClashes(from, vendor("c", "C")), []);
  assert.deepEqual(detailClashes(patient("p", "P", { sex: "F" }), patient("q", "Q", { sex: "M" })), [{ label: "Sex", kept: "Male", dropped: "Female" }]);
});

test("a split and a delete say what will happen", () => {
  const f = patient("p", "Arjun", { documents: 4 });
  assert.equal(
    splitSentence(f, "Arjun Mehta", 2, 0),
    '"Arjun Mehta" will be made, a patient of its own, with 2 documents; later documents named as "Arjun" keep filing into "Arjun".'
  );
  assert.equal(
    splitSentence(f, " ", 1, 1),
    "a new folder will be made, a patient of its own, with 1 document and 1 name (later documents with it will file there)."
  );
  assert.match(deleteSentence(custom("c", "Tax")), /documents stay/);
  assert.match(deleteSentence(patient("p", "Ravi", { documents: 0 })), /no longer file/);
});

test("a document moves only into another folder of its own decided domain", () => {
  const folders = [patient("p1", "Asha"), patient("p2", "Ravi"), vendor("v", "Lotus"), custom("c", "Tax"), system("s", "Unassigned", 1)];
  const entry = { document_id: "d", domain: "medical", folder_id: "p1", status: "checks_passed" };
  assert.deepEqual(moveTargets(folders, entry).map((f) => f.id), ["p2"]);
  assert.deepEqual(moveTargets(folders, { ...entry, folder_id: "s" }).map((f) => f.id), ["p1", "p2"]);
  for (const bad of [{ ...entry, domain: "" }, { ...entry, domain: "other" }, { ...entry, status: "processing" }]) {
    assert.equal(canMove(bad), false);
    assert.deepEqual(moveTargets(folders, bad), []);
  }
  assert.deepEqual(labelTargets(folders).map((f) => f.id), ["c"]);
});

test("an entity's details go to the API in its own shape, and wrong ones are said first", () => {
  const p = patient("p", "Asha", { mrn: "KCL-1", date_of_birth: "1980-02-03T00:00:00Z", age_years: null, sex: "F" });
  assert.deepEqual(shownDetails(p), [
    { label: "MRN", value: "KCL-1", id: true },
    { label: "Born", value: "1980-02-03", id: false },
    { label: "Sex", value: "Female", id: false },
  ]);
  assert.deepEqual(detailsForm(p), { mrn: "KCL-1", date_of_birth: "1980-02-03", age_years: "", sex: "F" });
  assert.deepEqual(detailsPayload("medical", { mrn: " KCL-1 ", date_of_birth: "", age_years: "40", sex: "M" }), {
    details: { mrn: "KCL-1", age_years: 40, sex: "M" },
  });
  assert.ok(detailsPayload("medical", { date_of_birth: "1980-01-01", age_years: "4" }).error);
  assert.ok(detailsPayload("medical", { age_years: "4.5" }).error);
  assert.deepEqual(detailsPayload("finance", { gstin: "29abcde 1234f1z5" }), { details: { gstin: "29ABCDE1234F1Z5" } });
  assert.ok(detailsPayload("finance", { gstin: "12" }).error);
  assert.deepEqual(detailsPayload("finance", {}), { details: {} });
});

test("a name taken by another folder names that folder", () => {
  const err = { status: 409, message: JSON.stringify({ error: "merge instead", folder_id: "f2" }) };
  assert.deepEqual(takenBy(err), { folderId: "f2", message: "merge instead" });
  assert.equal(takenBy({ status: 409, message: "the folder already files documents by this name" }), null);
  assert.equal(takenBy({ status: 400, message: "{}" }), null);
});
