import assert from "node:assert/strict";
import test from "node:test";
import { freeTrialCopy } from "./freeTrial.js";

const config = { free_trial_notice: true, subscription_start_date: "2027-01-20" };

test("names the planned date and unit pricing before subscriptions start", () => {
  const copy = freeTrialCopy(config, new Date("2026-12-20T08:00:00Z"));
  assert.match(copy.body, /20 January 2027/);
  assert.match(copy.body, /number of units/);
  assert.equal(copy.key, "2027-01-20");
});

test("stops naming the date once it arrives in Lusaka", () => {
  assert.match(freeTrialCopy(config, new Date("2027-01-19T21:59:00Z")).body, /20 January 2027/);
  const copy = freeTrialCopy(config, new Date("2027-01-19T22:00:00Z"));
  assert.doesNotMatch(copy.body, /January/);
  assert.equal(copy.key, "later");
});

test("shows nothing when switched off or not loaded", () => {
  assert.equal(freeTrialCopy({ ...config, free_trial_notice: false }), null);
  assert.equal(freeTrialCopy(undefined), null);
});
