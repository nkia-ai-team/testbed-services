"""audit-run-causality.py 가드.

이 감사기가 틀리면 "통과가 진짜인가"라는 질문 자체가 틀린 답을 받는다. 그래서
오늘 실제로 잡아낸 오작동 두 개를 회귀로 고정한다:

  · 진입 서비스를 시나리오 domain 으로 고르면 교차 도메인에서 조용히 0건이 된다
    (F17-R: domain=core-banking 인데 판정 신호는 commerce 의 checkout_5xx_rate).
  · 정답지의 짧은 이름(`food-order`)을 APM 이름(`food-delivery-order`)으로 못 바꾸면
    대상 집합이 통째로 비어 모든 run 이 "판정 불가"가 된다.

라이브 ClickHouse 없이 돈다 — 질의는 주입한다.
"""
from __future__ import annotations

import importlib.util
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("audit_run_causality", ROOT / "audit-run-causality.py")
assert _spec and _spec.loader
audit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(audit)


KNOWN = {"commerce-order", "commerce-payment", "food-delivery-order",
         "food-delivery-payment", "core-banking-transfer", "core-banking-ledger"}


def tick(elapsed: int, at: str, streaks: dict[str, int], signals: dict | None = None) -> dict:
    return {"elapsed_sec": elapsed, "at": at, "phase": "evaluating",
            "streaks": streaks, "signals": signals or {}}


class SignalClassificationTests(unittest.TestCase):
    def test_failure_rate_family_is_recognised(self) -> None:
        for signal in ("checkout_5xx_rate", "order_create_5xx_rate", "payment_error_rate",
                       "transfer_2xx_rate", "order_error_rate", "lookup_nonok_rate"):
            self.assertTrue(audit.is_failure_rate(signal), signal)

    def test_latency_and_resource_signals_are_not_failure_rate(self) -> None:
        # 지연·자원 계열은 상류 고장을 그대로 흡수하지 않으므로 이 검사 대상이 아니다.
        for signal in ("order_p95", "node_mem_util", "disk_io_util", "achieved_rps",
                       "order_hikari_pending"):
            self.assertFalse(audit.is_failure_rate(signal), signal)


