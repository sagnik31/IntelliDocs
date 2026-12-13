// Run with `npm test`.
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  entryLabel,
  entryLink,
  entryOwner,
  entryType,
  needsTabs,
  anyProcessing,
  tabChange,
  tabOf,
  filterSearch,
  folderOptions,
  nextPageSearch,
  readFilter,
  uploadDay,
} from "./documents.js";

const P = "11111111-2222-4333-8444-555555555555";
const C = "99999999-2222-4333-8444-555555555555";
const NONE = { domain: "", status: "", attention: false, audit: false, inFolder: "", needs: "", q: "" };

test("the filter is read from the address, and anything unknown is dropped", () => {
  assert.deepEqual(readFilter(new URLSearchParams(`?folder=${P}&status=failed&attention=1`)), {
    ...NONE,
    inFolder: P,
    status: "failed",
    attention: true,
  });
  assert.deepEqual(readFilter(new URLSearchParams("?folder=../x&domain=legal&status=done&attention=yes&audit=1")), {
    ...NONE,
    audit: true,
  });
  // A stopped document is a status of its own to filter by.
  assert.equal(readFilter(new URLSearchParams("?status=stopped")).status, "stopped");
  // Needs attention and the audit samples are separate filters.
  assert.equal(readFilter(new URLSearchParams("?attention=1&audit=1")).audit, false);
});

test("the filter is written back as a search string", () => {
  assert.equal(filterSearch(NONE), "");
  assert.equal(
    filterSearch({ ...NONE, inFolder: P, status: "verified", attention: true, audit: true }),
    `?folder=${P}&status=verified&attention=1`
  );
  assert.equal(filterSearch({ ...NONE, audit: true }), "?audit=1");
  for (const f of [
    { ...NONE, inFolder: P, status: "needs_review" },
    { ...NONE, inFolder: C, domain: "finance", attention: true },
  ]) {
    assert.deepEqual(readFilter(new URLSearchParams(filterSearch(f))), f);
  }
});

test("each entry says where it stands, and a document that passed every check is never called verified", () => {
  assert.equal(entryLabel({ status: "needs_review", flagged: 3 }), "Needs review: 3 values");
  assert.equal(entryLabel({ status: "needs_review", flagged: 1 }), "Needs review: 1 value");
  assert.equal(entryLabel({ status: "needs_review", flagged: 0 }), "Reviewed, waiting for a sign-off");
  assert.equal(entryLabel({ status: "failed" }), "Failed: try again");
  assert.equal(entryLabel({ status: "stopped" }), "Stopped: process it from its page");
  assert.equal(entryLabel({ status: "checks_passed", audit_open: false }), "Passed every check, not read by a person");
  assert.equal(
    entryLabel({ status: "checks_passed", audit_open: true }),
    "Passed every check, not read by a person · Audit sample (optional): check every value"
  );
  assert.equal(entryLabel({ status: "verified" }), "Verified by a person");
});

test("an entry with something to review opens in review mode", () => {
  assert.equal(entryLink({ document_id: "d1", domain: "medical", status: "needs_review" }), "/documents/d1?review=1");
  assert.equal(entryLink({ document_id: "d1", domain: "medical", status: "checks_passed", audit_open: true }), "/documents/d1?review=1");
  assert.equal(entryLink({ document_id: "d1", status: "checks_passed", audit_open: false }), "/documents/d1");
  assert.equal(entryLink({ document_id: "d/1", status: "failed" }), "/documents/d%2F1");
  // An invoice opens in review mode too, on its own list of values.
  assert.equal(entryLink({ document_id: "d1", domain: "finance", status: "needs_review" }), "/documents/d1?review=1");
  assert.equal(entryLink({ document_id: "d1", domain: "recipes", status: "needs_review" }), "/documents/d1");
});

test("the upload day is the day in the given time zone, not the UTC date", () => {
  assert.equal(uploadDay("2026-12-01T20:00:00Z", "Asia/Kolkata"), "2026-12-02");
  assert.equal(uploadDay("2026-12-01T20:00:00Z", "UTC"), "2026-12-01");
  assert.equal(uploadDay("", "UTC"), "");
  assert.equal(uploadDay(null, "UTC"), "");
  assert.equal(uploadDay(undefined), "");
  assert.equal(uploadDay("not a date", "UTC"), "");
});

test("the next page of documents keeps the filter and adds the last document's cursor", () => {
  const at = "2026-12-01T09:00:00.123456Z";
  const page = { documents: [], next_before: at, next_before_id: P };
  assert.equal(
    nextPageSearch("?attention=1", page),
    `?attention=1&before=${encodeURIComponent(at)}&before_id=${P}`,
  );
  assert.equal(nextPageSearch("", page), `?before=${encodeURIComponent(at)}&before_id=${P}`);
  // The last page has no cursor.
  assert.equal(nextPageSearch("?attention=1", { documents: [], next_before: null, next_before_id: null }), null);
  assert.equal(nextPageSearch("", {}), null);
});

