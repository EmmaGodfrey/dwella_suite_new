import assert from "node:assert/strict";
import { test } from "node:test";
import { ACCENT_PRESETS, accentError, logoError } from "./documentBranding.mjs";

test("every preset is readable on white", () => {
  for (const preset of ACCENT_PRESETS) assert.equal(accentError(preset.value), "", preset.label);
});

test("accent: empty is allowed, bad or light colours are explained", () => {
  assert.equal(accentError(""), "");
  assert.match(accentError("blue"), /such as #1d417e/);
  assert.match(accentError("#12345"), /such as #1d417e/);
  assert.match(accentError("#ffff00"), /too light/);
  assert.match(accentError("#cccccc"), /too light/);
  assert.equal(accentError("#0B5D3B"), "");
});

test("logo: only PNG, JPEG or WebP up to 2 MB", () => {
  assert.equal(logoError(null), "");
  assert.equal(logoError({ type: "image/png", size: 1000 }), "");
  assert.match(logoError({ type: "image/svg+xml", size: 1000 }), /PNG, JPEG or WebP/);
  assert.match(logoError({ type: "application/pdf", size: 1000 }), /PNG, JPEG or WebP/);
  assert.match(logoError({ type: "image/png", size: 3 * 1024 * 1024 }), /2 MB/);
});
