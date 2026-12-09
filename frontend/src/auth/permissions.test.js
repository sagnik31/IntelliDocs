import { test } from "node:test";
import assert from "node:assert/strict";
import { PERM, can, homePath, multiUserScreensShown, staffPageShown } from "./permissions.js";

const owner = { permissions: [PERM.documentRead, PERM.staffManage, PERM.auditRead] };
const clinician = { permissions: [PERM.patientRead] };

test("permissions show pages; the API enforces them", () => {
  assert.equal(can(owner, PERM.staffManage), true);
  assert.equal(can(clinician, PERM.staffManage), false);
  assert.equal(can(null, PERM.patientRead), false);
});

test("the desktop app has no Staff page, even for its admin", () => {
  assert.equal(staffPageShown(owner, false), true);
  assert.equal(staffPageShown(owner, true), false);
  assert.equal(staffPageShown(clinician, false), false);
});

test("a user who can read documents starts at the documents list", () => {
  assert.equal(homePath(owner), "/documents");
  assert.equal(homePath({ permissions: [PERM.staffManage] }), "/admin/staff");
  assert.equal(homePath({ permissions: [] }), "/account");
});

test("the desktop app hides the account page, Log out and the idle warning; the server build keeps them", () => {
  assert.equal(multiUserScreensShown(true), false);
  assert.equal(multiUserScreensShown(false), true);
});
