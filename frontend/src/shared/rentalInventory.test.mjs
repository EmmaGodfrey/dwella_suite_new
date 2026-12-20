import assert from "node:assert/strict";
import test from "node:test";
import { extrasStart, extrasStartError } from "./rentalInventory.mjs";

const today = new Date(2026, 11, 20);
const charge = [{ name: "Water", amount: "150" }];

test("a future lease starts its extras with the lease", () => {
  const lease = { start_date: "2027-01-01", end_date: "2027-12-31", monthly_charges: charge };
  assert.deepEqual(extrasStart(lease, today), { running: false, month: "2027-01", min: "2027-01", max: "2027-12" });
  assert.equal(extrasStartError(lease, today), "");
});

test("a running lease starts its extras this month unless an earlier month is chosen", () => {
  const lease = { start_date: "2026-06-01", end_date: "2027-05-31", monthly_charges: charge };
  assert.equal(extrasStart(lease, today).month, "2026-12");
  assert.equal(extrasStart({ ...lease, monthly_charges_from: "2026-06" }, today).month, "2026-06");
  assert.notEqual(extrasStartError({ ...lease, monthly_charges_from: "2026-05" }, today), "");
  assert.equal(extrasStartError({ ...lease, monthly_charges_from: "2026-05", monthly_charges: [] }, today), "");
});
