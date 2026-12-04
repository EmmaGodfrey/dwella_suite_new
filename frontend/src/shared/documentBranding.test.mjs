import assert from "node:assert/strict";
import { test } from "node:test";
import { ACCENT_PRESETS, accentError, logoError, normaliseDocumentSettings, sameDocumentSettings } from "./documentBranding.mjs";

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

test("a saved form is not dirty because the server tidied the values", () => {
  const stored = { document_accent: "#2a5f3c", document_footer_note: "Thanks", lease_signatory_name: "", lease_signatory_title: "",
    show_dwella_credit: false, default_lease_signer: 5 };
  // Typed upper case with spaces; the Select holds the signer as text.
  const typed = { ...stored, document_accent: " #2A5F3C ", document_footer_note: "  Thanks  ", default_lease_signer: "5" };
  assert.equal(sameDocumentSettings(typed, stored), true);
  // Missing values from the API count as empty, never as a change.
  assert.equal(sameDocumentSettings({ ...stored, lease_signatory_name: null, default_lease_signer: null }, { ...stored, lease_signatory_name: "", default_lease_signer: "" }), true);
});

test("a real edit is still seen as a change", () => {
  const stored = { document_accent: "#2a5f3c", document_footer_note: "Thanks", show_dwella_credit: false, default_lease_signer: 5 };
  for (const edit of [{ document_accent: "#111111" }, { document_footer_note: "Thank you" }, { show_dwella_credit: true },
    { default_lease_signer: "6" }, { default_lease_signer: "" }]) {
    assert.equal(sameDocumentSettings({ ...stored, ...edit }, stored), false, JSON.stringify(edit));
  }
  assert.equal(normaliseDocumentSettings({ default_lease_signer: 0 }).default_lease_signer, "");
});