class NameNormalisationTests(unittest.TestCase):
    def test_answer_key_short_names_map_to_apm_names(self) -> None:
        self.assertEqual(audit.to_apm_service("food-payment", "food-delivery", KNOWN),
                         "food-delivery-payment")
        self.assertEqual(audit.to_apm_service("food-order", "food-delivery", KNOWN),
                         "food-delivery-order")

    def test_already_apm_names_pass_through_and_suffixes_are_stripped(self) -> None:
        self.assertEqual(audit.to_apm_service("commerce-payment", "commerce", KNOWN),
                         "commerce-payment")
        # commerce-postgres:schema.table 는 DB 라 APM 스팬이 없다 → None
        self.assertIsNone(audit.to_apm_service("commerce-postgres:inventory_schema.inventory",
                                               "commerce", KNOWN))

    def test_non_apm_targets_are_dropped_rather_than_guessed(self) -> None:
        # mock 은 otel 에이전트가 없다. 억지로 매핑하면 없는 근거를 만들어낸다.
        self.assertIsNone(audit.to_apm_service("testbed-external-pg-mock", "food-delivery", KNOWN))

    def test_a_name_keeps_its_own_domain_in_a_cross_domain_scenario(self) -> None:
        # 2026-11-12 v4 TRIG: 접두를 시나리오 도메인 접두로 바꾸면 commerce 시나리오 F15-H 의
        # food-payment 가 commerce-payment 로 읽혔다. 이름의 도메인은 이름의 접두가 정한다.
        self.assertEqual(audit.to_apm_service("food-payment", "commerce", KNOWN), "food-delivery-payment")
        self.assertEqual(audit.to_apm_service("food-order", "commerce", KNOWN), "food-delivery-order")
        self.assertEqual(audit.to_apm_service("banking-transfer", "commerce", KNOWN), "core-banking-transfer")
        self.assertEqual(audit.to_apm_service("banking-ledger", "food-delivery", KNOWN), "core-banking-ledger")
        self.assertEqual(audit.to_apm_service("food-order", "core-banking", KNOWN), "food-delivery-order")
        # 다른 도메인에 없는 서비스는 시나리오 도메인의 같은 꼬리로 바꿔 짓지 않는다.
        self.assertIsNone(audit.to_apm_service("food-transfer", "core-banking", KNOWN))

    def test_a_product_target_name_is_read_as_that_one_object(self) -> None:
        # 제품 대상 이름 꼴 `<네임스페이스>/<Deployment>` 는 그 네임스페이스의 그 대상 하나다.
        # 앱 Deployment 면 그 도메인의 APM 이름, mock, Job, 할당량처럼 APM 스팬이 없는 대상이면 None.
        self.assertEqual(audit.to_apm_service("rca-testbed-food/testbed-payment", "commerce", KNOWN),
                         "food-delivery-payment")
        self.assertEqual(audit.to_apm_service("rca-testbed-commerce/testbed-payment", "food-delivery", KNOWN),
                         "commerce-payment")
        self.assertEqual(audit.to_apm_service("rca-testbed-banking/deployment/testbed-ledger", "commerce", KNOWN),
                         "core-banking-ledger")
        # 그 앱의 파드, 레플리카셋, 파드 안 컨테이너도 같은 앱이다.
        self.assertEqual(audit.to_apm_service("rca-testbed-food/testbed-payment-78b789d675-22rrw", "commerce", KNOWN),
                         "food-delivery-payment")
        self.assertEqual(audit.to_apm_service("rca-testbed-food/testbed-payment-78b789d675", "commerce", KNOWN),
                         "food-delivery-payment")
        self.assertEqual(
            audit.to_apm_service("rca-testbed-banking/testbed-transfer-5d9c7b8f4-x2k7p/transfer-service", "commerce",
                                 KNOWN),
            "core-banking-transfer")
        for name in ("rca-testbed-food/testbed-external-pg-mock",
                     "rca-testbed-commerce/testbed-external-pg-mock",
                     "rca-testbed-banking/job/ledger-statement-backfill",
                     "rca-testbed-banking/compute-resources",
                     "rca-testbed-food/testbed-dispatch",      # APM 집합(KNOWN)에 없는 앱
                     "other-namespace/testbed-order"):
            self.assertIsNone(audit.to_apm_service(name, "commerce", KNOWN), name)

    def test_two_root_scenarios_do_not_borrow_the_scenario_domain(self) -> None:
        # F15-H 꼴: commerce 시나리오의 두 번째 근본과 증상이 food 이름이다.
        metadata = {"F15-H": {"domain": "commerce",
                              "root_cause": {"target_id": "commerce-postgres:inventory_schema.inventory"},
                              "scoring": {"accept": ["commerce-postgres:inventory_schema.inventory"],
                                          "partial": ["food-payment", "food-order"]}}}
        targets, _ = audit.injection_targets("F15-H", metadata, KNOWN, "commerce-order")
        self.assertEqual(targets, {"food-delivery-payment", "food-delivery-order"})

    def test_registry_two_root_scenarios_name_no_commerce_service_they_do_not_name(self) -> None:
        # 실제 정답지: F15-H, F15-T1, F15-T2 는 commerce order, payment 를 어느 칸에도 적지 않는다.
        registry = ROOT / "registry"
        metadata = json.loads((registry / "scenario-metadata.json").read_text(encoding="utf-8"))["scenarios"]
        policy = json.loads((registry / "decoy-deployments.json").read_text(encoding="utf-8"))
        known = {target["service_name"] for target in policy["targets"]}
        for scenario_id in ("F15-H", "F15-T1", "F15-T2"):
            targets, _ = audit.injection_targets(scenario_id, metadata, known, None)
            self.assertFalse(targets & {"commerce-order", "commerce-payment"}, (scenario_id, sorted(targets)))
            self.assertIn("food-delivery-payment", targets, scenario_id)


