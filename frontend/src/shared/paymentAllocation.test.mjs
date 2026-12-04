import assert from "node:assert/strict";
import { test } from "node:test";
import { allocatePayment, oldestFirst } from "./paymentAllocation.mjs";

const inv = (reference, period, balance, due = period) => ({ id: reference, reference, period_start: period, due_date: due, balance });

test("oldest period first, whatever order the list arrives in", () => {
  const list = [inv("C", "2026-12-01", "1000.00"), inv("A", "2026-10-01", "1000.00"), inv("B", "2026-11-01", "1000.00")];
  assert.deepEqual(oldestFirst(list).map((row) => row.reference), ["A", "B", "C"]);
});

test("an opening balance with no period sorts by its due date", () => {
  const list = [inv("RENT", "2026-12-01", "100.00"), { id: "OB", reference: "OB", period_start: null, due_date: "2026-08-15", balance: "50.00" }];
  assert.deepEqual(oldestFirst(list).map((row) => row.reference), ["OB", "RENT"]);
});

test("spills into the next invoice and leaves a part payment", () => {
  const { rows, owed, surplus } = allocatePayment([inv("A", "2026-10-01", "1000.00"), inv("B", "2026-11-01", "1000.00")], "1500.00");
  assert.deepEqual(rows.map((row) => [row.reference, row.applied, row.balanceAfter]), [["A", 1000, 0], ["B", 500, 500]]);
  assert.equal(owed, 2000);
  assert.equal(surplus, 0);
});

test("money beyond everything owed is reported as surplus", () => {
  const { rows, surplus } = allocatePayment([inv("A", "2026-10-01", "400.50")], "1000");
  assert.equal(rows[0].applied, 400.5);
  assert.equal(surplus, 599.5);
});

test("no invoices means everything is surplus; cents do not drift", () => {
  assert.equal(allocatePayment([], "250").surplus, 250);
  const { rows } = allocatePayment([inv("A", "2026-10-01", "0.10"), inv("B", "2026-11-01", "0.20")], "0.30");
  assert.deepEqual(rows.map((row) => row.applied), [0.1, 0.2]);
});

test("zero, blank and settled invoices apply nothing", () => {
  assert.deepEqual(allocatePayment([inv("A", "2026-10-01", "0.00")], "5").rows, []);
  assert.equal(allocatePayment([inv("A", "2026-10-01", "10.00")], "").rows.length, 0);
});
