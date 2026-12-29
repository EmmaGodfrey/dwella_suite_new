import assert from "node:assert/strict";
import test from "node:test";
import { termsAccepted } from "./terms.js";

test("a tick counts only for the version it was given for", () => {
  assert.equal(termsAccepted("", "2026-12-29"), false);
  assert.equal(termsAccepted("2026-12-29", "2026-12-29"), true);
  // The registration query refreshed with newer terms while the box was ticked.
  assert.equal(termsAccepted("2026-12-29", "2027-01-01"), false);
});

test("terms that have not loaded cannot be accepted", () => {
  assert.equal(termsAccepted(undefined, undefined), false);
  assert.equal(termsAccepted("", ""), false);
});
