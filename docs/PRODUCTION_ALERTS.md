# Production alerts

The `Production alerts` GitHub Actions workflow checks production on a five-minute
schedule and can be run manually. GitHub scheduling is best effort, so this is not
a guaranteed five-minute paging service. It runs outside the application host and
the owner's laptop: a host failure can still produce an email and Telegram alert.

## Coverage

- Public API, application and website HTTPS checks, with a second attempt.
- Every expected production container: missing/stopped/unhealthy state, recent OOM
  events, unexpected restart changes and memory use near its configured limit.
- Host available RAM, disk usage and sustained load per CPU.
- A real PostgreSQL `SELECT 1`, Redis read, worker heartbeat ages, and the enabled
  scheduler's latest backup/media job status and successful-run age.
- Daily local database dump freshness.
- HTTP 5xx responses in up to 2,000 access-log lines from the last ten minutes.
  This is bounded sampling, not a complete request/error-rate metrics system.

Critical findings alert immediately. Resource warnings require two observations;
recovery requires two clean checks. Active incidents have hourly reminders.
Unavailable telemetry never counts as recovery of a previously detected problem.
Several problems are grouped in one digest. No request paths, bodies, exception
details, credentials or customer records are copied to email, Telegram or caches.

## Delivery and state

Owner-only email and a paired private Telegram chat are configured through encrypted
Actions secrets. No destinations or keys belong in tracked files. The root `.env`
is the private local source for provisioning those secrets. SSH uses the existing
verified host key; the collector is read-only and is supplied over stdin.

Incident/outbox state is restored and saved using Actions cache on the default
branch, with one serialized workflow at a time. Cache eviction or an unsuccessful
state save can cause a repeat alert: this is best-effort operational state, not an
exactly-once notification guarantee. Resend retries retain one idempotency key for
less than 24 hours. An uncertain Telegram send is held rather than repeated. Old
unacknowledged messages are recorded in bounded held metadata; a fresh digest
reports their condition rather than replaying an expired email key. Pending and
held queues are bounded; excess events are coalesced. At most six channel sends are attempted per run;
remaining messages are retained for the next check. Long Telegram digests point
to the full email and run instead of exceeding the provider message limit. GitHub marks a failed
check/delivery run as failed. Provider acceptance is distinct from inbox delivery.

Required secrets: `DWELLA_ALERT_RESEND_KEY`, `DWELLA_ALERT_FROM`,
`DWELLA_ALERT_EMAIL`, the existing `PROD_SSH_*` transport secrets, and for Telegram
`DWELLA_TELEGRAM_BOT_TOKEN`, `DWELLA_TELEGRAM_CHAT_ID`. The paired sender's ID is
reserved in `DWELLA_TELEGRAM_USER_ID` for a future command interface.

## Setup and checks

Run `python -m unittest discover -s deploy/tests -v`. Test incident, recovery,
deduplication, a failure in one channel, malformed telemetry and delivery holds
with mocks; do not damage a live service to test an alarm. Then perform a read-only
production dry run and a labelled notification test on both configured channels.
After publication, manually dispatch `production-alerts.yml`, inspect the result,
and confirm at least one subsequent scheduled run. No application-container
recreation or customer-data migration is needed for this external workflow.

## AI and feature requests

This release is monitoring and notifications only. It does not poll Telegram
commands, send prompts to a model, restart services, roll back production, or
start coding workers. The user chose Telegram for a future feature inbox and
expressed interest in diagnosis, approved runbook restarts and guarded rollback;
they explicitly deferred that implementation for discussion.

The future design should keep incident decisions separate from feature requests:
an owner-only inbox and durable queue, finite review rounds and cost/time limits,
isolated working branches, normal CI and release gates, and explicit allowlisted
recovery tools. Never use an ever-growing conversational courier as the control
plane, bypass a provider usage limit, or give an incident model production shell,
database-write, secret-reading or arbitrary rollback access.
