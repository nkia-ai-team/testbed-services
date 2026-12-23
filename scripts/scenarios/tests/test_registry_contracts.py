from __future__ import annotations

import copy
import importlib.util
import json
import os
import re
import shlex
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("compile_plan", ROOT / "compile-plan.py")
assert SPEC and SPEC.loader
compile_plan_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(compile_plan_module)


# 원칙 8: 관제 데이터로 남는 주입 값에 시나리오 id 와 그것을 드러내는 꼴이 없어야 한다. id 는 대소문자를
# 가리지 않는다(`scenario-f03-h-...`). id 가 없어도 주입 도구를 드러내는 꼴(`scenario-` 이름, 실행기
# 라벨 키 `rca-scenario`, 주석 키 접두 `rca.lucida.ai/`, 세션 이름 `rca-F01-R-...`)도 같다.
# `scenario-profile-state` 는 러너 호스트의 상태 폴더라 여기서 보지 않는다(leakscan 의 inject_path 가 녹화에서 본다).
INJECTION_TRACE = re.compile(
    r"(?i)(?<![a-z0-9])f\d{2}-[a-z][a-z0-9]*(?![a-z0-9])"
    r"|(?<![a-z0-9])rca-scenario(?![a-z0-9])|(?<![a-z0-9])rca\.lucida\.ai/|(?<![a-z0-9])rca-f\d{2}-"
    r"|(?<![a-z0-9-])scenario-(?!profile-state)[a-z0-9]"
)
# 실행기 본문에 문자열로 들어가면 안 되는 도구 꼬리표(시나리오 변수를 거친 것도 포함).
TOOL_TAG = re.compile(
    r"(?i)(?<![a-z0-9])rca-scenario(?![a-z0-9-])|(?<![a-z0-9])rca\.lucida\.ai/|(?<![a-z0-9])rca-(f\d{2}|\$\{?scenario)"
    r"|(?<![a-z0-9-])scenario-(?!profile-state)[a-z0-9]|exec -a "
    # 2026-11-12 LEAK 2회차: 도구 이름을 단 라벨(옛 lucida.io/db-client, lucida.io/db-workload)과 러너 감별
    # SQL 의 설정 이름 접두(옛 lucida.).
    r"|(?<![a-z0-9])lucida\.io/|current_setting\('lucida\."
)


class RegistryContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        (
            cls.catalog,
            cls.locations,
            cls.profiles,
            cls.queries,
            cls.controllers,
        ) = compile_plan_module.load_contracts()

    def test_abort_gates_are_user_impact_only(self) -> None:
        # catastrophic abort 게이트 재정의(2026-07-20): pod_ready는 "재난인가"와
        # "이 pod이 트래픽을 받나"의 의미 이중성 때문에 시나리오의 의도된
        # rollout·eviction·의존성 전파가 자기 abort를 트리거한 계보가 5건
        # (F08-H·F05-G·F09-P·F11-G·F11-R). abort는 사용자 영향 신호만 허용:
        # entry_status==0 필수, available_replicas==0 선택, pod_ready 금지.
        # pod_ready 제거로 8틱 우회(F09-P 등)도 불필요해져 2틱으로 정규화됐다.
        for scenario_id, controller in self.controllers["controllers"].items():
            abort_items = controller["abort"]["any"]
            observations = {item["observation"] for item in abort_items}
            self.assertNotIn("pod_ready", observations, scenario_id)
            self.assertIn(
                ("entry_status", "eq", 0),
                {(i["observation"], i["op"], i["value"]) for i in abort_items},
                scenario_id,
            )
            self.assertEqual(controller["abort"]["consecutive_ticks"], 2, scenario_id)

    # Counts stay out of the name: it already read "64 scenarios" while asserting
    # 60, which is how the stale pins of 2026-07-29 got past review.
    def test_registry_closure_covers_catalog_scenarios_and_profiles(self) -> None:
        # 2026-10-08: 60 → 61. F30-R(draft) 추가.
        # 2026-10-08: 61 → 62. F32-R(후보) 추가.
        # 2026-10-08: 62 → 63. F33-R(후보) 추가.
        # 2026-10-08: 63 → 64. F35-R(후보) 추가. 프로파일 22 → 23(db.account 신설).
        # 2026-10-08: 64 → 65. F36-R(후보) 추가. 프로파일은 그대로(db.ddl 재사용).
        # 2026-10-08: 65 → 66. F37-R(후보) 추가. 프로파일 23 → 24(k8s.dns 신설).
        # 2026-10-08: 66 → 67. F38-R(후보) 추가. 프로파일 24 → 25(db.instance_readonly 신설).
        # 2026-10-08: 67 → 68. F39-R(후보) 추가. 기존 k8s.env 를 써서 프로파일 수는 그대로.
        # 2026-10-09: 68 → 69. F40-R(후보) 추가. 프로파일 25 → 26(db.config_row 신설).
        # 2026-10-09: 69 → 70. F17-H(후보) 추가. 프로파일 26 → 27(k8s.image 신설).
        # 2026-10-09: 70 → 71. F32-H(후보) 추가. 기존 k8s.env 를 써서 프로파일 수는 그대로.
        # 2026-10-09: 71 → 72. F33-P(후보) 추가. 기존 db.ddl 에 PostgreSQL 인덱스 교체 경로를 더해 프로파일 수는 그대로.
        # 2026-10-09: 72 → 73. F41-R(후보) 추가. 기존 k8s.image 에 release 모드를 더해 프로파일 수는 그대로.
        # 2026-10-09: 73 → 74. F42-R(후보) 추가. 기존 k8s.image release 모드를 써서 프로파일 수는 그대로.
        # 2026-10-09: 74 → 75. F43-R(후보) 추가. 기존 k8s.image release 모드를 commerce 네임스페이스로 넓혀 써서 프로파일 수는 그대로.
        # 2026-10-09: 75 → 76. F44-R(후보) 추가. 프로파일 27 → 28(host.firewall 신설).
        # 2026-10-09: 76 → 77. F44-P(후보) 추가. 기존 host.firewall 에 다른 노드 호출자 계약을 더해 프로파일 수는 그대로.
        # 2026-10-09: 77 → 78. F47-R(후보) 추가. 기존 k8s.image release 모드를 banking api 에 써서 프로파일 수는 그대로.
        # 2026-10-09: 78 → 79. F48-R(후보) 추가. 기존 db.ddl 에 MySQL 보류 표 모드를 더해 프로파일 수는 그대로.
        # 2026-10-09: 79 → 80. F49-R(후보) 추가. 기존 k8s.image release 모드를 food restaurant 에 써서 프로파일 수는 그대로.
        # 2026-10-09: 80 → 81. F33-H(후보) 추가. 기존 k8s.image release 모드를 food dispatch 에 써서 프로파일 수는 그대로.
        # 2026-10-09: 81 → 82. F49-H(후보) 추가. 기존 k8s.image release 모드를 food order 에 써서 프로파일 수는 그대로.
        # 2026-10-09: 82 → 83. F50-R(후보) 추가. 프로파일 28 → 29(k8s.quota 신설).
        # 2026-10-09: 83 → 84. F48-P(후보) 추가. 기존 db.ddl MySQL 보류 표 모드에 계약만 더해 프로파일 수는 그대로.
        # 2026-10-09: 84 → 85. F51-R(후보) 추가. 프로파일 29 → 30(k8s.scale 신설).
        # 2026-10-10: 85 → 86. F43-P(후보) 추가. 기존 k8s.image release 모드를 food dispatch 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-10: 86 → 87. F40-H(후보) 추가. 기존 k8s.image release 모드를 banking transfer 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-10: 87 → 88. F52-R(후보) 추가. 프로파일 30 → 31(host.image 신설).
        # 2026-10-10: 88 → 89. F53-R(후보) 추가. 기존 db.ddl 에 MySQL 표 지우기 모드를 더해 프로파일 수는 그대로.
        # 2026-10-10: 89 → 90. F53-P(후보) 추가. 기존 db.ddl 표 지우기 모드를 payments 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-10: 90 → 91. F42-P(후보) 추가. 기존 k8s.image release 모드를 food restaurant 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-10: 91 → 92. F35-H(후보) 추가. 기존 db.ddl 에 Oracle 표 지우기 모드를 더해 프로파일 수는 그대로.
        # 2026-10-10: 92 → 93. F32-P(후보) 추가. 기존 db.ddl MySQL 표 지우기 모드를 dispatches 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-10: 93 → 94. F54-R(후보) 추가. 기존 db.account 실행기에 프로필 한도 모드를 더해 프로파일 수는 그대로.
        # 2026-10-10: 94 → 95. F49-P(후보) 추가. 기존 k8s.image release 모드를 food payment 에 써서 프로파일 수는 그대로.
        # 2026-10-10: 95 → 96. F55-R(후보) 추가. 기존 k8s.image release 모드를 food dispatch 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-10: 96 → 97. F56-R(후보) 추가. 프로파일 31 → 32(db.row_delete 신설).
        # 2026-10-10: 97 → 98. F51-H(후보) 추가. 기존 k8s.image release 모드를 banking account 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-10: 98 → 99. F57-R(후보) 추가. 기존 db.ddl 에 Oracle identity 되감기 모드를 더해 프로파일 수는 그대로.
        # 2026-10-10: 99 → 100. F23-P(후보) 추가. 기존 db.ddl 에 PostgreSQL 표 지우기 모드를 더해 프로파일 수는 그대로.
        # 2026-10-10: 100 → 101. F58-R(후보) 추가. 기존 k8s.image release 모드를 food order 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-10: 101 → 102. F59-R(후보) 추가. 프로파일 32 → 33(k8s.job 신설).
        # 2026-10-10: 102 → 103. F59-P(후보) 추가. 기존 k8s.job 에 계좌별 내역 백필 모드를 더해 프로파일 수는 그대로.
        # 2026-10-10: 103 → 104. F36-H(후보) 추가. 기존 k8s.image release 모드를 food restaurant 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-10: 104 → 105. F41-H(후보) 추가. 기존 k8s.image release 모드를 banking account 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-10: 105 → 106. F60-R(후보) 추가. 기존 db.ddl 에 MySQL 외래 키 추가 모드를 더해 프로파일 수는 그대로.
        # 2026-10-11: 106 → 107. F57-P(후보) 추가. 기존 db.ddl 에 PostgreSQL 시퀀스 되감기 모드를 더해 프로파일 수는 그대로.
        # 2026-10-11: 107 → 108. F63-R(후보) 추가. 기존 k8s.image release 모드를 banking api 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-11: 108 → 109. F64-R(후보) 추가. 기존 k8s.env 를 commerce api-gateway 에 써서 프로파일 수는 그대로.
        # 2026-10-11: 109 → 110. F65-R(후보) 추가. 기존 k8s.env 를 banking transfer 에 써서 프로파일 수는 그대로.
        # 2026-10-11: 110 → 111. F66-R(후보) 추가. 기존 db.ddl 에 PostgreSQL 잠금 대기열 모드를 더해 프로파일 수는 그대로.
        # 2026-10-11: 111 → 112. F64-P(후보) 추가. 기존 k8s.env 를 banking api 에 써서 프로파일 수는 그대로.
        # 2026-10-11: 112 → 113. F66-P(후보) 추가. 기존 db.ddl 잠금 대기열 모드에 내보내기 열 목록 인자를 더해 프로파일 수는 그대로.
        # 2026-10-11: 113 → 114. F60-H(후보) 추가. 기존 db.ddl 에 MySQL 메타데이터 잠금 대기열 모드를 더해 프로파일 수는 그대로.
        # 2026-10-11: 114 → 115. F54-P(후보) 추가. 기존 db.account 실행기에 MySQL 시간당 쓰기 한도 모드를 더해 프로파일 수는 그대로.
        # 2026-10-11: 115 → 116. F51-P(후보) 추가. 프로파일 33 → 34(db.row_update 신설).
        # 2026-10-11: 116 → 117. F39-H(후보) 추가. 기존 k8s.image release 모드를 banking account 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-11: 117 → 118. F63-P(후보) 추가. 기존 k8s.image release 모드를 food dispatch 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-11: 118 → 119. F67-R(후보) 추가. 기존 db.ddl 에 PostgreSQL 표 정리(VACUUM FULL) 모드를 더해 프로파일 수는 그대로.
        # 2026-10-11: 119 → 120. F37-H(후보) 추가. 기존 k8s.image release 모드를 banking api 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-11: 120 → 121. F53-H(후보) 추가. 기존 db.ddl MySQL 메타데이터 잠금 대기열 모드를 food payments 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-11: 121 → 122. F67-H(후보) 추가. 기존 db.ddl PostgreSQL 잠금 대기열 모드를 commerce order_items 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-11: 122 → 123. F60-P(후보) 추가. 기존 db.ddl MySQL 보류 표 모드에 계약만 더해 프로파일 수는 그대로.
        # 2026-10-11: 123 → 124. F35-P(후보) 추가. 기존 db.ddl Oracle 표 지우기 모드에 선택 계약 triggers 를 더해 프로파일 수는 그대로.
        # 2026-10-11: 124 → 125. F16-P(후보) 추가. 기존 k8s.image release 모드를 commerce notification 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-12: 125 → 126. F68-R(후보) 추가. 기존 k8s.image release 모드를 banking transfer 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-12: 126 → 127. F69-R(후보) 추가. 기존 k8s.job 실행기에 DB 내보내기 계약을 더해 프로파일 수는 그대로.
        # 2026-10-12: 127 → 128. F36-P(후보) 추가. 기존 db.ddl MySQL 메타데이터 잠금 대기열 모드에 이어 읽는 표 인자를 더해 food menus 에 써서 프로파일 수는 그대로.
        # 2026-10-12: 128 → 129. F65-P(후보) 추가. 기존 k8s.env 를 commerce user 에 써서 프로파일 수는 그대로.
        # 2026-10-12: 129 → 130. F70-R(후보) 추가. 기존 load.north_south 에 새 부하 스크립트만 더해 프로파일 수는 그대로.
        # 2026-10-12: 130 → 131. F71-R(후보) 추가. 기존 db.account 실행기에 PostgreSQL 비밀번호 기한 모드를 더해 프로파일 수는 그대로.
        # 2026-10-12: 131 → 132. F72-R(후보) 추가. 기존 host.firewall 에 Oracle 리스너 계약을 더해 프로파일 수는 그대로.
        # 2026-10-12: 132 → 133. F70-P(후보) 추가. 기존 load.north_south 에 새 부하 스크립트만 더해 프로파일 수는 그대로.
        # 2026-10-12: 133 → 134. F73-R(후보) 추가. 기존 db.ddl PostgreSQL 잠금 대기열 모드에 이어 읽는 표 인자를 더해 프로파일 수는 그대로.
        # 2026-10-12: 134 → 135. F74-R(후보) 추가. 기존 load.north_south 에 새 부하 스크립트만 더해 프로파일 수는 그대로.
        # 2026-10-12: 135 → 136. F75-R(후보) 추가. 기존 k8s.image release 모드를 food dispatch 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-12: 136 → 137. F76-R(후보) 추가. 기존 k8s.image release 모드를 commerce product 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-12: 137 → 138. F76-P(후보) 추가. 기존 k8s.image release 모드를 food restaurant 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-12: 138 → 139. F77-R(후보) 추가. 기존 k8s.image 에 foreign 모드를 더해 프로파일 수는 그대로.
        # 2026-10-12: 139 → 140. F71-H(후보) 추가. 기존 db.account 실행기에 PostgreSQL 접근 규칙 좁히기 모드를 더해 프로파일 수는 그대로.
        # 2026-10-12: 140 → 141. F79-R(후보) 추가. 기존 k8s.image release 모드를 food payment 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-10-16: 141 → 142. F80-R(후보) 추가. 프로파일 34 → 35(host.job 신설).
        # 2026-10-30: 142 → 143. F69-P(후보) 추가. 기존 k8s.image release 모드를 commerce inventory 에 한 번 더 써서 프로파일 수는 그대로.
        # 2026-11-09: 시나리오 수는 그대로. 프로파일 35 → 36(db.cursor_reset 신설, F74-R 동반: 정리 뒤 건수 질의 커서 비우기와 계획 복귀 확인).
        # 2026-11-25: 143 → 144. F72-P(후보) 추가. 민원 포털 라우터 router.config 에 첫 계약(프로파일 수는 그대로).
        # 2026-11-25: 144 → 145. F80-P(후보) 추가. vmhost.stress 에 새 모드 memprocs 와 첫 계약(프로파일 수는 그대로).
        # 2026-11-27: 145 → 146. F72-H(후보) 추가. vmlink.state 에 첫 계약(프로파일 수는 그대로).
        # 2026-11-27: 146 → 147. F81-R(후보) 추가. vmdb.lock 에 새 모드 drop-index 와 첫 계약(프로파일 수는 그대로).
        # 2026-11-27: 147 → 148. F82-R(후보) 추가. router.qdisc 에 새 모드 operator-rate 와 첫 계약(프로파일 수는 그대로).
        # 2026-11-28: 148 → 149. F83-R(후보) 추가. vmhost.job 에 새 모드 memload 와 첫 계약, 66 도우미에 vm 동작(프로파일 수는 그대로).
        # 2026-11-30: 149 → 150. F80-H(후보) 추가. vm.service 에 첫 계약(기존 stop 동작, 프로파일 수는 그대로).
        # 2026-11-30: 150 → 151. F84-R(후보) 추가. vm.service 에 새 동작 rollout 과 첫 계약(프로파일 수는 그대로).
        # 2026-11-30: 151 → 152. F85-R(후보) 추가. vmhost.stress 에 새 모드 diskfull, router.config 에 미끼 계약(프로파일 수는 그대로).
        # 2026-12-08: 152 → 153. F86-R(후보) 추가. vmdb.lock 에 새 모드 export 와 계약(프로파일 수는 그대로).
        # 2026-12-08: 153 → 154. F87-R(후보) 추가. vm.service 기존 동작 config 에 계약(프로파일 수는 그대로).
        # 2026-12-08: 154 → 155. F39-P(후보) 추가. vm.service 기존 동작 config 에 web01 계약(프로파일 수는 그대로).
        # 2026-12-08: 155 → 156. F88-R(후보) 추가. vmdb.lock 에 새 모드 sequence-rewind 와 계약(프로파일 수는 그대로).
        # 2026-12-08: 156 → 157. F89-R(후보) 추가. vmdb.lock 에 새 모드 login-disable 과 계약(프로파일 수는 그대로).
        # 2026-12-08: 157 → 158. F90-R(후보) 추가. vmdb.lock 에 새 모드 column-rename 과 계약(프로파일 수는 그대로).
        # 2026-12-08: 158 → 159. F38-P(후보) 추가. vmdb.lock 에 새 모드 read-only-default 와 계약(프로파일 수는 그대로).
        # 2026-12-09: 159 → 160. F92-R(후보) 추가. vmdb.lock 에 새 모드 migration-queue 와 계약(프로파일 수는 그대로).
        # 2026-12-09: 160 → 161. F55-P(후보) 추가. vm.service 에 새 동작 rollout-add 와 계약(프로파일 수는 그대로).
        # 2026-12-09: 161 → 162. F94-R(후보) 추가. vm.service 기존 동작 config 에 websvr01 계약(프로파일 수는 그대로).
        # 2026-12-09: 162 → 163. F95-R(후보) 추가. router.config 에 선택 키 links 와 첫 계약(프로파일 수는 그대로).
        # 2026-12-10: 163 → 164. F96-R(후보) 추가. vmdb.lock 에 새 모드 table-drop 과 계약(프로파일 수는 그대로).
        # 2026-12-10: 164 → 165. F97-R(후보) 추가. vmdb.lock 에 새 모드 backfill-cancel 과 계약(프로파일 수는 그대로).
        # 2026-12-11: 165 → 166. F98-R(후보) 추가. vm.service 에 새 동작 certificate 와 계약(프로파일 수는 그대로).
        # 2026-12-12: 166 → 167. F88-P(후보) 추가. vmdb.lock 기존 모드 sequence-rewind 에 계약 하나(프로파일 수는 그대로).
        # 2026-12-12: 167 → 168. F96-H(후보) 추가. vmdb.lock 에 새 모드 grant-reconcile 과 계약(프로파일 수는 그대로).
        # 2026-12-21: 168 → 169. F86-H(후보) 추가. vmdb.workload 에 새 모드 slot-fill 과 첫 계약(프로파일 수는 그대로).
        # 2026-12-21: 169 → 170. F86-P(후보) 추가. vmdb.workload slot-fill 의 둘째 계약(dbsvr01, 프로파일 수는 그대로).
        # 2026-12-22: 170 → 171. F94-P(후보) 추가. vm.service 기존 동작 config 에 web01 계약(F94-R 과 같은 줄과 인자, 프로파일 수는 그대로).
        # 2026-12-22: 171 → 172. F80-Q(후보) 추가. vm.service 기존 동작 stop 에 dbsvr01 계약(F80-H 와 같은 동작과 인자, 프로파일 수는 그대로).
        # 2026-12-23: 172 → 173. F39-Q(후보) 추가. vm.service 기존 동작 config 에 websvr01 계약(F39-P 와 같은 꼴의 줄, 주소만 S 업무망, 프로파일 수는 그대로).
        self.assertEqual(len(self.catalog["scenarios"]), 173)
        # 2026-11-19: 시나리오 수는 그대로. 프로파일 36 → 48(civil-petition VM 실행기 12개 신설, v4 T4S. 계약 0개라 시나리오가 아직 쓰지 않는다).
        self.assertEqual(len(self.profiles["profiles"]), 48)
        known = set(self.profiles["profiles"])
        for scenario in self.catalog["scenarios"]:
            self.assertTrue(set(scenario["profiles"]) <= known)
            self.assertIn(scenario["injection_location"], self.locations["catalog_aliases"])

    def test_executor_paths_exist_and_hashes_are_bound_into_plans(self) -> None:
        for profile in self.profiles["profiles"].values():
            self.assertTrue((ROOT / profile["executor"]).is_file())
        plan = compile_plan_module.compile_plan("f07-h-north-south-surge")
        self.assertRegex(plan["profile_instances"][0]["executor_sha256"], r"^[0-9a-f]{64}$")

    def test_all_scenarios_compile_with_trusted_live_plans(self) -> None:
        # 32 live of 60. 2026-07-27 골든 감사로 8종이 빠졌고(F01-G, F02-P, F03-G,
        # F03-H, F05-G, F09-H, F09-P, F11-G) 컨트롤러는 controllers-parked.json으로
        # 옮겼다. 2026-07-28 F03-H가 복귀했다 — 주입 표면을 자백하던 Thread.sleep을
        # 실제 결함(직렬화된 O(n^2) 리포트 렌더러)으로 교체해 G6 누설을 없앴다.
        live_ids = {
            "F01-H", "F01-P", "F01-R", "F04-R", "F05-H", "F05-P", "F05-R",
            "F06-H", "F06-R", "F07-H", "F08-G", "F08-H", "F08-P",
            "F11-R", "F12-H", "F15-G", "F15-T1", "F16-H", "F17-R", "F18-P",
            "F19-P", "F19-S", "F20-R", "F23-R", "F25-H",
            "F03-H", "F06-P",
            # 2026-07-28: 스토리지 포화 3종 + 복합 자원 고갈. 셋을 막고 있던 것은
            # fio 부재·약한 고정 계약·디스크 IO 관측 부재였고 모두 해소됐다.
            # 2026-08-06: F02-H는 인과 부재 실측 확정, F21-P·F21-Q는 레버가
            # slow-not-failed를 못 만들어 병합 재설계 — 셋 다 parked로 이동(0804 #24·27·28).
            "F10-H", "F15-P",
            "F09-H", "F09-P", "F17-P",
            # 2026-07-28: relay 정지의 commerce 정합판. 스위치는 이미 앱에 있었고
            # 막고 있던 것은 commerce PG용 미발행 outbox 관측의 부재였다.
            "F04-H",
            # 2026-07-29: 두 도메인 동시/순차 복합. food arm의 429는 외부 PG mock에서
            # 오는 것이라 F06-P 표면 그대로이고, commerce arm은 부하를 food에 내주므로
            # baseline만으로 측정되도록 테이블 락으로 규모를 맞췄다.
            "F15-H",
            # 2026-07-29: 원장 테이블 READ ONLY. 필요하던 "catch-swallow injector"는
            # 앱에 심을 필요가 없었다 — 삼킴 + 자동 ack = 영구 유실이 이미 코드에 있고,
            # 없던 것은 그것을 발화시킬 쓰기 실패였다.
            "F14-P",
            # 2026-10-08: F10-P, F15-R, F15-T2, F20-Q 폐기(정상 녹화 없음, 사용자 결정)로 이 목록에서 뺐다.
            # 2026-10-08: food payment JSON 명명 규칙 설정 배포(데이터 형식 불일치). 첫 시험 실행을 위해 ready + calibration.
            # 2026-10-08: 같은 날 F30-R 을 lenient 1단 고정 evaluation 으로 바꿨다(수명주기 결정). 라이브 소속과 순서는 그대로다.
            "F30-R",
            # 2026-10-08: food dispatch 배차 한도 설정 배포(설정 오배포). 새 후보, 설계 강도 1단 고정 evaluation.
            "F32-R",
            # 2026-10-08: food dispatches 인덱스 제거(느린 쿼리). 새 후보, 설계 강도 1단 고정 evaluation.
            "F33-R",
            # 2026-10-08: banking Oracle 애플리케이션 계정 잠금(자격 증명 회전 실수). 새 후보, 설계 강도 1단 고정 evaluation.
            "F35-R",
            # 2026-10-08: food restaurants 열 이름 변경 마이그레이션(스키마와 ORM 형식 불일치). 새 후보, 설계 강도 1단 고정 evaluation.
            "F36-R",
            # 2026-10-08: banking api 파드 DNS 정책을 노드 resolver 로 바꾸는 배포(이름 해석 실패). 새 후보, 설계 강도 1단 고정 evaluation.
            "F37-R",
            # 2026-10-08: food MySQL 인스턴스 전체 read_only(운영 세션의 설정 실수로 모든 쓰기 거절). 새 후보, 설계 강도 1단 고정 evaluation.
            "F38-R",
            # 2026-10-08: banking account 의 이체 하류 주소를 다른 내부 호스트로 덮어쓰는 설정 배포(잘못된 호스트로 연결 시간 초과). 새 후보, 설계 강도 1단 고정 evaluation.
            "F39-R",
            # 2026-10-09: commerce pricing 프로모션 행의 할인율 오입력(10%→100.00)과 pricing 재시작으로 모든 checkout 견적 0 원, 은행이 정산 이체 거절. 새 후보, 설계 강도 1단 고정 evaluation.
            "F40-R",
            # 2026-10-09: banking transfer 를 노드에 없는 릴리스 이미지 태그로 롤아웃(maxSurge 0 이라 옛 파드가 먼저 내려가고 새 파드는 ErrImageNeverPull). 새 후보, 설계 강도 1단 고정 evaluation.
            "F17-H",
            # 2026-10-09: food dispatch 가 JSON 숫자를 문자열로 쓰게 하는 직렬화 설정 배포(값 형식 불일치로 order 의 용량 응답 캐스트 실패). 새 후보, 설계 강도 1단 고정 evaluation.
            "F32-H",
            # 2026-10-09: commerce auth_tokens 인덱스 교체 마이그레이션이 동시 재생성을 INVALID 로 남긴 채 옛 인덱스를 지움(토큰 확인 전수 스캔, PostgreSQL 포화). 새 후보, 설계 강도 1단 고정 evaluation.
            "F33-P",
            # 2026-10-09: banking account-service 를 메모리가 새는 릴리스 1.3.0(fault-images/f41-r 패치로 만든 별도 태그)으로 롤아웃(힙이 몇 분마다 차서 OutOfMemoryError, liveness 재시작이 되풀이). 새 후보, 설계 강도 1단 고정 evaluation.
            "F41-R",
            # 2026-10-09: banking transfer-service 를 이체마다 transfers 를 전수 스캔하는 일일 한도 질의가 든 릴리스 2.2.0(fault-images/f42-r)으로 롤아웃(공유 Oracle 2 CPU 포화). 새 후보, 설계 강도 1단 고정 evaluation.
            "F42-R",
            # 2026-10-09: commerce cart-service 를 담기마다 DB 연결을 빌려 돌려주지 않는 릴리스 1.2.0(fault-images/f43-r)으로 롤아웃(cart Hikari 풀 고갈, health 실패, 재시작 반복). 새 후보, 설계 강도 1단 고정 evaluation.
            "F43-R",
            # 2026-10-09: food 워커 tb-w3 호스트 방화벽에 restaurant API(8081) 허용 목록을 넣으며 같은 노드의 order 파드 대역을 빠뜨림(Harness 2024-09-01 재구성, 새 실행기 host.firewall). 새 후보, 설계 강도 1단 고정 evaluation.
            "F44-R",
            # 2026-10-09: banking 워커 tb-w2 호스트 방화벽에 transfer API(8082) 허용 목록을 넣으며 다른 노드 tb-w1 의 commerce 파드 대역(정산 이체 호출자 payment)을 빠뜨림(Central 1 2025-04-09 재구성, host.firewall 에 다른 노드 호출자 계약 추가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F44-P",
            # 2026-10-09: banking api-service 를 이체마다 account 의 활성 계좌 목록 전체(페이지 약 49번)를 뒤에서 다시 읽는 릴리스 1.4.0(fault-images/f47-r)으로 롤아웃(account CPU 한도 포화, 잔액 조회 초 단위, 이체 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F47-R",
            # 2026-10-09: food 인기 메뉴 집계 표를 취소된 인덱스 백필이 치움(MySQL 1146, 인기 메뉴만 500). 새 후보, 설계 강도 1단 고정 evaluation.
            "F48-R",
            # 2026-10-09: food restaurant-service 를 가게 상세 응답의 status 를 문자열에서 {code, label} 객체로 바꾼 릴리스 1.4.0(fault-images/f49-r)으로 롤아웃(restaurant 200, order 해석 실패로 주문 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F49-R",
            # 2026-10-09: food dispatch-service 를 배달 목록에 전체 건수(X-Total-Count)를 더한 릴리스 1.6.0(fault-images/f33-h)으로 롤아웃(목록마다 끝난 배차 약 174만 행 COUNT, MySQL 포화, dispatch 풀 고갈로 주문 503). 새 후보, 설계 강도 1단 고정 evaluation.
            "F33-H",
            # 2026-10-09: food order-service 를 시각 표기를 yyyy-MM-dd HH:mm:ss 로 바꾸고 하류 호출에도 같은 ObjectMapper 를 쓰게 한 릴리스 2.3.0(fault-images/f49-h)으로 롤아웃(dispatch 는 200, order 가 배차 응답의 ISO 시각을 못 읽어 주문 503). 새 후보, 설계 강도 1단 고정 evaluation.
            "F49-H",
            # 2026-10-09: banking 네임스페이스에 사용량(4928Mi)보다 작은 메모리 할당량(ResourceQuota compute-resources, requests.memory 4Gi)을 건 뒤 transfer 일상 재배포의 새 파드가 exceeded quota 로 거절됨(transfer 파드 없음, 이체와 commerce 정산 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F50-R",
            # 2026-10-09: food 주문 이벤트 outbox 표(order_outbox_events)를 취소된 인덱스 백필이 치움(MySQL 1146, 주문 생성이 outbox 기록에서 되돌려져 전량 500). 새 후보, 설계 강도 1단 고정 evaluation.
            "F48-P",
            # 2026-10-09: 운영자의 용량 명령 입력이 잘못되어 banking account-service Deployment 가 replicas 0(kubectl scale), account 파드가 없어 잔액 조회, 계좌 목록, 이체 502(거래 내역, commerce 정산 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F51-R",
            # 2026-10-10: food dispatch-service 를 같은 주문의 중복 배차 확인을 더한 릴리스 1.7.0(fault-images/f43-p)으로 롤아웃(확인이 배차 요청마다 풀 연결을 빌려 중복일 때만 돌려줘 Hikari 풀 10 이 배차 약 10건 만에 고갈, MySQL 은 한가함, 주문 503). 새 후보, 설계 강도 1단 고정 evaluation.
            "F43-P",
            # 2026-10-10: banking transfer-service 를 원 단위 정수 금액 검증을 더한 릴리스 2.3.0(fault-images/f40-h)으로 롤아웃(검증이 값이 아니라 표기 자릿수로 판정해 소수 둘째 자리까지 적힌 commerce 정산 이체를 400 으로 거절, checkout 502, banking 자체 정수 이체는 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F40-H",
            # 2026-10-10: banking 워커 tb-w2 의 이미지 보존 정리가 레지스트리 다이제스트 없는 banking 앱 이미지를 지운 뒤 transfer 일상 재배포의 새 파드가 ErrImageNeverPull(transfer 파드 없음, 이체와 commerce 정산 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F52-R",
            # 2026-10-10: food MySQL fooddelivery.orders 를 운영을 가리킨 로컬 마이그레이션이 지움(MySQL 1146, 주문 생성이 첫 주문 INSERT 에서 전량 500, 배차, 결제 전). 새 후보, 설계 강도 1단 고정 evaluation.
            "F53-R",
            # 2026-10-10: food MySQL fooddelivery.payments 를 운영을 가리킨 로컬 마이그레이션이 지움(MySQL 1146, payment 가 결제 INSERT 에서 500, order 가 배차 뒤 결제 단계에서 전량 502, PG 미호출). 새 후보, 설계 강도 1단 고정 evaluation.
            "F53-P",
            # 2026-10-10: food restaurant-service 를 인기 메뉴를 주문 원장에서 바로 세는 릴리스 1.5.0(fault-images/f42-p)으로 롤아웃(인기 메뉴 요청마다 가게 한 곳의 주문 품목 수만 행 조인 집계, MySQL 포화, restaurant 풀 고갈로 가게 조회와 주문 실패). 새 후보, 설계 강도 1단 고정 evaluation.
            "F42-P",
            # 2026-10-10: banking Oracle BANKING.TRANSFERS 를 운영을 가리킨 로컬 마이그레이션이 지움(같은 스키마 안 이름 바꾸기, 이체 INSERT ORA-04043, 거래 내역 ORA-00942, account, api 502, commerce 정산 502, 잔액 조회 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F35-H",
            # 2026-10-10: food MySQL fooddelivery.dispatches 를 운영을 가리킨 로컬 마이그레이션이 지움(MySQL 1146, dispatch 의 배달원 용량 확인 500, order 가 주문 저장 전에 전량 503, 주문 행, 배차, 결제 없음). 새 후보, 설계 강도 1단 고정 evaluation.
            "F32-P",
            # 2026-10-10: banking Oracle 애플리케이션 계정 BANKING 에 호출당 논리 읽기 한도(30000) 프로필을 붙임(거래 내역 건수 질의가 ORA-02395 로 끊겨 api 502, 이체와 commerce 정산 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F54-R",
            # 2026-10-10: food payment-service 를 결제 응답의 id 를 숫자에서 외부 결제 키 문자열로 바꾼 릴리스 1.3.0(fault-images/f49-p)으로 롤아웃(payment 200, order 해석 실패로 주문 502 롤백, 승인 결제만 남음). 새 후보, 설계 강도 1단 고정 evaluation.
            "F49-P",
            # 2026-10-10: food dispatch-service 를 배달 API 에 요청 IP 기준 클라이언트별 요청 한도를 더한 릴리스 1.8.0(fault-images/f55-r)으로 롤아웃(호출자가 order 파드와 노드 주소 하나씩뿐이라 한도가 사실상 모든 요청에 걸려 429, order 가 503 으로 주문 거절, dispatch 는 Ready). 새 후보, 설계 강도 1단 고정 evaluation.
            "F55-R",
            # 2026-10-10: banking 운영자의 해지 계좌 정리가 잘못된 id 목록을 받아 Oracle BANKING.ACCOUNTS 에서 commerce 정산 계좌 두 행(commerce-settlement, commerce-merchant)을 지움(정산 이체마다 transfer 400 'Account not found: commerce-merchant', payment 502, checkout 502, banking 자신의 거래 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F56-R",
            # 2026-10-10: banking account-service 를 잔액 조회에 마지막 이체 시각 헤더를 더한 릴리스 1.4.0(fault-images/f51-h)으로 롤아웃(새 조회가 트랜잭션 밖에서 빌린 Hikari 연결을 돌려주지 않아 잔액 조회 약 10건 만에 풀 active=10 으로 굳고 readiness 이탈, 잔액 조회, 계좌 목록, 이체 500, 502, 거래 내역과 commerce 정산 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F51-H",
            # 2026-10-10: banking Oracle BANKING.TRANSFERS 를 옮긴 표 이전이 identity 생성기 상태를 옮기지 않아 생성기가 표보다 40만 키 뒤에서 다시 시작(db.ddl Oracle identity 되감기, 새 이체 INSERT 가 기본 키 ORA-00001 로 실패, account, api 502, commerce 정산 502, 거래 내역과 잔액 조회 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F57-R",
            # 2026-10-10: commerce PostgreSQL product_schema.products 를 운영을 가리킨 로컬 마이그레이션이 지움(db.ddl PostgreSQL 표 지우기, 기록되지 않는 세션이 public 으로 옮기고 옮긴 표와 인덱스의 통계 카운터를 0 으로, 상품 조회 42P01, 둘러보기 500, checkout 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F23-P",
            # 2026-10-10: food order-service 를 최소 주문 금액 검사를 더한 릴리스 2.5.0(fault-images/f58-r)으로 롤아웃(새 검사가 주문마다 읽는 정책값 order.policy.minimum-amount 가 릴리스의 개발 프로필 파일에만 있고 운영 설정에 없어 IllegalStateException, 주문 생성 전량 500, 하류 호출 없음, order Ready). 새 후보, 설계 강도 1단 고정 evaluation.
            "F58-R",
            # 2026-10-10: food 알림 쪽 보관소 백필 Job(notify-delivery-backfill, 워커 12)이 dispatch 배달 목록을 offset 페이지로 끝까지 읽어 깊은 페이지마다 MySQL 이 앞선 끝난 배달을 모두 읽음(k8s.job, dispatch Hikari 고갈과 MySQL 포화, 용량 확인 500, 주문 503, 롤아웃·설정·인덱스 변경 없음). 새 후보, 설계 강도 1단 고정 evaluation.
            "F59-R",
            # 2026-10-10: banking 원장 쪽 계좌 명세서 백필 Job(ledger-statement-backfill, 워커 48)이 계좌마다 transfer 이체 내역을 페이지 500 으로 끝까지 읽어 호출마다 Oracle 이 transfers 전수 스캔(k8s.job, transfer Hikari 고갈, 이체 500, api 502, commerce 정산 실패, 롤아웃·설정·인덱스 변경 없음). 새 후보, 설계 강도 1단 고정 evaluation.
            "F59-P",
            # 2026-10-10: food restaurant-service 를 지역 영업 일시 중지를 더한 릴리스 1.6.0(fault-images/f36-h)으로 롤아웃(가게 상세가 요청마다 읽는 정책값 restaurant.policy.paused-regions 가 릴리스의 개발 프로필 파일에만 있고 운영 설정에 없어 IllegalStateException, 가게 상세 전량 500, order 주문 502, restaurant Ready). 새 후보, 설계 강도 1단 고정 evaluation.
            "F36-H",
            # 2026-10-10: banking account-service 를 관리 끝점을 정리한 릴리스 1.5.0(fault-images/f41-h)으로 롤아웃(헬스 하위 그룹을 꺼 매니페스트 liveness /actuator/health/liveness 가 404, 멀쩡한 컨테이너가 재시작을 되풀이해 잔액 조회 nginx 502, 이체 api 502)
            "F41-H",
            # 2026-10-10: food MySQL fooddelivery.dispatch_events 에 외래 키를 ALGORITHM, LOCK 없이 더하는 정합성 보강 마이그레이션(MySQL 이 표를 복사하며 dispatch_events 와 부모 dispatches 쓰기가 메타데이터 잠금 대기, dispatch 풀 고갈과 재시작, 주문 503, 복사가 끝나면 스스로 회복). 새 후보, 설계 강도 1단 고정 evaluation.
            "F60-R",
            # 2026-10-11: commerce PostgreSQL 을 새 인스턴스로 옮긴 이전이 inventory_schema.inventory_movements 의 id 시퀀스 상태를 옮기지 않아 시퀀스가 표보다 10만 키 뒤에서 다시 시작(db.ddl PostgreSQL 시퀀스 되감기: 옛 쪽 읽기 전용 기본값과 앱 세션 끊기로 약 6초 쓰기 25006, 잠금 아래 키 구간 확인 뒤 setval, 읽기 전용 해제와 다시 끊기, 표 통계는 그대로, 재고 예약 INSERT 가 기본 키 23505 로 실패, product 500, checkout 502, 둘러보기와 재고 조회 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F57-P",
            # 2026-10-11: banking api-service 를 처리 마감 시간을 더한 릴리스 1.5.0(fault-images/f63-r)으로 롤아웃(요청마다 Executors.newFixedThreadPool(1) 을 만들고 닫지 않아 멈춘 스레드가 쌓여 컨테이너 메모리 한도에서 OOM 재시작 반복, 이체와 거래 내역 502).
            "F63-R",
            # 2026-10-11: commerce api-gateway 설정 롤아웃이 order 라우트 서킷브레이커에 checkout 정상 지연보다 낮은 느린 호출 임계(30ms)를 켜 멀쩡한 order 앞에서 서킷이 계속 열림. 새 후보, 설계 강도 1단 고정 evaluation.
            "F64-R",
            # 2026-10-11: banking transfer 일상 롤아웃이 낡은 DB 연결 서비스 이름(DB_SERVICE=XEPDB1)을 다시 넣어 새 파드가 ORA-12514 로 Oracle 에 붙지 못하고 maxSurge 0 이라 transfer 가 빔(이체·거래 내역·commerce 정산 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F65-R",
            # 2026-10-11: commerce 회원 표에 열을 더하는 마이그레이션이 같은 표를 읽는 느린 내보내기 질의 뒤에서 ACCESS EXCLUSIVE 를 기다려 그 뒤의 회원 표 질의가 모두 줄을 섬(토큰 확인이 user 풀을 채워 인가된 쓰기 500). 새 후보, 설계 강도 1단 고정 evaluation.
            "F66-R",
            # 2026-10-11: banking api 설정 롤아웃이 거래 내역 서킷브레이커(transferClient)에 거래 내역 정상 지연(약 240~250ms)보다 낮은 느린 호출 임계(100ms)를 켜 멀쩡한 transfer 앞에서 서킷이 계속 열림. 새 후보, 설계 강도 1단 고정 evaluation.
            "F64-P",
            # 2026-10-11: commerce 재고 이벤트 outbox 표에 열을 더하는 마이그레이션이 같은 표를 읽는 느린 이벤트 내보내기 뒤에서 ACCESS EXCLUSIVE 를 기다려 그 뒤의 outbox INSERT 가 모두 줄을 섬(재고 예약이 재고 행 잠금과 연결을 쥔 채 멈춰 inventory 풀 고갈, 상품 조회와 checkout 실패). 새 후보, 설계 강도 1단 고정 evaluation.
            "F66-P",
            # 2026-10-11: food 배차 표에 열을 더하는 마이그레이션(ALGORITHM=INSTANT)이 같은 표의 느린 내보내기 뒤에서 메타데이터 잠금을 기다려 그 뒤의 배차 표 질의가 모두 줄을 섬(dispatch 풀 고갈과 재시작, 모든 새 주문 503). 새 후보, 설계 강도 1단 고정 evaluation.
            "F60-H",
            # 2026-10-11: food MySQL 애플리케이션 계정 fooddelivery 에 시간당 쓰기 한도(MAX_UPDATES_PER_HOUR 500)를 걸음(연결이 바뀌는 대로 공유 카운터가 다 쓰여 주문 저장이 1226 으로 500, 읽기와 파드는 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F54-P",
            # 2026-10-11: food 재배차 정정 작업이 주문 id 목록 없이 기간 조건(최근 4시간)만으로 실행되어 fooddelivery.dispatches 의 끝난 배차 수천 행을 배정 중으로 되돌려 배달원 용량(2000)이 가득 차고 모든 새 주문이 503(dispatch, order, MySQL 은 Ready, 설정 그대로). 새 후보, 설계 강도 1단 고정 evaluation.
            "F51-P",
            # 2026-10-11: banking account-service 를 이체 접수 응답을 정비한 릴리스 1.6.0(fault-images/f39-h)으로 롤아웃(POST /api/accounts/transfer 응답의 status 가 {code, label} 객체가 되어 account 와 transfer 는 이체를 실행하고 200 인데 api 가 공용 TransferResponse 로 읽지 못해 api 를 거치는 이체 전량 502, 잔액 조회와 commerce 정산 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F39-H",
            # 2026-10-11: food dispatch-service 를 배달 조회 처리 마감 시간을 더한 릴리스 1.9.0(fault-images/f63-p)으로 롤아웃(배달 목록, 상세 조회마다 스레드 하나짜리 풀을 만들고 닫지 않아 요청마다 멈춘 비데몬 스레드가 남고, dispatch 컨테이너가 메모리 한도 1Gi 에서 커널 OOM 으로 죽고 다시 뜨기를 되풀이하며, 그 구간마다 order 의 배달원 용량 확인이 연결 거부로 끝나 주문 503. order, restaurant, MySQL 은 그대로). 새 후보, 설계 강도 1단 고정 evaluation.
            "F63-P",
            # 2026-10-11: 운영자가 공간을 되찾으려고 commerce 의 가장 큰 두 표 payment_logs, shipment_events 에 VACUUM (FULL) 을 트래픽 중에 나란히 돌려 다시 쓰는 내내 ACCESS EXCLUSIVE 를 쥠(결제마다 쓰는 payment_logs INSERT 가 기다려 payment 풀이 차고 order 결제 호출이 시간 초과 끝에 서킷 502, checkout 실패. 상품 둘러보기와 payments 표는 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F67-R",
            # 2026-10-11: banking api-service 를 1회 이체 한도 확인을 더한 릴리스 1.6.0(fault-images/f37-h)으로 롤아웃(한도값을 이체마다 Environment.getRequiredProperty 로 읽는데 값이 개발 프로필 파일에만 있어 운영에서 Required key 예외, api 가 Ready 인 채 모든 이체 접수 500, 거래 내역과 잔액 조회 정상).
            "F37-H",
            # 2026-10-11: food 결제 표에 열을 더하는 마이그레이션(ALGORITHM=INSTANT)이 같은 표의 느린 내보내기 뒤에서 메타데이터 잠금을 기다려 그 뒤의 결제 표 질의가 모두 줄을 섬(payment 풀 고갈과 재시작, 모든 새 주문이 결제 단계에서 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F53-H",
            # 2026-10-11: commerce 주문 품목 표에 열을 더하는 마이그레이션이 같은 표의 느린 매출 내보내기 뒤에서 ACCESS EXCLUSIVE 를 기다려 그 뒤의 order_items 문장이 모두 줄을 섬(checkout 마다 품목 INSERT 가 결제 전에 order 연결을 쥔 채 멈춰 order 풀 고갈과 재시작, checkout 5xx). 새 후보, 설계 강도 1단 고정 evaluation.
            "F67-H",
            # 2026-10-11: food 배차 이벤트 outbox 표(dispatch_outbox_events)를 취소된 인덱스 백필이 치움(MySQL 1146, dispatch 가 outbox 기록 실패를 'non-critical' 로 잡지만 배차 트랜잭션이 rollback-only 라 커밋에서 되돌려져 500, 모든 새 주문 503). 새 후보, 설계 강도 1단 고정 evaluation.
            "F60-P",
            # 2026-10-11: 운영을 가리킨 로컬 마이그레이션이 banking Oracle 계좌 표(ACCOUNTS)를 지움(ORA-00942, 잔액 조회와 계좌 목록 500, 고객 이체는 account 계좌 확인에서 500 → api 502, commerce 정산은 transfer 계좌 잠금에서 500 → checkout 502, 거래 내역은 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F35-P",
            # 2026-10-11: commerce notification-service 를 주문 이벤트 수신자 이메일을 회원 목록에서 찾는 릴리스 1.3.0(fault-images/f16-p)으로 롤아웃(목록에 없는 이름마다 뒤에서 user-service 회원 목록 전체를 페이지 상한 100번까지 다시 읽어 user 가 CPU 한도와 풀 대기에 묻히고, 게이트웨이의 쓰기 토큰 확인이 늦어지다 500·401 로 실패, 읽기 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F16-P",
            # 2026-10-12: banking transfer-service 를 '출금 계좌당 초당 2건' 이상 거래 방지 한도를 더한 릴리스 2.4.0(fault-images/f68-r)으로 롤아웃(한도를 이름 하나의 resilience4j @RateLimiter 로 걸어 모든 계좌의 이체와 commerce 정산이 초당 2건 한 몫을 나눠 쓰고, 넘친 요청은 처리되지 않은 RequestNotPermitted 로 500 → banking 이체 502, commerce checkout 502, 합친 부하에 비례). 새 후보, 설계 강도 1단 고정 evaluation.
            "F68-R",
            # 2026-10-12: food 결제 감사 자료 내보내기 Job(payment-audit-export, mysql:8.0)이 mysqldump 기본값(--lock-tables)으로 payments, settlement_summary 를 떠 덤프 내내 표 읽기 잠금을 쥠(k8s.job 내보내기 계약, 결제 INSERT 가 메타데이터 잠금을 기다려 payment 풀 고갈과 재시작, 모든 새 주문이 결제 단계에서 502, 스키마·설정·롤아웃 변경 없음). 새 후보, 설계 강도 1단 고정 evaluation.
            "F69-R",
            # 2026-10-12: food 메뉴 표에 열을 더하는 마이그레이션(ALGORITHM=INSTANT)이 메뉴를 주문 품목과 이어 읽는 느린 판매 실적 내보내기 뒤에서 메타데이터 잠금을 기다려 그 뒤의 메뉴 읽기가 모두 줄을 섬(restaurant 풀 고갈과 재시작, 메뉴 보기와 주문 불가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F36-P",
            # 2026-10-12: commerce user 일상 롤아웃이 회전 전 DB 계정 이름(DB_USER=commerce_app)을 Secret 참조 대신 다시 넣어 새 파드가 PostgreSQL 인증에 실패해 기동 중 죽고 maxSurge 0 이라 user 가 빔(게이트웨이 토큰 확인이 연결 거부로 실패해 쓰기 500). 새 후보, 설계 강도 1단 고정 evaluation.
            "F65-P",
            # 2026-10-12: banking 정산 대사 시스템이 거래 내역 API 에서 30일치 완료 이체를 page 없이 받아 가자 transfer 가 약 210만 행을 512MiB 힙에 올려 GC 와 OutOfMemoryError 로 멈추고 liveness 재시작을 되풀이함(load.north_south 새 부하 스크립트 statement-export.js, 배포·설정·DB 변경 없음 → banking 이체 502, commerce checkout 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F70-R",
            # 2026-10-12: commerce PostgreSQL 애플리케이션 역할 commerce 의 비밀번호 유효 기한(VALID UNTIL)이 갱신 없이 지나 새 로그인만 거절되고, 여덟 서비스의 Hikari 풀이 수명(10분, 30분)대로 비어 readiness 이탈과 재시작 반복(db.account PostgreSQL 비밀번호 기한 모드 → 쓰기 500, 상품 조회 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F71-R",
            # 2026-10-12: banking 워커 tb-w2 호스트 방화벽에 Oracle 리스너(1521) 허용 목록을 넣으며 같은 노드의 banking 앱 파드(account, transfer, ledger)를 빠뜨려 Hikari 풀이 수명대로 비고 readiness 이탈(Harness 2024-09-01 재구성, host.firewall 에 Oracle 리스너 계약 추가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F72-R",
            # 2026-10-12: food 배달원 정산 시스템이 배달 목록 API 에서 배달 완료 내역을 page 없이 받아 가자 dispatch 가 약 174만 행을 기본 256MiB 힙에 올려 연속 GC 로 멈추고 liveness 재시작을 되풀이함(load.north_south 새 부하 스크립트 rider-settlement-export.js, 배포·설정·DB 변경 없음 → order 용량 확인 실패로 새 주문 503). 새 후보, 설계 강도 1단 고정 evaluation.
            "F70-P",
            # 2026-10-12: commerce 상품 표에 브랜드 열을 더하는 마이그레이션이 주문 품목에 상품을 붙여 읽는 느린 카테고리 매출 내보내기 뒤에서 ACCESS EXCLUSIVE 를 기다려 그 뒤의 products 문장이 모두 줄을 섬(product 풀 고갈과 재시작, 상품 둘러보기와 checkout 5xx). 새 후보, 설계 강도 1단 고정 evaluation.
            "F73-R",
            # 2026-10-12: banking 가맹점 입금 알림 제휴 연동이 거래 내역 API 확인 주기를 계좌당 1초로 줄이자 page=0&size=1 확인마다 transfer 가 표 전체를 세는 Page 건수 질의를 돌려 Oracle CPU 를 포화하고 transfer 풀이 묶임(load.north_south 새 부하 스크립트 settlement-arrival-poll.js, 배포·설정·DB 변경 없음 → banking 이체와 commerce checkout 간헐적 5xx). 새 후보, 설계 강도 1단 고정 evaluation.
            "F74-R",
            # 2026-10-12: food dispatch-service 만 배달원 용량 API 를 /api/deliveries/capacity 에서 /api/couriers/capacity 로 옮긴 릴리스 1.10.0(fault-images/f75-r)으로 롤아웃되고 짝 order 2.6.0 은 나가지 않아, 바뀌지 않은 order 의 용량 확인이 /api/deliveries/{id} 에 걸려 400 → 모든 새 주문 503(Stitch 2023-03-13 재구성, 기존 k8s.image release 모드에 계약 추가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F75-R",
            # 2026-10-12: commerce product-service 를 액상 상품 니코틴 함량(mg)을 응답에 더한 릴리스 1.4.0(fault-images/f76-r)으로 롤아웃, 설명에서 함량을 일치 확인 없이 읽어 함량 표기 없는 액상 상품이 든 상품 목록이 500
            "F76-R",
            # 2026-10-12: food restaurant-service 를 메뉴에 카테고리별 예상 조리 시간을 더한 릴리스 1.7.0(fault-images/f76-p)으로 롤아웃, 출시 카테고리 셋뿐인 표를 확인 없이 읽어 카테고리 4~8 가게의 메뉴가 500
            "F76-P",
            # 2026-10-12: transfer 매니페스트를 복사해 이름을 그대로 둔 원장 워커 매니페스트 적용이 살아 있는 transfer Deployment 를 원장 이미지(core-banking-ledger:latest)로 바꿔, 원장 앱이 transfer 프로브(8082)에 답하지 못하고 재시작을 되풀이해 banking 이체와 commerce checkout 이 502
            "F77-R",
            # 2026-10-12: commerce PostgreSQL 운영자가 pg_hba 의 모든 주소 네트워크 규칙을 노드 주소와 관리망만 받도록 좁히고 다시 읽혀, 같은 노드 자기 파드 주소로 붙는 여덟 서비스의 새 로그인이 'no pg_hba.conf entry for host' 로 거절되고 Hikari 풀이 수명(10분, 30분)대로 비어 readiness 이탈과 재시작 반복, 쓰기 500·상품 조회 502(Harness 2024-09-01 재구성, 기존 db.account 실행기에 PostgreSQL 접근 규칙 좁히기 모드 추가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F71-H",
            # 2026-10-12: food payment-service 를 외부 PG 결제 주소를 기본 주소와 결제 경로를 구분자 없이 이어 만드는 릴리스 1.4.0(fault-images/f79-r)으로 롤아웃, 운영 PG_API_URL 이 '/' 로 끝나지 않아 결제 요청을 만들기 전에 'Bad authority' 로 모든 결제 502, 주문 전량 502
            "F79-R",
            # 2026-10-16: banking 워커 tb-w2 의 Oracle 데이터 파일 일상 백업(systemd 유닛 oradata-backup, tar | zstd -12 --long=31)이 2 GiB 장거리 창으로 노드 남은 메모리를 거의 다 써 kubelet 이 Oracle 을 축출하거나 커널이 banking 자바 컨테이너를 OOM 으로 죽임(배포·설정 변경 없음 → banking 이체 502, commerce checkout 502, GitHub 2026-09-20 재구성, 새 실행기 host.job). 새 후보, 설계 강도 1단 고정 evaluation.
            "F80-R",
            # 2026-10-30: commerce inventory-service 를 재고 재조정 배치가 재고 행 16개를 공유 잠금(FOR SHARE)으로 쥔 채 상품마다 45일 이동 이력을 합산하는 릴리스 1.3.0(fault-images/f69-p)으로 롤아웃, 배치마다 약 45초 동안 재고 예약이 기다려 checkout 이 약 105초마다 5xx(KnowBe4 2025-10-13 재구성, 기존 k8s.image release 모드에 계약 추가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F69-P",
            # 2026-11-25: 민원 포털(civil-petition) 라우터 rt-core01 에서 운영자가 DB 포트(192.168.126.11:5432) 허용 목록 표를 넣으며 WAS 망을 빠뜨려, WAS 두 대의 DB 연결이 TCP 재설정으로 끊기고 포털 거의 모든 요청 503, 500(Harness 2024-09-01 재구성, router.config 첫 계약과 reset 판정). 새 후보, 설계 강도 1단 고정 evaluation.
            "F72-P",
            # 2026-11-25: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 root 의 python3 작업 프로세스 열둘(각 512 MiB)이 메모리를 다 써 커널 OOM 이 공유 버퍼를 RSS 로 세는 PostgreSQL 을 죽이고 systemd 가 유닛을 멈춰 포털 503, 500(Wikimedia 2017-07-28 재구성, vmhost.stress 새 모드 memprocs 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F80-P",
            # 2026-11-27: 민원 포털(civil-petition) 라우터 rt-core01 의 DB 쪽 포트 ens21 링크가 끊겨(변경 아님) DB 망이 라우터에서 빠지고 WAS 두 대의 DB 연결이 대답 없이 버려져 3초 시간 초과, 포털 거의 모든 요청 503, 500, db01 은 관제에서 함께 사라짐(Magic Pages 2026-10-20 재구성, vmlink.state 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F72-H",
            # 2026-11-27: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 sudo -u postgres psql 로 접수번호 유일 제약을 지워 조회마다 민원 표 전체를 읽고 바쁜 시간에 DB CPU 100%, 두 WAS 풀 고갈로 포털 503, 500(Chargebee 2018-03-02 재구성, vmdb.lock 새 모드 drop-index 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F81-R",
            # 2026-11-27: 민원 포털(civil-petition) 라우터 rt-core01 에서 운영자가 WAS 쪽 포트 ens20 에 송신 속도 제한(tbf)을 단위를 잘못 적어 너무 낮게 걸어 바쁜 시간에 큐가 넘치고 DB 응답과 요청이 늦어져 포털 요청이 3초 넘게 걸리거나 503, 500(Google Compute Engine 2015-03-07 재구성, router.qdisc 새 모드 operator-rate 와 첫 계약).
            "F82-R",
            # 2026-11-28: 민원 포털(civil-petition) DB 서버 db01 에서 일회성 데이터 작업이 메모리를 거의 다 쥐고 파일 캐시를 조금만 남겨 서버가 디스크 다시 읽기에 묶여 먹통(OOM 없음), 포털 503, 500, 66 하이퍼바이저 리셋으로 되살림(Wikimedia 2014-06-19 재구성, vmhost.job 새 모드 memload 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F83-R",
            # 2026-11-30: 민원 포털(civil-petition) DB 서버 db01 에서 운영자가 점검 중 sudo systemctl stop postgresql@16-main 으로 포털이 쓰는 PostgreSQL 서비스를 멈춰 5432 즉시 거부, 포털 거의 모든 요청 503, 500, 약 10분 뒤 운영자가 다시 켬(GitLab.com 2024-09-03 재구성, vm.service 기존 stop 동작에 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F80-H",
            # 2026-11-30: SMS 전용 민원 포털에서 운영자가 WAS 두 대에 앱 DB 데이터소스 설정의 낡은 판(포트 5432 → 5433, 풀 시작 값 0)을 차례로 다시 내보내고 tomcat10 을 재시작해 요청마다 DB 연결 거부로 포털 503, 500, 약 10분 뒤 백업을 되돌림(E2B 2026-06-25 재구성, vm.service 새 동작 rollout 과 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F84-R",
            # 2026-11-30: 민원 포털(civil-petition) DB 서버 db01 의 PostgreSQL 데이터 파일 시스템 /pgdata 가 백업 디렉터리에 남은 클러스터 사본으로 가득 차 PostgreSQL 이 새 쪽을 받지 못해 신청과 처리가 공간 부족으로 503, 검사점마다 PANIC 과 재시작, 약 3분 앞서 라우터 conntrack 상한을 늘린 무해한 운영자 변경이 미끼(GitLab.com 2026-11-04 재구성, vmhost.stress 새 모드 diskfull, router.config 미끼 계약, 다른 VM 동반 수단). 새 후보, 설계 강도 1단 고정 evaluation.
            "F85-R",
            # 2026-12-08: 민원 포털(civil-petition) DB 서버 db01 에서 감사 자료 내보내기 작업이 민원 표 다섯에 SHARE 잠금을 잡은 채 xz 로 약 15분 내보내 신청과 처리가 풀 연결을 쥔 채 기다리고 두 WAS 풀이 차 포털 503, 500(KnowBe4 2025-10-13 재구성, vmdb.lock 새 모드 export 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F86-R",
            # 2026-12-08: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 PostgreSQL 접속 허용 규칙(pg_hba.conf)의 앱 계정 줄을 업무망 전체에서 wassvr01 한 대 주소로 좁히고 재시작해 wassvr02 의 연결만 거부, 포털 요청 절반쯤 503, 500(Harness 2024-09-01 재구성, vm.service 기존 config 동작에 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F87-R",
            # 2026-12-08: 민원 포털(civil-petition) 웹 서버 web01 에서 운영자가 Apache 의 /petition/ 프록시 대상을 WAS 두 대 균형기에서 서버 없는 주소 192.168.125.10:8080 으로 바꾸고 재시작해 포털 요청이 모두 web01 의 503(GitHub 2026-03-05 재구성, vm.service 기존 config 동작에 web01 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F39-P",
            # 2026-12-08: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 처리 이력 표 재적재를 마무리하며 낡은 덤프의 시퀀스 맞춤 줄(sudo -u postgres psql, SELECT pg_catalog.setval)을 실행해 petition_history 키 생성기가 가장 최근 키보다 약 10만 뒤로 가고, 민원 신청과 담당자 처리가 모두 기본 키 위반으로 503(RevenueCat 2022-11-23 재구성, vmdb.lock 새 모드 sequence-rewind 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F88-R",
            # 2026-12-08: 민원 포털(civil-petition) DB 서버 db01 에서 운영자가 DB 자격 증명 회전의 옛 계정 퇴역 단계를 포털이 옮기기 전에 실행(sudo -u postgres psql, ALTER ROLE petition_app NOLOGIN 과 그 계정 세션 pg_terminate_backend)해 두 WAS 풀이 다시 여는 연결마다 'not permitted to log in' 으로 거절되어 포털 거의 모든 요청 503, 500(Harness 2026-01-08 재구성, vmdb.lock 새 모드 login-disable 과 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F89-R",
            # 2026-12-08: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 다음 릴리스의 스키마 단계를 WAR 보다 먼저 적용(sudo -u postgres psql, ALTER TABLE petition RENAME COLUMN category TO petition_type)해 지금 도는 WAR 의 접수번호 조회와 민원 신청이 없는 열로 503(Onfido 2024-10-18 재구성, vmdb.lock 새 모드 column-rename 과 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F90-R",
            # 2026-12-08: 민원 포털(civil-petition) DB 서버 db01 에서 운영자의 SQL 세션이 인스턴스 설정 default_transaction_read_only 를 on 으로 써 넣고 다시 읽혀(sudo -u postgres psql, ALTER SYSTEM SET 과 SELECT pg_reload_conf()) 모든 세션이 읽기 전용이 되어 민원 신청과 담당자 처리만 몇 ms 안에 503(Vapi 2025-01-21 재구성, F38-R 의 PostgreSQL 판, vmdb.lock 새 모드 read-only-default 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F38-P",
            # 2026-12-09: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 통계 자료 내보내기가 민원 표를 읽는(ACCESS SHARE) 동안 운영자가 같은 표에 열을 더하는 마이그레이션(sudo systemd-run ... psql, ALTER TABLE petition ADD COLUMN reply_channel)을 lock_timeout 없이 띄워 ALTER 가 기다리고 민원 표 문장이 모두 그 뒤에 줄을 서 두 풀이 차고 포털 5xx(Honeycomb 2024-08-06 재구성, F66-R 의 VM 판, vmdb.lock 새 모드 migration-queue 와 첫 계약)
            "F92-R",
            # 2026-12-09: 민원 포털(civil-petition)에서 운영자가 두 WAS 의 Tomcat 전역 web.xml 에 클라이언트 주소 기준 요청 한도 필터(RateLimitFilter, 1분 100회, 503)를 차례로 켜 WAS 로 오는 요청이 모두 web01 주소 하나라 포털 요청 대부분이 503(PostHog 2025-10-24 재구성, F55-R 의 VM 설정 배포 판, vm.service 새 동작 rollout-add 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F55-P",
            # 2026-12-09: SMS 전용 민원 포털(civil-petition-sms) 웹 서버 websvr01 에서 운영자가 Apache 균형기 줄에 failonstatus=404 forcerecovery=Off 를 넣어 앱의 정상 404 마다 WAS 가 30초씩 빠지고 둘 다 빠진 동안 웹 서버가 포털 요청에 바로 503(Spreedly 2022-03-28 재구성, F64-R 의 VM 웹 서버 판, vm.service 기존 동작 config 에 websvr01 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F94-R",
            # 2026-12-09: 민원 포털(civil-petition) 라우터 rt-core01 에서 운영자가 점검 작업 중 WAS 쪽 인터페이스 ens20 을 관리상 내려(sudo ip link set dev ens20 down) WAS 망 경로가 사라지고 web01 Apache 균형기가 두 WAS 에 닿지 못해 포털 요청 대부분이 5xx, 두 WAS 는 관제에서도 사라짐(Meta 2021-10-04 재구성, router.config 에 선택 키 links 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F95-R",
            # 2026-12-10: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 다른 DB 에 돌리려던 마이그레이션의 첫 단계로 부서 표를 외래 키와 함께 지워(DROP TABLE department CASCADE) 부서 이름을 붙이는 접수번호 조회와 부서별 통계가 503(Resend 2024-02-21 재구성, F35-H 의 VM 판, vmdb.lock 새 모드 table-drop 과 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F96-R",
            # 2026-12-10: 민원 포털(civil-petition) DB 서버 db01 에서 운영자가 처리 이력 표에 색인을 더하는 온라인 백필을 손으로 시작했다가 취소하며 정리 단계에서 그림자 표 대신 살아 있는 표를 보류 이름으로 옮겨(sudo -u postgres psql, ALTER TABLE petition_history RENAME TO _petition_history_old) 민원 신청과 담당자 처리가 없는 relation 으로 503(GitHub 2026-07-24 재구성, F48-P 의 VM 판, vmdb.lock 새 모드 backfill-cancel 과 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F97-R",
            # 2026-12-11: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 PostgreSQL TLS 인증서를 새 쌍으로 손으로 바꾸며 개인 키를 root 만 읽게 두고 재시작해 PostgreSQL 이 다시 뜨지 못하고 두 WAS 연결이 모두 거부, 포털 503, 500(Open Build Service 2023-02-23 재구성, vm.service 새 동작 certificate 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F98-R",
            # 2026-12-12: 민원 포털(civil-petition) DB 서버 db01 에서 운영자가 민원 표 재적재를 마무리하며 낡은 덤프의 시퀀스 맞춤 줄(sudo -u postgres psql, SELECT pg_catalog.setval('public.petition_petition_id_seq', <가장 최근 키 - 100000>, true))을 실행해 민원 신청만 petition_pkey 위반으로 503(RevenueCat 2022-11-23 재구성, F88-R 의 T 판, vmdb.lock 기존 모드 sequence-rewind 의 둘째 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F88-P",
            # 2026-12-12: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 앱 계정 표 권한을 선언된 정의대로 정합화하는데 정의에 부서 표가 빠져(sudo -u postgres psql, REVOKE ALL ON ALL TABLES IN SCHEMA public FROM petition_app; GRANT SELECT, INSERT, UPDATE, DELETE ON <표 아홉> TO petition_app) 접수번호 조회, 부서별 통계, 민원 신청이 'permission denied for table department' 로 503(Inngest 2026-07-16 재구성, F96-R 과 같은 증상 다른 원인, vmdb.lock 새 모드 grant-reconcile 과 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F96-H",
            # 2026-12-21: 민원 포털(civil-petition) DB 서버 db01 에서 이관 자료 중복 대조 작업(유닛 legacy-import-match)이 작업자 200 으로 PostgreSQL 연결 자리를 다 써 두 WAS 풀이 새 연결을 열지 못하고 포털 요청의 큰 몫이 5xx(트랜잭션 밖 경로는 503)(GitHub 2026-10-06 재구성, vmdb.workload 새 모드 slot-fill)
            "F86-H",
            # 2026-12-21: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 F86-H 와 같은 이관 자료 중복 대조 작업(유닛 legacy-import-match)이 작업자 200 으로 PostgreSQL 연결 자리를 다 써 두 WAS 풀이 새 연결을 열지 못하고 포털 요청의 큰 몫이 5xx(트랜잭션 밖 경로는 503)(GitHub 2026-10-06 재구성, F86-H 의 S 판, vmdb.workload slot-fill 둘째 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F86-P",
            # 2026-12-22: 민원 포털(civil-petition) 웹 서버 web01 에서 운영자가 Apache /petition/ 균형기 줄의 timeout=30 자리에 failonstatus=404 forcerecovery=Off 를 넣어 앱의 정상 404 마다 WAS 가 30초씩 빠지고 두 WAS 가 함께 빠진 동안 포털 요청이 바로 503(Spreedly 2022-03-28 재구성, F94-R 의 T 판, vm.service 기존 동작 config 에 web01 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F94-P",
            # 2026-12-22: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 점검 중 다른 작업 유닛을 멈추려다 sudo systemctl stop postgresql@16-main 을 쳐 포털이 쓰는 PostgreSQL 을 멈추고 두 WAS 가 연결 거부로 5xx(GitLab.com 2024-09-03 재구성, F80-H 의 S 판, vm.service 기존 동작 stop 에 dbsvr01 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F80-Q",
            # 2026-12-23: SMS 전용 민원 포털(civil-petition-sms) 웹 서버 websvr01 에서 운영자가 Apache /petition/ 프록시 대상을 두 WAS 균형기에서 업무망의 서버 없는 주소 192.168.131.10:8080 으로 바꿔 재시작해 포털 요청이 모두 websvr01 의 503(GitHub 2026-03-05 재구성, F39-P 의 S 판, vm.service 기존 동작 config 에 websvr01 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F39-Q",
        }
        for scenario in self.catalog["scenarios"]:
            plan = compile_plan_module.compile_plan(scenario["slug"])
            self.assertEqual(plan["scenario"]["id"], scenario["id"])
            self.assertFalse(plan["side_effects"])
            self.assertEqual(
                plan["live_allowed"],
                scenario["id"] in live_ids,
            )
            self.assertEqual(
                plan["cleanup_order"],
                [item["profile_id"] for item in reversed(plan["profile_instances"])],
            )

    def test_success_conditions_ask_only_whether_damage_occurred(self) -> None:
        # Quality charter G3 / audit §3-2·§3-3, enforced structurally on
        # 2026-07-28. success must certify damage; three signal shapes cannot:
        #
        #   http.entry_health    — the last single checkout sample, not a rate.
        #                          An "entry_status >= 500" gate only fires when
        #                          the blast radius is 100%. Kept for abort's
        #                          "== 0" (unreachable) and for veto conditions.
        #   loadgen.achieved_rps — the load we ourselves drove. Asserting it is
        #                          reading back the injection, so it belongs in
        #                          must_rule_out as a guard ("load never flowed").
        #   kubernetes.pod_ready — either structurally true (the injection does
        #                          not touch the pod) or a read-back (it does).
        #                          As a discriminator it inverts into a veto.
        banned = {
            "http.entry_health",
            "loadgen.achieved_rps",
            "kubernetes.pod_ready",
        }
        for scenario_id, controller in self.controllers["controllers"].items():
            query_by_observation = {
                item["id"]: item["query_id"] for item in controller["observations"]
            }
            for condition in controller["success"]["all"]:
                query_id = query_by_observation[condition["observation"]]
                self.assertNotIn(
                    query_id, banned, f"{scenario_id}:{condition['id']}"
                )
            self.assertTrue(controller["success"]["all"], scenario_id)

    def test_no_veto_condition_is_stated_twice(self) -> None:
        # Demoting a success condition into must_rule_out can collide with a veto
        # that already says the same thing; a duplicate would double-count toward
        # the streak that aborts the run.
        for scenario_id, controller in self.controllers["controllers"].items():
            signatures = [
                (item["observation"], item["op"], json.dumps(item["value"]))
                for item in controller["must_rule_out"]["any"]
            ]
            self.assertEqual(len(signatures), len(set(signatures)), scenario_id)

    def test_condition_ids_are_unique_within_every_condition_set(self) -> None:
        # The runner enforces id uniqueness per condition set; this registry only
        # checked (observation, op, value) signatures, so F16-H carried two
        # "reads-also-broken" vetoes at gte 0.3 and gte 0.1 — different signature,
        # same id. The manifest then failed to load at all, which took the whole
        # deploy path down with it (2026-07-29). Check what the runner checks.
        for scenario_id, controller in self.controllers["controllers"].items():
            for gate in ("success", "escalate", "abort", "must_rule_out", "recovery"):
                condition_set = controller.get(gate)
                if not isinstance(condition_set, dict):
                    continue
                for match in ("all", "any"):
                    items = condition_set.get(match)
                    if not isinstance(items, list):
                        continue
                    ids = [item["id"] for item in items if isinstance(item, dict) and "id" in item]
                    self.assertEqual(
                        len(ids), len(set(ids)), f"{scenario_id}.{gate}.{match}"
                    )

    def test_all_kubectl_locations_use_canonical_kubeconfig(self) -> None:
        for location in self.locations["locations"].values():
            if location["transport"] == "kubectl":
                self.assertEqual(location["kubeconfig"], "/root/tb-kubeconfig")

    def test_profile_location_allowlist_rejects_wrong_topology(self) -> None:
        with self.assertRaisesRegex(compile_plan_module.ContractError, "cannot use location"):
            compile_plan_module.validate_profile_location(
                "load.north_south", "commerce-namespace", self.profiles
            )

    def test_every_allowlisted_scenario_also_matches_its_tag_pattern(self) -> None:
        """한 계약 안의 두 목록이 갈라지면 주입도 정리도 거부된다.

        load.north_south 는 시나리오를 `allowed_scenarios` 로 한 번, 부하 태그를
        `tag_pattern` 으로 또 한 번 검사한다. 승격할 때 앞의 목록만 갱신되고
        정규식이 따라오지 않아, F06-P·F02-H·F10-H·F10-P·F15-H·F15-T2·F14-P 일곱이
        `scenario_tag is not allowlisted` 로 죽었다. 정리도 같은 검증을 거치므로
        런이 스스로 씻지 못하고 전역 DIRTY 가 된다(2026-08-03).

        2026-08-07: 검사를 **양방향**으로 넓혔다. 한쪽만 보던 탓에 반대 방향 드리프트가
        살아남았다 — F14-P 는 위 2026-08-03 수리 때 정규식에 들어갔는데, 그 뒤
        companion 이 빠지면서 `allowed_scenarios` 에서는 사라지고 정규식에만 남았다.
        fail-closed 라 실행은 막히지만(allowlist 가 먼저 거부한다) 계약 안에 "이
        시나리오는 이 프로파일을 쓴다"는 거짓 흔적이 남는다. 두 목록은 같은 집합을
        가리켜야 한다.
        """
        for profile_id, profile in self.profiles["profiles"].items():
            contract = profile.get("parameter_contract") or {}
            pattern = contract.get("tag_pattern")
            if not pattern:
                continue
            compiled = re.compile(pattern)
            allowed = list(contract.get("allowed_scenarios", []))
            unmatched = [
                scenario_id
                for scenario_id in allowed
                if not compiled.fullmatch(f"scenario_id={scenario_id}")
            ]
            self.assertEqual(
                unmatched,
                [],
                f"{profile_id}: allowed_scenarios 에 있으나 tag_pattern 이 거부한다",
            )
            # 반대 방향: 정규식이 받아주는데 allowlist 에 없는 시나리오
            alternation = re.search(r"F\(([^)]*)\)", pattern)
            if alternation:
                accepted = {f"F{part}" for part in alternation.group(1).split("|")}
                self.assertEqual(
                    sorted(accepted - set(allowed)),
                    [],
                    f"{profile_id}: tag_pattern 이 받아주는데 allowed_scenarios 에 없다",
                )

    def test_injection_parameters_carry_no_scenario_id(self) -> None:
        """주입 매개변수 값에 시나리오 id 가 들어가면 관제 데이터에 정답 꼬리표가 남는다(원칙 8).

        k8s.probe 의 실패 경로가 `/actuator/health/f16-h-fail` 꼴이었고, 그 경로가 녹화의
        kcm_resources_history(새 ReplicaSet 스펙)에 그대로 남았다(v3 F05-H, F16-H, F17-R 녹화,
        2026-11-12 확인). 현실 장애에는 없는 흔적이다. 대소문자를 가리지 않고 `f16-h` 꼴을 찾고,
        id 가 없어도 주입 도구를 드러내는 꼴(`scenario-` 이름, `rca-scenario` 라벨, `rca.lucida.ai/`
        주석 키)도 찾는다.

        네 출처(주입 수단 계약 scenario_parameters 와 scenario_levels, 진행 대본 level parameters,
        보류 대본, 정답지 injected_fault)를 모두 본다. `scenario_tag` 는 러너 호스트의 k6 실행
        태그라 관제 데이터에 닿지 않아 뺀다. 이 시험을 둘 때 있던 7값(F03-H, F07-P Job 과
        ConfigMap, F05-G 이미지, F08-H, F08-G 주석 키)은 2026-11-12 v4 LEAK 에서 모두 고쳤다.
        예외 목록은 없다.
        """
        exempt_keys = {"scenario_tag"}
        found: set[tuple[str, str, str]] = set()

        def walk(owner: str, node, key: str = "") -> None:
            if isinstance(node, dict):
                for child_key, value in node.items():
                    if child_key in exempt_keys:
                        continue
                    if INJECTION_TRACE.search(child_key):
                        found.add((owner, "<key>", child_key))
                    walk(owner, value, child_key)
            elif isinstance(node, list):
                for value in node:
                    walk(owner, value, key)
            elif isinstance(node, str) and INJECTION_TRACE.search(node):
                found.add((owner, key, node))

        for profile in self.profiles["profiles"].values():
            for owner, parameters in (profile.get("scenario_parameters") or {}).items():
                walk(owner, parameters)
            for owner, levels in (profile.get("scenario_levels") or {}).items():
                for level in levels:
                    walk(owner, level.get("parameters") or {})
        parked = json.loads((ROOT / "registry" / "controllers-parked.json").read_text(encoding="utf-8"))
        for controllers in (self.controllers["controllers"], parked.get("controllers", parked)):
            for owner, controller in controllers.items():
                if not isinstance(controller, dict):
                    continue
                for level in controller.get("profile", {}).get("levels", []):
                    walk(owner, level.get("parameters") or {})
        metadata = json.loads((ROOT / "registry" / "scenario-metadata.json").read_text(encoding="utf-8"))
        for owner, entry in metadata["scenarios"].items():
            for level in (entry.get("injected_fault") or {}).get("levels", []):
                walk(owner, level.get("parameters") or {})

        self.assertEqual(sorted(found), [], "injection parameters carry a scenario id or an injection-tool name")

    def test_executor_contracts_and_bodies_carry_no_scenario_id(self) -> None:
        """실행기 코드가 직접 넣는 이름, 라벨, 주석, 세션 이름, mock id 도 같은 규칙이다(원칙 8).

        2026-11-12 v4 LEAK 전에는 레지스트리 밖, 실행기 코드에 흔적이 있었다: load.east_west 와
        app.release 가 붙이던 라벨 `rca-scenario: $scenario_id`, app.release 의 Deployment 이름
        `scenario-pricing-fault-<id>`, mock 계열의 expectation id `rca-$scenario_id`, db.ddl 의
        application_name `rca-F02-R-index-ddl`, network.fault 외부 흐름의 프로세스 이름
        `rca-<id>-external-nping` 과 iptables 주석. 레지스트리만 보는 위 시험은 이것을 못 봤다.

        두 가지를 본다.
        1. 실행기 모듈의 계약 상수(CONTRACTS, *_LEVELS, CONTRACT, APPROVED_*) 값. 시나리오 id 그
           자체인 키와 값(계약 표의 열쇠)은 된다.
        2. 실행기가 보내는 bash 본문에서 시나리오 변수를 쓰는 줄. 러너 호스트에만 머무는 쓰임
           (상태 파일, 러너 쪽 로그, 포트 번호, 분기, 러너 쪽 작업자 인자, 관제하지 않는 tb-runner
           의 k6)을 줄에서 지운 뒤에도 시나리오 변수가 남으면 실패한다. 새 쓰임이 관제 데이터로 가는지 사람이 보게
           하려는 것이다. 본문 어디에도 도구 꼬리표 문자열이 있으면 안 된다.
        """
        import importlib.util as importer
        import sys

        profiles_dir = ROOT / "profiles"
        sys.path.insert(0, str(profiles_dir))
        exact_id = re.compile(r"F\d{2}-[A-Z]\d?")
        contract_name = re.compile(r"^(CONTRACTS?|[A-Z0-9_]*_LEVELS|APPROVED_[A-Z_]+|[A-Z0-9_]*_CONTRACTS?)$")
        uses_scenario = re.compile(r"\$\{?(scenario_id|scenario)\b")
        runner_side = [
            # 상태 파일과 상태 폴더: 러너 호스트(66 tb-ops 러너 컨테이너) 또는 db.ddl 의 tb-runner 파일.
            re.compile(r'^(state|state_dir|pulse_state|flap_state|worker|worker_pid|run_dir)="(\$state_root|\$\{SCENARIO_PROFILE_STATE_ROOT:-[^}]*\}|/tmp)/[^"]*\$\{(scenario_id|scenario)\}[^"]*"$'),
            # 러너 쪽 port-forward, 작업자 로그.
            re.compile(r'>\s*"?/tmp/"?\$?\{?"?\$?\{?scenario_id\}?"?-[a-z-]+\.log"?\s+2>&1'),
            # mock 계열 러너 쪽 port-forward 포트 번호.
            re.compile(r"^port=\$\(\(19100 \+ 10#\$\{scenario_id:1:2\}\)\)$"),
            # 분기.
            re.compile(r'^\[\[ "\$scenario_id" != F\d{2}-[A-Z]\d? \]\] && return 0$'),
            # 러너 호스트에서 도는 작업자의 인자와 그 작업자가 쓰는 러너 쪽 상태.
            re.compile(r'^nohup python3 "\$worker" "\$scenario_id" '),
            re.compile(r'^"\$1" "\$2" "\$\(date -u \+%Y-%m-%dT%H:%M:%SZ\)" "\$scenario_id" "\$3" "\$4" >"\$flap_state\.tmp"$'),
            # load.north_south: tb-runner 의 k6 와 감시기(프로세스 수집 대상이 아니고, 출력은 /tmp 파일).
            re.compile(r'^safe_id="\$\{scenario_id//\[\^A-Za-z0-9_-\]/_\}"$'),
            re.compile(r'^--mode tail --scenario-id "\$scenario_id" \\$'),
        ]
        constant_hits: list[tuple[str, str]] = []
        line_hits: list[tuple[str, str]] = []
        trace_hits: list[tuple[str, str]] = []

        def walk(owner: str, node) -> None:
            if isinstance(node, dict):
                for key, value in node.items():
                    if isinstance(key, str) and not exact_id.fullmatch(key) and INJECTION_TRACE.search(key):
                        constant_hits.append((owner, key))
                    walk(owner, value)
            elif isinstance(node, (list, tuple, set, frozenset)):
                for value in node:
                    walk(owner, value)
            elif isinstance(node, str) and not exact_id.fullmatch(node) and INJECTION_TRACE.search(node):
                constant_hits.append((owner, node))

        for path in sorted(profiles_dir.glob("*.py")):
            spec = importer.spec_from_file_location(f"leakcheck_{path.stem}", path)
            assert spec and spec.loader
            module = importer.module_from_spec(spec)
            spec.loader.exec_module(module)
            for name, value in vars(module).items():
                if contract_name.match(name):
                    walk(f"{path.name}:{name}", value)
                if name.startswith("__"):
                    continue
                if isinstance(value, str) and not contract_name.match(name) and TOOL_TAG.search(value):
                    trace_hits.append((f"{path.name}:{name}", value[:120]))
                if isinstance(value, bytes) or (isinstance(value, str) and "\n" in value):
                    body = value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value
                    for raw in body.splitlines():
                        line = raw.strip()
                        if not line or line.startswith("#"):
                            continue
                        if TOOL_TAG.search(line):
                            trace_hits.append((f"{path.name}:{name}", line))
                        rest = line
                        for rule in runner_side:
                            rest = rule.sub(" ", rest)
                        if uses_scenario.search(rest):
                            line_hits.append((f"{path.name}:{name}", line))
        for path in sorted(profiles_dir.glob("*.sh")):
            for raw in path.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if line and not line.startswith("#") and TOOL_TAG.search(line):
                    trace_hits.append((path.name, line))

        self.assertEqual(sorted(set(constant_hits)), [], "executor contracts carry a scenario id or a tool name")
        self.assertEqual(sorted(set(trace_hits)), [], "executor bodies send an injection-tool tag")
        self.assertEqual(sorted(set(line_hits)), [], "the scenario id reaches something other than runner-side state")

    def test_every_pg_lock_executor_reads_the_pid_from_real_psql_output(self) -> None:
        """pid 추출은 실행기마다 따로 구현돼 있었고, 같은 결함이 네 번 반복됐다.

        psql 은 결과보다 `BEGIN` 명령 태그를 먼저 찍으므로 첫 줄은 절대 pid 가 아니다.
        db_lock_executor(2026-07-31) → timeline_multi_injection(08-03) →
        timeline_lock_mock·timeline_dual_fault(08-03) 순으로 같은 자리를 네 번 고쳤다.
        v4 C6b 부터 네 실행기가 잠금 함수 하나(pg_lock_remote.pgl_apply)를 함께 쓰므로, 실행기마다
        제 pid 추출을 두지 않는지와 그 함수가 실제 psql 출력에서 pid 를 뽑는지를 검사한다.

        입력은 2026-07-31 에 파드에서 실측한 로그(BEGIN 태그 포함)와 지금 세션이 받는 -q 출력 둘이다.
        """
        import tempfile

        users = []
        for path in sorted((ROOT / "profiles").glob("*.py")):
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("did not report a backend pid", source, f"{path.name}: 제 pid 추출이 남아 있다")
            if "pgl_apply" in source and path.name != "pg_lock_remote.py":
                self.assertIn("pg_lock_remote.bash_functions()", source, path.name)
                users.append(path.name)
        self.assertEqual(users, ["db_lock_executor.py", "timeline_dual_fault_executor.py",
                                 "timeline_lock_mock_executor.py", "timeline_multi_injection_executor.py"])
        # The shared lock reads the pid as the first all-digits line of what the pod's psql printed (pgl_apply);
        # the same extraction against the observed outputs.
        source = (ROOT / "profiles" / "pg_lock_remote.py").read_text(encoding="utf-8")
        self.assertIn("bpid=\"$(grep -m1 -xE '[0-9]+' \"$dir/out\")\"", source)
        for observed in ("BEGIN\n35250\n1\nlocked\n", "35250\n1\nlocked\n", "35250\nlocked\n"):
            with self.subTest(observed=observed):
                extracted = subprocess.run(["grep", "-m1", "-xE", "[0-9]+"], input=observed, capture_output=True,
                                           text=True, check=True).stdout.strip()
                self.assertEqual(extracted, "35250")

    def test_executor_side_tables_cover_every_allowlisted_scenario(self) -> None:
        """실행기가 들고 있는 표도 레지스트리 목록과 같아야 한다.

        `k8s.env` 는 `profiles.json` 의 allowed_scenarios 로 한 번, 실행기 안의
        APPROVED_TARGETS / APPROVED_KEYS 로 또 한 번 검사한다. F04-H 는 2026-07-29
        승격 때 앞의 목록에만 들어가 `scenario environment target is not allowlisted`
        로 죽었고, 정리도 같은 검증을 지나므로 전역 DIRTY 가 됐다(2026-08-03).

        tag_pattern 짝(test_every_allowlisted_scenario_also_matches_its_tag_pattern)과
        같은 결함을 실행기 쪽에서 잡는다.
        """
        import ast

        spec = (ROOT / "profiles" / "k8s_env_executor.py").read_text(encoding="utf-8")
        tables: dict[str, object] = {}
        for node in ast.walk(ast.parse(spec)):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if getattr(target, "id", "") in {"APPROVED_TARGETS", "APPROVED_KEYS"}:
                        tables[target.id] = ast.literal_eval(node.value)
        allowed = (
            self.profiles["profiles"]["k8s.env"]
            .get("parameter_contract", {})
            .get("allowed_scenarios", [])
        )
        for name, table in sorted(tables.items()):
            self.assertEqual(
                [scenario_id for scenario_id in allowed if scenario_id not in table],
                [],
                f"k8s.env: allowed_scenarios 에 있으나 {name} 에 없다",
            )

    def test_manifest_catalog_mismatch_is_rejected(self) -> None:
        scenario = self.catalog["scenarios"][0]
        manifest = json.loads(
            (ROOT / "manifests" / f"{scenario['slug']}.yaml").read_text(encoding="utf-8")
        )
        bad = copy.deepcopy(manifest)
        bad["injection"]["profile_refs"] = ["injector-profiles/unknown"]
        with self.assertRaisesRegex(compile_plan_module.ContractError, "injection mismatch"):
            compile_plan_module.validate_manifest(scenario, bad, self.controllers)

        bad = copy.deepcopy(manifest)
        bad["prerequisite_gate"]["live_allowed"] = not manifest["prerequisite_gate"]["live_allowed"]
        with self.assertRaisesRegex(compile_plan_module.ContractError, "prerequisite mismatch"):
            compile_plan_module.validate_manifest(scenario, bad, self.controllers)

    def test_raw_promql_is_rejected(self) -> None:
        bad = copy.deepcopy(self.queries)
        bad["queries"]["bad.raw"] = {
            "adapter": "prometheus", "promql": "up", "template_id": "bad"
        }
        with self.assertRaisesRegex(compile_plan_module.ContractError, "raw promql"):
            compile_plan_module.validate_contracts(
                self.catalog, self.locations, self.profiles, bad, self.controllers
            )
        with self.assertRaisesRegex(compile_plan_module.ContractError, "raw PromQL"):
            compile_plan_module.validate_observation_refs(
                [{"query_id": "prometheus.user_p95", "promql": "up"}], self.queries
            )

    def test_f07h_and_f01r_plans_are_deterministic_and_canonical(self) -> None:
        for slug in ("f07-h-north-south-surge", "f01-r-pg-lock-checkout"):
            first = compile_plan_module.compile_plan(slug)
            second = compile_plan_module.compile_plan(slug)
            self.assertEqual(first, second)
            self.assertEqual(first["profile_instances"][0]["location_id"], "tb-runner")
            self.assertTrue(first["live_allowed"])
            self.assertRegex(first["plan_digest"], r"^[0-9a-f]{64}$")

    def test_live_manifests_have_complete_live_controllers(self) -> None:
        live_ids = set(self.controllers["live_scenario_ids"])
        self.assertEqual(
            live_ids,
            {
                "F01-H", "F01-P", "F01-R", "F04-R", "F05-H", "F05-P", "F05-R",
                "F06-H", "F06-R", "F07-H", "F08-G", "F08-H", "F08-P",
                "F11-R", "F12-H", "F15-G", "F15-T1", "F16-H", "F17-R", "F18-P",
                "F19-P", "F19-S", "F20-R", "F23-R", "F25-H",
                "F03-H", "F06-P",
                "F10-H", "F15-P",
                "F09-H", "F09-P", "F17-P",
                "F04-H",
            # 2026-07-29: 두 도메인 동시/순차 복합. food arm의 429는 외부 PG mock에서
            # 오는 것이라 F06-P 표면 그대로이고, commerce arm은 부하를 food에 내주므로
            # baseline만으로 측정되도록 테이블 락으로 규모를 맞췄다.
            "F15-H",
            # 2026-07-29: 원장 테이블 READ ONLY. 필요하던 "catch-swallow injector"는
            # 앱에 심을 필요가 없었다 — 삼킴 + 자동 ack = 영구 유실이 이미 코드에 있고,
            # 없던 것은 그것을 발화시킬 쓰기 실패였다.
            "F14-P",
            # 2026-10-08: F10-P, F15-R, F15-T2, F20-Q 폐기(정상 녹화 없음, 사용자 결정)로 이 목록에서 뺐다.
            # 2026-10-08: food payment JSON 명명 규칙 설정 배포. 첫 시험 실행을 위해 ready + calibration.
            # 2026-10-08: 같은 날 F30-R 을 lenient 1단 고정 evaluation 으로 바꿨다(수명주기 결정). 라이브 소속과 순서는 그대로다.
            "F30-R",
            # 2026-10-08: food dispatch 배차 한도 설정 배포(설정 오배포). 새 후보, 설계 강도 1단 고정 evaluation.
            "F32-R",
            # 2026-10-08: food dispatches 인덱스 제거(느린 쿼리). 새 후보, 설계 강도 1단 고정 evaluation.
            "F33-R",
            # 2026-10-08: banking Oracle 애플리케이션 계정 잠금(자격 증명 회전 실수). 새 후보, 설계 강도 1단 고정 evaluation.
            "F35-R",
            # 2026-10-08: food restaurants 열 이름 변경 마이그레이션(스키마와 ORM 형식 불일치). 새 후보, 설계 강도 1단 고정 evaluation.
            "F36-R",
            # 2026-10-08: banking api 파드 DNS 정책을 노드 resolver 로 바꾸는 배포(이름 해석 실패). 새 후보, 설계 강도 1단 고정 evaluation.
            "F37-R",
            # 2026-10-08: food MySQL 인스턴스 전체 read_only(운영 세션의 설정 실수로 모든 쓰기 거절). 새 후보, 설계 강도 1단 고정 evaluation.
            "F38-R",
            # 2026-10-08: banking account 의 이체 하류 주소를 다른 내부 호스트로 덮어쓰는 설정 배포(잘못된 호스트로 연결 시간 초과). 새 후보, 설계 강도 1단 고정 evaluation.
            "F39-R",
            # 2026-10-09: commerce pricing 프로모션 행의 할인율 오입력(10%→100.00)과 pricing 재시작으로 모든 checkout 견적 0 원, 은행이 정산 이체 거절. 새 후보, 설계 강도 1단 고정 evaluation.
            "F40-R",
            # 2026-10-09: banking transfer 를 노드에 없는 릴리스 이미지 태그로 롤아웃(maxSurge 0 이라 옛 파드가 먼저 내려가고 새 파드는 ErrImageNeverPull). 새 후보, 설계 강도 1단 고정 evaluation.
            "F17-H",
            # 2026-10-09: food dispatch 가 JSON 숫자를 문자열로 쓰게 하는 직렬화 설정 배포(값 형식 불일치로 order 의 용량 응답 캐스트 실패). 새 후보, 설계 강도 1단 고정 evaluation.
            "F32-H",
            # 2026-10-09: commerce auth_tokens 인덱스 교체 마이그레이션이 동시 재생성을 INVALID 로 남긴 채 옛 인덱스를 지움(토큰 확인 전수 스캔, PostgreSQL 포화). 새 후보, 설계 강도 1단 고정 evaluation.
            "F33-P",
            # 2026-10-09: banking account-service 를 메모리가 새는 릴리스 1.3.0(fault-images/f41-r 패치로 만든 별도 태그)으로 롤아웃(힙이 몇 분마다 차서 OutOfMemoryError, liveness 재시작이 되풀이). 새 후보, 설계 강도 1단 고정 evaluation.
            "F41-R",
            # 2026-10-09: banking transfer-service 를 이체마다 transfers 를 전수 스캔하는 일일 한도 질의가 든 릴리스 2.2.0(fault-images/f42-r)으로 롤아웃(공유 Oracle 2 CPU 포화). 새 후보, 설계 강도 1단 고정 evaluation.
            "F42-R",
            # 2026-10-09: commerce cart-service 를 담기마다 DB 연결을 빌려 돌려주지 않는 릴리스 1.2.0(fault-images/f43-r)으로 롤아웃(cart Hikari 풀 고갈, health 실패, 재시작 반복). 새 후보, 설계 강도 1단 고정 evaluation.
            "F43-R",
            # 2026-10-09: food 워커 tb-w3 호스트 방화벽에 restaurant API(8081) 허용 목록을 넣으며 같은 노드의 order 파드 대역을 빠뜨림(Harness 2024-09-01 재구성, 새 실행기 host.firewall). 새 후보, 설계 강도 1단 고정 evaluation.
            "F44-R",
            # 2026-10-09: banking 워커 tb-w2 호스트 방화벽에 transfer API(8082) 허용 목록을 넣으며 다른 노드 tb-w1 의 commerce 파드 대역(정산 이체 호출자 payment)을 빠뜨림(Central 1 2025-04-09 재구성, host.firewall 에 다른 노드 호출자 계약 추가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F44-P",
            # 2026-10-09: banking api-service 를 이체마다 account 의 활성 계좌 목록 전체(페이지 약 49번)를 뒤에서 다시 읽는 릴리스 1.4.0(fault-images/f47-r)으로 롤아웃(account CPU 한도 포화, 잔액 조회 초 단위, 이체 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F47-R",
            # 2026-10-09: food 인기 메뉴 집계 표를 취소된 인덱스 백필이 치움(MySQL 1146, 인기 메뉴만 500). 새 후보, 설계 강도 1단 고정 evaluation.
            "F48-R",
            # 2026-10-09: food restaurant-service 를 가게 상세 응답의 status 를 문자열에서 {code, label} 객체로 바꾼 릴리스 1.4.0(fault-images/f49-r)으로 롤아웃(restaurant 200, order 해석 실패로 주문 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F49-R",
            # 2026-10-09: food dispatch-service 를 배달 목록에 전체 건수(X-Total-Count)를 더한 릴리스 1.6.0(fault-images/f33-h)으로 롤아웃(목록마다 끝난 배차 약 174만 행 COUNT, MySQL 포화, dispatch 풀 고갈로 주문 503). 새 후보, 설계 강도 1단 고정 evaluation.
            "F33-H",
            # 2026-10-09: food order-service 를 시각 표기를 yyyy-MM-dd HH:mm:ss 로 바꾸고 하류 호출에도 같은 ObjectMapper 를 쓰게 한 릴리스 2.3.0(fault-images/f49-h)으로 롤아웃(dispatch 는 200, order 가 배차 응답의 ISO 시각을 못 읽어 주문 503). 새 후보, 설계 강도 1단 고정 evaluation.
            "F49-H",
            # 2026-10-09: banking 네임스페이스에 사용량(4928Mi)보다 작은 메모리 할당량(ResourceQuota compute-resources, requests.memory 4Gi)을 건 뒤 transfer 일상 재배포의 새 파드가 exceeded quota 로 거절됨(transfer 파드 없음, 이체와 commerce 정산 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F50-R",
            # 2026-10-09: food 주문 이벤트 outbox 표(order_outbox_events)를 취소된 인덱스 백필이 치움(MySQL 1146, 주문 생성이 outbox 기록에서 되돌려져 전량 500). 새 후보, 설계 강도 1단 고정 evaluation.
            "F48-P",
            # 2026-10-09: 운영자의 용량 명령 입력이 잘못되어 banking account-service Deployment 가 replicas 0(kubectl scale), account 파드가 없어 잔액 조회, 계좌 목록, 이체 502(거래 내역, commerce 정산 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F51-R",
            # 2026-10-10: food dispatch-service 를 같은 주문의 중복 배차 확인을 더한 릴리스 1.7.0(fault-images/f43-p)으로 롤아웃(확인이 배차 요청마다 풀 연결을 빌려 중복일 때만 돌려줘 Hikari 풀 10 이 배차 약 10건 만에 고갈, MySQL 은 한가함, 주문 503). 새 후보, 설계 강도 1단 고정 evaluation.
            "F43-P",
            # 2026-10-10: banking transfer-service 를 원 단위 정수 금액 검증을 더한 릴리스 2.3.0(fault-images/f40-h)으로 롤아웃(검증이 값이 아니라 표기 자릿수로 판정해 소수 둘째 자리까지 적힌 commerce 정산 이체를 400 으로 거절, checkout 502, banking 자체 정수 이체는 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F40-H",
            # 2026-10-10: banking 워커 tb-w2 의 이미지 보존 정리가 레지스트리 다이제스트 없는 banking 앱 이미지를 지운 뒤 transfer 일상 재배포의 새 파드가 ErrImageNeverPull(transfer 파드 없음, 이체와 commerce 정산 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F52-R",
            # 2026-10-10: food MySQL fooddelivery.orders 를 운영을 가리킨 로컬 마이그레이션이 지움(MySQL 1146, 주문 생성이 첫 주문 INSERT 에서 전량 500, 배차, 결제 전). 새 후보, 설계 강도 1단 고정 evaluation.
            "F53-R",
            # 2026-10-10: food MySQL fooddelivery.payments 를 운영을 가리킨 로컬 마이그레이션이 지움(MySQL 1146, payment 가 결제 INSERT 에서 500, order 가 배차 뒤 결제 단계에서 전량 502, PG 미호출). 새 후보, 설계 강도 1단 고정 evaluation.
            "F53-P",
            # 2026-10-10: food restaurant-service 를 인기 메뉴를 주문 원장에서 바로 세는 릴리스 1.5.0(fault-images/f42-p)으로 롤아웃(인기 메뉴 요청마다 가게 한 곳의 주문 품목 수만 행 조인 집계, MySQL 포화, restaurant 풀 고갈로 가게 조회와 주문 실패). 새 후보, 설계 강도 1단 고정 evaluation.
            "F42-P",
            # 2026-10-10: banking Oracle BANKING.TRANSFERS 를 운영을 가리킨 로컬 마이그레이션이 지움(같은 스키마 안 이름 바꾸기, 이체 INSERT ORA-04043, 거래 내역 ORA-00942, account, api 502, commerce 정산 502, 잔액 조회 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F35-H",
            # 2026-10-10: food MySQL fooddelivery.dispatches 를 운영을 가리킨 로컬 마이그레이션이 지움(MySQL 1146, dispatch 의 배달원 용량 확인 500, order 가 주문 저장 전에 전량 503, 주문 행, 배차, 결제 없음). 새 후보, 설계 강도 1단 고정 evaluation.
            "F32-P",
            # 2026-10-10: banking Oracle 애플리케이션 계정 BANKING 에 호출당 논리 읽기 한도(30000) 프로필을 붙임(거래 내역 건수 질의가 ORA-02395 로 끊겨 api 502, 이체와 commerce 정산 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F54-R",
            # 2026-10-10: food payment-service 를 결제 응답의 id 를 숫자에서 외부 결제 키 문자열로 바꾼 릴리스 1.3.0(fault-images/f49-p)으로 롤아웃(payment 200, order 해석 실패로 주문 502 롤백, 승인 결제만 남음). 새 후보, 설계 강도 1단 고정 evaluation.
            "F49-P",
            # 2026-10-10: food dispatch-service 를 배달 API 에 요청 IP 기준 클라이언트별 요청 한도를 더한 릴리스 1.8.0(fault-images/f55-r)으로 롤아웃(호출자가 order 파드와 노드 주소 하나씩뿐이라 한도가 사실상 모든 요청에 걸려 429, order 가 503 으로 주문 거절, dispatch 는 Ready). 새 후보, 설계 강도 1단 고정 evaluation.
            "F55-R",
            # 2026-10-10: banking 운영자의 해지 계좌 정리가 잘못된 id 목록을 받아 Oracle BANKING.ACCOUNTS 에서 commerce 정산 계좌 두 행(commerce-settlement, commerce-merchant)을 지움(정산 이체마다 transfer 400 'Account not found: commerce-merchant', payment 502, checkout 502, banking 자신의 거래 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F56-R",
            # 2026-10-10: banking account-service 를 잔액 조회에 마지막 이체 시각 헤더를 더한 릴리스 1.4.0(fault-images/f51-h)으로 롤아웃(새 조회가 트랜잭션 밖에서 빌린 Hikari 연결을 돌려주지 않아 잔액 조회 약 10건 만에 풀 active=10 으로 굳고 readiness 이탈, 잔액 조회, 계좌 목록, 이체 500, 502, 거래 내역과 commerce 정산 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F51-H",
            # 2026-10-10: banking Oracle BANKING.TRANSFERS 를 옮긴 표 이전이 identity 생성기 상태를 옮기지 않아 생성기가 표보다 40만 키 뒤에서 다시 시작(db.ddl Oracle identity 되감기, 새 이체 INSERT 가 기본 키 ORA-00001 로 실패, account, api 502, commerce 정산 502, 거래 내역과 잔액 조회 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F57-R",
            # 2026-10-10: commerce PostgreSQL product_schema.products 를 운영을 가리킨 로컬 마이그레이션이 지움(db.ddl PostgreSQL 표 지우기, 기록되지 않는 세션이 public 으로 옮기고 옮긴 표와 인덱스의 통계 카운터를 0 으로, 상품 조회 42P01, 둘러보기 500, checkout 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F23-P",
            # 2026-10-10: food order-service 를 최소 주문 금액 검사를 더한 릴리스 2.5.0(fault-images/f58-r)으로 롤아웃(새 검사가 주문마다 읽는 정책값 order.policy.minimum-amount 가 릴리스의 개발 프로필 파일에만 있고 운영 설정에 없어 IllegalStateException, 주문 생성 전량 500, 하류 호출 없음, order Ready). 새 후보, 설계 강도 1단 고정 evaluation.
            "F58-R",
            # 2026-10-10: food 알림 쪽 보관소 백필 Job(notify-delivery-backfill, 워커 12)이 dispatch 배달 목록을 offset 페이지로 끝까지 읽어 깊은 페이지마다 MySQL 이 앞선 끝난 배달을 모두 읽음(k8s.job, dispatch Hikari 고갈과 MySQL 포화, 용량 확인 500, 주문 503, 롤아웃·설정·인덱스 변경 없음). 새 후보, 설계 강도 1단 고정 evaluation.
            "F59-R",
            # 2026-10-10: banking 원장 쪽 계좌 명세서 백필 Job(ledger-statement-backfill, 워커 48)이 계좌마다 transfer 이체 내역을 페이지 500 으로 끝까지 읽어 호출마다 Oracle 이 transfers 전수 스캔(k8s.job, transfer Hikari 고갈, 이체 500, api 502, commerce 정산 실패, 롤아웃·설정·인덱스 변경 없음). 새 후보, 설계 강도 1단 고정 evaluation.
            "F59-P",
            # 2026-10-10: food restaurant-service 를 지역 영업 일시 중지를 더한 릴리스 1.6.0(fault-images/f36-h)으로 롤아웃(가게 상세가 요청마다 읽는 정책값 restaurant.policy.paused-regions 가 릴리스의 개발 프로필 파일에만 있고 운영 설정에 없어 IllegalStateException, 가게 상세 전량 500, order 주문 502, restaurant Ready). 새 후보, 설계 강도 1단 고정 evaluation.
            "F36-H",
            # 2026-10-10: banking account-service 를 관리 끝점을 정리한 릴리스 1.5.0(fault-images/f41-h)으로 롤아웃(헬스 하위 그룹을 꺼 매니페스트 liveness /actuator/health/liveness 가 404, 멀쩡한 컨테이너가 재시작을 되풀이해 잔액 조회 nginx 502, 이체 api 502)
            "F41-H",
            # 2026-10-10: food MySQL fooddelivery.dispatch_events 에 외래 키를 ALGORITHM, LOCK 없이 더하는 정합성 보강 마이그레이션(MySQL 이 표를 복사하며 dispatch_events 와 부모 dispatches 쓰기가 메타데이터 잠금 대기, dispatch 풀 고갈과 재시작, 주문 503, 복사가 끝나면 스스로 회복). 새 후보, 설계 강도 1단 고정 evaluation.
            "F60-R",
            # 2026-10-11: commerce PostgreSQL 을 새 인스턴스로 옮긴 이전이 inventory_schema.inventory_movements 의 id 시퀀스 상태를 옮기지 않아 시퀀스가 표보다 10만 키 뒤에서 다시 시작(db.ddl PostgreSQL 시퀀스 되감기: 옛 쪽 읽기 전용 기본값과 앱 세션 끊기로 약 6초 쓰기 25006, 잠금 아래 키 구간 확인 뒤 setval, 읽기 전용 해제와 다시 끊기, 표 통계는 그대로, 재고 예약 INSERT 가 기본 키 23505 로 실패, product 500, checkout 502, 둘러보기와 재고 조회 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F57-P",
            # 2026-10-11: banking api-service 를 처리 마감 시간을 더한 릴리스 1.5.0(fault-images/f63-r)으로 롤아웃(요청마다 Executors.newFixedThreadPool(1) 을 만들고 닫지 않아 멈춘 스레드가 쌓여 컨테이너 메모리 한도에서 OOM 재시작 반복, 이체와 거래 내역 502).
            "F63-R",
            # 2026-10-11: commerce api-gateway 설정 롤아웃이 order 라우트 서킷브레이커에 checkout 정상 지연보다 낮은 느린 호출 임계(30ms)를 켜 멀쩡한 order 앞에서 서킷이 계속 열림. 새 후보, 설계 강도 1단 고정 evaluation.
            "F64-R",
            # 2026-10-11: banking transfer 일상 롤아웃이 낡은 DB 연결 서비스 이름(DB_SERVICE=XEPDB1)을 다시 넣어 새 파드가 ORA-12514 로 Oracle 에 붙지 못하고 maxSurge 0 이라 transfer 가 빔(이체·거래 내역·commerce 정산 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F65-R",
            # 2026-10-11: commerce 회원 표에 열을 더하는 마이그레이션이 같은 표를 읽는 느린 내보내기 질의 뒤에서 ACCESS EXCLUSIVE 를 기다려 그 뒤의 회원 표 질의가 모두 줄을 섬(토큰 확인이 user 풀을 채워 인가된 쓰기 500). 새 후보, 설계 강도 1단 고정 evaluation.
            "F66-R",
            # 2026-10-11: banking api 설정 롤아웃이 거래 내역 서킷브레이커(transferClient)에 거래 내역 정상 지연(약 240~250ms)보다 낮은 느린 호출 임계(100ms)를 켜 멀쩡한 transfer 앞에서 서킷이 계속 열림. 새 후보, 설계 강도 1단 고정 evaluation.
            "F64-P",
            # 2026-10-11: commerce 재고 이벤트 outbox 표에 열을 더하는 마이그레이션이 같은 표를 읽는 느린 이벤트 내보내기 뒤에서 ACCESS EXCLUSIVE 를 기다려 그 뒤의 outbox INSERT 가 모두 줄을 섬(재고 예약이 재고 행 잠금과 연결을 쥔 채 멈춰 inventory 풀 고갈, 상품 조회와 checkout 실패). 새 후보, 설계 강도 1단 고정 evaluation.
            "F66-P",
            # 2026-10-11: food 배차 표에 열을 더하는 마이그레이션(ALGORITHM=INSTANT)이 같은 표의 느린 내보내기 뒤에서 메타데이터 잠금을 기다려 그 뒤의 배차 표 질의가 모두 줄을 섬(dispatch 풀 고갈과 재시작, 모든 새 주문 503). 새 후보, 설계 강도 1단 고정 evaluation.
            "F60-H",
            # 2026-10-11: food MySQL 애플리케이션 계정 fooddelivery 에 시간당 쓰기 한도(MAX_UPDATES_PER_HOUR 500)를 걸음(연결이 바뀌는 대로 공유 카운터가 다 쓰여 주문 저장이 1226 으로 500, 읽기와 파드는 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F54-P",
            # 2026-10-11: food 재배차 정정 작업이 주문 id 목록 없이 기간 조건(최근 4시간)만으로 실행되어 fooddelivery.dispatches 의 끝난 배차 수천 행을 배정 중으로 되돌려 배달원 용량(2000)이 가득 차고 모든 새 주문이 503(dispatch, order, MySQL 은 Ready, 설정 그대로). 새 후보, 설계 강도 1단 고정 evaluation.
            "F51-P",
            # 2026-10-11: banking account-service 를 이체 접수 응답을 정비한 릴리스 1.6.0(fault-images/f39-h)으로 롤아웃(POST /api/accounts/transfer 응답의 status 가 {code, label} 객체가 되어 account 와 transfer 는 이체를 실행하고 200 인데 api 가 공용 TransferResponse 로 읽지 못해 api 를 거치는 이체 전량 502, 잔액 조회와 commerce 정산 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F39-H",
            # 2026-10-11: food dispatch-service 를 배달 조회 처리 마감 시간을 더한 릴리스 1.9.0(fault-images/f63-p)으로 롤아웃(배달 목록, 상세 조회마다 스레드 하나짜리 풀을 만들고 닫지 않아 요청마다 멈춘 비데몬 스레드가 남고, dispatch 컨테이너가 메모리 한도 1Gi 에서 커널 OOM 으로 죽고 다시 뜨기를 되풀이하며, 그 구간마다 order 의 배달원 용량 확인이 연결 거부로 끝나 주문 503. order, restaurant, MySQL 은 그대로). 새 후보, 설계 강도 1단 고정 evaluation.
            "F63-P",
            # 2026-10-11: 운영자가 공간을 되찾으려고 commerce 의 가장 큰 두 표 payment_logs, shipment_events 에 VACUUM (FULL) 을 트래픽 중에 나란히 돌려 다시 쓰는 내내 ACCESS EXCLUSIVE 를 쥠(결제마다 쓰는 payment_logs INSERT 가 기다려 payment 풀이 차고 order 결제 호출이 시간 초과 끝에 서킷 502, checkout 실패. 상품 둘러보기와 payments 표는 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F67-R",
            # 2026-10-11: banking api-service 를 1회 이체 한도 확인을 더한 릴리스 1.6.0(fault-images/f37-h)으로 롤아웃(한도값을 이체마다 Environment.getRequiredProperty 로 읽는데 값이 개발 프로필 파일에만 있어 운영에서 Required key 예외, api 가 Ready 인 채 모든 이체 접수 500, 거래 내역과 잔액 조회 정상).
            "F37-H",
            # 2026-10-11: food 결제 표에 열을 더하는 마이그레이션(ALGORITHM=INSTANT)이 같은 표의 느린 내보내기 뒤에서 메타데이터 잠금을 기다려 그 뒤의 결제 표 질의가 모두 줄을 섬(payment 풀 고갈과 재시작, 모든 새 주문이 결제 단계에서 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F53-H",
            # 2026-10-11: commerce 주문 품목 표에 열을 더하는 마이그레이션이 같은 표의 느린 매출 내보내기 뒤에서 ACCESS EXCLUSIVE 를 기다려 그 뒤의 order_items 문장이 모두 줄을 섬(checkout 마다 품목 INSERT 가 결제 전에 order 연결을 쥔 채 멈춰 order 풀 고갈과 재시작, checkout 5xx). 새 후보, 설계 강도 1단 고정 evaluation.
            "F67-H",
            # 2026-10-11: food 배차 이벤트 outbox 표(dispatch_outbox_events)를 취소된 인덱스 백필이 치움(MySQL 1146, dispatch 가 outbox 기록 실패를 'non-critical' 로 잡지만 배차 트랜잭션이 rollback-only 라 커밋에서 되돌려져 500, 모든 새 주문 503). 새 후보, 설계 강도 1단 고정 evaluation.
            "F60-P",
            # 2026-10-11: 운영을 가리킨 로컬 마이그레이션이 banking Oracle 계좌 표(ACCOUNTS)를 지움(ORA-00942, 잔액 조회와 계좌 목록 500, 고객 이체는 account 계좌 확인에서 500 → api 502, commerce 정산은 transfer 계좌 잠금에서 500 → checkout 502, 거래 내역은 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F35-P",
            # 2026-10-11: commerce notification-service 를 주문 이벤트 수신자 이메일을 회원 목록에서 찾는 릴리스 1.3.0(fault-images/f16-p)으로 롤아웃(목록에 없는 이름마다 뒤에서 user-service 회원 목록 전체를 페이지 상한 100번까지 다시 읽어 user 가 CPU 한도와 풀 대기에 묻히고, 게이트웨이의 쓰기 토큰 확인이 늦어지다 500·401 로 실패, 읽기 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F16-P",
            # 2026-10-12: banking transfer-service 를 '출금 계좌당 초당 2건' 이상 거래 방지 한도를 더한 릴리스 2.4.0(fault-images/f68-r)으로 롤아웃(한도를 이름 하나의 resilience4j @RateLimiter 로 걸어 모든 계좌의 이체와 commerce 정산이 초당 2건 한 몫을 나눠 쓰고, 넘친 요청은 처리되지 않은 RequestNotPermitted 로 500 → banking 이체 502, commerce checkout 502, 합친 부하에 비례). 새 후보, 설계 강도 1단 고정 evaluation.
            "F68-R",
            # 2026-10-12: food 결제 감사 자료 내보내기 Job(payment-audit-export, mysql:8.0)이 mysqldump 기본값(--lock-tables)으로 payments, settlement_summary 를 떠 덤프 내내 표 읽기 잠금을 쥠(k8s.job 내보내기 계약, 결제 INSERT 가 메타데이터 잠금을 기다려 payment 풀 고갈과 재시작, 모든 새 주문이 결제 단계에서 502, 스키마·설정·롤아웃 변경 없음). 새 후보, 설계 강도 1단 고정 evaluation.
            "F69-R",
            # 2026-10-12: food 메뉴 표에 열을 더하는 마이그레이션(ALGORITHM=INSTANT)이 메뉴를 주문 품목과 이어 읽는 느린 판매 실적 내보내기 뒤에서 메타데이터 잠금을 기다려 그 뒤의 메뉴 읽기가 모두 줄을 섬(restaurant 풀 고갈과 재시작, 메뉴 보기와 주문 불가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F36-P",
            # 2026-10-12: commerce user 일상 롤아웃이 회전 전 DB 계정 이름(DB_USER=commerce_app)을 Secret 참조 대신 다시 넣어 새 파드가 PostgreSQL 인증에 실패해 기동 중 죽고 maxSurge 0 이라 user 가 빔(게이트웨이 토큰 확인이 연결 거부로 실패해 쓰기 500). 새 후보, 설계 강도 1단 고정 evaluation.
            "F65-P",
            # 2026-10-12: banking 정산 대사 시스템이 거래 내역 API 에서 30일치 완료 이체를 page 없이 받아 가자 transfer 가 약 210만 행을 512MiB 힙에 올려 GC 와 OutOfMemoryError 로 멈추고 liveness 재시작을 되풀이함(load.north_south 새 부하 스크립트 statement-export.js, 배포·설정·DB 변경 없음 → banking 이체 502, commerce checkout 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F70-R",
            # 2026-10-12: commerce PostgreSQL 애플리케이션 역할 commerce 의 비밀번호 유효 기한(VALID UNTIL)이 갱신 없이 지나 새 로그인만 거절되고, 여덟 서비스의 Hikari 풀이 수명(10분, 30분)대로 비어 readiness 이탈과 재시작 반복(db.account PostgreSQL 비밀번호 기한 모드 → 쓰기 500, 상품 조회 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F71-R",
            # 2026-10-12: banking 워커 tb-w2 호스트 방화벽에 Oracle 리스너(1521) 허용 목록을 넣으며 같은 노드의 banking 앱 파드(account, transfer, ledger)를 빠뜨려 Hikari 풀이 수명대로 비고 readiness 이탈(Harness 2024-09-01 재구성, host.firewall 에 Oracle 리스너 계약 추가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F72-R",
            # 2026-10-12: food 배달원 정산 시스템이 배달 목록 API 에서 배달 완료 내역을 page 없이 받아 가자 dispatch 가 약 174만 행을 기본 256MiB 힙에 올려 연속 GC 로 멈추고 liveness 재시작을 되풀이함(load.north_south 새 부하 스크립트 rider-settlement-export.js, 배포·설정·DB 변경 없음 → order 용량 확인 실패로 새 주문 503). 새 후보, 설계 강도 1단 고정 evaluation.
            "F70-P",
            # 2026-10-12: commerce 상품 표에 브랜드 열을 더하는 마이그레이션이 주문 품목에 상품을 붙여 읽는 느린 카테고리 매출 내보내기 뒤에서 ACCESS EXCLUSIVE 를 기다려 그 뒤의 products 문장이 모두 줄을 섬(product 풀 고갈과 재시작, 상품 둘러보기와 checkout 5xx). 새 후보, 설계 강도 1단 고정 evaluation.
            "F73-R",
            # 2026-10-12: banking 가맹점 입금 알림 제휴 연동이 거래 내역 API 확인 주기를 계좌당 1초로 줄이자 page=0&size=1 확인마다 transfer 가 표 전체를 세는 Page 건수 질의를 돌려 Oracle CPU 를 포화하고 transfer 풀이 묶임(load.north_south 새 부하 스크립트 settlement-arrival-poll.js, 배포·설정·DB 변경 없음 → banking 이체와 commerce checkout 간헐적 5xx). 새 후보, 설계 강도 1단 고정 evaluation.
            "F74-R",
            # 2026-10-12: food dispatch-service 만 배달원 용량 API 를 /api/deliveries/capacity 에서 /api/couriers/capacity 로 옮긴 릴리스 1.10.0(fault-images/f75-r)으로 롤아웃되고 짝 order 2.6.0 은 나가지 않아, 바뀌지 않은 order 의 용량 확인이 /api/deliveries/{id} 에 걸려 400 → 모든 새 주문 503(Stitch 2023-03-13 재구성, 기존 k8s.image release 모드에 계약 추가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F75-R",
            # 2026-10-12: commerce product-service 를 액상 상품 니코틴 함량(mg)을 응답에 더한 릴리스 1.4.0(fault-images/f76-r)으로 롤아웃, 설명에서 함량을 일치 확인 없이 읽어 함량 표기 없는 액상 상품이 든 상품 목록이 500
            "F76-R",
            # 2026-10-12: food restaurant-service 를 메뉴에 카테고리별 예상 조리 시간을 더한 릴리스 1.7.0(fault-images/f76-p)으로 롤아웃, 출시 카테고리 셋뿐인 표를 확인 없이 읽어 카테고리 4~8 가게의 메뉴가 500
            "F76-P",
            # 2026-10-12: transfer 매니페스트를 복사해 이름을 그대로 둔 원장 워커 매니페스트 적용이 살아 있는 transfer Deployment 를 원장 이미지(core-banking-ledger:latest)로 바꿔, 원장 앱이 transfer 프로브(8082)에 답하지 못하고 재시작을 되풀이해 banking 이체와 commerce checkout 이 502
            "F77-R",
            # 2026-10-12: commerce PostgreSQL 운영자가 pg_hba 의 모든 주소 네트워크 규칙을 노드 주소와 관리망만 받도록 좁히고 다시 읽혀, 같은 노드 자기 파드 주소로 붙는 여덟 서비스의 새 로그인이 'no pg_hba.conf entry for host' 로 거절되고 Hikari 풀이 수명(10분, 30분)대로 비어 readiness 이탈과 재시작 반복, 쓰기 500·상품 조회 502(Harness 2024-09-01 재구성, 기존 db.account 실행기에 PostgreSQL 접근 규칙 좁히기 모드 추가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F71-H",
            # 2026-10-12: food payment-service 를 외부 PG 결제 주소를 기본 주소와 결제 경로를 구분자 없이 이어 만드는 릴리스 1.4.0(fault-images/f79-r)으로 롤아웃, 운영 PG_API_URL 이 '/' 로 끝나지 않아 결제 요청을 만들기 전에 'Bad authority' 로 모든 결제 502, 주문 전량 502
            "F79-R",
            # 2026-10-16: banking 워커 tb-w2 의 Oracle 데이터 파일 일상 백업(systemd 유닛 oradata-backup, tar | zstd -12 --long=31)이 2 GiB 장거리 창으로 노드 남은 메모리를 거의 다 써 kubelet 이 Oracle 을 축출하거나 커널이 banking 자바 컨테이너를 OOM 으로 죽임(배포·설정 변경 없음 → banking 이체 502, commerce checkout 502, GitHub 2026-09-20 재구성, 새 실행기 host.job). 새 후보, 설계 강도 1단 고정 evaluation.
            "F80-R",
            # 2026-10-30: commerce inventory-service 를 재고 재조정 배치가 재고 행 16개를 공유 잠금(FOR SHARE)으로 쥔 채 상품마다 45일 이동 이력을 합산하는 릴리스 1.3.0(fault-images/f69-p)으로 롤아웃, 배치마다 약 45초 동안 재고 예약이 기다려 checkout 이 약 105초마다 5xx(KnowBe4 2025-10-13 재구성, 기존 k8s.image release 모드에 계약 추가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F69-P",
            # 2026-11-25: 민원 포털(civil-petition) 라우터 rt-core01 에서 운영자가 DB 포트(192.168.126.11:5432) 허용 목록 표를 넣으며 WAS 망을 빠뜨려, WAS 두 대의 DB 연결이 TCP 재설정으로 끊기고 포털 거의 모든 요청 503, 500(Harness 2024-09-01 재구성, router.config 첫 계약과 reset 판정). 새 후보, 설계 강도 1단 고정 evaluation.
            "F72-P",
            # 2026-11-25: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 root 의 python3 작업 프로세스 열둘(각 512 MiB)이 메모리를 다 써 커널 OOM 이 공유 버퍼를 RSS 로 세는 PostgreSQL 을 죽이고 systemd 가 유닛을 멈춰 포털 503, 500(Wikimedia 2017-07-28 재구성, vmhost.stress 새 모드 memprocs 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F80-P",
            # 2026-11-27: 민원 포털(civil-petition) 라우터 rt-core01 의 DB 쪽 포트 ens21 링크가 끊겨(변경 아님) DB 망이 라우터에서 빠지고 WAS 두 대의 DB 연결이 대답 없이 버려져 3초 시간 초과, 포털 거의 모든 요청 503, 500, db01 은 관제에서 함께 사라짐(Magic Pages 2026-10-20 재구성, vmlink.state 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F72-H",
            # 2026-11-27: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 sudo -u postgres psql 로 접수번호 유일 제약을 지워 조회마다 민원 표 전체를 읽고 바쁜 시간에 DB CPU 100%, 두 WAS 풀 고갈로 포털 503, 500(Chargebee 2018-03-02 재구성, vmdb.lock 새 모드 drop-index 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F81-R",
            # 2026-11-27: 민원 포털(civil-petition) 라우터 rt-core01 에서 운영자가 WAS 쪽 포트 ens20 에 송신 속도 제한(tbf)을 단위를 잘못 적어 너무 낮게 걸어 바쁜 시간에 큐가 넘치고 DB 응답과 요청이 늦어져 포털 요청이 3초 넘게 걸리거나 503, 500(Google Compute Engine 2015-03-07 재구성, router.qdisc 새 모드 operator-rate 와 첫 계약).
            "F82-R",
            # 2026-11-28: 민원 포털(civil-petition) DB 서버 db01 에서 일회성 데이터 작업이 메모리를 거의 다 쥐고 파일 캐시를 조금만 남겨 서버가 디스크 다시 읽기에 묶여 먹통(OOM 없음), 포털 503, 500, 66 하이퍼바이저 리셋으로 되살림(Wikimedia 2014-06-19 재구성, vmhost.job 새 모드 memload 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F83-R",
            # 2026-11-30: 민원 포털(civil-petition) DB 서버 db01 에서 운영자가 점검 중 sudo systemctl stop postgresql@16-main 으로 포털이 쓰는 PostgreSQL 서비스를 멈춰 5432 즉시 거부, 포털 거의 모든 요청 503, 500, 약 10분 뒤 운영자가 다시 켬(GitLab.com 2024-09-03 재구성, vm.service 기존 stop 동작에 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F80-H",
            # 2026-11-30: SMS 전용 민원 포털에서 운영자가 WAS 두 대에 앱 DB 데이터소스 설정의 낡은 판(포트 5432 → 5433, 풀 시작 값 0)을 차례로 다시 내보내고 tomcat10 을 재시작해 요청마다 DB 연결 거부로 포털 503, 500, 약 10분 뒤 백업을 되돌림(E2B 2026-06-25 재구성, vm.service 새 동작 rollout 과 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F84-R",
            # 2026-11-30: 민원 포털(civil-petition) DB 서버 db01 의 PostgreSQL 데이터 파일 시스템 /pgdata 가 백업 디렉터리에 남은 클러스터 사본으로 가득 차 PostgreSQL 이 새 쪽을 받지 못해 신청과 처리가 공간 부족으로 503, 검사점마다 PANIC 과 재시작, 약 3분 앞서 라우터 conntrack 상한을 늘린 무해한 운영자 변경이 미끼(GitLab.com 2026-11-04 재구성, vmhost.stress 새 모드 diskfull, router.config 미끼 계약, 다른 VM 동반 수단). 새 후보, 설계 강도 1단 고정 evaluation.
            "F85-R",
            # 2026-12-08: 민원 포털(civil-petition) DB 서버 db01 에서 감사 자료 내보내기 작업이 민원 표 다섯에 SHARE 잠금을 잡은 채 xz 로 약 15분 내보내 신청과 처리가 풀 연결을 쥔 채 기다리고 두 WAS 풀이 차 포털 503, 500(KnowBe4 2025-10-13 재구성, vmdb.lock 새 모드 export 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F86-R",
            # 2026-12-08: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 PostgreSQL 접속 허용 규칙(pg_hba.conf)의 앱 계정 줄을 업무망 전체에서 wassvr01 한 대 주소로 좁히고 재시작해 wassvr02 의 연결만 거부, 포털 요청 절반쯤 503, 500(Harness 2024-09-01 재구성, vm.service 기존 config 동작에 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F87-R",
            # 2026-12-08: 민원 포털(civil-petition) 웹 서버 web01 에서 운영자가 Apache 의 /petition/ 프록시 대상을 WAS 두 대 균형기에서 서버 없는 주소 192.168.125.10:8080 으로 바꾸고 재시작해 포털 요청이 모두 web01 의 503(GitHub 2026-03-05 재구성, vm.service 기존 config 동작에 web01 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F39-P",
            # 2026-12-08: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 처리 이력 표 재적재를 마무리하며 낡은 덤프의 시퀀스 맞춤 줄(sudo -u postgres psql, SELECT pg_catalog.setval)을 실행해 petition_history 키 생성기가 가장 최근 키보다 약 10만 뒤로 가고, 민원 신청과 담당자 처리가 모두 기본 키 위반으로 503(RevenueCat 2022-11-23 재구성, vmdb.lock 새 모드 sequence-rewind 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F88-R",
            # 2026-12-08: 민원 포털(civil-petition) DB 서버 db01 에서 운영자가 DB 자격 증명 회전의 옛 계정 퇴역 단계를 포털이 옮기기 전에 실행(sudo -u postgres psql, ALTER ROLE petition_app NOLOGIN 과 그 계정 세션 pg_terminate_backend)해 두 WAS 풀이 다시 여는 연결마다 'not permitted to log in' 으로 거절되어 포털 거의 모든 요청 503, 500(Harness 2026-01-08 재구성, vmdb.lock 새 모드 login-disable 과 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F89-R",
            # 2026-12-08: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 다음 릴리스의 스키마 단계를 WAR 보다 먼저 적용(sudo -u postgres psql, ALTER TABLE petition RENAME COLUMN category TO petition_type)해 지금 도는 WAR 의 접수번호 조회와 민원 신청이 없는 열로 503(Onfido 2024-10-18 재구성, vmdb.lock 새 모드 column-rename 과 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F90-R",
            # 2026-12-08: 민원 포털(civil-petition) DB 서버 db01 에서 운영자의 SQL 세션이 인스턴스 설정 default_transaction_read_only 를 on 으로 써 넣고 다시 읽혀(sudo -u postgres psql, ALTER SYSTEM SET 과 SELECT pg_reload_conf()) 모든 세션이 읽기 전용이 되어 민원 신청과 담당자 처리만 몇 ms 안에 503(Vapi 2025-01-21 재구성, F38-R 의 PostgreSQL 판, vmdb.lock 새 모드 read-only-default 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F38-P",
            # 2026-12-09: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 통계 자료 내보내기가 민원 표를 읽는(ACCESS SHARE) 동안 운영자가 같은 표에 열을 더하는 마이그레이션(sudo systemd-run ... psql, ALTER TABLE petition ADD COLUMN reply_channel)을 lock_timeout 없이 띄워 ALTER 가 기다리고 민원 표 문장이 모두 그 뒤에 줄을 서 두 풀이 차고 포털 5xx(Honeycomb 2024-08-06 재구성, F66-R 의 VM 판, vmdb.lock 새 모드 migration-queue 와 첫 계약)
            "F92-R",
            # 2026-12-09: 민원 포털(civil-petition)에서 운영자가 두 WAS 의 Tomcat 전역 web.xml 에 클라이언트 주소 기준 요청 한도 필터(RateLimitFilter, 1분 100회, 503)를 차례로 켜 WAS 로 오는 요청이 모두 web01 주소 하나라 포털 요청 대부분이 503(PostHog 2025-10-24 재구성, F55-R 의 VM 설정 배포 판, vm.service 새 동작 rollout-add 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F55-P",
            # 2026-12-09: SMS 전용 민원 포털(civil-petition-sms) 웹 서버 websvr01 에서 운영자가 Apache 균형기 줄에 failonstatus=404 forcerecovery=Off 를 넣어 앱의 정상 404 마다 WAS 가 30초씩 빠지고 둘 다 빠진 동안 웹 서버가 포털 요청에 바로 503(Spreedly 2022-03-28 재구성, F64-R 의 VM 웹 서버 판, vm.service 기존 동작 config 에 websvr01 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F94-R",
            # 2026-12-09: 민원 포털(civil-petition) 라우터 rt-core01 에서 운영자가 점검 작업 중 WAS 쪽 인터페이스 ens20 을 관리상 내려(sudo ip link set dev ens20 down) WAS 망 경로가 사라지고 web01 Apache 균형기가 두 WAS 에 닿지 못해 포털 요청 대부분이 5xx, 두 WAS 는 관제에서도 사라짐(Meta 2021-10-04 재구성, router.config 에 선택 키 links 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F95-R",
            # 2026-12-10: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 다른 DB 에 돌리려던 마이그레이션의 첫 단계로 부서 표를 외래 키와 함께 지워(DROP TABLE department CASCADE) 부서 이름을 붙이는 접수번호 조회와 부서별 통계가 503(Resend 2024-02-21 재구성, F35-H 의 VM 판, vmdb.lock 새 모드 table-drop 과 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F96-R",
            # 2026-12-10: 민원 포털(civil-petition) DB 서버 db01 에서 운영자가 처리 이력 표에 색인을 더하는 온라인 백필을 손으로 시작했다가 취소하며 정리 단계에서 그림자 표 대신 살아 있는 표를 보류 이름으로 옮겨(sudo -u postgres psql, ALTER TABLE petition_history RENAME TO _petition_history_old) 민원 신청과 담당자 처리가 없는 relation 으로 503(GitHub 2026-07-24 재구성, F48-P 의 VM 판, vmdb.lock 새 모드 backfill-cancel 과 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F97-R",
            # 2026-12-11: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 PostgreSQL TLS 인증서를 새 쌍으로 손으로 바꾸며 개인 키를 root 만 읽게 두고 재시작해 PostgreSQL 이 다시 뜨지 못하고 두 WAS 연결이 모두 거부, 포털 503, 500(Open Build Service 2023-02-23 재구성, vm.service 새 동작 certificate 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F98-R",
            # 2026-12-12: 민원 포털(civil-petition) DB 서버 db01 에서 운영자가 민원 표 재적재를 마무리하며 낡은 덤프의 시퀀스 맞춤 줄(sudo -u postgres psql, SELECT pg_catalog.setval('public.petition_petition_id_seq', <가장 최근 키 - 100000>, true))을 실행해 민원 신청만 petition_pkey 위반으로 503(RevenueCat 2022-11-23 재구성, F88-R 의 T 판, vmdb.lock 기존 모드 sequence-rewind 의 둘째 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F88-P",
            # 2026-12-12: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 앱 계정 표 권한을 선언된 정의대로 정합화하는데 정의에 부서 표가 빠져(sudo -u postgres psql, REVOKE ALL ON ALL TABLES IN SCHEMA public FROM petition_app; GRANT SELECT, INSERT, UPDATE, DELETE ON <표 아홉> TO petition_app) 접수번호 조회, 부서별 통계, 민원 신청이 'permission denied for table department' 로 503(Inngest 2026-07-16 재구성, F96-R 과 같은 증상 다른 원인, vmdb.lock 새 모드 grant-reconcile 과 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F96-H",
            # 2026-12-21: 민원 포털(civil-petition) DB 서버 db01 에서 이관 자료 중복 대조 작업(유닛 legacy-import-match)이 작업자 200 으로 PostgreSQL 연결 자리를 다 써 두 WAS 풀이 새 연결을 열지 못하고 포털 요청의 큰 몫이 5xx(트랜잭션 밖 경로는 503)(GitHub 2026-10-06 재구성, vmdb.workload 새 모드 slot-fill)
            "F86-H",
            # 2026-12-21: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 F86-H 와 같은 이관 자료 중복 대조 작업(유닛 legacy-import-match)이 작업자 200 으로 PostgreSQL 연결 자리를 다 써 두 WAS 풀이 새 연결을 열지 못하고 포털 요청의 큰 몫이 5xx(트랜잭션 밖 경로는 503)(GitHub 2026-10-06 재구성, F86-H 의 S 판, vmdb.workload slot-fill 둘째 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F86-P",
            # 2026-12-22: 민원 포털(civil-petition) 웹 서버 web01 에서 운영자가 Apache /petition/ 균형기 줄의 timeout=30 자리에 failonstatus=404 forcerecovery=Off 를 넣어 앱의 정상 404 마다 WAS 가 30초씩 빠지고 두 WAS 가 함께 빠진 동안 포털 요청이 바로 503(Spreedly 2022-03-28 재구성, F94-R 의 T 판, vm.service 기존 동작 config 에 web01 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F94-P",
            # 2026-12-22: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 점검 중 다른 작업 유닛을 멈추려다 sudo systemctl stop postgresql@16-main 을 쳐 포털이 쓰는 PostgreSQL 을 멈추고 두 WAS 가 연결 거부로 5xx(GitLab.com 2024-09-03 재구성, F80-H 의 S 판, vm.service 기존 동작 stop 에 dbsvr01 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F80-Q",
            # 2026-12-23: SMS 전용 민원 포털(civil-petition-sms) 웹 서버 websvr01 에서 운영자가 Apache /petition/ 프록시 대상을 두 WAS 균형기에서 업무망의 서버 없는 주소 192.168.131.10:8080 으로 바꿔 재시작해 포털 요청이 모두 websvr01 의 503(GitHub 2026-03-05 재구성, F39-P 의 S 판, vm.service 기존 동작 config 에 websvr01 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F39-Q",
            },
        )
        self.assertEqual(
            self.controllers["live_scenario_ids"],
            [
                "F01-R", "F01-H", "F06-R", "F07-H", "F08-H", "F11-R", "F04-R", "F12-H",
                "F05-R", "F05-H", "F08-P", "F01-P", "F08-G", "F15-G",
                "F06-H", "F05-P", "F15-T1", "F17-R", "F18-P", "F19-P", "F19-S",
                "F16-H", "F20-R", "F25-H", "F23-R",
                # 2026-07-28 복귀: 앱의 Thread.sleep 자백을 실제 결함으로 교체했다.
                "F03-H",
                # 2026-07-28 신규: food 429 경로는 앱에 이미 완결돼 있었고,
                # 막고 있던 것은 429를 세는 관측(business_429_rate) 부재였다.
                "F06-P",
                # 2026-07-28 신규: 스토리지 포화 3종 — 2026-08-06 F02-H는 인과 부재
                # 실측 확정으로 parked(0804 #24).
                "F10-H",
                # 2026-07-28 신규: 복합 자원 고갈. 배치 고정으로 원 전제(공용 노드)가
                # 사라져 CPU+메모리 동시 압박으로 재정의했다.
                "F15-P",
                # 2026-07-28 신규였던 Tomcat 스레드풀 포화 짝(F21-Q·F21-P)은
                # 2026-08-06 parked — 무딘 레버가 slow-not-failed를 못 만든다(0804 #27~28).
                # 2026-07-28 복귀: 07-27에 parked된 두 건. success가 스스로 참인
                # 조건들로 채워져 있었고, 감별 신호는 없다고 판단됐지만 실은
                # 있었다 — GC는 재는 방법이, 스로틀은 대상이 없었을 뿐이다.
                "F09-H", "F09-P",
                # 2026-07-28: 배선 4항 중 둘은 이미 돼 있었고, 원장 역분개는
                # 주입 금액을 잔액의 0.3%로 낮춰 오염 자체를 없앴다.
                "F17-P",
                # 2026-07-28: relay 정지의 commerce 정합판(F18-P의 쌍). 앱은 손대지
                # 않았다 — OutboxRelay는 이미 @ConditionalOnProperty로 꺼지고,
                # 없던 것은 order_schema의 미발행 outbox를 세는 관측뿐이었다.
                "F04-H",
            # 2026-07-29: 두 도메인 동시/순차 복합. food arm의 429는 외부 PG mock에서
            # 오는 것이라 F06-P 표면 그대로이고, commerce arm은 부하를 food에 내주므로
            # baseline만으로 측정되도록 테이블 락으로 규모를 맞췄다.
            "F15-H",
            # 2026-07-29: 원장 테이블 READ ONLY. 삼킴 + 자동 ack = 영구 유실은 이미
            # 코드에 있었고, 없던 것은 그것을 발화시킬 쓰기 실패였다.
            "F14-P",
            # 2026-10-08: F10-P, F15-R, F15-T2, F20-Q 폐기(정상 녹화 없음, 사용자 결정)로 이 목록에서 뺐다.
            # 2026-10-08: food payment JSON 명명 규칙 설정 배포. 첫 시험 실행을 위해 ready + calibration.
            # 2026-10-08: 같은 날 F30-R 을 lenient 1단 고정 evaluation 으로 바꿨다(수명주기 결정). 라이브 소속과 순서는 그대로다.
            "F30-R",
            # 2026-10-08: food dispatch 배차 한도 설정 배포(설정 오배포). 새 후보, 설계 강도 1단 고정 evaluation.
            "F32-R",
            # 2026-10-08: food dispatches 인덱스 제거(느린 쿼리). 새 후보, 설계 강도 1단 고정 evaluation.
            "F33-R",
            # 2026-10-08: banking Oracle 애플리케이션 계정 잠금(자격 증명 회전 실수). 새 후보, 설계 강도 1단 고정 evaluation.
            "F35-R",
            # 2026-10-08: food restaurants 열 이름 변경 마이그레이션(스키마와 ORM 형식 불일치). 새 후보, 설계 강도 1단 고정 evaluation.
            "F36-R",
            # 2026-10-08: banking api 파드 DNS 정책을 노드 resolver 로 바꾸는 배포(이름 해석 실패). 새 후보, 설계 강도 1단 고정 evaluation.
            "F37-R",
            # 2026-10-08: food MySQL 인스턴스 전체 read_only(운영 세션의 설정 실수로 모든 쓰기 거절). 새 후보, 설계 강도 1단 고정 evaluation.
            "F38-R",
            # 2026-10-08: banking account 의 이체 하류 주소를 다른 내부 호스트로 덮어쓰는 설정 배포(잘못된 호스트로 연결 시간 초과). 새 후보, 설계 강도 1단 고정 evaluation.
            "F39-R",
            # 2026-10-09: commerce pricing 프로모션 행의 할인율 오입력(10%→100.00)과 pricing 재시작으로 모든 checkout 견적 0 원, 은행이 정산 이체 거절. 새 후보, 설계 강도 1단 고정 evaluation.
            "F40-R",
            # 2026-10-09: banking transfer 를 노드에 없는 릴리스 이미지 태그로 롤아웃(maxSurge 0 이라 옛 파드가 먼저 내려가고 새 파드는 ErrImageNeverPull). 새 후보, 설계 강도 1단 고정 evaluation.
            "F17-H",
            # 2026-10-09: food dispatch 가 JSON 숫자를 문자열로 쓰게 하는 직렬화 설정 배포(값 형식 불일치로 order 의 용량 응답 캐스트 실패). 새 후보, 설계 강도 1단 고정 evaluation.
            "F32-H",
            # 2026-10-09: commerce auth_tokens 인덱스 교체 마이그레이션이 동시 재생성을 INVALID 로 남긴 채 옛 인덱스를 지움(토큰 확인 전수 스캔, PostgreSQL 포화). 새 후보, 설계 강도 1단 고정 evaluation.
            "F33-P",
            # 2026-10-09: banking account-service 를 메모리가 새는 릴리스 1.3.0(fault-images/f41-r 패치로 만든 별도 태그)으로 롤아웃(힙이 몇 분마다 차서 OutOfMemoryError, liveness 재시작이 되풀이). 새 후보, 설계 강도 1단 고정 evaluation.
            "F41-R",
            # 2026-10-09: banking transfer-service 를 이체마다 transfers 를 전수 스캔하는 일일 한도 질의가 든 릴리스 2.2.0(fault-images/f42-r)으로 롤아웃(공유 Oracle 2 CPU 포화). 새 후보, 설계 강도 1단 고정 evaluation.
            "F42-R",
            # 2026-10-09: commerce cart-service 를 담기마다 DB 연결을 빌려 돌려주지 않는 릴리스 1.2.0(fault-images/f43-r)으로 롤아웃(cart Hikari 풀 고갈, health 실패, 재시작 반복). 새 후보, 설계 강도 1단 고정 evaluation.
            "F43-R",
            # 2026-10-09: food 워커 tb-w3 호스트 방화벽에 restaurant API(8081) 허용 목록을 넣으며 같은 노드의 order 파드 대역을 빠뜨림(Harness 2024-09-01 재구성, 새 실행기 host.firewall). 새 후보, 설계 강도 1단 고정 evaluation.
            "F44-R",
            # 2026-10-09: banking 워커 tb-w2 호스트 방화벽에 transfer API(8082) 허용 목록을 넣으며 다른 노드 tb-w1 의 commerce 파드 대역(정산 이체 호출자 payment)을 빠뜨림(Central 1 2025-04-09 재구성, host.firewall 에 다른 노드 호출자 계약 추가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F44-P",
            # 2026-10-09: banking api-service 를 이체마다 account 의 활성 계좌 목록 전체(페이지 약 49번)를 뒤에서 다시 읽는 릴리스 1.4.0(fault-images/f47-r)으로 롤아웃(account CPU 한도 포화, 잔액 조회 초 단위, 이체 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F47-R",
            # 2026-10-09: food 인기 메뉴 집계 표를 취소된 인덱스 백필이 치움(MySQL 1146, 인기 메뉴만 500). 새 후보, 설계 강도 1단 고정 evaluation.
            "F48-R",
            # 2026-10-09: food restaurant-service 를 가게 상세 응답의 status 를 문자열에서 {code, label} 객체로 바꾼 릴리스 1.4.0(fault-images/f49-r)으로 롤아웃(restaurant 200, order 해석 실패로 주문 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F49-R",
            # 2026-10-09: food dispatch-service 를 배달 목록에 전체 건수(X-Total-Count)를 더한 릴리스 1.6.0(fault-images/f33-h)으로 롤아웃(목록마다 끝난 배차 약 174만 행 COUNT, MySQL 포화, dispatch 풀 고갈로 주문 503). 새 후보, 설계 강도 1단 고정 evaluation.
            "F33-H",
            # 2026-10-09: food order-service 를 시각 표기를 yyyy-MM-dd HH:mm:ss 로 바꾸고 하류 호출에도 같은 ObjectMapper 를 쓰게 한 릴리스 2.3.0(fault-images/f49-h)으로 롤아웃(dispatch 는 200, order 가 배차 응답의 ISO 시각을 못 읽어 주문 503). 새 후보, 설계 강도 1단 고정 evaluation.
            "F49-H",
            # 2026-10-09: banking 네임스페이스에 사용량(4928Mi)보다 작은 메모리 할당량(ResourceQuota compute-resources, requests.memory 4Gi)을 건 뒤 transfer 일상 재배포의 새 파드가 exceeded quota 로 거절됨(transfer 파드 없음, 이체와 commerce 정산 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F50-R",
            # 2026-10-09: food 주문 이벤트 outbox 표(order_outbox_events)를 취소된 인덱스 백필이 치움(MySQL 1146, 주문 생성이 outbox 기록에서 되돌려져 전량 500). 새 후보, 설계 강도 1단 고정 evaluation.
            "F48-P",
            # 2026-10-09: 운영자의 용량 명령 입력이 잘못되어 banking account-service Deployment 가 replicas 0(kubectl scale), account 파드가 없어 잔액 조회, 계좌 목록, 이체 502(거래 내역, commerce 정산 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F51-R",
            # 2026-10-10: food dispatch-service 를 같은 주문의 중복 배차 확인을 더한 릴리스 1.7.0(fault-images/f43-p)으로 롤아웃(확인이 배차 요청마다 풀 연결을 빌려 중복일 때만 돌려줘 Hikari 풀 10 이 배차 약 10건 만에 고갈, MySQL 은 한가함, 주문 503). 새 후보, 설계 강도 1단 고정 evaluation.
            "F43-P",
            # 2026-10-10: banking transfer-service 를 원 단위 정수 금액 검증을 더한 릴리스 2.3.0(fault-images/f40-h)으로 롤아웃(검증이 값이 아니라 표기 자릿수로 판정해 소수 둘째 자리까지 적힌 commerce 정산 이체를 400 으로 거절, checkout 502, banking 자체 정수 이체는 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F40-H",
            # 2026-10-10: banking 워커 tb-w2 의 이미지 보존 정리가 레지스트리 다이제스트 없는 banking 앱 이미지를 지운 뒤 transfer 일상 재배포의 새 파드가 ErrImageNeverPull(transfer 파드 없음, 이체와 commerce 정산 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F52-R",
            # 2026-10-10: food MySQL fooddelivery.orders 를 운영을 가리킨 로컬 마이그레이션이 지움(MySQL 1146, 주문 생성이 첫 주문 INSERT 에서 전량 500, 배차, 결제 전). 새 후보, 설계 강도 1단 고정 evaluation.
            "F53-R",
            # 2026-10-10: food MySQL fooddelivery.payments 를 운영을 가리킨 로컬 마이그레이션이 지움(MySQL 1146, payment 가 결제 INSERT 에서 500, order 가 배차 뒤 결제 단계에서 전량 502, PG 미호출). 새 후보, 설계 강도 1단 고정 evaluation.
            "F53-P",
            # 2026-10-10: food restaurant-service 를 인기 메뉴를 주문 원장에서 바로 세는 릴리스 1.5.0(fault-images/f42-p)으로 롤아웃(인기 메뉴 요청마다 가게 한 곳의 주문 품목 수만 행 조인 집계, MySQL 포화, restaurant 풀 고갈로 가게 조회와 주문 실패). 새 후보, 설계 강도 1단 고정 evaluation.
            "F42-P",
            # 2026-10-10: banking Oracle BANKING.TRANSFERS 를 운영을 가리킨 로컬 마이그레이션이 지움(같은 스키마 안 이름 바꾸기, 이체 INSERT ORA-04043, 거래 내역 ORA-00942, account, api 502, commerce 정산 502, 잔액 조회 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F35-H",
            # 2026-10-10: food MySQL fooddelivery.dispatches 를 운영을 가리킨 로컬 마이그레이션이 지움(MySQL 1146, dispatch 의 배달원 용량 확인 500, order 가 주문 저장 전에 전량 503, 주문 행, 배차, 결제 없음). 새 후보, 설계 강도 1단 고정 evaluation.
            "F32-P",
            # 2026-10-10: banking Oracle 애플리케이션 계정 BANKING 에 호출당 논리 읽기 한도(30000) 프로필을 붙임(거래 내역 건수 질의가 ORA-02395 로 끊겨 api 502, 이체와 commerce 정산 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F54-R",
            # 2026-10-10: food payment-service 를 결제 응답의 id 를 숫자에서 외부 결제 키 문자열로 바꾼 릴리스 1.3.0(fault-images/f49-p)으로 롤아웃(payment 200, order 해석 실패로 주문 502 롤백, 승인 결제만 남음). 새 후보, 설계 강도 1단 고정 evaluation.
            "F49-P",
            # 2026-10-10: food dispatch-service 를 배달 API 에 요청 IP 기준 클라이언트별 요청 한도를 더한 릴리스 1.8.0(fault-images/f55-r)으로 롤아웃(호출자가 order 파드와 노드 주소 하나씩뿐이라 한도가 사실상 모든 요청에 걸려 429, order 가 503 으로 주문 거절, dispatch 는 Ready). 새 후보, 설계 강도 1단 고정 evaluation.
            "F55-R",
            # 2026-10-10: banking 운영자의 해지 계좌 정리가 잘못된 id 목록을 받아 Oracle BANKING.ACCOUNTS 에서 commerce 정산 계좌 두 행(commerce-settlement, commerce-merchant)을 지움(정산 이체마다 transfer 400 'Account not found: commerce-merchant', payment 502, checkout 502, banking 자신의 거래 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F56-R",
            # 2026-10-10: banking account-service 를 잔액 조회에 마지막 이체 시각 헤더를 더한 릴리스 1.4.0(fault-images/f51-h)으로 롤아웃(새 조회가 트랜잭션 밖에서 빌린 Hikari 연결을 돌려주지 않아 잔액 조회 약 10건 만에 풀 active=10 으로 굳고 readiness 이탈, 잔액 조회, 계좌 목록, 이체 500, 502, 거래 내역과 commerce 정산 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F51-H",
            # 2026-10-10: banking Oracle BANKING.TRANSFERS 를 옮긴 표 이전이 identity 생성기 상태를 옮기지 않아 생성기가 표보다 40만 키 뒤에서 다시 시작(db.ddl Oracle identity 되감기, 새 이체 INSERT 가 기본 키 ORA-00001 로 실패, account, api 502, commerce 정산 502, 거래 내역과 잔액 조회 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F57-R",
            # 2026-10-10: commerce PostgreSQL product_schema.products 를 운영을 가리킨 로컬 마이그레이션이 지움(db.ddl PostgreSQL 표 지우기, 기록되지 않는 세션이 public 으로 옮기고 옮긴 표와 인덱스의 통계 카운터를 0 으로, 상품 조회 42P01, 둘러보기 500, checkout 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F23-P",
            # 2026-10-10: food order-service 를 최소 주문 금액 검사를 더한 릴리스 2.5.0(fault-images/f58-r)으로 롤아웃(새 검사가 주문마다 읽는 정책값 order.policy.minimum-amount 가 릴리스의 개발 프로필 파일에만 있고 운영 설정에 없어 IllegalStateException, 주문 생성 전량 500, 하류 호출 없음, order Ready). 새 후보, 설계 강도 1단 고정 evaluation.
            "F58-R",
            # 2026-10-10: food 알림 쪽 보관소 백필 Job(notify-delivery-backfill, 워커 12)이 dispatch 배달 목록을 offset 페이지로 끝까지 읽어 깊은 페이지마다 MySQL 이 앞선 끝난 배달을 모두 읽음(k8s.job, dispatch Hikari 고갈과 MySQL 포화, 용량 확인 500, 주문 503, 롤아웃·설정·인덱스 변경 없음). 새 후보, 설계 강도 1단 고정 evaluation.
            "F59-R",
            # 2026-10-10: banking 원장 쪽 계좌 명세서 백필 Job(ledger-statement-backfill, 워커 48)이 계좌마다 transfer 이체 내역을 페이지 500 으로 끝까지 읽어 호출마다 Oracle 이 transfers 전수 스캔(k8s.job, transfer Hikari 고갈, 이체 500, api 502, commerce 정산 실패, 롤아웃·설정·인덱스 변경 없음). 새 후보, 설계 강도 1단 고정 evaluation.
            "F59-P",
            # 2026-10-10: food restaurant-service 를 지역 영업 일시 중지를 더한 릴리스 1.6.0(fault-images/f36-h)으로 롤아웃(가게 상세가 요청마다 읽는 정책값 restaurant.policy.paused-regions 가 릴리스의 개발 프로필 파일에만 있고 운영 설정에 없어 IllegalStateException, 가게 상세 전량 500, order 주문 502, restaurant Ready). 새 후보, 설계 강도 1단 고정 evaluation.
            "F36-H",
            # 2026-10-10: banking account-service 를 관리 끝점을 정리한 릴리스 1.5.0(fault-images/f41-h)으로 롤아웃(헬스 하위 그룹을 꺼 매니페스트 liveness /actuator/health/liveness 가 404, 멀쩡한 컨테이너가 재시작을 되풀이해 잔액 조회 nginx 502, 이체 api 502)
            "F41-H",
            # 2026-10-10: food MySQL fooddelivery.dispatch_events 에 외래 키를 ALGORITHM, LOCK 없이 더하는 정합성 보강 마이그레이션(MySQL 이 표를 복사하며 dispatch_events 와 부모 dispatches 쓰기가 메타데이터 잠금 대기, dispatch 풀 고갈과 재시작, 주문 503, 복사가 끝나면 스스로 회복). 새 후보, 설계 강도 1단 고정 evaluation.
            "F60-R",
            # 2026-10-11: commerce PostgreSQL 을 새 인스턴스로 옮긴 이전이 inventory_schema.inventory_movements 의 id 시퀀스 상태를 옮기지 않아 시퀀스가 표보다 10만 키 뒤에서 다시 시작(db.ddl PostgreSQL 시퀀스 되감기: 옛 쪽 읽기 전용 기본값과 앱 세션 끊기로 약 6초 쓰기 25006, 잠금 아래 키 구간 확인 뒤 setval, 읽기 전용 해제와 다시 끊기, 표 통계는 그대로, 재고 예약 INSERT 가 기본 키 23505 로 실패, product 500, checkout 502, 둘러보기와 재고 조회 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F57-P",
            # 2026-10-11: banking api-service 를 처리 마감 시간을 더한 릴리스 1.5.0(fault-images/f63-r)으로 롤아웃(요청마다 Executors.newFixedThreadPool(1) 을 만들고 닫지 않아 멈춘 스레드가 쌓여 컨테이너 메모리 한도에서 OOM 재시작 반복, 이체와 거래 내역 502).
            "F63-R",
            # 2026-10-11: commerce api-gateway 설정 롤아웃이 order 라우트 서킷브레이커에 checkout 정상 지연보다 낮은 느린 호출 임계(30ms)를 켜 멀쩡한 order 앞에서 서킷이 계속 열림. 새 후보, 설계 강도 1단 고정 evaluation.
            "F64-R",
            # 2026-10-11: banking transfer 일상 롤아웃이 낡은 DB 연결 서비스 이름(DB_SERVICE=XEPDB1)을 다시 넣어 새 파드가 ORA-12514 로 Oracle 에 붙지 못하고 maxSurge 0 이라 transfer 가 빔(이체·거래 내역·commerce 정산 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F65-R",
            # 2026-10-11: commerce 회원 표에 열을 더하는 마이그레이션이 같은 표를 읽는 느린 내보내기 질의 뒤에서 ACCESS EXCLUSIVE 를 기다려 그 뒤의 회원 표 질의가 모두 줄을 섬(토큰 확인이 user 풀을 채워 인가된 쓰기 500). 새 후보, 설계 강도 1단 고정 evaluation.
            "F66-R",
            # 2026-10-11: banking api 설정 롤아웃이 거래 내역 서킷브레이커(transferClient)에 거래 내역 정상 지연(약 240~250ms)보다 낮은 느린 호출 임계(100ms)를 켜 멀쩡한 transfer 앞에서 서킷이 계속 열림. 새 후보, 설계 강도 1단 고정 evaluation.
            "F64-P",
            # 2026-10-11: commerce 재고 이벤트 outbox 표에 열을 더하는 마이그레이션이 같은 표를 읽는 느린 이벤트 내보내기 뒤에서 ACCESS EXCLUSIVE 를 기다려 그 뒤의 outbox INSERT 가 모두 줄을 섬(재고 예약이 재고 행 잠금과 연결을 쥔 채 멈춰 inventory 풀 고갈, 상품 조회와 checkout 실패). 새 후보, 설계 강도 1단 고정 evaluation.
            "F66-P",
            # 2026-10-11: food 배차 표에 열을 더하는 마이그레이션(ALGORITHM=INSTANT)이 같은 표의 느린 내보내기 뒤에서 메타데이터 잠금을 기다려 그 뒤의 배차 표 질의가 모두 줄을 섬(dispatch 풀 고갈과 재시작, 모든 새 주문 503). 새 후보, 설계 강도 1단 고정 evaluation.
            "F60-H",
            # 2026-10-11: food MySQL 애플리케이션 계정 fooddelivery 에 시간당 쓰기 한도(MAX_UPDATES_PER_HOUR 500)를 걸음(연결이 바뀌는 대로 공유 카운터가 다 쓰여 주문 저장이 1226 으로 500, 읽기와 파드는 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F54-P",
            # 2026-10-11: food 재배차 정정 작업이 주문 id 목록 없이 기간 조건(최근 4시간)만으로 실행되어 fooddelivery.dispatches 의 끝난 배차 수천 행을 배정 중으로 되돌려 배달원 용량(2000)이 가득 차고 모든 새 주문이 503(dispatch, order, MySQL 은 Ready, 설정 그대로). 새 후보, 설계 강도 1단 고정 evaluation.
            "F51-P",
            # 2026-10-11: banking account-service 를 이체 접수 응답을 정비한 릴리스 1.6.0(fault-images/f39-h)으로 롤아웃(POST /api/accounts/transfer 응답의 status 가 {code, label} 객체가 되어 account 와 transfer 는 이체를 실행하고 200 인데 api 가 공용 TransferResponse 로 읽지 못해 api 를 거치는 이체 전량 502, 잔액 조회와 commerce 정산 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F39-H",
            # 2026-10-11: food dispatch-service 를 배달 조회 처리 마감 시간을 더한 릴리스 1.9.0(fault-images/f63-p)으로 롤아웃(배달 목록, 상세 조회마다 스레드 하나짜리 풀을 만들고 닫지 않아 요청마다 멈춘 비데몬 스레드가 남고, dispatch 컨테이너가 메모리 한도 1Gi 에서 커널 OOM 으로 죽고 다시 뜨기를 되풀이하며, 그 구간마다 order 의 배달원 용량 확인이 연결 거부로 끝나 주문 503. order, restaurant, MySQL 은 그대로). 새 후보, 설계 강도 1단 고정 evaluation.
            "F63-P",
            # 2026-10-11: 운영자가 공간을 되찾으려고 commerce 의 가장 큰 두 표 payment_logs, shipment_events 에 VACUUM (FULL) 을 트래픽 중에 나란히 돌려 다시 쓰는 내내 ACCESS EXCLUSIVE 를 쥠(결제마다 쓰는 payment_logs INSERT 가 기다려 payment 풀이 차고 order 결제 호출이 시간 초과 끝에 서킷 502, checkout 실패. 상품 둘러보기와 payments 표는 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F67-R",
            # 2026-10-11: banking api-service 를 1회 이체 한도 확인을 더한 릴리스 1.6.0(fault-images/f37-h)으로 롤아웃(한도값을 이체마다 Environment.getRequiredProperty 로 읽는데 값이 개발 프로필 파일에만 있어 운영에서 Required key 예외, api 가 Ready 인 채 모든 이체 접수 500, 거래 내역과 잔액 조회 정상).
            "F37-H",
            # 2026-10-11: food 결제 표에 열을 더하는 마이그레이션(ALGORITHM=INSTANT)이 같은 표의 느린 내보내기 뒤에서 메타데이터 잠금을 기다려 그 뒤의 결제 표 질의가 모두 줄을 섬(payment 풀 고갈과 재시작, 모든 새 주문이 결제 단계에서 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F53-H",
            # 2026-10-11: commerce 주문 품목 표에 열을 더하는 마이그레이션이 같은 표의 느린 매출 내보내기 뒤에서 ACCESS EXCLUSIVE 를 기다려 그 뒤의 order_items 문장이 모두 줄을 섬(checkout 마다 품목 INSERT 가 결제 전에 order 연결을 쥔 채 멈춰 order 풀 고갈과 재시작, checkout 5xx). 새 후보, 설계 강도 1단 고정 evaluation.
            "F67-H",
            # 2026-10-11: food 배차 이벤트 outbox 표(dispatch_outbox_events)를 취소된 인덱스 백필이 치움(MySQL 1146, dispatch 가 outbox 기록 실패를 'non-critical' 로 잡지만 배차 트랜잭션이 rollback-only 라 커밋에서 되돌려져 500, 모든 새 주문 503). 새 후보, 설계 강도 1단 고정 evaluation.
            "F60-P",
            # 2026-10-11: 운영을 가리킨 로컬 마이그레이션이 banking Oracle 계좌 표(ACCOUNTS)를 지움(ORA-00942, 잔액 조회와 계좌 목록 500, 고객 이체는 account 계좌 확인에서 500 → api 502, commerce 정산은 transfer 계좌 잠금에서 500 → checkout 502, 거래 내역은 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F35-P",
            # 2026-10-11: commerce notification-service 를 주문 이벤트 수신자 이메일을 회원 목록에서 찾는 릴리스 1.3.0(fault-images/f16-p)으로 롤아웃(목록에 없는 이름마다 뒤에서 user-service 회원 목록 전체를 페이지 상한 100번까지 다시 읽어 user 가 CPU 한도와 풀 대기에 묻히고, 게이트웨이의 쓰기 토큰 확인이 늦어지다 500·401 로 실패, 읽기 정상). 새 후보, 설계 강도 1단 고정 evaluation.
            "F16-P",
            # 2026-10-12: banking transfer-service 를 '출금 계좌당 초당 2건' 이상 거래 방지 한도를 더한 릴리스 2.4.0(fault-images/f68-r)으로 롤아웃(한도를 이름 하나의 resilience4j @RateLimiter 로 걸어 모든 계좌의 이체와 commerce 정산이 초당 2건 한 몫을 나눠 쓰고, 넘친 요청은 처리되지 않은 RequestNotPermitted 로 500 → banking 이체 502, commerce checkout 502, 합친 부하에 비례). 새 후보, 설계 강도 1단 고정 evaluation.
            "F68-R",
            # 2026-10-12: food 결제 감사 자료 내보내기 Job(payment-audit-export, mysql:8.0)이 mysqldump 기본값(--lock-tables)으로 payments, settlement_summary 를 떠 덤프 내내 표 읽기 잠금을 쥠(k8s.job 내보내기 계약, 결제 INSERT 가 메타데이터 잠금을 기다려 payment 풀 고갈과 재시작, 모든 새 주문이 결제 단계에서 502, 스키마·설정·롤아웃 변경 없음). 새 후보, 설계 강도 1단 고정 evaluation.
            "F69-R",
            # 2026-10-12: food 메뉴 표에 열을 더하는 마이그레이션(ALGORITHM=INSTANT)이 메뉴를 주문 품목과 이어 읽는 느린 판매 실적 내보내기 뒤에서 메타데이터 잠금을 기다려 그 뒤의 메뉴 읽기가 모두 줄을 섬(restaurant 풀 고갈과 재시작, 메뉴 보기와 주문 불가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F36-P",
            # 2026-10-12: commerce user 일상 롤아웃이 회전 전 DB 계정 이름(DB_USER=commerce_app)을 Secret 참조 대신 다시 넣어 새 파드가 PostgreSQL 인증에 실패해 기동 중 죽고 maxSurge 0 이라 user 가 빔(게이트웨이 토큰 확인이 연결 거부로 실패해 쓰기 500). 새 후보, 설계 강도 1단 고정 evaluation.
            "F65-P",
            # 2026-10-12: banking 정산 대사 시스템이 거래 내역 API 에서 30일치 완료 이체를 page 없이 받아 가자 transfer 가 약 210만 행을 512MiB 힙에 올려 GC 와 OutOfMemoryError 로 멈추고 liveness 재시작을 되풀이함(load.north_south 새 부하 스크립트 statement-export.js, 배포·설정·DB 변경 없음 → banking 이체 502, commerce checkout 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F70-R",
            # 2026-10-12: commerce PostgreSQL 애플리케이션 역할 commerce 의 비밀번호 유효 기한(VALID UNTIL)이 갱신 없이 지나 새 로그인만 거절되고, 여덟 서비스의 Hikari 풀이 수명(10분, 30분)대로 비어 readiness 이탈과 재시작 반복(db.account PostgreSQL 비밀번호 기한 모드 → 쓰기 500, 상품 조회 502). 새 후보, 설계 강도 1단 고정 evaluation.
            "F71-R",
            # 2026-10-12: banking 워커 tb-w2 호스트 방화벽에 Oracle 리스너(1521) 허용 목록을 넣으며 같은 노드의 banking 앱 파드(account, transfer, ledger)를 빠뜨려 Hikari 풀이 수명대로 비고 readiness 이탈(Harness 2024-09-01 재구성, host.firewall 에 Oracle 리스너 계약 추가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F72-R",
            # 2026-10-12: food 배달원 정산 시스템이 배달 목록 API 에서 배달 완료 내역을 page 없이 받아 가자 dispatch 가 약 174만 행을 기본 256MiB 힙에 올려 연속 GC 로 멈추고 liveness 재시작을 되풀이함(load.north_south 새 부하 스크립트 rider-settlement-export.js, 배포·설정·DB 변경 없음 → order 용량 확인 실패로 새 주문 503). 새 후보, 설계 강도 1단 고정 evaluation.
            "F70-P",
            # 2026-10-12: commerce 상품 표에 브랜드 열을 더하는 마이그레이션이 주문 품목에 상품을 붙여 읽는 느린 카테고리 매출 내보내기 뒤에서 ACCESS EXCLUSIVE 를 기다려 그 뒤의 products 문장이 모두 줄을 섬(product 풀 고갈과 재시작, 상품 둘러보기와 checkout 5xx). 새 후보, 설계 강도 1단 고정 evaluation.
            "F73-R",
            # 2026-10-12: banking 가맹점 입금 알림 제휴 연동이 거래 내역 API 확인 주기를 계좌당 1초로 줄이자 page=0&size=1 확인마다 transfer 가 표 전체를 세는 Page 건수 질의를 돌려 Oracle CPU 를 포화하고 transfer 풀이 묶임(load.north_south 새 부하 스크립트 settlement-arrival-poll.js, 배포·설정·DB 변경 없음 → banking 이체와 commerce checkout 간헐적 5xx). 새 후보, 설계 강도 1단 고정 evaluation.
            "F74-R",
            # 2026-10-12: food dispatch-service 만 배달원 용량 API 를 /api/deliveries/capacity 에서 /api/couriers/capacity 로 옮긴 릴리스 1.10.0(fault-images/f75-r)으로 롤아웃되고 짝 order 2.6.0 은 나가지 않아, 바뀌지 않은 order 의 용량 확인이 /api/deliveries/{id} 에 걸려 400 → 모든 새 주문 503(Stitch 2023-03-13 재구성, 기존 k8s.image release 모드에 계약 추가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F75-R",
            # 2026-10-12: commerce product-service 를 액상 상품 니코틴 함량(mg)을 응답에 더한 릴리스 1.4.0(fault-images/f76-r)으로 롤아웃, 설명에서 함량을 일치 확인 없이 읽어 함량 표기 없는 액상 상품이 든 상품 목록이 500
            "F76-R",
            # 2026-10-12: food restaurant-service 를 메뉴에 카테고리별 예상 조리 시간을 더한 릴리스 1.7.0(fault-images/f76-p)으로 롤아웃, 출시 카테고리 셋뿐인 표를 확인 없이 읽어 카테고리 4~8 가게의 메뉴가 500
            "F76-P",
            # 2026-10-12: transfer 매니페스트를 복사해 이름을 그대로 둔 원장 워커 매니페스트 적용이 살아 있는 transfer Deployment 를 원장 이미지(core-banking-ledger:latest)로 바꿔, 원장 앱이 transfer 프로브(8082)에 답하지 못하고 재시작을 되풀이해 banking 이체와 commerce checkout 이 502
            "F77-R",
            # 2026-10-12: commerce PostgreSQL 운영자가 pg_hba 의 모든 주소 네트워크 규칙을 노드 주소와 관리망만 받도록 좁히고 다시 읽혀, 같은 노드 자기 파드 주소로 붙는 여덟 서비스의 새 로그인이 'no pg_hba.conf entry for host' 로 거절되고 Hikari 풀이 수명(10분, 30분)대로 비어 readiness 이탈과 재시작 반복, 쓰기 500·상품 조회 502(Harness 2024-09-01 재구성, 기존 db.account 실행기에 PostgreSQL 접근 규칙 좁히기 모드 추가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F71-H",
            # 2026-10-12: food payment-service 를 외부 PG 결제 주소를 기본 주소와 결제 경로를 구분자 없이 이어 만드는 릴리스 1.4.0(fault-images/f79-r)으로 롤아웃, 운영 PG_API_URL 이 '/' 로 끝나지 않아 결제 요청을 만들기 전에 'Bad authority' 로 모든 결제 502, 주문 전량 502
            "F79-R",
            # 2026-10-16: banking 워커 tb-w2 의 Oracle 데이터 파일 일상 백업(systemd 유닛 oradata-backup, tar | zstd -12 --long=31)이 2 GiB 장거리 창으로 노드 남은 메모리를 거의 다 써 kubelet 이 Oracle 을 축출하거나 커널이 banking 자바 컨테이너를 OOM 으로 죽임(배포·설정 변경 없음 → banking 이체 502, commerce checkout 502, GitHub 2026-09-20 재구성, 새 실행기 host.job). 새 후보, 설계 강도 1단 고정 evaluation.
            "F80-R",
            # 2026-10-30: commerce inventory-service 를 재고 재조정 배치가 재고 행 16개를 공유 잠금(FOR SHARE)으로 쥔 채 상품마다 45일 이동 이력을 합산하는 릴리스 1.3.0(fault-images/f69-p)으로 롤아웃, 배치마다 약 45초 동안 재고 예약이 기다려 checkout 이 약 105초마다 5xx(KnowBe4 2025-10-13 재구성, 기존 k8s.image release 모드에 계약 추가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F69-P",
            # 2026-11-25: 민원 포털(civil-petition) 라우터 rt-core01 에서 운영자가 DB 포트(192.168.126.11:5432) 허용 목록 표를 넣으며 WAS 망을 빠뜨려, WAS 두 대의 DB 연결이 TCP 재설정으로 끊기고 포털 거의 모든 요청 503, 500(Harness 2024-09-01 재구성, router.config 첫 계약과 reset 판정). 새 후보, 설계 강도 1단 고정 evaluation.
            "F72-P",
            # 2026-11-25: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 root 의 python3 작업 프로세스 열둘(각 512 MiB)이 메모리를 다 써 커널 OOM 이 공유 버퍼를 RSS 로 세는 PostgreSQL 을 죽이고 systemd 가 유닛을 멈춰 포털 503, 500(Wikimedia 2017-07-28 재구성, vmhost.stress 새 모드 memprocs 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F80-P",
            # 2026-11-27: 민원 포털(civil-petition) 라우터 rt-core01 의 DB 쪽 포트 ens21 링크가 끊겨(변경 아님) DB 망이 라우터에서 빠지고 WAS 두 대의 DB 연결이 대답 없이 버려져 3초 시간 초과, 포털 거의 모든 요청 503, 500, db01 은 관제에서 함께 사라짐(Magic Pages 2026-10-20 재구성, vmlink.state 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F72-H",
            # 2026-11-27: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 sudo -u postgres psql 로 접수번호 유일 제약을 지워 조회마다 민원 표 전체를 읽고 바쁜 시간에 DB CPU 100%, 두 WAS 풀 고갈로 포털 503, 500(Chargebee 2018-03-02 재구성, vmdb.lock 새 모드 drop-index 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F81-R",
            # 2026-11-27: 민원 포털(civil-petition) 라우터 rt-core01 에서 운영자가 WAS 쪽 포트 ens20 에 송신 속도 제한(tbf)을 단위를 잘못 적어 너무 낮게 걸어 바쁜 시간에 큐가 넘치고 DB 응답과 요청이 늦어져 포털 요청이 3초 넘게 걸리거나 503, 500(Google Compute Engine 2015-03-07 재구성, router.qdisc 새 모드 operator-rate 와 첫 계약).
            "F82-R",
            # 2026-11-28: 민원 포털(civil-petition) DB 서버 db01 에서 일회성 데이터 작업이 메모리를 거의 다 쥐고 파일 캐시를 조금만 남겨 서버가 디스크 다시 읽기에 묶여 먹통(OOM 없음), 포털 503, 500, 66 하이퍼바이저 리셋으로 되살림(Wikimedia 2014-06-19 재구성, vmhost.job 새 모드 memload 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F83-R",
            # 2026-11-30: 민원 포털(civil-petition) DB 서버 db01 에서 운영자가 점검 중 sudo systemctl stop postgresql@16-main 으로 포털이 쓰는 PostgreSQL 서비스를 멈춰 5432 즉시 거부, 포털 거의 모든 요청 503, 500, 약 10분 뒤 운영자가 다시 켬(GitLab.com 2024-09-03 재구성, vm.service 기존 stop 동작에 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F80-H",
            # 2026-11-30: SMS 전용 민원 포털에서 운영자가 WAS 두 대에 앱 DB 데이터소스 설정의 낡은 판(포트 5432 → 5433, 풀 시작 값 0)을 차례로 다시 내보내고 tomcat10 을 재시작해 요청마다 DB 연결 거부로 포털 503, 500, 약 10분 뒤 백업을 되돌림(E2B 2026-06-25 재구성, vm.service 새 동작 rollout 과 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F84-R",
            # 2026-11-30: 민원 포털(civil-petition) DB 서버 db01 의 PostgreSQL 데이터 파일 시스템 /pgdata 가 백업 디렉터리에 남은 클러스터 사본으로 가득 차 PostgreSQL 이 새 쪽을 받지 못해 신청과 처리가 공간 부족으로 503, 검사점마다 PANIC 과 재시작, 약 3분 앞서 라우터 conntrack 상한을 늘린 무해한 운영자 변경이 미끼(GitLab.com 2026-11-04 재구성, vmhost.stress 새 모드 diskfull, router.config 미끼 계약, 다른 VM 동반 수단). 새 후보, 설계 강도 1단 고정 evaluation.
            "F85-R",
            # 2026-12-08: 민원 포털(civil-petition) DB 서버 db01 에서 감사 자료 내보내기 작업이 민원 표 다섯에 SHARE 잠금을 잡은 채 xz 로 약 15분 내보내 신청과 처리가 풀 연결을 쥔 채 기다리고 두 WAS 풀이 차 포털 503, 500(KnowBe4 2025-10-13 재구성, vmdb.lock 새 모드 export 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F86-R",
            # 2026-12-08: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 PostgreSQL 접속 허용 규칙(pg_hba.conf)의 앱 계정 줄을 업무망 전체에서 wassvr01 한 대 주소로 좁히고 재시작해 wassvr02 의 연결만 거부, 포털 요청 절반쯤 503, 500(Harness 2024-09-01 재구성, vm.service 기존 config 동작에 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F87-R",
            # 2026-12-08: 민원 포털(civil-petition) 웹 서버 web01 에서 운영자가 Apache 의 /petition/ 프록시 대상을 WAS 두 대 균형기에서 서버 없는 주소 192.168.125.10:8080 으로 바꾸고 재시작해 포털 요청이 모두 web01 의 503(GitHub 2026-03-05 재구성, vm.service 기존 config 동작에 web01 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F39-P",
            # 2026-12-08: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 처리 이력 표 재적재를 마무리하며 낡은 덤프의 시퀀스 맞춤 줄(sudo -u postgres psql, SELECT pg_catalog.setval)을 실행해 petition_history 키 생성기가 가장 최근 키보다 약 10만 뒤로 가고, 민원 신청과 담당자 처리가 모두 기본 키 위반으로 503(RevenueCat 2022-11-23 재구성, vmdb.lock 새 모드 sequence-rewind 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F88-R",
            # 2026-12-08: 민원 포털(civil-petition) DB 서버 db01 에서 운영자가 DB 자격 증명 회전의 옛 계정 퇴역 단계를 포털이 옮기기 전에 실행(sudo -u postgres psql, ALTER ROLE petition_app NOLOGIN 과 그 계정 세션 pg_terminate_backend)해 두 WAS 풀이 다시 여는 연결마다 'not permitted to log in' 으로 거절되어 포털 거의 모든 요청 503, 500(Harness 2026-01-08 재구성, vmdb.lock 새 모드 login-disable 과 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F89-R",
            # 2026-12-08: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 다음 릴리스의 스키마 단계를 WAR 보다 먼저 적용(sudo -u postgres psql, ALTER TABLE petition RENAME COLUMN category TO petition_type)해 지금 도는 WAR 의 접수번호 조회와 민원 신청이 없는 열로 503(Onfido 2024-10-18 재구성, vmdb.lock 새 모드 column-rename 과 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F90-R",
            # 2026-12-08: 민원 포털(civil-petition) DB 서버 db01 에서 운영자의 SQL 세션이 인스턴스 설정 default_transaction_read_only 를 on 으로 써 넣고 다시 읽혀(sudo -u postgres psql, ALTER SYSTEM SET 과 SELECT pg_reload_conf()) 모든 세션이 읽기 전용이 되어 민원 신청과 담당자 처리만 몇 ms 안에 503(Vapi 2025-01-21 재구성, F38-R 의 PostgreSQL 판, vmdb.lock 새 모드 read-only-default 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F38-P",
            # 2026-12-09: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 통계 자료 내보내기가 민원 표를 읽는(ACCESS SHARE) 동안 운영자가 같은 표에 열을 더하는 마이그레이션(sudo systemd-run ... psql, ALTER TABLE petition ADD COLUMN reply_channel)을 lock_timeout 없이 띄워 ALTER 가 기다리고 민원 표 문장이 모두 그 뒤에 줄을 서 두 풀이 차고 포털 5xx(Honeycomb 2024-08-06 재구성, F66-R 의 VM 판, vmdb.lock 새 모드 migration-queue 와 첫 계약)
            "F92-R",
            # 2026-12-09: 민원 포털(civil-petition)에서 운영자가 두 WAS 의 Tomcat 전역 web.xml 에 클라이언트 주소 기준 요청 한도 필터(RateLimitFilter, 1분 100회, 503)를 차례로 켜 WAS 로 오는 요청이 모두 web01 주소 하나라 포털 요청 대부분이 503(PostHog 2025-10-24 재구성, F55-R 의 VM 설정 배포 판, vm.service 새 동작 rollout-add 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F55-P",
            # 2026-12-09: SMS 전용 민원 포털(civil-petition-sms) 웹 서버 websvr01 에서 운영자가 Apache 균형기 줄에 failonstatus=404 forcerecovery=Off 를 넣어 앱의 정상 404 마다 WAS 가 30초씩 빠지고 둘 다 빠진 동안 웹 서버가 포털 요청에 바로 503(Spreedly 2022-03-28 재구성, F64-R 의 VM 웹 서버 판, vm.service 기존 동작 config 에 websvr01 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F94-R",
            # 2026-12-09: 민원 포털(civil-petition) 라우터 rt-core01 에서 운영자가 점검 작업 중 WAS 쪽 인터페이스 ens20 을 관리상 내려(sudo ip link set dev ens20 down) WAS 망 경로가 사라지고 web01 Apache 균형기가 두 WAS 에 닿지 못해 포털 요청 대부분이 5xx, 두 WAS 는 관제에서도 사라짐(Meta 2021-10-04 재구성, router.config 에 선택 키 links 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F95-R",
            # 2026-12-10: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 다른 DB 에 돌리려던 마이그레이션의 첫 단계로 부서 표를 외래 키와 함께 지워(DROP TABLE department CASCADE) 부서 이름을 붙이는 접수번호 조회와 부서별 통계가 503(Resend 2024-02-21 재구성, F35-H 의 VM 판, vmdb.lock 새 모드 table-drop 과 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F96-R",
            # 2026-12-10: 민원 포털(civil-petition) DB 서버 db01 에서 운영자가 처리 이력 표에 색인을 더하는 온라인 백필을 손으로 시작했다가 취소하며 정리 단계에서 그림자 표 대신 살아 있는 표를 보류 이름으로 옮겨(sudo -u postgres psql, ALTER TABLE petition_history RENAME TO _petition_history_old) 민원 신청과 담당자 처리가 없는 relation 으로 503(GitHub 2026-07-24 재구성, F48-P 의 VM 판, vmdb.lock 새 모드 backfill-cancel 과 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F97-R",
            # 2026-12-11: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 PostgreSQL TLS 인증서를 새 쌍으로 손으로 바꾸며 개인 키를 root 만 읽게 두고 재시작해 PostgreSQL 이 다시 뜨지 못하고 두 WAS 연결이 모두 거부, 포털 503, 500(Open Build Service 2023-02-23 재구성, vm.service 새 동작 certificate 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F98-R",
            # 2026-12-12: 민원 포털(civil-petition) DB 서버 db01 에서 운영자가 민원 표 재적재를 마무리하며 낡은 덤프의 시퀀스 맞춤 줄(sudo -u postgres psql, SELECT pg_catalog.setval('public.petition_petition_id_seq', <가장 최근 키 - 100000>, true))을 실행해 민원 신청만 petition_pkey 위반으로 503(RevenueCat 2022-11-23 재구성, F88-R 의 T 판, vmdb.lock 기존 모드 sequence-rewind 의 둘째 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F88-P",
            # 2026-12-12: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 앱 계정 표 권한을 선언된 정의대로 정합화하는데 정의에 부서 표가 빠져(sudo -u postgres psql, REVOKE ALL ON ALL TABLES IN SCHEMA public FROM petition_app; GRANT SELECT, INSERT, UPDATE, DELETE ON <표 아홉> TO petition_app) 접수번호 조회, 부서별 통계, 민원 신청이 'permission denied for table department' 로 503(Inngest 2026-07-16 재구성, F96-R 과 같은 증상 다른 원인, vmdb.lock 새 모드 grant-reconcile 과 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F96-H",
            # 2026-12-21: 민원 포털(civil-petition) DB 서버 db01 에서 이관 자료 중복 대조 작업(유닛 legacy-import-match)이 작업자 200 으로 PostgreSQL 연결 자리를 다 써 두 WAS 풀이 새 연결을 열지 못하고 포털 요청의 큰 몫이 5xx(트랜잭션 밖 경로는 503)(GitHub 2026-10-06 재구성, vmdb.workload 새 모드 slot-fill)
            "F86-H",
            # 2026-12-21: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 F86-H 와 같은 이관 자료 중복 대조 작업(유닛 legacy-import-match)이 작업자 200 으로 PostgreSQL 연결 자리를 다 써 두 WAS 풀이 새 연결을 열지 못하고 포털 요청의 큰 몫이 5xx(트랜잭션 밖 경로는 503)(GitHub 2026-10-06 재구성, F86-H 의 S 판, vmdb.workload slot-fill 둘째 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F86-P",
            # 2026-12-22: 민원 포털(civil-petition) 웹 서버 web01 에서 운영자가 Apache /petition/ 균형기 줄의 timeout=30 자리에 failonstatus=404 forcerecovery=Off 를 넣어 앱의 정상 404 마다 WAS 가 30초씩 빠지고 두 WAS 가 함께 빠진 동안 포털 요청이 바로 503(Spreedly 2022-03-28 재구성, F94-R 의 T 판, vm.service 기존 동작 config 에 web01 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F94-P",
            # 2026-12-22: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 점검 중 다른 작업 유닛을 멈추려다 sudo systemctl stop postgresql@16-main 을 쳐 포털이 쓰는 PostgreSQL 을 멈추고 두 WAS 가 연결 거부로 5xx(GitLab.com 2024-09-03 재구성, F80-H 의 S 판, vm.service 기존 동작 stop 에 dbsvr01 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F80-Q",
            # 2026-12-23: SMS 전용 민원 포털(civil-petition-sms) 웹 서버 websvr01 에서 운영자가 Apache /petition/ 프록시 대상을 두 WAS 균형기에서 업무망의 서버 없는 주소 192.168.131.10:8080 으로 바꿔 재시작해 포털 요청이 모두 websvr01 의 503(GitHub 2026-03-05 재구성, F39-P 의 S 판, vm.service 기존 동작 config 에 websvr01 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F39-Q",
            ],
        )
        for scenario in self.catalog["scenarios"]:
            manifest = json.loads(
                (ROOT / "manifests" / f"{scenario['slug']}.yaml").read_text(encoding="utf-8")
            )
            controller = manifest["execution"]["controller"]
            expected_live = scenario["id"] in live_ids
            self.assertEqual(controller["live_enabled"], expected_live)
            self.assertEqual(manifest["prerequisite_gate"]["live_allowed"], expected_live)
            self.assertEqual(compile_plan_module.compile_plan(scenario["slug"])["live_allowed"], expected_live)
            if expected_live:
                self.assertEqual(controller["binding"]["primary_ref"], scenario["profiles"][0])
                self.assertEqual(controller["binding"]["companion_refs"], scenario["profiles"][1:])
                self.assertEqual(controller["runtime"]["baseline"]["clean_window"], "30m")
                self.assertEqual(controller["runtime"]["capture"]["post_window"], "20m")
            else:
                self.assertNotIn("runtime", controller)
        f12h = compile_plan_module.compile_plan("f12-h-pod-cpu-network-lookalike")
        self.assertTrue(f12h["live_allowed"])
        self.assertEqual(f12h["profile_instances"][0]["location_id"], "commerce-namespace")

    def test_adaptive_ladders_and_fixed_profiles_are_registry_bound(self) -> None:
        controllers = self.controllers["controllers"]
        # 2026-08-20: 사다리 pin 14종(F07-H·F09-P·F12-H 포함)을 고정 evaluation 계약으로
        # 승격했다 — pin 은 강도를 고정할 뿐 승인이 아니어서 캠페인 첫 케이스가
        # case_label=calibration 으로 찍혔다. 각 사다리는 pin 단 하나로 줄고 레벨 id 는
        # 선례대로 approved-fixed-<sid> 다(대응은 level-pins.json _note).
        self.assertEqual(
            [level["parameters"]["target_rps"] for level in controllers["F07-H"]["profile"]["levels"]],
            [120],
        )
        # F09-P returned to the live registry on 2026-07-28. The 07-27 audit
        # parked it for two reasons and both are now addressed: its success rules
        # were self-fulfilling (pod_ready and achieved_rps, since banned from
        # success outright) and the throttling signal was said not to exist. The
        # signal did exist — but the runner's PromQL template hardcoded
        # testbed-product, so it existed for F12-H and for nothing else. The
        # template is parameterized now and F09-P observes its own deployment.
        self.assertEqual(
            [level["parameters"]["fault_cpu_limit"]
             for level in controllers["F09-P"]["profile"]["levels"]],
            ["250m"],
        )
        # F12-H's floor was measured on the live pod (2026-08-04, 3 minutes per
        # rung under baseline load): 200m and 175m held Ready 12/12 with zero
        # restarts, 150m never became Ready and restarted twice. The old 100m/50m
        # rungs sat below pod survival, so the scenario's own discriminator
        # `product-pod-down` fired on its own injection.
        self.assertEqual(
            [level["parameters"]["fault_cpu_limit"] for level in controllers["F12-H"]["profile"]["levels"]],
            ["250m"],
        )
        for scenario_id, controller in controllers.items():
            if controller["mode"] == "evaluation":
                self.assertEqual(len(controller["profile"]["levels"]), 1)
                self.assertEqual(
                    controller["profile"]["approved_profile_id"],
                    controller["profile"]["primary_ref"],
                )

    def test_f12h_fixed_observations_prove_cpu_not_network_lookalike(self) -> None:
        controller = self.controllers["controllers"]["F12-H"]
        observations = {item["id"]: item for item in controller["observations"]}
        self.assertEqual(
            observations["product_p95"]["parameters"],
            {"service_name": "commerce-product"},
        )
        self.assertEqual(
            observations["order_p95"]["parameters"],
            {"service_name": "commerce-order"},
        )
        self.assertEqual(
            observations["cpu_throttled_time"]["query_id"],
            "prometheus.container_cpu_throttled_time",
        )
        self.assertEqual(
            observations["network_error_rate"]["query_id"],
            "prometheus.pod_network_error_rate",
        )
        self.assertEqual(
            observations["cpu_limit"]["query_id"],
            "kubernetes.deployment_container_cpu_limit",
        )
        recovery = {item["id"]: item for item in controller["recovery"]["all"]}
        self.assertEqual(recovery["cpu-limit-restored"]["value"], "500m")
        success = {item["id"]: item for item in controller["success"]["all"]}
        self.assertEqual(success["product-impact-visible"]["value"], 500)
        self.assertEqual(success["cpu-throttle-direct"]["op"], "gt")
        # "the unrelated service stays fast" and "no network errors" are what
        # separate a CPU fault from a network lookalike, but neither is damage,
        # so both are veto conditions rather than success conditions (2026-07-28).
        #
        # The unrelated service must actually be unrelated. This veto was wired
        # to commerce-order, which sits directly upstream of product and *must*
        # slow down when product is throttled — the scenario would have vetoed
        # itself. commerce-pricing calls nobody, so its p95 rising really does
        # mean the cause is broader than one container (2026-07-28).
        rule_out = {item["id"]: item for item in controller["must_rule_out"]["any"]}
        self.assertEqual(rule_out["cross-service-overload"]["observation"], "pricing_p95")
        self.assertEqual(rule_out["cross-service-overload"]["value"], 300)
        self.assertEqual(rule_out["network-fault-alternative"]["op"], "gt")

    def test_f05_payment_faults_are_exact_and_causally_distinct(self) -> None:
        f05r = self.controllers["controllers"]["F05-R"]
        self.assertEqual(
            [level["parameters"]["fault"]["limits"]["memory"] for level in f05r["profile"]["levels"]],
            # 768Mi는 2026-08-07에 뺐다(run 95b07798) — 고정 힙 384m + 비힙 ~160MiB로
            # 바닥이 ~544MiB라 768Mi는 OOM이 구조적으로 불가능했고 승급만 하며 시간을 먹었다.
            # 2026-08-20: pin 단 measured-640mi 하나로 고정 승격(approved-fixed-f05-r).
            ["640Mi"],
        )
        self.assertEqual(f05r["profile"]["levels"][0]["parameters"]["baseline"]["limits"]["memory"], "1Gi")
        r_success = {item["observation"]: item for item in f05r["success"]["all"]}
        self.assertEqual(r_success["termination_reason"]["value"], "OOMKilled")
        # achieved_rps is a guard ("load actually flowed"), not damage — it vetoes
        # the run from must_rule_out instead of certifying it from success.
        r_rule_out = {item["observation"]: item for item in f05r["must_rule_out"]["any"]}
        self.assertEqual((r_rule_out["achieved_rps"]["op"], r_rule_out["achieved_rps"]["value"]), ("lt", 30))
        self.assertEqual(f05r["capture"]["post_window"], "20m")
        self.assertFalse(f05r["capture"]["create_golden_anomaly"])

        f05h = self.controllers["controllers"]["F05-H"]
        parameters = f05h["profile"]["levels"][0]["parameters"]
        self.assertEqual(parameters["baseline"]["httpGet"], {
            "path": "/actuator/health", "port": 8083, "scheme": "HTTP",
        })
        self.assertEqual(parameters["fault"]["httpGet"]["path"], "/health")
        h_success = {item["observation"]: item for item in f05h["success"]["all"]}
        self.assertEqual(h_success["termination_reason"]["value"], "Error")
        self.assertEqual(h_success["restart_count"]["value"], 2)
        self.assertEqual(self.profiles["profiles"]["load.north_south"]["scenario_parameters"]["F05-H"]["target_rps"], 20)
        # 2026-10-08: F30-R(ready, calibration)이 끝에 붙었다.
        # 2026-10-08: 같은 날 F30-R 을 lenient 1단 고정 evaluation 으로 바꿨다(수명주기 결정). 라이브 소속과 순서는 그대로다.
        # 2026-10-08: F15-T2 폐기(정상 녹화 없음, 사용자 결정)로 빠져 F17-P 가 끝 5개에 들어왔다.
        # 2026-10-08: F32-R(후보, 고정 evaluation)이 끝에 붙어 F17-P 가 끝 5개에서 빠졌다.
        # 2026-10-08: F33-R(후보, 고정 evaluation)이 끝에 붙어 F04-H 가 끝 5개에서 빠졌다.
        # 2026-10-08: F35-R(후보, 고정 evaluation)이 끝에 붙어 F15-H 가 끝 5개에서 빠졌다.
        # 2026-10-08: F36-R(후보, 고정 evaluation)이 끝에 붙어 F14-P 가 끝 5개에서 빠졌다.
        # 2026-10-08: F37-R(후보, 고정 evaluation)이 끝에 붙어 F30-R 이 끝 5개에서 빠졌다.
        # 2026-10-08: F38-R(후보, 고정 evaluation)이 끝에 붙어 F32-R 이 끝 5개에서 빠졌다.
        # 2026-10-08: F39-R(후보, 고정 evaluation)이 끝에 붙어 F33-R 이 끝 5개에서 빠졌다.
        # 2026-10-09: F40-R(후보, 고정 evaluation)이 끝에 붙어 F35-R 이 끝 5개에서 빠졌다.
        # 2026-10-09: F17-H(후보, 고정 evaluation)이 끝에 붙어 F36-R 이 끝 5개에서 빠졌다.
        # 2026-10-09: F32-H(후보, 고정 evaluation)이 끝에 붙어 F37-R 이 끝 5개에서 빠졌다.
        # 2026-10-09: F33-P(후보, 고정 evaluation)이 끝에 붙어 F38-R 이 끝 5개에서 빠졌다.
        # 2026-10-09: F41-R(후보, 고정 evaluation)이 끝에 붙어 F39-R 이 끝 5개에서 빠졌다.
        # 2026-10-09: F42-R(후보, 고정 evaluation)이 끝에 붙어 F40-R 이 끝 5개에서 빠졌다.
        # 2026-10-09: F43-R(후보, 고정 evaluation)이 끝에 붙어 F17-H 가 끝 5개에서 빠졌다.
        # 2026-10-09: F44-R(후보, 고정 evaluation)이 끝에 붙어 F32-H 가 끝 5개에서 빠졌다.
        # 2026-10-09: F44-P(후보, 고정 evaluation)이 끝에 붙어 F33-P 가 끝 5개에서 빠졌다.
        # 2026-10-09: F47-R(후보, 고정 evaluation)이 끝에 붙어 F41-R 이 끝 5개에서 빠졌다.
        # 2026-10-09: F48-R(후보, 고정 evaluation)이 끝에 붙어 F42-R 이 끝 5개에서 빠졌다.
        # 2026-10-09: F49-R(후보, 고정 evaluation)이 끝에 붙어 F43-R 이 끝 5개에서 빠졌다.
        # 2026-10-09: F33-H(후보, 고정 evaluation)이 끝에 붙어 F44-R 이 끝 5개에서 빠졌다.
        # 2026-10-09: F49-H(후보, 고정 evaluation)이 끝에 붙어 F44-P 가 끝 5개에서 빠졌다.
        # 2026-10-09: F50-R(후보, 고정 evaluation)이 끝에 붙어 F47-R 이 끝 5개에서 빠졌다.
        # 2026-10-09: F48-P(후보, 고정 evaluation)이 끝에 붙어 F48-R 이 끝 5개에서 빠졌다.
        # 2026-10-09: F51-R(후보, 고정 evaluation)이 끝에 붙어 F49-R 이 끝 5개에서 빠졌다.
        # 2026-10-10: F43-P(후보, 고정 evaluation)이 끝에 붙어 F33-H 가 끝 5개에서 빠졌다.
        # 2026-10-10: F40-H(후보, 고정 evaluation)이 끝에 붙어 F49-H 가 끝 5개에서 빠졌다.
        # 2026-10-10: F52-R(후보, 고정 evaluation)이 끝에 붙어 F50-R 이 끝 5개에서 빠졌다.
        # 2026-10-10: F53-R(후보, 고정 evaluation)이 끝에 붙어 F48-P 가 끝 5개에서 빠졌다.
        # 2026-10-10: F53-P(후보, 고정 evaluation)이 끝에 붙어 F51-R 이 끝 5개에서 빠졌다.
        # 2026-10-10: F42-P(후보, 고정 evaluation)이 끝에 붙어 F43-P 가 끝 5개에서 빠졌다.
        # 2026-10-10: F35-H(후보, 고정 evaluation)이 끝에 붙어 F40-H 가 끝 5개에서 빠졌다.
        # 2026-10-10: F32-P(후보, 고정 evaluation)이 끝에 붙어 F52-R 이 끝 5개에서 빠졌다.
        # 2026-10-10: F54-R(후보, 고정 evaluation)이 끝에 붙어 F53-R 이 끝 5개에서 빠졌다.
        # 2026-10-10: F49-P(후보, 고정 evaluation)이 끝에 붙어 F53-P 가 끝 5개에서 빠졌다.
        # 2026-10-10: F55-R(후보, 고정 evaluation)이 끝에 붙어 F42-P 가 끝 5개에서 빠졌다.
        # 2026-10-10: F56-R(후보, 고정 evaluation)이 끝에 붙어 F35-H 가 끝 5개에서 빠졌다.
        # 2026-10-10: F51-H(후보, 고정 evaluation)이 끝에 붙어 F32-P 가 끝 5개에서 빠졌다.
        # 2026-10-10: F57-R(후보, 고정 evaluation)이 끝에 붙어 F54-R 이 끝 5개에서 빠졌다.
        # 2026-10-10: F23-P(후보, 고정 evaluation)이 끝에 붙어 F49-P 가 끝 5개에서 빠졌다.
        # 2026-10-10: F58-R(후보, 고정 evaluation)이 끝에 붙어 F55-R 이 끝 5개에서 빠졌다.
        # 2026-10-10: F59-R(후보, 고정 evaluation)이 끝에 붙어 F56-R 이 끝 5개에서 빠졌다.
        # 2026-10-10: F59-P(후보, 고정 evaluation)이 끝에 붙어 F51-H 가 끝 5개에서 빠졌다.
        # 2026-10-10: F36-H(후보, 고정 evaluation)이 끝에 붙어 F57-R 이 끝 5개에서 빠졌다.
        # 2026-10-10: F41-H(후보, 고정 evaluation)이 끝에 붙어 F23-P 가 끝 5개에서 빠졌다.
        # 2026-10-10: F60-R(후보, 고정 evaluation)이 끝에 붙어 F58-R 이 끝 5개에서 빠졌다.
        # 2026-10-11: F57-P(후보, 고정 evaluation)이 끝에 붙어 F59-R 이 끝 5개에서 빠졌다.
        # 2026-10-11: F63-R(후보, 고정 evaluation)이 끝에 붙어 F59-P 가 끝 5개에서 빠졌다.
        # 2026-10-11: F64-R(후보, 고정 evaluation)이 끝에 붙어 F36-H 가 끝 5개에서 빠졌다.
        # 2026-10-11: F65-R(후보, 고정 evaluation)이 끝에 붙어 F41-H 가 끝 5개에서 빠졌다.
        # 2026-10-11: F66-R(후보, 고정 evaluation)이 끝에 붙어 F60-R 이 끝 5개에서 빠졌다.
        # 2026-10-11: F64-P(후보, 고정 evaluation)이 끝에 붙어 F57-P 가 끝 5개에서 빠졌다.
        # 2026-10-11: F66-P(후보, 고정 evaluation)이 끝에 붙어 F63-R 이 끝 5개에서 빠졌다.
        # 2026-10-11: F60-H(후보, 고정 evaluation)이 끝에 붙어 F64-R 이 끝 5개에서 빠졌다.
        # 2026-10-11: F54-P(후보, 고정 evaluation)이 끝에 붙어 F65-R 이 끝 5개에서 빠졌다.
        # 2026-10-11: F51-P(후보, 고정 evaluation)이 끝에 붙어 F66-R 이 끝 5개에서 빠졌다.
        # 2026-10-11: F39-H(후보, 고정 evaluation)이 끝에 붙어 F64-P 가 끝 5개에서 빠졌다.
        # 2026-10-11: F63-P(후보, 고정 evaluation)이 끝에 붙어 F66-P 가 끝 5개에서 빠졌다.
        # 2026-10-11: F67-R(후보, 고정 evaluation)이 끝에 붙어 F60-H 가 끝 5개에서 빠졌다.
        # 2026-10-11: F37-H(후보, 고정 evaluation)이 끝에 붙어 F54-P 가 끝 5개에서 빠졌다.
        # 2026-10-11: F53-H(후보, 고정 evaluation)이 끝에 붙어 F51-P 가 끝 5개에서 빠졌다.
        # 2026-10-11: F67-H(후보, 고정 evaluation)이 끝에 붙어 F39-H 가 끝 5개에서 빠졌다.
        # 2026-10-11: F60-P(후보, 고정 evaluation)이 끝에 붙어 F63-P 가 끝 5개에서 빠졌다.
        # 2026-10-11: F35-P(후보, 고정 evaluation)이 끝에 붙어 F67-R 이 끝 5개에서 빠졌다.
        # 2026-10-11: F16-P(후보, 고정 evaluation)이 끝에 붙어 F37-H 가 끝 5개에서 빠졌다.
        # 2026-10-12: F68-R(후보, 고정 evaluation)이 끝에 붙어 F53-H 가 끝 5개에서 빠졌다.
        # 2026-10-12: F69-R(후보, 고정 evaluation)이 끝에 붙어 F67-H 가 끝 5개에서 빠졌다.
        # 2026-10-12: F36-P(후보, 고정 evaluation)이 끝에 붙어 F60-P 가 끝 5개에서 빠졌다.
        # 2026-10-12: F65-P(후보, 고정 evaluation)이 끝에 붙어 F35-P 가 끝 5개에서 빠졌다.
        # 2026-10-12: F70-R(후보, 고정 evaluation)이 끝에 붙어 F16-P 가 끝 5개에서 빠졌다.
        # 2026-10-12: F71-R(후보, 고정 evaluation)이 끝에 붙어 F68-R 이 끝 5개에서 빠졌다.
        # 2026-10-12: F72-R(후보, 고정 evaluation)이 끝에 붙어 F69-R 이 끝 5개에서 빠졌다.
        # 2026-10-12: F70-P(후보, 고정 evaluation)이 끝에 붙어 F36-P 가 끝 5개에서 빠졌다.
        # 2026-10-12: F73-R(후보, 고정 evaluation)이 끝에 붙어 F65-P 가 끝 5개에서 빠졌다.
        # 2026-10-12: F74-R(후보, 고정 evaluation)이 끝에 붙어 F70-R 이 끝 5개에서 빠졌다.
        # 2026-10-12: F75-R(후보, 고정 evaluation)이 끝에 붙어 F71-R 이 끝 5개에서 빠졌다.
        # 2026-10-12: F76-R(후보, 고정 evaluation)이 끝에 붙어 F72-R 이 끝 5개에서 빠졌다.
        # 2026-10-12: F76-P(후보, 고정 evaluation)이 끝에 붙어 F70-P 가 끝 5개에서 빠졌다.
        # 2026-10-12: F77-R(후보, 고정 evaluation)이 끝에 붙어 F73-R 이 끝 5개에서 빠졌다.
        # 2026-10-12: F71-H(후보, 고정 evaluation)이 끝에 붙어 F74-R 이 끝 5개에서 빠졌다.
        # 2026-10-12: F79-R(후보, 고정 evaluation)이 끝에 붙어 F75-R 이 끝 5개에서 빠졌다.
        # 2026-10-16: F80-R(후보, 고정 evaluation)이 끝에 붙어 F76-R 이 끝 5개에서 빠졌다.
        # 2026-10-30: F69-P(후보, 고정 evaluation)이 끝에 붙어 F76-P 가 끝 5개에서 빠졌다.
        # 2026-11-25: F72-P(후보, 고정 evaluation, 첫 민원 포털 시나리오)가 끝에 붙어 F77-R 이 끝 5개에서 빠졌다.
        # 2026-11-25: F80-P(후보, 고정 evaluation, 첫 SMS 전용 민원 포털 시나리오)가 끝에 붙어 F71-H 가 끝 5개에서 빠졌다.
        # 2026-11-27: F72-H(후보, 고정 evaluation, 민원 포털 라우터 링크 끊김)가 끝에 붙어 F79-R 이 끝 5개에서 빠졌다.
        # 2026-11-27: F81-R(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 색인 삭제)이 끝에 붙어 F80-R 이 끝 5개에서 빠졌다.
        # 2026-11-27: F82-R(후보, 고정 evaluation, 민원 포털 라우터 운영자 속도 제한)이 끝에 붙어 F69-P 가 끝 5개에서 빠졌다.
        # 2026-11-28: F83-R(후보, 고정 evaluation, 민원 포털 DB 서버 메모리 thrashing 먹통)가 끝에 붙어 F72-P 가 끝 5개에서 빠졌다.
        # 2026-11-30: F80-H(후보, 고정 evaluation, 민원 포털 운영자 DB 서비스 멈춤)가 끝에 붙어 F80-P 가 끝 5개에서 빠졌다.
        # 2026-11-30: F84-R(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 WAS DB 설정 배포)가 끝에 붙어 F72-H 가 끝 5개에서 빠졌다.
        # 2026-11-30: F85-R(후보, 고정 evaluation, 민원 포털 DB 데이터 디스크 가득 참과 라우터 미끼)이 끝에 붙어 F81-R 이 끝 5개에서 빠졌다.
        # 2026-12-08: F86-R(후보, 고정 evaluation, 민원 포털 DB 서버 내보내기 작업의 표 잠금)이 끝에 붙어 F82-R 이 끝 5개에서 빠졌다.
        # 2026-12-08: F87-R(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 DB 접속 허용 규칙 축소)이 끝에 붙어 F83-R 이 끝 5개에서 빠졌다.
        # 2026-12-08: F39-P(후보, 고정 evaluation, 민원 포털 웹 서버 Apache 프록시 대상 오설정)가 끝에 붙어 F80-H 가 끝 5개에서 빠졌다.
        # 2026-12-08: F88-R(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 처리 이력 시퀀스 되돌림)이 끝에 붙어 F84-R 이 끝 5개에서 빠졌다.
        # 2026-12-08: F89-R(후보, 고정 evaluation, 민원 포털 운영자 DB 앱 계정 로그인 불가)이 끝에 붙어 F85-R 이 끝 5개에서 빠졌다.
        # 2026-12-08: F90-R(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 열 이름 선적용)이 끝에 붙어 F86-R 이 끝 5개에서 빠졌다.
        # 2026-12-08: F38-P(후보, 고정 evaluation, 민원 포털 운영자 인스턴스 읽기 전용 설정)가 끝에 붙어 F87-R 이 끝 5개에서 빠졌다.
        # 2026-12-09: F92-R(후보, 고정 evaluation, SMS 전용 민원 포털 내보내기 뒤 운영자 마이그레이션 잠금 대기열)이 끝에 붙어 F39-P 가 끝 5개에서 빠졌다.
        # 2026-12-09: F55-P(후보, 고정 evaluation, 민원 포털 운영자 WAS 요청 한도 필터)가 끝에 붙어 F88-R 이 끝 5개에서 빠졌다.
        # 2026-12-09: F94-R(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 웹 서버 균형기 차단 조건)이 끝에 붙어 F89-R 이 끝 5개에서 빠졌다.
        # 2026-12-09: F95-R(후보, 고정 evaluation, 민원 포털 운영자 라우터 WAS 쪽 인터페이스 내림)이 끝에 붙어 F90-R 이 끝 5개에서 빠졌다.
        # 2026-12-10: F96-R(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 부서 표 삭제)이 끝에 붙어 F38-P 가 끝 5개에서 빠졌다.
        # 2026-12-10: F97-R(후보, 고정 evaluation, 민원 포털 운영자 백필 취소가 처리 이력 표를 보류 이름으로)이 끝에 붙어 F92-R 이 끝 5개에서 빠졌다.
        # 2026-12-11: F98-R(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 DB 인증서 교체가 PostgreSQL 기동을 막음)이 끝에 붙어 F55-P 가 끝 5개에서 빠졌다.
        # 2026-12-12: F88-P(후보, 고정 evaluation, 민원 포털 운영자 민원 표 키 생성기 되돌림)가 끝에 붙어 F94-R 이 끝 5개에서 빠졌다.
        # 2026-12-12: F96-H(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 앱 계정 권한 정합화에서 부서 표 빠짐)가 끝에 붙어 F95-R 이 끝 5개에서 빠졌다.
        # 2026-12-21: F86-H(후보, 고정 evaluation, 민원 포털 db01 이관 대조 작업이 DB 연결 자리를 다 씀)가 끝에 붙어 F96-R 이 끝 5개에서 빠졌다.
        # 2026-12-21: F86-P(후보, 고정 evaluation, SMS 전용 민원 포털 dbsvr01 이관 대조 작업이 DB 연결 자리를 다 씀)가 끝에 붙어 F97-R 이 끝 5개에서 빠졌다.
        # 2026-12-22: F94-P(후보, 고정 evaluation, 민원 포털 운영자 웹 서버 균형기 차단 조건, F94-R 의 T 판)가 끝에 붙어 F98-R 이 끝 5개에서 빠졌다.
        # 2026-12-22: F80-Q(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 DB 서비스 멈춤, F80-H 의 S 판)가 끝에 붙어 F88-P 가 끝 5개에서 빠졌다.
        # 2026-12-23: F39-Q(후보, 고정 evaluation, SMS 전용 민원 포털 운영자 웹 서버 프록시 대상 오기, F39-P 의 S 판)가 끝에 붙어 F96-H 가 끝 5개에서 빠졌다.
        self.assertEqual(self.controllers["live_scenario_ids"][-5:],
                         ["F86-H", "F86-P", "F94-P", "F80-Q", "F39-Q"])

    def test_every_live_primary_plan_binds_controller_levels_for_runtime_apply(self) -> None:
        catalog_by_id = {item["id"]: item for item in self.catalog["scenarios"]}
        for scenario_id, controller in self.controllers["controllers"].items():
            plan = compile_plan_module.compile_plan(catalog_by_id[scenario_id]["slug"])
            primary = controller["profile"]["primary_ref"]
            instance = next(
                item for item in plan["profile_instances"] if item["profile_id"] == primary
            )
            expected = [
                {"level_id": level["id"], "parameters": level["parameters"]}
                for level in controller["profile"]["levels"]
            ]
            self.assertEqual(instance["approved_levels"], expected)
            self.assertIsNotNone(instance["selected_level_id"])

    def test_observation_parameters_stay_inside_what_the_query_allows(self) -> None:
        # 이 목록은 러너가 판정 시점에 집행한다. testbed 사본이 더 넓으면 여기서는
        # 통과하고 라이브에서 거부되고, 더 좁으면 관측이 조용히 파라미터를 잃는다.
        # 2026-08-04에 10개 loadgen 항목이 `domain`을 아예 선언하지 않은 채(관측 평면
        # 분리 때 러너에만 들어갔다) 갈라져 있었고, `_since_t1` 두 항목은 반대로
        # testbed 쪽이 러너에 없는 run_id·t1을 허용하고 있었다.
        queries = self.queries["queries"]
        for scenario_id, controller in self.controllers["controllers"].items():
            for observation in controller["observations"]:
                allowed = queries[observation["query_id"]].get("allowed_parameters")
                if allowed is None:
                    continue
                supplied = set(observation.get("parameters") or {})
                self.assertLessEqual(
                    supplied,
                    set(allowed),
                    f"{scenario_id}:{observation['id']} passes parameters "
                    f"{sorted(supplied - set(allowed))} that {observation['query_id']} does not allow",
                )

    def test_429_scenarios_stay_in_the_band_where_429_survives(self) -> None:
        # 이 앱들은 부하를 올리면 429를 5xx로 승격시킨다. 그래서 성공 조건(429 비율)과
        # 감별자(5xx 승격)가 부하 축에서 서로를 밀어낸다 — 부하를 올리는 행위 자체가
        # 관측하려던 신호를 지운다. 서로 다른 두 시나리오가 같은 형태로 실패했다(배치 #22).
        #
        # 실측 진행(2026-08-03):
        #   F06-P   3.6rps → 429 0.75 / 5xx 0.00      12.1rps → 0.18 / 0.71
        #   F15-H   3.8rps → 429 0.80 / 5xx 0.00      17.8rps → 0.10 / 0.84
        #
        # 정답은 저부하 구간에 있었고 설계된 40rps가 그 위를 지나쳐 버렸다. 성공은 3틱
        # 연속을 요구하는데 그 3틱이 쌓이기 전에 램프가 신호를 파괴한다.
        ceiling = 10
        for scenario_id in ("F06-P", "F15-H"):
            parameters = self.profiles["profiles"]["load.north_south"]["scenario_parameters"][scenario_id]
            self.assertLessEqual(
                parameters["target_rps"],
                ceiling,
                f"{scenario_id} load ramps past the band where 429 survives — "
                "the app promotes it to 5xx and its own discriminator rejects the run",
            )

    def test_f05r_pins_the_heap_so_the_limit_ladder_can_actually_oomkill(self) -> None:
        # limit을 내리면 힙 상한도 같이 내려간다(MaxRAMPercentage=25). 그래서 사다리
        # 세 단을 다 써도 OOMKill이 안 났다 — 25틱 내내 restart_count=0 (배치 #2).
        #
        # 109 실측 2026-08-04, payment-service cgroup:
        #   anon 413MiB / memory.current 417MiB (file 캐시는 0.8MiB뿐)
        #   heap committed 79MiB, non_heap 120MiB → 힙 외 anon ≈ 334MiB
        # 사다리 바닥 576Mi보다 163MiB 낮으니 커널이 죽일 이유가 없었다.
        #
        # -Xms + AlwaysPreTouch가 있어야 anon이 시작 즉시 384+334≈718MiB로 올라가
        # 640Mi·576Mi 단에서 확실히 한도를 넘는다. -Xmx만으로는 부족하다 — live set이
        # 73MiB뿐이라 SerialGC가 계속 회수해 힙이 그만큼 자라지 않는다.
        parameters = self.profiles["profiles"]["k8s.env"]["scenario_parameters"]["F05-R"]
        options = next(
            row["value"]
            for row in parameters["fault"]
            if row["name"] == "JAVA_TOOL_OPTIONS"
        )
        self.assertIn("-XX:+AlwaysPreTouch", options)
        self.assertRegex(options, r"-Xms(\d+)m")
        floor_mib = int(re.search(r"-Xms(\d+)m", options).group(1))
        non_heap_anon_mib = 334
        bottom_rung_mib = 576
        self.assertGreater(
            floor_mib + non_heap_anon_mib,
            bottom_rung_mib,
            "pretouched heap does not push anon past the bottom rung of the limit ladder",
        )

    def test_discriminator_floors_sit_at_rest_not_inside_the_ladder(self) -> None:
        # 감별자("증상은 있는데 기전이 없다")는 지표가 **평시 자리에 머물 때** 발동해야
        # 한다. 사다리가 밀어올리는 구간 안에 바닥을 두면 첫 단에서 곧바로 실격되고,
        # must_rule_out이 escalate보다 먼저 평가되므로(07-31) 사다리는 영영 못 오른다.
        #
        # F09-H가 그랬다. 감별자 바닥 0.5는 첫 단 heap-208의 예상값 0.385보다 위였고,
        # 매 틱 실격돼 heap-160·heap-128을 밟아보지도 못했다(배치 #28).
        #
        # 2026-08-06 후속: 비율 바닥은 은퇴했다. 파드별 실측으로 평시 범위가
        # 파드 나이에 따라 0.29(갓 뜬 파드)~0.4769(24h 숙성)로 넓어, 오발화 없는
        # 절대 바닥이 존재하지 않는다. "기전 부재"는 이제 잡음 없는 계단 함수
        # (살아 있는 파드 중 최소 Tenured limit)로 직접 묻는다 — run 4793c9f4의
        # '비율 얼어붙음'(주입 미반영)을 비율 임계로는 표현할 수 없다.
        controller = self.controllers["controllers"]["F09-H"]
        ratio_floors = [
            condition
            for condition in controller["must_rule_out"].get("any", [])
            if condition["observation"] == "order_old_gen_ratio" and condition["op"] == "lt"
        ]
        self.assertEqual(ratio_floors, [], "비율 바닥 감별자는 은퇴했다 — 위 주석 참조")
        steps = [
            condition
            for condition in controller["must_rule_out"].get("any", [])
            if condition["observation"] == "order_tenured_limit_mib"
        ]
        self.assertEqual(len(steps), 1, "F09-H must ask whether the injection landed")
        # 임계는 첫 단(heap-208 → Tenured 138.69MiB)과 평시(256Mi → 170.69MiB)
        # 사이에 있어야 한다: 평시를 읽으면 발화, 어떤 주입 단을 읽어도 침묵.
        self.assertEqual(steps[0]["op"], "gt")
        self.assertGreater(steps[0]["value"], 138.69)
        self.assertLess(steps[0]["value"], 170.69)

    def test_load_floor_discriminators_sit_below_the_load_they_judge(self) -> None:
        # "부하가 전달되지 않았다"를 배제하는 감별자(`achieved_rps < N`)는 그
        # 시나리오가 **실제로 거는 부하보다 아래**에 있어야 한다. 임계가 설계 부하
        # 위로 올라가면 감별자가 주입과 무관하게 매 틱 참이 되고, 시나리오는
        # 구조적으로 통과 불가가 된다.
        #
        # 실제로 그렇게 됐다(2026-08-07 §24-c). `765e99f`가 F06-P·F15-H의
        # target_rps를 40 → 5로 내리면서 "감별자는 그대로 둔다 — 정당한 감별자다"라고
        # 적었다. 임계 15는 target 40에서는 정당했지만(여유 62%) 5 위에서는 벽이다.
        # **부하를 바꾸는 커밋과 그 부하를 재는 감별자는 한 짝이다.**
        #
        # 2026-08-09 수리 완료로 집합을 비웠다. F06-P·F15-H 의 임계를 15 → 1 로
        # 내렸다(설계 부하 5 rps). 3차 배치까지 두 시나리오 6런 전부 achieved_rps
        # 2.16~5.11 로 15 를 한 번도 넘지 못했고(0/29틱 × 6런) must_rule_out 이
        # 매 런 발화해 구조적으로 통과 불가였다. 1 은 관측된 최저 2.16 의 절반 아래라
        # 부하가 실제로 끊길 때만 발화한다.
        #
        # F15-T2 는 같은 임계 15 를 쓰지만 설계 부하가 40 rps 라 정당하다 — 건드리지
        # 않았다. "같은 값이니 같은 결함"이 아니라 **부하 대비**로 판단할 것.
        known_broken: set[str] = set()
        load_profiles = {
            name: profile
            for name, profile in self.profiles["profiles"].items()
            if name.startswith("load.")
        }
        for scenario_id, controller in self.controllers["controllers"].items():
            floors = [
                condition
                for condition in controller.get("must_rule_out", {}).get("any", [])
                if condition["observation"] == "achieved_rps" and condition["op"] == "lt"
            ]
            if not floors:
                continue
            rps_values = []
            for profile in load_profiles.values():
                parameters = profile.get("scenario_parameters", {}).get(scenario_id)
                if parameters and "target_rps" in parameters:
                    rps_values.append(parameters["target_rps"])
                for level in profile.get("scenario_levels", {}).get(scenario_id, []):
                    rps_values.append(level["parameters"]["target_rps"])
            if not rps_values:
                continue
            lowest_rung = min(rps_values)
            for floor in floors:
                if scenario_id in known_broken:
                    self.assertGreaterEqual(
                        floor["value"],
                        lowest_rung,
                        f"{scenario_id}:{floor['id']} 가 고쳐졌다면 known_broken 에서 뺄 것",
                    )
                    continue
                self.assertLess(
                    floor["value"],
                    lowest_rung,
                    f"{scenario_id}:{floor['id']} 의 임계 {floor['value']} 가 "
                    f"설계 부하 {lowest_rung} rps 위에 있다 — 주입과 무관하게 발화한다",
                )

    def test_success_and_abort_do_not_share_a_signal_in_the_same_direction(self) -> None:
        # 같은 관측이 success와 abort(또는 must_rule_out)를 **같은 방향으로** 굴리면,
        # 성공 가능 구간은 두 임계 사이의 좁은 창뿐이다. 그리고 abort는 min_hold
        # **앞**에서 평가되는데(adaptive.py:229) success는 **뒤**다(:264). 그래서 그 창이
        # min_hold 안에서 닫히면 성공은 평가조차 못 되고 abort만 발화한다.
        #
        # F15-T1 run 64be9853이 그렇게 죽었다. success `food_restart_count>=1`,
        # abort `>=3`, min_hold 240s. 실측 도달 시각은 restart 1=31s, 2=47s, 3=94s —
        # 성공 창 전체가 min_hold 안에서 닫혔다. success streak은 요구치 2를 넘어
        # 3까지 갔지만 264줄까지 간 적이 없다.
        #
        # 같은 구조인데 살아남은 것들이 왜 살았는지가 임계 설정의 근거가 된다:
        #   F05-R  min_hold 120s, restart 1 도달 140s → min_hold **뒤**라 즉시 평가됨
        #   F05-H  min_hold 480s, restart 3 도달 413s 이지만 abort 임계가 4라 미발화
        #   F25-H  창이 [1,6)으로 넓어 여유가 크다
        # 즉 위험은 "창의 폭"이 아니라 **abort 임계에 min_hold 안에서 닿는가**로 갈린다.
        #
        # 그 도달 시각은 주입 속도에 달렸고 레지스트리만으로는 알 수 없다. 그래서 이
        # 가드는 **형태만** 고정한다 — 새로운 조합이 생기면 red로 세우고, 사람이
        # min_hold 대비 도달 시각을 재서 판단하게 한다. 기계가 답할 수 있는 데까지만
        # 답하는 것이 조용히 틀린 답을 내는 것보다 낫다.
        up, down = {"gte", "gt"}, {"lt", "lte"}

        def conditions(controller, gate):
            block = controller.get(gate) or {}
            return (block.get("all") or []) + (block.get("any") or [])

        found = set()
        for scenario_id, controller in self.controllers["controllers"].items():
            successes = {}
            for condition in conditions(controller, "success"):
                successes.setdefault(condition["observation"], []).append(condition)
            for gate in ("abort", "must_rule_out"):
                for veto in conditions(controller, gate):
                    for win in successes.get(veto["observation"], []):
                        same_direction = (
                            (win["op"] in up and veto["op"] in up)
                            or (win["op"] in down and veto["op"] in down)
                        )
                        if same_direction:
                            found.add((scenario_id, veto["observation"], gate))

        # 검토를 마친 조합. 새 항목이 여기 없으면 red — 침묵시키지 말고 위 방법으로
        # min_hold 대비 도달 시각을 재고 나서 등록할 것.
        reviewed = {
            ("F05-H", "restart_count", "abort"),        # 창 [2,4), min_hold 480s — 임계 4 미도달로 생존
            ("F05-R", "restart_count", "abort"),        # 창 [1,3), min_hold 120s — 첫 restart가 min_hold 뒤
            ("F15-T1", "food_restart_count", "abort"),  # 창 [1,3), min_hold 240s — 창이 min_hold 안에서 닫혀 죽음
            ("F25-H", "pg_restart_count", "abort"),     # 창 [1,6) — 여유 큼
        }
        self.assertEqual(
            found,
            reviewed,
            "success와 abort가 같은 신호를 같은 방향으로 굴리는 조합이 바뀌었다 — "
            "min_hold 대비 abort 임계 도달 시각을 재고 위 주석에 근거를 남길 것",
        )

    def test_recovery_gates_read_metrics_that_actually_return(self) -> None:
        # 회복 게이트는 "부하가 끝나면 되돌아오는" 지표만 읽어야 한다.
        # prometheus.jvm_daemon_thread_count는 그렇지 않다 — JVM 스레드 풀은 한 번
        # 늘면 유지되므로 주입이 끝나도 내려오지 않는다. F21-P가 이걸 회복 조건으로
        # 읽어 정확히 10분 타임아웃을 태우고 전역 DIRTY로 끝났다(배치 #27). 임계
        # 추격도 이미 실패했다 — 07-31에 60→100으로 올렸는데 08-03엔 상주값이 109였다.
        # 상승만 하는 지표는 성공 조건(정체성)으로는 맞지만 회복 조건으로는 틀리다.
        one_way = {"prometheus.jvm_daemon_thread_count"}
        for scenario_id, controller in self.controllers["controllers"].items():
            query_by_observation = {
                item["id"]: item["query_id"] for item in controller["observations"]
            }
            block = controller.get("recovery") or {}
            for condition in block.get("all", []) + block.get("any", []):
                query_id = query_by_observation[condition["observation"]]
                self.assertNotIn(
                    query_id,
                    one_way,
                    f"{scenario_id}:recovery:{condition['id']} reads a metric "
                    "that does not come back after the load stops",
                )

    def test_recovery_gates_do_not_read_the_scenario_own_load_output(self) -> None:
        # domain 을 받는 질의는 domain 없이 쓰면 시나리오 자기 k6 출력(tb-runner 의
        # /tmp/rca-scenario-<id>-live.json)을 읽는다. 그 파일은 load.north_south 가 도는
        # 동안만 있고, cleanup 이 k6 를 끝내며 지운다. recovery 는 cleanup 이 성공한 뒤에만
        # 평가되므로 그런 신호는 recovery 내내 unusable 이고 all 조건은 끝내 참이 될 수
        # 없다. 08-03 9dfeefb 가 9종에서 고쳤지만 막는 검사가 없어 11-18 F69-P run 73e014d0
        # 이 같은 꼴로 피해 없이 recovery_timeout, dirty, 큐 정지로 끝났다. recovery 는 상주
        # 기준선(domain 을 준 같은 질의)을 읽는다.
        #
        # 모든 live 시나리오를 돌려 걸리는 목록을 낸다. 예외 없이 비어 있어야 한다.
        domain_scoped = {
            query_id
            for query_id, query in self.queries["queries"].items()
            if "domain" in query.get("allowed_parameters", [])
        }
        found = []
        for scenario_id, controller in self.controllers["controllers"].items():
            observations = {item["id"]: item for item in controller["observations"]}
            block = controller.get("recovery") or {}
            for condition in block.get("all", []) + block.get("any", []):
                observation = observations[condition["observation"]]
                if (
                    observation["query_id"] in domain_scoped
                    and "domain" not in (observation.get("parameters") or {})
                ):
                    found.append(f"{scenario_id}:recovery:{condition['id']}")
        self.assertEqual(
            found,
            [],
            "recovery 가 cleanup 이 지운 동반 부하 출력을 읽는다. 같은 질의에 domain 을 준 "
            "기준선 관측으로 바꿀 것",
        )
        # 검사기(compile-plan)의 검출도 같은 답을 낸다.
        detected = []
        for scenario_id, controller in self.controllers["controllers"].items():
            detected.extend(
                compile_plan_module.recovery_own_load_reads(scenario_id, controller, self.queries)
            )
        self.assertEqual(sorted(detected), sorted(found))

    def test_recovery_reading_the_scenario_own_load_output_is_rejected(self) -> None:
        # 위 규칙을 compile-plan 이 막는지 본다. 이미 녹화된 F64-R 의 회복 조건을 동반
        # 부하 쪽 관측(checkout_5xx_rate, domain 없음)으로 돌려 놓으면 거절해야 한다.
        bad = copy.deepcopy(self.controllers)
        recovery = bad["controllers"]["F64-R"]["recovery"]["all"]
        target = next(c for c in recovery if c["id"] == "baseline-checkout-recovered")
        target["observation"] = "checkout_5xx_rate"
        with self.assertRaisesRegex(
            compile_plan_module.ContractError,
            r"F64-R recovery reads the scenario's own load output "
            r"\(F64-R:recovery:baseline-checkout-recovered\)",
        ):
            compile_plan_module.validate_contracts(
                self.catalog, self.locations, self.profiles, self.queries, bad
            )
        # 다른 질의(http.entry_health, domain 없음)도 같다.
        bad = copy.deepcopy(self.controllers)
        bad["controllers"]["F64-R"]["recovery"]["all"].append(
            {"id": "entry-back", "observation": "entry_status", "op": "eq", "value": 200}
        )
        with self.assertRaisesRegex(compile_plan_module.ContractError, "F64-R:recovery:entry-back"):
            compile_plan_module.validate_contracts(
                self.catalog, self.locations, self.profiles, self.queries, bad
            )
        # domain 을 준 기준선 관측은 그대로 통과한다(원래 F64-R).
        compile_plan_module.validate_contracts(
            self.catalog, self.locations, self.profiles, self.queries, self.controllers
        )

    def test_vm_domain_recovery_reads_the_domain_entry_instead_of_a_pod(self) -> None:
        # VM 테스트베드(civil-petition)에는 파드가 없어 회복 조건이 pod_ready 대신 그 도메인 상주 부하의 진입
        # 상태(http.entry_health, domain=civil-petition)가 200 으로 돌아왔는지를 본다(2026-11-25 F72-P, 첫 VM
        # 시나리오). 쿠버네티스 시나리오의 pod_ready 규칙은 그대로다.
        self.assertEqual(
            compile_plan_module.scenario_location_domain(
                next(row for row in self.catalog["scenarios"] if row["id"] == "F72-P"), self.locations),
            "civil-petition",
        )
        compile_plan_module.validate_contracts(
            self.catalog, self.locations, self.profiles, self.queries, self.controllers
        )
        cases = {
            "no entry recovery": lambda c: c["recovery"]["all"].__setitem__(
                slice(None), [i for i in c["recovery"]["all"] if i["observation"] != "entry_status"]),
            "entry of another domain": lambda c: next(
                o for o in c["observations"] if o["id"] == "entry_status")["parameters"].__setitem__("domain", "commerce"),
            "kubernetes observation": lambda c: c["observations"].append(
                {"id": "pod_ready", "adapter": "kubernetes", "query_id": "kubernetes.pod_ready",
                 "parameters": {"namespace": "rca-testbed-commerce", "resource": "testbed-order"}, "freshness": "30s"}),
        }
        for name, mutate in cases.items():
            with self.subTest(name):
                bad = copy.deepcopy(self.controllers)
                mutate(bad["controllers"]["F72-P"])
                with self.assertRaisesRegex(compile_plan_module.ContractError, "F72-P"):
                    compile_plan_module.validate_contracts(
                        self.catalog, self.locations, self.profiles, self.queries, bad
                    )
        # 쿠버네티스 시나리오는 여전히 pod_ready 회복을 요구한다.
        bad = copy.deepcopy(self.controllers)
        bad["controllers"]["F72-R"]["recovery"]["all"] = [
            i for i in bad["controllers"]["F72-R"]["recovery"]["all"] if i["observation"] != "pod_ready"]
        with self.assertRaisesRegex(compile_plan_module.ContractError, "F72-R lacks health/pod recovery"):
            compile_plan_module.validate_contracts(
                self.catalog, self.locations, self.profiles, self.queries, bad
            )

    def test_controller_registry_is_bound_into_registry_and_plan_digest(self) -> None:
        baseline = compile_plan_module.compile_plan("f07-h-north-south-surge")
        changed = copy.deepcopy(self.controllers)
        changed["controllers"]["F07-H"]["tick_interval"] = "10s"
        self.assertNotEqual(
            baseline["registry_digest"],
            compile_plan_module._digest({
                "locations": self.locations,
                "profiles": self.profiles,
                "queries": self.queries,
                "controllers": changed,
            }),
        )

    def test_latency_thresholds_are_stated_in_the_metric_unit(self) -> None:
        # prometheus.apm_service_p95 reads apm.agent.otel.java.percentile95, which
        # the Polestar APM agent publishes in MILLISECONDS — live-verified against
        # VictoriaMetrics 119:18428 on 2026-07-28 (24h: commerce-order p50 92,
        # core-banking-transfer p50 707, max 49,600; seconds would be 13 hours).
        #
        # F20-P/Q/R were authored in seconds (1.5 / 3.0 / 0.8). Against a
        # millisecond metric those gates are 1000x too low, and they fail in both
        # directions at once: success clears at idle baseline, so the scenario
        # certifies damage that never happened (charter G3), while recovery
        # demands a latency the service never reaches even when healthy, so the
        # cleanup gate can only time out.
        #
        # No live service idles under 50ms at p95, so a threshold below that is a
        # unit error rather than a strict gate.
        floor = 50
        for scenario_id, controller in self.controllers["controllers"].items():
            query_by_observation = {
                item["id"]: item["query_id"] for item in controller["observations"]
            }
            for section in ("success", "escalate", "must_rule_out", "recovery", "abort"):
                block = controller.get(section) or {}
                for condition in block.get("all", []) + block.get("any", []):
                    query_id = query_by_observation[condition["observation"]]
                    if query_id != "prometheus.apm_service_p95":
                        continue
                    self.assertGreaterEqual(
                        condition["value"],
                        floor,
                        f"{scenario_id}:{section}:{condition['id']} looks like seconds",
                    )

    def test_rate_thresholds_are_stated_in_the_metric_unit(self) -> None:
        # prometheus.apm_service_error_rate reads apm.agent.otel.java.error_rate,
        # which the Polestar APM agent publishes as a PERCENTAGE (0..100) —
        # live-verified against VictoriaMetrics 119:18428 on 2026-07-29. The 48h
        # distinct non-zero values were 33.333 / 50 / 66.667 / 75 / 100, i.e.
        # 1/3, 1/2, 2/3, 3/4, 1 rendered as percent. A fraction would cap at 1.0.
        #
        # Every gate was authored as a 0..1 fraction (0.05 .. 0.3) beside genuine
        # 0..1 loadgen rates, so all 13 live scenarios were off by 100x — and in
        # both directions at once: success gates cleared at 0.1% error (a fake
        # success on one request in a thousand, charter G3) while must_rule_out
        # gates fired at 0.05% and vetoed sound runs.
        #
        # No gate here means "a tenth of a percent", so a non-zero threshold
        # below 1 is a unit error rather than a strict gate. F12-H's `gt 0`
        # asks only whether any error exists and is unit-free.
        floor = 1
        parked = json.loads(
            (ROOT / "registry" / "controllers-parked.json").read_text(encoding="utf-8")
        )["controllers"]
        every_controller = {**parked, **self.controllers["controllers"]}
        for scenario_id, controller in sorted(every_controller.items()):
            query_by_observation = {
                item["id"]: item["query_id"] for item in controller["observations"]
            }
            for section in ("success", "escalate", "must_rule_out", "recovery", "abort"):
                block = controller.get(section) or {}
                for condition in block.get("all", []) + block.get("any", []):
                    query_id = query_by_observation[condition["observation"]]
                    # 2026-07-30: the source moved to clickhouse.service_error_rate
                    # (trace table) because the APM rollup discarded 20-288x of the
                    # denominator. Both report percent, so the thresholds and this
                    # guard carry over unchanged.
                    if query_id != "clickhouse.service_error_rate":
                        continue
                    if condition["value"] == 0:
                        continue
                    self.assertGreaterEqual(
                        condition["value"],
                        floor,
                        f"{scenario_id}:{section}:{condition['id']} looks like a fraction",
                    )

    def test_any_gates_carry_no_threshold_subsumed_by_a_looser_sibling(self) -> None:
        # An `any` gate fires on its first satisfied condition, so two conditions
        # on the same observation and operator collapse into one: the looser
        # threshold always wins and the stricter can never decide anything.
        #
        # 2026-07-28 ff5b9ab moved discriminators out of `success` and inverted
        # them into `must_rule_out`, which is the right home for them. But three
        # landed beside a pre-existing veto on the same signal —
        # `payment-also-erroring >= 5` next to `payment-5xx-cascade >= 20` — and
        # silently killed it. The registry read as if F19-P/F20-Q/F20-R vetoed a
        # payment cascade; they had not been able to since that commit.
        #
        # A dead veto is worse than no veto: it reads as evidence of rigour.
        looser = {"gt": min, "gte": min, "lt": max, "lte": max}
        parked = json.loads(
            (ROOT / "registry" / "controllers-parked.json").read_text(encoding="utf-8")
        )["controllers"]
        every_controller = {**parked, **self.controllers["controllers"]}
        for scenario_id, controller in sorted(every_controller.items()):
            for section in ("success", "escalate", "must_rule_out", "recovery", "abort"):
                conditions = (controller.get(section) or {}).get("any") or []
                grouped: dict[tuple, list] = {}
                for condition in conditions:
                    key = (condition["observation"], condition["op"])
                    grouped.setdefault(key, []).append(condition)
                for (observation, operator), group in grouped.items():
                    if len(group) < 2 or operator not in looser:
                        continue
                    values = {item["id"]: item["value"] for item in group}
                    if any(
                        isinstance(value, bool) or not isinstance(value, (int, float))
                        for value in values.values()
                    ):
                        continue
                    dominant = looser[operator](values.values())
                    dead = sorted(cid for cid, value in values.items() if value != dominant)
                    self.assertEqual(
                        dead,
                        [],
                        f"{scenario_id}:{section}.any on {observation} {operator}: "
                        f"{dead} can never fire — {values} collapses to {dominant}",
                    )

    def test_host_stress_observes_the_node_it_actually_injects(self) -> None:
        # 2026-07-28: 배치 고정에 맞춰 좌표를 갱신할 때 profiles.json의 주입 host는
        # 고쳤으나 컨트롤러 observation의 node= 파라미터는 그대로였다. 그 결과 F09-R은
        # tb-w1을 때리면서 tb-w3의 CPU를 재고 있었다 — success(node_cpu_util>=85)는
        # 유휴 노드라 영원히 서지 않고, 동시에 must_rule_out(node_cpu_util<50)이 즉시
        # 발화하는 자기-거부 구조다. F05-P도 동형이었다.
        #
        # 주입 좌표와 관측 좌표가 따로 노는 한 이 사고는 배치가 바뀔 때마다 재발한다.
        # locations.json이 alias→(host, node)를 함께 들고 있으므로 여기서 묶어 강제한다.
        host_to_node = {
            location["host"]: location["node"]
            for location in self.locations["locations"].values()
            if "node" in location and "host" in location
        }
        self.assertTrue(host_to_node, "worker locations must bind a k8s node name")

        scenario_parameters = self.profiles["profiles"]["host.stress"]["scenario_parameters"]
        parked = json.loads(
            (ROOT / "registry" / "controllers-parked.json").read_text(encoding="utf-8")
        )["controllers"]
        every_controller = {**parked, **self.controllers["controllers"]}

        for scenario_id, parameters in sorted(scenario_parameters.items()):
            controller = every_controller.get(scenario_id)
            if controller is None:
                continue
            expected_node = host_to_node.get(parameters["host"])
            self.assertIsNotNone(
                expected_node, f"{scenario_id} injects an unmapped host {parameters['host']}"
            )
            for observation in controller["observations"]:
                node = (observation.get("parameters") or {}).get("node")
                if node is None:
                    continue
                self.assertEqual(
                    node,
                    expected_node,
                    f"{scenario_id}.{observation['id']} observes {node} "
                    f"but the injection lands on {expected_node}",
                )

    def test_each_profile_supports_all_plan_actions_and_refuses_live(self) -> None:
        required = self.profiles["required_actions"]
        for profile_id, profile in self.profiles["profiles"].items():
            executor = ROOT / profile["executor"]
            for action in required:
                completed = subprocess.run(
                    [str(executor), action], check=True, text=True, capture_output=True
                )
                body = json.loads(completed.stdout)
                self.assertFalse(body["side_effects"])
                self.assertEqual(body["profile_id"], profile_id)
                self.assertEqual(body["action"], action)
            refused = subprocess.run(
                [str(executor), "run", "--live"], text=True, capture_output=True
            )
            self.assertEqual(refused.returncode, 3)

    def test_success_can_be_confirmed_before_the_injection_ends(self) -> None:
        # 6차 배치(2026-08-10)에서 세 시나리오가 **요구 스트릭을 실제로 채우고도**
        # 스킵됐다. 평가 순서가 `abort -> min_hold 조기 반환 -> must_rule_out ->
        # success` 라(adaptive.py:241 vs :264) min_hold 동안 스트릭은 쌓이지만
        # success 는 평가조차 되지 않는다. min_hold 가 끝났을 땐 주입이 이미
        # 약해져 스트릭이 깨져 있었다:
        #
        #   F15-H  ct=2  el=260·276·292·308 에서 스트릭 2   전부 reason=min_hold
        #   F20-R  ct=3  el=265·281        에서 스트릭 3   전부 reason=min_hold
        #   F15-T2 ct=3  el=372·388·405    에서 스트릭 2   전부 reason=min_hold
        #
        # 형제 계약(test_success_and_abort_do_not_share_a_signal_in_the_same_direction)의
        # 주석이 F15-T1 에 대해 이 구조를 이미 서술했지만 **abort 임계에 닿는
        # 경우만** 다뤘고, "주입이 그냥 끝나버리는" 쪽은 비어 있었다. 그래서
        # F15-H·F20-R 에 같은 위험이 있는지 아무도 확인하지 않았다.
        #
        # 여기서 고정하는 것: min_hold 가 끝난 뒤 **주입이 살아 있는 동안**
        # consecutive_ticks 개의 독립 관측이 들어갈 자리가 남아야 한다.
        # 스트릭은 틱이 아니라 독립 표본을 센다(adaptive.py `_updated_streaks`)
        # 이므로 간격은 max(관측 freshness, tick_interval) 이다.
        #
        #     min_hold + consecutive_ticks x spacing  <  주입 유효 종료
        #
        # 마지막 관측이 주입 종료와 **같은** 순간에 떨어지면 안 되므로 strict 다 —
        # 수리 전 F15-H 가 정확히 그 경계였다(480 + 2x60 = 600 = pg_hold 600).
        #
        # 주입 유효 종료를 레지스트리에서 읽을 수 있는 레벨만 검사한다
        # (pg_hold_seconds / runtime_seconds / ramp_up+hold+ramp_down, 필요하면
        # start_offset_seconds 를 더한다). 읽을 수 없는 형태는 건너뛴다 —
        # 기계가 답할 수 있는 데까지만 답하는 것이 조용히 틀린 답보다 낫다.
        #
        # ⚠️ 이 가드는 **필요조건이지 충분조건이 아니다.** 수리 전 레지스트리로
        # 돌려보면 F20-R 세 단(300+3x60 = 480 = 주입 종료)과 F15-H(480+2x60 = 600
        # = pg_hold 600)를 경계에서 잡지만 **F15-T2 는 못 잡는다** — 그쪽은
        # 600+3x60 = 780 < 840 으로 자리가 남아 있었고, 실제 원인은 피해가 그
        # 자리까지 이어지지 않은 것(실측 최대 스트릭 2 < ct 3)이었다. 자리가
        # 있다는 것과 그때까지 피해가 살아 있다는 것은 다른 문제이고, 후자는
        # 레지스트리가 알 수 없다. 여기서 red 가 안 뜬다고 성공 창이 열려 있다는
        # 뜻은 아니다.
        def seconds(value: str) -> int:
            match = re.fullmatch(r"(\d+)([sm])", value)
            assert match, value
            return int(match.group(1)) * (60 if match.group(2) == "m" else 1)

        def injection_end(parameters: dict) -> int | None:
            offset = int(parameters.get("start_offset_seconds", 0) or 0)
            for key in ("pg_hold_seconds", "runtime_seconds"):
                if key in parameters:
                    return offset + int(parameters[key])
            if {"ramp_up", "hold", "ramp_down"} <= set(parameters):
                return offset + sum(
                    seconds(parameters[key])
                    for key in ("ramp_up", "hold", "ramp_down")
                )
            return None

        problems = []
        for scenario_id in self.controllers["live_scenario_ids"]:
            controller = self.controllers["controllers"][scenario_id]
            success = controller.get("success") or {}
            conditions = (success.get("all") or []) + (success.get("any") or [])
            if not conditions:
                continue
            ticks = int(success.get("consecutive_ticks", 1))
            # 간격은 `freshness`(허용 staleness)가 아니라 질의의
            # `update_interval_sec` 다 — 러너가 독립 표본을 세는 창이 그것이다
            # (adaptive.py `_independence_sec`). 둘은 다르다: apm_service_p95 는
            # freshness_sec 120 / update_interval_sec 60 이고, 120 을 쓰면
            # F20-R·F15-P 가 실제로는 멀쩡한데 red 로 선다.
            queries = self.queries["queries"]
            intervals = {
                observation["id"]: int(
                    queries[observation["query_id"]].get("update_interval_sec", 0)
                )
                for observation in controller.get("observations", [])
                if observation.get("query_id") in queries
            }
            spacing = max(
                [seconds(controller["tick_interval"])]
                + [intervals.get(c["observation"], 0) for c in conditions]
            )
            needed = ticks * spacing
            for level in controller["profile"]["levels"]:
                end = injection_end(level["parameters"])
                if end is None:
                    continue
                min_hold = seconds(level["min_hold"])
                if min_hold + needed >= end:
                    problems.append(
                        f"{scenario_id}/{level['id']}: min_hold {min_hold}s + "
                        f"{ticks}x{spacing}s = {min_hold + needed}s 가 주입 종료 {end}s "
                        f"이후다 — 성공 창이 min_hold 안에서 닫힌다"
                    )
        self.assertEqual(problems, [], "\n".join(problems))

    def test_north_south_load_outlives_every_judgment_window(self) -> None:
        # 배치 #16 (2026-08-03, F19-P·F19-S 실증): 부하(ramp_up+hold+ramp_down)가
        # 판정 창보다 먼저 끝나면 시나리오-출처 관측(live.json)이 사라져,
        # 진짜 실패 사유("성공 조건 미달")가 safety_observation_unavailable로
        # 덮이고 전이 사유로 분류돼 자동 재시도 2회를 태운다(실패 하나당 런 3개).
        # 동반 부하는 primary의 판정 창(최장 레벨 timeout)보다 60초 이상 오래
        # 살아야 한다. primary 부하는 반대 계약(timeout이 자기 부하를 덮는다,
        # test_level_timeout_covers_its_own_load_profile)과 함께 성립해야 하므로
        # 공백 0 — timeout == 부하 길이 — 만 허용된다.
        def seconds(value: str) -> int:
            match = re.fullmatch(r"(\d+)([sm])", value)
            assert match, value
            return int(match.group(1)) * (60 if match.group(2) == "m" else 1)

        margin = 60
        companion_params = self.profiles["profiles"]["load.north_south"][
            "scenario_parameters"
        ]
        problems = []
        for scenario_id, controller in self.controllers["controllers"].items():
            profile = controller["profile"]
            levels = profile["levels"]
            if profile.get("primary_ref") == "load.north_south":
                for level in levels:
                    parameters = level["parameters"]
                    if not {"ramp_up", "hold", "ramp_down"} <= set(parameters):
                        continue
                    duration = sum(
                        seconds(parameters[key])
                        for key in ("ramp_up", "hold", "ramp_down")
                    )
                    timeout = seconds(level["timeout"])
                    if duration != timeout:
                        problems.append(
                            f"{scenario_id}/{level['id']}: load {duration}s != timeout {timeout}s"
                        )
            elif "load.north_south" in (profile.get("companion_refs") or []):
                parameters = companion_params.get(scenario_id)
                if parameters is None:
                    problems.append(f"{scenario_id}: companion load has no parameters")
                    continue
                duration = sum(
                    seconds(parameters[key])
                    for key in ("ramp_up", "hold", "ramp_down")
                )
                timeout = max(seconds(level["timeout"]) for level in levels)
                if duration < timeout + margin:
                    problems.append(
                        f"{scenario_id}: companion load {duration}s < timeout {timeout}s + {margin}s"
                    )
        self.assertFalse(problems, "\n".join(problems))

    def test_loadgen_signals_require_a_profile_that_produces_them(self) -> None:
        """판정이 부하 산출물을 읽으면 부하를 만드는 프로파일이 있어야 한다.

        `loadgen_summary`/`http_probe` 어댑터는 `/tmp/rca-scenario-<ID>-live.json`을
        읽는다. 그 파일은 `load.*` 프로파일이 만든다. 둘이 어긋나면 신호가 **런 내내
        사용 불가**가 되고, 그 신호를 보는 게이트는 영원히 판정을 못 내린다.

        F15-T1이 그랬다(2026-08-04): companion이 하나도 없는데 success 조건이
        `checkout_5xx_rate`를 봤다. 두 주입(food OOMKilled, commerce 잠금 세션 20)이
        모두 성공했는데도 성공은 구조적으로 불가능했고, 재시작이 중단 예산에 닿아
        aborted로 끝났다. 같은 구멍이 F15-P·F14-P에도 있었다 — 그쪽은 success가 아니라
        **recovery**가 읽으므로, 실패가 그 시나리오에서 끝나지 않고 전역 DIRTY가 된다.

        primary도 부하를 만들 수 있다(F07-H·F11-R의 surge가 곧 주입이다).
        """
        loadgen_adapters = {"loadgen_summary", "http_probe"}
        loadgen_queries = {
            query_id
            for query_id, spec in self.queries["queries"].items()
            if spec.get("adapter") in loadgen_adapters
            # target_health는 http_probe지만 게이트웨이 URL을 직접 찌른다 —
            # live.json과 무관하므로 이 계약의 대상이 아니다(07-24 과매치).
            and query_id != "http.target_health"
        }
        self.assertTrue(loadgen_queries, "부하 산출물 질의를 하나도 못 찾았다")

        offenders = {}
        for scenario_id, controller in self.controllers["controllers"].items():
            profile = controller.get("profile") or {}
            refs = [profile.get("primary_ref") or profile.get("approved_profile_id") or ""]
            refs += profile.get("companion_refs") or []
            if any(str(ref).startswith("load.") for ref in refs):
                continue
            reading = {
                obs["id"]
                for obs in controller.get("observations") or []
                if obs.get("query_id") in loadgen_queries
                # domain 한정은 시나리오 자신의 live.json이 아니라 상주 baseline
                # 유닛의 문서를 읽는다(2026-08-06, 러너 2b01f43). 그 문서는 부하
                # companion과 무관하게 항상 존재하므로 이 계약의 위반이 아니다.
                and "domain" not in (obs.get("parameters") or {})
            }
            if not reading:
                continue
            judged = set()
            for gate in ("success", "escalate", "must_rule_out", "abort", "recovery"):
                block = controller.get(gate) or {}
                for cond in (block.get("all") or []) + (block.get("any") or []):
                    if cond.get("observation") in reading:
                        judged.add(f"{gate}:{cond['observation']}")
            if judged:
                offenders[scenario_id] = sorted(judged)

        # 2026-08-04 배치가 찾은 미수리 3종(F14-P·F15-P·F15-T1)은 2026-08-06에
        # 전부 해소됐다 — 판정이 읽는 관측을 domain 한정으로 옮겨 상주 baseline
        # 유닛이 생산자가 됐다. 목록은 이제 비어 있어야 하며, 새 항목이 생기면
        # 이 테스트가 그 자리에서 막는다. 라이브에서만 보이던 결함을 레지스트리
        # 단계로 끌어내리는 것이 이 검사의 목적이다.
        self.assertEqual(
            offenders,
            {},
            "판정이 읽는 부하 신호를 아무도 만들지 않는다: "
            + json.dumps(offenders, ensure_ascii=False, sort_keys=True),
        )

    def test_companionless_controllers_must_domain_qualify_their_loadgen_reads(self) -> None:
        # 게이트가 안 보는 관측이라도, companion 없는 시나리오가 자기 live.json을
        # 읽으면 그 신호는 런 내내 죽어 있다 — 표시만 안 될 뿐 같은 병이다.
        # F14-P는 transfer_2xx_rate에 @core-banking을 붙이면서 entry_health만
        # 빠뜨렸다(2026-08-06 발견). 관측 전체에 계약을 건다.
        loadgen_adapters = {"loadgen_summary", "http_probe"}
        loadgen_queries = {
            query_id
            for query_id, spec in self.queries["queries"].items()
            if spec.get("adapter") in loadgen_adapters
            and query_id != "http.target_health"
        }
        for scenario_id, controller in self.controllers["controllers"].items():
            profile = controller.get("profile") or {}
            refs = [profile.get("primary_ref") or profile.get("approved_profile_id") or ""]
            refs += profile.get("companion_refs") or []
            if any(str(ref).startswith("load.") for ref in refs):
                continue
            for obs in controller.get("observations") or []:
                if obs.get("query_id") in loadgen_queries:
                    self.assertIn(
                        "domain", obs.get("parameters") or {},
                        f"{scenario_id}:{obs['id']} — companion 없는 시나리오의 "
                        "부하 관측은 domain을 한정해야 한다",
                    )

    def test_f63r_rules_out_the_account_and_db_branch_by_balance_reads(self) -> None:
        # 2026-10-20: F63-R-run-81153e98 은 동반 부하 거래 내역 질의로 Oracle CPU 가 차 account,
        # transfer Hikari 가 고갈됐고, 러너 성공이 첫 OOM 보다 30초 앞서 DB 갈래 5xx 로 섰다. 그때
        # 동반 부하 잔액 조회(nginx → account 직행, api 를 거치지 않음) 비정상 비율이 0.02~0.18 이었다.
        # 이 값이 0.05 이상 2틱이면 api 스레드 누수가 아니라 account 나 DB 갈래로 배제한다.
        controller = self.controllers["controllers"]["F63-R"]
        observation = next(o for o in controller["observations"] if o["id"] == "balance_read_nonok_rate")
        self.assertEqual(observation["adapter"], "loadgen_summary")
        self.assertEqual(observation["query_id"], "loadgen.read_step_status_rate")
        # domain 한정 없음 = 동반 부하(transfer-balance-surge.js)의 live 문서를 읽는다.
        self.assertNotIn("domain", observation.get("parameters") or {})
        rules = {rule["id"]: rule for rule in controller["must_rule_out"]["any"]}
        guard = rules["account-path-failing"]
        self.assertEqual(
            (guard["observation"], guard["op"], guard["value"]),
            ("balance_read_nonok_rate", "gte", 0.05),
        )
        self.assertEqual(controller["must_rule_out"]["consecutive_ticks"], 2)
        # 기존 배제 셋은 그대로 남는다.
        self.assertTrue({"load-not-delivered", "transfer-down", "oracle-down"} <= set(rules))
        # F47-R 은 account 포화가 설계 기전이라 잔액 조회 지연과 실패가 정답 쪽 증상이다.
        # 같은 가드를 걸면 설계 피해를 스스로 배제하므로 두지 않는다.
        f47r_rules = self.controllers["controllers"]["F47-R"]["must_rule_out"]["any"]
        self.assertNotIn("balance_read_nonok_rate", {rule["observation"] for rule in f47r_rules})