test("an entry belongs to its folder, and its type is named by its pack", () => {
  assert.deepEqual(entryOwner({ domain: "finance", folder_id: C, folder_name: "Sharma Traders" }), {
    to: `/folders/${C}`,
    name: "Sharma Traders",
    detail: "",
  });
  assert.equal(entryType({ domain: "medical", document_type: "lab_report" }), "Lab report");
  assert.equal(entryType({ domain: "finance", document_type: "tax_invoice" }), "Tax invoice");
  assert.equal(entryType({ domain: "finance", document_type: "lab_report" }), "Not yet read");
  assert.equal(entryType({ domain: "finance", document_type: null }), "Not yet read");
});

test("the folder filter always shows the folder chosen in the address", () => {
  const folders = [{ id: "f1", name: "Home" }];
  assert.deepEqual(folderOptions(folders, "", null), [{ id: "f1", label: "Home" }]);
  assert.deepEqual(folderOptions(folders, C, [{ folder_id: C, folder_name: "Old folder" }])[0], { id: C, label: "Old folder" });
  assert.deepEqual(folderOptions([], C, [])[0], { id: C, label: "Selected folder" });
});

test("the new filters: an app-made folder, what a person must do, and a search", () => {
  const F = "77777777-2222-4333-8444-555555555555";
  const f = readFilter(new URLSearchParams(`?folder=${F}&needs=confirm&q=%20scan%20`));
  assert.deepEqual(f, { ...NONE, inFolder: F, needs: "confirm", q: "scan" });
  assert.equal(filterSearch(f), `?folder=${F}&needs=confirm&q=scan`);
  assert.deepEqual(readFilter(new URLSearchParams("?folder=x&needs=everything")), NONE);
  assert.equal(readFilter(new URLSearchParams(`?q=${"a".repeat(300)}`)).q.length, 200);
  assert.equal(readFilter(new URLSearchParams("?domain=other")).domain, "other");
});

test("the Needs you tab counts each part", () => {
  const { parts, total } = needsTabs({ confirm: 2, choose: 1, review: 4 });
  assert.deepEqual(
    parts.map((p) => [p.id, p.count]),
    [
      ["confirm", 2],
      ["choose", 1],
      ["review", 4],
    ]
  );
  assert.equal(total, 7);
  assert.equal(needsTabs(undefined).total, 0);
});

test("a document uploaded to no case shows its folder, or why it has none, and its kind", () => {
  const base = { domain: "" };
  assert.deepEqual(entryOwner({ ...base, folder_id: "f", folder_name: "Asha Rao" }), { to: "/folders/f", name: "Asha Rao", detail: "" });
  assert.equal(entryOwner({ ...base, route_outcome: "undecided" }).name, "Not filed: choose its domain");
  assert.equal(entryOwner({ ...base }).name, "Not filed yet");
  assert.equal(entryType({ ...base, route_outcome: "mixed" }), "Kind not chosen");
  assert.equal(entryType({ ...base }), "Not yet read");
  assert.equal(entryType({ ...base, domain: "other" }), "Other document");
  assert.equal(entryType({ ...base, domain: "medical", document_type: "other" }), "Type not supported yet");
  assert.equal(entryType({ ...base, domain: "finance", document_type: "receipt" }), "Receipt");
});

test("the list's tabs, and polling while a document is read", () => {
  assert.equal(tabOf(NONE), "all");
  assert.equal(tabOf({ ...NONE, needs: "choose", attention: true }), "needs");
  assert.equal(tabOf({ ...NONE, audit: true }), "audit");
  assert.deepEqual(tabChange("needs", { confirm: 0, choose: 3, review: 1 }), { needs: "choose", attention: false, audit: false });
  assert.equal(tabChange("needs", {}).needs, "review");
  assert.deepEqual(tabChange("attention"), { needs: "", attention: true, audit: false });
  assert.deepEqual(tabChange("all"), { needs: "", attention: false, audit: false });
  assert.equal(anyProcessing([{ status: "verified" }, { status: "processing" }]), true);
  assert.equal(anyProcessing([{ status: "failed" }]), false);
  assert.equal(anyProcessing(null), false);
});

test("a document whose domain waits for a person opens on its page, not in review", () => {
  const e = { document_id: "d1", domain: "", status: "needs_review" };
  assert.equal(entryLink(e), "/documents/d1");
  assert.equal(entryLink({ ...e, domain: "medical" }), "/documents/d1?review=1");
});

test("a document waiting for its domain says so in the list", () => {
  const e = { domain: "", route_outcome: "undecided", status: "needs_review", flagged: 1 };
  assert.equal(entryLabel(e), "Waiting for a person to choose its domain");
  assert.equal(entryLabel({ ...e, domain: "medical" }), "Needs review: 1 value");
});
