// UI feedback only. A provider callback is never evidence of a paid invoice.
// `canResume` is whether a "Resume checkout" action is actually on screen (online payments
// can be switched off); the copy only offers it when it is.
export function paymentFeedback({ stage, collection, delayed = false, returnedKind, channel, canResume = true }) {
  if (stage === "opening") return { kind: "opening", working: true,
    title: channel === "mobile-money" ? "Requesting mobile-money payment" : "Opening secure checkout",
    message: channel === "mobile-money" ? "Sending your payment request. Please don’t submit it again." : "Getting your payment ready in Lenco…" };
  if (collection?.status === "successful" && collection.payment_id) return { kind: "confirmed",
    title: "Payment confirmed", message: "Your payment has been recorded. Your balance and receipt are up to date." };
  if (collection?.status === "review") return { kind: "review",
    title: "Your payment needs a check", message: "Contact your property manager before paying again. Keep your payment reference." };
  if (collection?.status === "failed") return { kind: "failed",
    title: "Payment was not completed", message: "Lenco reported that this payment failed. You can try again." };
  if (collection?.status === "expired") return { kind: "expired",
    title: "Checkout was not completed", message: "No payment was confirmed for this checkout. You can start a new payment." };
  if (stage === "provider") return { kind: "provider", working: true,
    title: "Complete payment in Lenco", message: "Return here after checkout to see your confirmation and receipt." };
  if (collection?.status === "pending" && collection.channel === "mobile-money") return { kind: "waiting", working: true,
    title: collection.provider_status === "pay-offline" ? "Approve payment on your phone" : "Confirming mobile-money payment",
    message: delayed
      ? "Still awaiting confirmation. If your phone shows a payment prompt, approve it there. Please don’t start another payment."
      : "Authorize the payment on your mobile-money phone. Your balance and receipt update after confirmation. Never share your PIN here." };
  if (stage === "error") return null;
  // An unfinished card checkout is still open, not awaiting confirmation of a
  // completed payment. Say so plainly and offer to resume the same checkout;
  // the server record (polled in the background) still decides the outcome.
  const reportedDone = ["success", "pending"].includes(returnedKind);
  if (collection?.status === "pending" && collection.provider_status === "3ds-auth-required" && (!reportedDone || delayed))
    return { kind: "authentication", resumable: true,
      title: "Card verification not finished",
      message: canResume
        ? "Your bank asked to verify this card payment and no payment has been confirmed. Resume the same checkout below to finish verifying. Please don’t pay another way yet—if your bank completes it, your receipt appears here automatically."
        : "Your bank asked to verify this card payment and no payment has been confirmed. Please don’t pay another way yet—if your bank completes it, your receipt appears here automatically. You can check the status below." };
  if (collection?.status === "pending" && !reportedDone && stage !== "checking") return { kind: "open", resumable: true,
    title: "Checkout not finished",
    message: canResume
      ? "No payment has been confirmed for this checkout yet. If you closed Lenco before paying, resume the same checkout below. If you did pay, your receipt will appear here automatically."
      : "No payment has been confirmed for this checkout yet. If you did pay, your receipt will appear here automatically. You can check the status below." };
  if (stage === "checking" || collection?.status === "pending") return { kind: "waiting", working: true,
    title: delayed ? "Still waiting for Lenco" : "Confirming payment with Lenco",
    message: returnedKind === "close"
      ? canResume
        ? "We’re checking whether a payment was completed. If you closed Lenco before paying, you can resume the same checkout below."
        : "We’re checking whether a payment was completed."
      : delayed
        ? "Confirmation is taking a little longer. Please don’t pay again—we’ll keep checking and update your receipt here."
        : "Waiting for Lenco’s confirmation. Your balance and receipt will update once your payment is verified." };
  return null;
}

// A tenant watching a fresh payment sees it confirmed within about two
// seconds of Dwella recording it; older open payments refresh more slowly.
// Each refresh reads Dwella's saved record and never asks Lenco directly.
export function checkoutRefresh(rows, now = Date.now()) {
  const open = (rows || []).filter((row) => row.status === "pending");
  if (!open.length) return false;
  const age = now - Math.max(...open.map((row) => Date.parse(row.created_at) || 0));
  if (age < 3 * 60_000) return 2_000;
  if (age < 10 * 60_000) return 5_000;
  return 15_000;
}

// What the checkout card shows. Which state it is never depends on whether Resume is offered,
// so that is decided first; Resume is then promised only when the payment form (its button)
// is really on screen: payments on, something owed, no review, not confirming a finished payment.
export function checkoutView({ stage, collection, delayed = false, returnedKind, channel, enabled, canPay, review }) {
  const state = paymentFeedback({ stage, collection, delayed, returnedKind, channel });
  const waiting = state?.kind === "waiting";
  const confirmingCompletedCheckout = waiting
    && (["success", "pending"].includes(returnedKind) || collection?.channel === "mobile-money");
  const showForm = Boolean(enabled && canPay && !review && !confirmingCompletedCheckout);
  const feedback = paymentFeedback({ stage, collection, delayed, returnedKind, channel, canResume: showForm });
  return { feedback, waiting, confirmingCompletedCheckout, showForm };
}
