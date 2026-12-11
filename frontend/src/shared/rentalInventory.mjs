export const unitKinds = [
  ["unspecified", "Unspecified"], ["whole_property", "Whole property"], ["flat", "Flat"],
  ["room", "Room"], ["bed_space", "Bed space"], ["shop", "Shop"], ["office", "Office"],
  ["land", "Land or plot"], ["other", "Other"],
];
export const rentalPresets = [["residential", "Residential"], ["boarding", "Boarding house"], ["student", "Student accommodation"], ["commercial", "Commercial"], ["custom", "Custom"]];
export const propertyUseError = (propertyType, preset) => propertyType === "land" && ["student", "boarding"].includes(preset)
  ? "Land cannot be student accommodation or a boarding house. Choose another property type or use." : "";
export const monthlyChargeErrors = (rows = []) => rows.length > 20 ? "Use at most 20 monthly charges." : rows.some((r) => !r.name?.trim() || !Number.isFinite(Number(r.amount)) || Number(r.amount) <= 0 || !/^[0-9]+(?:\.[0-9]{1,2})?$/.test(String(r.amount)) || !["utility", "other"].includes(r.kind)) ? "Enter a name, type and positive amount with up to two decimal places for every charge." : new Set(rows.map((r) => r.name.trim().toLowerCase())).size !== rows.length ? "Use a different name for each charge." : "";
export function bedNames(room, first, count) {
  const start = Number(first), total = Number(count);
  if (!Number.isInteger(start) || start < 1 || !Number.isInteger(total) || total < 1 || total > 50) return [];
  const names = Array.from({ length: total }, (_, i) => `${room} - Bed ${start + i}`);
  return names.every((name) => name.length <= 80) ? names : [];
}
