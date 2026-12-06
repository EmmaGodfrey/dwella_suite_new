"""External monitor, durable incident state, bounded/redacted email and Telegram alerts."""

import argparse
import json
import os
import re
import subprocess
import time
import uuid
from datetime import datetime, timezone
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from urllib.request import Request, urlopen

PUBLIC_SPEC = spec_from_file_location(
    "public_uptime", Path(__file__).with_name("check-public-uptime.py")
)
PUBLIC = module_from_spec(PUBLIC_SPEC)
PUBLIC_SPEC.loader.exec_module(PUBLIC)
MAX_PENDING = 24
SERVICES = {
    "backend",
    "frontend",
    "postgres",
    "redis",
    "scheduler",
    "whatsapp-worker",
    "signing-mailer",
    "payments-worker",
    "backup",
    "db-gateway",
}


def findings(snapshot, public, previous=None):
    try:
        return _findings(snapshot, public, previous)
    except (KeyError, TypeError, ValueError, AttributeError):
        return {
            "monitor:format": {
                "message": "Production telemetry could not be validated",
                "severity": "critical",
            }
        }


def _findings(snapshot, public, previous=None):
    result = {}

    def add(key, text, severity="warning"):
        result[key] = {"message": text, "severity": severity}

    for row in public:
        if not row["healthy"]:
            add(
                "public:" + row["name"],
                row["name"] + " public HTTPS check failed",
                "critical",
            )
    if not snapshot:
        add("monitor:host", "Production host could not be checked over SSH", "critical")
        return result
    if snapshot.get("version") != 1:
        add("monitor:format", "Production telemetry format is invalid", "critical")
        return result
    for name, row in snapshot["services"].items():
        if name not in SERVICES or row["status"] not in {
            "running",
            "healthy",
            "starting",
            "unhealthy",
            "restarting",
            "exited",
            "created",
            "removing",
            "dead",
            "missing",
            "paused",
        }:
            raise ValueError("Invalid service telemetry")
        if row["status"] not in ("running", "healthy"):
            add("service:" + name, name + " is " + row["status"], "critical")
        if row.get("oom"):
            add("oom:" + name, name + " was killed for exceeding memory", "critical")
        prior = (previous or {}).get(name, {})
        before = prior.get("restarts", 0) if prior.get("id") == row.get("id") else 0
        if row.get("restarts", 0) > before:
            add(
                "restarts:" + name,
                name + " has an unexpected process restart",
                "critical",
            )
        if row.get("memory_percent", 0) >= 90:
            add("memory:" + name, name + " is using at least 90% of its memory limit")
    if snapshot["memory_available_percent"] < 10:
        add(
            "host:memory",
            "Host available memory is below 10%",
            "critical" if snapshot["memory_available_percent"] < 5 else "warning",
        )
    if snapshot["disk_used_percent"] >= 85:
        add(
            "host:disk",
            "Host disk usage is at least 85%",
            "critical" if snapshot["disk_used_percent"] >= 95 else "warning",
        )
    if snapshot["load_per_cpu"] >= 1.5:
        add("host:load", "Host sustained load exceeds 1.5 per CPU")
    app = snapshot.get("application", {})
    if app.get("probe_failed"):
        add("app:dependencies", "Database/cache/application probe failed", "critical")
    else:
        for name, age in app.get("workers", {}).items():
            # Daily backup jobs can occupy the scheduler; other workers tick frequently.
            limit = 7200 if name == "scheduler" else 600
            if age is None or age > limit:
                add("worker:" + name, name + " heartbeat is missing or stale")
        for name, job in app.get("jobs", {}).items():
            limit = 3 * 3600 if name == "offsite_backups" else 36 * 3600
            if (
                job["status"] == "failed"
                or job["last_success_age"] is None
                or job["last_success_age"] > limit
            ):
                add("job:" + name, name + " failed or has no recent successful run")
    if snapshot.get("http_5xx_10m", 0):
        add(
            "http:5xx",
            "Backend returned "
            + str(snapshot["http_5xx_10m"])
            + " HTTP 5xx responses in sampled recent logs",
            "critical",
        )
    if snapshot.get("log_probe_failed"):
        add("monitor:logs", "The HTTP error log probe failed")
    if (
        snapshot.get("local_backup_age") is None
        or snapshot["local_backup_age"] > 36 * 3600
    ):
        add("backup:local", "No verified local database dump newer than 36 hours")
    return result


