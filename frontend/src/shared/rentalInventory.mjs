export const unitKinds = [
  ["unspecified", "Unspecified"], ["whole_property", "Whole property"], ["flat", "Flat"],
  ["room", "Room"], ["bed_space", "Bed space"], ["shop", "Shop"], ["office", "Office"],
  ["land", "Land or plot"], ["other", "Other"],
];
export const rentalPresets = [["residential", "Residential"], ["boarding", "Boarding house"], ["student", "Student accommodation"], ["commercial", "Commercial"], ["custom", "Custom"]];
export const propertyUseError = (propertyType, preset) => propertyType === "land" && ["student", "boarding"].includes(preset)
  ? "Land cannot be student accommodation or a boarding house. Choose another property type or use." : "";
export const monthlyChargeErrors = (rows = []) => rows.length > 20 ? "Use at most 20 monthly charges." : rows.some((r) => !r.name?.trim() || !Number.isFinite(Number(r.amount)) || Number(r.amount) <= 0 || !/^[0-9]+(?:\.[0-9]{1,2})?$/.test(String(r.amount)) || !["utility", "other"].includes(r.kind)) ? "Enter a name, type and positive amount with up to two decimal places for every charge." : new Set(rows.map((r) => r.name.trim().toLowerCase())).size !== rows.length ? "Use a different name for each charge." : "";
// Extras on a tenancy already running begin this month unless an earlier month is chosen.
export const extrasStart = (lease, today = new Date()) => {
  const now = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}`;
  const start = (lease.start_date || "").slice(0, 7), end = (lease.end_date || "").slice(0, 7);
  const running = Boolean(start && start < now);
  return { running, month: !running ? start : lease.monthly_charges_from || (end && end < now ? end : now), min: start, max: end };
};
export const extrasStartError = (lease, today) => {
  const { running, month, min, max } = extrasStart(lease, today);
  return running && lease.monthly_charges?.length && (!/^\d{4}-\d{2}$/.test(month) || month < min || (max && month > max)) ? "Choose a month within the lease dates." : "";
};
export const rentsByBed = (use) => ["student", "boarding"].includes(use);
export function bedNames(room, first, count) {
  const start = Number(first), total = Number(count);
  if (!Number.isInteger(start) || start < 1 || !Number.isInteger(total) || total < 1 || total > 50) return [];
  const names = Array.from({ length: total }, (_, i) => `${room} - Bed ${start + i}`);
  return names.every((name) => name.length <= 80) ? names : [];
}
