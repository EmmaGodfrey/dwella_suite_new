import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    "production_alerts", Path(__file__).parents[1] / "production_alerts.py"
)
monitor = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(monitor)


def snapshot():
    return {
        "version": 1,
        "services": {"backend": {"status": "healthy", "restarts": 0}},
        "memory_available_percent": 50,
        "disk_used_percent": 30,
        "load_per_cpu": 0.2,
        "application": {
            "database": True,
            "cache": True,
            "workers": {"scheduler": 30},
            "jobs": {
                "offsite_backups": {"status": "succeeded", "last_success_age": 60}
            },
        },
        "http_5xx_10m": 0,
        "local_backup_age": 3600,
    }


class MonitorTests(unittest.TestCase):
    def test_unknown_host_data_does_not_falsely_recover_prior_worker_incidents(self):
        issue = {
            "worker:scheduler": {"severity": "critical", "message": "Scheduler stopped"}
        }
        state = monitor.update({}, issue, 100)
        observed = monitor.findings(None, [])
        for now in (200, 300):
            monitor.update(
                state, observed, now, monitor.unknown_domains(None, observed)
            )
        self.assertIn("worker:scheduler", state["active"])
        self.assertEqual(state["active"]["worker:scheduler"]["clean"], 0)
        self.assertFalse(
            any("Recovered" in event["body"] for event in state["pending"])
        )

    def test_failed_log_probe_preserves_an_unknown_prior_5xx_condition(self):
        value = snapshot()
        value["log_probe_failed"] = True
        observed = monitor.findings(value, [])
        state = monitor.update(
            {}, {"http:5xx": {"severity": "critical", "message": "Errors"}}, 100
        )
        monitor.update(state, observed, 200, monitor.unknown_domains(value, observed))
        monitor.update(state, observed, 300, monitor.unknown_domains(value, observed))
        self.assertIn("http:5xx", state["active"])

    def test_long_telegram_digest_fits_the_provider_limit(self):
        with (
            patch.dict(
                os.environ,
                {
                    "DWELLA_TELEGRAM_BOT_TOKEN": "fixture",
                    "DWELLA_TELEGRAM_CHAT_ID": "123",
                },
            ),
            patch.object(
                monitor,
                "post_json",
                return_value={"ok": True, "result": {"message_id": 1}},
            ) as post,
        ):
            monitor.send_telegram({"body": "x" * 7000})
            self.assertLess(len(post.call_args.args[1]["text"]), 4096)

    def test_delivery_work_is_bounded_and_remaining_events_are_retained(self):
        state = {
            "pending": [
                {
                    "id": str(n),
                    "created": 100,
                    "subject": "fixture",
                    "body": "fixture",
                    "sent": [],
                }
                for n in range(10)
            ]
        }
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(os.environ, {}, clear=True),
            patch.object(monitor, "send_email") as send,
        ):
            monitor.deliver(state, Path(folder) / "state.json", 101)
            self.assertEqual(send.call_count, 6)
            self.assertEqual(len(state["pending"]), 4)

    def test_malformed_telemetry_alerts_instead_of_crashing_or_echoing_unknown_names(
        self,
    ):
        self.assertIn("monitor:format", monitor.findings({"version": 1}, []))
        value = snapshot()
        value["services"] = {"secret-injected-name": {"status": "injected content"}}
        result = monitor.findings(value, [])
        self.assertIn("monitor:format", result)
        self.assertNotIn("injected", json.dumps(result))

    def test_historical_restart_counter_is_not_an_endless_active_incident(self):
        value = snapshot()
        value["services"]["backend"].update(id="fixture-id", restarts=4)
        previous = {"backend": {"id": "fixture-id", "restarts": 4}}
        self.assertNotIn("restarts:backend", monitor.findings(value, [], previous))
        value["services"]["backend"]["restarts"] = 5
        self.assertIn("restarts:backend", monitor.findings(value, [], previous))

    def test_expired_backlog_remains_bounded_and_allows_a_fresh_digest(self):
        event = {"id": "old", "created": 1, "subject": "old", "body": "old", "sent": []}
        state = {"active": {}, "pending": [dict(event, id=str(n)) for n in range(24)]}
        monitor.update(state, {}, 24 * 3600)
        self.assertEqual(len(state["held_notifications"]), 24)
        self.assertEqual(len(state["pending"]), 1)
        self.assertIn("fresh current-status", state["pending"][0]["body"])

    def test_full_outbox_coalesces_changes_then_reports_them_when_delivery_resumes(
        self,
    ):
        state = {
            "active": {},
            "pending": [{"id": str(n), "created": 1, "sent": []} for n in range(24)],
        }
        monitor.update(
            state, {"x": {"severity": "critical", "message": "Unavailable"}}, 100
        )
        self.assertEqual(len(state["pending"]), 24)
        self.assertEqual(state["coalesced_events"], 1)
        state["pending"] = []
        monitor.update(
            state, {"x": {"severity": "critical", "message": "Unavailable"}}, 200
        )
        self.assertIn("coalesced", state["pending"][0]["body"])
        self.assertIn("Unavailable", state["pending"][0]["body"])

    def test_healthy_has_no_alerts(self):
        self.assertEqual(
            monitor.findings(snapshot(), [{"name": "api", "healthy": True}]), {}
        )

    def test_host_unreachable_and_public_failure_alert_even_without_docker(self):
        found = monitor.findings(None, [{"name": "api", "healthy": False}])
        self.assertEqual(set(found), {"public:api", "monitor:host"})
        self.assertTrue(all(v["severity"] == "critical" for v in found.values()))

    def test_5xx_oom_worker_resources_and_backups_are_detected(self):
        value = snapshot()
        value.update(
            memory_available_percent=3,
            disk_used_percent=96,
            http_5xx_10m=1,
            local_backup_age=None,
        )
        value["services"]["backend"].update(
            status="unhealthy", oom=True, restarts=4, memory_percent=95
        )
        value["application"]["workers"]["scheduler"] = None
        value["application"]["jobs"]["offsite_backups"]["status"] = "failed"
        found = monitor.findings(value, [])
        self.assertTrue(
            {
                "host:memory",
                "host:disk",
                "http:5xx",
                "service:backend",
                "oom:backend",
                "memory:backend",
                "restarts:backend",
                "worker:scheduler",
                "job:offsite_backups",
                "backup:local",
            }
            <= set(found)
        )

    def test_resource_warning_requires_two_observations(self):
        issue = {"host:disk": {"severity": "warning", "message": "Disk pressure"}}
        state = monitor.update({}, issue, 100)
        self.assertEqual(state["pending"], [])
        monitor.update(state, issue, 200)
        self.assertEqual(len(state["pending"]), 1)

    def test_critical_is_immediate_then_hourly_and_recovery_requires_two_clean_checks(
        self,
    ):
        issue = {"x": {"severity": "critical", "message": "Unavailable"}}
        state = monitor.update({}, issue, 100)
        self.assertEqual(len(state["pending"]), 1)
        monitor.update(state, issue, 200)
        self.assertEqual(len(state["pending"]), 1)
        monitor.update(state, issue, 3701)
        self.assertEqual(len(state["pending"]), 2)
        monitor.update(state, {}, 3800)
        self.assertIn("x", state["active"])
        monitor.update(state, {}, 3900)
        self.assertNotIn("x", state["active"])
        self.assertEqual(len(state["pending"]), 3)

    def test_channels_retry_independently_and_acknowledged_email_is_not_sent_again(
        self,
    ):
        state = monitor.update(
            {}, {"x": {"severity": "critical", "message": "Unavailable"}}, 100
        )
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(
                os.environ,
                {
                    "DWELLA_TELEGRAM_BOT_TOKEN": "fixture",
                    "DWELLA_TELEGRAM_CHAT_ID": "123",
                },
            ),
        ):
            path = Path(folder) / "state.json"
            with (
                patch.object(monitor, "send_email") as email,
                patch.object(
                    monitor,
                    "send_telegram",
                    side_effect=RuntimeError("fixture token must not leak"),
                ),
            ):
                failures = monitor.deliver(state, path, 101)
                self.assertEqual(email.call_count, 1)
                self.assertEqual(failures, ["telegram alert delivery failed"])
            self.assertEqual(state["pending"][0]["sent"], ["email"])
            with (
                patch.object(monitor, "send_email") as email,
                patch.object(monitor, "send_telegram") as telegram,
            ):
                failures = monitor.deliver(state, path, 102)
                email.assert_not_called()
                telegram.assert_not_called()
                self.assertEqual(failures, ["Telegram delivery needs review"])
            self.assertNotIn("fixture token", path.read_text())

    def test_email_retries_use_same_id_and_old_uncertain_notices_are_held(self):
        state = monitor.update(
            {}, {"x": {"severity": "critical", "message": "Unavailable"}}, 100
        )
        event_id = state["pending"][0]["id"]
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(os.environ, {}, clear=True),
        ):
            path = Path(folder) / "state.json"
            with patch.object(
                monitor, "send_email", side_effect=RuntimeError("no secret output")
            ):
                monitor.deliver(state, path, 101)
            self.assertEqual(state["pending"][0]["id"], event_id)
            with patch.object(monitor, "send_email") as send:
                failure = monitor.deliver(state, path, 100 + 24 * 3600)
                send.assert_not_called()
                self.assertEqual(failure, ["old notification needs manual review"])

    def test_snapshot_or_ssh_argument_failure_is_not_executed(self):
        self.assertIn("monitor:format", monitor.findings({"version": 0}, []))
        with (
            patch.dict(os.environ, {"MONITOR_SSH_TARGET": "-oProxyCommand=fixture"}),
            patch.object(monitor.subprocess, "run") as run,
        ):
            self.assertIsNone(monitor.collect_host())
            run.assert_not_called()

    def test_saved_state_is_readable_and_contains_only_aggregate_incident_data(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            value = monitor.update(
                {}, {"x": {"severity": "critical", "message": "Unavailable"}}, 100
            )
            monitor.save(path, value)
            self.assertEqual(json.loads(path.read_text()), value)


if __name__ == "__main__":
    unittest.main()
