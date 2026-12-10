"""Static timing-budget contracts for controller registry entries.

07-19 F03-G post-mortem (docs/runbook-scenario-load-execution.md §10): a level
timeout shorter than its own load profile guarantees evaluation_level_timeout
even when every signal is healthy, and a freshness contract tighter than the
metric's real ingestion cadence resets success streaks on healthy runs.  These
tests keep both classes of defect out of the registry.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import re
import sys
import time
import unittest
import unittest.mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

REGISTRY = Path(__file__).resolve().parent.parent / "registry" / "controllers.json"
SCENARIOS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCENARIOS / "profiles"))

import executor_common  # noqa: E402  (sys.path 조작 뒤에야 import 가능)

_compiler_spec = importlib.util.spec_from_file_location("timing_compile", SCENARIOS / "compile-plan.py")
assert _compiler_spec and _compiler_spec.loader
compiler = importlib.util.module_from_spec(_compiler_spec)
_compiler_spec.loader.exec_module(compiler)
QUERIES = Path(__file__).resolve().parent.parent / "registry" / "queries.json"

# APM percentile series land in per-minute batches (two 15s samples at :00/:15),
# so the newest-sample age routinely approaches 60s before the next batch.
P95_MIN_FRESHNESS_SEC = 120


def _seconds(value: str | int) -> int:
    if isinstance(value, int):
        return value
    match = re.fullmatch(r"(\d+)(s|m|h)", value)
    assert match, f"unparseable duration {value!r}"
    return int(match.group(1)) * {"s": 1, "m": 60, "h": 3600}[match.group(2)]


class TimingContracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.controllers = json.loads(REGISTRY.read_text(encoding="utf-8"))["controllers"]
        cls.queries = json.loads(QUERIES.read_text(encoding="utf-8"))["queries"]

    def test_level_timeout_covers_its_own_load_profile(self) -> None:
        for scenario_id, controller in self.controllers.items():
            for level in controller.get("profile", {}).get("levels", []):
                parameters = level.get("parameters", {})
                if "ramp_up" not in parameters or "hold" not in parameters:
                    continue
                profile_sec = (
                    _seconds(parameters["ramp_up"])
                    + _seconds(parameters["hold"])
                    + _seconds(parameters.get("ramp_down", 0))
                )
                timeout_sec = _seconds(level["timeout"])
                self.assertGreaterEqual(
                    timeout_sec,
                    profile_sec,
                    f"{scenario_id}/{level['id']}: level timeout {timeout_sec}s is "
                    f"shorter than its load profile {profile_sec}s",
                )

    def test_max_injection_duration_covers_the_longest_level(self) -> None:
        for scenario_id, controller in self.controllers.items():
            levels = controller.get("profile", {}).get("levels", [])
            if not levels or "max_injection_duration" not in controller:
                continue
            longest = max(_seconds(level["timeout"]) for level in levels)
            self.assertGreaterEqual(
                _seconds(controller["max_injection_duration"]),
                longest,
                f"{scenario_id}: max_injection_duration is shorter than the "
                "longest level timeout",
            )

    def test_success_window_fits_inside_the_level(self) -> None:
        # consecutive_ticks counts independent samples, not polls: a gate whose
        # slowest signal refreshes every 60s needs 60s between confirmations no
        # matter how often the controller ticks (adaptive.py _updated_streaks).
        # Budgeting `consecutive_ticks * tick_interval` understated the need by
        # 4x on every prometheus gate.
        for scenario_id, controller in self.controllers.items():
            success = controller.get("success")
            if not success:
                continue
            tick_sec = _seconds(controller.get("tick_interval", "15s"))
            ticks = success.get("consecutive_ticks", 1)
            step = max(tick_sec, self._gate_update_interval(controller, success))
            needed = (ticks - 1) * step + tick_sec
            for level in controller.get("profile", {}).get("levels", []):
                # Success is not evaluated until min_hold, so that — not settle —
                # is where the confirmation window can first start.
                budget = _seconds(level["timeout"]) - _seconds(level.get("min_hold", 0))
                self.assertGreaterEqual(
                    budget,
                    needed,
                    f"{scenario_id}/{level['id']}: {needed}s needed for {ticks} "
                    f"independent success samples ({step}s apart) but only "
                    f"{budget}s remain after min_hold",
                )

    def _gate_update_interval(self, controller: dict, gate: dict) -> int:
        """Source cadence that paces a gate, mirroring adaptive.py.

        An ``all`` gate waits on its slowest signal; an ``any`` gate is carried
        by whichever condition fires, so its quickest sets the pace.
        """
        query_by_observation = {
            item["id"]: item["query_id"] for item in controller.get("observations", [])
        }

        def intervals_for(conditions: list) -> list[int]:
            return [
                self.queries[query_by_observation[condition["observation"]]][
                    "update_interval_sec"
                ]
                for condition in conditions
                if condition.get("observation") in query_by_observation
            ]

        paces = [0]
        if gate.get("all"):
            paces.append(max(intervals_for(gate["all"]) or [0]))
        if gate.get("any"):
            paces.append(min(intervals_for(gate["any"]) or [0]))
        return max(paces)

    def test_p95_freshness_matches_measured_ingestion_cadence(self) -> None:
        for scenario_id, controller in self.controllers.items():
            for observation in controller.get("observations", []):
                if observation.get("query_id") != "prometheus.apm_service_p95":
                    continue
                self.assertGreaterEqual(
                    _seconds(observation["freshness"]),
                    P95_MIN_FRESHNESS_SEC,
                    f"{scenario_id}/{observation['id']}: apm p95 freshness is "
                    "tighter than the per-minute batch ingestion cadence",
                )


# Start-time cap (2026-12-10): the three early-morning VM database scenarios. Each value is the end of the scenario's
# allowed fault interval (queue note, design sheet) minus its controller max_injection_duration (20m), so even the
# longest injection ends inside the interval: F81-R 07:00 - 20m, F92-R 07:20 - 20m. F86-R takes one more minute
# (06:35 - 20m - 1m): its run re-probes for 30 s (PIN_PROBE_SECONDS) after the executor guard and before it arms, which
# would end the longest interval at about 06:35:30; F92-R (15 s) and F81-R (6 s) keep wide margins to the 7 am load.
EXPECTED_START_CAPS = {"F81-R": "06:40", "F86-R": "06:14", "F92-R": "07:00"}
KST = timezone(timedelta(hours=9))


def _kst(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=KST)


class StartCapContracts(unittest.TestCase):
    """compile-plan START_CAP_KEY and its executor guard (executor_common.start_cap_refusal)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.controllers = json.loads(REGISTRY.read_text(encoding="utf-8"))["controllers"]

    def test_registry_caps_are_the_approved_ones(self) -> None:
        found = {sid: c[compiler.START_CAP_KEY] for sid, c in self.controllers.items() if compiler.START_CAP_KEY in c}
        self.assertEqual(found, EXPECTED_START_CAPS)

    def test_registry_caps_parse_and_keep_the_longest_injection_inside_the_day(self) -> None:
        for scenario_id, controller in self.controllers.items():
            if compiler.START_CAP_KEY not in controller:
                continue
            hour, minute = compiler.parse_kst_clock(controller[compiler.START_CAP_KEY])
            end = hour * 3600 + minute * 60 + _seconds(controller["max_injection_duration"])
            self.assertLess(end, 24 * 3600, f"{scenario_id}: a capped injection may run past KST midnight")

    def test_cap_allows_until_the_minute_and_refuses_after(self) -> None:
        self.assertIsNone(compiler.start_cap_exceeded("07:00", _kst("2026-12-10 05:40:00")))
        self.assertIsNone(compiler.start_cap_exceeded("07:00", _kst("2026-12-10 07:00:00")))
        refusal = compiler.start_cap_exceeded("07:00", _kst("2026-12-10 07:00:01"))
        self.assertIn("start_not_after_kst 07:00", refusal)
        self.assertIn("2026-12-10 07:00:01 KST", refusal)
        self.assertIsNotNone(compiler.start_cap_exceeded("07:00", _kst("2026-12-10 23:59:59")))

    def test_cap_reads_the_kst_day_of_a_utc_clock(self) -> None:
        # The runner container clock is UTC. 22:00Z is 07:00 KST of the next calendar day: a UTC wall-clock
        # comparison would refuse 21:59Z (KST 06:59) and allow 23:00Z (KST 08:00).
        utc = timezone.utc
        self.assertIsNone(compiler.start_cap_exceeded("07:00", datetime(2026, 12, 9, 21, 59, 0, tzinfo=utc)))
        self.assertIsNone(compiler.start_cap_exceeded("07:00", datetime(2026, 12, 9, 22, 0, 0, tzinfo=utc)))
        self.assertIn("2026-12-10 08:00:00 KST",
                      compiler.start_cap_exceeded("07:00", datetime(2026, 12, 9, 23, 0, 0, tzinfo=utc)))
        # Past KST midnight the next day's allowance begins (per-day cap, no lower bound): 15:30Z = 00:30 KST.
        self.assertIsNone(compiler.start_cap_exceeded("07:00", datetime(2026, 12, 10, 15, 30, 0, tzinfo=utc)))
        # 14:59Z = 23:59 KST of the same date: refused.
        self.assertIsNotNone(compiler.start_cap_exceeded("07:00", datetime(2026, 12, 10, 14, 59, 0, tzinfo=utc)))

    def test_cap_ignores_the_host_time_zone_and_refuses_a_naive_time(self) -> None:
        moment = datetime(2026, 12, 9, 22, 30, 0, tzinfo=timezone.utc)  # 07:30 KST
        expected = compiler.start_cap_exceeded("07:00", moment)
        saved = os.environ.get("TZ")
        try:
            for zone in ("UTC", "Asia/Seoul", "America/New_York"):
                os.environ["TZ"] = zone
                time.tzset()
                self.assertEqual(compiler.start_cap_exceeded("07:00", moment), expected)
                self.assertEqual(executor_common.start_cap_refusal(
                    {"controller": {"runtime": {"start_not_after_kst": "07:00"}}}, "run", moment), expected)
        finally:
            if saved is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = saved
            time.tzset()
        with self.assertRaises(compiler.ContractError):
            compiler.start_cap_exceeded("07:00", datetime(2026, 12, 10, 6, 0, 0))

    def test_malformed_caps_are_refused_by_the_registry_check(self) -> None:
        catalog, locations, profiles, queries, controllers = compiler.load_contracts()
        for bad in ("7:00", "24:00", "07:60", "07:00:00", 700, None, ""):
            doc = json.loads(json.dumps(controllers))
            doc["controllers"]["F92-R"][compiler.START_CAP_KEY] = bad
            with self.subTest(value=bad), self.assertRaisesRegex(compiler.ContractError, "controller F92-R start_not_after_kst"):
                compiler.validate_controllers(catalog, profiles, queries, doc, locations)

    def test_executor_guard_holds_only_preflight_and_run(self) -> None:
        plan = {"controller": {"runtime": {"start_not_after_kst": "07:00"}}}
        late = _kst("2026-12-10 07:05:00")
        early = _kst("2026-12-10 06:55:00")
        for action in ("preflight", "run"):
            self.assertIsNone(executor_common.start_cap_refusal(plan, action, early))
            self.assertIn("after the start cap", executor_common.start_cap_refusal(plan, action, late))
        for action in ("cleanup", "recovery", "dry-run"):
            self.assertIsNone(executor_common.start_cap_refusal(plan, action, late))

    def test_executor_guard_leaves_uncapped_controllers_alone(self) -> None:
        late = _kst("2026-12-10 23:00:00")
        for plan in ({}, {"controller": {}}, {"controller": {"runtime": {"mode": "evaluation"}}}):
            for action in ("preflight", "run"):
                self.assertIsNone(executor_common.start_cap_refusal(plan, action, late))

    def test_executor_guard_fails_closed_on_an_unreadable_cap(self) -> None:
        plan = {"controller": {"runtime": {"start_not_after_kst": "7am"}}}
        refusal = executor_common.start_cap_refusal(plan, "preflight", _kst("2026-12-10 05:00:00"))
        self.assertIn("unreadable, refusing", refusal)

    def _live(self, slug: str, action: str, now: datetime) -> tuple[int, list, str]:
        """Run executor_common.cli for a live action with the remote call stubbed; (exit code, calls, stderr)."""
        plan = compiler.compile_plan(slug)
        calls: list = []
        argv = ["vmdb_lock_executor.py", action, "--scenario", slug, "--plan-digest", plan["plan_digest"],
                "--confirm", executor_common.confirmation_for(plan), "--live"]
        builder = lambda selected, remote_action: (["echo", remote_action], b"")  # noqa: E731
        stderr = io.StringIO()
        with unittest.mock.patch.object(sys, "argv", argv), \
                unittest.mock.patch.object(executor_common, "utcnow", return_value=now), \
                unittest.mock.patch.object(executor_common, "execute",
                                           side_effect=lambda *a, **k: calls.append(a) or 0), \
                contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as stop:
            executor_common.cli("vmdb.lock", builder, lambda *_: None)
        return stop.exception.code, calls, stderr.getvalue()

    def test_live_executor_refuses_after_the_cap_before_any_remote_call(self) -> None:
        slug = "f92-r-petition-sms-migration-lock-queue"
        for action in ("preflight", "run"):
            code, calls, err = self._live(slug, action, _kst("2026-12-10 07:00:30"))
            self.assertEqual((code, calls), (3, []), action)
            self.assertIn("refused: start_not_after_kst 07:00", err)
            code, calls, _ = self._live(slug, action, _kst("2026-12-10 06:10:00"))
            self.assertEqual((code, len(calls)), (0, 1), action)
        code, calls, _ = self._live(slug, "cleanup", _kst("2026-12-10 07:30:00"))
        self.assertEqual((code, len(calls)), (0, 1))

    def test_live_executor_without_a_cap_runs_at_any_hour(self) -> None:
        uncapped = next(sid for sid, c in self.controllers.items()
                        if compiler.START_CAP_KEY not in c and c["profile"]["primary_ref"] == "vmdb.lock")
        catalog = json.loads((SCENARIOS / "catalog.json").read_text(encoding="utf-8"))
        slug = next(row["slug"] for row in catalog["scenarios"] if row["id"] == uncapped)
        for action in ("preflight", "run"):
            code, calls, _ = self._live(slug, action, _kst("2026-12-10 23:30:00"))
            self.assertEqual((code, len(calls)), (0, 1), f"{uncapped} {action}")


if __name__ == "__main__":
    unittest.main()