class EntryServiceTests(unittest.TestCase):
    def test_signal_wins_over_domain_for_cross_domain_scenarios(self) -> None:
        # F17-R 회귀: 주입은 banking 인데 판정 신호는 commerce 체크아웃이다.
        self.assertEqual(
            audit.entry_service_for(["checkout_5xx_rate"], "core-banking"), "commerce-order")

    def test_domain_is_the_fallback(self) -> None:
        self.assertEqual(audit.entry_service_for(["something_else_rate"], "food-delivery"),
                         "food-delivery-order")

    def test_entry_service_is_excluded_from_targets(self) -> None:
        # 진입 서비스를 대상에 남기면 모든 실패 트레이스가 대상을 포함해 비율이 1.0 이
        # 되고 검사가 공허해진다.
        metadata = {"F19-P": {"domain": "food-delivery",
                              "root_cause": {"target_id": "testbed-external-pg-mock",
                                             "trigger_target_id": "food-order"},
                              "scoring": {"accept": ["testbed-external-pg-mock"],
                                          "partial": ["food-order", "food-payment"]}}}
        targets, domain = audit.injection_targets("F19-P", metadata, KNOWN, "food-delivery-order")
        self.assertEqual(targets, {"food-delivery-payment"})
        self.assertEqual(domain, "food-delivery")


class VerdictWindowTests(unittest.TestCase):
    def test_window_is_the_streak_that_confirmed_the_verdict(self) -> None:
        ticks = [
            tick(0, "2026-08-07T00:00:00Z", {"success": 0}),
            tick(15, "2026-08-07T00:00:15Z", {"success": 0}),
            tick(30, "2026-08-07T00:00:30Z", {"success": 1}),
            tick(45, "2026-08-07T00:00:45Z", {"success": 2}),
            tick(60, "2026-08-07T00:01:00Z", {"success": 3}),
            tick(75, "2026-08-07T00:01:15Z", {"success": 4}),
        ]
        run = {"ticks": ticks}
        start, end, span = audit.verdict_window(run, "success", 3)
        self.assertEqual((start, end, span), ("2026-08-07T00:00:30Z", "2026-08-07T00:01:00Z", 3))

    def test_missing_confirmation_is_an_error_not_a_guess(self) -> None:
        run = {"ticks": [tick(0, "2026-08-07T00:00:00Z", {"success": 1})]}
        with self.assertRaises(audit.AuditError):
            audit.verdict_window(run, "success", 3)


class CausalCheckTests(unittest.TestCase):
    def _check(self, failed: int, touching: int):
        return audit.causal_check(
            start_at="2026-08-07T00:00:00Z", end_at="2026-08-07T00:01:00Z",
            entry_service="commerce-order", targets={"commerce-payment"},
            query=lambda sql: [{"failed_traces": failed, "traces_touching_target": touching}])

    def test_absent_when_no_failure_trace_touches_the_target(self) -> None:
        # F19 가 정확히 이 모양이었다: 482건 중 0건.
        result = self._check(482, 0)
        self.assertEqual(result["status"], "causality_absent")
        self.assertEqual(result["ratio"], 0.0)
        self.assertEqual(result["confidence"], "high")

    def test_present_when_most_failures_reach_the_target(self) -> None:
        result = self._check(100, 90)
        self.assertEqual(result["status"], "causality_present")
        self.assertEqual(result["confidence"], "high")

    def test_partial_sits_between(self) -> None:
        self.assertEqual(self._check(169, 18)["status"], "causality_partial")

    def test_small_sample_is_undetermined_not_a_verdict(self) -> None:
        result = self._check(5, 0)
        self.assertEqual(result["status"], "undetermined")
        self.assertIn("표본 부족", result["reason"])

    def test_zero_failures_is_undetermined_not_absent(self) -> None:
        # 실패 자체가 없으면 "인과 없음"이 아니라 "물어볼 게 없음"이다.
        self.assertEqual(self._check(0, 0)["status"], "undetermined")

    def test_low_confidence_is_flagged_below_rule_of_three(self) -> None:
        result = self._check(23, 0)
        self.assertEqual(result["status"], "causality_absent")
        self.assertEqual(result["confidence"], "low")
        self.assertIn("rule of three", result["confidence_note"])

    def test_no_apm_target_is_undetermined(self) -> None:
        result = audit.causal_check(
            start_at="2026-08-07T00:00:00Z", end_at="2026-08-07T00:01:00Z",
            entry_service="commerce-order", targets=set(), query=lambda sql: [])
        self.assertEqual(result["status"], "undetermined")

    def test_service_names_are_quoted_into_sql(self) -> None:
        captured = {}

        def query(sql):
            captured["sql"] = sql
            return [{"failed_traces": 100, "traces_touching_target": 0}]

        audit.causal_check(start_at="2026-08-07T00:00:00Z", end_at="2026-08-07T00:01:00Z",
                           entry_service="commerce-order", targets={"o'brien"}, query=query)
        self.assertIn("'o''brien'", captured["sql"])