if __name__ == "__main__":
    unittest.main()


class CorrespondencePairTests(unittest.TestCase):
    """대조 쌍 레지스트리(docs/scenario-redesign-wip/correspondence-pairs-0807.md)의 가드.

    2026-08-07에 드리프트를 다섯 겹 이상 찾았는데 매번 **앞의 것을 고친 뒤에야 다음이
    드러났다**. 그건 운에 기댄 발견이라, "무엇이 무엇과 일치해야 하는가"를 목록으로
    관리하고 그중 기계화 가능한 것을 여기로 옮긴다.
    """

    @classmethod
    def setUpClass(cls) -> None:
        root = Path(__file__).resolve().parent.parent
        cls.root = root
        cls.catalog = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
        cls.controllers = json.loads(
            (root / "registry" / "controllers.json").read_text(encoding="utf-8")
        )["controllers"]
        parked = json.loads(
            (root / "registry" / "controllers-parked.json").read_text(encoding="utf-8")
        )
        cls.parked = parked.get("controllers", parked)

    def test_parked_controllers_stay_out_of_the_live_registry(self) -> None:
        """파킹된 컨트롤러 사본이 live 레지스트리와 겹치면 두 벌이 따로 낡는다.

        c887e20이 F02-H·F21-P·F21-Q를 controllers.json에서 controllers-parked.json으로
        옮겼다. 두 곳에 같은 시나리오가 남으면 어느 쪽이 정본인지 알 수 없고, 승격할 때
        낡은 사본이 되살아난다 — F21-Q의 산문이 이미 그 위험을 보여준다(파킹 사본은
        host.stress인데 a709606의 재설계는 app.control이다, §19).

        readiness=parked인데 파킹 사본이 없는 것은 정상이다. 07-27 감사에서 컨트롤러를
        가진 적 없이 파킹된 것들이 있다.
        """
        readiness = {row["id"]: row["readiness"] for row in self.catalog["scenarios"]}
        both = sorted(set(self.controllers) & set(self.parked))
        self.assertEqual(
            both, [], f"controllers.json과 controllers-parked.json에 동시에 있다: {both}"
        )
        not_parked = sorted(
            scenario_id
            for scenario_id in self.parked
            if readiness.get(scenario_id) != "parked"
        )
        self.assertEqual(
            not_parked,
            [],
            f"파킹 사본이 있는데 readiness가 parked가 아니다: {not_parked}",
        )

    def test_shell_gate_catalog_pins_match_the_catalog(self) -> None:
        """test-scenarios.sh의 하드코딩 개수를 pytest에서도 전부 한 번에 본다.

        그 게이트는 `set -e`라 **첫 실패에서 죽는다.** 그래서 c887e20이 남긴 낡은 핀이
        08-06부터 세 번에 걸쳐 하나씩만 드러났다(8d1ef6b가 ready/parked·adaptive를,
        2b02a98이 ready_live를). 핀 자체는 거버넌스 결정이라 유지하되, **어긋난 것을
        모아서 한 번에** 보고하면 같은 일이 반복되지 않는다.
        """
        gate = (self.root / "test-scenarios.sh").read_text(encoding="utf-8")
        pattern = re.compile(
            r"""select\(\.(readiness|load_mode)=="([a-z-]+)"\)\]\s*\|\s*length'\s*"\$catalog"\)"\s*-eq\s*(\d+)"""
        )
        pinned = [
            (field, value, int(count)) for field, value, count in pattern.findall(gate)
        ]
        self.assertTrue(pinned, "test-scenarios.sh에서 핀을 하나도 못 읽었다 — 형식이 바뀌었나")
        problems = []
        for field, value, count in pinned:
            actual = sum(1 for row in self.catalog["scenarios"] if row[field] == value)
            if actual != count:
                problems.append(f"{field}={value}: 핀 {count} != 실제 {actual}")
        self.assertFalse(
            problems,
            "test-scenarios.sh의 핀이 카탈로그와 어긋난다(승격·강등·파킹 커밋과 핀 갱신은 "
            "같은 커밋에 있어야 한다):\n" + "\n".join(problems),
        )


