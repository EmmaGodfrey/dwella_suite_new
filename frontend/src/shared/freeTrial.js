const lusakaDay = (now) => new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Lusaka" }).format(now);

/**
 * What to tell managers about price while Dwella is free. Null when a platform
 * admin has switched the notice off. The date is a plan, not a deadline: once it
 * passes without subscriptions starting, the notice stops naming it.
 */
export function freeTrialCopy(config, now = new Date()) {
  if (!config?.free_trial_notice) return null;
  const date = config.subscription_start_date;
  const upcoming = Boolean(date) && date > lusakaDay(now);
  const when = upcoming
    ? `planned from ${new Date(`${date}T00:00:00+02:00`).toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "Africa/Lusaka" })}`
    : "coming later";
  return {
    key: upcoming ? date : "later",
    title: "Dwella is in free trial",
    body: `Every feature is open and there’s no subscription to pay yet. Subscriptions are ${when}, priced by the number of units you manage. We’ll tell you before they start.`,
  };
}
