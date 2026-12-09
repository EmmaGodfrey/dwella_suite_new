import test from "node:test";
import assert from "node:assert/strict";
import { BULK_COLUMNS, bulkApiErrors, bulkHistoryErrors, bulkRequest } from "./bulkPaymentHistory.mjs";

const today = "2026-12-08";
const row = { nrc: "123456/10/1", phone: "", month: "2026-11", amount: "1000.00", paid_on: today, method: "cash", reference: "", notes: "" };

test("accepts many months for one tenant and phone-only tenants", () => {
  assert.deepEqual(bulkHistoryErrors([row, { ...row, month: "2026-10" }, { ...row, nrc: "", phone: "0971234567" }], today), []);
  assert.ok(BULK_COLUMNS.startsWith("NRC,Phone,"));
  assert.ok(!BULK_COLUMNS.includes("ID"));
});
test("rejects missing and malformed tenant identifiers", () => {
  assert.match(bulkHistoryErrors([{ ...row, nrc: "" }], today).join(" "), /NRC or phone/);
  assert.match(bulkHistoryErrors([{ ...row, nrc: "123" }], today).join(" "), /full NRC/);
  assert.match(bulkHistoryErrors([{ ...row, phone: "not a phone" }], today).join(" "), /valid tenant phone/);
});
test("validates dates, money, methods, limits and row numbers", () => {
  const errors = bulkHistoryErrors([row, { ...row, amount: "1.111", paid_on: "2027-01-01", month: "2027-02", method: "barter" }], today);
  assert.ok(errors.length >= 4);
  assert.ok(errors.every((error) => error.startsWith("Row 2:")));
  assert.match(bulkHistoryErrors([], today).join(" "), /1 and 100/);
  assert.match(bulkHistoryErrors(Array(101).fill(row), today).join(" "), /1 and 100/);
  assert.deepEqual(bulkHistoryErrors([{ ...row, month: "2027-01" }], today), []);
});
test("drops parser-only errors from payload but preserves payment details", () => {
  assert.deepEqual(bulkRequest([{ ...row, error: "Original cell error" }]), { rows: [row] });
});
test("field errors retain their spreadsheet row", () => {
  const messages = bulkApiErrors({ data: { rows: [{}, { amount: ["Too many decimals."] }] } });
  assert.deepEqual(messages, ["Row 2: amount: Too many decimals."]);
  assert.deepEqual(bulkApiErrors({ message: "Changed. Review again." }), ["Changed. Review again."]);
});
