import assert from "node:assert/strict";
import { test } from "node:test";
import { historyErrors } from "./paymentHistory.mjs";
const row = { month: "2026-01", amount: "1000.00", paid_on: "2026-01-05", method: "cash" };
test("history validates dates, money, repeated months and tenant before preview", () => {
  assert.deepEqual(historyErrors("tenant", [row], "2026-12-05"), []);
  for (const edit of [{ amount: "Infinity" }, { amount: "1.001" }, { paid_on: "2026-02-30" },
    { paid_on: "2027-01-01" }, { month: "2026-13" }, { method: "deposit" }])
    assert.ok(historyErrors("tenant", [{ ...row, ...edit }], "2026-12-05").length);
  assert.ok(historyErrors("", [row], "2026-12-05").length);
  assert.ok(historyErrors("tenant", [row, row], "2026-12-05").length);
});
