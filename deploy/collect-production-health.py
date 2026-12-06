"""Read-only production telemetry. Print aggregates only, never logs/env/customer data."""

import json
import os
import re
import subprocess
import time
from pathlib import Path

PREFIX = "dwella-suite-"
SERVICES = (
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
)


def command(args, timeout=25):
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError("health command failed")
    return result.stdout


APP_CHECK = r"""
import json
from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.utils import timezone
from apps.scheduler.models import JobRun
from apps.notifications.whatsapp.wakeup import heartbeats
connection.settings_dict.setdefault('OPTIONS', {})['connect_timeout'] = 4
with connection.cursor() as c:
    c.execute("SET statement_timeout = '4s'")
    c.execute('SELECT 1')
    assert c.fetchone()[0] == 1
cache.get('dwella:monitor:connectivity')
now = timezone.now()
def age(stamp):
    from django.utils.dateparse import parse_datetime
    if isinstance(stamp, str): stamp = parse_datetime(stamp)
    return None if not stamp else max(0, (now - stamp).total_seconds())
workers = {name:age(cache.get(key)) for name,key in [
    ('scheduler','scheduler:heartbeat'), ('signing-mailer','signing-mailer:heartbeat'),
    ('payments-worker','payments-worker:heartbeat')]}
if settings.WHATSAPP_WORKER_ENABLED:
    workers.update({'whatsapp-'+lane:age(stamp) for lane,stamp in heartbeats().items()})
jobs = {}
for name in ('offsite_backups','media_snapshots'):
    if name not in MONITOR_JOBS: continue
    recent = JobRun.objects.filter(job=name).first()
    success = JobRun.objects.filter(job=name,status='succeeded').first()
    jobs[name]={'status':recent.status if recent else 'missing',
                'last_success_age':age(success.finished_at if success else None)}
print(json.dumps({'database':True,'cache':True,'workers':workers,'jobs':jobs}))
"""


def collect():
    ids = command(["docker", "ps", "-aq"]).split()
    raw = json.loads(command(["docker", "inspect", *ids])) if ids else []
    by_name = {row["Name"].lstrip("/"): row for row in raw}
    services = {}
    for service in SERVICES:
        name = PREFIX + service + "-1"
        row = by_name.get(name)
        if not row:
            services[service] = {"status": "missing"}
            continue
        services[service] = {
            "status": row["State"]
            .get("Health", {})
            .get("Status", row["State"]["Status"]),
            "id": row["Id"][:12],
            "restarts": row["RestartCount"],
            "oom": row["State"].get("OOMKilled", False),
            "started_at": row["State"].get("StartedAt"),
        }
    names = [PREFIX + s + "-1" for s in SERVICES if services[s]["status"] != "missing"]
    stats = (
        command(["docker", "stats", "--no-stream", "--format", "{{json .}}", *names])
        if names
        else ""
    )
    for line in stats.splitlines():
        row = json.loads(line)
        service = row["Name"].removeprefix(PREFIX).removesuffix("-1")
        services[service]["memory_percent"] = float(row["MemPerc"].rstrip("%"))
    events = command(
        [
            "docker",
            "events",
            "--since",
            "10m",
            "--until",
            str(int(time.time())),
            "--filter",
            "type=container",
            "--filter",
            "event=oom",
            "--format",
            "{{json .}}",
        ]
    )
    for line in events.splitlines():
        event = json.loads(line)
        name = event.get("Actor", {}).get("Attributes", {}).get("name", "")
        service = name.removeprefix(PREFIX).removesuffix("-1")
        if name == PREFIX + service + "-1" and service in services:
            services[service]["oom"] = True
    mem = {
        line.split(":")[0]: int(line.split()[1]) * 1024
        for line in Path("/proc/meminfo").read_text().splitlines()
    }
    disk = os.statvfs("/home/emmanuel/apps")
    result = {
        "version": 1,
        "checked_at": int(time.time()),
        "services": services,
        "memory_available_percent": 100 * mem["MemAvailable"] / mem["MemTotal"],
        "disk_used_percent": 100 * (1 - disk.f_bavail / disk.f_blocks),
        "load_per_cpu": os.getloadavg()[1] / (os.cpu_count() or 1),
    }
    try:
        scheduler = by_name.get(PREFIX + "scheduler-1", {})
        environment = dict(
            item.split("=", 1)
            for item in scheduler.get("Config", {}).get("Env", [])
            if "=" in item
        )
        enabled = sorted(
            set(environment.get("APP_SCHEDULER_JOBS", "").split(","))
            & {"offsite_backups", "media_snapshots"}
        )
        check = "MONITOR_JOBS = " + repr(enabled) + "\n" + APP_CHECK
        output = command(
            [
                "docker",
                "exec",
                PREFIX + "backend-1",
                "python",
                "manage.py",
                "shell",
                "-c",
                check,
            ],
            timeout=35,
        )
        result["application"] = json.loads(
            next(line for line in reversed(output.splitlines()) if line.startswith("{"))
        )
    except (RuntimeError, subprocess.TimeoutExpired, ValueError, StopIteration):
        result["application"] = {"probe_failed": True}
    try:
        logs = command(
            ["docker", "logs", "--since", "10m", "--tail", "2000", PREFIX + "backend-1"]
        )
        # Gunicorn omits query strings. Only emit an aggregate, never a request path.
        result["http_5xx_10m"] = len(
            re.findall(r'"\s+5\d\d\s+(?:\d+|-)\s*$', logs, re.M)
        )
    except (RuntimeError, subprocess.TimeoutExpired):
        result["log_probe_failed"] = True
    backup = Path("/home/emmanuel/apps/dwella-suite.shared/data/backups")
    dumps = list(backup.glob("db-*.dump"))
    result["local_backup_age"] = (
        time.time() - max(p.stat().st_mtime for p in dumps) if dumps else None
    )
    return result


if __name__ == "__main__":
    print(json.dumps(collect()))