class DecoyDeploymentPolicyTests(unittest.TestCase):
    """registry/decoy-deployments.json (testbed v4 U7): the runner's harmless
    deployments may only touch what the manifests say is safe to touch."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.policy = json.loads((ROOT / "registry" / "decoy-deployments.json").read_text(encoding="utf-8"))
        drift_spec = importlib.util.spec_from_file_location("image_drift_check", ROOT / "image-drift-check.py")
        drift = importlib.util.module_from_spec(drift_spec)
        drift_spec.loader.exec_module(drift)
        repo = ROOT.parents[1]
        cls.workloads = drift.load_manifests(repo)
        cls.manifest_text = {}
        for domain in drift.DOMAINS:
            for path in sorted((repo / domain / "k8s").glob("*.yaml")):
                for document in re.split(r"(?m)^---\s*$", path.read_text(encoding="utf-8")):
                    name = re.search(r"(?m)^  name:\s*(\S+)", document)
                    namespace = re.search(r"(?m)^  namespace:\s*(\S+)", document)
                    if re.search(r"(?m)^kind:\s*Deployment\b", document) and name and namespace:
                        cls.manifest_text[(namespace.group(1), name.group(1))] = document

    def k8s_targets(self) -> list[dict]:
        return [t for t in self.policy["targets"] if t.get("transport") != "vm"]  # the runner says "kubernetes" (rv-t4u L4)

    def test_targets_are_app_deployments_with_their_manifest_identity(self) -> None:
        for target in self.k8s_targets():
            key = (target["namespace"], target["deployment"])
            with self.subTest(key=key):
                containers = self.workloads.get(("Deployment", *key))
                self.assertIsNotNone(containers, "not a Deployment in the manifests")
                self.assertIn(target["container"], containers)
                document = self.manifest_text[key]
                self.assertRegex(
                    document,
                    rf'OTEL_SERVICE_NAME\s*\n\s*value:\s*"{re.escape(target["service_name"])}"',
                )
                self.assertIn(f'lucida.target_id={target["target_id"]}', document)
                # Stores, caches, mocks and the entry nginx run public images and
                # lose state or traffic on a restart; only the app images qualify.
                image = containers[target["container"]]
                self.assertNotIn("/", image)
                self.assertFalse(image.startswith(("nginx", "redis", "postgres", "mysql")), image)

    def test_every_app_deployment_is_a_candidate(self) -> None:
        apps = {
            (namespace, name)
            for (kind, namespace, name), containers in self.workloads.items()
            if kind == "Deployment"
            and all("/" not in image and not image.startswith(("nginx", "redis")) for image in containers.values())
        }
        listed = {(t["namespace"], t["deployment"]) for t in self.k8s_targets()}
        self.assertEqual(listed, apps)

    def test_maxsurge_zero_deployments_get_no_rollout(self) -> None:
        for target in self.k8s_targets():
            document = self.manifest_text[(target["namespace"], target["deployment"])]
            surge_zero = re.search(r"maxSurge:\s*0\b", document) is not None
            self.assertEqual(target["rollout_ok"], not surge_zero, target["deployment"])

    def test_windows_keep_rollouts_out_of_the_buffer(self) -> None:
        windows = self.policy["windows"]
        self.assertLess(self.policy["rollout_timeout_sec"], windows["near_fault"]["end_before_buffer_sec"])
        self.assertEqual(
            windows["normal"]["end_before_buffer_sec"], windows["near_fault"]["start_before_buffer_sec"]
        )
        for window in windows.values():
            self.assertIn("0", window["count_weights"])
            self.assertGreater(window["count_weights"]["0"], 0)
            self.assertGreater(max(int(count) for count in window["count_weights"]), 1)
        self.assertEqual(
            set(self.policy["kind_weights"]),
            {"restart", "config_rollout", "configmap", "annotation", "war_redeploy", "config_reapply"},
        )
        self.assertEqual(set(self.policy["relation_weights"]), {"on_path", "same_domain", "off_domain"})

    def test_user_decisions_2026_11_09(self) -> None:
        """Decoys stay off the fault path, and until the product records
        Deployment changes (plan P4) the only kind on is a restart rollout.
        The other kinds stay in the policy as weights, switched off."""
        self.assertEqual(self.policy["relation_weights"]["on_path"], 0)
        enabled = {kind for kind, weight in self.policy["kind_weights"].items() if weight > 0}
        # Kubernetes: restart only (11-09). VM (civil-petition): both operator kinds, command session 11-20 (T4U).
        self.assertEqual(enabled, {"restart", "war_redeploy", "config_reapply"})
        self.assertIn(self.policy["path_scope"], {"mentioned", "scored"})
        # Exclusions come from the answer key at plan time, not a hand list.
        self.assertEqual(self.policy["scenario_exclusions"], {})

    def test_domain_namespaces_and_configmap_exist(self) -> None:
        namespaces = {namespace for (_, namespace, _) in self.workloads}
        vm_domains = {"civil-petition": "civil-petition-vm", "civil-petition-sms": "civil-petition-sms-vm"}
        k8s = {d: n for d, n in self.policy["domain_namespaces"].items() if d not in vm_domains}
        self.assertEqual(set(k8s.values()), namespaces)
        # The VM domains' names differ from the domains (an answer key names the domain in its text); T and S
        # (ST4, spec-testbed-sms-only.md 7-6) each have their own.
        for domain, namespace in vm_domains.items():
            self.assertEqual(self.policy["domain_namespaces"][domain], namespace)
            self.assertNotIn(namespace, namespaces)
        repo = ROOT.parents[1]
        for domain in ("commerce", "core-banking", "food-delivery"):
            text = (repo / domain / "k8s" / "02-configmaps.yaml").read_text(encoding="utf-8")
            self.assertRegex(text, rf"(?m)^  name:\s*{self.policy['configmap']['name']}\s*$")
            self.assertNotIn(self.policy["configmap"]["key"], text)


    def test_vm_targets_are_the_operator_decoys_of_the_inventory(self) -> None:
        """T4U: every civil-petition VM target names a VM that operator_session.py --decoy takes for each of its
        kinds, its 119 server target id from the T targets file, and nothing of Kubernetes."""
        import sys as _sys
        profiles = str(ROOT / "profiles")
        _sys.path.insert(0, profiles)
        try:
            spec = importlib.util.spec_from_file_location("operator_session_decoys", ROOT / "profiles" / "operator_session.py")
            sess = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(sess)
        finally:
            _sys.path.remove(profiles)
        inventory = ROOT.parents[1] / "civil-petition" / "deploy" / "inventory"
        # T and S (ST4): each testbed's targets file, namespace and decoy VMs. S has no WAS decoy until a tomcat
        # restart is measured harmless there (2026-12-22, review-decoy01a recommendation 1).
        testbeds = {"civil-petition-vm": ("t.targets.json", "civil-petition", ["was01", "was02", "web01"]),
                    "civil-petition-sms-vm": ("s.targets.json", "civil-petition-sms", ["websvr01"])}
        server_ids, domain_of = {}, {}
        for namespace, (name, domain, _) in testbeds.items():
            targets_file = json.loads((inventory / name).read_text())
            self.assertEqual(targets_file["domain"], domain)
            server_ids[namespace] = {s["name"]: s["target_id"] for s in targets_file["servers"]}
            domain_of[namespace] = domain
        vm_targets = [t for t in self.policy["targets"] if t.get("transport") == "vm"]
        self.assertEqual({t["namespace"] for t in vm_targets}, set(testbeds))
        for namespace, (_, _, nodes) in testbeds.items():
            self.assertEqual(sorted(t["node"] for t in vm_targets if t["namespace"] == namespace), nodes)
        vm_kinds = set(sess.DECOYS)
        self.assertEqual(vm_kinds, {"war_redeploy", "config_reapply"})
        for target in vm_targets:
            with self.subTest(node=target["node"]):
                namespace = target["namespace"]
                self.assertEqual(target["deployment"], f"petition-{target['node']}")
                self.assertEqual(target["service_name"], target["node"])
                # Role names for an answer key that names the role, never another VM's name (rv-t4u L5).
                self.assertEqual(target["aliases"], ["WAS"] if target["node"].startswith("was") else ["웹 서버"])
                self.assertEqual(target["target_id"], server_ids[namespace][target["node"]])
                self.assertTrue(target["kinds"] and set(target["kinds"]) <= vm_kinds)
                for kind in target["kinds"]:
                    self.assertIn(target["node"], sess.decoy_nodes(kind, domain_of[namespace]))
                    self.assertGreater(self.policy["kind_weights"][kind], 0)
        # The shared-name rule (U7b; S design 7-6): T and S run the same application, so a role name or container one
        # answer key names is written for both testbeds (both are then excluded, the safe side), and the VM names that
        # make a target's own name never repeat across them.
        roles = {ns: {(t["container"], tuple(t["aliases"]), tuple(t["kinds"])) for t in vm_targets if t["namespace"] == ns}
                 for ns in testbeds}
        # S keeps only its web server until a tomcat restart is measured harmless there (2026-12-22): every S role is
        # one of T's, written the same way.
        self.assertEqual(roles["civil-petition-sms-vm"], {("apache2", ("웹 서버",), ("config_reapply",))})
        self.assertLessEqual(roles["civil-petition-sms-vm"], roles["civil-petition-vm"])
        names = {ns: {t["deployment"] for t in vm_targets if t["namespace"] == ns} for ns in testbeds}
        self.assertFalse(names["civil-petition-vm"] & names["civil-petition-sms-vm"])
        # The gap the runner draws between a decoy's change and revert (vm_hold_sec): the whole range of the recorded
        # injections' durations (command session 11-21), counted from the record the policy names.
        record = json.loads((ROOT / "registry" / "recorded-injection-durations.json").read_text(encoding="utf-8"))
        seconds = record["seconds"]
        self.assertEqual(len(seconds), 129)
        self.assertEqual(seconds, sorted(seconds))
        self.assertTrue(all(isinstance(v, int) and v > 0 for v in seconds))
        self.assertEqual(self.policy["vm_hold_sec"], {"min": min(seconds), "max": max(seconds)})
        self.assertEqual(self.policy["vm_hold_sec"], {"min": 96, "max": 1878})
        self.assertIn(f"({max(seconds) + 600}초)", self.policy["_note"])
        # Every VM that takes a decoy kind is a target with that kind, on each testbed; Kubernetes targets take no
        # VM kind.
        # The one exception (2026-12-22, review-decoy01a recommendation 1): the CLI still takes war_redeploy on the S
        # WAS, the policy leaves them out until a tomcat restart is measured harmless on S.
        held_out = {("war_redeploy", "civil-petition-sms"): ["wassvr01", "wassvr02"]}
        for kind in vm_kinds:
            for namespace, domain in domain_of.items():
                self.assertEqual(sorted(sess.decoy_nodes(kind, domain)),
                                 sorted([t["node"] for t in vm_targets if kind in t["kinds"] and t["namespace"] == namespace]
                                        + held_out.get((kind, domain), [])))
            self.assertEqual(sorted(sess.decoy_nodes(kind, None)),
                             sorted([t["node"] for t in vm_targets if kind in t["kinds"]]
                                    + [node for (k, _), nodes in held_out.items() if k == kind for node in nodes]))
        for target in self.k8s_targets():
            self.assertNotIn("kinds", target)
            self.assertNotIn("node", target)


class ObservationOutageLedgerTests(unittest.TestCase):
    """registry/observation-outages.json (testbed v4 G2META, Q19 A): the runner reads
    this ledger every golden restore and records the outage edge cells that fall in
    the observer's 21-day bucket window. Every record is a span with its source; the
    runner refuses the whole file on one bad record, so keep every record parseable."""

    UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    @classmethod
    def setUpClass(cls) -> None:
        cls.ledger = json.loads((ROOT / "registry" / "observation-outages.json").read_text(encoding="utf-8"))

    def test_every_record_is_a_sourced_utc_span(self) -> None:
        self.assertEqual(self.ledger["schema_version"], 1)
        records = self.ledger["outages"]
        self.assertIsInstance(records, list)
        self.assertEqual(len({r["id"] for r in records}), len(records))
        for record in records:
            with self.subTest(id=record.get("id")):
                self.assertTrue(isinstance(record["id"], str) and record["id"])
                self.assertRegex(record["start"], self.UTC)
                self.assertRegex(record["end"], self.UTC)
                self.assertLess(record["start"], record["end"])
                self.assertTrue(record["source"].strip())
                self.assertTrue(record["target"].strip())
                self.assertIsNone(INJECTION_TRACE.search(json.dumps(record, ensure_ascii=False)))

    def test_the_119_soft_lockup_is_on_record(self) -> None:
        """119 stopped from the 10-30T17:03Z journal end (degrading 30 minutes before)
        until every pod was Ready again at 11-09 17:12 KST (board.md 11-09 17:15)."""
        record = next(r for r in self.ledger["outages"] if r["id"] == "119-2026-10-30-soft-lockup")
        self.assertEqual((record["start"], record["end"]), ("2026-10-30T16:33:00Z", "2026-11-09T08:12:00Z"))
        self.assertIn("board.md", record["source"])

    def test_testbed_faults_name_a_path_the_answer_keys_know(self) -> None:
        """kind testbed_fault (v4 ORAFIX, Q25 answer 3): a fault outside the runner, written by hand. Its
        scope must use the scenario-metadata domain values and answer-key service names, or no recording
        would ever be marked (the runner matches them exactly)."""
        metadata = json.loads((ROOT / "registry" / "scenario-metadata.json").read_text(encoding="utf-8"))["scenarios"]
        domains = {v.get("domain") for v in metadata.values()} - {None}
        services = set()
        for entry in metadata.values():
            scoring = entry.get("scoring") or {}
            services.update(scoring.get("accept") or [])
            services.update(scoring.get("partial") or [])
        faults = [r for r in self.ledger["outages"] if "kind" in r]
        self.assertTrue(faults)
        for record in faults:
            with self.subTest(id=record["id"]):
                self.assertEqual(record["kind"], "testbed_fault")
                scope = record["scope"]
                self.assertTrue(scope.get("domains") or scope.get("services"))
                self.assertLessEqual(set(scope.get("domains", [])), domains)
                self.assertLessEqual(set(scope.get("services", [])), services)

    def test_the_bank_oracle_stall_is_on_record(self) -> None:
        """11-16 10:20:14 KST tb-w2 weekly fstrim stalled the bank Oracle until the pod was recreated;
        the apps were Ready again at 11-17 17:51:40 KST (agent-out ORA.md, APORA.md). The bank path and
        the commerce checkout path through payment (payment calls the bank transfer) carry the mark."""
        record = next(r for r in self.ledger["outages"] if r["id"] == "banking-oracle-2026-11-16-stall")
        self.assertEqual((record["start"], record["end"]), ("2026-11-16T01:20:14Z", "2026-11-17T08:51:40Z"))
        self.assertEqual(record["scope"]["domains"], ["core-banking"])
        self.assertIn("commerce-payment", record["scope"]["services"])
        self.assertIn("ORA.md", record["source"])
        self.assertIn("APORA.md", record["source"])


class BankingOracleSelfRecoveryTests(unittest.TestCase):
    """core-banking/k8s/10-oracle.yaml (testbed v4 ORAFIX, Q25 answer 1 ②): a container restart after
    Oracle was killed must start again without a person. The container runs oracle-ipc-clean.sh before
    the image entrypoint; it removes the dead instance's SGA and semaphores (sysresv -f) only when no
    segment of the oracle user is attached and no Oracle background process runs. The grace period lets
    the entrypoint's shutdown immediate finish."""

    MANIFEST = ROOT.parents[1] / "core-banking" / "k8s" / "10-oracle.yaml"
    SHM_HEADER = ("       key      shmid perms                  size  cpid  lpid nattch   uid   gid  cuid  cgid"
                  "      atime      dtime      ctime                   rss                  swap\n")
    SEM_HEADER = "       key      semid perms      nsems   uid   gid  cuid  cgid      otime      ctime\n"

    @classmethod
    def setUpClass(cls) -> None:
        import yaml

        cls.text = cls.MANIFEST.read_text(encoding="utf-8")
        docs = [d for d in yaml.safe_load_all(cls.text) if d]
        cls.sts = next(d for d in docs if d["kind"] == "StatefulSet")
        cls.cm = next(d for d in docs if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "oracle-ipc-clean")
        cls.script = cls.cm["data"]["oracle-ipc-clean.sh"]

    def test_the_container_cleans_first_then_execs_the_image_entrypoint(self) -> None:
        pod = self.sts["spec"]["template"]["spec"]
        container = next(c for c in pod["containers"] if c["name"] == "oracle")
        self.assertEqual(pod["terminationGracePeriodSeconds"], 300)
        # The image has ENTRYPOINT ["container-entrypoint.sh"] and no CMD: the wrapper gets it as its
        # argument and execs it, so PID 1 and the entrypoint's SIGTERM trap stay the image's.
        self.assertEqual(container["command"],
                         ["/bin/bash", "/opt/testbed-ipc-clean/oracle-ipc-clean.sh", "container-entrypoint.sh"])
        self.assertNotIn("args", container)
        mount = next(m for m in container["volumeMounts"] if m["name"] == "ipc-clean")
        self.assertEqual((mount["mountPath"], mount.get("readOnly")), ("/opt/testbed-ipc-clean", True))
        volume = next(v for v in pod["volumes"] if v["name"] == "ipc-clean")
        self.assertEqual(volume["configMap"]["name"], self.cm["metadata"]["name"])
        self.assertEqual(self.cm["metadata"]["namespace"], self.sts["metadata"]["namespace"])
        # An initContainer would not help: it runs only when a new sandbox (with a new, empty IPC
        # namespace) is made, never on a container restart inside the old one.
        self.assertNotIn("initContainers", pod)
        # The probes and the mounts the rest of the stack relies on are unchanged.
        self.assertEqual(container["livenessProbe"], {"exec": {"command": ["healthcheck.sh"]}, "periodSeconds": 30,
                                                      "timeoutSeconds": 10, "failureThreshold": 5})
        mounts = {(m["name"], m["mountPath"]) for m in container["volumeMounts"]}
        self.assertLessEqual({("oracledata", "/opt/oracle/oradata"), ("oracledata", "/opt/oracle/diag"),
                              ("init-scripts", "/container-entrypoint-initdb.d"),
                              ("startdb-scripts", "/container-entrypoint-startdb.d")}, mounts)
        self.assertIsNone(INJECTION_TRACE.search(self.script))

    def test_answer_key_line_anchors_still_point_at_the_same_lines(self) -> None:
        """Answer keys cite 10-oracle.yaml by line (5-7, 13, 22-23, 43-49, 82-106): new items must not
        move them."""
        lines = self.text.splitlines()
        expected = {5: "kind: StatefulSet", 7: "  name: testbed-oracle", 13: "  replicas: 1",
                    22: "      nodeSelector:", 23: "        kubernetes.io/hostname: tb-w2",
                    43: "          resources:", 45: "              cpu: 500m", 46: "              memory: 2Gi",
                    48: "              cpu: 2000m", 49: "              memory: 4Gi", 82: "kind: Service",
                    84: "  name: testbed-oracle", 97: "  name: testbed-oracle-external", 106: "      nodePort: 30308"}
        for number, line in expected.items():
            with self.subTest(line=number):
                self.assertEqual(lines[number - 1], line)

    # ---------------------------------------------------------------- the script itself

    def _world(self, base: Path, *, segments, semaphores=(), procs=(), sysresv="removes", shm_files=()):
        """A fake /proc (sysvipc tables and process comm files), /dev/shm, and sysresv.
        segments: (shmid, nattch, uid); semaphores: (semid, uid)."""
        proc = base / "proc"
        (proc / "sysvipc").mkdir(parents=True)
        (proc / "sysvipc" / "shm").write_text(self.SHM_HEADER + "".join(
            f"         0 {shmid:10d}   600 1593835520    29  1387 {nattch:6d} {uid:5d} {uid:5d} {uid:5d} {uid:5d}"
            f" 1794906340 1794906341 1794905447 1577058304 0\n" for shmid, nattch, uid in segments))
        (proc / "sysvipc" / "sem").write_text(self.SEM_HEADER + "".join(
            f"  86774516 {semid:10d}   600        204 {uid:5d} {uid:5d} {uid:5d} {uid:5d} 1794906343 1794906318\n"
            for semid, uid in semaphores))
        for pid, comm in procs:
            (proc / str(pid)).mkdir()
            (proc / str(pid) / "comm").write_text(comm + "\n")
        shm = base / "shm"
        shm.mkdir()
        for name in shm_files:
            (shm / name).write_text("x")
        (shm / "orahpatch_FREE").mkdir()
        calls = base / "sysresv.calls"
        tool = base / "sysresv"
        if sysresv == "removes":
            body = (f'printf "%s\\n" "$*" >>{calls}\n'
                    f'head -1 {proc}/sysvipc/shm >{base}/t && mv {base}/t {proc}/sysvipc/shm\n'
                    f'head -1 {proc}/sysvipc/sem >{base}/t && mv {base}/t {proc}/sysvipc/sem\n')
        else:  # leaves everything, as a sysresv that judged the instance alive would
            body = f'printf "%s\\n" "$*" >>{calls}\necho "Oracle Instance alive for sid FREE"\n'
        if sysresv is not None:
            tool.write_text("#!/usr/bin/env bash\n" + body)
            tool.chmod(0o755)
        script = base / "oracle-ipc-clean.sh"
        script.write_text(self.script)
        return script, proc, shm, tool, calls

    def _run(self, base: Path, script: Path, proc: Path, shm: Path, tool: Path, *args: str):
        marker = base / "entrypoint.ran"
        env = {**os.environ, "IPC_CLEAN_PROC_ROOT": str(proc), "IPC_CLEAN_SHM_DIR": str(shm),
               "IPC_CLEAN_SYSRESV": str(tool), "ORACLE_SID": "FREE", "IPC_CLEAN_ATTACH_WAIT": "0",
               **getattr(self, "extra_env", {})}
        if not args:
            args = ("bash", "-c", f'echo "$$ $*" >{marker}', "entry", "one", "two")
        process = subprocess.Popen(["bash", str(script), *args], env=env, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True)
        out, _ = process.communicate(timeout=30)
        ran = marker.read_text().split() if marker.exists() else None
        return process, out, ran

    def test_a_dead_instances_ipc_is_removed_before_the_entrypoint(self) -> None:
        import tempfile

        me = os.getuid()
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            script, proc, shm, tool, calls = self._world(
                base, segments=[(0, 0, me), (1, 0, me), (3, 0, me), (7, 0, me + 1)],
                semaphores=[(3, me)], procs=[(1, "bash"), (12, "sleep")],
                shm_files=["ora_793455d4_ab56eaf7_14_KSTRCB_MGA_NMSPC_0_0.dat", "other.dat"])
            process, out, ran = self._run(base, script, proc, shm, tool)
            self.assertEqual(calls.read_text().split("\n")[0], "-f -l FREE", out)
            self.assertFalse((shm / "ora_793455d4_ab56eaf7_14_KSTRCB_MGA_NMSPC_0_0.dat").exists(), out)
            self.assertTrue((shm / "other.dat").exists())
            self.assertTrue((shm / "orahpatch_FREE").is_dir())
            self.assertIn("done: no shared memory or semaphores", out)
            # exec, not a child: the entrypoint runs in the wrapper's own process (PID 1 in the pod)
            # with the arguments it was given.
            self.assertEqual(ran, [str(process.pid), "one", "two"], out)
            self.assertEqual(process.returncode, 0)

    def test_nothing_is_removed_while_an_instance_may_be_alive(self) -> None:
        import tempfile

        me = os.getuid()
        cases = {
            # a segment with a process attached: an instance runs, perhaps where this container cannot see
            "attached": dict(segments=[(0, 0, me), (1, 61, me)], semaphores=[(3, me)]),
            # a background process of a running instance in this container
            "pmon": dict(segments=[(0, 0, me)], semaphores=[(3, me)], procs=[(85, "ora_pmon_FREE")]),
            "lgwr": dict(segments=[(0, 0, me)], procs=[(82, "ora_lgwr_FREE")]),
            # nothing of this user: another user's segment is never touched
            "other user": dict(segments=[(7, 0, me + 1)], semaphores=[(4, me + 1)]),
            "nothing": dict(segments=[]),
        }
        for name, world in cases.items():
            with self.subTest(case=name), tempfile.TemporaryDirectory() as raw:
                base = Path(raw)
                script, proc, shm, tool, calls = self._world(base, shm_files=["ora_793455d4_x.dat"], **world)
                before = (proc / "sysvipc" / "shm").read_text()
                process, out, ran = self._run(base, script, proc, shm, tool)
                self.assertFalse(calls.exists(), f"{name}: sysresv was called: {out}")
                self.assertEqual((proc / "sysvipc" / "shm").read_text(), before)
                self.assertTrue((shm / "ora_793455d4_x.dat").exists(), out)
                self.assertEqual(ran, [str(process.pid), "one", "two"], out)

    def test_a_brief_attach_is_waited_out_and_semaphores_alone_are_cleaned(self) -> None:
        """Review rv-orafix L2: the startup probe's sqlplus may be attached to the dead SGA for a moment;
        the table is read again a few times before giving up. L3: a dead instance that left only its
        semaphore set goes the same way."""
        import tempfile

        me = os.getuid()
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            script, proc, shm, tool, calls = self._world(
                base, segments=[(1, 1, me)], semaphores=[(3, me)], shm_files=["ora_1.dat"])
            # A fake sleep that lets the probe detach between the first and the second look.
            bindir = base / "bin"
            bindir.mkdir()
            detached = self.SHM_HEADER + (f"         0          1   600 1593835520    29  1387      0 {me:5d} {me:5d} "
                                          f"{me:5d} {me:5d} 1794906340 1794906341 1794905447 1577058304 0\n")
            (base / "detached").write_text(detached)
            (bindir / "sleep").write_text(f"#!/usr/bin/env bash\necho \"$1\" >>{base}/slept\n"
                                          f"cp {base}/detached {proc}/sysvipc/shm\n")
            (bindir / "sleep").chmod(0o755)
            self.extra_env = {"PATH": f"{bindir}:{os.environ['PATH']}", "IPC_CLEAN_ATTACH_WAIT": "5"}
            try:
                process, out, ran = self._run(base, script, proc, shm, tool)
            finally:
                del self.extra_env
            self.assertEqual((base / "slept").read_text().split(), ["5"], out)
            self.assertEqual(calls.read_text().split("\n")[0], "-f -l FREE", out)
            self.assertFalse((shm / "ora_1.dat").exists(), out)
            self.assertEqual(ran, [str(process.pid), "one", "two"])
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            script, proc, shm, tool, calls = self._world(base, segments=[(1, 2, me)])
            process, out, ran = self._run(base, script, proc, shm, tool)
            self.assertFalse(calls.exists())
            self.assertIn("segments in use after 3 looks, nothing cleaned: 1(nattch 2)", out)
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            script, proc, shm, tool, calls = self._world(base, segments=[], semaphores=[(3, me)])
            process, out, ran = self._run(base, script, proc, shm, tool)
            self.assertEqual(calls.read_text().split("\n")[0], "-f -l FREE", out)
            self.assertIn("done: no shared memory or semaphores", out)
            self.assertEqual(ran, [str(process.pid), "one", "two"])
        with tempfile.TemporaryDirectory() as raw:
            # semaphores only, but an Oracle process runs: nothing
            base = Path(raw)
            script, proc, shm, tool, calls = self._world(base, segments=[], semaphores=[(3, me)],
                                                         procs=[(85, "ora_pmon_FREE")])
            self._run(base, script, proc, shm, tool)
            self.assertFalse(calls.exists())

    def test_the_start_is_never_blocked(self) -> None:
        import tempfile

        me = os.getuid()
        with tempfile.TemporaryDirectory() as raw:
            # sysresv leaves the segments (it judged the instance alive): say so, keep the files, start.
            base = Path(raw)
            script, proc, shm, tool, calls = self._world(
                base, segments=[(1, 0, me)], semaphores=[(3, me)], sysresv="keeps", shm_files=["ora_1.dat"])
            process, out, ran = self._run(base, script, proc, shm, tool)
            self.assertTrue(calls.exists())
            self.assertIn("LEFT after sysresv: segments 1", out)
            self.assertTrue((shm / "ora_1.dat").exists())
            self.assertEqual(ran, [str(process.pid), "one", "two"])
        with tempfile.TemporaryDirectory() as raw:
            # no sysresv in the image
            base = Path(raw)
            script, proc, shm, tool, calls = self._world(base, segments=[(1, 0, me)], sysresv=None)
            process, out, ran = self._run(base, script, proc, shm, tool)
            self.assertIn("no sysresv", out)
            self.assertEqual(ran, [str(process.pid), "one", "two"])
        with tempfile.TemporaryDirectory() as raw:
            # the kernel table cannot be read
            base = Path(raw)
            script, proc, shm, tool, calls = self._world(base, segments=[(1, 0, me)])
            (proc / "sysvipc" / "shm").unlink()
            process, out, ran = self._run(base, script, proc, shm, tool)
            self.assertFalse(calls.exists())
            self.assertIn("cannot read", out)
            self.assertEqual(ran, [str(process.pid), "one", "two"])
        with tempfile.TemporaryDirectory() as raw:
            # no entrypoint to exec is a configuration error, not a silent start of nothing
            base = Path(raw)
            script, proc, shm, tool, calls = self._world(base, segments=[])
            env = {**os.environ, "IPC_CLEAN_PROC_ROOT": str(proc), "IPC_CLEAN_SHM_DIR": str(shm),
                   "IPC_CLEAN_SYSRESV": str(tool)}
            result = subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 1)
            self.assertIn("no entrypoint given", result.stdout)