class CircuitBreakerTests(unittest.TestCase):
    """차단기가 열리면 하류 스팬이 사라진다 — 스팬 부재를 인과 부정으로 읽으면 안 된다.

    F01-H 실측: mock /v1/payments 429 → payment 실패 → @CircuitBreaker open → 이후
    checkout 은 fallback 의 502 를 받고 payment 를 부르지 않는다. order 502 가 734건인데
    payment 스팬은 half-open 탐침만 남았다.
    """

    def _check(self, failed, touching, tgt_spans, tgt_errors, entry_failures):
        def query(sql):
            if "entry_failures" in sql:      # 두 번째 질의: 대상 활동
                return [{"spans": tgt_spans, "errors": tgt_errors,
                         "entry_failures": entry_failures}]
            return [{"failed_traces": failed, "traces_touching_target": touching}]

        return audit.causal_check(
            start_at="2026-08-07T00:00:00Z", end_at="2026-08-07T00:01:00Z",
            entry_service="commerce-order", targets={"commerce-payment"}, query=query,
            injection_from="2026-08-07T00:00:00Z", injection_to="2026-08-07T00:08:00Z")

    def test_breaker_shape_is_not_reported_as_absent(self) -> None:
        # F01-H 모양: 대상 스팬은 거의 없지만 대상이 비례적으로 실패 중이다.
        result = self._check(failed=18, touching=0, tgt_spans=43, tgt_errors=38,
                             entry_failures=734)
        self.assertEqual(result["status"], "causality_via_breaker")
        self.assertEqual(result["target_errors"], 38)

    def test_quiet_target_is_genuinely_absent(self) -> None:
        # F19-P 모양: 대상이 아예 조용하다 — 진짜 인과 없음.
        result = self._check(failed=482, touching=0, tgt_spans=0, tgt_errors=0,
                             entry_failures=482)
        self.assertEqual(result["status"], "causality_absent")

    def test_disproportionate_target_errors_do_not_earn_a_breaker_verdict(self) -> None:
        # F19-S 모양: payment 오류 2건인데 order 실패는 258건이고 진짜 원인은 dispatch 였다.
        # 스팬 두어 건으로 차단기를 주장하면 원인이 딴 데 있는 run 이 전부 흐려진다.
        result = self._check(failed=15, touching=0, tgt_spans=2, tgt_errors=2,
                             entry_failures=258)
        self.assertEqual(result["status"], "causality_absent")
        self.assertEqual(result["entry_failures"], 258)

    def test_absent_verdict_always_shows_the_numbers_it_judged_on(self) -> None:
        # 임계 근처(F06-R)가 있으므로 읽는 사람이 직접 판단할 수 있어야 한다.
        result = self._check(failed=24, touching=1, tgt_spans=17, tgt_errors=17,
                             entry_failures=900)
        self.assertEqual(result["status"], "causality_absent")
        self.assertEqual(result["target_errors"], 17)
        self.assertEqual(result["entry_failures"], 900)


