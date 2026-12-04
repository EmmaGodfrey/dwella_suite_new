import assert from "node:assert/strict";
import { test } from "node:test";
import { detectOperator, isValidMobile, mobileNumberError, normalizeZambianMobile } from "./phone.mjs";

test("every local and international format normalises the same", () => {
  for (const raw of ["0971234567", "971234567", "260971234567", "+260971234567", "00260971234567", "(097) 123-4567", "+260 97 123 4567"]) {
    assert.equal(normalizeZambianMobile(raw), "+260971234567", raw);
  }
});

test("network is read from the prefix", () => {
  assert.equal(detectOperator("096 123 4567"), "mtn");
  assert.equal(detectOperator("+260761234567"), "mtn");
  assert.equal(detectOperator("0971234567"), "airtel");
  assert.equal(detectOperator("260771234567"), "airtel");
  assert.equal(detectOperator("095-123-4567"), "zamtel");
  assert.equal(detectOperator("751234567"), "zamtel");
  assert.equal(detectOperator("0561234567"), "mtn");
  assert.equal(detectOperator("+260 57 123 4567"), "airtel");
  assert.equal(detectOperator("055-123-4567"), "zamtel");
});

test("incomplete, foreign and unrecognised numbers give no network", () => {
  for (const raw of ["", "097", "+442079460958", "0981234567", "0581234567", "0501234567", "not a number"]) assert.equal(detectOperator(raw), "", raw);
  assert.equal(isValidMobile("0981234567"), true);
  assert.equal(isValidMobile("097123"), false);
});

test("letters and symbols are rejected, not stripped", () => {
  for (const raw of ["097abc1234567", "0971234567x", "097-123-4567 ext 2", "+260971234567#", "097+1234567", "٠٩٧١٢٣٤٥٦٧"]) {
    assert.equal(normalizeZambianMobile(raw), null, raw);
    assert.equal(detectOperator(raw), "", raw);
    assert.equal(isValidMobile(raw), false, raw);
  }
});

test("a number is usable only when its network is recognised", () => {
  assert.equal(mobileNumberError("0971234567"), "");
  assert.equal(mobileNumberError("+260 75 123 4567"), "");
  assert.match(mobileNumberError("0981234567"), /do not recognise/);
  assert.match(mobileNumberError("097123"), /valid Zambian mobile number/);
  assert.match(mobileNumberError("097abc1234567"), /valid Zambian mobile number/);
});