class EntryPlacementTests(unittest.TestCase):
    """Domain manifests (testbed v4 E8): the entry nginx of commerce and banking
    stays off its database node, so a node fault on that worker reaches the
    entry as 502s instead of killing it first (runbook §8-7)."""

    ENTRY = {
        "commerce": ("rca-testbed-commerce", "testbed-nginx", "testbed-postgres"),
        "core-banking": ("rca-testbed-banking", "testbed-nginx", "testbed-oracle"),
    }
    CONTROL_PLANE_TAINT = "node-role.kubernetes.io/control-plane"

    @classmethod
    def setUpClass(cls) -> None:
        import yaml

        cls.workloads = {}
        repo = ROOT.parents[1]
        for domain in ("commerce", "core-banking", "food-delivery"):
            for path in sorted((repo / domain / "k8s").glob("*.yaml")):
                for document in yaml.safe_load_all(path.read_text(encoding="utf-8")):
                    if document and document.get("kind") in ("Deployment", "StatefulSet"):
                        key = (domain, document["metadata"]["namespace"], document["metadata"]["name"])
                        cls.workloads[key] = document["spec"]["template"]["spec"]

    def _node(self, pod_spec: dict) -> str | None:
        return (pod_spec.get("nodeSelector") or {}).get("kubernetes.io/hostname")

    def _tolerates_control_plane(self, pod_spec: dict) -> bool:
        return any(
            item.get("key") == self.CONTROL_PLANE_TAINT and item.get("effect") in (None, "NoSchedule")
            for item in pod_spec.get("tolerations") or []
        )

    def test_entry_nginx_runs_on_the_control_plane_not_on_its_database_node(self) -> None:
        for domain, (namespace, entry, database) in self.ENTRY.items():
            with self.subTest(domain=domain):
                entry_spec = self.workloads[(domain, namespace, entry)]
                database_node = self._node(self.workloads[(domain, namespace, database)])
                self.assertEqual(self._node(entry_spec), "tb-cp")
                self.assertTrue(self._tolerates_control_plane(entry_spec))
                self.assertIsNotNone(database_node)
                self.assertNotEqual(self._node(entry_spec), database_node)

    def test_only_the_entry_nginx_is_placed_on_the_control_plane(self) -> None:
        # The control plane has 2 vCPU next to the API server, etcd and CoreDNS;
        # nothing else of the testbed may drift onto it.
        allowed = {(domain, namespace, entry) for domain, (namespace, entry, _) in self.ENTRY.items()}
        for key, pod_spec in self.workloads.items():
            if key in allowed:
                continue
            with self.subTest(workload=key):
                self.assertNotEqual(self._node(pod_spec), "tb-cp")
                self.assertFalse(self._tolerates_control_plane(pod_spec))

    def test_entry_nginx_image_is_pinned_by_digest(self) -> None:
        # Moving the pod pulls the image on a new node; a bare tag would pick up
        # whatever nginx:alpine is that day and change the entry's version.
        for domain, (namespace, entry, _) in self.ENTRY.items():
            with self.subTest(domain=domain):
                images = [c["image"] for c in self.workloads[(domain, namespace, entry)]["containers"]]
                self.assertEqual(len(images), 1)
                self.assertRegex(images[0], r"^nginx:alpine@sha256:[0-9a-f]{64}$")
