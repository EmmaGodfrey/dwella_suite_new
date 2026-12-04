import assert from "node:assert/strict";
import { test } from "node:test";
import { checkoutView, paymentFeedback } from "./paymentFeedback.mjs";

test("native phone authorization remains pending until verified receipt", () => {
  const collection = { channel: "mobile-money", status: "pending", provider_status: "pay-offline" };
  for (const delayed of [false, true]) {
    const feedback = paymentFeedback({ stage: "idle", collection, delayed });
    assert.equal(feedback.title, "Approve payment on your phone");
    assert.equal(feedback.kind, "waiting");
  }
  assert.equal(paymentFeedback({ stage: "error", collection }).kind, "waiting");
});

test("provider return and elapsed time cannot create a success state", () => {
  for (const returnedKind of ["success", "pending", "close"]) {
    for (const delayed of [false, true]) {
      const state = paymentFeedback({ stage: "checking", returnedKind, delayed,
        collection: { status: "pending" } });
      assert.equal(state.kind, "waiting");
      assert.equal(state.working, true);
    }
  }
  assert.notEqual(paymentFeedback({ stage: "checking", collection: { status: "successful" } }).kind, "confirmed");
});

test("unfinished card checkout is resumable and never shown as success", () => {
  const card = { channel: "card", status: "pending" };
  // Reload or return without a callback: open checkout, no spinner.
  for (const stage of ["idle", undefined]) {
    const state = paymentFeedback({ stage, collection: card });
    assert.equal(state.kind, "open");
    assert.equal(state.resumable, true);
    assert.notEqual(state.working, true);
  }
  // Closed popup after the server check settles.
  assert.equal(paymentFeedback({ stage: "idle", returnedKind: "close", collection: card }).kind, "open");
  // Bank verification outstanding.
  const auth = { ...card, provider_status: "3ds-auth-required" };
  for (const returnedKind of [null, "close"]) {
    for (const stage of ["idle", "checking"]) {
      const state = paymentFeedback({ stage, returnedKind, collection: auth });
      assert.equal(state.kind, "authentication");
      assert.notEqual(state.working, true);
    }
  }
  // A reported completion keeps waiting briefly for the server, then explains.
  assert.equal(paymentFeedback({ stage: "checking", returnedKind: "success", collection: auth }).kind, "waiting");
  assert.equal(paymentFeedback({ stage: "checking", returnedKind: "success", delayed: true, collection: auth }).kind, "authentication");
  // Popup still open, and server outcomes, take precedence.
  assert.equal(paymentFeedback({ stage: "provider", collection: auth }).kind, "provider");
  assert.equal(paymentFeedback({ stage: "idle", collection: { ...auth, status: "successful", payment_id: "r" } }).kind, "confirmed");
  assert.equal(paymentFeedback({ stage: "idle", collection: { ...auth, status: "expired" } }).kind, "expired");
});

test("copy only offers to resume when a resume action exists", () => {
  const open = { channel: "card", status: "pending" };
  const auth = { ...open, provider_status: "3ds-auth-required" };
  const cases = [
    { stage: "idle", collection: open },
    { stage: "idle", collection: auth },
    { stage: "checking", returnedKind: "close", collection: { status: "pending" } },
  ];
  for (const input of cases) {
    const on = paymentFeedback({ ...input, canResume: true });
    const off = paymentFeedback({ ...input, canResume: false });
    assert.match(on.message, /resume/i, "offered while the action exists");
    assert.doesNotMatch(off.message, /resume/i, "not promised without the action");
    assert.equal(off.kind, on.kind, "the state itself does not change");
    // Status checking and the server record keep working with the switch off.
    assert.equal(off.resumable, on.resumable);
    assert.equal(off.working, on.working);
  }
  // Omitting it keeps the earlier behaviour.
  assert.match(paymentFeedback({ stage: "idle", collection: open }).message, /resume/i);
});

test("confirmed server receipt wins over a waiting state", () => {
  assert.equal(paymentFeedback({ stage: "checking", delayed: true,
    collection: { status: "successful", payment_id: "server-receipt" } }).kind, "confirmed");
  assert.equal(paymentFeedback({ stage: "provider",
    collection: { status: "successful", payment_id: "server-receipt" } }).kind, "confirmed");
});

test("terminal server outcomes stop the waiting indicator", () => {
  for (const status of ["failed", "review", "expired"]) {
    const state = paymentFeedback({ stage: "checking", collection: { status } });
    assert.equal(state.kind, status);
    assert.notEqual(state.working, true);
  }
});

test("new checkout does not show a previous partial payment as its result", () => {
  assert.equal(paymentFeedback({ stage: "opening", collection: {
    status: "successful", payment_id: "earlier-receipt"
  } }).kind, "opening");
});

test("a fresh open payment refreshes every two seconds, then backs off", async () => {
  const { checkoutRefresh } = await import("./paymentFeedback.mjs");
  const now = Date.parse("2026-11-15T18:10:00Z");
  const row = (status, minutesAgo) => ({ status, created_at: new Date(now - minutesAgo * 60_000).toISOString() });
  assert.equal(checkoutRefresh([row("pending", 0.5)], now), 2_000);
  assert.equal(checkoutRefresh([row("pending", 5)], now), 5_000);
  assert.equal(checkoutRefresh([row("pending", 20)], now), 15_000);
  // The newest open payment sets the pace.
  assert.equal(checkoutRefresh([row("pending", 20), row("pending", 1)], now), 2_000);
  // Nothing open: no refresh at all.
  assert.equal(checkoutRefresh([row("successful", 0.5), row("failed", 1)], now), false);
  assert.equal(checkoutRefresh(undefined, now), false);
});

test("the copy promises resume exactly when the form with its button is shown", () => {
  const base = { enabled: true, canPay: true, review: false };
  const offers = (view) => /resume/i.test(view.feedback?.message || "");
  // Mobile money whose checkout was closed: the form is hidden while confirming, so no Resume.
  const mobile = checkoutView({ ...base, stage: "checking", returnedKind: "close",
    collection: { channel: "mobile-money", status: "pending" } });
  assert.equal(mobile.showForm, false);
  assert.equal(offers(mobile), false);
  // A card checkout closed before paying: the form (Resume checkout) is shown and offered.
  const card = checkoutView({ ...base, stage: "checking", returnedKind: "close",
    collection: { channel: "card", status: "pending" } });
  assert.equal(card.showForm, true);
  assert.equal(offers(card), true);
  // Bank verification, card, payments on vs off.
  const auth = { channel: "card", status: "pending", provider_status: "3ds-auth-required" };
  assert.equal(offers(checkoutView({ ...base, stage: "idle", collection: auth })), true);
  const off = checkoutView({ ...base, enabled: false, stage: "idle", collection: auth });
  assert.equal(off.showForm, false);
  assert.equal(offers(off), false);
  assert.equal(off.feedback.kind, "authentication"); // status checking still explained
  // Nothing owed or under review also removes the form, so no promise either.
  for (const change of [{ canPay: false }, { review: true }]) {
    assert.equal(offers(checkoutView({ ...base, ...change, stage: "idle", collection: auth })), false);
  }
});
