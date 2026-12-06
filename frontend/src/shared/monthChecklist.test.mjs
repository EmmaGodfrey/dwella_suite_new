import assert from "node:assert/strict";
import { test } from "node:test";
import {
  amountFor,
  checklistErrors,
  choicesFor,
  coverText,
  defaultChoice,
  maxMonth,
  requestBody,
} from "./monthChecklist.mjs";

const row = {
  row: "lease:b",
  status: "part_paid",
  owed: "600.00",
  ahead: [
    { month: "2027-01-01", balance: "1000.00" },
    { month: "2027-03-01", balance: "1000.00" },
  ],
};

test("months ahead add the server's next payable balances to what is owed now", () => {
  assert.equal(amountFor(row, "0"), "600.00");
  assert.equal(amountFor(row, "2"), "2600.00");
  assert.equal(amountFor(row, "3"), "", "the lease only has two more payable months");
  assert.equal(amountFor({ ...row, owed: "0.10", ahead: [{ balance: "0.20" }] }, "1"), "0.30");
});

test("choices hide what cannot apply: pending, paid-this-month, short leases", () => {
  assert.deepEqual(choicesFor({ ...row, status: "pending" }), []);
  const paid = choicesFor({ ...row, status: "paid", owed: "0.00" }).map((c) => c.value);
  assert.deepEqual(paid, ["1", "2", "custom"]);
  assert.equal(defaultChoice({ ...row, owed: "0.00" }), "1");
  assert.equal(defaultChoice({ ...row, owed: "0.00", ahead: [] }), "custom");
  assert.equal(defaultChoice(row), "0");
});

test("the month may be at most next month, across a year end", () => {
  assert.equal(maxMonth("2026-12-06"), "2027-01");
  const base = { property: "p", picks: {}, today: "2026-12-06" };
  assert.ok(checklistErrors({ ...base, month: "2027-02" }).some((e) => e.includes("next month")));
});

test("each ticked row needs a valid amount, date and method", () => {
  const ok = { amount: "100.00", paid_on: "2026-12-01", method: "cash", label: "2A" };
  const check = (pick) =>
    checklistErrors({ property: "p", month: "2026-12", today: "2026-12-06", picks: { r: pick } });
  assert.deepEqual(check(ok), []);
  for (const edit of [{ amount: "0" }, { amount: "1.001" }, { paid_on: "2026-12-07" },
    { paid_on: "2026-02-30" }, { method: "deposit" }, { reference: "x".repeat(81) }])
    assert.ok(check({ ...ok, ...edit }).length, JSON.stringify(edit));
  assert.ok(checklistErrors({ property: "", month: "2026-12", today: "2026-12-06", picks: {} }).length >= 2);
});

test("the request lists rows in a fixed order and trims references", () => {
  const body = requestBody({
    property: "p",
    month: "2026-12",
    sendReceipts: 1,
    picks: {
      "lease:z": { amount: "1", paid_on: "2026-12-01", method: "cash", reference: " a " },
      "invoice:a": { amount: "2", paid_on: "2026-12-01", method: "cash" },
    },
  });
  assert.deepEqual(body.rows.map((r) => r.row), ["invoice:a", "lease:z"]);
  assert.equal(body.rows[1].reference, "a");
  assert.equal(body.send_receipts, true);
});

test("cover text names each month and marks a part-paid last month", () => {
  assert.equal(
    coverText([
      { month: "2026-12-01", balance_after: "0.00" },
      { month: "2027-02-01", balance_after: "400.00" },
    ]),
    "Dec 2026, Feb 2027 (part)",
  );
});
