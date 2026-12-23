from __future__ import annotations

import copy
import importlib.util
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILES = ROOT / "profiles"
sys.path.insert(0, str(PROFILES))


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, PROFILES / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


db_ddl = load("db_ddl_executor")
kafka = load("kafka_control_executor")
network = load("network_fault_executor")


def plan(profile_id: str, scenario_id: str, params: dict, location: dict) -> dict:
    return {
        "scenario": {"id": scenario_id},
        "profile_instances": [{
            "profile_id": profile_id,
            "parameters": copy.deepcopy(params),
            "location": location,
        }],
    }


class DataNetworkExecutorFoundationTests(unittest.TestCase):
    def test_f02p_and_f04r_controller_evaluation_contracts(self) -> None:
        controllers = json.loads((ROOT / "registry" / "controllers.json").read_text())
        self.assertEqual(
            controllers["live_scenario_ids"][-6:],
            # 2026-10-08: F30-R(ready, calibration)이 끝에 붙었다.
            # 2026-10-08: 같은 날 F30-R 을 lenient 1단 고정 evaluation 으로 바꿨다(수명주기 결정). 라이브 소속과 순서는 그대로다.
            # 2026-10-08: F15-T2 폐기(정상 녹화 없음, 사용자 결정)로 빠져 F09-P 가 끝 6개에 들어왔다.
            # 2026-10-08: F32-R(후보, 고정 evaluation)이 끝에 붙어 F09-P 가 끝 6개에서 빠졌다.
            # 2026-10-08: F33-R(후보, 고정 evaluation)이 끝에 붙어 F17-P 가 끝 6개에서 빠졌다.
            # 2026-10-08: F35-R(후보, 고정 evaluation)이 끝에 붙어 F04-H 가 끝 6개에서 빠졌다.
            # 2026-10-08: F36-R(후보, 고정 evaluation)이 끝에 붙어 F15-H 가 끝 6개에서 빠졌다.
            # 2026-10-08: F37-R(후보, 고정 evaluation)이 끝에 붙어 F14-P 가 끝 6개에서 빠졌다.
            # 2026-10-08: F38-R(후보, 고정 evaluation)이 끝에 붙어 F30-R 이 끝 6개에서 빠졌다.
            # 2026-10-08: F39-R(후보, 고정 evaluation)이 끝에 붙어 F32-R 이 끝 6개에서 빠졌다.
            # 2026-10-09: F40-R(후보, 고정 evaluation)이 끝에 붙어 F33-R 이 끝 6개에서 빠졌다.
            # 2026-10-09: F17-H(후보, 고정 evaluation)이 끝에 붙어 F35-R 이 끝 6개에서 빠졌다.
            # 2026-10-09: F32-H(후보, 고정 evaluation)이 끝에 붙어 F36-R 이 끝 6개에서 빠졌다.
            # 2026-10-09: F33-P(후보, 고정 evaluation)이 끝에 붙어 F37-R 이 끝 6개에서 빠졌다.
            # 2026-10-09: F41-R(후보, 고정 evaluation)이 끝에 붙어 F38-R 이 끝 6개에서 빠졌다.
            # 2026-10-09: F42-R(후보, 고정 evaluation)이 끝에 붙어 F39-R 이 끝 6개에서 빠졌다.
            # 2026-10-09: F43-R(후보, 고정 evaluation)이 끝에 붙어 F40-R 이 끝 6개에서 빠졌다.
            # 2026-10-09: F44-R(후보, 고정 evaluation)이 끝에 붙어 F17-H 가 끝 6개에서 빠졌다.
            # 2026-10-09: F44-P(후보, 고정 evaluation)이 끝에 붙어 F32-H 가 끝 6개에서 빠졌다.
            # 2026-10-09: F47-R(후보, 고정 evaluation)이 끝에 붙어 F33-P 가 끝 6개에서 빠졌다.
            # 2026-10-09: F48-R(후보, 고정 evaluation)이 끝에 붙어 F41-R 이 끝 6개에서 빠졌다.
            # 2026-10-09: F49-R(후보, 고정 evaluation)이 끝에 붙어 F42-R 이 끝 6개에서 빠졌다.
            # 2026-10-09: F33-H(후보, 고정 evaluation)이 끝에 붙어 F43-R 이 끝 6개에서 빠졌다.
            # 2026-10-09: F49-H(후보, 고정 evaluation)이 끝에 붙어 F44-R 이 끝 6개에서 빠졌다.
            # 2026-10-09: F50-R(후보, 고정 evaluation)이 끝에 붙어 F44-P 가 끝 6개에서 빠졌다.
            # 2026-10-09: F48-P(후보, 고정 evaluation)이 끝에 붙어 F47-R 이 끝 6개에서 빠졌다.
            # 2026-10-09: F51-R(후보, 고정 evaluation)이 끝에 붙어 F48-R 이 끝 6개에서 빠졌다.
            # 2026-10-10: F43-P(후보, 고정 evaluation)이 끝에 붙어 F49-R 이 끝 6개에서 빠졌다.
            # 2026-10-10: F40-H(후보, 고정 evaluation)이 끝에 붙어 F33-H 가 끝 6개에서 빠졌다.
            # 2026-10-10: F52-R(후보, 고정 evaluation)이 끝에 붙어 F49-H 가 끝 6개에서 빠졌다.
            # 2026-10-10: F53-R(후보, 고정 evaluation)이 끝에 붙어 F50-R 이 끝 6개에서 빠졌다.
            # 2026-10-10: F53-P(후보, 고정 evaluation)이 끝에 붙어 F48-P 가 끝 6개에서 빠졌다.
            # 2026-10-10: F42-P(후보, 고정 evaluation)이 끝에 붙어 F51-R 이 끝 6개에서 빠졌다.
            # 2026-10-10: F35-H(후보, 고정 evaluation)이 끝에 붙어 F43-P 가 끝 6개에서 빠졌다.
            # 2026-10-10: F32-P(후보, 고정 evaluation)이 끝에 붙어 F40-H 가 끝 6개에서 빠졌다.
            # 2026-10-10: F54-R(후보, 고정 evaluation)이 끝에 붙어 F52-R 이 끝 6개에서 빠졌다.
            # 2026-10-10: F49-P(후보, 고정 evaluation)이 끝에 붙어 F53-R 이 끝 6개에서 빠졌다.
            # 2026-10-10: F55-R(후보, 고정 evaluation)이 끝에 붙어 F53-P 가 끝 6개에서 빠졌다.
            # 2026-10-10: F56-R(후보, 고정 evaluation)이 끝에 붙어 F42-P 가 끝 6개에서 빠졌다.
            # 2026-10-10: F51-H(후보, 고정 evaluation)이 끝에 붙어 F35-H 가 끝 6개에서 빠졌다.
            # 2026-10-10: F57-R(후보, 고정 evaluation)이 끝에 붙어 F32-P 가 끝 6개에서 빠졌다.
            # 2026-10-10: F23-P(후보, 고정 evaluation)이 끝에 붙어 F54-R 이 끝 6개에서 빠졌다.
            # 2026-10-10: F58-R(후보, 고정 evaluation)이 끝에 붙어 F49-P 가 끝 6개에서 빠졌다.
            # 2026-10-10: F59-R(후보, 고정 evaluation)이 끝에 붙어 F55-R 이 끝 6개에서 빠졌다.
            # 2026-10-10: F59-P(후보, 고정 evaluation)이 끝에 붙어 F56-R 이 끝 6개에서 빠졌다.
            # 2026-10-10: F36-H(후보, 고정 evaluation)이 끝에 붙어 F51-H 가 끝 6개에서 빠졌다.
            # 2026-10-10: F41-H(후보, 고정 evaluation)이 끝에 붙어 F57-R 이 끝 6개에서 빠졌다.
            # 2026-10-10: F60-R(후보, 고정 evaluation)이 끝에 붙어 F23-P 가 끝 6개에서 빠졌다.
            # 2026-10-11: F57-P(후보, 고정 evaluation)이 끝에 붙어 F58-R 이 끝 6개에서 빠졌다.
            # 2026-10-11: F63-R(후보, 고정 evaluation)이 끝에 붙어 F59-R 이 끝 6개에서 빠졌다.
            # 2026-10-11: F64-R(후보, 고정 evaluation)이 끝에 붙어 F59-P 가 끝 6개에서 빠졌다.
            # 2026-10-11: F65-R(후보, 고정 evaluation)이 끝에 붙어 F36-H 가 끝 6개에서 빠졌다.
            # 2026-10-11: F66-R(후보, 고정 evaluation)이 끝에 붙어 F41-H 가 끝 6개에서 빠졌다.
            # 2026-10-11: F64-P(후보, 고정 evaluation)이 끝에 붙어 F60-R 이 끝 6개에서 빠졌다.
            # 2026-10-11: F66-P(후보, 고정 evaluation)이 끝에 붙어 F57-P 가 끝 6개에서 빠졌다.
            # 2026-10-11: F60-H(후보, 고정 evaluation)이 끝에 붙어 F63-R 이 끝 6개에서 빠졌다.
            # 2026-10-11: F54-P(후보, 고정 evaluation)이 끝에 붙어 F64-R 이 끝 6개에서 빠졌다.
            # 2026-10-11: F51-P(후보, 고정 evaluation)이 끝에 붙어 F65-R 이 끝 6개에서 빠졌다.
            # 2026-10-11: F39-H(후보, 고정 evaluation)이 끝에 붙어 F66-R 이 끝 6개에서 빠졌다.
            # 2026-10-11: F63-P(후보, 고정 evaluation)이 끝에 붙어 F64-P 가 끝 6개에서 빠졌다.
            # 2026-10-11: F67-R(후보, 고정 evaluation)이 끝에 붙어 F66-P 가 끝 6개에서 빠졌다.
            # 2026-10-11: F37-H(후보, 고정 evaluation)이 끝에 붙어 F60-H 가 끝 6개에서 빠졌다.
            # 2026-10-11: F53-H(후보, 고정 evaluation)이 끝에 붙어 F54-P 가 끝 6개에서 빠졌다.
            # 2026-10-11: F67-H(후보, 고정 evaluation)이 끝에 붙어 F51-P 가 끝 6개에서 빠졌다.
            # 2026-10-11: F60-P(후보, 고정 evaluation)이 끝에 붙어 F39-H 가 끝 6개에서 빠졌다.
            # 2026-10-11: F35-P(후보, 고정 evaluation)이 끝에 붙어 F63-P 가 끝 6개에서 빠졌다.
            # 2026-10-11: F16-P(후보, 고정 evaluation)이 끝에 붙어 F67-R 이 끝 6개에서 빠졌다.
            # 2026-10-12: F68-R(후보, 고정 evaluation)이 끝에 붙어 F37-H 가 끝 6개에서 빠졌다.
            # 2026-10-12: F69-R(후보, 고정 evaluation)이 끝에 붙어 F53-H 가 끝 6개에서 빠졌다.
            # 2026-10-12: F36-P(후보, 고정 evaluation)이 끝에 붙어 F67-H 가 끝 6개에서 빠졌다.
            # 2026-10-12: F65-P(후보, 고정 evaluation)이 끝에 붙어 F60-P 가 끝 6개에서 빠졌다.
            # 2026-10-12: F70-R(후보, 고정 evaluation)이 끝에 붙어 F35-P 가 끝 6개에서 빠졌다.
            # 2026-10-12: F71-R(후보, 고정 evaluation)이 끝에 붙어 F16-P 가 끝 6개에서 빠졌다.
            # 2026-10-12: F72-R(후보, 고정 evaluation)이 끝에 붙어 F68-R 이 끝 6개에서 빠졌다.
            # 2026-10-12: F70-P(후보, 고정 evaluation)이 끝에 붙어 F69-R 이 끝 6개에서 빠졌다.
            # 2026-10-12: F73-R(후보, 고정 evaluation)이 끝에 붙어 F36-P 가 끝 6개에서 빠졌다.
            # 2026-10-12: F74-R(후보, 고정 evaluation)이 끝에 붙어 F65-P 가 끝 6개에서 빠졌다.
            # 2026-10-12: F75-R(후보, 고정 evaluation)이 끝에 붙어 F70-R 이 끝 6개에서 빠졌다.
            # 2026-10-12: F76-R(후보, 고정 evaluation)이 끝에 붙어 F71-R 이 끝 6개에서 빠졌다.
            # 2026-10-12: F76-P(후보, 고정 evaluation)이 끝에 붙어 F72-R 이 끝 6개에서 빠졌다.
            # 2026-10-12: F77-R(후보, 고정 evaluation)이 끝에 붙어 F70-P 가 끝 6개에서 빠졌다.
            # 2026-10-12: F71-H(후보, 고정 evaluation)이 끝에 붙어 F73-R 이 끝 6개에서 빠졌다.
            # 2026-10-12: F79-R(후보, 고정 evaluation)이 끝에 붙어 F74-R 이 끝 6개에서 빠졌다.
            # 2026-10-16: F80-R(후보, 고정 evaluation)이 끝에 붙어 F75-R 이 끝 6개에서 빠졌다.
            # 2026-10-30: F69-P(후보, 고정 evaluation)이 끝에 붙어 F76-R 이 끝 6개에서 빠졌다.
            # 2026-11-25: F72-P(후보, 고정 evaluation, 첫 민원 포털 시나리오)가 끝에 붙어 F76-P 가 끝 6개에서 빠졌다.
            # 2026-11-25: F80-P(후보, 고정 evaluation, 첫 SMS 전용 민원 포털 시나리오)가 끝에 붙어 F77-R 이 끝 6개에서 빠졌다.
            # 2026-11-27: F72-H(후보, 고정 evaluation, 민원 포털 라우터 링크 끊김)가 끝에 붙어 F71-H 가 끝 6개에서 빠졌다.
            # 2026-11-27: F81-R(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 색인 삭제)이 끝에 붙어 F79-R 이 끝 6개에서 빠졌다.
            # 2026-11-27: F82-R(후보, 고정 evaluation, 민원 포털 라우터 운영자 속도 제한)가 끝에 붙어 F80-R 이 끝 6개에서 빠졌다.
            # 2026-11-28: F83-R(후보, 고정 evaluation, 민원 포털 DB 서버 메모리 thrashing 먹통)가 끝에 붙어 F69-P 가 끝 6개에서 빠졌다.
            # 2026-11-30: F80-H(후보, 고정 evaluation, 민원 포털 운영자 DB 서비스 멈춤)가 끝에 붙어 F72-P 가 끝 6개에서 빠졌다.
            # 2026-11-30: F84-R(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 WAS DB 설정 배포)가 끝에 붙어 F80-P 가 끝 6개에서 빠졌다.
            # 2026-11-30: F85-R(후보, 고정 evaluation, 민원 포털 DB 데이터 디스크 가득 참)가 끝에 붙어 F72-H 가 끝 6개에서 빠졌다.
            # 2026-12-08: F86-R(후보, 고정 evaluation, 민원 포털 DB 서버 내보내기 작업의 표 잠금)이 끝에 붙어 F81-R 이 끝 6개에서 빠졌다.
            # 2026-12-08: F87-R(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 DB 접속 허용 규칙 축소)이 끝에 붙어 F82-R 이 끝 6개에서 빠졌다.
            # 2026-12-08: F39-P(후보, 고정 evaluation, 민원 포털 웹 서버 Apache 프록시 대상 오설정)가 끝에 붙어 F83-R 이 끝 6개에서 빠졌다.
            # 2026-12-08: F88-R(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 처리 이력 시퀀스 되돌림)이 끝에 붙어 F80-H 가 끝 6개에서 빠졌다.
            # 2026-12-08: F89-R(후보, 고정 evaluation, 민원 포털 운영자 DB 앱 계정 로그인 불가)이 끝에 붙어 F84-R 이 끝 6개에서 빠졌다.
            # 2026-12-08: F90-R(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 열 이름 선적용)이 끝에 붙어 F85-R 이 끝 6개에서 빠졌다.
            # 2026-12-08: F38-P(후보, 고정 evaluation, 민원 포털 운영자 인스턴스 읽기 전용 설정)가 끝에 붙어 F86-R 이 끝 6개에서 빠졌다.
            # 2026-12-09: F92-R(후보, 고정 evaluation, SMS 전용 민원 포털 내보내기 뒤 운영자 마이그레이션 잠금 대기열)이 끝에 붙어 F87-R 이 끝 6개에서 빠졌다.
            # 2026-12-09: F55-P(후보, 고정 evaluation, 민원 포털 운영자 WAS 요청 한도 필터)가 끝에 붙어 F39-P 가 끝 6개에서 빠졌다.
            # 2026-12-09: F94-R(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 웹 서버 균형기 차단 조건)이 끝에 붙어 F88-R 이 끝 6개에서 빠졌다.
            # 2026-12-09: F95-R(후보, 고정 evaluation, 민원 포털 운영자 라우터 WAS 쪽 인터페이스 내림)이 끝에 붙어 F89-R 이 끝 6개에서 빠졌다.
            # 2026-12-10: F96-R(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 부서 표 삭제)이 끝에 붙어 F90-R 이 끝 6개에서 빠졌다.
            # 2026-12-10: F97-R(후보, 고정 evaluation, 민원 포털 운영자 백필 취소가 처리 이력 표를 보류 이름으로)이 끝에 붙어 F38-P 가 끝 6개에서 빠졌다.
            # 2026-12-11: F98-R(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 DB 인증서 교체가 PostgreSQL 기동을 막음)이 끝에 붙어 F92-R 이 끝 6개에서 빠졌다.
            # 2026-12-12: F88-P(후보, 고정 evaluation, 민원 포털 운영자 민원 표 키 생성기 되돌림)가 끝에 붙어 F55-P 가 끝 6개에서 빠졌다.
            # 2026-12-12: F96-H(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 앱 계정 권한 정합화에서 부서 표 빠짐)가 끝에 붙어 F94-R 이 끝 6개에서 빠졌다.
            # 2026-12-21: F86-H(후보, 고정 evaluation, 민원 포털 db01 이관 대조 작업이 DB 연결 자리를 다 씀)가 끝에 붙어 F95-R 이 끝 6개에서 빠졌다.
            # 2026-12-21: F86-P(후보, 고정 evaluation, SMS 전용 민원 포털 dbsvr01 이관 대조 작업이 DB 연결 자리를 다 씀)가 끝에 붙어 F96-R 이 끝 6개에서 빠졌다.
            # 2026-12-22: F94-P(후보, 고정 evaluation, 민원 포털 운영자 웹 서버 균형기 차단 조건, F94-R 의 T 판)가 끝에 붙어 F97-R 이 끝 6개에서 빠졌다.
            # 2026-12-22: F80-Q(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 DB 서비스 멈춤, F80-H 의 S 판)가 끝에 붙어 F98-R 이 끝 6개에서 빠졌다.
            # 2026-12-23: F39-Q(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 웹 서버 프록시 대상 오기, F39-P 의 S 판)가 끝에 붙어 F88-P 가 끝 6개에서 빠졌다.
            ["F96-H", "F86-H", "F86-P", "F94-P", "F80-Q", "F39-Q"],
        )

        # F02-P was parked on 2026-07-27 (nothing in food queries
        # idx_menus_category, and its only success rule — entry_status ne 0 —
        # is true whenever the service answers at all). The definition is kept
        # for recovery, so the executor contract stays guarded here; what
        # changed is that it must live in the parked archive, not the live
        # registry, or compile-plan would treat it as executable.
        parked = json.loads((ROOT / "registry" / "controllers-parked.json").read_text())
        self.assertNotIn("F02-P", controllers["controllers"])
        f02 = parked["controllers"]["F02-P"]
        self.assertEqual(f02["profile"]["levels"][0]["parameters"], db_ddl.CONTRACTS["F02-P"])
        self.assertEqual(
            {(rule["observation"], rule["op"], rule["value"]) for rule in f02["success"]["all"]},
            {("entry_status", "ne", 0)},
        )

        f04 = controllers["controllers"]["F04-R"]
        self.assertEqual(f04["profile"]["levels"][0]["parameters"], kafka.CONTRACTS["F04-R"])
        # success carries only damage. "shipping_replicas == 0" is a read-back of
        # the injection itself (we scaled the consumer down), so on 2026-07-28 it
        # moved to must_rule_out inverted: if the consumer is still running, the
        # injection never took and the run is invalid.
        self.assertEqual(
            {(rule["observation"], rule["op"], rule["value"]) for rule in f04["success"]["all"]},
            {("shipping_lag", "gt", 0)},
        )
        self.assertEqual(
            {(rule["observation"], rule["op"], rule["value"]) for rule in f04["must_rule_out"]["any"]},
            {("entry_status", "eq", 0), ("pod_ready", "eq", False), ("shipping_replicas", "gt", 0)},
        )

    def test_f04r_kafka_contract_snapshots_replicas_and_requires_lag_drain(self) -> None:
        params = kafka.CONTRACTS["F04-R"]
        kafka.validate("F04-R", params, {})
        invocation, stdin = kafka.build_invocation(plan(
            "kafka.control", "F04-R", params,
            {"transport": "kubectl", "namespace": "rca-testbed-commerce"},
        ), "cleanup")
        self.assertEqual(invocation[0], "/usr/bin/bash")
        script = stdin.decode()
        self.assertIn('current_replicas >"$state.tmp"', script)
        self.assertIn('--replicas="$original"', script)
        self.assertIn("kafka-consumer-groups.sh", script)
        self.assertIn("wait_lag_zero", script)
        self.assertIn('[[ "$(lag)" == "0" ]]', script)

    def test_kafka_rejects_unverified_outbox_and_rate_control_surfaces(self) -> None:
        for scenario_id in ("F04-H", "F04-P"):
            with self.assertRaisesRegex(kafka.ExecutorError, "no verified independent"):
                kafka.validate(scenario_id, {}, {})

    def test_f02r_postgres_contract_snapshots_exact_inverse_ddl(self) -> None:
        params = db_ddl.CONTRACTS["F02-R"]
        db_ddl.validate("F02-R", params, {})
        invocation, stdin = db_ddl.build_invocation(plan(
            "db.ddl", "F02-R", params,
            {"transport": "ssh", "host": "192.168.122.206", "user": "nkia"},
        ), "run")
        self.assertEqual(invocation[0], "/usr/bin/ssh")
        self.assertIn("BatchMode=yes", invocation)
        self.assertIn("StrictHostKeyChecking=yes", invocation)
        script = stdin.decode()
        self.assertIn('current_definition >"$state.tmp"', script)
        self.assertIn('sql "$original;"', script)
        self.assertIn('[[ "$original" == "$expected" ]]', script)
        self.assertIn("pg_stat_activity", script)

    def test_db_ddl_rejects_mysql_without_verified_client_and_credentials(self) -> None:
        with self.assertRaisesRegex(db_ddl.ExecutorError, "no verified database client"):
            db_ddl.validate("F02-P", {}, {})

    def test_exact_contracts_reject_parameter_drift(self) -> None:
        kafka_params = copy.deepcopy(kafka.CONTRACTS["F04-R"])
        kafka_params["consumer_group"] = "shipping-service-copy"
        with self.assertRaisesRegex(kafka.ExecutorError, "exactly match"):
            kafka.validate("F04-R", kafka_params, {})
        db_params = copy.deepcopy(db_ddl.CONTRACTS["F02-R"])
        db_params["index"] = "idx_products_category"
        with self.assertRaisesRegex(db_ddl.ExecutorError, "exactly match"):
            db_ddl.validate("F02-R", db_params, {})

    def test_all_current_network_scenarios_fail_closed(self) -> None:
        for scenario_id, reason in network.BLOCKED.items():
            with self.subTest(scenario_id=scenario_id):
                with self.assertRaisesRegex(network.ExecutorError, reason.split()[0]):
                    network.validate(scenario_id, {}, {})
                with self.assertRaises(network.ExecutorError):
                    network.build_invocation({"scenario": {"id": scenario_id}}, "run")


if __name__ == "__main__":
    unittest.main()