def update(state, observed, now, unknown_prefixes=()):
    """One digest per transition/hour. Two clean samples before recovery."""
    state.setdefault("active", {})
    state.setdefault("pending", [])
    old = state["active"]
    opened, recovered = [], []
    expired = [e for e in state["pending"] if now - e["created"] > 23 * 3600]
    if expired:
        state["held_notifications"] = (
            state.get("held_notifications", [])
            + [
                {"id": e["id"], "created": e["created"], "sent": e["sent"]}
                for e in expired
            ]
        )[-MAX_PENDING:]
        state["pending"] = [e for e in state["pending"] if e not in expired]
        opened.append(
            "Old unacknowledged notifications were held for review; this is a fresh current-status digest"
        )
    if state.get("coalesced_events") and len(state["pending"]) < MAX_PENDING:
        opened.append(
            "Additional incident changes were coalesced while notifications were backlogged"
        )
        opened.extend(item["message"] for item in observed.values())
        state["coalesced_events"] = 0
    for key, item in observed.items():
        entry = old.get(
            key, {"since": now, "last_notice": 0, "clean": 0, "samples": 0, **item}
        )
        entry.update(item)
        entry["clean"] = 0
        entry["samples"] += 1
        # Critical failures notify immediately; resource pressure needs persistence.
        ready = item["severity"] == "critical" or entry["samples"] >= 2
        if ready and (not entry["last_notice"] or now - entry["last_notice"] >= 3600):
            opened.append(item["message"])
            entry["last_notice"] = now
        old[key] = entry
    for key in list(old):
        if key not in observed:
            if key.startswith(unknown_prefixes):
                old[key]["clean"] = 0
                continue
            old[key]["clean"] += 1
            if old[key]["clean"] >= 2:
                if old[key]["last_notice"]:
                    recovered.append(old[key]["message"])
                del old[key]
    if opened or recovered:
        stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        lines = ["Dwella production monitoring", stamp]
        if opened:
            lines += ["Needs attention:", *["- " + line for line in opened]]
        if recovered:
            lines += [
                "Recovered (two clean checks):",
                *["- " + line for line in recovered],
            ]
        lines += [
            "",
            "https://github.com/EmmaGodfrey/dwella_suite_new/actions/workflows/production-alerts.yml",
        ]
        if len(state["pending"]) < MAX_PENDING:
            state["pending"].append(
                {
                    "id": str(uuid.uuid4()),
                    "created": now,
                    "subject": "Dwella production: "
                    + ("attention needed" if opened else "recovered"),
                    "body": "\n".join(lines),
                    "sent": [],
                }
            )
        else:
            state["coalesced_events"] = state.get("coalesced_events", 0) + 1
    state["checked_at"] = now
    return state


def unknown_domains(snapshot, observed):
    if not snapshot or "monitor:format" in observed:
        return (
            "service:",
            "oom:",
            "restarts:",
            "memory:",
            "host:",
            "app:",
            "worker:",
            "job:",
            "http:",
            "backup:",
            "monitor:logs",
            "monitor:format",
        )
    prefixes = []
    if snapshot.get("application", {}).get("probe_failed"):
        prefixes.extend(("worker:", "job:"))
    if snapshot.get("log_probe_failed"):
        prefixes.append("http:")
    return tuple(prefixes)


def post_json(url, body, headers=None):
    request = Request(
        url,
        data=json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            "User-Agent": "Dwella-Production-Monitor/1.0",
            **(headers or {}),
        },
    )
    with urlopen(request, timeout=15) as response:
        return json.loads(response.read(65536))


def send_email(event):
    token, recipient, sender = (
        os.environ.get(name, "")
        for name in (
            "DWELLA_ALERT_RESEND_KEY",
            "DWELLA_ALERT_EMAIL",
            "DWELLA_ALERT_FROM",
        )
    )
    if not all((token, recipient, sender)):
        raise RuntimeError("Email alert credentials are not configured")
    result = post_json(
        "https://api.resend.com/emails",
        {
            "from": sender,
            "to": [recipient],
            "subject": event["subject"],
            "text": event["body"],
        },
        {
            "Authorization": "Bearer " + token,
            "Idempotency-Key": "dwella-alert/" + event["id"],
        },
    )
    if not result.get("id"):
        raise RuntimeError("Email provider did not acknowledge alert")
    return result["id"]