class ControlArmTests(unittest.TestCase):
    def test_baseline_without_denominator_is_uninterpretable(self) -> None:
        run = {"ticks": [tick(0, "t", {}, {"checkout_5xx_rate_baseline": {"value": 0.0}})]}
        arm = audit.control_arm(run, 0)
        self.assertEqual(arm["status"], "uninterpretable")
        self.assertIn("요청 없음", arm["reason"])

    def test_denominator_makes_it_interpretable_without_code_change(self) -> None:
        # 다음 배포에서 분모가 실리면 코드를 안 고쳐도 해석 가능해져야 한다 —
        # 조건이 데이터에 있지 코드에 박혀 있지 않기 때문이다.
        run = {"ticks": [tick(0, "t", {}, {"checkout_5xx_rate_baseline": {"value": 0.0},
                                           "checkout_count": {"value": 120}})]}
        arm = audit.control_arm(run, 0)
        self.assertEqual(arm["status"], "interpretable")
        self.assertEqual(arm["denominators"], {"checkout_count": 120})

    def test_unrelated_count_signal_is_not_mistaken_for_a_denominator(self) -> None:
        # F05-R 회귀: `restart_count`(파드 재시작 횟수)를 분모로 오인해 "해석 불가"를
        # "해석 가능"으로 뒤집었다. 접미사가 아니라 이름 줄기가 맞아야 한다.
        run = {"ticks": [tick(0, "t", {}, {"checkout_5xx_rate_baseline": {"value": 0.0},
                                           "restart_count": {"value": 3}})]}
        arm = audit.control_arm(run, 0)
        self.assertEqual(arm["status"], "uninterpretable")

    def test_absent_control_arm_is_reported_as_absent(self) -> None:
        run = {"ticks": [tick(0, "t", {}, {"order_p95": {"value": 1.0}})]}
        self.assertEqual(audit.control_arm(run, 0)["status"], "absent")


class DecidingGateTests(unittest.TestCase):
    def test_gate_is_derived_from_outcome_and_reason(self) -> None:
        def run(outcome, reason):
            return {"result": {"outcome": outcome},
                    "decisions": {"controller_state": {"reason": reason}}}

        self.assertEqual(audit.deciding_gate(run("succeeded", "success")), "success")
        self.assertEqual(audit.deciding_gate(run("aborted", "must_rule_out_detected")), "must_rule_out")
        self.assertEqual(audit.deciding_gate(run("aborted", "abort_condition")), "abort")
        # 타임아웃·사다리 소진은 게이트가 만든 판정이 아니다 → 인과를 물을 대상이 아니다.
        self.assertIsNone(audit.deciding_gate(run("failed", "calibration_levels_exhausted")))
        self.assertIsNone(audit.deciding_gate(run("failed", "evaluation_level_timeout")))


