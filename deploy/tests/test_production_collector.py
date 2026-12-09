import importlib.util
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "collector", Path(__file__).parents[1] / "collect-production-health.py"
)
collector = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collector)


class CollectorTests(unittest.TestCase):
    def run_probe(self, missing=False):
        calls = []
        rows = [
            {
                "Name": "/dwella-suite-" + name + "-1",
                "Id": name + "-fixture",
                "State": {"Status": "running"},
                "RestartCount": 0,
                "Config": {
                    "Env": ["APP_SCHEDULER_JOBS=offsite_backups", "SECRET=do-not-emit"]
                    if name == "scheduler"
                    else []
                },
            }
            for name in collector.SERVICES
        ]

        def command(args, timeout=25):
            calls.append(args)
            if args[:3] == ["docker", "ps", "-aq"]:
                return "" if missing else "fixture"
            if args[:2] == ["docker", "inspect"]:
                return json.dumps(rows)
            if args[:2] == ["docker", "stats"]:
                self.assertTrue(any(a == "dwella-suite-backend-1" for a in args))
                return json.dumps({"Name": "dwella-suite-backend-1", "MemPerc": "15%"})
            if args[:2] == ["docker", "events"]:
                return "\n".join(
                    json.dumps({"Actor": {"Attributes": {"name": name}}})
                    for name in [
                        "dwella-suite-backend-1",
                        "dwella-suite-test-backend-1",
                    ]
                )
            if args[:2] == ["docker", "exec"]:
                if missing:
                    raise RuntimeError("no backend")
                self.assertIn("MONITOR_JOBS = ['offsite_backups']", args[-1])
                return json.dumps(
                    {"database": True, "cache": True, "workers": {}, "jobs": {}}
                )
            if args[:2] == ["docker", "logs"]:
                return '"GET /private-fixture-password HTTP/1.1" 500 42\n"GET /ok HTTP/1.1" 200 15\n'
            raise AssertionError(args)

        with (
            patch.object(collector, "command", side_effect=command),
            patch.object(
                collector.Path,
                "read_text",
                return_value="MemTotal: 1000 kB\nMemAvailable: 500 kB\n",
            ),
            patch.object(collector.Path, "glob", return_value=[]),
            patch.object(
                collector.os,
                "statvfs",
                return_value=SimpleNamespace(f_bavail=75, f_blocks=100),
                create=True,
            ),
            patch.object(
                collector.os, "getloadavg", return_value=(0.5, 0.5, 0.5), create=True
            ),
            patch.object(collector.os, "cpu_count", return_value=2),
        ):
            return collector.collect(), calls

    def test_collects_aggregates_without_env_or_request_path_leaks(self):
        result, _ = self.run_probe()
        self.assertEqual(result["http_5xx_10m"], 1)
        self.assertEqual(result["memory_available_percent"], 50)
        self.assertEqual(result["disk_used_percent"], 25)
        self.assertEqual(result["load_per_cpu"], 0.25)
        self.assertTrue(result["services"]["backend"]["oom"])
        self.assertNotIn("dwella-suite-test-backend-1", result["services"])
        self.assertNotIn("do-not-emit", json.dumps(result))
        self.assertNotIn("private-fixture-password", json.dumps(result))

    def test_no_production_containers_does_not_collect_other_apps_stats(self):
        result, calls = self.run_probe(missing=True)
        self.assertTrue(
            all(row["status"] == "missing" for row in result["services"].values())
        )
        self.assertFalse(any(args[:2] == ["docker", "stats"] for args in calls))
        self.assertTrue(result["application"]["probe_failed"])


if __name__ == "__main__":
    unittest.main()
