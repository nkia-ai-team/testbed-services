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
# F97-R (2026-12-10): the fault interval (inject ~ cleanup, max_injection_duration 20m) must stay out of KST 01:00-05:00
# (01:10 statistics batch, 02:20-05:00 archive batch holding petition_history, 03:30 backup; the rename would queue
# behind them). The registry keeps floor before cap and the longest injection inside the KST day, so the cap is
# 24:00 - 20m - 1m (the run's remote probe, as F86-R): every injection ends before midnight, well before 01:00.
# F98-R (2026-12-11): the same window as F97-R for the same night jobs (PostgreSQL down would fail them and mix their
# traces into the recording): cap 24:00 - 20m - 1m.
# F88-P (2026-12-12): the same window as F97-R (the night archive batch moves petition rows, the backup, few submissions
# at night): cap 24:00 - 20m - 1m.
EXPECTED_START_CAPS = {"F81-R": "06:40", "F86-R": "06:14", "F92-R": "07:00", "F97-R": "23:39", "F98-R": "23:39",
                       "F88-P": "23:39"}
# Start-time floor (2026-12-10): the start of each allowed fault interval (queue note, design sheet): F92-R 05:10 (sheet
# §9-2, after the 02:20-05:00 archive batch), F81-R 05:40 (sheet §0, after the 4 am k6 iteration that ends about 05:37),
# F86-R 05:40 (sheet §9 injection 05:40-06:15).
# F97-R (2026-12-10): 05:00, the end of the night batches (window 05:00-23:39 with the cap above).
# F98-R (2026-12-11): 05:00, the end of the night batches (window 05:00-23:39 with the cap above).
# F88-P (2026-12-12): 05:00, the end of the night batches (window 05:00-23:39 with the cap above).
EXPECTED_START_FLOORS = {"F81-R": "05:40", "F86-R": "05:40", "F92-R": "05:10", "F97-R": "05:00", "F98-R": "05:00",
                         "F88-P": "05:00"}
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

    def test_registry_floors_are_the_approved_ones_and_open_before_the_cap(self) -> None:
        found = {sid: c[compiler.START_FLOOR_KEY] for sid, c in self.controllers.items()
                 if compiler.START_FLOOR_KEY in c}
        self.assertEqual(found, EXPECTED_START_FLOORS)
        for scenario_id, floor in found.items():
            cap = self.controllers[scenario_id].get(compiler.START_CAP_KEY)
            self.assertIsNotNone(cap, scenario_id)
            self.assertLess(compiler.parse_kst_clock(floor), compiler.parse_kst_clock(cap), scenario_id)

    def test_floor_refuses_until_the_minute_and_allows_from_it(self) -> None:
        self.assertIn("start_not_before_kst 05:10: it is 2026-12-10 05:09:59 KST, before the start floor of the day",
                      compiler.start_window_refusal("05:10", "07:00", _kst("2026-12-10 05:09:59")))
        self.assertIsNone(compiler.start_window_refusal("05:10", "07:00", _kst("2026-12-10 05:10:00")))
        self.assertIsNone(compiler.start_window_refusal("05:10", "07:00", _kst("2026-12-10 07:00:00")))
        self.assertIn("after the start cap", compiler.start_window_refusal("05:10", "07:00", _kst("2026-12-10 07:00:01")))
        self.assertIn("before the start floor", compiler.start_window_refusal("05:10", "07:00", _kst("2026-12-10 00:30:00")))
        # A floor alone allows the rest of the day.
        self.assertIsNone(compiler.start_window_refusal("05:10", None, _kst("2026-12-10 23:59:59")))
        self.assertIsNotNone(compiler.start_window_refusal("05:10", None, _kst("2026-12-10 05:09:00")))
        # Neither bound: always allowed.
        self.assertIsNone(compiler.start_window_refusal(None, None, _kst("2026-12-10 03:00:00")))

    def test_floor_reads_the_kst_day_of_a_utc_clock(self) -> None:
        utc = timezone.utc
        self.assertIsNotNone(compiler.start_window_refusal("05:10", "07:00", datetime(2026, 12, 9, 20, 9, 59, tzinfo=utc)))
        self.assertIsNone(compiler.start_window_refusal("05:10", "07:00", datetime(2026, 12, 9, 20, 10, 0, tzinfo=utc)))
        # 21:00Z is 06:00 KST of the next date: inside, although 21:00 is after 07:00 on a UTC wall clock.
        self.assertIsNone(compiler.start_window_refusal("05:10", "07:00", datetime(2026, 12, 9, 21, 0, 0, tzinfo=utc)))

    def test_a_floor_later_than_the_cap_is_a_window_across_midnight(self) -> None:
        for moment in ("2026-12-10 22:00:00", "2026-12-10 23:59:59", "2026-12-11 00:00:00", "2026-12-11 02:00:00"):
            self.assertIsNone(compiler.start_window_refusal("22:00", "02:00", _kst(moment)), moment)
        for moment in ("2026-12-11 02:00:01", "2026-12-11 12:00:00", "2026-12-11 21:59:59"):
            self.assertIn("before the start floor", compiler.start_window_refusal("22:00", "02:00", _kst(moment)), moment)

    def test_malformed_floors_are_refused_by_the_registry_check(self) -> None:
        catalog, locations, profiles, queries, controllers = compiler.load_contracts()
        for bad in ("5:10", "24:00", 510, None):
            doc = json.loads(json.dumps(controllers))
            doc["controllers"]["F92-R"][compiler.START_FLOOR_KEY] = bad
            with self.subTest(value=bad), self.assertRaisesRegex(
                    compiler.ContractError, "controller F92-R start_not_before_kst"):
                compiler.validate_controllers(catalog, profiles, queries, doc, locations)

    def test_executor_guard_holds_preflight_and_run_before_the_floor(self) -> None:
        plan = {"controller": {"runtime": {"start_not_before_kst": "05:10", "start_not_after_kst": "07:00"}}}
        early = _kst("2026-12-10 05:05:00")
        for action in ("preflight", "run"):
            self.assertIn("before the start floor", executor_common.start_cap_refusal(plan, action, early))
            self.assertIsNone(executor_common.start_cap_refusal(plan, action, _kst("2026-12-10 05:15:00")))
        for action in ("cleanup", "recovery", "dry-run"):
            self.assertIsNone(executor_common.start_cap_refusal(plan, action, early))
        floor_only = {"controller": {"runtime": {"start_not_before_kst": "05:10"}}}
        self.assertIsNone(executor_common.start_cap_refusal(floor_only, "run", _kst("2026-12-10 23:00:00")))

    def test_executor_guard_fails_closed_on_an_unreadable_floor(self) -> None:
        plan = {"controller": {"runtime": {"start_not_before_kst": "5am", "start_not_after_kst": "07:00"}}}
        refusal = executor_common.start_cap_refusal(plan, "run", _kst("2026-12-10 06:00:00"))
        self.assertTrue(refusal.startswith(
            "start window (start_not_before_kst, start_not_after_kst) unreadable, refusing: "), refusal)

    def test_live_executor_refuses_before_the_floor_before_any_remote_call(self) -> None:
        slug = "f92-r-petition-sms-migration-lock-queue"
        for action in ("preflight", "run"):
            code, calls, err = self._live(slug, action, _kst("2026-12-10 05:09:30"))
            self.assertEqual((code, calls), (3, []), action)
            self.assertIn("refused: start_not_before_kst 05:10", err)

    def _profile_control(self, slug: str, clock: list[datetime]):
        """profile-control with the real plan and the real vmdb.lock executor, run in process; only the remote call
        (executor_common.execute) is stubbed. ``clock`` is popped once per executor call."""
        import tempfile

        control_spec = importlib.util.spec_from_file_location("start_cap_profile_control", SCENARIOS / "profile-control.py")
        assert control_spec and control_spec.loader
        control = importlib.util.module_from_spec(control_spec)
        control_spec.loader.exec_module(control)
        lock_spec = importlib.util.spec_from_file_location("start_cap_vmdb_lock", SCENARIOS / "profiles" / "vmdb_lock_executor.py")
        assert lock_spec and lock_spec.loader
        lock = importlib.util.module_from_spec(lock_spec)
        lock_spec.loader.exec_module(lock)
        plan = compiler.compile_plan(slug)
        remote: list[str] = []
        actions: list[tuple[str, int]] = []

        def runner(argv, timeout=None):
            action = argv[1]
            stderr = io.StringIO()
            with unittest.mock.patch.object(sys, "argv", list(argv)), \
                    unittest.mock.patch.object(executor_common, "utcnow", return_value=clock.pop(0)), \
                    unittest.mock.patch.object(executor_common, "execute",
                                               side_effect=lambda *a, **k: remote.append(action) or 0), \
                    contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as stop:
                executor_common.cli("vmdb.lock", lock.build_invocation, lock.validate)
            actions.append((action, stop.exception.code))
            return control.Result(stop.exception.code, "", stderr.getvalue())

        base = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, base, True)
        coordinator = base / "coordinator.json"
        coordinator.write_text(json.dumps({"active_lease": {
            "run_id": "run-1", "scenario_id": plan["scenario"]["id"], "fencing_token": 7,
            "expires_at": "2099-01-01T00:00:00+00:00"}, "dirty_run": None}), encoding="utf-8")
        controller = control.ProfileController(
            coordinator_state=coordinator, control_state=base / "profile-state.json",
            compile_plan=compiler.compile_plan, runner=runner,
            clock=lambda: datetime(2026, 12, 9, 21, 0, tzinfo=timezone.utc))
        level = plan["profile_instances"][0]["approved_levels"][0]
        common = {"slug": slug, "profile_id": "vmdb.lock", "run_id": "run-1", "fencing_token": 7,
                  "digest": plan["plan_digest"], "confirmation": executor_common.confirmation_for(plan)}
        return control, controller, common, level, remote, actions

    def test_profile_control_cleanup_after_the_cap_still_undoes(self) -> None:
        """Review item 6 (a): profile-control runs the executor preflight before a cleanup and ignores its result; the
        guard refuses that preflight after the cap, and cleanup and recovery still run."""
        clock = [_kst("2026-12-10 07:30:00")] * 3
        _, controller, common, _, remote, actions = self._profile_control(
            "f92-r-petition-sms-migration-lock-queue", clock)
        response = controller.execute(action="cleanup", idempotency_key="cleanup-run-1-7", **common)
        self.assertEqual(actions, [("preflight", 3), ("cleanup", 0), ("recovery", 0)])
        self.assertEqual(remote, ["cleanup", "recovery"])
        self.assertTrue(response["succeeded"])

    def test_profile_control_cleanup_before_the_floor_still_undoes(self) -> None:
        clock = [_kst("2026-12-10 05:09:30")] * 3
        _, controller, common, _, remote, actions = self._profile_control(
            "f92-r-petition-sms-migration-lock-queue", clock)
        response = controller.execute(action="cleanup", idempotency_key="cleanup-run-1-7", **common)
        self.assertEqual(actions, [("preflight", 3), ("cleanup", 0), ("recovery", 0)])
        self.assertEqual(remote, ["cleanup", "recovery"])
        self.assertTrue(response["succeeded"])

    def test_profile_control_apply_refused_at_run_after_a_preflight_just_inside_the_cap(self) -> None:
        """Review item 6 (b): the preflight passes at 06:59:50 KST and the run is refused at 07:00:10 KST, before the
        remote run: only the preflight reached the node."""
        clock = [_kst("2026-12-10 06:59:50"), _kst("2026-12-10 07:00:10")]
        control, controller, common, level, remote, actions = self._profile_control(
            "f92-r-petition-sms-migration-lock-queue", clock)
        with self.assertRaisesRegex(control.ControlError,
                                    "profile apply failed: refused: start_not_after_kst 07:00: it is 2026-12-10 07:00:10"):
            controller.execute(
                action="apply", idempotency_key="apply-run-1-7", level_index=0, level_id=level["level_id"],
                parameters_json=json.dumps(level["parameters"], sort_keys=True, separators=(",", ":"),
                                           ensure_ascii=False), **common)
        self.assertEqual(actions, [("preflight", 0), ("run", 3)])
        self.assertEqual(remote, ["preflight"])


if __name__ == "__main__":
    unittest.main()