class TracelessDomainTests(unittest.TestCase):
    """VM 도메인(T civil-petition, S civil-petition-sms)은 설계상 트레이스가 없다.

    앞서는 진입 서비스가 비어 "미상"이 되거나, `lookup_nonok_rate` 를 실패율로 못 읽어
    "지연, 자원 계열"이라는 틀린 까닭이 적혔다. 트레이스 질의를 보내지 않고 까닭을 밝힌다.
    """

    INVENTORY = ROOT.parents[1] / "civil-petition" / "deploy" / "inventory"

    def _run_dir(self, tmp: Path, scenario_id: str) -> Path:
        run_dir = tmp / f"{scenario_id}-run-0000"
        run_dir.mkdir()
        ticks = [
            tick(0, "2026-11-28T02:09:30Z", {"success": 0}, {"lookup_nonok_rate": {"value": 0.0}}),
            tick(15, "2026-11-28T02:09:45Z", {"success": 1}, {"lookup_nonok_rate": {"value": 1.0}}),
            tick(30, "2026-11-28T02:10:00Z", {"success": 2}, {"lookup_nonok_rate": {"value": 1.0}}),
            tick(45, "2026-11-28T02:10:15Z", {"success": 3}, {"lookup_nonok_rate": {"value": 1.0}}),
        ]
        (run_dir / "ticks.jsonl").write_text("".join(json.dumps(t) + "\n" for t in ticks))
        (run_dir / "result.json").write_text(json.dumps({
            "scenario_id": scenario_id, "outcome": "succeeded",
            "t1": "2026-11-28T02:09:04Z", "t2": "2026-11-28T02:20:04Z"}))
        (run_dir / "state.json").write_text(json.dumps({
            "scenario_id": scenario_id,
            "spec": {"adaptive": {"success": {"consecutive_ticks": 3, "conditions": [
                {"signal": "lookup_nonok_rate", "op": "gte", "value": 0.5}]}}}}))
        (run_dir / "decisions.json").write_text(json.dumps({"controller_state": {"reason": "success"}}))
        return run_dir

    def _refuse(self, sql: str) -> list:
        raise AssertionError(f"트레이스 없는 도메인에 질의를 보냈다: {sql[:80]}")

    def test_vm_runs_are_not_applicable_with_the_reason_and_send_no_query(self) -> None:
        import tempfile
        metadata = audit.load_metadata()
        known = audit.apm_services()
        vm = sorted(sid for sid, m in metadata.items()
                    if m.get("domain") in ("civil-petition", "civil-petition-sms"))
        self.assertTrue({"civil-petition", "civil-petition-sms"}
                        <= {metadata[sid]["domain"] for sid in vm}, vm)
        with tempfile.TemporaryDirectory() as tmp:
            for sid in vm:
                with self.subTest(scenario=sid):
                    report = audit.audit_run(self._run_dir(Path(tmp), sid), metadata, self._refuse, known)
                    domain = metadata[sid]["domain"]
                    for key in ("activity_shift", "causal_evidence"):
                        self.assertEqual(report[key]["status"], "not_applicable")
                        self.assertIn(domain, report[key]["reason"])
                        self.assertIn("트레이스가 없다", report[key]["reason"])
                    self.assertEqual(report["deciding_gate"], "success")
                    self.assertEqual(report["failure_rate_signals"], ["lookup_nonok_rate"])
                    self.assertEqual(report["verdict_window"],
                                     {"from": "2026-11-28T02:09:45Z", "to": "2026-11-28T02:10:15Z", "ticks": 3})
                    self.assertIn("인과 미입증", audit.VERDICT_LABEL["causality_absent"])
                    self.assertNotIn("미입증", audit.render([report]))

    def test_traceless_keys_are_the_inventory_domains(self) -> None:
        domains = {json.loads((self.INVENTORY / name).read_text())["domain"] for name in ("t.json", "s.json")}
        self.assertEqual(set(audit.TRACELESS_DOMAINS), domains)

    def test_traced_domains_are_unchanged(self) -> None:
        for domain in ("commerce", "food-delivery", "core-banking", None, ""):
            self.assertIsNone(audit.traceless_reason(domain))
        self.assertFalse(set(audit.TRACELESS_DOMAINS) & set(audit.DOMAIN_ENTRY_SERVICE))


class RegistryDerivationTests(unittest.TestCase):
    def test_apm_service_set_comes_from_the_registry(self) -> None:
        # 러너 상수를 베끼지 않는다 — 베끼면 한쪽이 바뀔 때 조용히 어긋난다.
        services = audit.apm_services()
        self.assertIn("commerce-order", services)
        self.assertIn("food-delivery-payment", services)

    def test_every_signal_entry_mapping_points_at_a_real_service(self) -> None:
        services = audit.apm_services()
        for signal, service in audit.SIGNAL_ENTRY_SERVICE.items():
            self.assertIn(service, services, f"{signal} → {service} 가 레지스트리에 없다")


if __name__ == "__main__":
    unittest.main()
