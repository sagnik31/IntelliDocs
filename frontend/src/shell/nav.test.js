import { test } from "node:test";
import assert from "node:assert/strict";
import { activeItem, footerItems, navItems } from "./nav.js";

const reviewer = {
  full_name: "Dev Reviewer",
  permissions: ["folder.read", "document.read", "summary.read", "runs.read", "audit.read"],
};
const admin = { full_name: "Admin", permissions: ["staff.manage", "audit.read"] };

test("items follow the permissions", () => {
  assert.deepEqual(
    navItems(reviewer, false).map((i) => i.id),
    ["documents", "attention", "folders", "runs", "traces", "metrics", "audit"]
  );
  assert.deepEqual(
    navItems(admin, false).map((i) => i.id),
    ["audit", "staff"]
  );
  assert.deepEqual(navItems({ permissions: [] }, false), []);
  assert.deepEqual(navItems(null, false), []);
});

test("Spend shows where the organisation has finance documents", () => {
  assert.ok(!navItems(reviewer, false).some((i) => i.id === "spend"));
  const ids = navItems({ ...reviewer, domains: ["finance", "medical"] }, false).map((i) => i.id);
  assert.deepEqual(ids, ["documents", "attention", "folders", "spend", "runs", "traces", "metrics", "audit"]);
  assert.ok(!navItems({ ...reviewer, domains: ["medical"] }, false).some((i) => i.id === "spend"));
  assert.equal(activeItem(navItems({ ...reviewer, domains: ["finance"] }, false), "/spend"), "spend");
});

test("desktop mode hides Staff, Account and Log out and shows Settings", () => {
  const ids = navItems({ ...reviewer, permissions: [...reviewer.permissions, "staff.manage"] }, true).map((i) => i.id);
  assert.ok(!ids.includes("staff"));
  assert.ok(ids.includes("settings"));
  assert.deepEqual(footerItems(reviewer, true), []);
  assert.deepEqual(
    footerItems(reviewer, false).map((i) => i.id),
    ["account", "logout"]
  );
  assert.ok(!navItems(reviewer, false).some((i) => i.id === "settings"));
});

test("the active item covers nested pages", () => {
  const items = navItems(reviewer, false);
  assert.equal(activeItem(items, "/documents"), "documents");
  assert.equal(activeItem(items, "/documents/abc"), "documents");
  assert.equal(activeItem(items, "/folders/1/summary"), "folders");
  assert.equal(activeItem(items, "/folders/2"), "folders");
  assert.equal(activeItem(items, "/admin/runs/9"), "runs");
  assert.equal(activeItem(items, "/admin/traces/9"), "traces");
  assert.equal(activeItem(items, "/admin/metrics"), "metrics");
  assert.equal(activeItem(items, "/admin/audit"), "audit");
  assert.equal(activeItem(items, "/elsewhere"), "");
  assert.equal(activeItem(items, "/foldersX"), "");
});

test("the attention filter is its own item", () => {
  const items = navItems(reviewer, false);
  assert.equal(activeItem(items, "/documents", "?attention=1"), "attention");
  assert.equal(activeItem(items, "/documents", "?status=failed"), "documents");
});
