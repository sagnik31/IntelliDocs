import { test } from "node:test";
import assert from "node:assert/strict";
import { COLORS } from "./tokens.js";
import { PILL_CLASSES, domainLook, pillClasses, statusLook } from "./tones.js";

test("every status has a tone, an icon and a word", () => {
  for (const s of ["not_started", "processing", "checks_passed", "verified", "needs_review", "failed", "stopped"]) {
    const look = statusLook(s);
    assert.ok(look.tone && look.icon && look.label && look.short, s);
    assert.ok(COLORS.light[`status-${look.tone}`], s);
  }
  assert.equal(statusLook("verified").label, "Verified by a person");
  // A stopped document is neutral, not an error.
  assert.equal(statusLook("stopped").short, "Stopped");
  assert.notEqual(statusLook("stopped").tone, "failed");
});

test("a domain not chosen reads as such", () => {
  assert.equal(domainLook("medical").label, "Medical");
  assert.equal(domainLook(null).label, "Not chosen");
  assert.equal(domainLook("mixed").tone, "undecided");
  for (const d of ["medical", "finance", "other", null]) assert.ok(COLORS.light[`domain-${domainLook(d).tone}`]);
});

test("every pill class the code builds is spelled out for Tailwind", () => {
  for (const s of ["processing", "checks_passed", "verified", "needs_review", "failed", "stopped"]) {
    assert.ok(PILL_CLASSES.includes(pillClasses("status", statusLook(s).tone)), s);
  }
  for (const d of ["medical", "finance", "other", null]) {
    assert.ok(PILL_CLASSES.includes(pillClasses("domain", domainLook(d).tone)), String(d));
  }
});