def send_telegram(event):
    token = os.environ["DWELLA_TELEGRAM_BOT_TOKEN"]
    chat = os.environ["DWELLA_TELEGRAM_CHAT_ID"]
    text = event["body"]
    if len(text) > 3900:
        text = (
            text[:3700] + "\nAdditional findings are in the full email and monitor run."
        )
    result = post_json(
        "https://api.telegram.org/bot" + token + "/sendMessage",
        {"chat_id": chat, "text": text, "disable_web_page_preview": True},
    )
    if not result.get("ok"):
        raise RuntimeError("Telegram did not acknowledge alert")
    return result["result"]["message_id"]


def save(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


def deliver(state, path, now):
    channels = [("email", send_email)]
    if os.environ.get("DWELLA_TELEGRAM_BOT_TOKEN") and os.environ.get(
        "DWELLA_TELEGRAM_CHAT_ID"
    ):
        channels.append(("telegram", send_telegram))
    failures = []
    attempts_left = 6
    for event in state["pending"]:
        # Resend idempotency is 24h. Do not replay an uncertain old request outside it.
        if now - event["created"] > 23 * 3600:
            failures.append("old notification needs manual review")
            continue
        for name, send in channels:
            if name in event["sent"]:
                continue
            # Telegram has no send idempotency. An interrupted/uncertain request is
            # held for review rather than automatically delivering a duplicate.
            if name == "telegram" and event.get("telegram_uncertain"):
                failures.append("Telegram delivery needs review")
                continue
            if attempts_left <= 0:
                continue
            attempts_left -= 1
            if name == "telegram":
                event["telegram_uncertain"] = True
                save(path, state)
            try:
                send(event)
                event["sent"].append(name)
                event.pop("telegram_uncertain", None)
                save(path, state)
            except Exception:
                failures.append(name + " alert delivery failed")
    expected = {name for name, _ in channels}
    state["pending"] = [e for e in state["pending"] if not expected.issubset(e["sent"])]
    save(path, state)
    return failures


def collect_host():
    source = Path(__file__).with_name("collect-production-health.py").read_bytes()
    target = os.environ.get("MONITOR_SSH_TARGET", "")
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}@[A-Za-z0-9.-]+", target):
        return None
    key = (
        ["-i", os.environ["MONITOR_SSH_KEY"]]
        if os.environ.get("MONITOR_SSH_KEY")
        else []
    )
    try:
        result = subprocess.run(
            [
                "ssh",
                *key,
                "-o",
                "BatchMode=yes",
                "-o",
                "ConnectTimeout=10",
                "-o",
                "StrictHostKeyChecking=yes",
                target,
                "python3 -",
            ],
            input=source,
            capture_output=True,
            timeout=65,
        )
        if result.returncode:
            return None
        return json.loads(result.stdout)
    except (subprocess.TimeoutExpired, ValueError):
        return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path, default=Path(".monitor-state/state.json"))
    parser.add_argument("--test-notification", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    now = int(time.time())
    state = json.loads(args.state.read_text()) if args.state.exists() else {}
    before = json.dumps(
        {k: v for k, v in state.items() if k != "checked_at"}, sort_keys=True
    )
    public = [PUBLIC.check(*target) for target in PUBLIC.TARGETS]
    snapshot = collect_host()
    observed = findings(snapshot, public, state.get("service_counts"))
    state = update(state, observed, now, unknown_domains(snapshot, observed))
    if snapshot and "monitor:format" not in observed:
        state["service_counts"] = {
            name: {"id": row.get("id"), "restarts": row.get("restarts", 0)}
            for name, row in snapshot.get("services", {}).items()
        }
    if args.test_notification:
        state["pending"].append(
            {
                "id": str(uuid.uuid4()),
                "created": now,
                "subject": "Dwella alerts: setup test",
                "body": "Dwella production alerts are configured. This is an authorized setup test, not an outage.",
                "sent": [],
            }
        )
    failures = []
    if not args.dry_run:
        save(args.state, state)
        failures = deliver(state, args.state, now)
    else:
        print(json.dumps({"findings": observed, "delivery_attempted": False}))
    changed = (
        json.dumps(
            {k: v for k, v in state.items() if k != "checked_at"}, sort_keys=True
        )
        != before
    )
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as stream:
            stream.write("state_changed=" + str(changed).lower() + "\n")
    print(
        json.dumps(
            {
                "active_incidents": len(state["active"]),
                "pending_notifications": len(state["pending"]),
                "delivery_failures": failures,
                "telegram_configured": bool(os.environ.get("DWELLA_TELEGRAM_CHAT_ID")),
            }
        )
    )
    return 1 if failures or observed else 0


if __name__ == "__main__":
    raise SystemExit(main())
