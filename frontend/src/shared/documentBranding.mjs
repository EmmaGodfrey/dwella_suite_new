// Mirrors backend/apps/organizations/branding.py so the screen can warn before saving.
export const MIN_CONTRAST = 4.5;
export const LOGO_MAX_BYTES = 2 * 1024 * 1024;
export const LOGO_TYPES = ["image/png", "image/jpeg", "image/webp"];
export const ACCENT_PRESETS = [
  { value: "#1d417e", label: "Dwella navy" },
  { value: "#0b5d3b", label: "Forest green" },
  { value: "#0f766e", label: "Teal" },
  { value: "#6b2f6b", label: "Plum" },
  { value: "#8a1c2b", label: "Maroon" },
  { value: "#334155", label: "Slate" },
];

export function contrastOnWhite(colour) {
  const channel = (hex) => {
    const value = parseInt(hex, 16) / 255;
    return value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
  };
  const [red, green, blue] = [1, 3, 5].map((i) => channel(colour.slice(i, i + 2)));
  return 1.05 / (0.2126 * red + 0.7152 * green + 0.0722 * blue + 0.05);
}

/** "" when the accent is empty or readable on white, otherwise the message to show. */
export function accentError(value) {
  const colour = String(value || "").trim().toLowerCase();
  if (!colour) return "";
  if (!/^#[0-9a-f]{6}$/.test(colour)) return "Use a colour such as #1d417e.";
  return contrastOnWhite(colour) < MIN_CONTRAST ? "This colour is too light to read on white. Choose a darker one." : "";
}

/** "" when the file can be uploaded as a logo, otherwise the message to show. */
export function logoError(file) {
  if (!file) return "";
  if (!LOGO_TYPES.includes(file.type)) return "Use a PNG, JPEG or WebP image.";
  return file.size > LOGO_MAX_BYTES ? "The logo must be 2 MB or smaller." : "";
}

// The form and the server must be compared as the server stores them: it trims text,
// lower-cases the colour and returns the signer as a number while the Select holds a string.
// Without this a saved form still looks edited and "Save" never goes quiet.
export const normaliseDocumentSettings = (values) => ({
  document_accent: String(values.document_accent ?? "").trim().toLowerCase(),
  document_footer_note: String(values.document_footer_note ?? "").trim(),
  lease_signatory_name: String(values.lease_signatory_name ?? "").trim(),
  lease_signatory_title: String(values.lease_signatory_title ?? "").trim(),
  show_dwella_credit: Boolean(values.show_dwella_credit),
  default_lease_signer: values.default_lease_signer ? String(values.default_lease_signer) : "",
});

export const sameDocumentSettings = (a, b) =>
  JSON.stringify(normaliseDocumentSettings(a)) === JSON.stringify(normaliseDocumentSettings(b));
