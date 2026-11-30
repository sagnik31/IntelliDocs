import { test } from "node:test";
import assert from "node:assert/strict";

import { CONTENT_POLICY, PRINT_SANDBOX, framedDocument } from "./print.js";

test("a framed page starts with a policy that loads nothing from anywhere", () => {
  const doc = framedDocument("<p>x</p>");
  assert.ok(doc.startsWith(CONTENT_POLICY));
  assert.ok(doc.endsWith("<p>x</p>"));
  assert.match(CONTENT_POLICY, /default-src 'none'; style-src 'unsafe-inline'/);
  assert.equal(framedDocument(null), CONTENT_POLICY);
});

test("the print frame runs no script", () => {
  assert.doesNotMatch(PRINT_SANDBOX, /allow-scripts/);
  assert.match(PRINT_SANDBOX, /allow-modals/);
});
