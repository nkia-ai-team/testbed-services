from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import os
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILES = ROOT / "profiles"
sys.path.insert(0, str(PROFILES))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from executor_common import ExecutorError  # noqa: E402  (sys.path 조작 뒤에야 import 가능)
import node_guard_fakes  # noqa: E402
import netns_sandbox  # noqa: E402
import db_operator_fakes  # noqa: E402
import rollout_fakes  # noqa: E402


def load(name: str):
    path = PROFILES / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


compiler_spec = importlib.util.spec_from_file_location("ready_compile", ROOT / "compile-plan.py")
assert compiler_spec and compiler_spec.loader
compiler = importlib.util.module_from_spec(compiler_spec)
compiler_spec.loader.exec_module(compiler)

db_lock = load("db_lock_executor")
mock = load("mock_expectation_executor")
k8s_patch = load("k8s_patch_executor")
cache = load("cache_control_executor")
timeline = load("timeline_compose_executor")
lock_mock = load("timeline_lock_mock_executor")
db_ddl = load("db_ddl_executor")
kafka_control = load("kafka_control_executor")
host_stress = load("host_stress_executor")
app_control = load("app_control_executor")
db_workload = load("db_workload_executor")
db_account = load("db_account_executor")
db_cursor_reset = load("db_cursor_reset_executor")
k8s_dns = load("k8s_dns_executor")
k8s_quota = load("k8s_quota_executor")
k8s_scale = load("k8s_scale_executor")
k8s_job = load("k8s_job_executor")
k8s_image = load("k8s_image_executor")
host_firewall = load("host_firewall_executor")
host_image = load("host_image_executor")
host_job = load("host_job_executor")
db_instance_readonly = load("db_instance_readonly_executor")
db_config_row = load("db_config_row_executor")
db_row_delete = load("db_row_delete_executor")
db_row_update = load("db_row_update_executor")
network_fault = load("network_fault_executor")
db_operator_remote = load("db_operator_remote")
pg_lock_remote = load("pg_lock_remote")
own_body = db_operator_remote.without_library


class ReadyProfileExecutorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.profiles = json.loads((ROOT / "registry" / "profiles.json").read_text())["profiles"]

    def assert_contract(self, module, slug: str, profile_id: str) -> str:
        plan = compiler.compile_plan(slug)
        instance = next(row for row in plan["profile_instances"] if row["profile_id"] == profile_id)
        module.validate(plan["scenario"]["id"], instance["parameters"], self.profiles[profile_id])
        argv, stdin = module.build_invocation(plan, "cleanup")
        self.assertEqual(argv[0], "/usr/bin/bash" if profile_id != "db.lock" else "/usr/bin/ssh")
        script = stdin.decode()
        self.assertNotIn("shell=True", script)
        return script

    def test_every_approved_ladder_rung_passes_its_own_executor(self) -> None:
        # 승인 레지스트리에 등재된 사다리 단이 정작 실행기 검증에서 거부되면, 그 단은
        # 라이브에서만 드러나는 사문이 된다. `bind_level_parameters`가 단을 정확히
        # 묶어 주는데도 검증이 `scenario_parameters` 한 벌만 보면 기본값과 다른 단은
        # 전부 막힌다 — F15-T1이 768Mi 단에서 그렇게 막혔고(배치 #12), F15-R의
        # `episode-fault-240`도 같은 상태였다. 실행기 세 개가 같은 형태였다.
        #
        # 한 실행기만 고치고 형제로 안 옮기는 것이 이 저장소의 반복 결함이므로
        # (#9·#29·#30) 파일 단위가 아니라 사다리를 가진 프로파일 전체를 훑는다.
        # `.py`만 훑던 탓에 정작 검증을 가진 실행기 둘을 통째로 빠뜨렸다 — 레지스트리가
        # 셸 래퍼(`profiles/load-east-west.sh`)를 가리키는데 validate는 그 옆
        # `load_east_west_executor.py`에 있기 때문이다. 그 사각에서 F03-H의 target_url이
        # 레지스트리(`?delayMs=5000`)와 실행기(`?days=120`) 사이로 갈라진 채 살아남았고,
        # 라이브에서 주입과 **정리가 함께** 거부돼 전역 DIRTY가 됐다(2026-08-05 배치).
        # host.stress도 같은 사각에 있었다(사다리 6종).
        checked = 0
        for profile_id, profile in self.profiles.items():
            levels = profile.get("scenario_levels") or {}
            if not levels:
                continue
            stem = Path(profile["executor"]).stem
            if profile["executor"].endswith(".sh"):
                stem = f"{stem.replace('-', '_')}_executor"
            module = load(stem)
            # load.north_south는 별도 validate 없이 build_invocation 안에서 검사한다.
            if not hasattr(module, "validate"):
                continue
            for scenario_id, rungs in levels.items():
                for rung in rungs:
                    with self.subTest(profile=profile_id, scenario=scenario_id, rung=rung["level_id"]):
                        module.validate(scenario_id, rung["parameters"], profile)
                        checked += 1
        # 2026-08-20: pin 14종이 고정 승격되며 남은 사다리는 F10-P 와 비라이브 5종
        # (F02-H·F03-P·F07-P·F09-R·F21-P) = 18단. 고정 계약 쪽은 아래
        # test_every_live_fixed_contract_passes_its_own_executor 가 같은 질문을 던진다.
        self.assertGreater(checked, 15, "ladder sweep found almost nothing to check")

    def test_every_live_fixed_contract_passes_its_own_executor(self) -> None:
        # 2026-08-20 승격이 드러낸 사각: k8s_patch 의 validate 가 사다리(scenario_levels)
        # 만 보고 있어, F09-P·F12-H 가 고정 계약이 되는 순간 정작 승인된 고정 파라미터를
        # "사전 선언된 단이 아니다"로 거부했다 — 라이브였다면 주입과 정리가 함께 막혀
        # 전역 DIRTY 가 됐을 형태(F15-T1 768Mi 단, 배치 #12 와 동일). 사다리 스윕이
        # 사다리만 훑는 동안 고정 계약은 아무도 안 훑었으므로, 라이브 컨트롤러 전부의
        # 모든 프로파일 인스턴스를 그 실행기의 validate 에 통과시킨다 — 신뢰 디스패처가
        # apply·cleanup 에서 묻는 것과 같은 질문이다.
        controllers = json.loads((ROOT / "registry" / "controllers.json").read_text())["controllers"]
        catalog = {row["id"]: row for row in json.loads((ROOT / "catalog.json").read_text())["scenarios"]}
        checked = 0
        for scenario_id, controller in sorted(controllers.items()):
            plan = compiler.compile_plan(catalog[scenario_id]["slug"])
            self.assertTrue(plan["live_allowed"], scenario_id)
            for instance in plan["profile_instances"]:
                profile = self.profiles[instance["profile_id"]]
                stem = Path(profile["executor"]).stem
                if profile["executor"].endswith(".sh"):
                    stem = f"{stem.replace('-', '_')}_executor"
                module = load(stem)
                validate = getattr(module, "validate", None) or getattr(
                    module, "validate_parameters", None
                )
                self.assertIsNotNone(validate, f"{stem} has no validate")
                with self.subTest(scenario=scenario_id, profile=instance["profile_id"]):
                    validate(scenario_id, instance["parameters"], profile)
                    checked += 1
                if instance["profile_id"] == controller["profile"]["primary_ref"]:
                    expected = [
                        {"level_id": level["id"], "parameters": level["parameters"]}
                        for level in controller["profile"]["levels"]
                    ]
                    self.assertEqual(instance["approved_levels"], expected, scenario_id)
                    if controller["mode"] == "evaluation":
                        self.assertEqual(
                            instance["selected_level_id"], expected[0]["level_id"], scenario_id
                        )
        self.assertGreater(checked, 60, "fixed sweep found almost nothing to check")

    def test_db_lock_injects_inside_the_cluster_and_reclaims_its_client(self) -> None:
        # 품질 기준서 G6 / 부록 A: 주입 세션은 실 앱 세션과 구별되지 않아야 하므로
        # (1) 클러스터 안에서 접속하고 (2) 신원을 사칭하며 (3) 정리는 파드 삭제로 한다.
        # v4 C6b: 파드 안 프로세스는 psql 하나(러너가 attach 로 문장을 보냄), DB 파드 exec 는 없다.
        plan = compiler.compile_plan("f01-r-pg-lock-checkout")
        argv, stdin = db_lock.build_invocation(plan, "cleanup")
        self.assertEqual(argv[0], "/usr/bin/bash")
        self.assertIn(db_lock.APP_IDENTITY, argv)
        self.assertNotIn("nkia@192.168.122.206", argv)
        script = stdin.decode()
        self.assertIn("kind: Pod", script)
        self.assertIn("dbo_k delete pod", script)
        self.assertIn("app.kubernetes.io/component: db-client", script)
        self.assertIn('command: ["psql", ${args}]', script)
        for trace in ("pg_terminate_backend", "pg_sleep", "pkill", "SQL_PRE", 'sleep "\\$HOLD"', "sh -c"):
            self.assertNotIn(trace, own_body(script))
            self.assertNotIn(trace, script[script.index("pgl_pod() {"):script.index("pgl_name() {")])

    def test_oracle_lock_runs_from_the_runner_and_leaves_no_injector_trace(self) -> None:
        """v4 C6: Oracle 잠금은 DB 파드 밖에서, 운영 도구 모양의 네트워크 세션으로 잡는다.

        옛 방식(DB 파드 exec, `sqlplus / as sysdba`, `host sleep`)은 119 녹화에 SYS 차단
        세션(machine=testbed-oracle-0)과 DB 노드의 sqlplus, sleep 프로세스를 남겼다
        (2026-09-01 F01-P). F08-G, F15-G 의 oracle_lock 단계도 같은 함수를 쓴다.
        """
        oracle_bodies = {
            "F01-P": db_lock.build_invocation(compiler.compile_plan("f01-p-oracle-lock-cross-domain"), "run")[1].decode(),
        }
        multi = load("timeline_multi_injection_executor")
        oracle_bodies["timeline.multi"] = multi.ORCHESTRATOR.decode()
        for name, script in oracle_bodies.items():
            with self.subTest(name):
                script = own_body(script)
                oracle_part = script[script.index("# ---- Oracle row-lock client"):]
                oracle_part = oracle_part.split("# ---- pg_lock primitive")[0]
                for trace in ("exec ", "sqlplus", "as sysdba", "host sleep", "dbms_session", "/tmp/dba-maintenance",
                              "alter system kill"):
                    self.assertNotIn(trace, oracle_part)
                # 값은 env 로만 건너가고 키 값은 바인드 변수다(옛 heredoc 이 값을 비운 사고, 2026-08-04).
                self.assertIn('LOCK_TAG="$tag" LOCK_HOLD="$hold" READY_FILE="$dir/ready"', oracle_part)
                self.assertIn('export LOCK_SCHEMA="$1" LOCK_TABLE="$2" LOCK_KEYCOL="$3" LOCK_KEY="$4"', oracle_part)
                self.assertIn("where {keycol} = :k for update wait", oracle_part)
                self.assertIn("export CLIENT_PROGRAM=SQLcl", oracle_part)
                # 앱 계정은 Secret 에서 읽는다. 비밀번호 원문이 스크립트에 없다.
                self.assertIn("ORA_SECRET=oracle-secret", oracle_part)
                self.assertNotIn("banking1234", script)
        # 신원 상수는 시나리오를 가리키지 않는다(기준서 G6).
        remote = load("oracle_lock_remote")
        self.assertNotRegex(remote.CLIENT_DRIVER, r"(?i)python|oracledb|rca|F\d\d")
        for value in (remote.CLIENT_PROGRAM, remote.CLIENT_MACHINE, remote.CLIENT_OSUSER):
            self.assertNotRegex(value, r"(?i)rca|F\d\d|scenario|lock|test")
            # python-oracledb 가 받는 문자만(공백, 괄호는 DPY-3029 로 접속 전에 거절된다, 11-09 실측).
            self.assertRegex(value, r"^[A-Za-z0-9._@-]+$")

    # v4 C6b: the executors that changed the databases from inside the pod. F02-R still runs psql from tb-runner
    # (a network session already).
    C6B_EXECUTORS = {
        "db_account_executor": db_account, "db_ddl_executor": db_ddl, "db_row_delete_executor": db_row_delete,
        "db_table_readonly_executor": None, "db_cursor_reset_executor": db_cursor_reset,
        "app_control_executor": app_control, "db_lock_executor": db_lock,
        "db_config_row_executor": db_config_row, "db_instance_readonly_executor": db_instance_readonly,
        "db_row_update_executor": db_row_update,
    }
    C6B_EXCEPTIONS = {("db_ddl_executor", "F02-R")}

    def test_database_executors_neither_exec_into_the_pod_nor_name_the_scenario(self) -> None:
        """No body the DB executors send runs anything in the database pod or starts a client pod: no kubectl
        exec, no sqlplus / mysql / psql in a pod, no `as sysdba`, no pod manifest, no file under the pod's /tmp.
        The scenario id never reaches the body. Every contract of every converted executor is checked."""
        checked = 0
        for name, module in self.C6B_EXECUTORS.items():
            module = module or load(name)
            for scenario_id, params in module.CONTRACTS.items():
                if (name, scenario_id) in self.C6B_EXCEPTIONS:
                    continue
                plan = {"scenario": {"id": scenario_id},
                        "profile_instances": [{"profile_id": module.PROFILE_ID, "parameters": dict(params),
                                               "location": {}}]}
                for action in ("preflight", "run", "cleanup", "recovery"):
                    with self.subTest(executor=name, scenario=scenario_id, action=action):
                        argv, stdin = module.build_invocation(plan, action)
                        self.assertEqual(argv[:3], ["/usr/bin/bash", "-s", "--"])
                        script = stdin.decode()
                        # Comments may still name the old tools (they describe SQL*Plus behaviour the client keeps).
                        own = "\n".join(line for line in own_body(script).splitlines()
                                        if not line.lstrip().startswith("#"))
                        for trace in (" exec ", "exec -i", "sqlplus -s", "as sysdba", "kind: Pod", "-uroot",
                                      'cat >/tmp', "/tmp/", "kubectl run", "port-forward"):
                            self.assertNotIn(trace, own)
                        self.assertNotIn(scenario_id, script)
                        # The Oracle row lock (F01-P) has its own client from v4 C6 (oracle_lock_remote).
                        marker = ("Oracle row-lock client" if params.get("engine") == "oracle" and name == "db_lock_executor"
                                  else db_operator_remote.START_MARKER)
                        self.assertIn(marker, script)
                        checked += 1
        self.assertGreater(checked, 140)
        # The shared bash functions read from the API, except two execs, each starting one client alone in the
        # database pod (user decision Q8): the mysql client that the answer keys tell as root@localhost or
        # fooddelivery@localhost (mdb_pod_spawn), and psql on the local socket for the two changes that lock the
        # network out of the only administrator role (pdb_pod: F71-R's expiry, F71-H's narrowed host rule).
        library = db_operator_remote.bash_functions().decode()
        functions = library[library.index("\nDB_OPERATOR_SESSION_PY\n"):]
        writes = [line for line in functions.splitlines()
                  if "kubectl" in line and not line.lstrip().startswith("#")
                  and re.search(r"\b(exec|apply|delete|patch|create|attach|run)\b", line)]
        self.assertEqual(len(writes), 1, writes)
        self.assertIn('exec -i \\"\\$POD\\" -- $DBO_EXEC', writes[0])
        spawn = functions[functions.index("mdb_pod_spawn() {"):functions.index("\n}\n", functions.index("mdb_pod_spawn() {"))]
        self.assertIn("cmd=(mysql --defaults-extra-file=/dev/stdin", spawn)
        local = functions[functions.index("pdb_pod() {"):functions.index("\n}\n", functions.index("pdb_pod() {"))]
        execs = [line for line in functions.splitlines() if "dbo_k exec" in line and not line.lstrip().startswith("#")]
        self.assertEqual(execs, ['    | dbo_k exec -i "$DBO_POD" -- psql -X -q -At -v ON_ERROR_STOP=1 -U "$u" -d "$d" 2>"$e"; rc=$?',
                                 """    dbo_k exec "$DBO_POD" -- bash -c '"""])
        self.assertIn(execs[0], local)
        # The second is the failure paths' one exec (C6b review 3): only mdb_pod_reap, only through mdb_pod_clear, and
        # no body calls it from preflight or run.
        reap = functions[functions.index("mdb_pod_reap() {"):functions.index("\n}\n", functions.index("mdb_pod_reap() {"))]
        self.assertIn(execs[1], reap)
        self.assertEqual(sum("mdb_pod_reap " in line for line in functions.splitlines()
                             if not line.lstrip().startswith("#")), 1)
        self.assertIn('ended="$(mdb_pod_reap "$@")"', functions)
        # The forbidden-word checks above look at each body's own text; the shared function sets themselves are checked
        # here, so nothing SQL-level the bodies must not do can arrive through them (C6b test audit 다4).
        shared = (db_operator_remote.bash_functions() + pg_lock_remote.bash_functions()).decode().lower()
        for word in ("kill session", "identified by", "drop user", "account lock", "alter profile", "revoke", "grant ",
                     "set global", "max_queries_per_hour", "lucida_mon", "pg_terminate_backend", "pg_cancel_backend",
                     "pg_sleep", "pkill", "valid until", "nologin", "alter system", "alter role", "pg_ctl",
                     "postgresql.conf"):
            self.assertNotIn(word, shared, word)
        # And the row and DDL level words of the old per-body checks (F35-R, F54-R, F54-P, F71-H and the db.ddl bodies),
        # on the lines that run (C6b test re-audit). Left out, because the shared functions use them for their own
        # plumbing: "kill" (bash's kill for the runner's process groups and the lost client), "password" (the drivers'
        # argument and variable names), "delete " (kubectl delete of the client pods and export Jobs).
        code = "\n".join(line for line in shared.splitlines() if not line.lstrip().startswith("#"))
        for word in ("kill session", "identified by", "drop user", "account lock", "alter profile default",
                     "$profile cascade", "identified", "revoke", "grant ", "drop ", "password expire",
                     "max_queries_per_hour", "set global", "lucida_mon", "valid until", "nologin", "password '",
                     "pg_terminate_backend", "pg_cancel_backend", "alter system", "alter role", "pg_ctl",
                     "postgresql.conf", "drop table", "drop index", "truncate", "insert ", "update ", "rename ",
                     "delete from", "alter table"):
            self.assertNotIn(word, code, word)
        # The three words left out above, in the narrow forms that only a database change or a secret takes, so the
        # shared functions' own process and pod cleanup (bash kill, kubectl delete) and their password variables do not
        # meet them (C6b test re-audit, Q14 option (나)).
        self.assertEqual(self._shared_forbidden_hits(code), [])

    # Narrow forbidden forms for the shared function sets (lower-cased, lines that run).
    SHARED_FORBIDDEN_FORMS = {
        "sql delete": r"\bdelete\s+from\b",
        "sql kill": r"\bkill\s+(?:query|connection|session)\b|\bkill\s+\d|\balter\s+system\s+(?:kill|disconnect)\s+session\b",
        "password clause": r"\bidentified\s+(?:by|with)\b",
        "password literal": r"password\s*[=:]\s*['\"](?![$%'\"])",
        "password literal in a client's environment": (
            r"\b(?:pgpassword|mysql_pwd|mdb_password|odb_password)=(?![\"']?\$)['\"]?[^\s'\"]"),
        "password on a mysql command line": r"(?<![\w-])-p['\"]?[a-z0-9!@#^&*]",
    }

    @classmethod
    def _shared_code(cls) -> str:
        shared = (db_operator_remote.bash_functions() + pg_lock_remote.bash_functions()).decode().lower()
        return "\n".join(line for line in shared.splitlines() if not line.lstrip().startswith("#"))

    @classmethod
    def _shared_forbidden_hits(cls, code: str) -> list[str]:
        return [name for name, pattern in cls.SHARED_FORBIDDEN_FORMS.items() if re.search(pattern, code)]

    def test_each_narrow_form_put_into_the_shared_functions_fails_the_check(self) -> None:
        # Q14 (나) ①: one line of each form added to the shared function sets as they are is caught by its form.
        code = self._shared_code()
        self.assertEqual(self._shared_forbidden_hits(code), [])
        mutants = {
            "sql delete": 'dbo_m() { mdb "" "DELETE FROM banking.transfers"; }',
            "sql kill": 'dbo_m() { mdb "" "KILL QUERY $id"; }',
            "password clause": "dbo_m() { odb dba <<<\"ALTER USER app IDENTIFIED BY x\"; }",
            "password literal": "dbo_m() { \"$dbo_py\" -c \"f(password='hunter2')\"; }",
            "password literal in a client's environment": "dbo_m() { PGPASSWORD=hunter2 psql -c 1; }",
            "password on a mysql command line": "dbo_m() { mysql -uroot -phunter2 -e 1; }",
        }
        self.assertEqual(set(mutants), set(self.SHARED_FORBIDDEN_FORMS))
        for name, line in mutants.items():
            with self.subTest(name):
                self.assertIn(name, self._shared_forbidden_hits(code + "\n" + line.lower()))
        for line in ("dbo_m() { mdb \"\" \"alter system kill session '1,2'\"; }", 'dbo_m() { mdb "" "kill 12"; }'):
            self.assertIn("sql kill", self._shared_forbidden_hits(code + "\n" + line))

    def test_the_shared_functions_own_kill_password_and_delete_pass_the_check(self) -> None:
        # Q14 (나) ②: the lines of the shared functions that use kill (bash's, for the runner's process groups and the
        # lost client), password (the drivers' argument, variable and Secret key names) and kubectl delete (client
        # pods, export Jobs) are there and pass every narrow form.
        code = self._shared_code()
        for word, at_least in (("kill", 5), ("password", 10), ("delete", 2)):
            lines = [line for line in code.splitlines() if word in line]
            self.assertGreaterEqual(len(lines), at_least, word)
            for line in lines:
                self.assertEqual(self._shared_forbidden_hits(line), [], line)
        # The kinds named above are among them.
        self.assertTrue(any(re.search(r"\bkill -term\b", line) for line in code.splitlines()))
        self.assertTrue(any(re.search(r"\bkill -kill\b", line) for line in code.splitlines()))
        self.assertTrue(any("password=_env(" in line for line in code.splitlines()))
        self.assertTrue(any('pgpassword="$(dbo_secret' in line for line in code.splitlines()))
        self.assertTrue(any("dbo_k delete pod" in line for line in code.splitlines()))
        self.assertTrue(any('dbo_k delete "$j"' in line for line in code.splitlines()))

    def test_shared_forbidden_forms_catch_what_they_name_and_spare_the_cleanup(self) -> None:
        caught = {
            "sql delete": ['x="DELETE FROM banking.transfers WHERE id = 1"', "DELETE\tFROM t"],
            "sql kill": ["x=\"ALTER SYSTEM KILL SESSION '12,34'\"", 'x="KILL QUERY 12"', 'x="KILL 12"',
                         'x="KILL CONNECTION $id"', "alter system disconnect session '1,2' immediate"],
            "password clause": ['x="ALTER USER app IDENTIFIED BY secret"', "create user a identified with caching_sha2_password"],
            "password literal": ["password='hunter2'", 'conn(password = "hunter2")'],
            "password literal in a client's environment": ["PGPASSWORD=hunter2 psql -c 1", 'MYSQL_PWD="hunter2" mysql',
                                                           "odb_password=hunter2 python"],
            "password on a mysql command line": ["mysql -uroot -phunter2 -e 1", "mysql -u root -p'hunter2'"],
        }
        spared = ['kill -TERM -- "-$g" 2>/dev/null || true', 'kill "$attach" 2>/dev/null', "kill -0 \"$attach\"",
                  'kill -TERM $pids', 'dbo_k delete pod "$p" --now', 'dbo_k delete "$j" --cascade=foreground',
                  'password=_env("ODB_PASSWORD"),', 'ODB_PASSWORD="$(dbo_secret "$DBO_ORACLE_SECRET" key)"',
                  'MDB_PASSWORD="${!p}"', 'PGPASSWORD="$(dbo_secret s POSTGRES_PASSWORD)"',
                  "printf '[client]\\npassword=\"%s\"' \"$pw\"", 'mkdir -p -- "$dir"', "SELECT 1 FOR UPDATE"]
        for name, samples in caught.items():
            for sample in samples:
                self.assertIsNotNone(re.search(self.SHARED_FORBIDDEN_FORMS[name], sample.lower()), (name, sample))
        for sample in spared:
            for name, pattern in self.SHARED_FORBIDDEN_FORMS.items():
                self.assertIsNone(re.search(pattern, sample.lower()), (name, sample))
        # Only these two account changes use it.
        users = []
        for name, module in self.C6B_EXECUTORS.items():
            module = module or load(name)
            for scenario_id, params in module.CONTRACTS.items():
                if (name, scenario_id) in self.C6B_EXCEPTIONS:
                    continue
                plan = {"scenario": {"id": scenario_id},
                        "profile_instances": [{"profile_id": module.PROFILE_ID, "parameters": dict(params),
                                               "location": {}}]}
                if "pdb_pod " in own_body(module.build_invocation(plan, "run")[1].decode()):
                    users.append(scenario_id)
        self.assertEqual(sorted(users), ["F71-H", "F71-R"])

    # The four whose answer keys need the sessions to come from inside the database host (root@localhost,
    # fooddelivery@localhost): their export and migration are mysql clients in the database pod, nothing else
    # (user decision Q8: the node's process snapshot shows the client alone, no shell, awk, sleep or runner name).
    POD_CLIENT_SCENARIOS = ("F60-R", "F60-H", "F53-H", "F36-P")

    def test_localhost_scenarios_start_one_mysql_client_in_the_database_pod(self) -> None:
        for scenario_id in self.POD_CLIENT_SCENARIOS:
            with self.subTest(scenario_id):
                plan = {"scenario": {"id": scenario_id}, "profile_instances": [
                    {"profile_id": db_ddl.PROFILE_ID, "parameters": dict(db_ddl.CONTRACTS[scenario_id]), "location": {}}]}
                own = own_body(db_ddl.build_invocation(plan, "run")[1].decode())
                run = own[own.index(" run)"):own.index(" cleanup)")]
                spawns = re.findall(r"mdb_pod_spawn (\w+) ", run)
                if scenario_id == "F60-R":
                    self.assertEqual(spawns, ["root"])
                else:
                    self.assertEqual(spawns, ["app", "root"])
                    self.assertIn('"$export_log" paced', run)
                    self.assertIn("mdb_pod_pace", run)
                for helper in ("awk", "sleep \"$", "nohup", "sh -c", "kubectl", "mysqlsh", "deadline"):
                    self.assertNotIn(helper, run)
                # A client a lost runner left in the pod stops preflight and recovery (look only); cleanup ends it
                # (mdb_pod_clear, the one exec of the failure path) (C6b review 3, 4).
                pre = own_body(db_ddl.build_invocation(plan, "preflight")[1].decode())
                check = pre[pre.index("check() {"):pre.index("\n}\n", pre.index("check() {"))] if "check() {" in pre else ""
                preflight = pre[pre.index(" preflight)"):]
                preflight = preflight[:preflight.index(";;")]
                self.assertTrue("mdb_pod_alone" in preflight or ("check" in preflight and "mdb_pod_alone" in check))
                self.assertNotIn("mdb_pod_clear", preflight + check)
                body = own_body(db_ddl.build_invocation(plan, "cleanup")[1].decode())
                case = body[body.index(" cleanup)"):]
                self.assertIn("mdb_pod_clear", case[:case.index(";;")])
                # recovery is read-only verification (the executor contract; C6b review 4 하 3): it looks, never execs.
                body = own_body(db_ddl.build_invocation(plan, "recovery")[1].decode())
                case = body[body.index(" recovery)"):]
                case = case[:case.index(";;")]
                self.assertIn("mdb_pod_alone", case)
                self.assertNotIn("mdb_pod_clear", case)
                self.assertNotIn("mdb_pod_reap", own)

    def test_mysql_client_in_the_pod_is_exec_ed_alone_with_its_password_on_stdin(self) -> None:
        # The migration path: `kubectl exec -i POD -- mysql ...` with the option file on stdin. The fake records the
        # command the pod would start and what it read on stdin.
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = db_operator_fakes.install(tmp, kubectl_cases=(
                f"  *' exec -i testbed-mysql-0 -- '*) printf '%s\\n' \"$@\" >{tmp}/exec.argv; cat >{tmp}/exec.stdin ;;"))
            script = (b"#!/usr/bin/env bash\nset -euo pipefail\n" + db_operator_remote.bash_functions()
                      + b'db_target rca-testbed-food testbed-mysql-0\nmdb_env root\n'
                      + b'mdb_pod_spawn root fooddelivery "ALTER TABLE t ADD COLUMN c int" "$1/m.log"\n'
                      + b'for _ in $(seq 1 50); do [[ -s "$2/exec.stdin" ]] && break; sleep 0.1; done\n')
            done = subprocess.run(["bash", "-s", "--", str(tmp / "run"), str(tmp)], input=script, env=env,
                                  capture_output=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr.decode())
            argv = (tmp / "exec.argv").read_text().split("\n")
            command = argv[argv.index("--") + 1:-1]
            self.assertEqual(command, ["mysql", "--defaults-extra-file=/dev/stdin", "-uroot", "fooddelivery", "-e",
                                       "ALTER TABLE t ADD COLUMN c int"])
            self.assertEqual((tmp / "exec.stdin").read_text(),
                             '[client]\npassword="pw-root-from-secret"\n')
            for text in ((tmp / "exec.argv").read_text(), (tmp / "kubectl.log").read_text()):
                db_operator_fakes.assert_no_password(self, text)


    def test_background_clients_return_at_once_and_record_their_group(self) -> None:
        # C6b test audit 다5: run holds the runner's coordinator lock (30 s lease), so the migration, export and VACUUM
        # sessions start in the background and run returns without waiting for them. Here each client blocks for
        # 30 s; mdb_pod_spawn and pdb_spawn must come back within a few seconds and leave its group recorded.
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = db_operator_fakes.install(tmp, psql="import time\ntime.sleep(30)\n", kubectl_cases=(
                "  *' exec -i testbed-mysql-0 -- '*) cat >/dev/null; sleep 30 ;;"))
            script = (b"#!/usr/bin/env bash\nset -euo pipefail\n" + db_operator_remote.bash_functions()
                      + b'db_target rca-testbed-food testbed-mysql-0\n'
                      + b'mdb_pod_spawn root fooddelivery "ALTER TABLE t ADD COLUMN c int" "$1/m.log"\n'
                      + b'db_target rca-testbed-commerce testbed-postgres-0\n'
                      + b'pdb_spawn "VACUUM (FULL) a.b" "$1/v.log" psql\n'
                      + b'echo spawned\n')
            started = time.monotonic()
            done = subprocess.run(["bash", "-s", "--", str(tmp / "run")], input=script, env=env, capture_output=True,
                                  timeout=25)
            took = time.monotonic() - started
            try:
                self.assertEqual(done.returncode, 0, done.stderr.decode())
                self.assertIn(b"spawned", done.stdout)
                self.assertLess(took, 8.0)
                boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
                for log in ("m.log", "v.log"):
                    pgid, start, recorded_boot = (tmp / "run" / f"{log}.pgid").read_text().split()
                    self.assertEqual(recorded_boot, boot)
                    self.assertTrue(start.isdigit())
                    # The client is still running in its own group.
                    self.assertTrue(any(Path(f"/proc/{d.name}/stat").exists() and
                                        Path(f"/proc/{d.name}/stat").read_text().rsplit(")", 1)[1].split()[2] == pgid
                                        for d in Path("/proc").iterdir() if d.name.isdigit()), log)
            finally:
                subprocess.run(["bash", "-s", "--", str(tmp / "run")], env=env, capture_output=True, timeout=30,
                               input=b"#!/usr/bin/env bash\nset -euo pipefail\n" + db_operator_remote.bash_functions()
                               + b'dbo_reap "$1"\n')
        library = db_operator_remote.bash_functions().decode()
        for fn in ("mdb_pod_spawn() {", "pdb_spawn() {"):
            body = library[library.index(fn):library.index("\n}\n", library.index(fn))]
            self.assertIn("setsid nohup", body)
            self.assertRegex(body, r"2>&1 &\n")
            self.assertRegex(body, r'dbo_pgid_record "\$!"')

    def test_mysql_clients_in_the_pod_are_mysql_from_their_first_moment(self) -> None:
        # C6b review 3 상 1, criterion ①: the command the pod starts is `mysql` itself for the export (pod-exec) and the
        # migration (kubectl exec), never a launcher (mysqlsh), a shell or anything else, so no process table sample
        # can catch anything but the client.
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = db_operator_fakes.install(tmp, kubectl_cases=(
                "  *' config view --raw --minify -o json'*) printf '{}' ;;\n"
                f"  *' exec -i testbed-mysql-0 -- '*) printf '%s\\0' \"$@\" >{tmp}/exec.argv; cat >/dev/null ;;"))
            recorder = tmp / "bin" / "python-recorder"
            recorder.write_text("#!/usr/bin/env bash\n"
                                'if [[ "$1" == -c && "$2" == "import "* ]]; then exit 0; fi\n'
                                f'printf "%s\\0" "${{@:3}}" >{tmp}/pod-exec.argv; cat >{tmp}/pod-exec.stdin\n')
            recorder.chmod(0o755)
            env["DB_OPERATOR_PYTHON"] = str(recorder)
            script = (b"#!/usr/bin/env bash\nset -euo pipefail\n" + db_operator_remote.bash_functions()
                      + b'db_target rca-testbed-food testbed-mysql-0\n'
                      + b'mdb_pod_spawn app fooddelivery "SELECT id, eta FROM dispatches" "$1/e.log" paced\n'
                      + b'mdb_pod_spawn root fooddelivery "ALTER TABLE dispatches ADD COLUMN c int" "$1/m.log"\n'
                      + b'for _ in $(seq 1 50); do [[ -e "$2/pod-exec.stdin" && -s "$2/exec.argv" ]] && break; sleep 0.1; done\n'
                      + b'sleep 0.3\n')
            done = subprocess.run(["bash", "-s", "--", str(tmp / "run"), str(tmp)], input=script, env=env,
                                  capture_output=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr.decode())
            exported = (tmp / "pod-exec.argv").read_text().split("\0")[:-1]
            migrated = (tmp / "exec.argv").read_text().split("\0")[:-1]
            commands = {"export": exported[exported.index("--") + 1:], "migration": migrated[migrated.index("--") + 1:]}
            self.assertEqual(commands["export"], ["mysql", "--defaults-extra-file=/dev/stdin", "-ufooddelivery", "--quick",
                                                  "-N", "-B", "fooddelivery", "-e", "SELECT id, eta FROM dispatches"])
            self.assertEqual(commands["migration"], ["mysql", "--defaults-extra-file=/dev/stdin", "-uroot", "fooddelivery",
                                                     "-e", "ALTER TABLE dispatches ADD COLUMN c int"])
            for name, command in commands.items():
                self.assertEqual(command[0], "mysql", name)
                for word in ("mysqlsh", "sh", "bash", "python", "alarm", "execvp"):
                    self.assertFalse(any(word == item or f"{word}(" in item for item in command), (name, word))
            self.assertEqual((tmp / "pod-exec.stdin").read_text(), '[client]\npassword="pw-food-from-secret"\n')
            db_operator_fakes.assert_no_password(self, (tmp / "pod-exec.argv").read_text(), (tmp / "exec.argv").read_text())
        library = db_operator_remote.bash_functions().decode()
        self.assertNotIn("mysqlsh", library)
        self.assertNotIn("signal.alarm", library)

    def test_lost_mysql_client_is_ended_by_one_exec_of_bash_builtins(self) -> None:
        # mdb_pod_reap, criterion ④'s one exec: bash with builtins only reads /proc/[0-9]*/cmdline and TERMs the
        # processes whose argv0 is mysql with the option file on stdin and `-u<account>`. Run here against this host's
        # /proc (the fake kubectl runs the exec's command locally) with stand-ins whose argv0 is mysql: only the one
        # for the account is ended. The account name is unique to this run so nothing else on the host matches.
        account = f"reaptest{os.getpid()}"
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = db_operator_fakes.install(tmp, kubectl_cases=(
                "  *' exec testbed-mysql-0 -- bash -c '*) for ((i = 1; i <= $#; i++)); do [[ ${!i} == -- ]] && break; done; "
                "shift \"$i\"; exec \"$@\" ;;"))
            stand_in = "import time; time.sleep(120)"
            def start(*args: str) -> subprocess.Popen:
                return subprocess.Popen(["mysql", "-c", stand_in, *args], executable=sys.executable)
            target = start("--defaults-extra-file=/dev/stdin", f"-u{account}", "fooddelivery", "-e", "SELECT 1")
            other_account = start("--defaults-extra-file=/dev/stdin", f"-u{account}x", "fooddelivery")
            not_ours = start(f"-u{account}", "fooddelivery")
            try:
                time.sleep(0.5)
                script = (b"#!/usr/bin/env bash\nset -euo pipefail\n" + db_operator_remote.bash_functions()
                          + b'db_target rca-testbed-food testbed-mysql-0\nmdb_pod_reap "$1"\n')
                done = subprocess.run(["bash", "-s", "--", account], input=script, env=env, capture_output=True,
                                      timeout=60)
                self.assertEqual(done.returncode, 0, done.stderr.decode())
                self.assertEqual(done.stdout.decode().split(), [str(target.pid)])
                self.assertEqual(target.wait(timeout=10), -signal.SIGTERM)
                self.assertIsNone(other_account.poll())
                self.assertIsNone(not_ours.poll())
            finally:
                for proc in (target, other_account, not_ours):
                    proc.kill()
                    proc.wait()
        reap = db_operator_remote.bash_functions().decode()
        reap = reap[reap.index("mdb_pod_reap() {"):reap.index("\n}\n", reap.index("mdb_pod_reap() {"))]
        self.assertIn('[[ $p == 1 ]] && continue', reap)
        # Builtins only: no program but bash itself is started in the pod.
        inner = reap[reap.index("bash -c '") + 9:reap.index("' _ ")]
        for program in ("ps ", "pgrep", "pkill", "grep", "awk", "sed", "cat ", "/bin/kill", "xargs"):
            self.assertNotIn(program, inner)

    def test_postgres_export_runs_as_a_batch_job_on_its_domain_node(self) -> None:
        # C6b review 2 상 1: the answer keys of F66-R, F66-P, F67-H, F73-R tell an export job or a data job, so the export
        # is a Job in the database's namespace (a pod address), on the node the domain runs on, ending itself at its
        # deadline (U8) and deleted after its TTL. A privileged init container shrinks only that pod's TCP receive
        # buffer, so the reader's pace holds the server back.
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = db_operator_fakes.install(tmp)
            sql = "COPY (SELECT id, topic FROM inventory_schema.outbox_events) TO STDOUT"
            script = (b"#!/usr/bin/env bash\nset -euo pipefail\n" + db_operator_remote.bash_functions()
                      + pg_lock_remote.bash_functions()
                      + b'db_target rca-testbed-commerce testbed-postgres-0\n'
                      + b'n="$(pdb_export_name)"; [[ "$n" =~ ^commerce-data-export-[0-9a-f]{8}$ ]] || exit 7\n'
                      + f'pdb_export_job "$n" "{sql}" 172 780 "PostgreSQL JDBC Driver"\n'.encode())
            done = subprocess.run(["bash", "-s"], input=script, env=env, capture_output=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr.decode())
            job = json.loads((tmp / "applied.yaml").read_text())
            self.assertEqual((job["apiVersion"], job["kind"]), ("batch/v1", "Job"))
            self.assertEqual(job["metadata"]["labels"], {"app.kubernetes.io/component": "data-export"})
            self.assertEqual((job["spec"]["backoffLimit"], job["spec"]["activeDeadlineSeconds"],
                              job["spec"]["ttlSecondsAfterFinished"]), (0, 780, 300))
            pod = job["spec"]["template"]["spec"]
            self.assertEqual(job["spec"]["template"]["metadata"]["labels"], job["metadata"]["labels"])
            # The fake database pod has no nodeSelector, so its node by hostname.
            self.assertEqual(pod["nodeSelector"], {"kubernetes.io/hostname": "tb-w9"})
            self.assertEqual(pod["initContainers"], [{
                "name": "init", "image": "postgres:16-alpine",
                "command": ["sysctl", "-w", "net.ipv4.tcp_rmem=4096 8192 8192"],
                "securityContext": {"privileged": True}}])
            (container,) = pod["containers"]
            self.assertEqual(container["command"],
                             ["sh", "-c", 'psql -X -q -c "$SQL" | awk -v r="$RATE" "$PACE"'])
            values = {e["name"]: e.get("value", e.get("valueFrom")) for e in container["env"]}
            self.assertEqual(values["PGHOST"], "testbed-postgres")
            self.assertEqual(values["PGAPPNAME"], "PostgreSQL JDBC Driver")
            self.assertEqual((values["SQL"], values["RATE"]), (sql, "172"))
            self.assertEqual(values["PACE"], 'NR % r == 0 { system("sleep 1") }')
            self.assertEqual(values["PGPASSWORD"], {"secretKeyRef": {"name": "postgres-secret", "key": "POSTGRES_PASSWORD"}})
            db_operator_fakes.assert_no_password(self, (tmp / "applied.yaml").read_text(), done.stderr)
            for word in ("runner", "scenario", "rca", "F66", "lucida"):
                self.assertNotIn(word, json.dumps(pod["containers"]) + job["metadata"]["labels"]["app.kubernetes.io/component"])

    def test_leftover_client_in_the_mysql_pod_stops_preflight_until_it_is_gone(self) -> None:
        # mdb_pod_alone reads the pod's process count from the kubelet summary of its node (no exec): mysqld alone is 1,
        # a client an earlier run lost makes it 2 until its deadline ends it.
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            (tmp / "count").write_text("2")
            env = db_operator_fakes.install(tmp, kubectl_cases=(
                f"  *'get --raw /api/v1/nodes/tb-w2/proxy/stats/summary'*) printf '{{\"pods\":[{{\"podRef\":"
                f"{{\"namespace\":\"rca-testbed-food\",\"name\":\"testbed-mysql-0\"}},\"process_stats\":"
                f"{{\"process_count\":%s}}}}]}}' \"$(cat {tmp}/count)\" ;;"))
            script = (b"#!/usr/bin/env bash\nset -euo pipefail\n" + db_operator_remote.bash_functions()
                      + b'db_target rca-testbed-food testbed-mysql-0\nsleep() { :; }\nmdb_pod_alone\n')
            left = subprocess.run(["bash", "-s"], input=script, env=env, capture_output=True, timeout=60)
            self.assertNotEqual(left.returncode, 0)
            self.assertIn(b"1 process(es) besides the database server in testbed-mysql-0", left.stderr)
            (tmp / "count").write_text("1")
            alone = subprocess.run(["bash", "-s"], input=script, env=env, capture_output=True, timeout=60)
            self.assertEqual(alone.returncode, 0, alone.stderr.decode())
            db_operator_fakes.assert_reads_only(self, tmp)

    def test_lost_mysql_client_is_ended_by_cleanup_only_after_the_kubelet_refresh(self) -> None:
        # mdb_pod_clear (cleanup only): the kubelet's count drops up to about 20 s after a client ends (C6b review 4 상 1,
        # review 5: 19.87 s measured), so the first look waits six looks (25 s) before deciding; a client that just
        # ended in a normal run is never exec'd for. Only a client still counted after that is ended (one exec per
        # account).
        def run(counts: list[int]) -> tuple[subprocess.CompletedProcess, list[str]]:
            with tempfile.TemporaryDirectory() as raw:
                tmp = Path(raw)
                (tmp / "counts").write_text("\n".join(str(c) for c in counts) + "\n")
                env = db_operator_fakes.install(tmp, kubectl_cases=(
                    # Each summary read takes the next count; the last one stays.
                    f"  *'get --raw /api/v1/nodes/tb-w2/proxy/stats/summary'*) c=$(head -n 1 {tmp}/counts); "
                    f"[[ $(wc -l <{tmp}/counts) -gt 1 ]] && sed -i 1d {tmp}/counts; "
                    f"printf '{{\"pods\":[{{\"podRef\":{{\"namespace\":\"rca-testbed-food\",\"name\":\"testbed-mysql-0\"}},"
                    f"\"process_stats\":{{\"process_count\":%s}}}}]}}' \"$c\" ;;\n"
                    f"  *' exec testbed-mysql-0 -- bash -c '*) [[ $(head -n 1 {tmp}/counts) == 1 ]] || "
                    f"{{ echo 1 >{tmp}/counts; echo 4242; }} ;;"))
                script = (b"#!/usr/bin/env bash\nset -euo pipefail\n" + db_operator_remote.bash_functions()
                          + b'db_target rca-testbed-food testbed-mysql-0\nsleep() { :; }\nmdb_pod_clear fooddelivery root\n')
                done = subprocess.run(["bash", "-s"], input=script, env=env, capture_output=True, timeout=60)
                return done, [line for line in db_operator_fakes.kubectl_calls(tmp) if " exec " in line]

        # The kubelet still counts a client that just ended for five looks (20 s): no exec.
        done, execs = run([2, 2, 2, 2, 2, 1])
        self.assertEqual(done.returncode, 0, done.stderr.decode())
        self.assertEqual(execs, [])
        # Alone from the start: no exec.
        done, execs = run([1])
        self.assertEqual((done.returncode, execs), (0, []))
        # Still there after the refresh: ended, one exec per account.
        done, execs = run([2])
        self.assertEqual(done.returncode, 0, done.stderr.decode())
        self.assertIn(b"ended a mysql client left in testbed-mysql-0 (pid 4242)", done.stderr)
        self.assertEqual(len(execs), 2)
        clear = db_operator_remote.bash_functions().decode()
        clear = clear[clear.index("mdb_pod_clear() {"):clear.index("\n}\n", clear.index("mdb_pod_clear() {"))]
        self.assertIn("mdb_pod_alone 6 2>/dev/null && return 0", clear)

    # C6b review 4 상 2: the run directory outlives a runner container (host volume) and a new container counts pids
    # from 1 again. A recorded process group that is gone, or whose number now belongs to another process, must neither
    # fail cleanup under set -e nor be signalled. One case per body that keeps clients on the runner.
    STALE_GROUP_BODIES = (
        ("F60-H", "db-ddl-queue-fooddelivery-dispatches", "table-export.log"),
        ("F60-R", "db-ddl-fk-fooddelivery-dispatch_events", "schema-migration.log"),
        ("F66-R", "db-ddl-queue-user_schema-users", "schema-migration.log"),
        ("F67-R", "db-ddl-maintenance-rca-testbed-commerce", "table-maintenance-x.log"),
    )

    def test_cleanup_ignores_process_groups_a_restarted_runner_no_longer_has(self) -> None:
        mysql = """import os, re
sql = os.environ["SQL"]
if re.search(r"COUNT\\(\\*\\) >= ", sql): print(1)
elif "COUNT(*)" in sql: print(0)
"""
        psql = """import sys
args = sys.argv[1:]; sql = args[args.index("-c") + 1] if "-c" in args else ""
if "count(*) >=" in sql: print("t")
elif "count(*)" in sql: print(0)
"""
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        for scenario_id, run_name, log in self.STALE_GROUP_BODIES:
            with self.subTest(scenario_id), tempfile.TemporaryDirectory() as raw:
                tmp = Path(raw)
                env = db_operator_fakes.install(tmp, mysql=mysql, psql=psql)
                # An unrelated live group (its own session, so its pid is its group id) whose number the old file names.
                bystander = subprocess.Popen(["sleep", "120"], start_new_session=True)
                try:
                    run_dir = tmp / "state" / run_name
                    (run_dir / f"{log}.pace").mkdir(parents=True)
                    # Written before the start-time format, a bare number.
                    (run_dir / "old.log.pgid").write_text(f"{bystander.pid}\n")
                    # This format, the number reused by another process (another start time).
                    (run_dir / f"{log}.pgid").write_text(f"{bystander.pid} 1 {boot}\n")
                    # A group that no longer exists at all.
                    (run_dir / "gone.log.pgid").write_text("4194000 7 " + boot + "\n")
                    plan = {"scenario": {"id": scenario_id}, "profile_instances": [
                        {"profile_id": db_ddl.PROFILE_ID, "parameters": dict(db_ddl.CONTRACTS[scenario_id]),
                         "location": {}}]}
                    argv, stdin = db_ddl.build_invocation(plan, "cleanup")
                    self.assertEqual(argv[:2], ["/usr/bin/bash", "-s"])
                    done = subprocess.run(argv, input=stdin, env=env, capture_output=True, timeout=180)
                    self.assertEqual(done.returncode, 0, done.stderr.decode())
                    self.assertFalse(run_dir.exists())
                    self.assertIsNone(bystander.poll(), "an unrelated process group was signalled")
                finally:
                    bystander.kill()
                    bystander.wait()

    def test_recorded_process_group_is_ours_only_while_its_leader_is_the_same_process(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = db_operator_fakes.install(tmp)
            script = (b"#!/usr/bin/env bash\nset -euo pipefail\n" + db_operator_remote.bash_functions()
                      + b'mkdir -p "$1/run"\n'
                      + b'setsid nohup sleep 120 </dev/null >/dev/null 2>&1 &\n'
                      + b'dbo_pgid_record "$!" "$1/run/c.log.pgid"\n'
                      + b'echo "ours=$(dbo_pgid_ours "$1/run/c.log.pgid")"\n'
                      + b'read -r g start boot <"$1/run/c.log.pgid"; echo "recorded=$g"\n'
                      + b'echo "$g $((start + 1)) $boot" >"$1/run/d.log.pgid"; echo "other=$(dbo_pgid_ours "$1/run/d.log.pgid")"\n'
                      + b'echo "$g" >"$1/run/e.log.pgid"; echo "bare=$(dbo_pgid_ours "$1/run/e.log.pgid")"\n'
                      + b'rm "$1/run/d.log.pgid" "$1/run/e.log.pgid"\n'
                      + b'dbo_reap "$1/run"\n'
                      + b'for _ in $(seq 1 20); do dbo_group_alive "$g" || break; sleep 0.1; done\n'
                      + b'dbo_group_alive "$g" && echo alive || echo ended\n')
            done = subprocess.run(["bash", "-s", "--", str(tmp)], input=script, env=env, capture_output=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr.decode())
            out = dict(line.split("=", 1) for line in done.stdout.decode().splitlines() if "=" in line)
            self.assertEqual(out["ours"], out["recorded"])
            self.assertEqual(out["other"], "")
            self.assertEqual(out["bare"], "")
            self.assertIn("ended", done.stdout.decode())
            self.assertEqual(done.stderr, b"")

    def test_proc_scans_stay_quiet_while_processes_come_and_go(self) -> None:
        # C6b review 4 하 4: a process that ends between the /proc listing and the read must not print the
        # redirection's own error (the redirection is inside braces whose stderr goes to /dev/null).
        script = (b"#!/usr/bin/env bash\nset -euo pipefail\n" + db_operator_remote.bash_functions()
                  + b'( for _ in $(seq 1 400); do /bin/true & done; wait ) &\n'
                  + b'for _ in $(seq 1 30); do dbo_group_alive 4194001 || true; done\nwait\n')
        with tempfile.TemporaryDirectory() as raw:
            env = db_operator_fakes.install(Path(raw))
            done = subprocess.run(["bash", "-s"], input=script, env=env, capture_output=True, timeout=120)
        self.assertEqual(done.returncode, 0)
        self.assertEqual(done.stderr, b"")
        library = db_operator_remote.bash_functions().decode()
        for line in library.splitlines():
            if "/proc/" in line and "<" in line and "2>/dev/null" in line:
                self.assertRegex(line, r"\{ [^}]*<[^}]*; \} 2>/dev/null", line)

    def _operator_run(self, module, scenario_id: str, action: str, env: dict[str, str],
                      slug: str | None = None) -> subprocess.CompletedProcess:
        if slug:
            plan = compiler.compile_plan(slug)
        else:
            plan = {"scenario": {"id": scenario_id},
                    "profile_instances": [{"profile_id": module.PROFILE_ID,
                                           "parameters": dict(module.CONTRACTS[scenario_id]), "location": {}}]}
        argv, stdin = module.build_invocation(plan, action)
        return subprocess.run(argv, input=stdin, env=env, capture_output=True, timeout=120, check=False)

    def test_oracle_account_lock_goes_through_a_dba_session_on_the_listener(self) -> None:
        # F35-R end to end against a fake Oracle behind the operator client: the account flips LOCKED and back,
        # the session is SYSTEM through the listener the API names, kubectl only reads, no password in argv.
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            (tmp / "status").write_text("OPEN")
            fake = f"""import sys
from pathlib import Path
status = Path({str(tmp / "status")!r})
sql = sys.stdin.read()
if "account lock;" in sql: status.write_text("LOCKED")
elif "account unlock;" in sql: status.write_text("OPEN")
elif "select account_status from dba_users" in sql: print(status.read_text())
else: sys.exit(7)
"""
            env = db_operator_fakes.install(tmp, oracle=fake)
            slug = "f35-r-banking-oracle-app-account-locked"
            self.assertEqual(self._operator_run(db_account, "F35-R", "preflight", env, slug).returncode, 0)
            run = self._operator_run(db_account, "F35-R", "run", env, slug)
            self.assertEqual(run.returncode, 0, run.stderr.decode())
            self.assertEqual((tmp / "status").read_text(), "LOCKED")
            self.assertNotEqual(self._operator_run(db_account, "F35-R", "preflight", env, slug).returncode, 0)
            self.assertEqual(self._operator_run(db_account, "F35-R", "cleanup", env, slug).returncode, 0)
            self.assertEqual((tmp / "status").read_text(), "OPEN")
            calls = (tmp / "client.log").read_text().splitlines()
            self.assertTrue(calls)
            for line in calls:
                # Banking's database: through tb-w3, not tb-w1 where commerce runs (C6b review 2 중 2).
                self.assertTrue(line.startswith("oracle SYSTEM 192.168.122.14:30999/FREEPDB1 "), line)
            db_operator_fakes.assert_reads_only(self, tmp)
            db_operator_fakes.assert_no_password(self, (tmp / "client.log").read_text(),
                                                 (tmp / "kubectl.log").read_text(), run.stderr)

    def test_mysql_write_cap_goes_through_a_root_session_on_the_listener(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            (tmp / "cap").write_text("0")
            fake = f"""import os, re, sys
from pathlib import Path
cap = Path({str(tmp / "cap")!r})
sql = os.environ["SQL"]
m = re.search(r"WITH MAX_UPDATES_PER_HOUR (\\d+);", sql)
if m: cap.write_text(m.group(1))
elif "FROM mysql.user" in sql: print(cap.read_text() + "|0|0|0")
else: sys.exit(7)
"""
            env = db_operator_fakes.install(tmp, mysql=fake)
            slug = "f54-p-food-mysql-app-account-hourly-write-cap-breaks-orders"
            run = self._operator_run(db_account, "F54-P", "run", env, slug)
            self.assertEqual(run.returncode, 0, run.stderr.decode())
            self.assertEqual((tmp / "cap").read_text(), "500")
            self.assertEqual(self._operator_run(db_account, "F54-P", "cleanup", env, slug).returncode, 0)
            self.assertEqual((tmp / "cap").read_text(), "0")
            for line in (tmp / "client.log").read_text().splitlines():
                self.assertTrue(line.startswith("mysql root 192.168.122.184:30999 "), line)
            db_operator_fakes.assert_reads_only(self, tmp)
            db_operator_fakes.assert_no_password(self, (tmp / "client.log").read_text(), run.stderr)

    def test_postgres_host_rule_is_rewritten_by_the_server_through_psql_alone_in_the_pod(self) -> None:
        # F71-H against a fake PostgreSQL: the file travels base64 through pg_read_binary_file and lo_export, the
        # narrowed and restored contents are exact, and the reload is confirmed by a later configuration load time.
        # Every statement goes through `kubectl exec -i POD -- psql ...` with the statement on stdin (pdb_pod): the
        # pod starts psql alone, as the local socket's administrator, with no password anywhere.
        original = ("# TYPE DATABASE USER ADDRESS METHOD\nlocal all all trust\n"
                    "host all all 127.0.0.1/32 trust\nhost all all all scram-sha-256\n")
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            (tmp / "hba").write_text(original)
            (tmp / "loaded").write_text("1")
            fake = f"""import base64, os, re, sys
from pathlib import Path
hba = Path({str(tmp / "hba")!r}); loaded = Path({str(tmp / "loaded")!r})
args = sys.argv[1:]
stdin = sys.stdin.read().split("\\n", 1)
assert stdin[0] == "SET pg_stat_statements.track = none;", stdin[0]
sql = stdin[1].rstrip("\\n")
lines = [l.split() for l in hba.read_text().splitlines() if l.strip() and not l.startswith("#")]
nets = {{"10.244.3.1/32", "192.168.122.0/24", "192.168.213.0/24", "192.168.230.0/24"}}
if "FROM pg_hba_file_rules" in sql:
    catch = sum(1 for l in lines if l[0] == "host" and l[3] == "all")
    narrowed = sum(1 for l in lines if l[0] == "host" and l[3] in nets)
    print(f"{{catch}}|{{narrowed}}|0")
elif "pg_read_binary_file" in sql:
    print(base64.encodebytes(hba.read_bytes()).decode(), end="")
elif "lo_export" in sql:
    hba.write_bytes(base64.b64decode(re.search(r"decode\\('([^']*)', 'base64'\\)", sql).group(1)))
elif sql == "SELECT pg_reload_conf()":
    loaded.write_text(str(int(loaded.read_text()) + 1)); print("t")
elif sql == "SELECT pg_conf_load_time()":
    print(loaded.read_text())
elif "pg_conf_load_time() >" in sql:
    print("t" if int(loaded.read_text()) > int(re.search(r"'(\\d+)'", sql).group(1)) else "f")
elif "FROM pg_stat_activity WHERE usename" in sql:
    print("t")
else:
    print("unexpected " + sql, file=sys.stderr); sys.exit(3)
"""
            (tmp / "pod_psql.py").write_text(fake)
            env = db_operator_fakes.install(tmp, kubectl_cases=(
                f"  *' exec -i testbed-postgres-0 -- psql '*) printf '%s\\n' \"$*\" >>{tmp}/exec.argv; "
                f"exec {sys.executable} {tmp}/pod_psql.py ;;"))
            slug = "f71-h-commerce-postgres-access-rule-omits-app-pods"
            preflight = self._operator_run(db_account, "F71-H", "preflight", env, slug)
            self.assertEqual(preflight.returncode, 0, preflight.stderr.decode())
            run = self._operator_run(db_account, "F71-H", "run", env, slug)
            self.assertEqual(run.returncode, 0, run.stderr.decode())
            narrowed = (tmp / "hba").read_text()
            self.assertNotIn("host all all all scram-sha-256", narrowed)
            self.assertIn("host all all 10.244.3.1/32 scram-sha-256\nhost all all 192.168.122.0/24", narrowed)
            self.assertTrue(narrowed.startswith("# TYPE DATABASE USER ADDRESS METHOD\nlocal all all trust\n"))
            self.assertEqual((tmp / "loaded").read_text(), "2")
            cleanup = self._operator_run(db_account, "F71-H", "cleanup", env, slug)
            self.assertEqual(cleanup.returncode, 0, cleanup.stderr.decode())
            self.assertEqual((tmp / "hba").read_text(), original)
            self.assertEqual(self._operator_run(db_account, "F71-H", "recovery", env, slug).returncode, 0)
            # Every exec started the same psql, with the Secret's user and database names and nothing else.
            execs = (tmp / "exec.argv").read_text().splitlines()
            self.assertGreater(len(execs), 10)
            for line in execs:
                self.assertTrue(line.endswith(" exec -i testbed-postgres-0 -- psql -X -q -At -v ON_ERROR_STOP=1 "
                                              "-U commerce -d commerce"), line)
            others = [line for line in db_operator_fakes.kubectl_calls(tmp) if " exec " not in line]
            self.assertTrue(others)
            for line in others:
                self.assertIn(" get ", line)
            db_operator_fakes.assert_no_password(self, (tmp / "kubectl.log").read_text(),
                                                 (tmp / "exec.argv").read_text())

    def test_postgres_password_expiry_is_set_in_the_pod_and_checked_from_the_network(self) -> None:
        # F71-R against a fake PostgreSQL: the expiry and the renewal go through psql alone in the pod (pdb_pod, the
        # local socket the expiry cannot lock out); the login check is the runner's network session through the
        # entry node, refused only for the expired password. No password on any command line.
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            (tmp / "until").write_text("NONE")
            pod = f"""import re, sys
from pathlib import Path
until = Path({str(tmp / "until")!r})
head, sql = sys.stdin.read().split("\\n", 1)
assert head == "SET pg_stat_statements.track = none;", head
sql = sql.rstrip("\\n")
if "FROM pg_roles r WHERE r.rolname = 'commerce'" in sql:
    print(until.read_text() + "|true|scram-sha-256")
elif "to_char(clock_timestamp()" in sql:
    print("2026-11-10 01:02:03.000004+00")
elif sql == 'ALTER ROLE "commerce" VALID UNTIL ' + chr(39) + 'infinity' + chr(39):
    until.write_text("NONE")
elif sql == 'ALTER ROLE "commerce" VALID UNTIL ' + chr(39) + '2026-11-10 01:02:03.000004+00' + chr(39):
    until.write_text("EXPIRED")
else:
    print("unexpected " + sql, file=sys.stderr); sys.exit(3)
"""
            net = f"""import os, sys
from pathlib import Path
with open({str(tmp / "net.log")!r}, "a") as log:
    log.write(" ".join([os.environ["PGHOST"], os.environ["PGPORT"], os.environ["PGUSER"]] + sys.argv[1:]) + "\\n")
assert os.environ["PGPASSWORD"] == "pw-pg-from-secret"
if Path({str(tmp / "until")!r}).read_text() == "EXPIRED":
    print('psql: error: FATAL:  password authentication failed for user "commerce"', file=sys.stderr); sys.exit(2)
print(1)
"""
            (tmp / "pod_psql.py").write_text(pod)
            env = db_operator_fakes.install(tmp, psql=net, kubectl_cases=(
                f"  *' exec -i testbed-postgres-0 -- psql '*) printf '%s\\n' \"$*\" >>{tmp}/exec.argv; "
                f"exec {sys.executable} {tmp}/pod_psql.py ;;"))
            slug = "f71-r-commerce-postgres-app-account-password-expiry"
            for action, until in (("preflight", "NONE"), ("run", "EXPIRED"), ("cleanup", "NONE"), ("recovery", "NONE")):
                done = self._operator_run(db_account, "F71-R", action, env, slug)
                self.assertEqual(done.returncode, 0, (action, done.stderr.decode()))
                self.assertEqual((tmp / "until").read_text(), until, action)
            for line in (tmp / "exec.argv").read_text().splitlines():
                self.assertTrue(line.endswith(" exec -i testbed-postgres-0 -- psql -X -q -At -v ON_ERROR_STOP=1 "
                                              "-U commerce -d commerce"), line)
            logins = (tmp / "net.log").read_text().splitlines()
            self.assertEqual(len(logins), 3)  # preflight ok, run refused, cleanup ok
            for line in logins:
                self.assertTrue(line.startswith("192.168.122.184 "), line)
            db_operator_fakes.assert_no_password(self, (tmp / "kubectl.log").read_text(),
                                                 (tmp / "exec.argv").read_text(), "\n".join(logins))
            # A network failure that is not a refused password is not read as the expiry having bitten.
            (tmp / "until").write_text("NONE")
            broken = dict(env, PGCONNECT_TIMEOUT="1")
            (tmp / "bin" / "psql").write_text("#!/usr/bin/env bash\necho 'psql: error: connection timed out' >&2; exit 2\n")
            done = self._operator_run(db_account, "F71-R", "preflight", broken, slug)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("network login failed otherwise", done.stderr.decode())

    def test_node_filesystem_is_read_only_for_node_local_volumes(self) -> None:
        # The free-space checks (F60-R, F67-R) read the kubelet's node filesystem instead of df in the pod. That is
        # the data volume's filesystem only for a local-path (hostPath or local) volume; anything else is refused.
        body = db_operator_remote.bash_functions() + b'db_target rca-testbed-food testbed-mysql-0\nnode_fs "$1"\n'
        script = b"#!/usr/bin/env bash\nset -euo pipefail\n" + body
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = db_operator_fakes.install(tmp)
            out = subprocess.run(["bash", "-s", "--", "MB"], input=script, env=env, capture_output=True, timeout=30)
            self.assertEqual(out.stdout.decode().split(), ["102400", "20480", "81920"], out.stderr.decode())
            out = subprocess.run(["bash", "-s", "--", "KB"], input=script, env=env, capture_output=True, timeout=30)
            self.assertEqual(out.stdout.decode().split()[2], str(80 * 1024 * 1024))
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = db_operator_fakes.install(tmp, kubectl_cases=(
                "  *\"get pv pv-data-0 -o json\"*) printf '%s' '{\"spec\":{\"nfs\":{\"path\":\"/x\"}}}' ;;"))
            out = subprocess.run(["bash", "-s", "--", "MB"], input=script, env=env, capture_output=True, timeout=30)
            self.assertNotEqual(out.returncode, 0)
            self.assertIn(b"not on the node's filesystem", out.stderr)

    def _oracle_lock_stub(self, tmp: Path) -> dict[str, str]:
        """Fake kubectl and a fake `oracledb` around the real executor body. The fake
        database keeps one row lock in `tmp/lock` (owner pid) and logs every connect."""
        bindir = tmp / "bin"
        bindir.mkdir()
        pylib = tmp / "pylib"
        pylib.mkdir()
        (pylib / "oracledb.py").write_text(f"""import json, os
from pathlib import Path
TMP = Path({str(tmp)!r})
LOCK = TMP / "lock"
class _Err:
    def __init__(self, code): self.code = code
class DatabaseError(Exception): pass
def _holder():
    try: pid = int(LOCK.read_text())
    except (FileNotFoundError, ValueError): return None
    try: os.kill(pid, 0)
    except OSError: return None
    return pid
class Cursor:
    def __init__(self, conn): self.conn = conn; self.rows = []
    def execute(self, sql, **binds):
        # Oracle 23ai drops the connection ("Bad TTC Packet") when action is set to "".
        if self.conn.action == "": raise DatabaseError(_Err(4011))
        self.conn.log("sql", sql=sql, binds=binds, client_identifier=self.conn.client_identifier)
        if binds.get("k") != "commerce-settlement": raise DatabaseError(_Err(942))
        if "count(*)" in sql: self.rows = [(1,)]; return
        holder = _holder()
        if holder not in (None, os.getpid()): raise DatabaseError(_Err(30006))
        LOCK.write_text(str(os.getpid())); self.conn.locked = True; self.rows = [("commerce-settlement",)]
    def fetchone(self): return self.rows[0]
    def fetchall(self): return list(self.rows)
class Connection:
    def __init__(self, **kw):
        self.kw = kw; self.client_identifier = None; self.module = None; self.action = None; self.locked = False
        self.log("connect", **{{k: v for k, v in kw.items() if k != "password"}})
    def log(self, kind, **data):
        with (TMP / "calls").open("a") as f: f.write(json.dumps({{"kind": kind, "pid": os.getpid(), **data}}) + "\\n")
    def cursor(self): return Cursor(self)
    def rollback(self):
        if self.locked and _holder() == os.getpid(): LOCK.unlink()
        self.locked = False; self.log("rollback")
    def close(self): self.rollback(); self.log("close")
def connect(**kw):
    # python-oracledb thin refuses these before connecting (DPY-3029).
    for field in ("program", "machine", "osuser", "terminal"):
        if any(ch in kw.get(field, "") for ch in " ()="):
            raise DatabaseError(_Err(3029))
    return Connection(**kw)
""")
        secret = {"APP_USER": "banking", "APP_USER_PASSWORD": "pw-from-secret"}
        import base64
        kubectl = bindir / "kubectl"
        remote = load("oracle_lock_remote")
        # 실행 중인 DB 파드와 기동 스크립트 ConfigMap 은 매니페스트(10-oracle.yaml)에서 그대로 가져온다.
        import yaml
        docs = list(yaml.safe_load_all((ROOT.parents[1] / "core-banking/k8s/10-oracle.yaml").read_text(encoding="utf-8")))
        sts = next(d for d in docs if d["kind"] == "StatefulSet")
        cm = next(d for d in docs if d["kind"] == "ConfigMap" and d["metadata"]["name"] == remote.STARTDB_CONFIGMAP)
        (tmp / "pod.json").write_text(json.dumps({"spec": sts["spec"]["template"]["spec"]}))
        (tmp / "cm.json").write_text(json.dumps(cm))
        kubectl.write_text("#!/usr/bin/env bash\n"
                           f"printf '%s\\n' \"$*\" >>{tmp}/kubectl\n"
                           f"[[ -e {tmp}/kubectl-down ]] && {{ echo 'The connection to the server was refused' >&2; exit 1; }}\n"
                           "case \"$*\" in\n"
                           "  *'jsonpath={.spec.nodeName}'*) printf tb-w2 ;;\n"
                           # The commerce pods (the domain the lock's symptoms show in) run on tb-w1.
                           "  *'-n rca-testbed-commerce get pods -o jsonpath={range .items[*]}{.spec.nodeName}'*) printf 'tb-w1\\ntb-w1\\n' ;;\n"
                           f"  *'get nodes -o json'*) printf '%s' '{json.dumps({'items': db_operator_fakes.NODES})}' ;;\n"
                           f"  *'get pod testbed-oracle-0 -o json') cat {tmp}/pod.json ;;\n"
                           f"  *'get configmap oracle-startdb-scripts -o json') cat {tmp}/cm.json ;;\n"
                           "  *nodePort*) printf 30308 ;;\n"
                           f"  *APP_USER_PASSWORD*) printf {base64.b64encode(secret['APP_USER_PASSWORD'].encode()).decode()} ;;\n"
                           f"  *APP_USER*) printf {base64.b64encode(secret['APP_USER'].encode()).decode()} ;;\n"
                           "  *) exit 9 ;;\n"
                           "esac\n")
        kubectl.chmod(0o755)
        python = bindir / "python-with-oracledb"
        python.write_text(f"#!/usr/bin/env bash\nPYTHONPATH={pylib} exec {sys.executable} \"$@\"\n")
        python.chmod(0o755)
        return dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}", ORACLE_LOCK_PYTHON=str(python),
                    SCENARIO_PROFILE_STATE_ROOT=str(tmp / "state"))

    @staticmethod
    def _process_ended(pid: int) -> bool:
        """Gone or a zombie. The holder outlives the executor's shell, so whoever adopts it reaps it
        when it likes; kill(pid, 0) still succeeds on a zombie (seen 1 in 10 runs on 104)."""
        try:
            stat = Path(f"/proc/{pid}/stat").read_text()
        except FileNotFoundError:
            return True
        return stat.rsplit(")", 1)[1].split()[0] == "Z"

    def _oracle_lock_run(self, action: str, env: dict[str, str], hold: str | None = None) -> subprocess.CompletedProcess:
        argv, stdin = db_lock.build_invocation(compiler.compile_plan("f01-p-oracle-lock-cross-domain"), action)
        if hold is not None:
            argv[-1] = hold
        return subprocess.run(argv, input=stdin, env=env, capture_output=True, timeout=120, check=False)

    def test_oracle_lock_holds_the_row_as_an_operator_session_and_releases_it(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = self._oracle_lock_stub(tmp)
            (tmp / "state").mkdir()
            self.assertEqual(self._oracle_lock_run("preflight", env).returncode, 0)
            run = self._oracle_lock_run("run", env)
            self.assertEqual(run.returncode, 0, run.stderr.decode())
            holder = int((tmp / "lock").read_text())
            calls = [json.loads(line) for line in (tmp / "calls").read_text().splitlines()]
            hold_connect = next(c for c in calls if c["kind"] == "connect" and c["pid"] == holder)
            # Through tb-w3, a worker that runs neither the Oracle pod (tb-w2) nor the control plane nor the commerce
            # pods (tb-w1) whose payments the lock stops (user decision Q8, C6b review 2 중 2).
            self.assertEqual(hold_connect["dsn"], "192.168.122.14:30308/FREEPDB1")
            self.assertEqual(hold_connect["user"], "banking")
            self.assertEqual((hold_connect["program"], hold_connect["machine"], hold_connect["osuser"],
                              hold_connect["driver_name"]),
                             ("SQLcl", "ops-bastion", "dba", "jdbcthin : 23.7.0.25.1"))
            lock_sql = next(c for c in calls if c["kind"] == "sql" and c["pid"] == holder)
            self.assertEqual(lock_sql["sql"], "select id from accounts where id = :k for update wait 60"
                             .replace("accounts", "BANKING.accounts"))
            self.assertEqual(lock_sql["client_identifier"], "dba-maintenance")
            # 짧은 확인 세션에는 태그를 붙이지 않는다(러너의 태그 세션 수 관측이 잠금 세션만 센다).
            self.assertTrue(all(c["client_identifier"] is None for c in calls if c["kind"] == "sql" and c["pid"] != holder))
            # 잠금 중에는 같은 실행이 다시 시작되지 않는다.
            self.assertNotEqual(self._oracle_lock_run("preflight", env).returncode, 0)
            # kubectl 은 조회만 한다. DB 파드에 exec 하지 않는다.
            for line in (tmp / "kubectl").read_text().splitlines():
                self.assertEqual(next(w for w in line.split() if w in ("get", "exec", "apply", "delete", "patch")), "get", line)
            cleanup = self._oracle_lock_run("cleanup", env)
            self.assertEqual(cleanup.returncode, 0, cleanup.stderr.decode())
            self.assertFalse((tmp / "lock").exists())
            self.assertTrue(self._process_ended(holder))
            self.assertEqual(self._oracle_lock_run("recovery", env).returncode, 0)
            self.assertEqual(self._oracle_lock_run("cleanup", env).returncode, 0)
            self.assertNotIn("pw-from-secret", (tmp / "calls").read_text())

    def test_oracle_lock_releases_by_itself_when_the_hold_ends(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = self._oracle_lock_stub(tmp)
            (tmp / "state").mkdir()
            run = self._oracle_lock_run("run", env, hold="2")
            self.assertEqual(run.returncode, 0, run.stderr.decode())
            holder = int((tmp / "lock").read_text())
            deadline = time.monotonic() + 15
            while (tmp / "lock").exists() and time.monotonic() < deadline:
                time.sleep(0.2)
            self.assertFalse((tmp / "lock").exists())
            kinds = [json.loads(line)["kind"] for line in (tmp / "calls").read_text().splitlines()
                     if json.loads(line)["pid"] == holder]
            # 보유 시간이 끝나면 잠금 세션이 스스로 롤백하고 닫는다.
            self.assertEqual(kinds[-1], "close")
            self.assertIn("rollback", kinds)
            self.assertEqual(self._oracle_lock_run("cleanup", env).returncode, 0)

    def test_oracle_lock_cleanup_fails_while_another_session_still_holds_the_row(self) -> None:
        # 해제 확인은 서버 쪽이다: 우리 프로세스가 죽었어도 행을 잡을 수 없으면 실패한다.
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = self._oracle_lock_stub(tmp)
            (tmp / "state").mkdir()
            run = self._oracle_lock_run("run", env)
            self.assertEqual(run.returncode, 0, run.stderr.decode())
            other = subprocess.Popen(["sleep", "60"])
            try:
                self._oracle_lock_run("cleanup", env)  # stops our holder first
                (tmp / "state" / "db-lock-oracle-F01-P").mkdir(exist_ok=True)
                (tmp / "lock").write_text(str(other.pid))
                result = self._oracle_lock_run("cleanup", env)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotEqual(self._oracle_lock_run("recovery", env).returncode, 0)
            finally:
                other.kill()
                other.wait()

    def test_oracle_lock_cleanup_stops_the_local_session_even_when_the_api_is_down(self) -> None:
        # 리뷰 C6 2번: kube API 가 실패해도 이 호스트의 잠금 세션은 반드시 멈추고 실패를 보고한다.
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = self._oracle_lock_stub(tmp)
            (tmp / "state").mkdir()
            run = self._oracle_lock_run("run", env)
            self.assertEqual(run.returncode, 0, run.stderr.decode())
            holder = int((tmp / "lock").read_text())
            (tmp / "kubectl-down").touch()
            cleanup = self._oracle_lock_run("cleanup", env)
            self.assertNotEqual(cleanup.returncode, 0)
            self.assertTrue(self._process_ended(holder))
            self.assertFalse((tmp / "lock").exists())
            # 상태는 남아 API 가 돌아오면 다시 정리, 확인한다.
            (tmp / "kubectl-down").unlink()
            self.assertEqual(self._oracle_lock_run("cleanup", env).returncode, 0)
            self.assertEqual(self._oracle_lock_run("recovery", env).returncode, 0)

    def test_oracle_lock_cleanup_finds_a_session_whose_pid_file_is_gone(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = self._oracle_lock_stub(tmp)
            (tmp / "state").mkdir()
            self.assertEqual(self._oracle_lock_run("run", env).returncode, 0)
            holder = int((tmp / "lock").read_text())
            (tmp / "state" / "db-lock-oracle-F01-P" / "pid").unlink()
            self.assertNotEqual(self._oracle_lock_run("preflight", env).returncode, 0)
            self.assertEqual(self._oracle_lock_run("cleanup", env).returncode, 0)
            self.assertTrue(self._process_ended(holder))

    def test_oracle_lock_refuses_without_server_dead_connection_detection(self) -> None:
        # 리뷰 C6 1번(U8): 러너가 FIN 없이 사라지면 서버만이 잠금을 풀 수 있다. DB 파드가
        # SQLNET.EXPIRE_TIME 이 든 sqlnet.ora 를 마운트하지 않았으면 주입하지 않는다.
        remote = load("oracle_lock_remote")
        key = remote.STARTDB_SCRIPT_KEY

        def mounts(pod):
            return pod["spec"]["containers"][0]["volumeMounts"]

        def startdb(pod):
            return next(m for m in mounts(pod) if m["mountPath"] == remote.STARTDB_PATH)

        cases = {
            "not mounted": lambda pod, cm: pod["spec"]["containers"][0].update(
                volumeMounts=[m for m in mounts(pod) if m["mountPath"] != remote.STARTDB_PATH]),
            "other path": lambda pod, cm: startdb(pod).update(mountPath="/container-entrypoint-initdb.d/x"),
            "other configmap": lambda pod, cm: [v["configMap"].update(name="oracle-init-scripts")
                                                for v in pod["spec"]["volumes"] if v["name"] == startdb(pod)["name"]],
            "no script": lambda pod, cm: cm["data"].pop(key),
            "too slow": lambda pod, cm: cm["data"].update({key: cm["data"][key].replace("EXPIRE_MINUTES=1", "EXPIRE_MINUTES=10")}),
            "value not used": lambda pod, cm: cm["data"].update({key: "EXPIRE_MINUTES=1\n"}),
        }
        for name, spoil in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as raw:
                tmp = Path(raw)
                env = self._oracle_lock_stub(tmp)
                (tmp / "state").mkdir()
                pod, cm = json.loads((tmp / "pod.json").read_text()), json.loads((tmp / "cm.json").read_text())
                spoil(pod, cm)
                (tmp / "pod.json").write_text(json.dumps(pod))
                (tmp / "cm.json").write_text(json.dumps(cm))
                for action in ("preflight", "run"):
                    result = self._oracle_lock_run(action, env)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(b"dead connection detection is not in effect", result.stderr)
                self.assertFalse((tmp / "lock").exists())
        self.assertEqual(remote.SQLNET_EXPIRE_MAX_MINUTES, 2)

    def test_oracle_lock_hold_never_outlasts_the_injection_the_runner_allows(self) -> None:
        # U8: 러너가 죽어도 러너 컨테이너가 살아 있으면 잠금 세션은 hold 가 끝날 때 스스로 롤백한다.
        # 그 시각이 러너가 주입을 끝냈을 시각(max_injection_duration)보다 늦으면 안 된다.
        # (러너 컨테이너까지 사라지면 서버 dead connection detection 이 푼다. 아래 매니페스트 시험.)
        controllers = json.loads((ROOT / "registry/controllers.json").read_text())["controllers"]
        multi = load("timeline_multi_injection_executor")

        def seconds(value: str) -> int:
            number, unit = re.fullmatch(r"(\d+)([smh]?)", value).groups()
            return int(number) * {"": 1, "s": 1, "m": 60, "h": 3600}[unit]

        holds = {sid: [c["hold_seconds"]] for sid, c in db_lock.CONTRACTS.items() if c.get("engine") == "oracle"}
        for sid, contract in multi.CONTRACTS.items():
            holds[sid] = [step["hold_seconds"] for step in contract["steps"] if step["kind"] == "oracle_lock"]
        self.assertEqual(set(holds), {"F01-P", "F08-G", "F15-G"})
        for sid, values in holds.items():
            limit = seconds(controllers[sid]["max_injection_duration"])
            for hold in values:
                self.assertLessEqual(hold, limit, sid)

    def test_banking_oracle_manifest_turns_on_dead_connection_detection(self) -> None:
        # 기동 스크립트가 진짜 sqlnet.ora(oradata/dbconfig/<SID>, PVC 위)에 EXPIRE_TIME 을 한 줄만
        # 넣는지 실제로 돌려 본다: 처음, 다시 기동(같은 줄 유지), 다른 값이 있던 경우. sqlnet.ora 를
        # 마운트로 덮으면 이미지 진입 스크립트의 mv, rm 이 기동을 멈추므로 덮는 마운트가 없어야 한다.
        import yaml
        remote = load("oracle_lock_remote")
        docs = list(yaml.safe_load_all((ROOT.parents[1] / "core-banking/k8s/10-oracle.yaml").read_text(encoding="utf-8")))
        cm = next(d for d in docs if d["kind"] == "ConfigMap" and d["metadata"]["name"] == remote.STARTDB_CONFIGMAP)
        script = cm["data"][remote.STARTDB_SCRIPT_KEY]
        self.assertNotRegex(script, r"(?m)^\s*exit\b")  # 진입 스크립트가 source 해도 안전
        image_default = ("NAMES.DIRECTORY_PATH = (EZCONNECT, TNSNAMES)\n"
                         "# See https://github.com/gvenzl/oci-oracle-xe/issues/43\nDISABLE_OOB=ON\nBREAK_POLL_SKIP=1000\n")
        # 리뷰 2회차 T-F: 소문자 표기의 기존 줄도 같은 파라미터라 하나로 합친다.
        for before in (image_default, image_default + "SQLNET.EXPIRE_TIME = 10\n",
                       image_default + "sqlnet.expire_time = 10\n", "  Sqlnet.Expire_Time=5\n" + image_default):
            with tempfile.TemporaryDirectory() as raw:
                base = Path(raw)
                conf = base / "oradata" / "dbconfig" / "FREE"
                conf.mkdir(parents=True)
                (conf / "sqlnet.ora").write_text(before)
                runner = base / "10-sqlnet-expire-time.sh"
                runner.write_text(script)
                env = dict(os.environ, ORACLE_BASE=str(base), ORACLE_SID="FREE")
                for _ in range(2):
                    subprocess.run(["bash", str(runner)], env=env, check=True, capture_output=True)
                after = (conf / "sqlnet.ora").read_text()
                self.assertEqual(re.findall(r"(?im)^\s*SQLNET\.EXPIRE_TIME.*$", after), ["SQLNET.EXPIRE_TIME = 1"])
                for kept in ("NAMES.DIRECTORY_PATH = (EZCONNECT, TNSNAMES)", "DISABLE_OOB=ON", "BREAK_POLL_SKIP=1000"):
                    self.assertIn(kept, after)
        sts = next(d for d in docs if d["kind"] == "StatefulSet")
        spec = sts["spec"]["template"]["spec"]
        volume = next(v for v in spec["volumes"] if (v.get("configMap") or {}).get("name") == remote.STARTDB_CONFIGMAP)
        self.assertEqual(volume["configMap"].get("defaultMode"), 0o555)
        mounts = spec["containers"][0]["volumeMounts"]
        self.assertIn({"name": volume["name"], "mountPath": remote.STARTDB_PATH}, mounts)
        self.assertFalse([m for m in mounts if m["mountPath"].endswith("/network/admin/sqlnet.ora")])

    def test_oracle_lock_client_refuses_identifiers_that_are_not_plain_names(self) -> None:
        # 식별자는 따옴표 없이 SQL 에 들어가므로 이름 모양만 받는다. 키 값은 바인드 변수다.
        client = load("oracle_lock_session")
        for bad in ("accounts; drop table x", "\"accounts\"", "", "1accounts", "acc ounts"):
            with self.subTest(bad=bad), unittest.mock.patch.dict(
                os.environ, {"LOCK_SCHEMA": "BANKING", "LOCK_TABLE": bad, "LOCK_KEYCOL": "id"}, clear=False
            ):
                with self.assertRaises(SystemExit):
                    client._target()
        with unittest.mock.patch.dict(os.environ, {"LOCK_SCHEMA": "BANKING", "LOCK_TABLE": "accounts", "LOCK_KEYCOL": "id"}):
            self.assertEqual(client._target(), ("BANKING.accounts", "id"))

    def test_db_account_locks_only_the_app_account_and_unlocks_it(self) -> None:
        # F35-R: 주입은 계정 상태 한 칸(ACCOUNT_STATUS)만 뒤집는다. 세션을 끊거나
        # 비밀번호를 바꾸면 "기존 세션은 살고 새 로그인만 막힌다"는 지문이 사라진다.
        plan = compiler.compile_plan("f35-r-banking-oracle-app-account-locked")
        argv, stdin = db_account.build_invocation(plan, "run")
        self.assertEqual(argv[0], "/usr/bin/bash")
        # 시나리오 id 는 kubectl 이쪽에 머문다(G6, 원칙 8).
        self.assertNotIn("F35-R", argv)
        script = stdin.decode()
        self.assertNotIn("F35-R", script)
        run_case = script.split("run)")[1].split(";;")[0]
        self.assertIn("expect OPEN", run_case)
        self.assertIn("flip lock", run_case)
        self.assertIn("expect LOCKED", run_case)
        cleanup_case = script.split("cleanup)")[1].split(";;")[0]
        self.assertIn("flip unlock", cleanup_case)
        self.assertIn("expect OPEN", cleanup_case)
        for forbidden in ("kill session", "identified by", "drop user", "password"):
            self.assertNotIn(forbidden, own_body(script).lower())
        params = dict(db_account.CONTRACTS["F35-R"])
        params["account"] = "LUCIDA_MON"
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            db_account.validate("F35-R", params, {})
        with self.assertRaisesRegex(ExecutorError, "no verified database account contract"):
            db_account.validate("F14-P", db_account.CONTRACTS["F35-R"], {})

    def test_db_account_profile_limit_assigns_one_capped_profile_and_reverts_it(self) -> None:
        # F54-R: 주입은 새 프로필 하나(호출당 논리 읽기 한도)를 만들어 앱 계정에 붙이는 것뿐이다.
        # 계정 상태를 잠그거나 세션을 끊으면 "기존 세션은 그대로, 새 세션의 무거운 호출만 끊긴다"는
        # 지문이 F35-R(잠금)이나 다른 장애가 된다. DEFAULT 프로필을 고치면 DPM 계정(LUCIDA_MON)까지 묶인다.
        plan = compiler.compile_plan("f54-r-banking-oracle-app-account-call-read-limit-breaks-history")
        argv, stdin = db_account.build_invocation(plan, "run")
        self.assertEqual(argv[:4], ["/usr/bin/bash", "-s", "--", "run"])
        self.assertEqual(argv[4:], ["rca-testbed-banking", "testbed-oracle-0", "FREEPDB1", "BANKING",
                                    "APP_CALL_LIMITS", "LOGICAL_READS_PER_CALL", "30000"])
        self.assertNotIn("F54-R", argv)
        script = stdin.decode()
        self.assertNotIn("F54-R", script)
        self.assertNotEqual(stdin, db_account.ORACLE_REMOTE)
        run_case = script.split("run)")[1].split(";;")[0]
        self.assertIn('expect "DEFAULT|NONE|TRUE"', run_case)
        self.assertIn('"create profile $profile limit $resource $limit;" "alter user $account profile $profile;"', run_case)
        self.assertIn('expect "$profile|$limit|TRUE"', run_case)
        cleanup_case = script.split("cleanup)")[1].split(";;")[0]
        self.assertIn('"alter user $account profile default;"', cleanup_case)
        self.assertIn('"drop profile $profile;"', cleanup_case)
        self.assertIn('expect "DEFAULT|NONE|TRUE"', cleanup_case)
        for forbidden in ("kill session", "identified by", "account lock", "drop user", "password",
                          "alter profile default", "$profile cascade"):
            self.assertNotIn(forbidden, own_body(script).lower())
        # F35-R 은 그대로 잠금 스크립트를 쓴다.
        f35r_argv, f35r_stdin = db_account.build_invocation(
            compiler.compile_plan("f35-r-banking-oracle-app-account-locked"), "run")
        self.assertEqual(f35r_stdin, db_account.ORACLE_REMOTE)
        self.assertEqual(len(f35r_argv), 8)
        params = dict(db_account.CONTRACTS["F54-R"])
        params["limit"] = 100000
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            db_account.validate("F54-R", params, {})
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            db_account.validate("F54-R", db_account.CONTRACTS["F35-R"], {})

    def test_db_account_mysql_hourly_write_cap_sets_one_limit_and_lifts_it(self) -> None:
        # F54-P: 주입은 food 앱 계정 하나에 시간당 쓰기 한도(MAX_UPDATES_PER_HOUR) 하나를 거는 것뿐이다.
        # 질의 수 한도(MAX_QUERIES_PER_HOUR)는 드라이버의 접속 초기화와 health 까지 막아 풀이 비고 입구가 끊긴다.
        # 연결을 끊거나 잠그거나 권한을 건드리면 "기존 연결은 그대로, 새 연결의 쓰기만 공유 카운터가 차면 1226"이라는
        # 지문이 F35-R(잠금), 권한 회수(1142), F38-R(인스턴스 read_only) 같은 다른 장애가 된다. DPM 계정 lucida_mon 은 대상이 아니다.
        plan = compiler.compile_plan("f54-p-food-mysql-app-account-hourly-write-cap-breaks-orders")
        argv, stdin = db_account.build_invocation(plan, "run")
        self.assertEqual(argv[:4], ["/usr/bin/bash", "-s", "--", "run"])
        self.assertEqual(argv[4:], ["rca-testbed-food", "testbed-mysql-0", "fooddelivery", "%",
                                    "MAX_UPDATES_PER_HOUR", "500"])
        self.assertNotIn("F54-P", argv)
        self.assertEqual(stdin, db_account.MYSQL_LIMIT_REMOTE)
        script = stdin.decode()
        self.assertNotIn("F54-P", script)
        self.assertIn("  MAX_UPDATES_PER_HOUR) ;;\n  *) exit 2 ;;", script)
        self.assertIn("FROM mysql.user WHERE user='$account' AND host='$host'", script)
        run_case = script.split("  run)")[1].split(";;")[0]
        order = ['expect "0|0|0|0"', 'cap "$limit"', 'expect "$limit|0|0|0"']
        positions = [run_case.index(x) for x in order]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("ALTER USER '$account'@'$host' WITH $resource $1;", script)
        cleanup_case = script.split("  cleanup)")[1].split(";;")[0]
        self.assertIn("cap 0", cleanup_case)
        self.assertIn('expect "0|0|0|0"', cleanup_case)
        for forbidden in ("kill", "identified", "account lock", "revoke", "grant ", "drop ", "password expire",
                          "max_queries_per_hour", "set global", "lucida_mon"):
            self.assertNotIn(forbidden, own_body(script).lower())
        # Oracle 두 시나리오는 그대로 자기 스크립트를 쓴다.
        _, f54r_stdin = db_account.build_invocation(
            compiler.compile_plan("f54-r-banking-oracle-app-account-call-read-limit-breaks-history"), "run")
        self.assertEqual(f54r_stdin, db_account.ORACLE_PROFILE_REMOTE)
        params = dict(db_account.CONTRACTS["F54-P"])
        for change in ({"resource": "MAX_QUERIES_PER_HOUR"}, {"account": "lucida_mon"}, {"limit": 0}, {"host": "localhost"}):
            with self.assertRaisesRegex(ExecutorError, "exactly match"):
                db_account.validate("F54-P", {**params, **change}, {})
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            db_account.validate("F54-P", db_account.CONTRACTS["F54-R"], {})

    def test_db_account_postgres_password_expiry_dates_one_role_and_renews_it(self) -> None:
        # F71-R: 주입은 commerce 애플리케이션 역할 하나의 비밀번호 기한(VALID UNTIL)을 지금으로 두는 것뿐이다.
        # 비밀번호를 바꾸거나 역할을 잠그거나(NOLOGIN) 세션을 끊으면 "열린 연결은 그대로, 새 비밀번호 로그인만 거절"이라는
        # 지문이 F65-P(없는 역할 이름), F35-R(계정 잠금), F25-H(DB 다운) 같은 다른 장애가 된다. 실행기는 파드 local 소켓(trust)으로
        # 들어가 만료에 막히지 않고(파드 안에는 psql 하나, pdb_pod), 로그인 확인은 러너의 네트워크 세션이다. DPM 역할 lucida_mon 은
        # 대상이 아니다.
        plan = compiler.compile_plan("f71-r-commerce-postgres-app-account-password-expiry")
        argv, stdin = db_account.build_invocation(plan, "run")
        self.assertEqual(argv[:4], ["/usr/bin/bash", "-s", "--", "run"])
        self.assertEqual(argv[4:], ["rca-testbed-commerce", "testbed-postgres-0", "commerce"])
        self.assertNotIn("F71-R", argv)
        self.assertEqual(stdin, db_account.POSTGRES_EXPIRY_REMOTE)
        script = stdin.decode()
        self.assertNotIn("F71-R", script)
        own = own_body(script)
        self.assertIn('sql() { pdb_pod "$1"; }', own)
        self.assertIn("SET pg_stat_statements.track = none;", script)
        self.assertNotIn(" exec ", own)
        self.assertNotIn("kubectl", own)
        self.assertIn('if err="$(pdb "SELECT 1" 2>&1 >/dev/null)"; then echo ok', own)
        # Only a refused password reads as refused; no route or a timeout stops the action instead.
        self.assertIn('elif [[ "$err" == *"password authentication failed"* ]]; then echo refused', own)
        script = own
        run_case = script.split("  run)")[1].split(";;")[0]
        order = ['expect "NONE|true|scram-sha-256"', "VALID UNTIL '$now'", 'expect "EXPIRED|true|scram-sha-256"',
                 '[[ "$(netlogin)" == refused ]]']
        positions = [run_case.index(x) for x in order]
        self.assertEqual(positions, sorted(positions))
        preflight_case = script.split("  preflight)")[1].split(";;")[0]
        self.assertIn('[[ "$(netlogin)" == ok ]]', preflight_case)
        cleanup_case = script.split("  cleanup)")[1].split(";;")[0]
        self.assertIn("VALID UNTIL 'infinity'", cleanup_case)
        self.assertIn('expect "NONE|true|scram-sha-256"', cleanup_case)
        self.assertIn('[[ "$(netlogin)" == ok ]]', cleanup_case)
        for forbidden in ("password '", "encrypted password", "nologin", "pg_terminate_backend", "pg_cancel_backend",
                          "revoke", "grant ", "drop ", "alter system", "lucida_mon", "pg_hba.conf"):
            self.assertNotIn(forbidden, script.lower())
        # 다른 세 시나리오는 그대로 자기 스크립트를 쓴다.
        _, f35r_stdin = db_account.build_invocation(
            compiler.compile_plan("f35-r-banking-oracle-app-account-locked"), "run")
        self.assertEqual(f35r_stdin, db_account.ORACLE_REMOTE)
        params = dict(db_account.CONTRACTS["F71-R"])
        for change in ({"account": "lucida_mon"}, {"engine": "mysql"}, {"pod": "testbed-postgres-1"},
                       {"change": "password-reset"}, {"namespace": "rca-testbed-food"}):
            with self.assertRaisesRegex(ExecutorError, "exactly match"):
                db_account.validate("F71-R", {**params, **change}, {})
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            db_account.validate("F71-R", db_account.CONTRACTS["F35-R"], {})

    def test_db_account_postgres_host_rule_narrows_the_catch_all_and_restores_it(self) -> None:
        # F71-H: 주입은 pg_hba 의 모든 주소 네트워크 규칙 한 줄을 노드 주소와 관리망 규칙으로 바꾸고 설정을 다시 읽히는 것뿐이다.
        # 역할의 비밀번호, 기한, 로그인 가능 여부를 건드리거나 세션을 끊으면 F71-R(기한 경과), F35-R(잠금), F25-H(DB 다운)의
        # 지문이 된다. local 규칙은 그대로라 실행기는 파드 local 소켓(trust)으로 계속 들어가고(파드 안에는 psql 하나, pdb_pod),
        # NodePort 로 노드 주소에 닿는 DPM 은 허용 목록 안이다. 빠지는 것은 같은 노드 서비스 파드 대역뿐이다.
        plan = compiler.compile_plan("f71-h-commerce-postgres-access-rule-omits-app-pods")
        argv, stdin = db_account.build_invocation(plan, "run")
        self.assertEqual(argv[:4], ["/usr/bin/bash", "-s", "--", "run"])
        self.assertEqual(argv[4:], ["rca-testbed-commerce", "testbed-postgres-0", "commerce",
                                    "10.244.3.1/32,192.168.122.0/24,192.168.213.0/24,192.168.230.0/24",
                                    "10.244.3.0/24"])
        self.assertNotIn("F71-H", argv)
        self.assertEqual(stdin, db_account.POSTGRES_HBA_REMOTE)
        script = stdin.decode()
        self.assertNotIn("F71-H", script)
        own = own_body(script)
        self.assertIn('sql() { pdb_pod "$1"; }', own)
        self.assertIn("FROM pg_hba_file_rules", own)
        # v4 C6b: the file is rewritten by the server's own functions through psql alone in the pod, not by a
        # shell there; the reload is confirmed by a new session's configuration load time. No network session,
        # so no check of the runner's own source (it must not be the DB monitor's allowed address).
        self.assertIn("pg_read_binary_file(current_setting('hba_file'))", own)
        self.assertIn("lo_export(o, current_setting('hba_file'))", own)
        self.assertNotIn(" exec ", own)
        self.assertNotIn("kubectl", own)
        run_case = own.split("  run)")[1].split(";;")[0]
        order = ['expect "1|0|0"', "inside", "bites", "edit narrow", 'expect "0|$n|0"', "reload",
                 'until_reloaded "$before"']
        positions = [run_case.index(x) for x in order]
        self.assertEqual(positions, sorted(positions))
        preflight_case = own.split("  preflight)")[1].split(";;")[0]
        self.assertIn("bites", preflight_case)
        self.assertNotIn("edit", preflight_case)
        self.assertNotIn("self_allowed", own)
        self.assertNotIn("pdb ", own)
        cleanup_case = own.split("  cleanup)")[1].split(";;")[0]
        self.assertIn("edit restore", cleanup_case)
        self.assertIn('until_reloaded "$before"', cleanup_case)
        for forbidden in ("valid until", "nologin", "password '", "pg_terminate_backend", "pg_cancel_backend",
                          "revoke", "grant ", "drop ", "alter system", "alter role", "lucida_mon", "pg_ctl",
                          "postgresql.conf"):
            self.assertNotIn(forbidden, own.lower())
        # F71-R 은 그대로 기한 스크립트를 쓴다.
        _, f71r_stdin = db_account.build_invocation(
            compiler.compile_plan("f71-r-commerce-postgres-app-account-password-expiry"), "run")
        self.assertEqual(f71r_stdin, db_account.POSTGRES_EXPIRY_REMOTE)
        params = dict(db_account.CONTRACTS["F71-H"])
        for change in ({"allowed_sources": ["10.244.3.0/24"]}, {"allowed_sources": []}, {"omitted_cidr": "10.244.1.0/24"},
                       {"change": "password-valid-until-now"}, {"pod": "testbed-postgres-1"}, {"engine": "mysql"}):
            with self.assertRaisesRegex(ExecutorError, "exactly match"):
                db_account.validate("F71-H", {**params, **change}, {})
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            db_account.validate("F71-H", db_account.CONTRACTS["F71-R"], {})

    F74R_SLUG = "f74-r-banking-transfer-arrival-poll-count-saturates-oracle"

    def test_db_cursor_reset_is_a_read_only_companion_that_purges_one_statement_after_the_load(self) -> None:
        # F74-R(runbook §8-11, 2026-11-09 사용자 결정): 폴링이 건수 질의 byb2y2hv7p4ag 에 다른 plan(847607780) 자식
        # 커서를 남겨 은행 평시가 약 33시간 느렸다. 정리는 그 문장 하나의 커서를 비우는 것이고, SPM 이나 통계 재수집
        # (표 통계 자체를 바꿈), 공유 풀 전체 비우기는 쓰지 않는다.
        plan = compiler.compile_plan(self.F74R_SLUG)
        self.assertEqual([i["profile_id"] for i in plan["profile_instances"]], ["load.north_south", "db.cursor_reset"])
        self.assertEqual(plan["controller"]["binding"]["companion_refs"], ["db.cursor_reset"])
        argv, stdin = db_cursor_reset.build_invocation(plan, "cleanup")
        self.assertEqual(argv, ["/usr/bin/bash", "-s", "--", "cleanup", "rca-testbed-banking", "testbed-oracle-0",
                                "FREEPDB1", "byb2y2hv7p4ag", "2603328921", "300"])
        script = stdin.decode()
        # 시나리오 id 는 kubectl 이쪽에 머문다(G6, 원칙 8).
        self.assertNotIn("F74-R", argv)
        self.assertNotIn("F74-R", script)
        run_case = script.split("\n  run)")[1].split(";;")[0]
        self.assertNotIn("purge", run_case)
        cleanup_case = script.split("\n  cleanup)")[1].split(";;")[0]
        self.assertIn("purge", cleanup_case)
        self.assertIn("sys.dbms_shared_pool.purge(c.name, 'C')", script)
        self.assertIn("select address||','||hash_value as name from v\\$sqlarea where sql_id=$q$sql_id$q", script)
        recovery_case = script.split("\n  recovery)")[1].split(";;")[0]
        self.assertNotIn("purge", recovery_case)
        self.assertEqual(script.count("whenever sqlerror exit failure"), 3)
        for forbidden in ("flush shared_pool", "dbms_spm", "gather_table_stats", "gather_schema_stats", "no_invalidate",
                          "alter system", "kill session", "delete ", "update ", "insert "):
            self.assertNotIn(forbidden, script.lower())
        for change in ({"sql_id": "bzbd2xfdtjdxv"}, {"expected_plan_hash_value": 847607780},
                       {"reparse_wait_seconds": 3600}, {"pdb": "FREE"}):
            with self.assertRaisesRegex(ExecutorError, "exactly match"):
                db_cursor_reset.validate("F74-R", {**db_cursor_reset.CONTRACTS["F74-R"], **change}, {})
        with self.assertRaisesRegex(ExecutorError, "no verified cursor reset contract"):
            db_cursor_reset.validate("F42-R", db_cursor_reset.CONTRACTS["F74-R"], {})

    def _cursor_stub(self, tmp: Path, children: list[tuple[int, int]], after_purge: list[tuple[int, int]] | None,
                     ) -> dict[str, str]:
        """A fake Oracle behind the operator client (v4 C6b; it used to be kubectl exec -> sqlplus) around
        the real script. `children` is v$sql for the statement as (plan_hash_value, executions) lines; a
        purge replaces it with `after_purge` (the steady load's re-parse), or leaves it as it is when
        `after_purge` is None (a child the purge could not free)."""
        rows = lambda items: "".join(f"{plan} {execs}\n" for plan, execs in items)
        (tmp / "children").write_text(rows(children))
        (tmp / "after_purge").write_text("keep" if after_purge is None else rows(after_purge))
        fake = f"""import re, sys
from pathlib import Path
tmp = Path({str(tmp)!r})
sql = sys.stdin.read()
with (tmp / "calls").open("a") as log:
    log.write(sql.replace("\\n", " ") + "\\n")
if "dbms_shared_pool.purge" in sql:
    after = (tmp / "after_purge").read_text()
    if after != "keep":
        (tmp / "children").write_text(after)
elif "from dba_objects" in sql:
    print("VALID")
elif "from v$sql where sql_id=" in sql:
    expected = int(re.search(r"plan_hash_value<>(\\d+)", sql).group(1))
    rows = [tuple(map(int, line.split())) for line in (tmp / "children").read_text().splitlines() if line.strip()]
    other = sorted({{p for p, e in rows if p != expected}})
    print("|".join(map(str, [len(rows), sum(1 for p, e in rows if e > 0), len([r for r in rows if r[0] != expected]),
                            sum(1 for p, e in rows if e > 0 and p != expected)])) + "|" + (",".join(map(str, other)) or "-"))
else:
    sys.exit(7)
"""
        return db_operator_fakes.install(tmp, oracle=fake)

    def _cursor_run(self, action: str, env: dict[str, str], wait: str | None = None) -> subprocess.CompletedProcess:
        argv, stdin = db_cursor_reset.build_invocation(compiler.compile_plan(self.F74R_SLUG), action)
        if wait is not None:
            argv[-1] = wait
        return subprocess.run(argv, input=stdin, env=env, capture_output=True, timeout=120, check=False)

    def test_db_cursor_reset_refuses_to_start_on_a_stuck_plan(self) -> None:
        # 은행 녹화 전 계획 점검: 이미 다른 plan 으로 실행 중이면 주입 전에 멈춘다. 커서가 공유 풀에 없으면(밀려남)
        # 고착의 증거가 아니라 통과한다.
        with tempfile.TemporaryDirectory() as raw:
            env = self._cursor_stub(Path(raw), [(2603328921, 215897)], None)
            self.assertEqual(self._cursor_run("preflight", env).returncode, 0)
            self.assertEqual(self._cursor_run("run", env).returncode, 0)
            self.assertNotIn("purge", (Path(raw) / "calls").read_text())
        with tempfile.TemporaryDirectory() as raw:
            env = self._cursor_stub(Path(raw), [(2603328921, 900), (847607780, 40)], None)
            for action in ("preflight", "run"):
                result = self._cursor_run(action, env)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"runs on plan 847607780, expected 2603328921", result.stderr)
        with tempfile.TemporaryDirectory() as raw:
            env = self._cursor_stub(Path(raw), [], None)
            self.assertEqual(self._cursor_run("preflight", env).returncode, 0)

    def test_db_cursor_reset_cleanup_purges_and_recovery_proves_the_plan_came_back(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = self._cursor_stub(tmp, [(2603328921, 900), (847607780, 4000)], [(2603328921, 3)])
            self.assertEqual(self._cursor_run("cleanup", env).returncode, 0)
            self.assertEqual((tmp / "calls").read_text().count("dbms_shared_pool.purge"), 1)
            self.assertEqual(self._cursor_run("recovery", env).returncode, 0)

    def test_db_cursor_reset_recovery_fails_when_the_statement_comes_back_on_another_plan(self) -> None:
        # 계획 복귀 확인 실패는 recovery 실패이고, profile-control 은 recovery 가 실패한 cleanup 을 실패로 보고한다
        # (test_profile_control.test_cleanup_is_reported_failed_when_recovery_check_fails).
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = self._cursor_stub(tmp, [(847607780, 4000)], [(2603328921, 0), (847607780, 2)])
            # 다시 파싱된 자식이 아직 실행 전이면 cleanup 은 남은 다른 plan 자식을 본다.
            result = self._cursor_run("cleanup", env)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((tmp / "calls").read_text().count("dbms_shared_pool.purge"), 3)
            result = self._cursor_run("recovery", env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"came back on plan 847607780, expected 2603328921", result.stderr)

    def test_db_cursor_reset_cleanup_fails_when_the_stuck_child_survives_the_purge(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = self._cursor_stub(tmp, [(847607780, 4000)], None)
            result = self._cursor_run("cleanup", env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"attempt 3: sql_id byb2y2hv7p4ag still has a child on plan 847607780", result.stderr)

    def test_db_cursor_reset_recovery_fails_when_the_statement_is_not_run_again_in_time(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            env = self._cursor_stub(Path(raw), [], None)
            result = self._cursor_run("recovery", env, wait="0")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"was not executed again within 0s", result.stderr)

    def test_host_firewall_adds_one_allowlist_chain_for_new_connections_and_removes_it(self) -> None:
        # F44-R: 주입은 tb-w3 FORWARD 맨 위에 한 포트로 가는 새 연결(conntrack NEW)만 허용 목록 체인으로
        # 보내는 규칙과 그 체인뿐이다. 이미 맺어진 연결을 끊거나(원본의 '지속 소켓은 다시 맺어질 때까지 무사'가
        # 사라진다) 정책, INPUT, 다른 체인을 건드리면 다른 장애(노드 단절, SSH 복구 경로 차단)가 된다.
        plan = compiler.compile_plan("f44-r-food-node-firewall-allowlist-omits-order")
        argv, stdin = host_firewall.build_invocation(plan, "run")
        self.assertEqual(argv[:3], ["/usr/bin/bash", "-s", "--"])
        self.assertEqual(argv[3:10], ["run", "192.168.122.14", "tb-w3", "rca-testbed-food",
                                      "testbed-restaurant", "testbed-order", "10.244.2.0/24"])
        # 시나리오 id 는 체인 이름, 주석, 로그 접두어, 상태 파일 어디에도 없다(G6, 원칙 8).
        self.assertFalse(any("F44" in arg or "f44" in arg for arg in argv))
        script = stdin.decode()
        self.assertNotIn("F44-R", script)
        self.assertIn("--ctstate NEW", script)
        run_case = script.split("\n  run)")[1].split(";;")[0]
        self.assertIn('ipt -N "$chain"', run_case)
        self.assertIn('-j RETURN', run_case)
        self.assertIn('-j LOG --log-prefix "$prefix"', run_case)
        self.assertIn('ipt -A "$chain" -j DROP', run_case)
        self.assertIn('ipt -I "${jump[@]:0:1}" 1', run_case)
        # 상태 파일을 규칙보다 먼저 써서 중간에 실패한 run 도 cleanup 이 치운다.
        self.assertLess(run_case.index('mv -T "$state.tmp" "$state"'), run_case.index('ipt -N "$chain"'))
        cleanup_case = script.split("\n  cleanup)")[1].split(";;")[0]
        self.assertIn('ipt -D "${jump[@]}"', cleanup_case)
        self.assertIn('ipt -F "$chain"; ipt -X "$chain"', cleanup_case)
        for forbidden in ("-P FORWARD", "INPUT", "OUTPUT", "REJECT", "-F FORWARD", "conntrack -F", "ufw", "tc qdisc", "sudo bash"):
            self.assertNotIn(forbidden, script)
        # 빠뜨린 호출자(order)가 실제로 허용 목록 밖인지는 preflight 가 살아 있는 파드로 확인한다.
        self.assertIn("allowed_by_list", script.split("\nplacement_ok()")[1].split("\n}")[0])
        params = dict(host_firewall.CONTRACTS["F44-R"])
        params["allowed_sources"] = params["allowed_sources"] + ["10.244.2.0/24"]
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            host_firewall.validate("F44-R", params, {})
        with self.assertRaisesRegex(ExecutorError, "no verified host firewall contract"):
            host_firewall.validate("F10-H", host_firewall.CONTRACTS["F44-R"], {})
        bad = json.loads(json.dumps(plan))
        for row in bad["profile_instances"]:
            if row["profile_id"] == "host.firewall":
                row["location"] = {**row["location"], "host": "192.168.122.11"}
        with self.assertRaisesRegex(ExecutorError, "measured worker"):
            host_firewall.build_invocation(bad, "run")
        # 같은 노드 호출자(F44-R)는 호출자 네임스페이스, 노드, 대역이 지켜지는 쪽과 같다.
        self.assertEqual(argv[16:], ["rca-testbed-food", "tb-w3", "10.244.2.0/24"])

    def test_host_firewall_cross_node_caller_and_cleanup_without_state(self) -> None:
        # F44-P: 지켜지는 transfer 는 tb-w2, 빠진 호출자 commerce payment 는 다른 노드 tb-w1 의 다른 네임스페이스에
        # 있다. preflight 는 호출자를 자기 노드, 자기 대역에서 찾고 허용 목록 밖인지 본다(지켜지는 대역 안에서
        # 찾으면 다른 노드 호출자는 늘 실패한다). 주입은 F44-R 과 같은 꼴(FORWARD 맨 위 NEW 점프와 체인 하나)이다.
        plan = compiler.compile_plan("f44-p-banking-node-firewall-omits-commerce-settlement")
        argv, stdin = host_firewall.build_invocation(plan, "run")
        self.assertEqual(argv[3:10], ["run", "192.168.122.11", "tb-w2", "rca-testbed-banking",
                                      "testbed-transfer", "testbed-payment", "10.244.1.0/24"])
        self.assertEqual(argv[16:], ["rca-testbed-commerce", "tb-w1", "10.244.3.0/24"])
        self.assertFalse(any("F44" in arg or "f44" in arg for arg in argv))
        script = stdin.decode()
        placement = script.split("\nplacement_ok()")[1].split("\n}")[0]
        self.assertIn('placed "$caller_ns" "$caller" "$caller_node"', placement)
        self.assertIn('in_cidr "$from" "$caller_cidr"', placement)
        self.assertIn("allowed_by_list", placement)
        # 러너 컨테이너가 규칙이 걸린 채 다시 만들어져 상태 파일을 잃어도 cleanup 이 노드의 규칙을 읽어 지운다.
        cleanup_case = script.split("\n  cleanup)")[1].split(";;")[0]
        self.assertNotIn('[[ -e "$state" ]] || exit 0', cleanup_case)
        self.assertLess(cleanup_case.index("r=$(rules)"), cleanup_case.index('ipt -D "${jump[@]}"'))
        contract = host_firewall.CONTRACTS["F44-P"]
        # 빠진 호출자 대역은 허용 목록에 없고, banking 자신의 파드 대역과 진입 노드 대역은 있다.
        self.assertNotIn(contract["omitted_caller_cidr"], contract["allowed_sources"])
        self.assertIn(contract["protected_cidr"], contract["allowed_sources"])
        self.assertIn("10.244.0.0/24", contract["allowed_sources"])
        params = dict(contract)
        params["allowed_sources"] = params["allowed_sources"] + ["10.244.3.0/24"]
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            host_firewall.validate("F44-P", params, {})

    def test_host_firewall_oracle_listener_allowlist_omits_same_node_app_pods(self) -> None:
        # F72-R: 지켜지는 것은 tb-w2 의 Oracle 리스너(1521)이고, 빠진 호출자는 같은 노드에서 자기 파드 주소로
        # 붙는 banking 앱(대표 transfer, account·ledger 도 같은 대역)이다. 허용 목록은 노드 주소(/32)와 호스트,
        # 관리망뿐이라 앱 파드 대역(10.244.1.0/24)이 통째로 빠지고, NodePort 로 SNAT 되어 오는 DB 감시는 남는다.
        plan = compiler.compile_plan("f72-r-banking-node-firewall-omits-oracle-app-clients")
        argv, stdin = host_firewall.build_invocation(plan, "run")
        self.assertEqual(argv[3:12], ["run", "192.168.122.11", "tb-w2", "rca-testbed-banking",
                                      "testbed-oracle", "testbed-transfer", "10.244.1.0/24", "1521",
                                      "ORACLE-LSNR-IN"])
        # 같은 노드 호출자라 호출자 네임스페이스, 노드, 대역은 지켜지는 쪽과 같다.
        self.assertEqual(argv[16:], ["rca-testbed-banking", "tb-w2", "10.244.1.0/24"])
        self.assertFalse(any("F72" in arg or "f72" in arg for arg in argv))
        self.assertNotIn(b"F72", stdin)
        contract = host_firewall.CONTRACTS["F72-R"]
        self.assertNotIn(contract["protected_cidr"], contract["allowed_sources"])
        self.assertIn("10.244.1.1/32", contract["allowed_sources"])
        # 119 DPM 은 tb-w3 NodePort 로 들어와 tb-w3 flannel 주소로 SNAT 되어 온다.
        self.assertIn("10.244.2.0/32", contract["allowed_sources"])
        self.assertTrue(all(src.endswith("/32") for src in contract["allowed_sources"] if src.startswith("10.244.")))
        params = dict(contract)
        params["allowed_sources"] = params["allowed_sources"] + ["10.244.1.0/24"]
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            host_firewall.validate("F72-R", params, {})
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            host_firewall.validate("F72-R", host_firewall.CONTRACTS["F44-P"], {})
        # 규칙 제거 직후 호출자 파드는 풀이 다시 붙기 전까지 NotReady 다. recovery 가 한 번만 보면 효과가 이미
        # 끝난 실행이 DIRTY 로 멈춘다(2026-10-23 F72-R 2회). 규칙 부재는 바로 보고, 파드 Ready 는 기한까지 기다린다.
        recovery_case = stdin.decode().split("\n  recovery)")[1].split(";;")[0]
        self.assertLess(recovery_case.index('if ours "$r"; then exit 1; fi'), recovery_case.index("until placed"))
        self.assertIn("deadline=$((SECONDS + 300))", recovery_case)
        self.assertIn("sleep 5", recovery_case)

    def test_k8s_quota_only_adds_one_namespace_quota_and_a_routine_restart(self) -> None:
        # F50-R: 주입은 네임스페이스 ResourceQuota 하나를 만들고 transfer 를 일상 재배포하는 것뿐이다.
        # 이미지, 프로브, env, 자원 한도를 바꾸면 F17-H, F17-R, F42-R 의 지문(바뀐 파드 템플릿)이 섞이고,
        # 떠 있는 파드를 지우면 할당량이 아니라 삭제가 원인이 된다.
        plan = compiler.compile_plan("f50-r-banking-namespace-quota-blocks-transfer-rollout")
        argv, stdin = k8s_quota.build_invocation(plan, "run")
        self.assertEqual(argv[0], "/usr/bin/bash")
        self.assertEqual(argv[3:], ["run", "rca-testbed-banking", "compute-resources",
                                    "requests.memory", "4Gi", "testbed-transfer"])
        # 시나리오 id 는 kubectl 이쪽에 머문다(G6, 원칙 8). 상태 파일은 네임스페이스와 할당량 이름으로 짓는다.
        self.assertNotIn("F50-R", argv)
        script = stdin.decode()
        self.assertNotIn("F50-R", script)
        run_case = script.split("\n  run)")[1].split(";;")[0]
        self.assertIn('create quota "$quota" --hard="$resource=$hard"', run_case)
        self.assertIn('rollout restart deploy "$deploy"', run_case)
        # 할당량이 사용량을 센 뒤에 재배포해야 거절 사유가 'status unknown' 이 아니라 'exceeded quota' 다.
        self.assertLess(run_case.index("quota_counted"), run_case.index("rollout restart"))
        cleanup_case = script.split("\n  cleanup)")[1].split(";;")[0]
        self.assertIn('delete resourcequota "$quota"', cleanup_case)
        self.assertIn('healthy "$cleanup_wait"', cleanup_case)
        self.assertIn("\ncleanup_wait=420s\n", script)
        preflight = script.split("\ncheck() {")[1].split("\n}")[0]
        self.assertIn("! any_quota", preflight)
        self.assertIn("replace_first", preflight)
        self.assertIn("$u > $h", preflight)
        for forbidden in ("set image", "delete pod", "delete deploy", "scale", "patch deploy \"$deploy\"", "evict"):
            self.assertNotIn(forbidden, script)
        params = dict(k8s_quota.CONTRACTS["F50-R"])
        params["hard"] = "8Gi"
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            k8s_quota.validate("F50-R", params, {})
        with self.assertRaisesRegex(ExecutorError, "no verified resource quota contract"):
            k8s_quota.validate("F17-H", k8s_quota.CONTRACTS["F50-R"], {})

    def test_host_image_only_removes_node_images_and_restarts_one_deployment(self) -> None:
        # F52-R: 주입은 워커 노드 저장소에서 쓰고 있는 앱 이미지를 지우는 정리(이미지마다 sudo ctr images rm)와
        # transfer 일상 재배포뿐이다. 파드 템플릿(이미지 태그, 프로브, env, 자원)을 바꾸면 F17-H, F17-R, F42-R 의
        # 지문이 섞이고, 파드를 지우면 이미지가 아니라 삭제가 원인이 된다.
        plan = compiler.compile_plan("f52-r-banking-node-image-retention-removes-live-transfer-image")
        argv, stdin = host_image.build_invocation(plan, "run")
        self.assertEqual(argv[0], "/usr/bin/bash")
        self.assertEqual(argv[3:], [
            "run", "192.168.122.11", "tb-w2", "rca-testbed-banking",
            "core-banking-api:latest,core-banking-account:latest,core-banking-transfer:latest,core-banking-ledger:latest",
            "api-service,account-service,transfer-service,ledger-service",
            "testbed-transfer", "transfer-service",
        ])
        # 시나리오 id 는 러너 쪽에 머문다(G6, 원칙 8). 상태 파일은 노드와 네임스페이스 이름으로 짓는다.
        self.assertNotIn("F52-R", argv)
        script = stdin.decode()
        self.assertNotIn("F52-R", script)
        run_case = script.split("\n  run)")[1].split(";;")[0]
        self.assertIn("sudo -n ctr -n k8s.io images rm $refs", run_case)
        self.assertIn('rollout restart deploy "$deploy"', run_case)
        # 상태 파일을 먼저 쓰고, 모든 이미지가 노드에서 사라진 것을 확인한 뒤에 재배포한다.
        self.assertLess(run_case.index('"$state.tmp"'), run_case.index("images rm"))
        self.assertLess(run_case.index("images rm"), run_case.index("rollout restart"))
        cleanup_case = script.split("\n  cleanup)")[1].split(";;")[0]
        self.assertIn("restore_one", cleanup_case)
        self.assertIn('healthy "$cleanup_wait"', cleanup_case)
        self.assertIn("\ncleanup_wait=420s\n", script)
        restore = script.split("\nrestore_one() {")[1].split("\n}")[0]
        self.assertIn('docker save "$img" | node_sh sudo -n ctr -n k8s.io images import -', restore)
        # 지울 때의 이미지 ID 를 지우기 전에 적는다.
        self.assertLess(run_case.index('>>"$state.tmp"'), run_case.index("images rm"))
        preflight = script.split("\ncheck() {")[1].split("\n}")[0]
        for guard in ("never_pull", "replace_first", "on_node", "local_build", "same_image", "healthy 1s"):
            self.assertIn(guard, preflight)
        for forbidden in ("set image", "set env", "delete pod", "delete deploy", "scale deploy", "evict", "crictl rmi", "--prune"):
            self.assertNotIn(forbidden, script)
        params = dict(host_image.CONTRACTS["F52-R"])
        params["containers"] = ["transfer-service"]
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            host_image.validate("F52-R", params, {})
        params = dict(host_image.CONTRACTS["F52-R"])
        params["images"] = ["core-banking-transfer:latest"]
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            host_image.validate("F52-R", params, {})
        with self.assertRaisesRegex(ExecutorError, "no verified node image retention contract"):
            host_image.validate("F17-H", host_image.CONTRACTS["F52-R"], {})

    def _host_image_stub(self, tmp: Path, node: dict[str, str], docker: dict[str, str],
                         running: dict[str, str]) -> tuple[Path, dict[str, str]]:
        """Fake ssh/docker/kubectl around the real script: the node store is a file of
        "<ref> <id>" lines, crictl ps reports the given running containers' imageRefs."""
        bindir = tmp / "bin"
        bindir.mkdir()
        store = tmp / "store"
        store.write_text("".join(f"docker.io/library/{name} {iid}\n" for name, iid in node.items()))
        (tmp / "docker_ids").write_text("".join(f"{name} {iid}\n" for name, iid in docker.items()))
        (tmp / "running").write_text(json.dumps({"containers": [
            {"metadata": {"name": c}, "imageRef": r, "state": "CONTAINER_RUNNING",
             "labels": {"io.kubernetes.pod.namespace": "rca-testbed-banking"}} for c, r in running.items()]}))
        deploy = json.dumps({
            "metadata": {"generation": 1},
            "spec": {"replicas": 1, "strategy": {"type": "RollingUpdate", "rollingUpdate": {"maxSurge": 0, "maxUnavailable": 1}},
                     "template": {"spec": {"nodeSelector": {"kubernetes.io/hostname": "tb-w2"},
                                           "containers": [{"name": "transfer-service", "image": "core-banking-transfer:latest",
                                                           "imagePullPolicy": "Never"}]}}},
            "status": {"observedGeneration": 1, "updatedReplicas": 1, "availableReplicas": 1, "replicas": 1}})
        (tmp / "deploy.json").write_text(deploy)
        scripts = {
            "ssh": f"""#!/usr/bin/env bash
while [[ "$1" == -* ]]; do [[ "$1" == -i || "$1" == -o ]] && shift; shift; done
shift  # nkia@host
cmd="$*"
case "$cmd" in
  *"images ls -q"*) awk '{{print $1; print $2}}' {store} ;;
  *"images rm"*) for r in ${{cmd#*images rm }}; do grep -v -F -e "$r" {store} >{store}.n || true; mv {store}.n {store}; done ;;
  *"images import"*) name=$(cat); echo "docker.io/library/$name $(awk -v n="$name" '$1==n{{print $2}}' {tmp}/docker_ids)" >>{store} ;;
  *"crictl inspecti"*) id=$(awk -v r="${{cmd##* }}" '$1==r{{print $2}}' {store}); printf '{{"status":{{"id":"%s","repoDigests":[]}}}}' "$id" ;;
  *"crictl ps"*) cat {tmp}/running ;;
  *) exit 9 ;;
esac
""",
            "docker": f"""#!/usr/bin/env bash
case "$1" in
  image) awk -v n="${{@: -1}}" '$1==n{{print $2}}' {tmp}/docker_ids ;;
  save) printf '%s' "$2" ;;
esac
""",
            "kubectl": f"""#!/usr/bin/env bash
case "$*" in
  *"auth can-i"*) echo yes ;;
  *"get deploy"*) cat {tmp}/deploy.json ;;
  *"rollout restart"*) echo restart >>{tmp}/restarts ;;
esac
""",
        }
        for name, body in scripts.items():
            path = bindir / name
            path.write_text(body)
            path.chmod(0o755)
        env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}", SCENARIO_PROFILE_STATE_ROOT=str(tmp / "state"))
        return store, env

    def _host_image_run(self, action: str, env: dict[str, str]) -> subprocess.CompletedProcess:
        plan = compiler.compile_plan("f52-r-banking-node-image-retention-removes-live-transfer-image")
        argv, stdin = host_image.build_invocation(plan, action)
        return subprocess.run(argv, input=stdin, env=env, capture_output=True, timeout=60, check=False)

    def test_host_image_cleanup_restores_only_the_build_the_node_held(self) -> None:
        # F52-R: cleanup 은 run 이 적어 둔 이미지 ID 와 같은 빌드만 되돌린다. 그 사이 109 docker 의 :latest 가
        # 다시 빌드되었으면(평소 배포가 하는 일) 아무것도 넣지 않고 실패해야 한다. 새 빌드를 넣으면 앱 버전이 조용히 바뀐다.
        ids = {f"core-banking-{s}:latest": f"sha256:{c * 64}" for s, c in
               (("api", "a"), ("account", "b"), ("transfer", "c"), ("ledger", "d"))}
        running = {"api-service": ids["core-banking-api:latest"], "account-service": ids["core-banking-account:latest"],
                   "transfer-service": ids["core-banking-transfer:latest"], "ledger-service": ids["core-banking-ledger:latest"]}
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            store, env = self._host_image_stub(tmp, dict(ids), dict(ids), running)
            self.assertEqual(self._host_image_run("run", env).returncode, 0)
            state = (tmp / "state" / "tb-w2-rca-testbed-banking-images").read_text().split("\n")
            self.assertIn(f"core-banking-transfer:latest {ids['core-banking-transfer:latest']}", state)
            self.assertNotIn("core-banking-transfer", store.read_text())
            # 109 의 transfer :latest 가 다시 빌드됨
            (tmp / "docker_ids").write_text((tmp / "docker_ids").read_text().replace("c" * 64, "e" * 64))
            result = self._host_image_run("cleanup", env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"not loading a different build", result.stderr)
            self.assertNotIn("e" * 64, store.read_text())
            # 같은 빌드가 돌아오면 cleanup 이 넷을 되돌리고 상태 파일을 지운다.
            (tmp / "docker_ids").write_text((tmp / "docker_ids").read_text().replace("e" * 64, "c" * 64))
            self.assertEqual(self._host_image_run("cleanup", env).returncode, 0)
            for name, iid in ids.items():
                self.assertIn(f"docker.io/library/{name} {iid}", store.read_text())
            self.assertFalse((tmp / "state" / "tb-w2-rca-testbed-banking-images").exists())
            self.assertEqual(self._host_image_run("recovery", env).returncode, 0)

    def test_host_image_cleanup_without_state_uses_running_containers_or_fails(self) -> None:
        # 상태 파일이 없으면(러너 컨테이너가 다시 만들어짐) 기대 ID 는 노드에서 그 이미지로 아직 도는 컨테이너의
        # imageRef 다. 도는 컨테이너가 없는 이미지(재배포로 옛 파드가 내려간 transfer)는 넣지 않고 실패한다.
        ids = {f"core-banking-{s}:latest": f"sha256:{c * 64}" for s, c in
               (("api", "a"), ("account", "b"), ("transfer", "c"), ("ledger", "d"))}
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            running = {"api-service": ids["core-banking-api:latest"], "account-service": ids["core-banking-account:latest"],
                       "ledger-service": ids["core-banking-ledger:latest"]}
            store, env = self._host_image_stub(tmp, {}, dict(ids), running)
            result = self._host_image_run("cleanup", env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"no known image ID for core-banking-transfer:latest", result.stderr)
            self.assertNotIn("core-banking-transfer", store.read_text())
        # api 의 도는 컨테이너와 109 빌드가 다르면 그 이미지도 넣지 않는다.
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            node = {k: v for k, v in ids.items() if k != "core-banking-api:latest"}
            docker = dict(ids, **{"core-banking-api:latest": "sha256:" + "f" * 64})
            store, env = self._host_image_stub(tmp, node, docker, {"api-service": ids["core-banking-api:latest"]})
            result = self._host_image_run("cleanup", env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"not loading a different build", result.stderr)
            # recovery 는 이름만이 아니라 도는 컨테이너와 같은 ID 인지 본다.
            store.write_text(store.read_text() + f"docker.io/library/core-banking-api:latest {'f' * 64}\n")
            self.assertNotEqual(self._host_image_run("recovery", env).returncode, 0)

    def test_host_job_only_starts_one_backup_unit_and_removes_only_its_output(self) -> None:
        # F80-R: 주입은 노드에서 일상 백업 작업 하나(systemd 일시 유닛)를 띄우는 것뿐이다. 파드, 매니페스트, 이미지,
        # 설정을 건드리면 F25-H, F63-R 같은 다른 원인의 지문이 섞이고, 메모리를 직접 점유하면(F05-P memhog, F15-P
        # stress-ng) 계기의 흔적(백업 유닛 시작, zstd 와 tar)이 사라진다.
        plan = compiler.compile_plan("f80-r-banking-oradata-backup-zstd-exhausts-node-memory")
        argv, stdin = host_job.build_invocation(plan, "run")
        self.assertEqual(argv[0], "/usr/bin/bash")
        self.assertEqual(argv[3:], [
            "run", "192.168.122.11", "tb-w2", "rca-testbed-banking", "oracledata-testbed-oracle-0", "FREE",
            "FREE/FREEPDB1/users01.dbf", "2048", "oradata-backup", "Oracle datafile backup", "/var/backups/oradata",
            "12", "31", "10", "600", "20480", "1536", "3584", "768", "256",
            "testbed-nginx,testbed-api,testbed-account,testbed-transfer,testbed-ledger", "testbed-oracle",
        ])
        # 시나리오 id 는 러너 쪽에 머문다(G6, 원칙 8). 노드의 sudo 기록에 남는 것은 백업 명령뿐이다.
        self.assertNotIn("F80-R", argv)
        script = stdin.decode()
        self.assertNotIn("F80-R", script)
        run_case = script.split("\n  run)")[1].split(";;")[0]
        self.assertIn("sudo -n systemd-run", run_case)
        for flag in ('--unit="$unit"', "--collect", "--property=RuntimeMaxSec=", "--property=Nice=", "IOSchedulingClass=idle",
                     '--property=MemoryHigh="${high_mib}M"', '--property=MemoryMax="${max_mib}M"'):
            self.assertIn(flag, run_case)
        # 2026-10-17(F80-R-run-bad63a76): 상한 없는 작업이 노드를 헛돌게 해 NotReady, SSH 불통까지 갔다. 유닛의 메모리 상한은
        # 시작 때 여유에서 노드 몫을 뺀 값이라 노드가 살아 증거(노드 에이전트 수집)가 남는다.
        self.assertIn("high_mib=$(( avail_mib - reserve_mib )); max_mib=$(( high_mib + margin_mib ))", run_case)
        # 두 흐름을 나란히: 가장 큰 데이터 파일 하나, 나머지 디렉터리 tar 하나.
        self.assertIn("tar -cf - --exclude=%q %q | zstd -q -%d --long=%d -T1 -o %q & zstd -q -%d --long=%d -T1 -o %q %q; wait;", run_case)
        # 작업이 쓰는 곳은 preflight 가 없음을 확인한 출력 디렉터리 하나이고, cleanup 은 그 안의 백업 파일과
        # 디렉터리만 지운다.
        cleanup_case = script.split("\n  cleanup)")[1].split(";;")[0]
        self.assertIn('sudo -n systemctl stop "$unit.service"', cleanup_case)
        self.assertIn("-name '*.zst' -delete", cleanup_case)
        self.assertIn('sudo -n rmdir "$outdir"', cleanup_case)
        self.assertIn('healthy "$cleanup_wait"', cleanup_case)
        preflight = script.split("\ncheck() {")[1].split("\n}")[0]
        for guard in ("datadir", "largest_min_mib", "min_free_mib", "max_avail_mib", "min_avail_mib", "healthy 1s", "spec.nodeName"):
            self.assertIn(guard, preflight)
        for forbidden in ("rm -rf", "rm -r ", "drop_caches", "delete pod", "set image", "set env", "rollout restart",
                          "scale deploy", "drain", "cordon", "stress-ng", "python3", "fallocate"):
            self.assertNotIn(forbidden, script)
        for change in ({"level": 19}, {"long_window_log": 27}, {"output_dir": "/var/lib/oradata"},
                       {"runtime_seconds": 3600}, {"deployments": ["testbed-transfer"]}, {"max_available_mib": 8192},
                       {"memory_reserve_mib": 0}, {"memory_hard_margin_mib": 4096}):
            with self.assertRaisesRegex(ExecutorError, "exactly match"):
                host_job.validate("F80-R", {**host_job.CONTRACTS["F80-R"], **change}, {})
        with self.assertRaisesRegex(ExecutorError, "no verified host maintenance job contract"):
            host_job.validate("F15-P", host_job.CONTRACTS["F80-R"], {})
        # 상한의 모양 자체도 계약이다: 노드 몫이 preflight 최소 여유보다 작아야 MemoryHigh 가 양수이고, 단단한 여유분이
        # 노드 몫을 다 먹으면 안 된다.
        for change in ({"memory_reserve_mib": 1536}, {"memory_hard_margin_mib": 768}, {"memory_hard_margin_mib": 0}):
            bad = {**host_job.CONTRACTS["F80-R"], **change}
            with unittest.mock.patch.dict(host_job.CONTRACTS, {"F80-R": bad}):
                with self.assertRaisesRegex(ExecutorError, "memory bound"):
                    host_job.validate("F80-R", bad, {})

    def _host_job_stub(self, tmp: Path) -> dict[str, str]:
        """Fake ssh/kubectl around the real script. The node is two flag files (unit active,
        output directory present); every remote command is unquoted and logged one argument per line.
        The node's own undo (`sudo -n bash -s`) runs for real against the fake systemd of
        node_guard_fakes."""
        bindir = tmp / "bin"
        bindir.mkdir()
        node = tmp / "node"
        node.mkdir()
        log = tmp / "log"
        scripts = {
            "ssh": f"""#!/usr/bin/env bash
while [[ "$1" == -* ]]; do [[ "$1" == -i || "$1" == -o ]] && shift; shift; done
shift  # nkia@host
cmd="$*"
# The node not answering: {node}/down holds how many more connections time out (ssh exits 255).
if [[ -s {node}/down ]] && (( $(cat {node}/down) > 0 )); then
  echo $(( $(cat {node}/down) - 1 )) >{node}/down
  echo "Connection timed out during banner exchange" >&2; exit 255
fi
if [[ -e {node}/drop_is_active && "$cmd" == *"is-active"* ]]; then
  echo "Connection to 192.168.122.11 port 22 timed out" >&2; exit 255
fi
eval "set -- $cmd"
printf '%s\\n' "--- $1" "$@" >>{log}
case "$cmd" in
  "sudo -n bash -s") exec bash -s ;;
  true) : ;;
  *"systemctl is-active"*) [[ -e {node}/active ]] ;;
  "sh -c"*) echo /usr/bin/tar; echo /usr/bin/zstd; echo /usr/bin/systemd-run ;;
  "test "*) [[ ! -e {node}/outdir ]] ;;
  *"stat -c"*) echo 5369765888 ;;
  "df "*) echo 80000 ;;
  *"MemAvailable"*) cat {node}/memavail 2>/dev/null || echo 2700000 ;;
  *"systemd-run"*) touch {node}/active {node}/outdir ;;
  *"systemctl stop"*) rm -f {node}/active ;;
  *"find "*) : ;;
  *"rmdir"*) rm -f {node}/outdir ;;
  *) exit 9 ;;
esac
""",
            # Backoff waits are recorded, not slept.
            "sleep": f"""#!/usr/bin/env bash
echo "$1" >>{tmp}/sleeps
""",
            "kubectl": f"""#!/usr/bin/env bash
case "$*" in
  *"get pvc"*) printf 'pvc-x' ;;
  *"get pv pvc-x"*) echo '{{"spec":{{"local":{{"path":"/opt/local-path-provisioner/pvc-x_rca-testbed-banking_oracledata-testbed-oracle-0"}},"nodeAffinity":{{"required":{{"nodeSelectorTerms":[{{"matchExpressions":[{{"key":"kubernetes.io/hostname","operator":"In","values":["tb-w2"]}}]}}]}}}}}}}}' ;;
  *"get pod testbed-oracle-0"*) printf 'tb-w2' ;;
  *"get deploy"*) echo '{{"metadata":{{"generation":1}},"spec":{{"replicas":1}},"status":{{"observedGeneration":1,"updatedReplicas":1,"availableReplicas":1}}}}' ;;
  *"get sts"*) echo '{{"spec":{{"replicas":1}},"status":{{"readyReplicas":1}}}}' ;;
  *) exit 9 ;;
esac
""",
        }
        for name, body in scripts.items():
            path = bindir / name
            path.write_text(body)
            path.chmod(0o755)
        return dict(os.environ, **node_guard_fakes.install(tmp), PATH=f"{bindir}:{os.environ['PATH']}")

    @staticmethod
    def _host_job_calls(tmp: Path) -> list[list[str]]:
        calls: list[list[str]] = []
        for line in (tmp / "log").read_text().split("\n"):
            if line.startswith("--- "):
                calls.append([])
            elif line and calls:
                calls[-1].append(line)
        return calls

    def _host_job_run(self, action: str, env: dict[str, str]) -> subprocess.CompletedProcess:
        plan = compiler.compile_plan("f80-r-banking-oradata-backup-zstd-exhausts-node-memory")
        argv, stdin = host_job.build_invocation(plan, action)
        return subprocess.run(argv, input=stdin, env=env, capture_output=True, timeout=60, check=False)

    def test_host_job_runs_the_backup_as_one_unit_and_cleanup_undoes_exactly_it(self) -> None:
        # F80-R: run 이 띄우는 것은 백업 유닛 하나이고 그 명령은 실제 Oracle 볼륨 디렉터리를 tar 로 묶어 zstd 장거리
        # 모드로 두 흐름 나란히 압축한다. 이미 유닛이 돌거나 출력 디렉터리가 있으면 preflight 와 run 은 아무것도 하지
        # 않고 실패한다.
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = self._host_job_stub(tmp)
            # 노드 여유가 작업(약 4.6 GiB)보다 1 GiB 이상 작을 때만, 이미 압박 중이 아닐 때만 주입한다.
            for kib in ("3800000", "1400000"):
                (tmp / "node" / "memavail").write_text(kib + "\n")
                self.assertNotEqual(self._host_job_run("preflight", env).returncode, 0)
                self.assertNotEqual(self._host_job_run("run", env).returncode, 0)
            self.assertFalse((tmp / "node" / "active").exists())
            (tmp / "node" / "memavail").write_text("2764800\n")
            self.assertEqual(self._host_job_run("preflight", env).returncode, 0)
            result = self._host_job_run("run", env)
            self.assertEqual(result.returncode, 0, result.stderr)
            started = [c for c in self._host_job_calls(tmp) if c[:3] == ["sudo", "-n", "systemd-run"]]
            self.assertEqual(len(started), 1)
            started = started[0]
            self.assertEqual(started[3], "--unit=oradata-backup")
            self.assertIn("--description=Oracle datafile backup", started)
            self.assertIn("--property=RuntimeMaxSec=600", started)
            # 여유 2,700 MiB 에서 노드 몫 768 을 남긴 1,932 MiB 가 MemoryHigh, 그 256 위가 MemoryMax 다.
            self.assertIn("--property=MemoryHigh=1932M", started)
            self.assertIn("--property=MemoryMax=2188M", started)
            inner = started[started.index("-c") + 1]
            self.assertRegex(inner, r"^mkdir -p /var/backups/oradata && cd /opt/local-path-provisioner/"
                                    r"pvc-x_rca-testbed-banking_oracledata-testbed-oracle-0 && \{ "
                                    r"tar -cf - --exclude=FREE/FREEPDB1/users01\.dbf FREE \| "
                                    r"zstd -q -12 --long=31 -T1 -o /var/backups/oradata/oradata-[0-9]{8}\.tar\.zst & "
                                    r"zstd -q -12 --long=31 -T1 -o /var/backups/oradata/users01-[0-9]{8}\.dbf\.zst "
                                    r"FREE/FREEPDB1/users01\.dbf; wait; \}$")
            # 두 번째 run 과 preflight 는 돌고 있는 유닛 앞에서 멈춘다.
            self.assertNotEqual(self._host_job_run("preflight", env).returncode, 0)
            self.assertNotEqual(self._host_job_run("run", env).returncode, 0)
            self.assertEqual(len([c for c in self._host_job_calls(tmp) if c[:3] == ["sudo", "-n", "systemd-run"]]), 1)
            # 회복 전에는 recovery 가 실패하고, cleanup 뒤에는 유닛도 출력도 없다.
            self.assertNotEqual(self._host_job_run("recovery", env).returncode, 0)
            self.assertEqual(self._host_job_run("cleanup", env).returncode, 0)
            self.assertFalse((tmp / "node" / "active").exists())
            self.assertFalse((tmp / "node" / "outdir").exists())
            calls = self._host_job_calls(tmp)
            self.assertIn(["sudo", "-n", "find", "/var/backups/oradata", "-maxdepth", "1", "-type", "f",
                           "-name", "*.zst", "-delete"], calls)
            self.assertIn(["sudo", "-n", "rmdir", "/var/backups/oradata"], calls)
            self.assertIn(["sudo", "-n", "systemctl", "stop", "oradata-backup.service"], calls)
            self.assertEqual(self._host_job_run("recovery", env).returncode, 0)
            # 노드 메모리가 돌아오지 않았으면 회복이 아니다.
            (tmp / "node" / "memavail").write_text("500000\n")
            self.assertNotEqual(self._host_job_run("recovery", env).returncode, 0)

    def test_host_job_cleanup_waits_for_an_unreachable_node_and_never_reads_ssh_loss_as_idle(self) -> None:
        # 2026-10-17 F80-R-run-bad63a76: abort 직후 cleanup 이 아직 메모리에 눌린 노드에 닿지 못했다(SSH banner 시간 초과).
        # 첫 실패에서 멈추지 말고 정해진 백오프로 기다린다. 또 SSH 실패(255)를 "유닛 없음, 출력 없음"으로 읽으면 안 된다.
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = self._host_job_stub(tmp)
            node = tmp / "node"
            (node / "memavail").write_text("2764800\n")
            self.assertEqual(self._host_job_run("run", env).returncode, 0)
            # 노드가 세 번 응답하지 않다가 돌아온다: cleanup 은 기다렸다가 유닛을 멈추고 출력을 지운다.
            (node / "down").write_text("3\n")
            result = self._host_job_run("cleanup", env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((node / "active").exists())
            self.assertFalse((node / "outdir").exists())
            self.assertEqual((tmp / "sleeps").read_text().split()[:3], ["5", "10", "15"])
            self.assertIn(["sudo", "-n", "systemctl", "stop", "oradata-backup.service"], self._host_job_calls(tmp))
            # 노드가 끝내 돌아오지 않으면 백오프(합계 230초)를 다 쓴 뒤 실패하고, 노드에는 아무 명령도 보내지 않는다.
            self.assertEqual(self._host_job_run("run", env).returncode, 0)
            (tmp / "sleeps").unlink()
            before = len(self._host_job_calls(tmp))
            (node / "down").write_text("1000\n")
            result = self._host_job_run("cleanup", env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"unreachable over ssh", result.stderr)
            self.assertIn(b"banner exchange", result.stderr)
            self.assertEqual(sum(int(x) for x in (tmp / "sleeps").read_text().split()), 230)
            self.assertEqual(len(self._host_job_calls(tmp)), before)
            self.assertTrue((node / "active").exists())
            # 연결이 된 뒤에도 질의 하나가 SSH 에서 끊기면 그것을 "유닛이 멈춤"으로 읽지 않고 실패한다.
            (node / "down").write_text("0\n")
            (node / "drop_is_active").touch()
            for action in ("cleanup", "recovery"):
                result = self._host_job_run(action, env)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"ssh to 192.168.122.11 failed during: systemctl is-active", result.stderr)
            self.assertNotIn(["sudo", "-n", "rmdir", "/var/backups/oradata"], self._host_job_calls(tmp)[before:])
            self.assertTrue((node / "outdir").exists())

    # U8 node self-recovery (executor_common guard). 2026-10-17 F80-R-run-bad63a76: cleanup could not
    # reach tb-w2 in NotReady and the runner stopped DIRTY with the job's output on the node. Every
    # executor that changes a node now arms, before the change, a timer on the node that undoes it by
    # itself; cleanup postpones it when it reaches the node and cancels it when done.

    def test_host_job_arms_the_node_undo_before_the_job_and_cleanup_cancels_it(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = self._host_job_stub(tmp)
            (tmp / "node" / "memavail").write_text("2764800\n")
            result = self._host_job_run("run", env)
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = self._host_job_calls(tmp)
            guard = calls.index(["sudo", "-n", "bash", "-s"])
            job = next(i for i, c in enumerate(calls) if c[:3] == ["sudo", "-n", "systemd-run"])
            self.assertLess(guard, job, "the undo is armed before the job starts")
            # F80-R max_injection_duration 20m + 600s margin: never before the runner itself ends the run.
            self.assertEqual(node_guard_fakes.armed_seconds(env, "oradata-backup"), [1800])
            self.assertEqual(node_guard_fakes.journal_words(env, "oradata-backup"), [])
            undo = node_guard_fakes.fixed_names((tmp / "state" / "oradata-backup.undo").read_text(), tmp)
            self.assertEqual(undo.splitlines()[-2:], node_guard_fakes.undo_tail("oradata-backup"))
            outputs = re.findall(r"/var/backups/oradata/(?:oradata-[0-9]{8}\.tar|users01-[0-9]{8}\.dbf)\.zst", undo)
            self.assertEqual(len(outputs), 2)
            self.assertIn("systemctl stop oradata-backup.service 2>/dev/null || true", undo)
            self.assertIn("rmdir /var/backups/oradata 2>/dev/null || [[ ! -e /var/backups/oradata ]]", undo)
            for forbidden in ("rm -rf", "rm -r ", "find ", "F80"):
                self.assertNotIn(forbidden, undo)
            # The outputs survive a reboot, so the next boot removes exactly them (files before the directory).
            boot = Path(node_guard_fakes.unit_record(env, "oradata-backup")[2]).read_text().splitlines()
            self.assertEqual(boot[:3], [f"r! {outputs[0]}", f"r! {outputs[1]}", "r! /var/backups/oradata"])
            # Nothing on the node's sudo line names the scenario or the guard's arguments.
            self.assertNotIn(b"F80", (tmp / "log").read_bytes())
            result = self._host_job_run("cleanup", env)
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = self._host_job_calls(tmp)[len(calls):]
            guards = [i for i, c in enumerate(calls) if c == ["sudo", "-n", "bash", "-s"]]
            stop = calls.index(["sudo", "-n", "systemctl", "stop", "oradata-backup.service"])
            rmdir = calls.index(["sudo", "-n", "rmdir", "/var/backups/oradata"])
            self.assertEqual(len(guards), 2)
            self.assertLess(guards[0], stop, "postponed before cleanup touches the job")
            self.assertGreater(guards[1], rmdir, "cancelled only after the job and its output are gone")
            # On time, the postponement restarts nothing (no extra journal lines); disarm cancels.
            self.assertEqual(node_guard_fakes.armed_seconds(env, "oradata-backup"), [1800])
            self.assertEqual(node_guard_fakes.timers(env), [])
            self.assertEqual(sorted(x.name for x in (tmp / "state").iterdir()), [])
            self.assertEqual(list((tmp / "tmpfiles.d").iterdir()), [])
            self.assertNotIn(b"by itself", result.stderr)

    def _host_job_node_fakes(self, tmp: Path) -> dict[str, str]:
        """What the node's own undo meets when it runs as root on tb-w2: systemctl stops the job
        unit (the stub's 'active' flag), and the output directory is the stub's 'outdir' flag."""
        node = tmp / "node"
        fakebin = tmp / "undo-bin"
        fakebin.mkdir()
        scripts = {
            "rm": f"""#!/usr/bin/env bash
flags=(); real=()
for a in "$@"; do case "$a" in -*) flags+=("$a");; /var/backups/oradata/*) echo "rm $a" >>{node}/undo-log;; *) real+=("$a");; esac; done
(( ${{#real[@]}} == 0 )) || exec /bin/rm "${{flags[@]}}" "${{real[@]}}"
""",
            "rmdir": f"""#!/usr/bin/env bash
if [[ "$1" == /var/backups/oradata ]]; then
  echo "rmdir $1" >>{node}/undo-log
  [[ -e {node}/outdir ]] || exit 1
  /bin/rm -f {node}/outdir
  exit 0
fi
exec /bin/rmdir "$@"
""",
            "stop-hook": f"""#!/usr/bin/env bash
if [[ "$1" == oradata-backup.service ]]; then /bin/rm -f {node}/active; fi
""",
        }
        for name, body in scripts.items():
            (fakebin / name).write_text(body)
            (fakebin / name).chmod(0o755)
        guard_bin = Path(node_guard_fakes.install(tmp)["OPSJOB_SYSTEMCTL"]).parent
        return {"PATH": f"{guard_bin}:{fakebin}:{os.environ['PATH']}", "FAKE_STOP_HOOK": str(fakebin / "stop-hook")}

    def test_host_job_node_undoes_the_backup_by_itself_when_cleanup_never_reaches_it(self) -> None:
        # The sandbox's /var/backups/oradata stands for the node's; the real host must not have one.
        self.assertFalse(Path("/var/backups/oradata").exists())
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = self._host_job_stub(tmp)
            node = tmp / "node"
            (node / "memavail").write_text("2764800\n")
            self.assertEqual(self._host_job_run("run", env).returncode, 0)
            # The runner loses the node (F80-R-run-bad63a76): cleanup fails after its backoff and
            # never reaches the node, so the timer is neither postponed nor cancelled.
            (node / "down").write_text("1000\n")
            self.assertNotEqual(self._host_job_run("cleanup", env).returncode, 0)
            self.assertEqual(node_guard_fakes.armed_seconds(env, "oradata-backup"), [1800])
            self.assertEqual(len(node_guard_fakes.timers(env)), 1)
            self.assertTrue((node / "active").exists())
            undo = tmp / "state" / "oradata-backup.undo"
            spare = tmp / "undo-copy"
            spare.write_bytes(undo.read_bytes())
            # The deadline passes: PID 1 runs the undo; the job stops and its outputs and directory go.
            extra = self._host_job_node_fakes(tmp)
            fired = node_guard_fakes.fire(env, "oradata-backup", extra_env=extra)
            self.assertEqual(fired.returncode, 0, fired.stderr)
            self.assertFalse((node / "active").exists())
            self.assertFalse((node / "outdir").exists())
            log = (node / "undo-log").read_text().splitlines()
            self.assertEqual([line.split()[0] for line in log], ["rm", "rm", "rmdir"])
            self.assertEqual(sorted(x.name for x in (tmp / "state").iterdir()), ["oradata-backup.expired"])
            self.assertEqual(list((tmp / "tmpfiles.d").iterdir()), [])
            # Idempotent: run twice more, it changes nothing and does not fail.
            for _ in range(2):
                again = subprocess.run(["/bin/bash", str(spare)], env={**os.environ, **env, **extra},
                                       capture_output=True, timeout=60)
                self.assertEqual(again.returncode, 0, again.stderr)
                self.assertFalse((node / "active").exists())
                self.assertFalse((node / "outdir").exists())
            # The node answers again: cleanup finds nothing left, says when the node undid it, and the
            # node counts as recovered.
            (node / "down").write_text("0\n")
            late = self._host_job_run("cleanup", env)
            self.assertEqual(late.returncode, 0, late.stderr)
            self.assertIn(b"the node undid the change by itself at ", late.stderr)
            self.assertNotIn(["sudo", "-n", "systemctl", "stop", "oradata-backup.service"],
                             self._host_job_calls(tmp)[-12:])
            self.assertEqual(self._host_job_run("recovery", env).returncode, 0)
            self.assertEqual(sorted(x.name for x in (tmp / "state").iterdir()), [])

    def _host_firewall_stub(self, tmp: Path) -> dict[str, str]:
        """tb-ops side of host.firewall with the node in a file: kubectl answers with the F44-R
        placement, ssh runs the remote command here, and iptables keeps its rules as JSON."""
        bindir = tmp / "bin"
        bindir.mkdir()
        scripts = {
            "ssh": f"""#!/usr/bin/env bash
while [[ "$1" == -* ]]; do [[ "$1" == -i || "$1" == -o ]] && shift; shift; done
shift
cmd="$*"
printf '%s\\n' "$cmd" >>{tmp}/ssh-log
eval "set -- $cmd"
if [[ "$1" == sudo ]]; then shift; [[ "$1" == -n ]] && shift; fi
exec "$@"
""",
            "sysctl": "#!/usr/bin/env bash\necho 1\n",
            "iptables": f"""#!/usr/bin/env python3
import json, os, sys
path = "{tmp}/iptables.json"
st = json.load(open(path)) if os.path.exists(path) else {{"chains": [], "rules": []}}
a = sys.argv[1:]
def save():
    json.dump(st, open(path, "w"))
def show(chain, spec):
    return " ".join(["-A", chain] + [('"' + x + '"') if " " in x else x for x in spec])
op = a[0]
if op == "-S":
    if len(a) > 1 and a[1] not in st["chains"]:
        sys.exit(1)
    if len(a) == 1:
        print("-P FORWARD ACCEPT")
    for c in st["chains"]:
        if len(a) == 1 or c == a[1]:
            print("-N " + c)
    for c, spec in st["rules"]:
        if len(a) == 1 or c == a[1]:
            print(show(c, spec))
elif op == "-N":
    if a[1] in st["chains"]:
        sys.exit(1)
    st["chains"].append(a[1]); save()
elif op == "-A":
    st["rules"].append([a[1], a[2:]]); save()
elif op == "-I":
    st["rules"].insert(0, [a[1], a[3:]]); save()
elif op == "-C":
    sys.exit(0 if [a[1], a[2:]] in st["rules"] else 1)
elif op == "-D":
    if [a[1], a[2:]] not in st["rules"]:
        sys.exit(1)
    st["rules"].remove([a[1], a[2:]]); save()
elif op == "-F":
    if a[1] not in st["chains"]:
        sys.exit(1)
    st["rules"] = [r for r in st["rules"] if r[0] != a[1]]; save()
elif op == "-X":
    referenced = any(r[1][-2:] == ["-j", a[1]] for r in st["rules"])
    if a[1] not in st["chains"] or referenced or any(r[0] == a[1] for r in st["rules"]):
        sys.exit(1)
    st["chains"].remove(a[1]); save()
else:
    sys.exit(9)
""",
            "kubectl": """#!/usr/bin/env python3
import json, sys
a = sys.argv[1:]
ns = a[a.index("-n") + 1]
pods = {
    ("rca-testbed-food", "testbed-restaurant"): ("tb-w3", "10.244.2.10"),
    ("rca-testbed-food", "testbed-order"): ("tb-w3", "10.244.2.20"),
}
if "pods" in a:
    app = a[a.index("-l") + 1].split("=", 1)[1]
    node, ip = pods[(ns, app)]
    print(json.dumps({"items": [{"metadata": {}, "spec": {"nodeName": node},
                                 "status": {"podIP": ip, "conditions": [{"type": "Ready", "status": "True"}]}}]}))
elif "svc" in a:
    print(json.dumps({"spec": {"ports": [{"targetPort": 8081}]}}))
else:
    sys.exit(9)
""",
        }
        for name, body in scripts.items():
            (bindir / name).write_text(body)
            (bindir / name).chmod(0o755)
        guard = node_guard_fakes.install(tmp)
        return dict(os.environ, **guard, SCENARIO_PROFILE_STATE_ROOT=str(tmp / "runner-state"),
                    PATH=f"{bindir}:{os.environ['PATH']}")

    def _host_firewall_run(self, action: str, env: dict[str, str]) -> subprocess.CompletedProcess:
        plan = compiler.compile_plan("f44-r-food-node-firewall-allowlist-omits-order")
        argv, stdin = host_firewall.build_invocation(plan, action)
        return subprocess.run(argv, input=stdin, env=env, capture_output=True, timeout=120, check=False)

    @staticmethod
    def _iptables(tmp: Path) -> dict:
        return json.loads((tmp / "iptables.json").read_text())

    def test_host_firewall_arms_the_node_undo_before_the_rule_and_cleanup_cancels_it(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = self._host_firewall_stub(tmp)
            result = self._host_firewall_run("run", env)
            self.assertEqual(result.returncode, 0, result.stderr)
            remote = (tmp / "ssh-log").read_text().splitlines()
            self.assertLess(remote.index("sudo -n bash -s"),
                            next(i for i, c in enumerate(remote) if c.startswith("sudo -n iptables -N")))
            self.assertEqual(self._iptables(tmp)["chains"], ["RESTAURANT-API-IN"])
            # F44-R max_injection_duration 25m + 600s margin.
            self.assertEqual(node_guard_fakes.armed_seconds(env, "restaurant-api-in"), [2100])
            self.assertEqual(node_guard_fakes.journal_words(env, "restaurant-api-in"), [])
            # iptables rules end with a reboot; the next boot only removes the guard's own files.
            rule = Path(node_guard_fakes.unit_record(env, "restaurant-api-in")[2])
            self.assertEqual(rule.read_text().splitlines(), [f"r! {tmp / 'state' / 'restaurant-api-in.undo'}",
                                                              f"r! {tmp / 'state' / 'restaurant-api-in.unit'}",
                                                              f"r! {rule}"])
            mark = len(remote)
            result = self._host_firewall_run("cleanup", env)
            self.assertEqual(result.returncode, 0, result.stderr)
            remote = (tmp / "ssh-log").read_text().splitlines()[mark:]
            guards = [i for i, c in enumerate(remote) if c == "sudo -n bash -s"]
            deletes = [i for i, c in enumerate(remote) if c.startswith("sudo -n iptables -D") or c.startswith("sudo -n iptables -X")]
            self.assertEqual(len(guards), 2)
            self.assertLess(guards[0], deletes[0])
            self.assertGreater(guards[1], deletes[-1])
            self.assertEqual(self._iptables(tmp), {"chains": [], "rules": []})
            self.assertEqual(node_guard_fakes.armed_seconds(env, "restaurant-api-in"), [2100])
            self.assertEqual(node_guard_fakes.timers(env), [])
            self.assertEqual(sorted(x.name for x in (tmp / "state").iterdir()), [])
            self.assertEqual(self._host_firewall_run("recovery", env).returncode, 0)

    def test_host_firewall_node_removes_the_rule_by_itself_when_cleanup_never_comes(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = self._host_firewall_stub(tmp)
            self.assertEqual(self._host_firewall_run("run", env).returncode, 0)
            before = self._iptables(tmp)
            self.assertEqual(len(before["rules"]), 7)
            undo = tmp / "state" / "restaurant-api-in.undo"
            spare = tmp / "undo-copy"
            spare.write_bytes(undo.read_bytes())
            # The undo removes exactly the jump and the chain the run added, as root on the node.
            body = node_guard_fakes.fixed_names(undo.read_text(), tmp)
            self.assertEqual(body.splitlines()[-2:], node_guard_fakes.undo_tail("restaurant-api-in"))
            self.assertIn("while iptables -C FORWARD -d 10.244.2.0/24 -p tcp --dport 8081", body)
            self.assertIn("iptables -F RESTAURANT-API-IN; iptables -X RESTAURANT-API-IN", body)
            for forbidden in ("-P FORWARD", "INPUT", "OUTPUT", "-F FORWARD", "conntrack -F", "F44"):
                self.assertNotIn(forbidden, body)
            # Another FORWARD rule on the node is not the run's and stays.
            st = self._iptables(tmp)
            st["rules"].append(["FORWARD", ["-d", "10.244.9.0/24", "-j", "ACCEPT"]])
            (tmp / "iptables.json").write_text(json.dumps(st))
            fired = node_guard_fakes.fire(env, "restaurant-api-in")
            self.assertEqual(fired.returncode, 0, fired.stderr)
            self.assertEqual(self._iptables(tmp), {"chains": [], "rules": [["FORWARD", ["-d", "10.244.9.0/24", "-j", "ACCEPT"]]]})
            self.assertEqual(sorted(x.name for x in (tmp / "state").iterdir()), ["restaurant-api-in.expired"])
            for _ in range(2):
                again = subprocess.run(["/bin/bash", str(spare)], env=env, capture_output=True, timeout=60)
                self.assertEqual(again.returncode, 0, again.stderr)
                self.assertEqual(self._iptables(tmp)["chains"], [])
                self.assertEqual(len(self._iptables(tmp)["rules"]), 1)
            late = self._host_firewall_run("cleanup", env)
            self.assertEqual(late.returncode, 0, late.stderr)
            self.assertIn(b"the node undid the change by itself at ", late.stderr)
            self.assertEqual(sorted(x.name for x in (tmp / "state").iterdir()), [])
            self.assertEqual(self._host_firewall_run("recovery", env).returncode, 0)

    def test_k8s_scale_only_lowers_one_deployment_replica_count_and_restores_it(self) -> None:
        # F51-R: 주입은 Deployment 하나의 replicas 를 1 에서 0 으로 줄이는 운영 명령뿐이다.
        # 이미지, 프로브, env, 자원을 바꾸면 F41-R, F39-R 의 지문(바뀐 파드 템플릿)이 섞이고,
        # 파드나 Deployment 를 지우면 용량 제거가 아니라 삭제가 원인이 된다.
        plan = compiler.compile_plan("f51-r-banking-account-scaled-to-zero-by-operator-command")
        argv, stdin = k8s_scale.build_invocation(plan, "run")
        self.assertEqual(argv[0], "/usr/bin/bash")
        self.assertEqual(argv[3:], ["run", "rca-testbed-banking", "testbed-account", "1", "0"])
        # 시나리오 id 는 kubectl 이쪽에 머문다(G6, 원칙 8). 상태 파일은 네임스페이스와 Deployment 이름으로 짓는다.
        self.assertNotIn("F51-R", argv)
        script = stdin.decode()
        self.assertNotIn("F51-R", script)
        run_case = script.split("\n  run)")[1].split(";;")[0]
        self.assertIn('scale deploy "$deploy" --replicas="$to"', run_case)
        # 되돌릴 값을 먼저 적고 나서 줄인다.
        self.assertLess(run_case.index('replicas >"$state.tmp"'), run_case.index("scale deploy"))
        cleanup_case = script.split("\n  cleanup)")[1].split(";;")[0]
        self.assertIn('--replicas="$original"', cleanup_case)
        self.assertIn('healthy "$cleanup_wait"', cleanup_case)
        self.assertIn("\ncleanup_wait=420s\n", script)
        preflight = script.split("\ncheck() {")[1].split("\n}")[0]
        self.assertIn("no_autoscaler", preflight)
        self.assertIn('[[ "$(replicas)" == "$from" ]]', preflight)
        for forbidden in ("set image", "set env", "delete", "rollout restart", "patch deploy \"$deploy\"", "evict"):
            self.assertNotIn(forbidden, script)
        params = dict(k8s_scale.CONTRACTS["F51-R"])
        params["deployment"] = "testbed-transfer"
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            k8s_scale.validate("F51-R", params, {})
        with self.assertRaisesRegex(ExecutorError, "no verified deployment scale contract"):
            k8s_scale.validate("F50-R", k8s_scale.CONTRACTS["F51-R"], {})

    def test_k8s_job_only_creates_one_backfill_job_and_deletes_it(self) -> None:
        # F59-R: 주입은 네임스페이스에 일회성 Job 하나(알림 쪽 보관소 백필)를 만드는 것뿐이다. dispatch, order,
        # MySQL 의 이미지, 설정, 스키마, 인덱스를 바꾸면 F33-H(릴리스), F33-R(인덱스 제거)의 지문이 섞인다.
        plan = compiler.compile_plan("f59-r-food-notify-backfill-deep-pages-drain-dispatch-pool")
        argv, stdin = k8s_job.build_invocation(plan, "run")
        self.assertEqual(argv[0], "/usr/bin/bash")
        self.assertEqual(argv[3:10], ["run", "rca-testbed-food", "notify-delivery-backfill", "testbed-dispatch",
                                      "testbed-notify", "food-delivery-notify:latest", "tb-w3"])
        manifest = json.loads(argv[10])
        # 시나리오 id 는 Job, 레이블, 스크립트, 환경 어디에도 없다(G6, 원칙 8). 상태 파일은 네임스페이스와 Job 이름으로 짓는다.
        script = stdin.decode()
        for text in (" ".join(argv), script):
            self.assertNotIn("F59-R", text)
            self.assertNotIn("f59", text.lower())
        for word in ("scenario", "fault", "chaos", "inject", "rca-"):
            self.assertNotIn(word, json.dumps(manifest["metadata"]["labels"]).lower())
            self.assertNotIn(word, k8s_job.BACKFILL_SCRIPT.lower())
        self.assertEqual(manifest["kind"], "Job")
        self.assertEqual(manifest["metadata"]["labels"], {"app": "notify-delivery-backfill"})
        pod = manifest["spec"]["template"]["spec"]
        self.assertEqual(pod["restartPolicy"], "Never")
        self.assertEqual(pod["nodeSelector"], {"kubernetes.io/hostname": "tb-w3"})
        container = pod["containers"][0]
        self.assertEqual((container["image"], container["imagePullPolicy"]), ("food-delivery-notify:latest", "Never"))
        env = {item["name"]: item["value"] for item in container["env"]}
        self.assertEqual(env["DISPATCH_URL"], "http://testbed-dispatch:8082")
        self.assertEqual((env["WORKERS"], env["PAGES_PER_WORKER"], env["PAGE_SIZE"]), ("12", "290", "500"))
        # 작업은 목록 API 를 읽기만 한다(GET). 쓰는 요청이나 DB 직접 접속이 없다.
        self.assertIn("/api/deliveries?status=$DELIVERY_STATUS&page=$page&size=$PAGE_SIZE", k8s_job.BACKFILL_SCRIPT)
        for forbidden in ("-X", "--data", "mysql", "POST"):
            self.assertNotIn(forbidden, k8s_job.BACKFILL_SCRIPT)
        self.assertEqual(manifest["spec"]["activeDeadlineSeconds"], 1800)
        run_case = script.split("\n  run)")[1].split(";;")[0]
        # 지울 대상을 먼저 적고 나서 만든다.
        self.assertLess(run_case.index('>"$state.tmp"'), run_case.index("apply -f -"))
        cleanup_case = script.split("\n  cleanup)")[1].split(";;")[0]
        self.assertIn('delete job "$job"', cleanup_case)
        self.assertIn("until job_absent", cleanup_case)
        self.assertIn('available "$cleanup_wait"', cleanup_case)
        self.assertIn("\ncleanup_wait=420s\n", script)
        for forbidden in ("set image", "set env", "scale ", "patch ", "rollout restart", "delete deploy", "delete pod"):
            self.assertNotIn(forbidden, script)
        params = dict(k8s_job.CONTRACTS["F59-R"])
        params["workers"] = 40
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            k8s_job.validate("F59-R", params, {})
        with self.assertRaisesRegex(ExecutorError, "no verified batch job contract"):
            k8s_job.validate("F51-R", k8s_job.CONTRACTS["F59-R"], {})

    def test_k8s_job_statement_backfill_only_reads_history_and_leaves_the_food_contract(self) -> None:
        # F59-P: 같은 실행기로 banking 네임스페이스에 원장 쪽 명세서 백필 Job 하나를 만든다. transfer, account, api,
        # Oracle 의 이미지, 설정, 스키마, 인덱스를 바꾸면 F42-R(릴리스), F57-R(표 이전)의 지문이 섞인다.
        plan = compiler.compile_plan("f59-p-banking-ledger-statement-backfill-drains-transfer-pool")
        argv, stdin = k8s_job.build_invocation(plan, "run")
        self.assertEqual(argv[3:10], ["run", "rca-testbed-banking", "ledger-statement-backfill", "testbed-transfer",
                                      "testbed-ledger", "core-banking-ledger:latest", "tb-w2"])
        manifest = json.loads(argv[10])
        script = stdin.decode()
        for text in (" ".join(argv), script):
            self.assertNotIn("F59-P", text)
            self.assertNotIn("f59", text.lower())
        for word in ("scenario", "fault", "chaos", "inject", "rca-"):
            self.assertNotIn(word, json.dumps(manifest["metadata"]["labels"]).lower())
            self.assertNotIn(word, k8s_job.STATEMENT_SCRIPT.lower())
        self.assertEqual(manifest["metadata"]["labels"], {"app": "ledger-statement-backfill"})
        pod = manifest["spec"]["template"]["spec"]
        self.assertEqual(pod["nodeSelector"], {"kubernetes.io/hostname": "tb-w2"})
        container = pod["containers"][0]
        self.assertEqual(container["args"], [k8s_job.STATEMENT_SCRIPT])
        self.assertEqual((container["image"], container["imagePullPolicy"]), ("core-banking-ledger:latest", "Never"))
        env = {item["name"]: item["value"] for item in container["env"]}
        self.assertEqual(env, {"ACCOUNT_URL": "http://testbed-account:8081", "TRANSFER_URL": "http://testbed-transfer:8082",
                               "PAGE_SIZE": "500", "WORKERS": "48", "REQUEST_TIMEOUT": "60"})
        # 작업은 계좌 목록과 이체 내역을 읽기만 한다(GET). 이체를 만들거나 DB 에 바로 붙지 않는다.
        self.assertIn("$ACCOUNT_URL/api/accounts", k8s_job.STATEMENT_SCRIPT)
        self.assertIn("/api/transfers?fromAccount=$account&page=$page&size=$PAGE_SIZE", k8s_job.STATEMENT_SCRIPT)
        # 계좌를 워커에 나누지 않고 계좌마다 쪽을 나눈다: 이체가 몰린 몇 계좌에서도 워커 전부가 바빠야
        # 동시 호출이 transfer 풀(15)을 늘 넘는다(1차 평가: 계좌를 나누면 몇 분 뒤 동시 8 로 줄었다).
        self.assertIn('page="$1"', k8s_job.STATEMENT_SCRIPT)
        self.assertIn("page=$((page + WORKERS))", k8s_job.STATEMENT_SCRIPT)
        self.assertIn('for account in "${accounts[@]}"', k8s_job.STATEMENT_SCRIPT)
        for forbidden in ("-X", "--data", "sqlplus", "POST"):
            self.assertNotIn(forbidden, k8s_job.STATEMENT_SCRIPT)
        # food 판의 Job 은 그대로 배달 목록 스크립트를 돈다.
        food = k8s_job.job_manifest(k8s_job.CONTRACTS["F59-R"])["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(food["args"], [k8s_job.BACKFILL_SCRIPT])
        params = dict(k8s_job.CONTRACTS["F59-P"])
        params["workers"] = 96
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            k8s_job.validate("F59-P", params, {})

    def test_k8s_job_payment_export_dumps_with_default_table_locks_and_leaves_the_backfills(self) -> None:
        # F69-R: 같은 실행기로 food 네임스페이스에 결제 감사 자료 내보내기 Job 하나를 만든다. payment, order, MySQL 의
        # 이미지, 설정, 스키마를 바꾸면 F49-P(릴리스), F53-H(열 추가 마이그레이션)의 지문이 섞인다. 잠금은 mysqldump 기본값
        # (--lock-tables)에서만 나와야 한다: 스크립트가 LOCK TABLES 를 직접 쓰거나 --single-transaction 을 쓰면 원본 고리가 아니다.
        plan = compiler.compile_plan("f69-r-food-payment-audit-export-locks-payment-tables")
        argv, stdin = k8s_job.build_invocation(plan, "run")
        self.assertEqual(argv[3:10], ["run", "rca-testbed-food", "payment-audit-export", "testbed-payment",
                                      "statefulset/testbed-mysql", "mysql:8.0", "tb-w3"])
        manifest = json.loads(argv[10])
        script = stdin.decode()
        for text in (" ".join(argv), script):
            self.assertNotIn("F69-R", text)
            self.assertNotIn("f69", text.lower())
        for word in ("scenario", "fault", "chaos", "inject", "rca-"):
            self.assertNotIn(word, json.dumps(manifest["metadata"]["labels"]).lower())
            self.assertNotIn(word, k8s_job.EXPORT_SCRIPT.lower())
        self.assertEqual(manifest["metadata"]["labels"], {"app": "payment-audit-export"})
        pod = manifest["spec"]["template"]["spec"]
        self.assertEqual(pod["restartPolicy"], "Never")
        self.assertEqual(pod["nodeSelector"], {"kubernetes.io/hostname": "tb-w3"})
        container = pod["containers"][0]
        self.assertEqual(container["args"], [k8s_job.EXPORT_SCRIPT])
        self.assertEqual((container["image"], container["imagePullPolicy"]), ("mysql:8.0", "Never"))
        self.assertEqual(container["resources"]["limits"], {"cpu": "150m", "memory": "256Mi"})
        # 계정은 food 서비스들이 쓰는 Secret 에서 받는다. 매니페스트와 인자에 비밀번호가 없다.
        env = {item["name"]: item for item in container["env"]}
        self.assertEqual(env["EXPORT_TABLES"]["value"], "payments settlement_summary")
        self.assertEqual(env["MYSQL_PWD"]["valueFrom"]["secretKeyRef"], {"name": "mysql-secret", "key": "MYSQL_PASSWORD"})
        self.assertEqual(env["DB_USER"]["valueFrom"]["secretKeyRef"], {"name": "mysql-secret", "key": "MYSQL_USER"})
        self.assertTrue(all("value" not in item or "PASS" not in item["name"] for item in container["env"]))
        self.assertIn('mysqldump --host="$DB_HOST" --user="$DB_USER" --no-tablespaces "$DB_NAME" $EXPORT_TABLES | xz -6 -T1',
                      k8s_job.EXPORT_SCRIPT)
        for forbidden in ("--single-transaction", "LOCK TABLES", "--lock-all-tables", "FLUSH", "INSERT", "DELETE", "UPDATE",
                          "ALTER", "DROP", "sleep"):
            self.assertNotIn(forbidden, k8s_job.EXPORT_SCRIPT)
        # 이미지 주인이 StatefulSet 이면 kind/name 으로 찾는다. Deployment 이름만 적은 백필 계약은 그대로 deploy/ 로 찾는다.
        self.assertIn('[[ "$ref" == */* ]] || ref="deploy/$ref"', script)
        cleanup_case = script.split("\n  cleanup)")[1].split(";;")[0]
        self.assertIn('delete job "$job"', cleanup_case)
        self.assertIn('available "$cleanup_wait"', cleanup_case)
        self.assertIn("\ncleanup_wait=420s\n", script)
        # 백필 계약은 그대로 API 스크립트를 돈다.
        food = k8s_job.job_manifest(k8s_job.CONTRACTS["F59-R"])["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(food["args"], [k8s_job.BACKFILL_SCRIPT])
        self.assertEqual(food["resources"]["limits"], {"cpu": "500m", "memory": "256Mi"})
        params = dict(k8s_job.CONTRACTS["F69-R"])
        params["tables"] = "payments orders"
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            k8s_job.validate("F69-R", params, {})

    def test_k8s_dns_flips_only_the_pod_dns_policy_and_restores_it(self) -> None:
        # F37-R: 주입은 파드 템플릿의 dnsPolicy 한 칸만 바꾼다. dnsConfig 로 가짜 네임서버를
        # 넣거나 Service, CoreDNS 를 건드리면 "배포된 resolver 설정이 내부 이름을 모른다"는
        # 지문이 아니라 다른 장애(F31 폐기 후보의 Service 삭제, 공용 DNS 장애)가 된다.
        plan = compiler.compile_plan("f37-r-banking-api-dns-policy-node-resolver")
        argv, stdin = k8s_dns.build_invocation(plan, "run")
        self.assertEqual(argv[0], "/usr/bin/bash")
        self.assertEqual(argv[3:], ["run", "rca-testbed-banking", "testbed-api", "ClusterFirst", "Default"])
        # 시나리오 id 는 kubectl 이쪽에 머문다(G6, 원칙 8). 상태 파일도 Deployment 로 이름 짓는다.
        self.assertNotIn("F37-R", argv)
        script = stdin.decode()
        self.assertNotIn("F37-R", script)
        self.assertIn('"/spec/template/spec/dnsPolicy"', script)
        run_case = script.split("\n  run)")[1].split(";;")[0]
        self.assertIn('patch "$fault"', run_case)
        cleanup_case = script.split("\n  cleanup)")[1].split(";;")[0]
        self.assertIn('patch "$original"', cleanup_case)
        self.assertIn('healthy "$cleanup_wait"', cleanup_case)
        self.assertIn("\ncleanup_wait=420s\n", script)
        for forbidden in ("dnsConfig\"", "nameservers", "delete", "coredns", "configmap"):
            self.assertNotIn(forbidden, script)
        params = dict(k8s_dns.CONTRACTS["F37-R"])
        params["deployment"] = "testbed-account"
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            k8s_dns.validate("F37-R", params, {})
        with self.assertRaisesRegex(ExecutorError, "no verified DNS policy contract"):
            k8s_dns.validate("F35-R", k8s_dns.CONTRACTS["F37-R"], {})

    def test_service_calls_resolve_names_not_ip_literals(self) -> None:
        # C3 (spec-scenario-design §9.3 G15): 이름 해석을 거치지 않는 호출에는 DNS 장애를
        # 걸 수 없다. commerce payment 의 PG 기본값이 109 호스트 IP 리터럴로 남아 있었다.
        # 앱의 base-url 기본값과 configmap 의 *_URL 값 모두 이름이어야 한다. OTel 수집 주소는
        # 클러스터 밖 tb-ops 라 대상이 아니다(앱 호출 경로가 아님).
        repo = ROOT.parents[1]
        ip_url = re.compile(r"https?://\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?")
        checked = 0
        for domain in ("commerce", "core-banking", "food-delivery"):
            for yml in sorted((repo / domain).glob("*-service/src/main/resources/application*.yml")):
                for line in yml.read_text(encoding="utf-8").splitlines():
                    if "base-url" in line or "_URL:" in line:
                        checked += 1
                        self.assertIsNone(ip_url.search(line), f"{yml.relative_to(repo)}: {line.strip()}")
            configmap = (repo / domain / "k8s" / "02-configmaps.yaml").read_text(encoding="utf-8")
            for line in configmap.splitlines():
                if re.match(r"\s+[A-Z_]+_URL:", line):
                    checked += 1
                    self.assertIsNone(ip_url.search(line), f"{domain} configmap: {line.strip()}")
        self.assertGreater(checked, 20, "sweep found almost nothing to check")
        payment = (repo / "commerce/payment-service/src/main/resources/application.yml").read_text(encoding="utf-8")
        self.assertIn("${PG_API_URL:http://testbed-external-pg-mock:9090}", payment)

    def test_db_instance_readonly_flips_only_the_global_flag_and_restores_it(self) -> None:
        # F38-R: 주입은 MySQL 전역 변수 read_only 한 칸만 켠다. 계정, 세션, 테이블을 건드리거나
        # SET PERSIST 로 남기면 "운영 세션이 인스턴스를 읽기 전용으로 바꿔 모든 쓰기가 거절된다"는
        # 지문이 아니라 다른 장애(F35-R 계정 잠금, F14-P 테이블 하나)가 되거나 재시작 뒤에도 남는다.
        plan = compiler.compile_plan("f38-r-food-mysql-global-read-only")
        argv, stdin = db_instance_readonly.build_invocation(plan, "run")
        self.assertEqual(argv[0], "/usr/bin/bash")
        self.assertEqual(argv[3:], ["run", "rca-testbed-food", "testbed-mysql-0", "fooddelivery"])
        # 시나리오 id 는 kubectl 이쪽에 머문다(G6, 원칙 8).
        self.assertNotIn("F38-R", argv)
        script = own_body(stdin.decode())
        self.assertNotIn("F38-R", script)
        run_case = script.split("\n  run)")[1].split(";;")[0]
        self.assertIn("expect 00", run_case)
        self.assertIn("flip ON", run_case)
        self.assertIn("expect 10", run_case)
        cleanup_case = script.split("\n  cleanup)")[1].split(";;")[0]
        self.assertIn("flip OFF", cleanup_case)
        self.assertIn("expect 00", cleanup_case)
        preflight_case = script.split("\n  preflight)")[1].split(";;")[0]
        self.assertIn('"$(bypass)" == 0', preflight_case)
        for forbidden in ("persist", "super_read_only=", "kill ", "alter user", "grant ", "revoke ", "drop "):
            self.assertNotIn(forbidden, script.lower())
        params = dict(db_instance_readonly.CONTRACTS["F38-R"])
        params["app_account"] = "lucida_mon"
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            db_instance_readonly.validate("F38-R", params, {})
        with self.assertRaisesRegex(ExecutorError, "no verified read-only instance contract"):
            db_instance_readonly.validate("F36-R", db_instance_readonly.CONTRACTS["F38-R"], {})

    def test_db_config_row_inserts_one_row_restarts_its_reader_and_takes_it_back(self) -> None:
        # F40-R: 주입은 pricing_schema.promotions 의 행 하나(할인율 100.00)와 그 행을 읽는 pricing 재시작뿐이다.
        # 스키마, 다른 행, pricing 의 이미지와 env 를 건드리면 "검증 없이 들어간 정책 데이터를 소비 경로가 그대로
        # 쓴다"는 지문이 아니라 다른 장애(F36-R 꼴 스키마 변경, F08-P 꼴 설정 배포)가 된다.
        plan = compiler.compile_plan("f40-r-commerce-pricing-promotion-full-discount")
        argv, stdin = db_config_row.build_invocation(plan, "run")
        self.assertEqual(argv[0], "/usr/bin/bash")
        self.assertEqual(argv[3:], [
            "run", "rca-testbed-commerce", "testbed-postgres-0", "pricing_schema.promotions", "4",
            "가을 정기 세일", "전 품목 10% 할인", "100.00", "testbed-pricing",
        ])
        # 시나리오 id 는 kubectl 이쪽에 머문다(G6, 원칙 8).
        self.assertNotIn("F40-R", argv)
        script = own_body(stdin.decode())
        self.assertNotIn("F40-R", script)
        run_case = script.split("\n  run)")[1].split(";;")[0]
        self.assertIn("check; insert;", run_case)
        self.assertIn('[[ "$(row_count)" == 1 ]]', run_case)
        self.assertIn("restart", run_case)
        # run 은 롤아웃을 기다리지 않는다(조정 잠금 동안 러너 임대가 끊기지 않게, k8s.env 와 같은 이유).
        self.assertNotIn('healthy "$cleanup_wait"', run_case)
        cleanup_case = script.split("\n  cleanup)")[1].split(";;")[0]
        self.assertIn("remove", cleanup_case)
        self.assertIn("restart", cleanup_case)
        self.assertIn('healthy "$cleanup_wait"', cleanup_case)
        self.assertIn("\ncleanup_wait=420s\n", script)
        self.assertIn('DELETE FROM $table WHERE id = $row_id;', script)
        # 확인 조회는 행 id 만 묻는다. Top SQL 에 남아도 할인율이나 활성 여부(정답 필드)를 가리키지 않게.
        for line in script.splitlines():
            if "SELECT" in line:
                self.assertNotIn("discount_percent", line)
                self.assertNotIn("active", line)
        for forbidden in ("drop ", "truncate", "alter ", "update ", "set image", "set env", '"${k[@]}" patch'):
            self.assertNotIn(forbidden, script.lower())
        params = dict(db_config_row.CONTRACTS["F40-R"])
        params["discount_percent"] = "10.00"
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            db_config_row.validate("F40-R", params, {})
        with self.assertRaisesRegex(ExecutorError, "no verified configuration row contract"):
            db_config_row.validate("F38-R", db_config_row.CONTRACTS["F40-R"], {})

    def test_db_row_delete_archives_and_deletes_two_listed_rows_and_puts_them_back(self) -> None:
        # F56-R: 주입은 BANKING.ACCOUNTS 의 계약된 두 행(commerce 정산 계좌)을 보관 표에 옮기고 지우는 것뿐이다.
        # 표를 지우거나(F35-H), 잠그거나(F01-P), 다른 행이나 스키마를 바꾸면 "정리 작업이 살아 있는 대상을 잘못
        # 지웠다"는 지문이 아니라 다른 장애가 된다. 되돌리기는 보관한 행을 그대로 되넣는 것이고 값을 지어내지 않는다.
        plan = compiler.compile_plan("f56-r-banking-partner-settlement-accounts-deleted-by-purge-with-wrong-ids")
        argv, stdin = db_row_delete.build_invocation(plan, "run")
        self.assertEqual(argv[:3], ["/usr/bin/bash", "-s", "--"])
        self.assertEqual(argv[3:], [
            "run", "rca-testbed-banking", "testbed-oracle-0", "BANKING", "ACCOUNTS", "ID",
            "ACCOUNTS_PURGE_ARCHIVE", "commerce-merchant,commerce-settlement",
        ])
        # 시나리오 id 는 kubectl 이쪽에 머문다(G6, 원칙 8). 보관 표 이름에도 없다.
        self.assertNotIn("F56-R", " ".join(argv))
        script = stdin.decode()
        self.assertNotIn("F56-R", script)
        self.assertNotIn("f56", script.lower())
        run_case = script.split("\n  run)")[1].split(";;")[0]
        # 보관이 지우기보다 먼저이고, 잠금, 보관, 지우기, 커밋이 한 트랜잭션이다.
        self.assertLess(run_case.index("create table $schema.$archive"), run_case.index("delete from"))
        self.assertIn("for update;\ninsert into $schema.$archive", run_case)
        self.assertIn("delete from $schema.$table where $keycol in ($inlist);\ncommit;", run_case)
        self.assertIn('[[ "$(live_rows)" == 0 ]]', run_case)
        self.assertIn('[[ "$(archived_rows)" == "$want" ]]', run_case)
        cleanup_case = script.split("\n  cleanup)")[1].split(";;")[0]
        self.assertIn("insert into $schema.$table select a.* from $schema.$archive a", cleanup_case)
        self.assertIn("not exists", cleanup_case)
        self.assertIn("drop table $schema.$archive purge;", cleanup_case)
        self.assertIn('[[ "$(live_rows)" == "$want" ]]', cleanup_case)
        preflight_case = script.split("\n  preflight)")[1].split(";;")[0]
        self.assertIn("check", preflight_case)
        self.assertIn('[[ "$(archive_exists)" == 0 ]]', script.split("check() {")[1].split("}")[0])
        for forbidden in ("truncate", "drop table $schema.$table", "alter ", "update ", "lock table", "grant ", "revoke "):
            self.assertNotIn(forbidden, script.lower().replace("alter session set container", ""))
        params = dict(db_row_delete.CONTRACTS["F56-R"])
        params["keys"] = ["commerce-merchant", "commerce-settlement", "ACC-1001"]
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            db_row_delete.validate("F56-R", params, {})
        with self.assertRaisesRegex(ExecutorError, "no verified row deletion contract"):
            db_row_delete.validate("F35-H", db_row_delete.CONTRACTS["F56-R"], {})

    def test_db_row_update_backs_up_one_window_reopens_exactly_those_rows_and_writes_them_back(self) -> None:
        # F51-P: 주입은 fooddelivery.dispatches 에서 최근 4시간에 끝난 배차를 백업 표에 복사하고 그 행들만 배정 중으로
        # 되돌리는 것뿐이다. 표를 지우거나(F32-P), 잠그거나(F60-H), 배차 한도 설정을 바꾸면(F32-R) "정정 작업이 의도보다
        # 큰 집합에 적용됐다"는 지문이 아니라 다른 장애가 된다. 되돌리기는 백업한 상태와 배정 시각을 같은 id 에 되쓰는 것이다.
        plan = compiler.compile_plan("f51-p-food-redispatch-correction-reopens-finished-deliveries-fills-courier-pool")
        argv, stdin = db_row_update.build_invocation(plan, "run")
        self.assertEqual(argv[:3], ["/usr/bin/bash", "-s", "--"])
        self.assertEqual(argv[3:], [
            "run", "rca-testbed-food", "testbed-mysql-0", "fooddelivery", "dispatches",
            "dispatches_redispatch_backup", "DELIVERED", "ASSIGNED", "4", "2500", "2000",
        ])
        # 시나리오 id 는 kubectl 이쪽에 머문다(G6, 원칙 8). 백업 표 이름에도 없다.
        self.assertNotIn("F51-P", " ".join(argv))
        script = own_body(stdin.decode())
        self.assertNotIn("F51-P", script)
        self.assertNotIn("f51", script.lower())
        run_case = script.split("\n  run)")[1].split(";;")[0]
        # 백업이 바꾸기보다 먼저이고, 바꾸는 행은 정확히 백업한 행이다.
        self.assertLess(run_case.index("CREATE TABLE $db.$backup AS SELECT id, status, assigned_at"), run_case.index("UPDATE $db.$table d JOIN $db.$backup b"))
        self.assertIn("SET d.status = '$to', d.assigned_at = NOW() WHERE d.status = '$from';", run_case)
        self.assertIn('[[ "$(reopened_rows)" == "$saved" ]]', run_case)
        self.assertIn("(( $(busy_rows) >= capacity ))", run_case)
        cleanup_case = script.split("\n  cleanup)")[1].split(";;")[0]
        self.assertIn("SET d.status = b.status, d.assigned_at = b.assigned_at;", cleanup_case)
        self.assertIn('[[ "$(unrestored_rows)" == 0 ]]', cleanup_case)
        self.assertIn("DROP TABLE $db.$backup;", cleanup_case)
        self.assertIn("(( $(busy_rows) < capacity ))", cleanup_case)
        check = script.split("check() {")[1].split("\n}")[0]
        self.assertIn('[[ "$(backup_exists)" == 0 ]]', check)
        self.assertIn("(( $(window_rows) >= minimum ))", check)
        self.assertIn("(( $(busy_rows) < capacity ))", check)
        for forbidden in ("truncate", "drop table $db.$table", "alter ", "delete ", "lock table", "grant ", "set global", "rename "):
            self.assertNotIn(forbidden, script.lower())
        params = dict(db_row_update.CONTRACTS["F51-P"])
        for change in ({"window_hours": 24}, {"minimum_rows": 1000}, {"table": "orders"}, {"backup_table": "dispatches"}):
            with self.assertRaisesRegex(ExecutorError, "exactly match"):
                db_row_update.validate("F51-P", {**params, **change}, {})
        with self.assertRaisesRegex(ExecutorError, "no verified row update contract"):
            db_row_update.validate("F56-R", db_row_update.CONTRACTS["F51-P"], {})

    def test_k8s_image_rolls_one_container_to_an_absent_tag_and_restores_it(self) -> None:
        # F17-H: 주입은 컨테이너 image 한 칸을 노드에 없는 태그로 바꾸는 롤아웃뿐이다. 노드에서 이미지를
        # 지우거나(정리가 다시 적재에 기대게 된다) 전략, 프로브를 바꾸면 다른 장애가 된다. 피해의 전제인
        # maxSurge 0 과 "기준 이미지는 노드에 있고 장애 태그는 없다"는 preflight 가 살아 있는 객체에서 확인한다.
        plan = compiler.compile_plan("f17-h-banking-transfer-release-image-missing")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[0], "/usr/bin/bash")
        self.assertEqual(argv[3:], ["run", "rca-testbed-banking", "testbed-transfer", "transfer-service",
                                    "core-banking-transfer:latest", "core-banking-transfer:2.1.0"])
        # 시나리오 id 는 kubectl 이쪽에 머문다(G6, 원칙 8). 상태 파일도 Deployment 로 이름 짓는다.
        self.assertNotIn("F17-H", argv)
        script = stdin.decode()
        self.assertNotIn("F17-H", script)
        self.assertIn("set image deploy", script)
        self.assertIn("maxSurge", script)
        self.assertIn(".status.images", script)
        run_case = script.split("\n  run)")[1].split(";;")[0]
        self.assertIn('set_image "$fault"', run_case)
        cleanup_case = script.split("\n  cleanup)")[1].split(";;")[0]
        self.assertIn('set_image "$original"', cleanup_case)
        self.assertIn("healthy 420s", cleanup_case)
        self.assertIn("proxy/stats/summary", script)
        for forbidden in ("rmi", "images rm", "crictl", "delete", "strategy\":", "Probe"):
            self.assertNotIn(forbidden, script)
        params = dict(k8s_image.CONTRACTS["F17-H"])
        params["deployment"] = "testbed-account"
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            k8s_image.validate("F17-H", params, {})
        with self.assertRaisesRegex(ExecutorError, "no verified release image contract"):
            k8s_image.validate("F17-R", k8s_image.CONTRACTS["F17-H"], {})

    def test_k8s_image_foreign_mode_rolls_transfer_to_the_ledger_image_and_back(self) -> None:
        # F77-R: 이름이 겹친 매니페스트 적용이 바꾸는 것은 transfer 컨테이너 image 한 칸뿐이다. 그 이미지는 같은 노드의
        # testbed-ledger 가 쓰는 것이라 노드에 올리지도 지우지도 않는다(지우면 진짜 원장이 다음 재시작에 뜨지 못한다).
        # preflight 는 원장 이미지가 원장 Deployment 의 것이고 같은 노드에서 가용인지, maxSurge 0 인지 살아 있는 객체에서 본다.
        plan = compiler.compile_plan("f77-r-banking-transfer-deployment-overwritten-by-name-colliding-ledger-manifest")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-banking", "testbed-transfer", "transfer-service",
                                    "core-banking-transfer:latest", "core-banking-ledger:latest", "testbed-ledger"])
        self.assertNotIn("F77-R", argv)
        self.assertEqual(stdin, k8s_image.FOREIGN_SCRIPT)
        script = stdin.decode()
        self.assertNotIn("F77-R", script)
        self.assertIn("set image deploy", script)
        self.assertIn("maxSurge", script)
        self.assertIn("owner_ok", script)
        run_case = script.split("\n  run)")[1].split(";;")[0]
        self.assertIn('set_image "$fault"', run_case)
        cleanup_case = script.split("\n  cleanup)")[1].split(";;")[0]
        self.assertIn('set_image "$original"', cleanup_case)
        self.assertIn("healthy 420s", cleanup_case)
        recovery_case = script.split("\n  recovery)")[1].split(";;")[0]
        self.assertIn("owner_ok", recovery_case)
        for forbidden in ("rmi", "images rm", "crictl", "delete", "strategy\":", "Probe"):
            self.assertNotIn(forbidden, script)
        # 노드 적재는 run 에 없다(cleanup 의 재적재 안내 문구만 docker save 를 말한다).
        for forbidden in ("docker save", "images import", "node_sh"):
            self.assertNotIn(forbidden, run_case)
        # 원장 Deployment 의 매니페스트 이미지가 곧 장애 이미지다.
        ledger = (ROOT.parent.parent / "core-banking" / "k8s" / "23-ledger-service.yaml").read_text()
        self.assertIn("image: core-banking-ledger:latest", ledger)
        self.assertIn("port: 8083", ledger)
        transfer = (ROOT.parent.parent / "core-banking" / "k8s" / "22-transfer-service.yaml").read_text()
        self.assertIn("maxSurge: 0", transfer)
        self.assertIn("port: 8082", transfer)
        params = dict(k8s_image.CONTRACTS["F77-R"])
        k8s_image.validate("F77-R", params, {})
        for change in ({"fault_image": "core-banking-transfer:2.9.9"}, {"fault_owner": "testbed-account"},
                       {"mode": "release"}):
            with self.assertRaisesRegex(ExecutorError, "exactly match"):
                k8s_image.validate("F77-R", {**params, **change}, {})

    def test_k8s_image_release_mode_loads_the_release_only_for_the_fault(self) -> None:
        # F41-R: 결함 릴리스는 109 docker 에만 있다. 노드에는 주입 직전에 올리고(run), 매니페스트 이미지로
        # 되돌려 그 릴리스를 쓰는 파드가 없어진 뒤 노드에서 지운다(cleanup). 기존 F17-H 스크립트는 그대로다.
        plan = compiler.compile_plan("f41-r-banking-account-release-memory-leak")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-banking", "testbed-account", "account-service",
                                    "core-banking-account:latest", "core-banking-account:1.3.0"])
        self.assertNotIn("F41-R", argv)
        script = stdin.decode()
        self.assertNotIn("F41-R", script)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        self.assertNotEqual(k8s_image.RELEASE_SCRIPT, k8s_image.SCRIPT)
        preflight_case = script.split("\n  preflight)")[1].split(";;")[0]
        self.assertIn("check", preflight_case)
        check_fn = script.split("\ncheck() {")[1].split("\n}")[0]
        for needle in ('docker image inspect "$fault"', 'in_containerd "$baseline"', "disk_ok", 'release_absent "$id"'):
            self.assertIn(needle, check_fn)
        run_case = script.split("\n  run)")[1].split(";;")[0]
        self.assertIn("ctr -n k8s.io images import -", run_case)
        self.assertLess(run_case.index("images import"), run_case.index('set_image "$fault"'))
        cleanup_case = script.split("\n  cleanup)")[1].split(";;")[0]
        self.assertIn('set_image "$original"; healthy 420s; release_unused; unload "$id"; rm -f "$release_ref" "$state"', cleanup_case)
        # CRI 는 이미지마다 이름 참조 말고 "sha256:<이미지 ID>" 참조를 따로 둔다. 이름만 지우면 릴리스 내용이
        # 노드에 남으므로(tb-w2 에 이름 없는 ID 참조가 이미 있었다) run 이 ID 를 남기고 cleanup 이 둘 다 지운다.
        self.assertIn('release_id >"$release_ref.tmp"', run_case)
        self.assertIn("docker image inspect --format '{{.Id}}' \"$fault\"", script)
        refs_fn = script.split("\nrelease_refs() {")[1].split("\n}")[0]
        self.assertIn('-e "docker.io/library/$fault" ${1:+-e "$1"}', refs_fn)
        self.assertIn("|| return 1", refs_fn)
        unload_fn = script.split("\nunload() {")[1].split("\n}")[0]
        self.assertIn('for ref in $(release_refs "$id")', unload_fn)
        self.assertIn('images rm "$ref"', unload_fn)
        self.assertIn('release_absent "$id"', unload_fn)
        recovery_case = script.split("\n  recovery)")[1].split(";;")[0]
        self.assertIn('release_absent "$(release_id)"', recovery_case)
        self.assertIn('[[ ! -e "$release_ref" ]]', recovery_case)
        # 매니페스트 이미지, 전략, 프로브, 자원은 건드리지 않는다.
        for forbidden in ("docker rmi", "docker tag", "docker build", "strategy\":", "Probe", "set resources", "set env"):
            self.assertNotIn(forbidden, script)
        # 함수를 그대로 떼어 가짜 노드(ctr images ls/rm)에 돌려, 이름 참조와 ID 참조가 모두 지워지고
        # 기준 이미지와 다른 ID 참조는 남는지, 목록 조회가 실패하면 "없음"으로 읽지 않는지 본다.
        functions = "\n".join([
            "release_refs() {" + refs_fn + "\n}",
            next(line for line in script.splitlines() if line.startswith("release_absent()")),
            "unload() {" + unload_fn + "\n}",
        ])
        harness = (
            "set -euo pipefail\nfault=core-banking-account:1.3.0\n"
            "REFS=$'docker.io/library/core-banking-account:latest\\nsha256:base\\n"
            "docker.io/library/core-banking-account:1.3.0\\nsha256:release'\n"
            "node_sh() { [[ -n \"${DOWN:-}\" ]] && return 255\n"
            "  if [[ \"$*\" == *'images ls -q'* ]]; then printf '%s\\n' \"$REFS\"; "
            "else REFS=$(grep -vFx \"${@: -1}\" <<<\"$REFS\"); fi; }\n"
            + functions +
            "\nif DOWN=1 release_absent sha256:release; then echo listing-failure-read-as-absent; fi\n"
            "if release_absent sha256:release; then echo release-missed; fi\n"
            "unload sha256:release\nprintf '%s\\n' \"$REFS\"\n"
        )
        result = subprocess.run(["bash", "-c", harness], capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.split(),
                         ["docker.io/library/core-banking-account:latest", "sha256:base"])
        params = dict(k8s_image.CONTRACTS["F41-R"])
        params["fault_image"] = "core-banking-account:latest"
        with self.assertRaisesRegex(ExecutorError, "exactly match"):
            k8s_image.validate("F41-R", params, {})

    def test_k8s_image_release_mode_rolls_transfer_to_its_own_release_tag(self) -> None:
        # F42-R: 같은 release 스크립트로 transfer 를 2.2.0 으로 롤아웃한다. F17-H 의 2.1.0 은 노드에 없어야
        # 하는 태그라 겹치면 F17-H 가 깨진다. 릴리스 태그는 fault-images/f42-r/image.json 과 같아야 한다.
        plan = compiler.compile_plan("f42-r-banking-transfer-release-full-scan-limit-query")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-banking", "testbed-transfer", "transfer-service",
                                    "core-banking-transfer:latest", "core-banking-transfer:2.2.0"])
        self.assertNotIn("F42-R", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        self.assertNotEqual(k8s_image.CONTRACTS["F42-R"]["fault_image"], k8s_image.CONTRACTS["F17-H"]["fault_image"])
        image = json.loads((ROOT / "fault-images" / "f42-r" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F42-R"]["baseline_image"], k8s_image.CONTRACTS["F42-R"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f42-r" / "transfer-service.patch").read_text()
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F42", "f42", "fault", "bug", "chaos", "scenario"):
            self.assertNotIn(word, added)

    def test_k8s_image_release_mode_rolls_commerce_cart_on_its_own_node(self) -> None:
        # F43-R: 같은 release 스크립트를 commerce 네임스페이스(cart, tb-w1)에 쓴다. 노드는 스크립트가
        # Deployment 의 nodeSelector 에서 읽는다. 릴리스 태그는 fault-images/f43-r/image.json 과 같아야 하고,
        # 다른 시나리오의 릴리스 태그와 겹치지 않는다.
        plan = compiler.compile_plan("f43-r-commerce-cart-release-db-connection-leak")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-commerce", "testbed-cart", "cart-service",
                                    "commerce-cart:latest", "commerce-cart:1.2.0"])
        self.assertNotIn("F43-R", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F43-R"]
        self.assertNotIn(k8s_image.CONTRACTS["F43-R"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f43-r" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F43-R"]["baseline_image"], k8s_image.CONTRACTS["F43-R"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f43-r" / "cart-service.patch").read_text()
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F43", "f43", "fault", "bug", "chaos", "scenario"):
            self.assertNotIn(word, added)

    def test_k8s_image_release_mode_rolls_banking_api(self) -> None:
        # F47-R: 같은 release 스크립트로 banking api 를 1.4.0 으로 롤아웃한다(tb-w2, 노드는 스크립트가
        # Deployment 의 nodeSelector 에서 읽는다). 릴리스 태그는 fault-images/f47-r/image.json 과 같아야 하고,
        # 다른 시나리오의 릴리스 태그와 겹치지 않는다.
        plan = compiler.compile_plan("f47-r-banking-api-release-account-directory-request-flood")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-banking", "testbed-api", "api-service",
                                    "core-banking-api:latest", "core-banking-api:1.4.0"])
        self.assertNotIn("F47-R", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F47-R"]
        self.assertNotIn(k8s_image.CONTRACTS["F47-R"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f47-r" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F47-R"]["baseline_image"], k8s_image.CONTRACTS["F47-R"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f47-r" / "api-service.patch").read_text()
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F47", "f47", "fault", "bug", "chaos", "scenario"):
            self.assertNotIn(word, added)

    def test_k8s_image_release_mode_rolls_food_restaurant(self) -> None:
        # F49-R: 같은 release 스크립트로 food restaurant 를 1.4.0 으로 롤아웃한다(tb-w3, 노드는 스크립트가
        # Deployment 의 nodeSelector 에서 읽는다). 릴리스 태그는 fault-images/f49-r/image.json 과 같아야 하고,
        # 다른 시나리오의 릴리스 태그와 겹치지 않는다. 패치는 restaurant-service/src 안만 고친다.
        plan = compiler.compile_plan("f49-r-food-restaurant-release-detail-response-shape-breaks-order")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-food", "testbed-restaurant", "restaurant-service",
                                    "food-delivery-restaurant:latest", "food-delivery-restaurant:1.4.0"])
        self.assertNotIn("F49-R", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F49-R"]
        self.assertNotIn(k8s_image.CONTRACTS["F49-R"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f49-r" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F49-R"]["baseline_image"], k8s_image.CONTRACTS["F49-R"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f49-r" / "restaurant-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/food-delivery/restaurant-service/src/",
                                                     "b/food-delivery/restaurant-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F49", "f49", "fault", "bug", "chaos", "scenario"):
            self.assertNotIn(word, added)

    def test_k8s_image_release_mode_rolls_food_dispatch(self) -> None:
        # F33-H: 같은 release 스크립트로 food dispatch 를 1.6.0 으로 롤아웃한다(tb-w3, 노드는 스크립트가
        # Deployment 의 nodeSelector 에서 읽는다). 릴리스 태그는 fault-images/f33-h/image.json 과 같아야 하고,
        # 다른 시나리오의 릴리스 태그와 겹치지 않는다. 패치는 dispatch-service/src 안만 고친다.
        plan = compiler.compile_plan("f33-h-food-dispatch-release-list-total-count-saturates-mysql")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-food", "testbed-dispatch", "dispatch-service",
                                    "food-delivery-dispatch:latest", "food-delivery-dispatch:1.6.0"])
        self.assertNotIn("F33-H", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F33-H"]
        self.assertNotIn(k8s_image.CONTRACTS["F33-H"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f33-h" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F33-H"]["baseline_image"], k8s_image.CONTRACTS["F33-H"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f33-h" / "dispatch-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/food-delivery/dispatch-service/src/",
                                                     "b/food-delivery/dispatch-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F33", "f33", "fault", "bug", "chaos", "scenario"):
            self.assertNotIn(word, added)

    def test_k8s_image_release_mode_rolls_food_order(self) -> None:
        # F49-H: 같은 release 스크립트로 food order 를 2.3.0 으로 롤아웃한다(tb-w3, 노드는 스크립트가
        # Deployment 의 nodeSelector 에서 읽는다). 릴리스 태그는 fault-images/f49-h/image.json 과 같아야 하고,
        # 다른 시나리오의 릴리스 태그와 겹치지 않는다. 패치는 order-service/src 안만 고친다.
        plan = compiler.compile_plan("f49-h-food-order-release-date-format-breaks-dispatch-response")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-food", "testbed-order", "order-service",
                                    "food-delivery-order:latest", "food-delivery-order:2.3.0"])
        self.assertNotIn("F49-H", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F49-H"]
        self.assertNotIn(k8s_image.CONTRACTS["F49-H"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f49-h" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F49-H"]["baseline_image"], k8s_image.CONTRACTS["F49-H"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f49-h" / "order-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/food-delivery/order-service/src/",
                                                     "b/food-delivery/order-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F49", "f49", "fault", "bug", "chaos", "scenario"):
            self.assertNotIn(word, added)

    def test_k8s_image_release_mode_rolls_food_dispatch_second_release(self) -> None:
        # F43-P: 같은 release 스크립트로 food dispatch 를 1.7.0 으로 롤아웃한다(tb-w3, 노드는 스크립트가
        # Deployment 의 nodeSelector 에서 읽는다). F33-H 도 dispatch 릴리스(1.6.0)를 쓰므로 태그가 겹치지 않아야
        # 둘 다 "노드에 릴리스 없음" preflight 를 지킨다. 패치는 dispatch-service/src 안만 고친다.
        plan = compiler.compile_plan("f43-p-food-dispatch-release-connection-leak-rejects-orders")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-food", "testbed-dispatch", "dispatch-service",
                                    "food-delivery-dispatch:latest", "food-delivery-dispatch:1.7.0"])
        self.assertNotIn("F43-P", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F43-P"]
        self.assertNotIn(k8s_image.CONTRACTS["F43-P"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f43-p" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F43-P"]["baseline_image"], k8s_image.CONTRACTS["F43-P"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f43-p" / "dispatch-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/food-delivery/dispatch-service/src/",
                                                     "b/food-delivery/dispatch-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F43", "f43", "fault", "bug", "chaos", "scenario"):
            self.assertNotIn(word, added)

    def test_k8s_image_release_mode_rolls_banking_transfer_third_release(self) -> None:
        # F40-H: 같은 release 스크립트로 banking transfer 를 2.3.0 으로 롤아웃한다(tb-w2). transfer 의 다른 릴리스
        # F17-H(2.1.0, 노드에 없어야 하는 태그), F42-R(2.2.0)과 태그가 겹치지 않아야 셋 다 preflight 를 지킨다.
        # 패치는 transfer-service/src 안만 고친다.
        plan = compiler.compile_plan("f40-h-banking-transfer-release-whole-won-check-rejects-commerce-settlement")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-banking", "testbed-transfer", "transfer-service",
                                    "core-banking-transfer:latest", "core-banking-transfer:2.3.0"])
        self.assertNotIn("F40-H", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F40-H"]
        self.assertNotIn(k8s_image.CONTRACTS["F40-H"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f40-h" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F40-H"]["baseline_image"], k8s_image.CONTRACTS["F40-H"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f40-h" / "transfer-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/core-banking/transfer-service/src/",
                                                     "b/core-banking/transfer-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F40", "f40", "fault", "bug", "chaos", "scenario"):
            self.assertNotIn(word, added)

    def test_k8s_image_release_mode_rolls_food_restaurant_live_popular_ranking(self) -> None:
        # F42-P: 같은 release 스크립트로 food restaurant 를 1.5.0 으로 롤아웃한다(tb-w3). F49-R 도 restaurant 를 쓰지만
        # 태그가 1.4.0 이라 겹치지 않는다. 릴리스 태그는 fault-images/f42-p/image.json 과 같아야 하고, 패치는
        # restaurant-service/src 안만 고친다.
        plan = compiler.compile_plan("f42-p-food-restaurant-release-live-popular-menu-aggregation-saturates-mysql")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-food", "testbed-restaurant", "restaurant-service",
                                    "food-delivery-restaurant:latest", "food-delivery-restaurant:1.5.0"])
        self.assertNotIn("F42-P", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F42-P"]
        self.assertNotIn(k8s_image.CONTRACTS["F42-P"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f42-p" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F42-P"]["baseline_image"], k8s_image.CONTRACTS["F42-P"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f42-p" / "restaurant-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/food-delivery/restaurant-service/src/",
                                                     "b/food-delivery/restaurant-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F42", "f42", "fault", "bug", "chaos", "scenario"):
            self.assertNotIn(word, added)

    def test_k8s_image_release_mode_rolls_food_payment(self) -> None:
        # F49-P: 같은 release 스크립트로 food payment 를 1.3.0 으로 롤아웃한다(tb-w3). 릴리스 태그는
        # fault-images/f49-p/image.json 과 같아야 하고, 다른 시나리오의 릴리스 태그와 겹치지 않는다.
        # 패치는 payment-service/src 안만 고친다.
        plan = compiler.compile_plan("f49-p-food-payment-release-payment-key-breaks-order")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-food", "testbed-payment", "payment-service",
                                    "food-delivery-payment:latest", "food-delivery-payment:1.3.0"])
        self.assertNotIn("F49-P", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F49-P"]
        self.assertNotIn(k8s_image.CONTRACTS["F49-P"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f49-p" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F49-P"]["baseline_image"], k8s_image.CONTRACTS["F49-P"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f49-p" / "payment-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/food-delivery/payment-service/src/",
                                                     "b/food-delivery/payment-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F49", "f49", "fault", "bug", "chaos", "scenario"):
            self.assertNotIn(word, added)

    def test_k8s_image_release_mode_rolls_food_dispatch_third_release(self) -> None:
        # F55-R: 같은 release 스크립트로 food dispatch 를 1.8.0 으로 롤아웃한다(tb-w3). F33-H(1.6.0), F43-P(1.7.0)도
        # dispatch 릴리스를 쓰므로 태그가 겹치지 않아야 셋 다 "노드에 릴리스 없음" preflight 를 지킨다. 패치는
        # dispatch-service/src 안만 고친다.
        plan = compiler.compile_plan("f55-r-food-dispatch-release-client-rate-limit-rejects-orders")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-food", "testbed-dispatch", "dispatch-service",
                                    "food-delivery-dispatch:latest", "food-delivery-dispatch:1.8.0"])
        self.assertNotIn("F55-R", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F55-R"]
        self.assertNotIn(k8s_image.CONTRACTS["F55-R"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f55-r" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F55-R"]["baseline_image"], k8s_image.CONTRACTS["F55-R"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f55-r" / "dispatch-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/food-delivery/dispatch-service/src/",
                                                     "b/food-delivery/dispatch-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F55", "f55", "fault", "bug", "chaos", "scenario"):
            self.assertNotIn(word, added)

    def test_f55r_relies_on_order_dispatch_client_turning_4xx_into_5xx(self) -> None:
        # F55-R 은 dispatch 릴리스가 돌려주는 429 를 food order 의 DispatchClient 가 502, 503 으로 바꿔 order 서버 스팬
        # 오류와 오류율이 오르는 데 기댄다. 다른 클라이언트들은 4xx 를 그대로 전파하도록 고쳐졌는데(dc44dc6, 4d2df10)
        # DispatchClient 만 모든 RestClientException 을 ServiceException 으로 바꾼다. 이 매핑이 바뀌어 4xx 가 그대로
        # 전파되면 F55-R 은 429 단일 신호(막힌 restaurant 판과 같은 벽)가 되므로 시나리오를 다시 평가해야 한다.
        source = (ROOT.parent.parent / "food-delivery" / "order-service" / "src" / "main" / "java" / "com"
                  / "fooddelivery" / "order" / "client" / "DispatchClient.java").read_text()
        self.assertNotIn("ClientErrorException", source)
        self.assertNotIn("is4xxClientError", source)
        for method, status in (("checkCapacity", "BAD_GATEWAY"), ("dispatchCourier", "SERVICE_UNAVAILABLE")):
            body = source[source.index(f" {method}("):]
            body = body[:body.index("\n    }\n")]
            self.assertIn("catch (RestClientException ex)", body, method)
            self.assertIn(f"throw new ServiceException(HttpStatus.{status},", body, method)
        config = (ROOT.parent.parent / "food-delivery" / "order-service" / "src" / "main" / "resources"
                  / "application.yml").read_text()
        dispatch_blocks = re.findall(r"\n      dispatch:\n((?:        .*\n)+)", config)
        self.assertEqual(len(dispatch_blocks), 2)
        for block in dispatch_blocks:
            self.assertIn("ignore-exceptions:\n          - com.fooddelivery.common.exception.ClientErrorException", block)

    def test_k8s_image_release_mode_rolls_banking_account_second_release(self) -> None:
        # F51-H: 같은 release 스크립트로 banking account 를 1.4.0 으로 롤아웃한다(tb-w2). F41-R(1.3.0)도 account 릴리스를
        # 쓰므로 태그가 겹치지 않아야 둘 다 "노드에 릴리스 없음" preflight 를 지킨다. 패치는 account-service/src 안만 고친다.
        plan = compiler.compile_plan("f51-h-banking-account-release-connection-leak-drains-pool")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-banking", "testbed-account", "account-service",
                                    "core-banking-account:latest", "core-banking-account:1.4.0"])
        self.assertNotIn("F51-H", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F51-H"]
        self.assertNotIn(k8s_image.CONTRACTS["F51-H"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f51-h" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F51-H"]["baseline_image"], k8s_image.CONTRACTS["F51-H"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f51-h" / "account-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/core-banking/account-service/src/",
                                                     "b/core-banking/account-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F51", "f51", "fault", "bug", "chaos", "scenario", "leak"):
            self.assertNotIn(word, added)

    def test_f51h_relies_on_account_probes_and_pool_settings(self) -> None:
        # F51-H 는 새 릴리스가 빌린 연결을 돌려주지 않아 account 풀(10)이 굳으면 readiness(/actuator/health 의 DataSource
        # 확인)가 실패해 엔드포인트에서 빠지고, liveness(/actuator/health/liveness)는 DB 를 보지 않아 재시작으로 연결이
        # 풀리지 않는 데 기댄다. 프로브 경로나 풀 크기, 연결 대기 시간이 바뀌면 피해 모양(지속 대 재시작 반복)과
        # 성공 판정 시간이 달라지므로 시나리오를 다시 평가해야 한다.
        manifest = (ROOT.parent.parent / "core-banking" / "k8s" / "21-account-service.yaml").read_text()
        readiness = manifest[manifest.index("readinessProbe:"):manifest.index("livenessProbe:")]
        liveness = manifest[manifest.index("livenessProbe:"):manifest.index("resources:", manifest.index("livenessProbe:"))]
        self.assertIn("path: /actuator/health\n", readiness)
        self.assertIn("path: /actuator/health/liveness", liveness)
        config = (ROOT.parent.parent / "core-banking" / "account-service" / "src" / "main" / "resources"
                  / "application.yml").read_text()
        self.assertIn("maximum-pool-size: ${DB_POOL_MAX:10}", config)
        self.assertIn("connection-timeout: 3000", config)
        self.assertIn("probes:\n        enabled: true", config)

    def test_k8s_image_release_mode_rolls_food_order_policy_release(self) -> None:
        # F58-R: 같은 release 스크립트로 food order 를 2.5.0 으로 롤아웃한다(tb-w3). F49-H(2.3.0)도 order 릴리스를
        # 쓰므로 태그가 겹치지 않아야 둘 다 "노드에 릴리스 없음" preflight 를 지킨다. 패치는 order-service/src 안만 고친다.
        plan = compiler.compile_plan("f58-r-food-order-release-reads-unsynced-setting")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-food", "testbed-order", "order-service",
                                    "food-delivery-order:latest", "food-delivery-order:2.5.0"])
        self.assertNotIn("F58-R", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F58-R"]
        self.assertNotIn(k8s_image.CONTRACTS["F58-R"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f58-r" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F58-R"]["baseline_image"], k8s_image.CONTRACTS["F58-R"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f58-r" / "order-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/food-delivery/order-service/src/",
                                                     "b/food-delivery/order-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F58", "f58", "fault", "bug", "chaos", "scenario"):
            self.assertNotIn(word, added)
        self.assertIn('getRequiredProperty("order.policy.minimum-amount", BigDecimal.class)', added)

    def test_f58r_relies_on_policy_key_missing_from_production_config(self) -> None:
        # F58-R 은 릴리스가 읽는 정책값 order.policy.minimum-amount 가 릴리스의 개발 프로필 파일에만 있고 운영 쪽
        # (기본 application.yml, ConfigMap service-config, order 파드 env, 활성 프로필)에는 없다는 데 기댄다. 운영 설정에
        # 그 값이 생기거나 dev 프로필이 켜지면 주문이 실패하지 않으므로 시나리오를 다시 평가해야 한다.
        food = ROOT.parent.parent / "food-delivery"
        config = (food / "order-service" / "src" / "main" / "resources" / "application.yml").read_text()
        configmap = (food / "k8s" / "02-configmaps.yaml").read_text()
        deploy = (food / "k8s" / "20-order-deploy.yaml").read_text()
        for text in (config, configmap, deploy):
            self.assertNotIn("minimum-amount", text)
            self.assertNotIn("MINIMUM_AMOUNT", text)
            self.assertNotIn("SPRING_PROFILES_ACTIVE", text)
        self.assertIn("path: /actuator/health\n", deploy[deploy.index("readinessProbe:"):])
        patch = (ROOT / "fault-images" / "f58-r" / "order-service.patch").read_text()
        self.assertIn("+++ b/food-delivery/order-service/src/main/resources/application-dev.yml", patch)

    def test_k8s_image_release_mode_rolls_food_restaurant_policy_release(self) -> None:
        # F36-H: 같은 release 스크립트로 food restaurant 를 1.6.0 으로 롤아웃한다(tb-w3). F49-R(1.4.0), F42-P(1.5.0)도
        # restaurant 릴리스를 쓰므로 태그가 겹치지 않아야 셋 다 "노드에 릴리스 없음" preflight 를 지킨다. 패치는
        # restaurant-service/src 안만 고친다.
        plan = compiler.compile_plan("f36-h-food-restaurant-release-reads-unsynced-setting")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-food", "testbed-restaurant", "restaurant-service",
                                    "food-delivery-restaurant:latest", "food-delivery-restaurant:1.6.0"])
        self.assertNotIn("F36-H", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F36-H"]
        self.assertNotIn(k8s_image.CONTRACTS["F36-H"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f36-h" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F36-H"]["baseline_image"], k8s_image.CONTRACTS["F36-H"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f36-h" / "restaurant-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/food-delivery/restaurant-service/src/",
                                                     "b/food-delivery/restaurant-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F36", "f36", "fault", "bug", "chaos", "scenario"):
            self.assertNotIn(word, added)
        self.assertIn('getRequiredProperty("restaurant.policy.paused-regions")', added)

    def test_f36h_relies_on_policy_key_missing_from_production_config(self) -> None:
        # F36-H 는 릴리스가 가게 상세마다 읽는 정책값 restaurant.policy.paused-regions 가 릴리스의 개발 프로필 파일에만
        # 있고 운영 쪽(기본 application.yml, ConfigMap service-config, restaurant 파드 env, 활성 프로필)에는 없다는 데
        # 기댄다. 운영 설정에 그 값이 생기거나 dev 프로필이 켜지면 가게 상세가 실패하지 않으므로 시나리오를 다시 평가해야 한다.
        food = ROOT.parent.parent / "food-delivery"
        config = (food / "restaurant-service" / "src" / "main" / "resources" / "application.yml").read_text()
        configmap = (food / "k8s" / "02-configmaps.yaml").read_text()
        deploy = (food / "k8s" / "21-restaurant-deploy.yaml").read_text()
        for text in (config, configmap, deploy):
            self.assertNotIn("paused-regions", text)
            self.assertNotIn("PAUSED_REGIONS", text)
            self.assertNotIn("SPRING_PROFILES_ACTIVE", text)
        self.assertIn("path: /actuator/health\n", deploy[deploy.index("readinessProbe:"):])
        patch = (ROOT / "fault-images" / "f36-h" / "restaurant-service.patch").read_text()
        self.assertIn("+++ b/food-delivery/restaurant-service/src/main/resources/application-dev.yml", patch)

    def test_k8s_image_release_mode_rolls_banking_account_probe_cleanup_release(self) -> None:
        # F41-H: 같은 release 스크립트로 banking account 를 1.5.0 으로 롤아웃한다(tb-w2). F41-R(1.3.0), F51-H(1.4.0)도
        # account 릴리스를 쓰므로 태그가 겹치지 않아야 셋 다 "노드에 릴리스 없음" preflight 를 지킨다. 패치는
        # account-service/src 안만 고친다.
        plan = compiler.compile_plan("f41-h-banking-account-release-drops-liveness-endpoint")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-banking", "testbed-account", "account-service",
                                    "core-banking-account:latest", "core-banking-account:1.5.0"])
        self.assertNotIn("F41-H", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F41-H"]
        self.assertNotIn(k8s_image.CONTRACTS["F41-H"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f41-h" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F41-H"]["baseline_image"], k8s_image.CONTRACTS["F41-H"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f41-h" / "account-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/core-banking/account-service/src/",
                                                     "b/core-banking/account-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F41", "f41", "fault", "bug", "chaos", "scenario"):
            self.assertNotIn(word, added)
        self.assertIn("+        enabled: false", patch)
        self.assertIn("-        enabled: true", patch)

    def test_f41h_relies_on_liveness_probe_using_health_sub_path(self) -> None:
        # F41-H 는 매니페스트의 시작, 준비 프로브가 /actuator/health 이고 liveness 만 /actuator/health/liveness 를 쓴다는 데
        # 기댄다. 릴리스가 하위 그룹을 끄면 새 파드는 Ready 가 되어 옛 파드를 대체한 뒤 liveness 404 로만 죽는다. 프로브
        # 경로가 바뀌거나 운영 설정이 management.endpoint.health.probes.enabled 를 따로 켜면 시나리오를 다시 평가해야 한다.
        banking = ROOT.parent.parent / "core-banking"
        deploy = (banking / "k8s" / "21-account-service.yaml").read_text()
        self.assertIn("path: /actuator/health\n", deploy[deploy.index("startupProbe:"):deploy.index("readinessProbe:")])
        self.assertIn("path: /actuator/health\n", deploy[deploy.index("readinessProbe:"):deploy.index("livenessProbe:")])
        self.assertIn("path: /actuator/health/liveness\n", deploy[deploy.index("livenessProbe:"):])
        configmap = (banking / "k8s" / "02-configmaps.yaml").read_text()
        for text in (configmap, deploy):
            self.assertNotIn("PROBES_ENABLED", text)
            self.assertNotIn("probes.enabled", text)
        config = (banking / "account-service" / "src" / "main" / "resources" / "application.yml").read_text()
        self.assertIn("probes:\n        enabled: true", config)

    def test_k8s_image_release_mode_rolls_banking_account_transfer_receipt_release(self) -> None:
        # F39-H: 같은 release 스크립트로 banking account 를 1.6.0 으로 롤아웃한다(tb-w2). F41-R(1.3.0), F51-H(1.4.0),
        # F41-H(1.5.0)도 account 릴리스를 쓰므로 태그가 겹치지 않아야 넷 다 "노드에 릴리스 없음" preflight 를 지킨다.
        # 패치는 account-service/src 안만 고치고, 바꾸는 것은 이체 접수 응답의 status 모양뿐이다.
        plan = compiler.compile_plan("f39-h-banking-account-release-transfer-receipt-breaks-api")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-banking", "testbed-account", "account-service",
                                    "core-banking-account:latest", "core-banking-account:1.6.0"])
        self.assertNotIn("F39-H", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F39-H"]
        self.assertNotIn(k8s_image.CONTRACTS["F39-H"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f39-h" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F39-H"]["baseline_image"], k8s_image.CONTRACTS["F39-H"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f39-h" / "account-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/core-banking/account-service/src/",
                                                     "b/core-banking/account-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F39", "f39", "fault", "bug", "chaos", "scenario"):
            self.assertNotIn(word, added)
        self.assertIn("+    public ResponseEntity<TransferReceiptResponse> transfer(@RequestBody TransferRequest request) {", patch)
        self.assertIn("+    public record Status(String code, String label) {}", patch)

    def test_f39h_relies_on_api_reading_account_transfer_answer_as_shared_dto(self) -> None:
        # F39-H 는 POST /api/accounts/transfer 의 유일한 호출자가 api 이고, api 가 그 응답을 status 가 String 인 공용
        # TransferResponse 로 읽는다는 데 기댄다. 호출자가 응답을 문자열로 그대로 넘기거나(거래 내역 프록시처럼) DTO 가
        # 바뀌면 릴리스가 api 를 깨지 않으므로 시나리오를 다시 평가해야 한다.
        banking = ROOT.parent.parent / "core-banking"
        client = (banking / "api-service" / "src" / "main" / "java" / "com" / "corebanking" / "api" / "client"
                  / "AccountClient.java").read_text()
        self.assertIn('.uri("/api/accounts/transfer")', client)
        self.assertIn(".body(TransferResponse.class);", client)
        dto = (banking / "shop-common" / "src" / "main" / "java" / "com" / "corebanking" / "common" / "dto"
               / "TransferResponse.java").read_text()
        self.assertIn("String status", dto)
        controller = (banking / "account-service" / "src" / "main" / "java" / "com" / "corebanking" / "account"
                      / "controller" / "AccountController.java").read_text()
        self.assertIn("public ResponseEntity<TransferResponse> transfer(@RequestBody TransferRequest request)", controller)

    def test_k8s_image_release_mode_rolls_banking_api_thread_leak_release(self) -> None:
        # F63-R: 같은 release 스크립트로 banking api 를 1.5.0 으로 롤아웃한다(tb-w2). F47-R 도 api 릴리스(1.4.0)를 쓰므로
        # 태그가 겹치지 않아야 둘 다 "노드에 릴리스 없음" preflight 를 지킨다. 패치는 api-service/src 안만 고친다.
        plan = compiler.compile_plan("f63-r-banking-api-release-leaks-thread-per-request")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-banking", "testbed-api", "api-service",
                                    "core-banking-api:latest", "core-banking-api:1.5.0"])
        self.assertNotIn("F63-R", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F63-R"]
        self.assertNotIn(k8s_image.CONTRACTS["F63-R"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f63-r" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F63-R"]["baseline_image"], k8s_image.CONTRACTS["F63-R"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f63-r" / "api-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/core-banking/api-service/src/",
                                                     "b/core-banking/api-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F63", "f63", "fault", "bug", "chaos", "scenario", "leak"):
            self.assertNotIn(word, added)
        # 누수의 고리: 요청마다 고정 크기 풀(작업 스레드가 비데몬이고 풀을 붙잡아 회수되지 않음)을 만들고 닫지 않는다.
        # newSingleThreadExecutor 는 감싼 객체가 회수될 때 스스로 닫혀 누수가 되지 않는다(2026-10-11 로컬 실측).
        self.assertIn("Executors.newFixedThreadPool(1)", added)
        self.assertNotIn("newSingleThreadExecutor", added)
        self.assertNotIn("shutdown", added)
        self.assertIn('withinDeadline("transfer submit"', added)
        self.assertIn('withinDeadline("transfer list"', added)

    def test_f63r_relies_on_api_memory_limit_and_default_jvm_options(self) -> None:
        # F63-R 의 주기(약 8분에 한도 도달)는 매니페스트 api 의 메모리 한도 1Gi 와 JVM 옵션이 OTel 에이전트뿐이라는 데
        # 기댄다. 한도나 스레드 스택(-Xss)이 바뀌거나 nginx 가 /api/transfers 를 api 로 보내지 않으면 다시 평가해야 한다.
        banking = ROOT.parent.parent / "core-banking"
        deploy = (banking / "k8s" / "20-api-service.yaml").read_text()
        self.assertIn("memory: 1Gi", deploy[deploy.index("limits:"):])
        self.assertIn('value: "-javaagent:/opt/apm/opentelemetry-javaagent.jar"', deploy)
        self.assertNotIn("-Xss", deploy)
        configmap = (banking / "k8s" / "02-configmaps.yaml").read_text()
        self.assertIn("location /api/transfers {\n            proxy_pass http://api-service;", configmap)
        self.assertIn("location /api/accounts {\n            proxy_pass http://account-service;", configmap)


    def test_k8s_image_release_mode_rolls_banking_api_transfer_limit_release(self) -> None:
        # F37-H: 같은 release 스크립트로 banking api 를 1.6.0 으로 롤아웃한다(tb-w2). F47-R(1.4.0), F63-R(1.5.0)도 api
        # 릴리스를 쓰므로 태그가 겹치지 않아야 셋 다 "노드에 릴리스 없음" preflight 를 지킨다. 패치는 api-service/src 안만 고친다.
        plan = compiler.compile_plan("f37-h-banking-api-release-reads-unsynced-transfer-limit")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-banking", "testbed-api", "api-service",
                                    "core-banking-api:latest", "core-banking-api:1.6.0"])
        self.assertNotIn("F37-H", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F37-H"]
        self.assertNotIn(k8s_image.CONTRACTS["F37-H"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f37-h" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F37-H"]["baseline_image"], k8s_image.CONTRACTS["F37-H"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f37-h" / "api-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/core-banking/api-service/src/",
                                                     "b/core-banking/api-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F37", "f37", "fault", "bug", "chaos", "scenario"):
            self.assertNotIn(word, added)
        self.assertIn('getRequiredProperty("api.policy.single-transfer-limit", BigDecimal.class)', added)
        # 확인은 'Submitting transfer' 로그와 account 호출보다 앞에 있어 account 를 부르기 전에 실패한다.
        body = patch[patch.index("public TransferResponse submitTransfer"):]
        self.assertLess(body.index("getRequiredProperty"), body.index("accountClient.requestTransfer"))
        self.assertNotIn("listTransfers", added)

    def test_f37h_relies_on_policy_key_missing_from_production_config(self) -> None:
        # F37-H 는 릴리스가 이체마다 읽는 정책값 api.policy.single-transfer-limit 이 릴리스의 개발 프로필 파일에만 있고 운영
        # 쪽(기본 application.yml, ConfigMap service-config, api 파드 env, 활성 프로필)에는 없다는 데 기댄다. 운영 설정에 그
        # 값이 생기거나 dev 프로필이 켜지거나 api 예외 처리기가 IllegalStateException 을 다르게 다루면 다시 평가해야 한다.
        banking = ROOT.parent.parent / "core-banking"
        config = (banking / "api-service" / "src" / "main" / "resources" / "application.yml").read_text()
        configmap = (banking / "k8s" / "02-configmaps.yaml").read_text()
        deploy = (banking / "k8s" / "20-api-service.yaml").read_text()
        for text in (config, configmap, deploy):
            self.assertNotIn("single-transfer-limit", text)
            self.assertNotIn("SINGLE_TRANSFER_LIMIT", text)
            self.assertNotIn("SPRING_PROFILES_ACTIVE", text)
        self.assertIn("path: /actuator/health\n", deploy[deploy.index("readinessProbe:"):])
        handler = (banking / "api-service" / "src" / "main" / "java" / "com" / "corebanking" / "api" / "config"
                   / "GlobalExceptionHandler.java").read_text()
        self.assertEqual(handler.count("@ExceptionHandler("), 1)
        self.assertIn("@ExceptionHandler(ServiceException.class)", handler)
        patch = (ROOT / "fault-images" / "f37-h" / "api-service.patch").read_text()
        self.assertIn("+++ b/core-banking/api-service/src/main/resources/application-dev.yml", patch)
    def test_k8s_image_release_mode_rolls_commerce_notification_recipient_directory_release(self) -> None:
        # F16-P: 같은 release 스크립트로 commerce notification 을 1.3.0 으로 롤아웃한다(tb-w1). notification 의 다른 릴리스
        # 태그는 없지만 모든 계약의 태그가 서로 달라야 "노드에 릴리스 없음" preflight 를 지킨다. 패치는 notification-service/src
        # 안만 고친다.
        plan = compiler.compile_plan("f16-p-commerce-notification-release-user-directory-flood-breaks-auth")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-commerce", "testbed-notification", "notification-service",
                                    "commerce-notification:latest", "commerce-notification:1.3.0"])
        self.assertNotIn("F16-P", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F16-P"]
        self.assertNotIn(k8s_image.CONTRACTS["F16-P"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f16-p" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F16-P"]["baseline_image"], k8s_image.CONTRACTS["F16-P"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f16-p" / "notification-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/commerce/notification-service/src/",
                                                     "b/commerce/notification-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F16", "f16", "fault", "bug", "chaos", "scenario", "flood"):
            self.assertNotIn(word, added)
        # 홍수의 고리: 목록에 없는 이름마다 뒤에서(겹침 방지 없이) 새로 고치고, 짧은 페이지가 올 때까지 상한 100번 읽는다.
        self.assertIn("CompletableFuture.runAsync(this::refresh);", added)
        self.assertIn("while (chunk.size() >= PAGE_SIZE && page < MAX_PAGES);", added)
        self.assertIn("MAX_PAGES = 100;", added)
        self.assertIn('.uri("/api/users?page={page}&size={size}", page, size)', added)
        self.assertIn("recipientDirectory.findEmail(event.customerName())", added)

    def test_f16p_relies_on_unpaged_user_list_and_write_token_check(self) -> None:
        # F16-P 는 user-service 회원 목록 API 가 페이지 인자를 받지 않고 전부를 돌려준다는 데(그래서 새 notification 의
        # 페이지 읽기가 짧은 페이지를 못 만나 상한까지 간다), 주문 이벤트의 이메일이 비어 있고 이름이 회원 표의 이름과
        # 다르다는 데(그래서 이벤트마다 목록을 못 찾아 새로 고친다), 게이트웨이가 쓰기마다 user-service 로 토큰을 확인하고
        # notification 이 service-config 의 USER_SERVICE_URL 을 받는다는 데, 두 컨테이너의 CPU 한도가 500m 라는 데 기댄다.
        commerce = ROOT.parent.parent / "commerce"
        controller = (commerce / "user-service" / "src" / "main" / "java" / "com" / "commerce" / "user" / "controller"
                      / "UserController.java").read_text()
        listing = controller[controller.index("    @GetMapping\n"):controller.index('@GetMapping("/{id}")')]
        self.assertNotIn("page", listing)
        self.assertNotIn("Pageable", listing)
        service = (commerce / "user-service" / "src" / "main" / "java" / "com" / "commerce" / "user" / "service"
                   / "UserService.java").read_text()
        self.assertIn("users = userRepository.findAll();", service)
        guard = (commerce / "api-gateway" / "src" / "main" / "java" / "com" / "commerce" / "gateway" / "service"
                 / "AuthGuard.java").read_text()
        self.assertIn('Set.of("POST", "PUT", "DELETE", "PATCH")', guard)
        self.assertIn('.path("/api/users/verify-token")', guard)
        configmap = (commerce / "k8s" / "02-configmaps.yaml").read_text()
        self.assertIn("USER_SERVICE_URL: http://testbed-user:8085", configmap)
        notification = (commerce / "k8s" / "24-notification-service.yaml").read_text()
        self.assertIn("name: service-config", notification)
        self.assertIn("cpu: 500m", notification[notification.index("limits:"):])
        user = (commerce / "k8s" / "25-user-service.yaml").read_text()
        self.assertIn("cpu: 500m", user[user.index("limits:"):])
        self.assertIn("path: /actuator/health\n", user[user.index("readinessProbe:"):user.index("livenessProbe:")])
        order = (commerce / "order-service" / "src" / "main" / "java" / "com" / "commerce" / "order" / "service"
                 / "OrderService.java").read_text()
        self.assertIn("order.getCustomerEmail(),", order)


    def test_k8s_image_release_mode_rolls_banking_transfer_velocity_limit_release(self) -> None:
        # F68-R: 같은 release 스크립트로 banking transfer 를 2.4.0 으로 롤아웃한다(tb-w2). transfer 의 다른 릴리스
        # F17-H(2.1.0, 노드에 없어야 하는 태그), F42-R(2.2.0), F40-H(2.3.0)와 태그가 겹치지 않아야 넷 다 preflight 를
        # 지킨다. 패치는 transfer-service/src 안만 고친다.
        plan = compiler.compile_plan("f68-r-banking-transfer-release-velocity-limit-applied-globally")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-banking", "testbed-transfer", "transfer-service",
                                    "core-banking-transfer:latest", "core-banking-transfer:2.4.0"])
        self.assertNotIn("F68-R", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F68-R"]
        self.assertNotIn(k8s_image.CONTRACTS["F68-R"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f68-r" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F68-R"]["baseline_image"], k8s_image.CONTRACTS["F68-R"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f68-r" / "transfer-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/core-banking/transfer-service/src/",
                                                     "b/core-banking/transfer-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F68", "f68", "fault", "bug", "chaos", "scenario"):
            self.assertNotIn(word, added)
        # 결함의 고리: 계좌별로 쓴 한도가 이름 하나의 제한기라 모든 이체가 한 몫(초당 2건)을 나눠 쓰고, 넘치면 기다리지 않는다.
        self.assertIn('@RateLimiter(name = "transferVelocity")', added)
        self.assertIn("limit-for-period: 2", added)
        self.assertIn("limit-refresh-period: 1s", added)
        self.assertIn("timeout-duration: 0s", added)
        self.assertNotIn("RequestNotPermitted", added)

    def test_f68r_relies_on_unmapped_limiter_error_and_shared_transfer_callers(self) -> None:
        # F68-R 은 매니페스트 transfer 에 속도 제한이 없고 예외 처리기가 ServiceException 만 매핑한다는 데(그래서 2.4.0 의
        # RequestNotPermitted 가 처리되지 않은 500 이 된다), transfer 가 resilience4j 와 AOP 를 이미 의존성으로 갖는다는 데
        # (패치가 src 만 고쳐도 주석이 동작한다), account 가 transfer 의 5xx 를 502 로 바꾸고 commerce payment 가 정산 이체를
        # 재시도 없이 같은 transfer 로 보낸다는 데, transfer 롤아웃이 maxSurge 0 이라는 데 기댄다.
        banking = ROOT.parent.parent / "core-banking"
        transfer = banking / "transfer-service"
        handler = (transfer / "src" / "main" / "java" / "com" / "corebanking" / "transfer" / "config"
                   / "GlobalExceptionHandler.java").read_text()
        self.assertEqual(handler.count("@ExceptionHandler("), 1)
        self.assertIn("@ExceptionHandler(ServiceException.class)", handler)
        self.assertNotIn("ratelimiter", (transfer / "src" / "main" / "resources" / "application.yml").read_text())
        pom = (transfer / "pom.xml").read_text()
        self.assertIn("<artifactId>resilience4j-spring-boot3</artifactId>", pom)
        self.assertIn("<artifactId>spring-boot-starter-aop</artifactId>", pom)
        service = (transfer / "src" / "main" / "java" / "com" / "corebanking" / "transfer" / "service"
                   / "TransferService.java").read_text()
        self.assertIn("    @Transactional\n    public TransferResponse execute(TransferRequest request) {", service)
        client = (banking / "account-service" / "src" / "main" / "java" / "com" / "corebanking" / "account" / "client"
                  / "TransferClient.java").read_text()
        self.assertIn('log.error("Transfer service call failed for order {}: {}"', client)
        self.assertIn("HttpStatus.BAD_GATEWAY", client)
        commerce = ROOT.parent.parent / "commerce" / "payment-service" / "src" / "main" / "java" / "com" / "commerce"
        settle = (commerce / "payment" / "client" / "BankingTransferClient.java").read_text()
        self.assertIn('.uri("/api/transfers")', settle)
        self.assertNotIn("@Retry", settle)
        deploy = (banking / "k8s" / "22-transfer-service.yaml").read_text()
        self.assertIn("maxSurge: 0", deploy)
    def test_k8s_image_release_mode_rolls_food_dispatch_thread_leak_release(self) -> None:
        # F63-P: 같은 release 스크립트로 food dispatch 를 1.9.0 으로 롤아웃한다(tb-w3). F33-H(1.6.0), F43-P(1.7.0),
        # F55-R(1.8.0)도 dispatch 릴리스를 쓰므로 태그가 겹치지 않아야 넷 다 "노드에 릴리스 없음" preflight 를 지킨다.
        # 패치는 dispatch-service/src 안만 고친다.
        plan = compiler.compile_plan("f63-p-food-dispatch-release-thread-leak-oom-restarts-reject-orders")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-food", "testbed-dispatch", "dispatch-service",
                                    "food-delivery-dispatch:latest", "food-delivery-dispatch:1.9.0"])
        self.assertNotIn("F63-P", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F63-P"]
        self.assertNotIn(k8s_image.CONTRACTS["F63-P"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f63-p" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F63-P"]["baseline_image"], k8s_image.CONTRACTS["F63-P"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f63-p" / "dispatch-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/food-delivery/dispatch-service/src/",
                                                     "b/food-delivery/dispatch-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F63", "f63", "fault", "bug", "chaos", "scenario", "leak"):
            self.assertNotIn(word, added)
        # 누수의 고리는 F63-R 과 같다: 요청마다 고정 크기 풀을 만들고 닫지 않는다(newSingleThreadExecutor 는 스스로 닫힘).
        self.assertIn("Executors.newFixedThreadPool(1)", added)
        self.assertNotIn("newSingleThreadExecutor", added)
        self.assertNotIn("shutdown", added)
        self.assertIn('withinDeadline("delivery list"', added)
        self.assertIn('withinDeadline("delivery lookup"', added)
        # 용량 확인과 배차 요청(order 가 부르는 두 경로)은 감싸지 않는다: 주문 실패는 dispatch 가 죽고 다시 뜨는 구간에만 난다.
        self.assertNotIn("getCapacity()", added)
        self.assertNotIn("dispatchCourier(request)", added)

    def test_f63p_relies_on_dispatch_memory_limit_order_path_and_status_surge(self) -> None:
        # F63-P 의 주기는 매니페스트 dispatch 의 메모리 한도 1Gi, JVM 옵션이 OTel 에이전트뿐이라는 것, 동반 부하가 배달 조회만
        # 부르고 주문을 만들지 않는다는 것(배차 한도 2000 을 채우지 않음)에 기댄다. order 가 주문 행을 저장하기 전에 용량을
        # 확인한다는 것(실패한 주문이 배차를 남기지 않음)도 전제다. 어느 하나가 바뀌면 다시 평가해야 한다.
        food = ROOT.parent.parent / "food-delivery"
        deploy = (food / "k8s" / "22-dispatch-deploy.yaml").read_text()
        self.assertIn("memory: 1Gi", deploy[deploy.index("limits:"):])
        self.assertIn('value: "-javaagent:/opt/apm/opentelemetry-javaagent.jar"', deploy)
        self.assertNotIn("-Xss", deploy)
        surge = (food / "loadgen" / "delivery-status-surge.js").read_text()
        self.assertIn("/api/deliveries?status=DELIVERED&page=0&size=20", surge)
        self.assertIn("/api/deliveries/${dispatchId}", surge)
        self.assertNotIn("/api/orders", surge)
        self.assertNotIn("RESTAURANT_URL", surge)
        service = (food / "order-service" / "src" / "main" / "java" / "com" / "fooddelivery" / "order" / "service"
                   / "OrderService.java").read_text()
        self.assertLess(service.index("dispatchClient.checkCapacity()"), service.index("orderRepository.save(order)"))

    def test_k8s_image_release_mode_rolls_food_dispatch_capacity_path_move(self) -> None:
        # F75-R: 같은 release 스크립트로 food dispatch 만 1.10.0 으로 롤아웃한다(tb-w3). order 는 건드리지 않는다.
        # dispatch 의 다른 릴리스(F33-H 1.6.0, F43-P 1.7.0, F55-R 1.8.0, F63-P 1.9.0)와 태그가 겹치지 않아야 모두
        # "노드에 릴리스 없음" preflight 를 지킨다. 패치는 dispatch-service/src 안만 고친다.
        plan = compiler.compile_plan("f75-r-food-dispatch-release-moves-capacity-api-ahead-of-order")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-food", "testbed-dispatch", "dispatch-service",
                                    "food-delivery-dispatch:latest", "food-delivery-dispatch:1.10.0"])
        self.assertNotIn("F75-R", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F75-R"]
        self.assertNotIn(k8s_image.CONTRACTS["F75-R"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f75-r" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F75-R"]["baseline_image"], k8s_image.CONTRACTS["F75-R"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f75-r" / "dispatch-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/food-delivery/dispatch-service/src/",
                                                     "b/food-delivery/dispatch-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        removed = "\n".join(line for line in patch.splitlines() if line.startswith("-") and not line.startswith("---"))
        for word in ("F75", "f75", "fault", "bug", "chaos", "scenario", "mismatch", "skew"):
            self.assertNotIn(word, added)
        # 릴리스는 용량 조회를 새 자원으로 옮기고 옛 매핑을 지운다. 응답 본문(getCapacity)과 배차, 배달 조회는 그대로다.
        self.assertIn('@RequestMapping("/api/couriers")', added)
        self.assertIn('@GetMapping("/capacity")', added)
        self.assertIn('@GetMapping("/capacity")', removed)
        self.assertIn("dispatchService.getCapacity()", added)
        for kept in ('@PostMapping("/dispatch")', '@GetMapping("/{id}")', "@GetMapping\n"):
            self.assertNotIn(kept, removed)

    def test_f75r_relies_on_order_old_capacity_path_and_id_route(self) -> None:
        # F75-R 의 고리는 바뀌지 않은 order 가 옛 경로 /api/deliveries/capacity 를 부르고, dispatch 의
        # GET /api/deliveries/{id} 가 Long id 라 옛 경로가 400 이 된다는 것, order 가 용량 확인 실패를 주문 행 저장
        # 전에 503 으로 바꾼다는 것에 기댄다. 어느 하나가 바뀌면 다시 평가해야 한다.
        food = ROOT.parent.parent / "food-delivery"
        client = (food / "order-service" / "src" / "main" / "java" / "com" / "fooddelivery" / "order" / "client"
                  / "DispatchClient.java").read_text()
        self.assertIn('.uri("/api/deliveries/capacity")', client)
        self.assertIn("Failed to check dispatch capacity", client)
        controller = (food / "dispatch-service" / "src" / "main" / "java" / "com" / "fooddelivery" / "dispatch"
                      / "controller" / "DispatchController.java").read_text()
        self.assertIn('@GetMapping("/{id}")', controller)
        self.assertIn("@PathVariable Long id", controller)
        service = (food / "order-service" / "src" / "main" / "java" / "com" / "fooddelivery" / "order" / "service"
                   / "OrderService.java").read_text()
        self.assertLess(service.index("dispatchClient.checkCapacity()"), service.index("orderRepository.save(order)"))

    def test_k8s_image_release_mode_rolls_commerce_product_nicotine_label(self) -> None:
        # F76-R: 같은 release 스크립트로 commerce product 를 1.4.0 으로 롤아웃한다(tb-w1). product 의 다른 릴리스
        # 태그는 없고, 다른 시나리오의 결함 태그와 겹치지 않아야 "노드에 릴리스 없음" preflight 를 지킨다. 패치는
        # product-service/src 안만 고친다.
        plan = compiler.compile_plan("f76-r-commerce-product-release-nicotine-label-breaks-liquid-listings")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-commerce", "testbed-product", "product-service",
                                    "commerce-product:latest", "commerce-product:1.4.0"])
        self.assertNotIn("F76-R", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F76-R"]
        self.assertNotIn(k8s_image.CONTRACTS["F76-R"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f76-r" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F76-R"]["baseline_image"], k8s_image.CONTRACTS["F76-R"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f76-r" / "product-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/commerce/product-service/src/",
                                                     "b/commerce/product-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F76", "f76", "fault", "bug", "chaos", "scenario"):
            self.assertNotIn(word, added)
        # 릴리스는 액상 상품의 함량을 설명에서 읽는데 일치 여부를 보지 않고 group(1) 을 부른다. 질의와 reserve-stock 은
        # 그대로다.
        self.assertIn("private static final long LIQUID_CATEGORY_ID = 2L;", added)
        self.assertIn("matcher.find();", added)
        self.assertIn("return Integer.valueOf(matcher.group(1));", added)
        self.assertNotIn("if (matcher.find())", added)
        self.assertIn('description.contains("무니코틴")', added)
        self.assertNotIn("reserveStock", added)

    def test_f76r_relies_on_catalog_descriptions_and_gateway_passthrough(self) -> None:
        # F76-R 의 고리는 운영 카탈로그의 대량 등록 액상 상품 설명에 함량 표기가 없고(개발 시드의 대표 액상 4개는 'N mg' 이나
        # '무니코틴'), 목록 응답이 상품마다 toResponse 를 거치며, 상세는 inventory 확인이 먼저이고, checkout 의 reserve-stock 은
        # 다른 응답 형을 쓰며, 게이트웨이가 product 의 500 을 그대로 넘긴다는 것에 기댄다. 어느 하나가 바뀌면 다시 평가해야 한다.
        commerce = ROOT.parent.parent / "commerce"
        seed = (commerce / "db" / "seed-all.sql").read_text()
        self.assertIn("1 + (n % 4) AS category_id", seed)
        self.assertIn("'자동 생성 시드 상품 #' || n AS description", seed)
        data = (commerce / "product-service" / "src" / "main" / "resources" / "data.sql").read_text()
        for described in ("니코틴 9mg", "니코틴 6mg", "니코틴 3mg", "무니코틴"):
            self.assertIn(described, data)
        service = (commerce / "product-service" / "src" / "main" / "java" / "com" / "commerce" / "product" / "service"
                   / "ProductService.java").read_text()
        self.assertIn("products.map(this::toResponse)", service)
        detail = service[service.index("getProductWithStock"):]
        self.assertLess(detail.index("inventoryClient.getStock(id)"), detail.index("product.getImageUrl()"))
        reserve = service[service.index("public ReserveStockResponse reserveStock"):]
        self.assertIn("return new ReserveStockResponse(", reserve[:reserve.index("private Product findById")])
        proxy = (commerce / "api-gateway" / "src" / "main" / "java" / "com" / "commerce" / "gateway" / "service"
                 / "ProxyService.java").read_text()
        self.assertIn("return ResponseEntity.status(ex.getStatusCode()).body(ex.getResponseBodyAsByteArray());", proxy)

    def test_k8s_image_release_mode_rolls_food_restaurant_cook_time(self) -> None:
        # F76-P: 같은 release 스크립트로 food restaurant 를 1.7.0 으로 롤아웃한다(tb-w3). F49-R(1.4.0), F42-P(1.5.0),
        # F36-H(1.6.0)와 태그가 겹치지 않아야 "노드에 릴리스 없음" preflight 를 지킨다. 패치는 restaurant-service/src
        # 안만 고친다.
        plan = compiler.compile_plan("f76-p-food-restaurant-release-cook-time-breaks-expansion-category-menus")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-food", "testbed-restaurant", "restaurant-service",
                                    "food-delivery-restaurant:latest", "food-delivery-restaurant:1.7.0"])
        self.assertNotIn("F76-P", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F76-P"]
        self.assertNotIn(k8s_image.CONTRACTS["F76-P"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f76-p" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F76-P"]["baseline_image"], k8s_image.CONTRACTS["F76-P"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f76-p" / "restaurant-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/food-delivery/restaurant-service/src/",
                                                     "b/food-delivery/restaurant-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F76", "f76", "fault", "bug", "chaos", "scenario"):
            self.assertNotIn(word, added)
        # 릴리스는 메뉴마다 카테고리별 조리 시간을 출시 카테고리 셋뿐인 표에서 꺼내 확인 없이 int 로 받는다. 질의,
        # 가게 상세, 목록, 인기 메뉴는 그대로다.
        self.assertIn("private static final Map<Long, Integer> COOK_MINUTES_BY_CATEGORY = Map.of(", added)
        self.assertIn("3L, 20);", added)
        self.assertNotIn("4L,", added)
        self.assertIn("int cookMinutes = COOK_MINUTES_BY_CATEGORY.get(m.getCategoryId());", added)
        self.assertNotIn("getOrDefault", added)
        self.assertIn("public ResponseEntity<List<MenuItemResponse>> getMenu(@PathVariable Long id)", added)
        self.assertNotIn("getRestaurant(", added)
        self.assertNotIn("findByRestaurantId", added)

    def test_f76p_relies_on_bulk_menu_categories_and_menu_gated_orders(self) -> None:
        # F76-P 의 고리는 데모 시드(가게 1~3)의 메뉴가 카테고리 1~3 이고 대량 등록 가게의 메뉴 카테고리가 1 + id % 8
        # 이라 일부 가게가 카테고리 4~8 이며, order 가 메뉴를 공통 MenuResponse 로 읽고(더한 칸은 무시), 주문 여정이 메뉴
        # 조회가 200 일 때만 주문을 보낸다는 것에 기댄다. 어느 하나가 바뀌면 다시 평가해야 한다.
        food = ROOT.parent.parent / "food-delivery"
        init = (food / "db" / "init.sql").read_text()
        self.assertIn("    1 + (r.id % 8),", init)
        demo = init[init.index("INSERT IGNORE INTO menus"):init.index("대량 시드 1")]
        self.assertIn("(5, 1, 1, ", demo)
        self.assertIn("(10, 2, 2, ", demo)
        self.assertIn("(15, 3, 3, ", demo)
        for absent in (", 4, '", ", 5, '", ", 6, '", ", 7, '", ", 8, '"):
            self.assertNotIn(absent, demo)
        menu_dto = (food / "shop-common" / "src" / "main" / "java" / "com" / "fooddelivery" / "common" / "dto"
                    / "MenuResponse.java").read_text()
        self.assertNotIn("cookMinutes", menu_dto)
        order = (food / "order-service" / "src" / "main" / "java" / "com" / "fooddelivery" / "order" / "service"
                 / "OrderService.java").read_text()
        self.assertIn("List<MenuResponse> menus = restaurantClient.getMenu(request.restaurantId());", order)
        for script in ("script.js", "surge.js"):
            journey = (food / "loadgen" / script).read_text()
            lookup = journey.index("step: 'menu-lookup'")
            self.assertLess(lookup, journey.index("if (menuRes.status !== 200) {", lookup))
            self.assertLess(journey.index("if (menuRes.status !== 200) {", lookup), journey.index("/api/orders", lookup))

    def test_k8s_image_release_mode_rolls_food_payment_glued_pg_address(self) -> None:
        # F79-R: 같은 release 스크립트로 food payment 를 1.4.0 으로 롤아웃한다(tb-w3). F49-P(1.3.0)와 태그가 겹치지
        # 않아야 "노드에 릴리스 없음" preflight 를 지킨다. 패치는 payment-service/src 안만 고친다.
        plan = compiler.compile_plan("f79-r-food-payment-release-pg-address-missing-slash")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-food", "testbed-payment", "payment-service",
                                    "food-delivery-payment:latest", "food-delivery-payment:1.4.0"])
        self.assertNotIn("F79-R", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F79-R"]
        self.assertNotIn(k8s_image.CONTRACTS["F79-R"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f79-r" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F79-R"]["baseline_image"], k8s_image.CONTRACTS["F79-R"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f79-r" / "payment-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/food-delivery/payment-service/src/",
                                                     "b/food-delivery/payment-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F79", "f79", "fault", "bug", "chaos", "scenario"):
            self.assertNotIn(word, added)
        # 릴리스는 결제 주소를 기본 주소와 결제 경로를 구분자 없이 이어 만들고, 끝 '/' 는 로컬 기본값에만 둔다.
        # 결제 저장, 오류 처리, health 는 그대로다.
        self.assertIn("this.payUrl = pgBaseUrl + payPath;", added)
        self.assertIn(".uri(payUrl)", added)
        self.assertIn("base-url: ${PG_API_URL:http://localhost:9090/}", added)
        self.assertIn("pay-path: pay", added)
        self.assertNotIn("catch (", added)
        self.assertNotIn("log.", added)

    def test_k8s_image_release_mode_rolls_commerce_inventory_ledger_check(self) -> None:
        # F69-P: 같은 release 스크립트로 commerce inventory 를 1.3.0 으로 롤아웃한다(tb-w1). inventory 의 다른 릴리스
        # 태그는 없고, 어느 계약과도 태그가 겹치지 않아야 "노드에 릴리스 없음" preflight 를 지킨다. 패치는 inventory-service/src 안만 고친다.
        plan = compiler.compile_plan("f69-p-commerce-inventory-release-ledger-check-holds-stock-locks")
        argv, stdin = k8s_image.build_invocation(plan, "run")
        self.assertEqual(argv[3:], ["run", "rca-testbed-commerce", "testbed-inventory", "inventory-service",
                                    "commerce-inventory:latest", "commerce-inventory:1.3.0"])
        self.assertNotIn("F69-P", argv)
        self.assertEqual(stdin, k8s_image.RELEASE_SCRIPT)
        tags = [c["fault_image"] for sid, c in k8s_image.CONTRACTS.items() if sid != "F69-P"]
        self.assertNotIn(k8s_image.CONTRACTS["F69-P"]["fault_image"], tags)
        image = json.loads((ROOT / "fault-images" / "f69-p" / "image.json").read_text())
        self.assertEqual((image["base"], image["fault"]),
                         (k8s_image.CONTRACTS["F69-P"]["baseline_image"], k8s_image.CONTRACTS["F69-P"]["fault_image"]))
        patch = (ROOT / "fault-images" / "f69-p" / "inventory-service.patch").read_text()
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ")) and not line.endswith("/dev/null"):
                self.assertTrue(line[4:].startswith(("a/commerce/inventory-service/src/",
                                                     "b/commerce/inventory-service/src/")), line)
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        for word in ("F69", "f69", "fault", "bug", "chaos", "scenario"):
            self.assertNotIn(word, added)
        # 릴리스는 재조정 배치가 재고 행 전체를 공유 잠금으로 읽어 한 트랜잭션 끝까지 쥐고, 상품마다 45일 이동 이력을
        # 합산한다. 예약(FOR UPDATE), 조회 API, health, 보충 로직은 그대로다.
        self.assertIn("@Lock(LockModeType.PESSIMISTIC_READ)", added)
        self.assertIn("List<Inventory> findAllForReconciliation();", added)
        self.assertIn("List<Inventory> all = inventoryRepository.findAllForReconciliation();", added)
        self.assertIn("ledger-window-days:45", added)
        self.assertIn("SUM(m.quantity)", added)
        self.assertNotIn("findByProductIdForUpdate", added)
        self.assertNotIn("PESSIMISTIC_WRITE", added)

    def test_f79r_relies_on_production_pg_address_without_trailing_slash(self) -> None:
        # F79-R 의 고리는 운영 PG_API_URL 이 '/' 로 끝나지 않고, PgApiClient 가 RestClientException 만 'PG /pay failed' 로
        # 남기며 그 밖의 예외를 서킷 fallback 이 'PG mock unavailable: ' 502 로 바꾸고, processPayment 가 그 예외를 다시
        # 던져 트랜잭션째 되돌리며, order 가 payment 의 5xx 를 'Failed to process payment for order' 로 남긴다는 것에
        # 기댄다. 어느 하나가 바뀌면 다시 평가해야 한다.
        food = ROOT.parent.parent / "food-delivery"
        configmap = (food / "k8s" / "02-configmaps.yaml").read_text()
        self.assertIn("  PG_API_URL: http://testbed-external-pg-mock:9090\n", configmap)
        deploy = (food / "k8s" / "23-payment-deploy.yaml").read_text()
        self.assertNotIn("PG_API_URL", deploy)
        self.assertIn("name: service-config", deploy)
        pg = (food / "payment-service" / "src" / "main" / "java" / "com" / "fooddelivery" / "payment" / "client"
              / "PgApiClient.java").read_text()
        self.assertIn('.uri("/pay")', pg)
        self.assertIn("} catch (RestClientException ex) {", pg)
        self.assertIn('throw new ServiceException(HttpStatus.BAD_GATEWAY, "PG mock unavailable: " + ex.getMessage());', pg)
        service = (food / "payment-service" / "src" / "main" / "java" / "com" / "fooddelivery" / "payment" / "service"
                   / "PaymentService.java").read_text()
        body = service[service.index("public PaymentResponse processPayment("):service.index("Processed payment")]
        self.assertIn("} catch (ServiceException ex) {", body)
        self.assertIn("throw ex;", body)
        self.assertIn("@Transactional\n    public PaymentResponse processPayment(", service)
        client = (food / "order-service" / "src" / "main" / "java" / "com" / "fooddelivery" / "order" / "client"
                  / "PaymentClient.java").read_text()
        self.assertIn('log.error("Failed to process payment for order {}: {}", orderId, ex.getMessage());', client)

    def test_mock_expectations_are_snapshotted_and_restored(self) -> None:
        script = self.assert_contract(mock, "f01-h-commerce-pg-429", "mock.expectation")
        self.assertIn("ACTIVE_EXPECTATIONS", script)
        self.assertIn('--data-binary "@$state"', script)
        self.assertIn("/root/tb-kubeconfig", script)
        plan = compiler.compile_plan("f06-r-commerce-external-hang")
        self.assertEqual(next(x for x in plan["profile_instances"] if x["profile_id"] == "mock.expectation")["parameters"]["delay_seconds"], 30)

    def test_mock_slow_answer_is_the_baseline_answer_delayed_and_names_nothing(self) -> None:
        """The payment service logs the gateway's transaction id and the mock logs every expectation it
        receives, both recorded (design principle 8). Until 2026-11-12 the slow answer carried
        transaction_id "scenario-delay" and every injected expectation the id "rca-<scenario id>". Now
        MockServer assigns the id and the slow answer is the mock's own healthy answer for the path,
        taken from the snapshot, with the delay added; with no healthy answer to copy, run fails."""
        import json as jsonlib

        script = mock.SCRIPT.decode()
        self.assertNotIn('\\"id\\"', script.split("write_worker() {")[0])
        self.assertNotIn("scenario-delay", script)
        start = script.index("delayed_baseline() {")
        function = script[start:script.index("\ninject() {", start)]
        baseline = {"statusCode": 200, "headers": {"content-type": ["application/json"]},
                    "body": "{\"status\":\"APPROVED\",\"transaction_id\":\"mock-tx-0001\"}"}
        snapshots = {
            "healthy": [
                {"httpRequest": {"method": "POST", "path": "/v1/payments"}, "httpResponse": {"statusCode": 200, "body": "other"}},
                {"httpRequest": {"method": "POST", "path": "/pay"}, "httpResponse": {"statusCode": 429, "body": "left over"}},
                {"id": "6f1e2a90-0000-4c3b-9d5e-0a1b2c3d4e5f", "httpRequest": {"method": "POST", "path": "/pay"}, "httpResponse": baseline},
            ],
            "no_healthy": [{"httpRequest": {"method": "POST", "path": "/pay"}, "httpResponse": {"statusCode": 429}}],
        }
        for name, snapshot in snapshots.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as raw:
                state = Path(raw) / "snapshot.json"
                state.write_text(jsonlib.dumps(snapshot))
                done = subprocess.run(
                    ["bash", "-c", f'set -euo pipefail\nstate={shlex.quote(str(state))}; path=/pay; delay=8\n{function}\ndelayed_baseline'],
                    capture_output=True, text=True, timeout=30,
                )
                if name == "no_healthy":
                    self.assertNotEqual(done.returncode, 0)
                    continue
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(jsonlib.loads(done.stdout), {**baseline, "delay": {"timeUnit": "SECONDS", "value": 8}})

    def test_kubernetes_patch_has_fixed_target_and_original_value_snapshot(self) -> None:
        script = self.assert_contract(k8s_patch, "f09-p-inventory-cpu-throttle", "k8s.patch")
        self.assertIn('current >"$state.tmp"', script)
        self.assertIn('--limits="cpu=$original"', script)
        self.assertIn("testbed-inventory", " ".join(k8s_patch.build_invocation(compiler.compile_plan("f09-p-inventory-cpu-throttle"), "run")[0]))

    def test_kubernetes_patch_lowers_the_request_with_the_limit(self) -> None:
        # 쿠버네티스는 자기 request보다 낮은 CPU limit을 표현할 수 없다 — 패치 전체가
        # 거부된다. 2026-08-04까지 이 실행기는 --limits만 설정했고, 두 시나리오의
        # 사다리는 request(200m) 아래인 100m·50m로 내려간다. 그래서 F12-H·F09-P는
        # 주입 자체가 한 번도 성립하지 않았다(배치 #1).
        #
        # 109 실측 2026-08-04 평시 CPU: product 16m / inventory 7m. request를 사다리
        # 값까지 내려도 파드는 그대로 스케줄된다.
        script = self.assert_contract(k8s_patch, "f12-h-pod-cpu-network-lookalike", "k8s.patch")
        self.assertIn('--requests="cpu=$request"', script)
        # 스냅샷은 limit·request 두 값을 함께 잡고, 정리는 둘 다 되돌린다. request를
        # 스냅샷하지 않으면 내려간 request가 영구히 남는다.
        self.assertIn("current() { echo \"$(field limits) $(field requests)\"; }", script)
        self.assertIn('--requests="cpu=$original_request"', script)
        # 사다리에 request 아래 단이 실제로 남아 있어야 이 수리가 의미가 있다.
        # F09-P는 여기서 빠진다 — 2026-08-04 라이브 실측이 그 사다리를 request 위로
        # 되돌려 놓았기 때문이다. 평시 CPU가 낮아 request를 내려도 스케줄은 되지만
        # (inventory 7m), 스케줄과 **서빙**은 다른 질문이었다: baseline 부하 아래에서
        # inventory는 200m에서 Ready 12/12·재시작 0인데 175m에서는 12틱 내내 Ready가
        # 되지 못하고 재시작한다. 같은 날 product는 175m을 버텼다 — 바닥은 서비스마다
        # 다르므로 사다리마다 재야 한다.
        #
        # 2026-08-20: F12-H·F09-P 가 pin 단(둘 다 250m, request 200m 위)으로 고정
        # 승격돼 k8s.patch 에는 request 아래로 내려가는 라이브 단이 더 없다. clamp 는
        # 계약이 다시 request 아래를 쓸 때를 위해 스크립트에 남긴다(위 단언이 지킨다).
        # 고정값 자체가 request 위에 있다는 사실만 기록해 둔다.
        for scenario_id in ("F12-H", "F09-P"):
            limit = int(
                self.profiles["k8s.patch"]["scenario_parameters"][scenario_id]["fault_cpu_limit"]
                .removesuffix("m")
            )
            self.assertGreaterEqual(limit, 200, f"{scenario_id} fixed limit sits under the 200m request")

    def test_kubernetes_patch_adaptive_ladder_accepts_only_exact_levels(self) -> None:
        # 2026-08-20: F09-P 가 pin 단(conservative-250m)으로 고정 승격돼 k8s.patch 의
        # 사다리는 F21-P(파킹, 비라이브)만 남았다. 보려는 성질은 "사다리 단이 사전 선언된
        # 것만 통과하는가"이므로 같은 실행기의 남은 사다리로 옮긴다.
        profile = self.profiles["k8s.patch"]
        levels = profile["scenario_levels"]["F21-P"]
        self.assertEqual([level["level_id"] for level in levels], ["conservative-400m", "constrained-300m", "floor-200m"])
        self.assertEqual([level["parameters"]["fault_cpu_limit"] for level in levels], ["400m", "300m", "200m"])
        for level in levels:
            k8s_patch.validate("F21-P", level["parameters"], profile)
        instance = next(row for row in compiler.compile_plan("f21-p-banking-api-tomcat-thread-saturation")["profile_instances"] if row["profile_id"] == "k8s.patch")
        self.assertEqual(instance["selected_level_id"], "floor-200m")
        self.assertEqual(instance["scenario_levels"], levels)
        tampered = dict(levels[1]["parameters"])
        tampered["fault_cpu_limit"] = "99m"
        with self.assertRaisesRegex(k8s_patch.ExecutorError, "predeclared"):
            k8s_patch.validate("F21-P", tampered, profile)
        # 고정 승격된 F09-P 는 scenario_parameters 한 벌만 승인된다 — 그 값은 통과하고
        # 옛 사다리의 다른 단(225m·200m)은 이제 거부돼야 한다.
        fixed = profile["scenario_parameters"]["F09-P"]
        self.assertEqual(fixed["fault_cpu_limit"], "250m")
        k8s_patch.validate("F09-P", fixed, profile)
        for retired in ("225m", "200m"):
            with self.assertRaisesRegex(k8s_patch.ExecutorError, "predeclared"):
                k8s_patch.validate("F09-P", {**fixed, "fault_cpu_limit": retired}, profile)

    def test_kubernetes_patch_reaches_banking_and_still_pins_each_scenario(self) -> None:
        # Until 2026-07-31 build_invocation hardcoded the commerce namespace, so
        # F21-P's "throttle transfer alone" lever could not be dispatched at all
        # even though allowed_locations already listed banking-namespace. Revert
        # the ALLOWLIST lookup to the old constant and this first assertion fails.
        profile = self.profiles["k8s.patch"]
        argv, _ = k8s_patch.build_invocation(
            compiler.compile_plan("f21-p-banking-api-tomcat-thread-saturation"), "run"
        )
        self.assertIn("rca-testbed-banking", argv)
        self.assertIn("testbed-transfer", argv)
        # Generalising the namespace must not turn it into a free parameter: a
        # scenario may only patch the deployment its own answer key names.
        with self.assertRaisesRegex(k8s_patch.ExecutorError, "not allowlisted"):
            k8s_patch.validate(
                "F21-P", profile["scenario_parameters"]["F09-P"], profile
            )
        with self.assertRaisesRegex(k8s_patch.ExecutorError, "not allowlisted"):
            k8s_patch.validate(
                "F09-P", profile["scenario_levels"]["F21-P"][0]["parameters"], profile
            )

    def test_kubernetes_patch_ladder_stays_above_the_declared_cpu_request(self) -> None:
        # The API server rejects any limit below requests.cpu, and every testbed
        # deployment declares 200m. A rung below that is a rung that can never be
        # applied — measured 2026-07-31 on testbed-transfer with 100m and 50m.
        profile = self.profiles["k8s.patch"]
        levels = profile["scenario_levels"]["F21-P"]
        self.assertEqual(
            [level["parameters"]["fault_cpu_limit"] for level in levels],
            ["400m", "300m", "200m"],
        )
        for level in levels:
            millicores = int(level["parameters"]["fault_cpu_limit"].removesuffix("m"))
            self.assertGreaterEqual(millicores, 200, level["level_id"])

    def test_kubernetes_patch_level_override_changes_exact_builder_argv(self) -> None:
        # 2026-08-20: F09-P 고정 승격으로 k8s.patch 의 다단 사다리는 F21-P 만 남았다.
        plan = compiler.compile_plan("f21-p-banking-api-tomcat-thread-saturation")
        instance = next(row for row in plan["profile_instances"] if row["profile_id"] == "k8s.patch")
        levels = instance["approved_levels"]
        canonical = lambda value: json.dumps(value, sort_keys=True, separators=(",", ":"))
        low, low_id = sys.modules["executor_common"].bind_level_parameters(plan, "k8s.patch", 0, canonical(levels[0]["parameters"]))
        endpoint, endpoint_id = sys.modules["executor_common"].bind_level_parameters(plan, "k8s.patch", 2, canonical(levels[2]["parameters"]))
        low_argv, _ = k8s_patch.build_invocation(low, "run")
        endpoint_argv, _ = k8s_patch.build_invocation(endpoint, "run")
        self.assertEqual((low_id, endpoint_id), ("conservative-400m", "floor-200m"))
        self.assertIn("400m", low_argv)
        self.assertIn("200m", endpoint_argv)
        self.assertNotEqual(low_argv, endpoint_argv)
        tampered = dict(levels[0]["parameters"])
        tampered["fault_cpu_limit"] = "399m"
        with self.assertRaisesRegex(Exception, "predeclared"):
            sys.modules["executor_common"].bind_level_parameters(plan, "k8s.patch", 0, canonical(tampered))

    def test_f12h_patch_targets_product_and_restores_exact_cpu_limit(self) -> None:
        plan = compiler.compile_plan("f12-h-pod-cpu-network-lookalike")
        instance = next(row for row in plan["profile_instances"] if row["profile_id"] == "k8s.patch")
        self.assertEqual(
            [level["parameters"]["fault_cpu_limit"] for level in instance["approved_levels"]],
            # 2026-08-20: 사다리(250→200→175m)를 pin 단 conservative-250m 으로 고정 승격.
            ["250m"],
        )
        self.assertEqual(instance["parameters"]["deployment"], "testbed-product")
        self.assertEqual(instance["parameters"]["container"], "product-service")
        k8s_patch.validate("F12-H", instance["parameters"], self.profiles["k8s.patch"])
        argv, script = k8s_patch.build_invocation(plan, "cleanup")
        self.assertIn("testbed-product", argv)
        self.assertIn("product-service", argv)
        self.assertIn('--limits="cpu=$original"', script.decode())

    def test_cache_cleanup_restores_snapshot_and_waits_for_dependents(self) -> None:
        script = self.assert_contract(cache, "f11-r-redis-down-fallback-overload", "cache.control")
        self.assertIn('--replicas="$original"', script)
        self.assertIn('rollout status deploy/"$dependent"', script)

    def test_composite_cleanup_is_reverse_order(self) -> None:
        script = self.assert_contract(timeline, "f08-h-rollout-plus-external-fault", "timeline.compose")
        cleanup = script[script.index("cleanup)"):script.index("recovery)")]
        self.assertLess(cleanup.index("reset_mock"), cleanup.index("restore_rollout"))
        self.assertIn("Reverse sub-injection order is mandatory", cleanup)

    def test_compose_restart_stamp_keeps_and_restores_what_the_template_had(self) -> None:
        """F08-H stamps kubectl's own restart key (kubectl.kubernetes.io/restartedAt), which the runner's decoys
        and real operators also set. So run must save a value already on the template and cleanup must put that
        value back, not delete it; with none, cleanup removes the key. The key has dots, which a jsonpath
        `annotations['...']` read splits into nested fields and always reads as empty (v4 LEAK review, A)."""
        key = "kubectl.kubernetes.io/restartedAt"
        plan = compiler.compile_plan("f08-h-rollout-plus-external-fault")
        stamp = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        for name, before in (("decoy-left-a-stamp", {key: "2026-11-01T00:00:00Z", "other": "x"}), ("no-stamp", None)):
            with self.subTest(name), tempfile.TemporaryDirectory() as raw:
                root = Path(raw)
                env = rollout_fakes.install(root, {"testbed-payment": before})
                for action in ("run", "cleanup"):  # separate processes, as after a runner restart
                    argv, stdin = timeline.build_invocation(plan, action)
                    done = subprocess.run(argv, input=stdin, env=env, capture_output=True, timeout=60)
                    self.assertEqual(done.returncode, 0, (action, done.stderr.decode()))
                    if action == "run":
                        during = rollout_fakes.annotations(root, "testbed-payment")
                        self.assertRegex(during[key], stamp)
                        self.assertNotEqual(during[key], (before or {}).get(key))
                        saved = (root / "state" / "F08-H-timeline" / "annotation").read_text()
                        self.assertEqual(saved, (before or {}).get(key, "__ABSENT__"))
                self.assertEqual(rollout_fakes.annotations(root, "testbed-payment"), before or {})
                expectations = (root / "expectations.log").read_text()
                self.assertNotIn('"id"', expectations)

    def test_lock_mock_recovery_fails_while_a_rate_limited_arm_is_left(self) -> None:
        """MockServer assigns the injected expectation's id, so recovery finds a left-over arm by its answer
        (RATE_LIMITED), which no baseline expectation gives (v4 LEAK review, C)."""
        script = lock_mock.SCRIPT.decode()
        start = script.index("\n  recovery)")
        branch = script[start + len("\n  recovery)"):script.index(";;", start)]
        left = [{"httpRequest": {"method": "POST", "path": "/pay"},
                 "httpResponse": {"statusCode": 429, "body": "{\"status\":\"RATE_LIMITED\"}"}}]
        baseline = [{"httpRequest": {"method": "POST", "path": "/pay"},
                     "httpResponse": {"statusCode": 200, "body": "{\"status\":\"APPROVED\",\"transaction_id\":\"mock-tx-0001\"}"}}]
        for active, expected in ((left, 1), (baseline, 0), (baseline + left, 1)):
            with self.subTest(active=len(active), expected=expected), tempfile.TemporaryDirectory() as raw:
                path = Path(raw) / "active.json"
                path.write_text(json.dumps(active))
                harness = (
                    "set -euo pipefail\n"
                    f"state_dir={shlex.quote(raw)}/absent\n"
                    "pg() { :; }; start_pf() { :; }\n"
                    f"retrieve() {{ cat {shlex.quote(str(path))}; }}\n"
                    + branch + "\n"
                )
                done = subprocess.run(["bash", "-c", harness], capture_output=True, timeout=30)
                self.assertEqual(done.returncode, expected, done.stderr.decode())

    def test_app_control_flips_the_flag_without_touching_the_deployment(self) -> None:
        # F18-P 재설계(0804 #13 집행): 재기동 없는 DB 플래그 토글. 롤아웃을 유발하는
        # 어떤 kubectl 동사도 스크립트에 있어선 안 된다 — patch/rollout이 다시 들어오면
        # maxSurge=0 아래서 자기 감별자(transfer-pod-failure)를 켜는 원래 병이 재발한다.
        script = self.assert_contract(app_control, "f18-p-banking-outbox-relay-halt", "app.control")
        # v4 C6b: a DBA's session through the listener from the runner, not sqlplus inside the pod.
        self.assertIn("| odb dba", own_body(script))
        self.assertNotIn("sqlplus -s", own_body(script))
        self.assertIn("update $table set $col=$1", script)
        for rollout_verb in ("kubectl patch", "rollout", "set env"):
            self.assertNotIn(rollout_verb, script)
        # 정리는 상태 파일 없이 멱등 UPDATE 하나여야 한다.
        self.assertNotIn("state_root", script)

    def test_app_control_delay_scenarios_carry_a_bounded_value(self) -> None:
        # F21-P·F21-Q 병합 재설계(0804 #27·#28): 무딘 레버가 대상을 죽여버렸으므로
        # 제어 행은 켜고 끄는 플래그가 아니라 "얼마나 느리게"라는 값을 나른다. 값형은
        # 사다리가 단마다 다른 값을 물고 오므로 동일성이 아니라 범위로 검증해야 한다 —
        # 실행기가 한 벌만 보고 다른 단을 전부 막던 병(배치 #12)을 물려받지 않는다.
        for scenario_id, contract in app_control.CONTRACTS.items():
            if "delay_ms" not in contract:
                continue
            with self.subTest(scenario=scenario_id):
                profile = self.profiles["app.control"]
                app_control.validate(scenario_id, dict(contract, delay_ms=2500), profile)
                column, injected, clean = app_control.control_values(contract)
                self.assertEqual(column, "delay_ms")
                self.assertEqual(injected, str(contract["delay_ms"]))
                # 평시 값이 0 이어야 preflight·cleanup 이 "지연 없음"을 기대치로 삼는다.
                self.assertEqual(clean, "0")
                # 0 은 평시값과 같다 — 아무 행도 바꾸지 않는 주입이 성공을 보고한다.
                for bad in (0, -1, app_control.MAX_DELAY_MS + 1, "1000", 1000.0, True, None):
                    with self.assertRaises(ExecutorError):
                        app_control.validate(scenario_id, dict(contract, delay_ms=bad), profile)
                with self.assertRaises(ExecutorError):
                    app_control.validate(scenario_id, dict(contract, service_id="somebody-else"), profile)

    def test_app_control_speaks_both_engines_without_leaking_a_local_name(self) -> None:
        # F21-Q 는 food/MySQL 이다. 오라클 한 벌만 있는 스크립트에 mysql 계약을 물리면
        # 주입은 조용히 아무 행도 건드리지 않는다. 그리고 원격 텍스트 안의 이름은 원격
        # 것이어야 한다 — 로컬 이름이 원격 heredoc 에서 빈 문자열로 퍼진 것이 F01-P 를
        # 일주일 죽였다(4398722). 비밀번호는 파드 자기 env 에서만 온다.
        script = app_control.SCRIPT.decode()
        self.assertIn("engine=", script)
        for engine in ("oracle)", "mysql)"):
            self.assertIn(engine, script)
        own = own_body(script)
        remote = own[own.index("mysql)"):own.index("esac")]
        # v4 C6b: root through the listener from the runner; the password comes from mysql-secret into the
        # client's environment and the statement rides in the environment too, so neither reaches a
        # command line (nothing runs in the pod any more, and the runner's own argv carries neither).
        self.assertIn('sql() { mdb "$schema" "$1"; }', remote)
        self.assertNotIn("exec", remote)
        library = script[script.index(db_operator_remote.START_MARKER):script.index(db_operator_remote.END_MARKER)]
        self.assertRegex(library, r'MDB_PASSWORD="\$\{!p\}" DB="\$3" SQL="\$4" \\\n\s+"\$dbo_py" -c "\$DBO_SRC" "\$2" </dev/null')
        self.assertNotIn("rootpassword", script)
        # 식별자를 따옴표로 감싸면 테이블이 아니라 문자열을 읽는다.
        self.assertIn("select $col from $table", script)
        for engine, expected in (("oracle", "systimestamp"), ("mysql", "now()")):
            with self.subTest(engine=engine):
                self.assertIn(f'now="{expected}"', script)
        for scenario_id, contract in app_control.CONTRACTS.items():
            with self.subTest(scenario=scenario_id):
                self.assertIn(f'{contract["engine"]})', script,
                              f"{scenario_id}: contract names an engine the script cannot speak")

    def test_the_delay_ceiling_is_one_number_in_every_place_that_enforces_it(self) -> None:
        # 상한은 세 곳이 각자 조인다: 앱(Thread.sleep 직전 클램프), DDL 의 CHECK,
        # 실행기의 값 검증. 하나만 올리면 주입은 성공을 보고하는데 앱은 다른 값을 쓰고,
        # 판정은 있지도 않은 지연을 전제로 결론을 적는다. 한 값임을 고정한다.
        repo = ROOT.parents[1]
        ceilings: dict[str, int] = {}
        for relative in ("core-banking/shop-common/src/main/java/com/corebanking/common/delay"
                         "/ResponseDelayFilter.java",
                         "food-delivery/restaurant-service/src/main/java/com/fooddelivery/restaurant/delay"
                         "/ResponseDelayFilter.java"):
            text = (repo / relative).read_text(encoding="utf-8")
            found = re.findall(r"MAX_DELAY_MS\s*=\s*([\d_]+)L", text)
            self.assertEqual(len(found), 1, f"{relative}: expected exactly one ceiling")
            ceilings[relative] = int(found[0].replace("_", ""))
        # DDL 은 init.sql 과 배포 스크립트(기존 PVC 대응) 두 벌로 존재한다.
        sql_sources = ("core-banking/db/init.sql", "food-delivery/db/init.sql",
                       "core-banking/k8s/build-and-deploy.sh", "food-delivery/k8s/build-and-deploy.sh")
        for relative in sql_sources:
            text = (repo / relative).read_text(encoding="utf-8")
            found = re.findall(r"delay_ms BETWEEN 0 AND (\d+)", text)
            self.assertEqual(len(found), 1, f"{relative}: expected exactly one delay_ms CHECK")
            ceilings[relative] = int(found[0])
        ceilings["app_control_executor.MAX_DELAY_MS"] = app_control.MAX_DELAY_MS
        self.assertEqual(len(set(ceilings.values())), 1, f"delay ceilings disagree: {ceilings}")

    def test_app_control_flag_scenarios_keep_their_one_or_zero_contract(self) -> None:
        # 값형을 들이면서 플래그형(F18-P)의 의미가 뒤집히면 릴레이가 정리 후에도
        # 멈춘 채로 남는다. enabled 는 주입 0 / 평시 1 이다.
        self.assertEqual(app_control.control_values(app_control.CONTRACTS["F18-P"]), ("enabled", "0", "1"))

    def test_app_control_contract_matches_the_approved_profile(self) -> None:
        approved = self.profiles["app.control"]["scenario_parameters"]
        for scenario_id, contract in app_control.CONTRACTS.items():
            self.assertEqual(
                contract, approved.get(scenario_id),
                f"{scenario_id}: executor CONTRACTS drifted from profiles.json",
            )

    def test_db_lock_contracts_do_not_drift_from_the_approved_profile(self) -> None:
        # F03-H(0804 #21)는 수리가 실행기에만 들어가 레지스트리와 어긋난 채 일주일을
        # 죽어 있었다. db.lock은 반대 방향도 가능하다 — CONTRACTS가 실행기 안에
        # 하드코딩돼 있어 registry만 고치면 validate()가 주입을 거부한다(F01-P
        # hold 600->900에서 실제로 걸릴 뻔했다). 두 벌이 같은 값을 주장하는지 고정.
        approved = self.profiles["db.lock"]["scenario_parameters"]
        for scenario_id, contract in db_lock.CONTRACTS.items():
            if scenario_id in approved:
                self.assertEqual(
                    contract, approved[scenario_id],
                    f"{scenario_id}: executor CONTRACTS drifted from profiles.json",
                )

    def test_live_matrix_matches_the_governed_ready_set(self) -> None:
        expected = {
            "F01-H", "F01-P", "F01-R", "F04-R", "F05-H", "F05-P", "F05-R",
            "F06-H", "F06-R", "F07-H", "F08-G", "F08-H", "F08-P",
            "F11-R", "F12-H", "F15-G", "F15-T1", "F16-H", "F17-R", "F18-P",
            "F19-P", "F19-S", "F20-R", "F23-R", "F25-H",
            "F03-H", "F06-P",
            # 2026-08-06: F02-H·F21-P·F21-Q parked (0804 #24·27·28)
            "F10-H", "F15-P",
            "F09-H", "F09-P", "F17-P",
            "F04-H",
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
            # 2026-10-09: food 워커 tb-w3 호스트 방화벽에 restaurant API(8081) 허용 목록을 넣으며 같은 노드의 order 파드 대역을 빠뜨림(새 실행기 host.firewall). 새 후보, 설계 강도 1단 고정 evaluation.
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
            # 2026-10-12: commerce product-service 를 액상 상품 니코틴 함량(mg)을 목록, 상세 응답에 더한 릴리스 1.4.0(fault-images/f76-r)으로 롤아웃, 설명의 'N mg' 을 Matcher.find() 확인 없이 group(1) 으로 읽어 함량 표기 없는 액상 상품이 든 상품 목록, 검색이 IllegalStateException 으로 500(상세, reserve-stock, checkout 정상, GitLab 2026-03-17 production#21573 재구성, 기존 k8s.image release 모드에 계약 추가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F76-R",
            # 2026-10-12: food restaurant-service 를 메뉴 응답에 카테고리별 예상 조리 시간을 더한 릴리스 1.7.0(fault-images/f76-p)으로 롤아웃, 출시 카테고리 셋뿐인 표를 Map.get 확인 없이 int 로 받아 카테고리 4~8 가게 11곳의 메뉴가 NullPointerException 으로 500(상세, 검색, 인기 메뉴, 주문 정상, GitLab 2026-03-17 production#21573 재구성, 기존 k8s.image release 모드에 계약 추가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F76-P",
            # 2026-10-12: 원장 재처리 워커를 띄우려고 transfer 매니페스트를 복사해 이미지만 원장 이미지로 바꾸고 이름을 그대로 둔 채 적용, 살아 있는 transfer Deployment 가 core-banking-ledger:latest 로 롤아웃되어 원장 앱이 8082 프로브에 답하지 못하고 재시작을 되풀이, transfer 엔드포인트가 비어 banking 이체와 거래 내역, commerce checkout 502(Coinbase 2026-07-14 재구성, k8s.image 에 foreign 모드 추가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F77-R",
            # 2026-10-12: commerce PostgreSQL 운영자가 pg_hba 의 모든 주소 네트워크 규칙을 노드 주소와 관리망만 받도록 좁히고 다시 읽혀, 같은 노드 자기 파드 주소로 붙는 여덟 서비스의 새 로그인이 'no pg_hba.conf entry for host' 로 거절되고 Hikari 풀이 수명(10분, 30분)대로 비어 readiness 이탈과 재시작 반복, 쓰기 500·상품 조회 502(Harness 2024-09-01 재구성, 기존 db.account 실행기에 PostgreSQL 접근 규칙 좁히기 모드 추가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F71-H",
            # 2026-10-12: food payment-service 를 외부 PG 결제 주소를 기본 주소와 결제 경로를 구분자 없이 이어 만드는 릴리스 1.4.0(fault-images/f79-r)으로 롤아웃, 운영 PG_API_URL 이 '/' 로 끝나지 않아 'http://testbed-external-pg-mock:9090pay' 가 되어 결제 요청을 만들기 전에 'Bad authority' 로 모든 결제 502, 주문 전량 502(PG 수신 0, rust-lang crates.io 2023-07-20 재구성, 기존 k8s.image release 모드에 계약 추가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F79-R",
            # 2026-10-16: banking 워커 tb-w2 의 Oracle 데이터 파일 일상 백업(systemd 유닛 oradata-backup, tar | zstd -12 --long=31)이 2 GiB 장거리 창으로 노드 남은 메모리를 거의 다 써 kubelet 이 Oracle 을 축출하거나 커널이 banking 자바 컨테이너를 OOM 으로 죽임(배포·설정 변경 없음 → banking 이체 502, commerce checkout 502, GitHub 2026-09-20 재구성, 새 실행기 host.job). 새 후보, 설계 강도 1단 고정 evaluation.
            "F80-R",
            # 2026-10-30: commerce inventory-service 를 재고 재조정 배치가 재고 행 16개를 공유 잠금(FOR SHARE)으로 쥔 채 상품마다 45일 이동 이력을 합산하는 릴리스 1.3.0(fault-images/f69-p)으로 롤아웃, 배치마다 약 45초 동안 재고 예약이 기다려 checkout 이 약 105초마다 5xx(KnowBe4 2025-10-13 재구성, 기존 k8s.image release 모드에 계약 추가). 새 후보, 설계 강도 1단 고정 evaluation.
            "F69-P",
            # 2026-11-25: 민원 포털(civil-petition) 라우터 rt-core01 에서 운영자가 DB 포트(192.168.126.11:5432) 허용 목록 표를 넣으며 WAS 망을 빠뜨려 포털 거의 모든 요청 503, 500(Harness 2024-09-01 재구성, router.config 첫 계약과 reset 판정). 새 후보, 설계 강도 1단 고정 evaluation.
            "F72-P",
            # 2026-11-25: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 python3 작업 프로세스 열둘(각 512 MiB)이 메모리를 다 써 커널 OOM 이 PostgreSQL 을 죽이고 systemd 가 유닛을 멈춤(Wikimedia 2017-07-28 재구성, vmhost.stress 새 모드 memprocs 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F80-P",
            # 2026-11-27: 민원 포털(civil-petition) 라우터 rt-core01 의 DB 쪽 포트 ens21 링크가 끊겨(변경 아님) DB 망이 라우터에서 빠지고 WAS 두 대의 DB 연결이 대답 없이 버려져 3초 시간 초과, 포털 거의 모든 요청 503, 500, db01 은 관제에서 함께 사라짐(Magic Pages 2026-10-20 재구성, vmlink.state 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F72-H",
            # 2026-11-27: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 sudo -u postgres psql 로 접수번호 유일 제약을 지워 조회마다 표 전체를 읽고 바쁜 시간에 DB CPU 100%, 풀 고갈로 포털 503, 500(Chargebee 2018-03-02 재구성, vmdb.lock 새 모드 drop-index 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F81-R",
            # 2026-11-27: 민원 포털(civil-petition) 라우터 rt-core01 에서 운영자가 WAS 쪽 포트 ens20 에 송신 속도 제한(tbf)을 단위를 잘못 적어 너무 낮게 걸어 바쁜 시간에 큐가 넘치고 포털 요청이 3초 넘게 걸리거나 503, 500(Google Compute Engine 2015-03-07 재구성, router.qdisc 새 모드 operator-rate 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F82-R",
            # 2026-11-28: 민원 포털(civil-petition) DB 서버 db01 에서 일회성 데이터 작업이 메모리를 거의 다 써 서버가 디스크 다시 읽기에 묶여 먹통(OOM 없음), 포털 503, 500, 66 하이퍼바이저 리셋으로 되살림(Wikimedia 2014-06-19 재구성, vmhost.job 새 모드 memload 와 첫 계약, 66 도우미 vm 동작). 새 후보, 설계 강도 1단 고정 evaluation.
            "F83-R",
            # 2026-11-30: 민원 포털(civil-petition) DB 서버 db01 에서 운영자가 점검 중 sudo systemctl stop postgresql@16-main 으로 포털이 쓰는 PostgreSQL 서비스를 멈춰 5432 즉시 거부, 포털 거의 모든 요청 503, 500, 약 10분 뒤 운영자가 다시 켬(GitLab.com 2024-09-03 재구성, vm.service 기존 stop 동작에 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F80-H",
            # 2026-11-30: SMS 전용 민원 포털에서 운영자가 WAS 두 대에 앱 DB 데이터소스 설정의 낡은 판(포트 5432 → 5433, 풀 시작 값 0)을 차례로 다시 내보내고 tomcat10 을 재시작해 요청마다 DB 연결 거부로 포털 503, 500, 약 10분 뒤 백업을 되돌림(E2B 2026-06-25 재구성, vm.service 새 동작 rollout 과 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F84-R",
            # 2026-11-30: 민원 포털(civil-petition) DB 서버 db01 의 데이터 파일 시스템 /pgdata 가 백업 디렉터리에 남은 클러스터 사본으로 가득 차 PostgreSQL 쓰기 실패와 검사점 PANIC 재시작, 약 3분 앞서 라우터 conntrack 상한을 늘린 무해한 운영자 변경이 미끼(GitLab.com 2026-11-04 재구성, vmhost.stress 새 모드 diskfull, router.config 미끼 계약). 새 후보, 설계 강도 1단 고정 evaluation.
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
            # 2026-12-09: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 통계 자료 내보내기 작업이 민원 표를 읽는(ACCESS SHARE) 사이 운영자가 같은 표에 열을 더하는 마이그레이션을 lock_timeout 없이 돌려 ALTER 가 내보내기 뒤에서 기다리고 민원 표의 모든 문장이 그 뒤에 줄을 서 두 풀이 차고 포털 5xx(Honeycomb 2024-08-06 재구성, F66-R 의 VM 판, vmdb.lock 새 모드 migration-queue 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F92-R",
            # 2026-12-09: 민원 포털(civil-petition)에서 운영자가 두 WAS 의 Tomcat 전역 web.xml 에 클라이언트 주소 기준 요청 한도 필터(RateLimitFilter, 1분 100회, 503)를 차례로 켜 WAS 로 오는 요청이 모두 web01 주소 하나라 포털 요청 대부분이 503(PostHog 2025-10-24 재구성, F55-R 의 VM 설정 배포 판, vm.service 새 동작 rollout-add 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F55-P",
            # 2026-12-09: SMS 전용 민원 포털(civil-petition-sms) 웹 서버 websvr01 에서 운영자가 Apache 균형기 줄에 failonstatus=404 forcerecovery=Off 를 넣어 앱의 정상 404 마다 WAS 가 30초씩 빠지고 둘 다 빠진 동안 웹 서버가 포털 요청에 바로 503(Spreedly 2022-03-28 재구성, F64-R 의 VM 웹 서버 판, vm.service 기존 동작 config 에 websvr01 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F94-R",
            # 2026-12-09: 민원 포털(civil-petition) 라우터 rt-core01 에서 운영자가 점검 작업 중 WAS 쪽 인터페이스 ens20 을 관리상 내려(sudo ip link set dev ens20 down) WAS 망 경로가 사라지고 web01 Apache 균형기가 두 WAS 에 닿지 못해 포털 요청 대부분이 5xx, 두 WAS 는 관제에서도 사라짐(Meta 2021-10-04 재구성, router.config 에 선택 키 links 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F95-R",
            # 2026-12-10: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 다른 DB 에 돌리려던 마이그레이션의 첫 단계로 부서 표를 외래 키와 함께 지워(DROP TABLE department CASCADE) 부서 이름을 붙이는 접수번호 조회와 부서별 통계가 503(Resend 2024-02-21 재구성, F35-H 의 VM 판, vmdb.lock 새 모드 table-drop 과 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F96-R",
            # 2026-12-10: 민원 포털(civil-petition) DB 서버 db01 에서 운영자가 처리 이력 표에 색인을 더하는 온라인 백필을 손으로 시작했다가 취소하며 정리 단계에서 그림자 표 대신 살아 있는 표를 보류 이름으로 치워(sudo -u postgres psql, ALTER TABLE petition_history RENAME TO _petition_history_old) 민원 신청과 담당자 처리가 없는 relation 으로 503(GitHub 2026-07-24 재구성, F48-P 의 VM 판, vmdb.lock 새 모드 backfill-cancel 과 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F97-R",
            # 2026-12-11: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 PostgreSQL TLS 인증서를 새 쌍으로 손으로 바꾸며 개인 키를 root 만 읽게 두고 재시작해 PostgreSQL 이 다시 뜨지 못하고 두 WAS 연결이 모두 거부, 포털 503, 500(Open Build Service 2023-02-23 재구성, vm.service 새 동작 certificate 와 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F98-R",
            # 2026-12-12: 민원 포털(civil-petition) DB 서버 db01 에서 운영자가 민원 표 재적재를 마무리하며 낡은 덤프의 시퀀스 맞춤 줄로 민원 표 키 생성기를 약 10만 키 되돌려(sudo -u postgres psql, SELECT pg_catalog.setval('public.petition_petition_id_seq', ...)) 민원 신청만 petition_pkey 위반으로 503(RevenueCat 2022-11-23 재구성, F88-R 의 T 판, vmdb.lock 기존 모드 sequence-rewind 의 둘째 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F88-P",
            # 2026-12-12: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 앱 계정 표 권한을 선언된 정의대로 정합화하는데 정의에 부서 표가 빠져(sudo -u postgres psql, REVOKE ALL ON ALL TABLES IN SCHEMA public FROM petition_app; GRANT SELECT, INSERT, UPDATE, DELETE ON <표 아홉> TO petition_app) 접수번호 조회, 부서별 통계, 민원 신청이 'permission denied for table department' 로 503(Inngest 2026-07-16 재구성, F96-R 과 같은 증상 다른 원인, vmdb.lock 새 모드 grant-reconcile 과 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F96-H",
            # 2026-12-21: 민원 포털(civil-petition) DB 서버 db01 에서 이관 자료 중복 대조 작업(유닛 legacy-import-match)이 작업자 200 으로 PostgreSQL 연결 자리를 다 써 두 WAS 풀이 새 연결을 열지 못하고 포털 요청의 큰 몫이 5xx(트랜잭션 밖 경로는 503)(GitHub 2026-10-06 재구성, F86-R 과 같은 증상 다른 원인, vmdb.workload 새 모드 slot-fill 과 첫 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F86-H",
            # 2026-12-21: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 F86-H 와 같은 이관 자료 중복 대조 작업(유닛 legacy-import-match)이 작업자 200 으로 PostgreSQL 연결 자리를 다 써 두 WAS 풀이 새 연결을 열지 못하고 포털 요청의 큰 몫이 5xx(트랜잭션 밖 경로는 503)(GitHub 2026-10-06 재구성, F86-H 의 S 판, vmdb.workload slot-fill 둘째 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F86-P",
            # 2026-12-22: 민원 포털(civil-petition) 웹 서버 web01 에서 운영자가 Apache 균형기 줄에 failonstatus=404 forcerecovery=Off 를 넣어 앱의 정상 404 마다 WAS 가 30초씩 빠지고 둘 다 빠진 동안 웹 서버가 포털 요청에 바로 503(Spreedly 2022-03-28 재구성, F94-R 의 T 판, vm.service 기존 동작 config 에 web01 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F94-P",
            # 2026-12-22: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 점검 중 다른 작업 유닛을 멈추려다 sudo systemctl stop postgresql@16-main 을 쳐 포털이 쓰는 PostgreSQL 을 멈추고 두 WAS 가 연결 거부로 5xx(GitLab.com 2024-09-03 재구성, F80-H 의 S 판, vm.service 기존 동작 stop 에 dbsvr01 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F80-Q",
            # 2026-12-23: SMS 전용 민원 포털(civil-petition-sms) 웹 서버 websvr01 에서 운영자가 Apache /petition/ 프록시 대상을 두 WAS 균형기에서 업무망의 서버 없는 주소 192.168.131.10:8080 으로 바꿔 재시작해 포털 요청이 모두 websvr01 의 503(GitHub 2026-03-05 재구성, F39-P 의 S 판, vm.service 기존 동작 config 에 websvr01 계약). 새 후보, 설계 강도 1단 고정 evaluation.
            "F39-Q",
        }
        catalog = json.loads((ROOT / "catalog.json").read_text())
        actual = {row["id"] for row in catalog["scenarios"] if compiler.compile_plan(row["slug"])["live_allowed"]}
        self.assertEqual(actual, expected)
        plan = compiler.compile_plan("f12-h-pod-cpu-network-lookalike")
        self.assertTrue(plan["live_allowed"])
        self.assertEqual(plan["profile_instances"][0]["location_id"], "commerce-namespace")

    def test_f04r_uses_exact_live_contracts(self) -> None:
        # F02-P dropped out of this test on 2026-07-27: it is parked (no food
        # query rides idx_menus_category, so the DDL drop injures nothing), and
        # a parked scenario must not compile to a live plan. Its executor
        # contract is still guarded — see the parked-archive assertion in
        # test_data_network_executor_foundations.py.
        cases = [
            ("f04-r-commerce-shipping-consumer-stop", "kafka.control", kafka_control, "commerce-namespace"),
        ]
        for slug, profile_id, module, location_id in cases:
            plan = compiler.compile_plan(slug)
            self.assertTrue(plan["live_allowed"])
            instance = next(row for row in plan["profile_instances"] if row["profile_id"] == profile_id)
            self.assertEqual(instance["location_id"], location_id)
            self.assertEqual(instance["parameters"], module.CONTRACTS[plan["scenario"]["id"]])
            module.validate(plan["scenario"]["id"], instance["parameters"], self.profiles[profile_id])

    def test_new_adaptive_profiles_accept_only_predeclared_levels(self) -> None:
        cases = [
            # 2026-08-09: host.stress 사례를 F09-R 에서 F10-H 로 옮겼다. F09-R 이 파킹되어
            # live_allowed 가 False 가 됐기 때문이고, 이 테스트가 보려는 것은 시나리오가
            # 아니라 "사다리 레벨이 사전 선언된 것만 통과하는가"이므로 같은 프로파일을
            # 쓰는 라이브 3단 시나리오면 목적이 유지된다.
            # 2026-08-20: F11-R·F10-H 가 pin 단으로 고정 승격됐다. 라이브 3단 사다리로
            # 남은 것은 F10-P(미pin) 하나라 그리로 옮긴다. load.north_south 에는 더 이상
            # 사다리가 없어 그 사례는 뺀다.
            # 2026-10-08: F10-P 가 폐기(정상 녹화 없음, 사용자 결정)돼 라이브 host.stress 사다리가
            # 하나도 남지 않았다. 이 테스트가 보는 것은 사다리 레벨 검증이고 그 계약은 파킹 뒤에도
            # 그대로 컴파일되므로 F10-P 를 두고, 라이브 여부만 현재 상태(False)로 맞춘다.
            ("f10-p-oracle-io-saturation", "host.stress", host_stress, False),
        ]
        for slug, profile_id, module, expected_live in cases:
            plan = compiler.compile_plan(slug)
            instance = next(
                row for row in plan["profile_instances"] if row["profile_id"] == profile_id
            )
            self.assertEqual(len(instance["approved_levels"]), 3)
            self.assertEqual(plan["live_allowed"], expected_live)
            if module is not None:
                for level in instance["approved_levels"]:
                    module.validate(plan["scenario"]["id"], level["parameters"], self.profiles[profile_id])


    def _db_workload_plan(self) -> dict:
        """F02-H는 아직 db.workload에 묶여 있지 않다(판정 계약은 실측 후 별건).

        그래서 `compile_plan`으로는 이 프로파일 인스턴스를 얻을 수 없다. 실행기가
        받는 것과 같은 모양의 계획을 계약 표에서 직접 만든다 — 검증 대상은 계획
        컴파일러가 아니라 실행기 자신이다.
        """
        scenario_id = "F02-H"
        return {
            "scenario": {"id": scenario_id},
            "profile_instances": [
                {
                    "profile_id": "db.workload",
                    "parameters": dict(db_workload.CONTRACTS[scenario_id]),
                }
            ],
        }

    def test_db_workload_contract_matches_the_approved_profile(self) -> None:
        # 실행기 표와 레지스트리가 갈라지면 주입은 승인되지 않은 값으로 나간다.
        profile = self.profiles["db.workload"]
        self.assertTrue(profile["live_supported"])
        self.assertEqual(
            sorted(profile["parameter_contract"]["allowed_scenarios"]),
            sorted(db_workload.CONTRACTS),
        )
        for scenario_id, contract in db_workload.CONTRACTS.items():
            self.assertEqual(profile["scenario_parameters"][scenario_id], contract)

    def test_db_workload_scan_never_confesses_the_injection(self) -> None:
        # G6/L2. 세 축이 전부 자연 분포 안에 있어야 한다(2026-07-27 캡처 실측).
        plan = self._db_workload_plan()
        params = plan["profile_instances"][0]["parameters"]
        argv, stdin = db_workload.build_invocation(plan, "run")
        script = stdin.decode()

        # ① 세션 신원이 실제 앱과 같아야 한다 — 시나리오 이름이 새면 그 자체가 정답이다.
        self.assertEqual(params["client_identity"], "PostgreSQL JDBC Driver")
        for fragment in db_workload.FORBIDDEN_IDENTITY_FRAGMENTS:
            with self.assertRaises(ExecutorError):
                db_workload.validate(
                    "F02-H", dict(params, client_identity=f"batch-{fragment}-job"), {}
                )

        # ② 주기 대기는 클라이언트측이어야 한다. 서버측 pg_sleep은 실운영에 없는
        #    PgSleep 대기를 남겨 주입을 혼자 식별시킨다.
        self.assertNotIn("pg_sleep", script.lower())
        self.assertIn('sleep "\\$PERIOD"', script)

        # ③ 질의문이 파드 argv에 실리면 노드 프로세스 수집기가 그대로 캡처한다.
        #    SQL은 env(SCAN_SQL)로만 들어가고, 러너 argv에도 완성된 SELECT는 없다.
        self.assertIn("SCAN_SQL", script)
        self.assertNotIn("SELECT count(*)", " ".join(argv))
        self.assertNotIn("payment_logs;", " ".join(argv))

    def test_db_workload_stays_read_only_and_inside_the_cluster(self) -> None:
        plan = self._db_workload_plan()
        params = plan["profile_instances"][0]["parameters"]
        script = db_workload.build_invocation(plan, "run")[1].decode()

        # 읽기 전용은 선언이 아니라 서버측 강제여야 한다. 업무 테이블 쓰기·잠금은
        # F02-H 설계의 명시 금지이고, 잠금은 db.lock의 표면이라 겹치면 원인이 갈리지 않는다.
        self.assertIn("default_transaction_read_only = on", script)
        self.assertIn("statement_timeout", script)
        for banned in ("LOCK TABLE", "FOR UPDATE", "INSERT ", "UPDATE ", "DELETE "):
            self.assertNotIn(banned, script)

        # 정리는 파드 삭제여야 한다. 신원이 앱과 같아졌으므로 이름으로 쏘는
        # pg_terminate_backend는 실 서비스 세션을 죽인다(db.lock이 먼저 배운 것).
        self.assertNotIn("pg_terminate_backend", script)
        self.assertIn("delete pod", script)

        # 클러스터 밖에서 붙으면 client_addr이 tb-runner의 NAT 주소로 드러난다.
        with self.assertRaises(ExecutorError):
            db_workload.validate("F02-H", dict(params, access="tb-runner"), {})

    def test_db_workload_period_is_a_range_not_an_equality(self) -> None:
        # 사다리가 단마다 주기를 바꾼다. 동일성으로만 검증하면 기본값 아닌 단이
        # 통째로 거부된다(배치 #12의 재발 형태).
        params = dict(db_workload.CONTRACTS["F02-H"])
        for good in (db_workload.MIN_PERIOD_SECONDS, 2, 5, db_workload.MAX_PERIOD_SECONDS):
            db_workload.validate("F02-H", dict(params, period_seconds=good), {})
        for bad in (0, -1, db_workload.MAX_PERIOD_SECONDS + 1, "10", 10.0, True, None):
            with self.assertRaises(ExecutorError):
                db_workload.validate("F02-H", dict(params, period_seconds=bad), {})
        # 나머지 키는 여전히 동일성이다 — 대상이 조용히 바뀌면 안 된다.
        for drift in ("table", "schema", "namespace", "db_pod"):
            with self.assertRaises(ExecutorError):
                db_workload.validate("F02-H", dict(params, **{drift: "somewhere-else"}), {})

    def test_db_workload_refuses_unlisted_scenarios_and_modes(self) -> None:
        params = dict(db_workload.CONTRACTS["F02-H"])
        with self.assertRaises(ExecutorError):
            db_workload.validate("F03-P", params, {})
        with self.assertRaises(ExecutorError):
            db_workload.validate("F02-H", dict(params, mode="occupy"), {})
        with self.assertRaises(ExecutorError):
            db_workload.validate("F02-H", dict(params, engine="mysql"), {})
        # 레지스트리가 막으면 실행기도 막아야 한다.
        with self.assertRaises(ExecutorError):
            db_workload.validate(
                "F02-H", params, {"parameter_contract": {"allowed_scenarios": ["F09-Z"]}}
            )


class NodeGuardTests(unittest.TestCase):
    """executor_common guard: the timer a node executor arms on the node so that the node undoes
    the change by itself when cleanup never comes (U8, after F80-R-run-bad63a76)."""

    common = sys.modules["executor_common"]

    def _guard(self, env: dict[str, str], *args: str) -> subprocess.CompletedProcess:
        import shlex

        preamble = ("set -- " + " ".join(shlex.quote(a) for a in args) + "\n").encode()
        return subprocess.run(["bash", "-s"], input=preamble + self.common.GUARD_PROGRAM,
                              env={**os.environ, **env}, capture_output=True, timeout=60)

    @staticmethod
    def _state(tmp: Path) -> list[str]:
        return sorted(x.name for x in (tmp / "state").iterdir())

    def test_arm_postpone_disarm_and_a_second_disarm(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = node_guard_fakes.install(tmp)
            body = f"echo undone >>{tmp}/undone"
            done = self._guard(env, "arm", "nightly", "1800", body, "/var/x/out.bin", "/var/x")
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(len(node_guard_fakes.timers(env)), 1)
            [start] = node_guard_fakes.starts(env, "nightly")
            self.assertEqual((start["seconds"], start["props"]), ("1800", "AccuracySec=1s RemainAfterElapse=no"))
            undo = tmp / "state" / "nightly.undo"
            self.assertTrue(node_guard_fakes.launches(env, "nightly"))
            self.assertEqual(undo.stat().st_mode & 0o777, 0o700)
            self.assertEqual((tmp / "state").stat().st_mode & 0o777, 0o700)
            self.assertEqual(undo.read_text().splitlines()[:3], ["#!/bin/bash", "set -euo pipefail", body])
            unit, due, rule = node_guard_fakes.unit_record(env, "nightly")
            self.assertEqual(unit, start["unit"])
            rule = Path(rule)
            self.assertEqual(rule.read_text().splitlines(),
                             ["r! /var/x/out.bin", "r! /var/x", f"r! {undo}", f"r! {tmp / 'state' / 'nightly.unit'}", f"r! {rule}"])
            # cleanup on time: far from the deadline, postpone changes nothing (no journal line).
            self.assertEqual(self._guard(env, "postpone", "nightly", "960").returncode, 0)
            self.assertEqual(node_guard_fakes.armed_seconds(env, "nightly"), [1800])
            # cleanup late: fewer seconds left than the hold, so the timer restarts under a fresh name.
            (tmp / "state" / "nightly.unit").write_text(f"{unit} {int(due) - 1700} {rule}\n")
            self.assertEqual(self._guard(env, "postpone", "nightly", "960").returncode, 0)
            self.assertEqual(node_guard_fakes.armed_seconds(env, "nightly"), [1800, 960])
            self.assertEqual(len(node_guard_fakes.timers(env)), 1)
            later = node_guard_fakes.unit_record(env, "nightly")
            self.assertNotEqual(later[0], unit)
            self.assertEqual(later[2], str(rule))
            self.assertTrue(undo.exists())
            # cleanup undid the change itself: no timer, no undo, no boot rule; nothing ran.
            done = self._guard(env, "disarm", "nightly")
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(node_guard_fakes.timers(env), [])
            self.assertEqual(self._state(tmp), [])
            self.assertEqual(list((tmp / "tmpfiles.d").iterdir()), [])
            self.assertFalse((tmp / "undone").exists())
            # A retried cleanup: postpone arms nothing without an undo, disarm is a no-op.
            self.assertEqual(self._guard(env, "postpone", "nightly", "960").returncode, 0)
            self.assertEqual(node_guard_fakes.armed_seconds(env, "nightly"), [1800, 960])
            self.assertEqual(self._guard(env, "disarm", "nightly").returncode, 0)
            self.assertEqual(node_guard_fakes.timers(env), [])

    def test_the_timer_undoes_by_itself_once_and_cleanup_hears_of_it(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = node_guard_fakes.install(tmp)
            body = f"echo undone >>{tmp}/undone"
            self.assertEqual(self._guard(env, "arm", "nightly", "1800", body).returncode, 0)
            fired = node_guard_fakes.fire(env, "nightly")
            self.assertEqual(fired.returncode, 0, fired.stderr)
            self.assertEqual((tmp / "undone").read_text(), "undone\n")
            # The undo leaves only the time it ran; its own file, the unit record and the boot rule are gone.
            self.assertEqual(self._state(tmp), ["nightly.expired"])
            self.assertRegex((tmp / "state" / "nightly.expired").read_text(), r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\n$")
            self.assertEqual(list((tmp / "tmpfiles.d").iterdir()), [])
            # A late cleanup postpones nothing (the undo is gone) and its disarm reports the expiry.
            self.assertEqual(self._guard(env, "postpone", "nightly", "960").returncode, 0)
            self.assertEqual(node_guard_fakes.timers(env), [])
            done = self._guard(env, "disarm", "nightly")
            self.assertEqual(done.returncode, 0)
            self.assertIn(b"the node undid the change by itself at ", done.stderr)
            self.assertEqual(self._state(tmp), [])

    def test_rearm_replaces_a_stale_timer_and_waits_for_a_running_undo(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = node_guard_fakes.install(tmp)
            self.assertEqual(self._guard(env, "arm", "nightly", "1800", "true").returncode, 0)
            stale, _, stale_rule = node_guard_fakes.unit_record(env, "nightly")
            done = self._guard(env, "arm", "nightly", "2400", "true")
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(node_guard_fakes.armed_seconds(env, "nightly"), [1800, 2400])
            self.assertEqual(len(node_guard_fakes.timers(env)), 1)
            # The stale timer is stopped and its boot rule dropped before the new one starts.
            calls = node_guard_fakes.calls(env)
            fresh = node_guard_fakes.starts(env, "nightly")[1]["unit"]
            self.assertLess(calls.index(f"ctl stop {stale}.timer"),
                            next(i for i, c in enumerate(calls) if c.startswith(f"run {fresh} ")))
            self.assertFalse(Path(stale_rule).exists())
            self.assertEqual(len(list((tmp / "tmpfiles.d").iterdir())), 1)
            # Whoever holds the job's lock (an undo under way, another guard call) is waited for; one
            # that never lets go stops arm and disarm, which fail rather than run beside it.
            (tmp / "locks").mkdir(exist_ok=True)
            holder = subprocess.Popen(["flock", "-o", str(tmp / "locks" / "nightly.lock"), "sleep", "30"])  # -o: only flock holds it
            try:
                time_limit = dict(env, OPSJOB_LOCK_WAIT="1")
                for _ in range(50):
                    if subprocess.run(["flock", "-n", str(tmp / "locks" / "nightly.lock"), "true"]).returncode:
                        break
                    import time as _t
                    _t.sleep(0.1)
                for args in (("disarm", "nightly"), ("arm", "nightly", "1800", "true"), ("postpone", "nightly", "960")):
                    stuck = self._guard(time_limit, *args)
                    self.assertNotEqual(stuck.returncode, 0)
                    self.assertIn(b"guard: nightly is busy after 1s", stuck.stderr)
                self.assertEqual(node_guard_fakes.timers(env), [f"{fresh}.timer"])
            finally:
                holder.kill()
                holder.wait(timeout=10)

    def test_a_failed_undo_keeps_the_boot_rule_and_late_cleanup_reports_it(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = node_guard_fakes.install(tmp)
            self.assertEqual(self._guard(env, "arm", "nightly", "1800", "false", "/var/x/out.bin").returncode, 0)
            unit, due, rule = node_guard_fakes.unit_record(env, "nightly")
            fired = node_guard_fakes.fire(env, "nightly")
            self.assertNotEqual(fired.returncode, 0)
            # Nothing claims an expiry that did not finish; a reboot or a person can still finish it.
            self.assertEqual(self._state(tmp), ["nightly.undo", "nightly.unit"])
            self.assertEqual(len(list((tmp / "tmpfiles.d").iterdir())), 1)
            (tmp / "systemd" / f"{unit}.service.failed").touch()
            # The real cleanup order: a late postpone (the deadline has passed) gets there first and says
            # it, before its reset-failed clears the state; disarm then has nothing more to say.
            (tmp / "state" / "nightly.unit").write_text(f"{unit} {int(due) - 1800} {rule}\n")
            late = self._guard(env, "postpone", "nightly", "960")
            self.assertEqual(late.returncode, 0)
            self.assertIn(f"{unit}.service failed; cleanup undoes the change itself".encode(), late.stderr)
            self.assertFalse((tmp / "systemd" / f"{unit}.service.failed").exists())
            done = self._guard(env, "disarm", "nightly")
            self.assertEqual(done.returncode, 0)
            self.assertNotIn(b"by itself at", done.stderr)
            self.assertEqual(self._state(tmp), [])
            self.assertEqual(list((tmp / "tmpfiles.d").iterdir()), [])

    def _fires_during_stop(self, tmp: Path, env: dict[str, str]) -> tuple[dict[str, str], Path]:
        """systemctl as PID 1 does it when the deadline passes just as a guard call stops the timer:
        the timer has already started its service, which stopping the timer does not stop. The old
        timer's command runs in the background, its rc and output kept for the test."""
        wrap = tmp / "ctl-wrap"
        out = tmp / "fired"
        wrap.write_text(f"""#!/usr/bin/env bash
if [[ "$1" == stop && "$2" == *.timer && ! -e {out}.rc ]]; then
  mapfile -t argv <"$FAKE_SYSTEMD/$2"
  # PID 1 starts the service, so it shares no descriptor (the guard's lock) with this caller.
  ( exec 9>&-; "${{argv[@]}}" >{out}.out 2>{out}.err; echo $? >{out}.rc.tmp; mv {out}.rc.tmp {out}.rc ) &
  sleep 0.3
fi
exec {env['OPSJOB_SYSTEMCTL']} "$@"
""")
        wrap.chmod(0o755)
        return dict(env, OPSJOB_SYSTEMCTL=str(wrap)), out

    @staticmethod
    def _wait_rc(out: Path) -> int:
        import time as _t
        for _ in range(200):
            if (out.parent / f"{out.name}.rc").exists():
                return int((out.parent / f"{out.name}.rc").read_text())
            _t.sleep(0.05)
        raise AssertionError("the fired undo never finished")

    def test_a_timer_that_fires_while_postpone_stops_it_leaves_no_orphan(self) -> None:
        # 2026-11-09 review, reproduced: the timer fired between postpone's check and its stop. postpone
        # then armed a new timer, the old undo removed the new record on its way out, disarm could not
        # see the new timer, and 960s later it failed with "/bin/bash: .../soak.undo: No such file or
        # directory" in the node's journal (forwarded to 119).
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = node_guard_fakes.install(tmp)
            body = f"echo undone >>{tmp}/undone"
            self.assertEqual(self._guard(env, "arm", "soak", "1800", body).returncode, 0)
            unit, due, rule = node_guard_fakes.unit_record(env, "soak")
            (tmp / "state" / "soak.unit").write_text(f"{unit} {int(due) - 1700} {rule}\n")
            racing, out = self._fires_during_stop(tmp, env)
            late = self._guard(racing, "postpone", "soak", "960")
            self.assertEqual(late.returncode, 0, late.stderr)
            # The old undo waited for the lock, saw it was no longer the armed unit and left quietly.
            self.assertEqual(self._wait_rc(out), 0)
            self.assertEqual((tmp / "fired.err").read_text(), "")
            self.assertFalse((tmp / "undone").exists())
            self.assertEqual(node_guard_fakes.armed_seconds(env, "soak"), [1800, 960])
            fresh = node_guard_fakes.unit_record(env, "soak")[0]
            self.assertEqual(node_guard_fakes.timers(env), [f"{fresh}.timer"])
            # cleanup finishes: disarm sees the new timer and stops it; nothing is left to fire.
            self.assertEqual(self._guard(env, "disarm", "soak").returncode, 0)
            self.assertEqual(node_guard_fakes.timers(env), [])
            self.assertEqual(self._state(tmp), [])

    def test_a_timer_that_fires_while_disarm_stops_it_does_nothing_and_says_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = node_guard_fakes.install(tmp)
            body = f"echo undone >>{tmp}/undone"
            self.assertEqual(self._guard(env, "arm", "soak", "1800", body).returncode, 0)
            racing, out = self._fires_during_stop(tmp, env)
            done = self._guard(racing, "disarm", "soak")
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(self._wait_rc(out), 0)
            self.assertEqual((tmp / "fired.err").read_text(), "")
            self.assertFalse((tmp / "undone").exists())
            self.assertEqual(node_guard_fakes.timers(env), [])
            self.assertEqual(self._state(tmp), [])

    def test_an_undo_that_wins_the_lock_runs_once_and_postpone_then_does_nothing(self) -> None:
        # The other order: the timer's undo takes the lock first. It does the job, and the postpone
        # behind it finds no undo left and arms nothing.
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = node_guard_fakes.install(tmp)
            body = f"echo undone >>{tmp}/undone; sleep 1"
            self.assertEqual(self._guard(env, "arm", "soak", "1800", body).returncode, 0)
            unit, due, rule = node_guard_fakes.unit_record(env, "soak")
            (tmp / "state" / "soak.unit").write_text(f"{unit} {int(due) - 1700} {rule}\n")
            argv = node_guard_fakes.command(env, "soak")
            undo = subprocess.Popen(argv, env={**os.environ, **env}, stderr=subprocess.PIPE)
            import time as _t
            for _ in range(50):
                if (tmp / "undone").exists():
                    break
                _t.sleep(0.05)
            late = self._guard(env, "postpone", "soak", "960")
            self.assertEqual(undo.wait(timeout=30), 0)
            self.assertEqual(undo.stderr.read(), b"")
            undo.stderr.close()
            self.assertEqual(late.returncode, 0, late.stderr)
            self.assertEqual((tmp / "undone").read_text(), "undone\n")
            self.assertEqual(node_guard_fakes.armed_seconds(env, "soak"), [1800])
            self.assertEqual(self._state(tmp), ["soak.expired"])

    def test_lock_and_state_directories_are_closed_to_others(self) -> None:
        # Both hold file names that carry the job's name (oradata-backup, the chain), so only root reads them.
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = node_guard_fakes.install(tmp)
            (tmp / "locks").mkdir(mode=0o755)
            self.assertEqual(self._guard(env, "arm", "nightly", "1800", "true").returncode, 0)
            self.assertEqual((tmp / "locks").stat().st_mode & 0o777, 0o700)
            self.assertEqual((tmp / "state").stat().st_mode & 0o777, 0o700)
            (tmp / "locks").chmod(0o755)
            self.assertEqual(self._guard(env, "disarm", "nightly").returncode, 0)
            self.assertEqual((tmp / "locks").stat().st_mode & 0o777, 0o700)

    def test_an_undo_that_cannot_get_the_lock_fails_loudly_instead_of_waiting_forever(self) -> None:
        # 2026-11-09 review: a leaked lock left launchers waiting in `flock 9` for good. Now the undo
        # gives up after the launch wait, fails (the unit fails, the next guard call reports it) and
        # leaves its files for cleanup or the next boot; the message names no job.
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = dict(node_guard_fakes.install(tmp), OPSJOB_LAUNCH_WAIT="1")
            self.assertEqual(self._guard(env, "arm", "nightly", "1800", f"echo undone >>{tmp}/undone").returncode, 0)
            self.assertTrue(node_guard_fakes.launches(env, "nightly"))
            holder = subprocess.Popen(["flock", "-o", str(tmp / "locks" / "nightly.lock"), "sleep", "30"])  # -o: only flock holds it
            try:
                for _ in range(50):
                    if subprocess.run(["flock", "-n", str(tmp / "locks" / "nightly.lock"), "true"]).returncode:
                        break
                    import time as _t
                    _t.sleep(0.1)
                fired = node_guard_fakes.fire(env, "nightly")
            finally:
                holder.kill()
                holder.wait(timeout=10)
            self.assertEqual(fired.returncode, 1)
            self.assertEqual(fired.stderr, b"lock busy after 1s\n")
            self.assertFalse((tmp / "undone").exists())
            self.assertEqual(self._state(tmp), ["nightly.undo", "nightly.unit"])

    def test_guarded_bodies_keep_the_failure_trace_and_their_line_numbers(self) -> None:
        # The deadline rides on the `set -euo pipefail` line: the shebang stays first, so the
        # executor's failure trace (with_failure_trace) still applies, and no line is added, so the
        # line it reports is the source line.
        for slug, module in (("f80-r-banking-oradata-backup-zstd-exhausts-node-memory", host_job),
                             ("f44-r-food-node-firewall-allowlist-omits-order", host_firewall)):
            with self.subTest(executor=module.PROFILE_ID):
                plan = compiler.compile_plan(slug)
                _, stdin = module.build_invocation(plan, "run")
                self.assertTrue(stdin.startswith(b"#!/usr/bin/env bash\n"))
                self.assertEqual(stdin.count(b"\n"), module.SCRIPT.count(b"\n"))
                expiry = self.common.guard_expiry_seconds(plan)
                self.assertEqual(stdin.split(b"\n")[1], f"set -euo pipefail; expire_after={expiry} guard_hold=960".encode())
                self.assertNotEqual(self.common.with_failure_trace(stdin), stdin)
        with self.assertRaises(ExecutorError):
            self.common.with_guard_values(b"set -euo pipefail\n", {})

    def test_arm_refuses_a_bad_deadline_or_boot_path(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = node_guard_fakes.install(tmp)
            for args in (("0", "true"), ("12m", "true"), ("1800", "true", "relative/path"), ("1800", "true", "/a b")):
                with self.subTest(args=args):
                    done = self._guard(env, "arm", "nightly", *args)
                    self.assertNotEqual(done.returncode, 0)
                    self.assertEqual(node_guard_fakes.timers(env), [])
            self.assertNotEqual(self._guard(env, "fire", "nightly").returncode, 0)

    def test_fixed_names_hide_only_the_random_parts_of_an_undo(self) -> None:
        # 2026-11-12: a boot rule name run-r...45080829... failed a check that the undo names no port
        # 8082. Only the sandbox root and whole run-r<32 hex> names become fixed words; the same number
        # or word written anywhere else stays, so an undo that does name it still fails the check.
        root = Path("/tmp/eth0-8082")
        name = "run-r" + "45080829" * 4
        text = f"rm -f {root}/tmpfiles.d/{name}.conf {root}/state/j.unit\ntc filter add dev eth0 dport 8082\n"
        self.assertEqual(node_guard_fakes.fixed_names(text, root),
                         "rm -f {root}/tmpfiles.d/run-r{name}.conf {root}/state/j.unit\n"
                         "tc filter add dev eth0 dport 8082\n")
        # A name that is not exactly 32 hex digits is not a guard name and stays as written.
        for odd in ("run-r" + "8082" * 7, "run-r" + "8082" * 9, "run-r" + "8082" * 7 + "8g82"):
            self.assertEqual(node_guard_fakes.fixed_names(odd, root), odd)
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = node_guard_fakes.install(tmp)
            self.assertEqual(self._guard(env, "arm", "nightly", "1800", "true").returncode, 0)
            undo = node_guard_fakes.fixed_names((tmp / "state" / "nightly.undo").read_text(), tmp)
            self.assertEqual(undo.splitlines(), ["#!/bin/bash", "set -euo pipefail", "true",
                                                 *node_guard_fakes.undo_tail("nightly")])

    def test_the_journal_trace_names_nothing(self) -> None:
        # Design principle 8: the expiry timer is a tool trace no real incident leaves, so what the
        # node's journal (forwarded to 119) shows of it is only the generic systemd-run form.
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = node_guard_fakes.install(tmp)
            for job in ("oradata-backup", "restaurant-api-in", "burnin"):
                self.assertEqual(self._guard(env, "arm", job, "1800", "true").returncode, 0)
                (tmp / "state" / f"{job}.unit").write_text(
                    " ".join([node_guard_fakes.unit_record(env, job)[0], "0", node_guard_fakes.unit_record(env, job)[2]]) + "\n")
                self.assertEqual(self._guard(env, "postpone", job, "960").returncode, 0)
                self.assertEqual(node_guard_fakes.armed_seconds(env, job), [1800, 960])
                self.assertEqual(node_guard_fakes.journal_words(env, job), [])
                rule = Path(node_guard_fakes.unit_record(env, job)[2]).name
                self.assertRegex(rule, r"^run-r[0-9a-f]{32}\.conf$")
            # The program itself passes an empty description and never a unit name of its own making.
            program = self.common.GUARD_PROGRAM.decode()
            self.assertIn("--description= ", program)
            self.assertEqual(program.count("--unit="), 1)
            self.assertIn('--unit="$g_unit"', program)
            # Callers hand the guard no wording: arm takes the job, the deadline, the undo and paths only.
            for name in ("host_job_executor.py", "host_firewall_executor.py", "host_stress_executor.py"):
                source = (PROFILES / name).read_text()
                self.assertNotIn("expiry", source)
                calls = re.findall(r'(?:node_guard arm|guard_arm) [^\n]*', source)
                self.assertTrue(calls, name)
                for call in calls:
                    self.assertRegex(call, r'^(?:node_guard arm "\$(?:unit|gjob)" "\$expire_after" "\$undo"|guard_arm "\$job" "\$expire_after" "\$@"; \})')

    def test_deadline_follows_the_runner_limit_plus_margin(self) -> None:
        f80 = compiler.compile_plan("f80-r-banking-oradata-backup-zstd-exhausts-node-memory")
        f72 = compiler.compile_plan("f72-r-banking-node-firewall-omits-oracle-app-clients")
        self.assertEqual(self.common.guard_expiry_seconds(f80), 20 * 60 + 600)
        self.assertEqual(self.common.guard_expiry_seconds(f72), 30 * 60 + 600)
        # The runner's own default when a plan states no limit (rca-scenario-runner controller: 1200).
        self.assertEqual(self.common.guard_expiry_seconds({"scenario": {"id": "X"}}), 1200 + 600)
        self.assertEqual(self.common.guard_stdin_line(f80), b"expire_after=1800 guard_hold=960\n")
        # The hold outlasts one executor call (execute() bounds it at 900s).
        self.assertGreater(self.common.GUARD_CLEANUP_HOLD_SECONDS, 900)
        for bad in ("10x", "-5m", True, 0):
            with self.subTest(bad=bad):
                with self.assertRaises(ExecutorError):
                    self.common.guard_expiry_seconds({"controller": {"runtime": {"max_injection_duration": bad}}})

    def test_names_on_the_node_are_neutral(self) -> None:
        # The guard's units, files and descriptions reach the node's journal (forwarded to 119).
        for raw in self.common.GUARD_PROGRAM.decode().splitlines():
            for word in ("lucida", "scenario", "testbed", "rca", "inject"):
                self.assertNotIn(word, raw.lower())

    # Every profile whose plan runs it on a cluster node must arm the guard, or be listed here with the
    # reason it cannot. The node set comes from the compiled plans (location.node or a node address),
    # not from strings in the executor, so a new node executor (for example the network injector,
    # once its location resolves) cannot land without one or the other.
    CLUSTER_NODES = {"192.168.122.77", "192.168.122.184", "192.168.122.11", "192.168.122.14"}
    NO_NODE_UNDO = {
        # The change is the removal of images the node held. Undoing it on the node needs a copy of
        # the images on the node (about 670 MB for F52-R), written at the injection; that would add a
        # disk write and an export process to the recording (decided 2026-11-09: left as it is). The
        # node stays Ready, so the runner's cleanup can always reach it.
        "host.image",
        # civil-petition companion load (design spec-testbed-vm-3tier.md 6-1: no node change). k6 ends by
        # itself at its duration and its unit unloads; the load generator sends nothing to 119.
        "vmload.north_south",
    }
    # 66's executors reach the hypervisor through a forced-command account that takes no bash, so the
    # guard lives in the helper installed there (design 6-1 "U8 시험과의 연결"). Their arm check reads the
    # helper's source, built from GUARD_FUNCTIONS (civil-petition/deploy/hypervisor/build.py).
    HYPERVISOR_HELPER_EXECUTORS = {"vmlink.state", "vmlink.qdisc"}
    # Runs from tb-ops through the cluster API and reaches a node only on the side.
    NODE_SIDE_ONLY = {
        # The change is the Deployment's image (cluster API); the node only gains one extra image.
        "k8s.image",
    }
    # Node executors that no catalog scenario uses yet, with a sample contract in their own shape.
    UNUSED_NODE_EXECUTORS = {
        # N1: delay and loss on a node's pod overlay device; scenarios come with N4.
        "network.fault": ("N1-GUARD", {
            "host": "192.168.122.184", "node": "tb-w1", "device": "flannel.1",
            "delay_ms": 100, "jitter_ms": 0, "loss_percent": 0,
            "rules": [{"dst": "10.244.1.0/24", "protocol": "tcp", "dport": 8082}],
        }),
        # civil-petition VM executors (v4 T4S): scenarios are designed with the user (design 7).
        "vmlink.qdisc": ("T4-GUARD", {"host": "192.168.122.1", "node": "pve66", "vmid": 203, "net": "net0",
                                      "delay_ms": 100, "jitter_ms": 0, "loss_percent": 0, "rate_kbit": 0}),
        "router.resource": ("T4-GUARD", {"host": "192.168.127.2", "node": "rt-core01", "mode": "cpu",
                                         "cpu_workers": 2, "entries": 0, "runtime_seconds": 300}),
        "vmhost.firewall": ("T4-GUARD", {"host": "192.168.127.21", "node": "web01", "table": "web-guard",
                                         "rules": [{"hook": "output", "proto": "tcp", "dst": "192.168.125.0/24",
                                                    "dport": 8080, "verdict": "drop"}], "log_prefix": ""}),
        "vmload.north_south": ("T4-GUARD", {"host": "192.168.127.10", "node": "loadgen", "unit": "surge-check",
                                            "target_rps": 60, "duration_seconds": 600, "seed": 7}),
    }
    # The same executors on the S testbed's places (civil-petition-sms, spec-testbed-sms-only.md 7-1, ST4): S has no
    # router and no 66-side executor, so only the server, database and load generator executors have S samples.
    UNUSED_NODE_EXECUTORS_S = {
        "vmhost.stress": ("ST4-GUARD", {"host": "192.168.133.21", "node": "wassvr01", "mode": "cpu", "cpu_workers": 2,
                                        "mib": 0, "target_dir": "-", "watermark_percent": 0, "reserve_mib": 0,
                                        "runtime_seconds": 300}),
        "vmhost.job": ("ST4-GUARD", {"host": "192.168.133.31", "node": "dbsvr01", "unit": "nightly-archive",
                                     "description": "Nightly archive", "source_dir": "/var/log",
                                     "output_dir": "/pgdata", "level": 6, "nice": 10, "runtime_seconds": 600,
                                     "min_free_mib": 2048}),
        "vmhost.firewall": ("ST4-GUARD", {"host": "192.168.133.11", "node": "websvr01", "table": "web-guard",
                                          "rules": [{"hook": "output", "proto": "tcp", "dst": "192.168.131.21/32",
                                                     "dport": 8080, "verdict": "drop"}], "log_prefix": ""}),
        "vm.service": ("ST4-GUARD", {"host": "192.168.133.21", "node": "wassvr01", "unit": "tomcat10", "action": "stop",
                                     "file": "-", "match": "-", "replace": "-", "release": "-", "release_sha256": "-"}),
        "vmdb.lock": ("ST4-GUARD", {"host": "192.168.133.31", "node": "dbsvr01", "unit": "table-maintenance",
                                    "description": "Table maintenance", "app_name": "maint", "table": "petition",
                                    "lock_mode": "ACCESS EXCLUSIVE", "runtime_seconds": 300}),
        "vmdb.workload": ("ST4-GUARD", {"host": "192.168.133.31", "node": "dbsvr01", "unit": "monthly-report",
                                        "description": "Monthly report", "app_name": "report",
                                        "statement": "petition-title-scan", "sessions": 4, "runtime_seconds": 300}),
        "vmload.north_south": ("ST4-GUARD", {"host": "192.168.133.10", "node": "loadgen", "unit": "surge-check",
                                             "target_rps": 60, "duration_seconds": 600, "seed": 7}),
    }
    # Sample contracts of node executors a scenario uses now (the catalog check covers their guard); the VM executor
    # tests still vary these samples. router.config: F72-P since 2026-11-25.
    USED_NODE_SAMPLES = {
        "router.config": ("T4-GUARD", {"host": "192.168.127.2", "node": "rt-core01", "table": "acl-change",
                                       "rules": [{"hook": "forward", "proto": "tcp", "src": "192.168.124.0/24",
                                                  "dst": "192.168.125.0/24", "dport": 8080, "verdict": "drop"}],
                                       "routes": [], "sysctls": {}, "log_prefix": ""}),
        # vmdb.lock: F81-R since 2026-11-27 (mode drop-index on dbsvr01); the VM executor tests still vary this lock sample.
        "vmdb.lock": ("T4-GUARD", {"host": "192.168.127.41", "node": "db01", "unit": "table-maintenance",
                                   "description": "Table maintenance", "app_name": "maint", "table": "petition",
                                   "lock_mode": "ACCESS EXCLUSIVE", "runtime_seconds": 300}),
        # router.qdisc: F82-R since 2026-11-27 (mode operator-rate on ens20); the VM executor tests still vary this rate sample.
        "router.qdisc": ("T4-GUARD", {"host": "192.168.127.2", "node": "rt-core01", "device": "ens20", "kind": "rate",
                                      "delay_ms": 0, "jitter_ms": 0, "loss_percent": 0, "rate_kbit": 2000,
                                      "burst_kb": 32, "latency_ms": 50}),
        # vmdb.workload: F86-H since 2026-12-21 (mode slot-fill on db01); the VM executor tests still vary this plain sample.
        "vmdb.workload": ("T4-GUARD", {"host": "192.168.127.41", "node": "db01", "unit": "monthly-report",
                                       "description": "Monthly report", "app_name": "report",
                                       "statement": "petition-title-scan", "sessions": 4, "runtime_seconds": 300}),
        # vmlink.state: F72-H since 2026-11-27 (the router's DB side NIC); the VM executor tests still vary this sample.
        "vmlink.state": ("T4-GUARD", {"host": "192.168.122.1", "node": "pve66", "vmid": 202, "net": "net0"}),
        # vm.service: F80-H since 2026-11-30 (stop of postgresql@16-main on db01); the VM executor tests still vary this
        # was01 tomcat10 sample.
        "vm.service": ("T4-GUARD", {"host": "192.168.127.31", "node": "was01", "unit": "tomcat10", "action": "stop",
                                    "file": "-", "match": "-", "replace": "-", "release": "-", "release_sha256": "-"}),
        # vmhost.job: F83-R since 2026-11-28 (memload on db01); the VM executor tests still vary this archive sample.
        "vmhost.job": ("T4-GUARD", {"host": "192.168.127.41", "node": "db01", "unit": "nightly-archive",
                                    "description": "Nightly archive", "source_dir": "/var/log",
                                    "output_dir": "/pgdata", "level": 6, "nice": 10, "runtime_seconds": 600,
                                    "min_free_mib": 2048}),
        # vmhost.stress: F80-P since 2026-11-25 (memprocs on dbsvr01); the VM executor tests still vary this cpu sample.
        "vmhost.stress": ("T4-GUARD", {"host": "192.168.127.31", "node": "was01", "mode": "cpu", "cpu_workers": 2,
                                       "mib": 0, "target_dir": "-", "watermark_percent": 0, "reserve_mib": 0,
                                       "runtime_seconds": 300}),
    }
    LOCATIONS = json.loads((ROOT / "registry" / "locations.json").read_text())["locations"]

    @staticmethod
    def _executor_source(profile: dict) -> Path:
        path = ROOT / profile["executor"]
        if path.suffix == ".sh":
            match = re.search(r'([a-z_]+_executor\.py)', path.read_text())
            if match:
                return PROFILES / match.group(1)
        return path

    @staticmethod
    def _arms(stdin: bytes) -> bool:
        code = [line for line in stdin.decode().splitlines() if not line.lstrip().startswith("#")]
        defined = any(line.startswith("guard_arm_now()") for line in code)
        called = any(re.search(r'(node_guard arm "|(^|[\s;])arm "\$\()', line) for line in code)
        return defined and called

    def test_every_node_executor_arms_the_guard_or_says_why_not(self) -> None:
        registry = json.loads((ROOT / "registry" / "profiles.json").read_text())["profiles"]
        catalog = json.loads((ROOT / "catalog.json").read_text())["scenarios"]
        rows = catalog.values() if isinstance(catalog, dict) else catalog
        on_node: dict[str, dict] = {}
        for row in rows:
            plan = compiler.compile_plan(row["slug"])
            for instance in plan["profile_instances"]:
                location = instance.get("location", {})
                if location.get("transport") != "ssh":
                    continue
                if location.get("host") is None:
                    # An unresolved place cannot be live; once it resolves to a node it is checked below.
                    self.assertFalse(registry[instance["profile_id"]]["live_supported"], instance["profile_id"])
                elif location.get("node") or location["host"] in self.CLUSTER_NODES:
                    on_node.setdefault(instance["profile_id"], plan)
        # 2026-11-25: router.config(F72-P, civil-petition rt-core01) joins: the first VM executor a scenario uses.
        # 2026-11-25: vmhost.stress(F80-P, civil-petition-sms dbsvr01) joins: the first S scenario.
        # 2026-11-27: vmlink.state(F72-H, civil-petition 66 hypervisor) joins: the first 66-side executor a scenario uses.
        # 2026-11-27: vmdb.lock(F81-R, civil-petition-sms dbsvr01, mode drop-index) joins.
        # 2026-11-27: router.qdisc(F82-R, civil-petition rt-core01, mode operator-rate) joins.
        # 2026-11-28: vmhost.job(F83-R, civil-petition db01, mode memload, reset from the 66 helper) joins.
        # 2026-11-30: vm.service(F80-H, civil-petition db01, action stop through the operator path) joins.
        # 2026-12-21: vmdb.workload(F86-H, civil-petition db01, mode slot-fill) joins.
        self.assertEqual(set(on_node), {"host.firewall", "host.image", "host.job", "host.stress", "router.config",
                                        "vmhost.stress", "vmlink.state", "vmdb.lock", "router.qdisc", "vmhost.job",
                                        "vm.service", "vmdb.workload"})
        # A node executor no scenario uses yet is checked with a contract of its own shape, as long as
        # the registry lets it run on a node. Once a scenario uses it, the catalog check above takes over.
        node_locations = {lid for lid, loc in self.LOCATIONS.items() if loc.get("node")}
        unused: dict[str, tuple[str, dict]] = {}
        for profile_id, (scenario_id, params) in self.UNUSED_NODE_EXECUTORS.items():
            self.assertNotIn(profile_id, on_node, f"{profile_id} has a scenario now; drop its sample contract")
            self.assertTrue(node_locations & set(registry[profile_id]["allowed_locations"]), profile_id)
            on_node[profile_id] = {
                "scenario": {"id": scenario_id}, "controller": {"runtime": {}},
                "profile_instances": [{"profile_id": profile_id, "parameters": params, "location": {
                    "transport": "ssh", "host": params["host"], "node": params["node"], "resolved": True}}],
            }
            unused[profile_id] = (scenario_id, params)
        guarded = set()
        for profile_id, plan in on_node.items():
            path = self._executor_source(registry[profile_id])
            module = load(path.stem)
            if profile_id in unused:
                scenario_id, params = unused[profile_id]
                with unittest.mock.patch.dict(module.CONTRACTS, {scenario_id: params}):
                    _, stdin = module.build_invocation(plan, "run")
            else:
                _, stdin = module.build_invocation(plan, "run")
            if profile_id in self.HYPERVISOR_HELPER_EXECUTORS:
                # stdin carries one request line for the forced command and no program of its own.
                self.assertNotIn(b"guard_arm_now()", stdin)
                self.assertIn(b"hvjob@192.168.122.1", stdin)
                if self._arms(hv_helper_source()):
                    guarded.add(profile_id)
            elif self._arms(stdin):
                guarded.add(profile_id)
        self.assertEqual(set(on_node) - guarded, self.NO_NODE_UNDO)
        # The S places (ST4): every S location an executor may run on is checked the same way, on that location.
        s_locations = {lid for lid, loc in self.LOCATIONS.items() if loc.get("domain") == "civil-petition-sms"}
        self.assertEqual(len(s_locations), 5)
        s_seen = set()
        for profile_id, (scenario_id, params) in self.UNUSED_NODE_EXECUTORS_S.items():
            with self.subTest(s_profile=profile_id):
                allowed = set(registry[profile_id]["allowed_locations"]) & s_locations
                self.assertTrue(allowed, profile_id)
                module = load(self._executor_source(registry[profile_id]).stem)
                for location_id in sorted(allowed):
                    loc = self.LOCATIONS[location_id]
                    sample = dict(params, host=loc["host"], node=loc["node"])
                    if profile_id == "vm.service":
                        role = vm_common.s_testbed().vms[loc["node"]]["role"]
                        sample["unit"] = {"web": "apache2", "was": "tomcat10", "db": "postgresql@16-main"}[role]
                    plan = {"scenario": {"id": scenario_id}, "controller": {"runtime": {}},
                            "profile_instances": [{"profile_id": profile_id, "parameters": sample, "location": {
                                "transport": "ssh", "host": loc["host"], "node": loc["node"], "resolved": True}}]}
                    with unittest.mock.patch.dict(module.CONTRACTS, {scenario_id: sample}):
                        _, stdin = module.build_invocation(plan, "run")
                    self.assertIn(f'"opsjob@$host"'.encode(), stdin)
                    self.assertIn(b'-i "$keys/s5-executor"', stdin)
                    self.assertEqual(self._arms(stdin), profile_id not in self.NO_NODE_UNDO, profile_id)
                    s_seen.add(location_id)
        self.assertEqual(s_seen, s_locations)
        # Executors that reach a node over ssh without a node location must be named, too.
        side = {pid for pid, profile in registry.items()
                if pid not in on_node and "nkia@" in self._executor_source(profile).read_text()}
        self.assertEqual(side, self.NODE_SIDE_ONLY)

    def test_the_arm_check_is_not_fooled_by_comments(self) -> None:
        guard = self.common.GUARD_FUNCTIONS
        self.assertTrue(self._arms(guard + b'node_guard arm "$unit" "$expire_after" "$undo"\n'))
        self.assertFalse(self._arms(guard + b'# node_guard arm "$unit"\n'))
        self.assertFalse(self._arms(b'node_guard arm "$unit" "$expire_after" "$undo"\n'))

if __name__ == "__main__":
    unittest.main()


class ExecutorFailureTraceTests(unittest.TestCase):
    """A failed precondition must say which one (2026-10-22 F35-P "no detail")."""

    common = sys.modules["executor_common"]

    def run_bash(self, body: bytes, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", "-s", "--", *args], input=self.common.with_failure_trace(body),
            capture_output=True, timeout=30,
        )

    def test_a_silent_failing_check_reports_its_line_and_command(self) -> None:
        body = (
            b"#!/usr/bin/env bash\n"
            b"set -euo pipefail\n"
            b'need="$1"\n'
            b"free() { echo 267; }\n"
            b"check() {\n"
            b'  [[ "$(free)" -ge "$need" ]]\n'
            b"}\n"
            b"check\n"
            b"echo unreachable\n"
        )
        result = self.run_bash(body, "1024")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(
            result.stderr.decode().strip(),
            'failed at line 6: [[ "$(free)" -ge "$need" ]]',
        )

    def test_success_and_handled_failures_stay_silent(self) -> None:
        body = (
            b"#!/usr/bin/env bash\n"
            b"set -euo pipefail\n"
            b"probe() { false; }\n"
            b"if probe; then echo yes; else echo no; fi\n"
            b"x=$(false) || x=fallback\n"
            b"grep -q nothing /dev/null || true\n"
            b'echo "$x"\n'
        )
        result = self.run_bash(body)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"no\nfallback\n")
        self.assertEqual(result.stderr, b"")

    def test_value_of_a_variable_is_never_printed(self) -> None:
        body = b'#!/usr/bin/env bash\nset -euo pipefail\nsecret="$1"\n[[ "$secret" == other ]]\n'
        result = self.run_bash(body, "top-secret-value")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn(b"top-secret-value", result.stderr)
        self.assertIn(b'[[ "$secret" == other ]]', result.stderr)

    def test_scripts_it_must_not_touch_are_left_byte_for_byte(self) -> None:
        own_trap = b"#!/usr/bin/env bash\nset -euo pipefail\ntrap 'rollback' ERR\nfalse\n"
        no_errexit = b"#!/usr/bin/env bash\nset -u\nfalse\necho on\n"
        not_bash = b"#!/bin/sh\nset -e\nfalse\n"
        python = b"#!/usr/bin/env python3\nraise SystemExit(1)\n"
        for body in (own_trap, no_errexit, not_bash, python, b""):
            self.assertEqual(self.common.with_failure_trace(body), body)

    def test_every_bash_body_still_parses_with_the_trace(self) -> None:
        bodies = 0
        for path in sorted(PROFILES.glob("*_executor.py")):
            module = load(path.stem)
            for name, value in vars(module).items():
                if not isinstance(value, bytes) or not value.startswith(b"#!"):
                    continue
                traced = self.common.with_failure_trace(value)
                if traced == value:
                    continue
                # Only whole bodies: a prefix the builder completes later does
                # not parse on its own, trace or not.
                raw = subprocess.run(["bash", "-n"], input=value, capture_output=True, timeout=30)
                if raw.returncode != 0:
                    continue
                bodies += 1
                with self.subTest(executor=path.stem, body=name):
                    checked = subprocess.run(
                        ["bash", "-n"], input=traced, capture_output=True, timeout=30
                    )
                    self.assertEqual(checked.returncode, 0, checked.stderr.decode())
        self.assertGreater(bodies, 30)


class NetworkLinkExecutorTests(unittest.TestCase):
    """network.fault: delay and loss on one node's pod overlay device (N1). The node side runs against
    a real kernel in user and network namespaces (netns_sandbox); ssh and kubectl are fakes."""

    SCENARIO = "N1-SANDBOX"
    JOB = "link-flannel-1"
    # tb-w1 to banking transfer on tb-w2, the commerce settlement call that crosses nodes on 66.
    PARAMS = {
        "host": "192.168.122.184", "node": "tb-w1", "device": "flannel.1",
        "delay_ms": 300, "jitter_ms": 0, "loss_percent": 0,
        "rules": [{"dst": "10.244.1.0/24", "protocol": "tcp", "dport": 8082}],
    }

    def _plan(self, params: dict, scenario: str | None = None) -> dict:
        return {
            "scenario": {"id": scenario or self.SCENARIO},
            "controller": {"runtime": {"max_injection_duration": "20m"}},
            "profile_instances": [{
                "profile_id": "network.fault", "parameters": params,
                "location": {"transport": "ssh", "host": params["host"], "node": params["node"], "resolved": True},
            }],
        }

    def _sandbox(self, tmp: Path, **extra: str) -> tuple[netns_sandbox.Sandbox, dict[str, str]]:
        bindir = tmp / "bin"
        bindir.mkdir()
        box = netns_sandbox.Sandbox(tmp, bindir)
        self.addCleanup(box.close)
        env = dict(os.environ, **node_guard_fakes.install(tmp), SANDBOX=str(tmp),
                   SCENARIO_PROFILE_STATE_ROOT=str(tmp / "runner-state"),
                   PATH=f"{bindir}:{os.environ['PATH']}", **extra)
        return box, env

    def _act(self, box: netns_sandbox.Sandbox, env: dict[str, str], action: str,
             params: dict | None = None) -> subprocess.CompletedProcess:
        params = params or self.PARAMS
        with unittest.mock.patch.dict(network_fault.CONTRACTS, {self.SCENARIO: params}):
            argv, stdin = network_fault.build_invocation(self._plan(params), action)
        return box.in_node(argv, input=sys.modules["executor_common"].with_failure_trace(stdin), env=env)

    def _fire(self, box: netns_sandbox.Sandbox, env: dict[str, str]) -> subprocess.CompletedProcess:
        """The timer elapses on the node: PID 1 runs its command once (in the node's namespace)."""
        unit = node_guard_fakes.unit_record(env, self.JOB)[0]
        timer = Path(env["FAKE_SYSTEMD"]) / f"{unit}.timer"
        argv = timer.read_text().splitlines()
        timer.unlink()
        return box.in_node(argv, env=env)

    def test_contract_bounds_keep_the_change_on_the_overlay_and_off_monitoring_ports(self) -> None:
        check = network_fault.check_parameters
        self.assertEqual(check(self.PARAMS), ["tcp:dport:8082:10.244.1.0/24:10.244.1.1"])
        sport = dict(self.PARAMS, rules=[{"dst": "10.244.3.0/24", "protocol": "udp", "sport": 53}],
                     host="192.168.122.77", node="tb-cp", delay_ms=0, loss_percent=2.5)
        self.assertEqual(check(sport), ["udp:sport:53:10.244.3.0/24:10.244.3.1"])

        def refused(pattern: str, **change) -> None:
            with self.subTest(change=change):
                with self.assertRaisesRegex(ExecutorError, pattern):
                    check(dict(self.PARAMS, **change))

        rule = self.PARAMS["rules"][0]
        refused("overlay device", device="eth0")
        refused("overlay device", device="ens19")
        refused("same cluster node", host="192.168.122.11")
        refused("same cluster node", node="tb-runner", host="192.168.122.206")
        # Observation and management destinations never sit inside the pod network.
        for dst in ("192.168.122.20/32", "192.168.230.119/32", "192.168.200.66/32", "10.244.0.0/16", "10.96.0.10/32"):
            refused("pod network", rules=[dict(rule, dst=dst)])
        refused("exact IPv4", rules=[dict(rule, dst="10.244.1.5/24")])
        for port in network_fault.PROTECTED_PORTS:
            refused("monitoring or management", rules=[dict(rule, dport=port)])
        refused("between 1 and 32767", rules=[dict(rule, dport=40000)])
        refused("exactly one of dport or sport", rules=[dict(rule, sport=8082)])
        refused("exactly one of dport or sport", rules=[{"dst": "10.244.1.0/24", "protocol": "tcp"}])
        refused("tcp or udp", rules=[dict(rule, protocol="icmp")])
        refused("must not repeat", rules=[rule, rule])
        refused("1 to 8", rules=[])
        refused("delay or loss", delay_ms=0)
        refused("jitter_ms", jitter_ms=301)
        refused("delay_ms", delay_ms=True)
        refused("loss_percent", loss_percent=101)
        refused("loss_percent", loss_percent=0.125)
        with self.assertRaisesRegex(ExecutorError, "parameters must be exactly"):
            check(dict(self.PARAMS, iface="flannel.1"))

    def test_no_scenario_runs_without_an_exact_contract(self) -> None:
        with self.assertRaisesRegex(ExecutorError, "no verified network link contract"):
            network_fault.validate(self.SCENARIO, self.PARAMS, {})
        with self.assertRaisesRegex(ExecutorError, "no verified network link contract"):
            network_fault.build_invocation(self._plan(self.PARAMS), "run")
        with unittest.mock.patch.dict(network_fault.CONTRACTS, {self.SCENARIO: self.PARAMS}):
            network_fault.validate(self.SCENARIO, self.PARAMS, {})
            with self.assertRaisesRegex(ExecutorError, "exactly match"):
                network_fault.validate(self.SCENARIO, dict(self.PARAMS, delay_ms=200), {})
            with self.assertRaisesRegex(ExecutorError, "not enabled"):
                network_fault.validate(self.SCENARIO, self.PARAMS, {"parameter_contract": {"allowed_scenarios": []}})
            moved = self._plan(self.PARAMS)
            moved["profile_instances"][0]["location"]["host"] = "192.168.122.11"
            with self.assertRaisesRegex(ExecutorError, "contract's node"):
                network_fault.build_invocation(moved, "run")
        # The registry keeps the profile plan-only until a scenario brings its contract.
        self.assertFalse(json.loads((ROOT / "registry" / "profiles.json").read_text())["profiles"]["network.fault"]["live_supported"])

    def test_nothing_on_the_node_command_line_or_in_the_node_program_names_the_change(self) -> None:
        with unittest.mock.patch.dict(network_fault.CONTRACTS, {self.SCENARIO: self.PARAMS}):
            argv, stdin = network_fault.build_invocation(self._plan(self.PARAMS), "run")
        self.assertEqual(argv[:3], ["/usr/bin/bash", "-s", "--"])
        self.assertNotIn(self.SCENARIO, " ".join(argv))
        self.assertNotIn(self.SCENARIO.encode(), stdin)
        # cls_u32 prints "u32 classifier" when it loads; flower loads silently.
        self.assertNotIn(b" u32 ", stdin)
        self.assertIn(b"flower", stdin)
        # sch_netem prints its version when it loads, so the node refuses unless it is loaded already.
        self.assertIn(b'"$module_dir/sch_netem"', stdin)
        self.assertNotIn(b"modprobe", stdin)

    def test_only_the_contract_traffic_is_delayed_and_cleanup_restores_the_device(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            box, env = self._sandbox(tmp)
            box.listen(8082, 4222, 9000)
            self.assertTrue(box.root_qdisc().startswith("qdisc noqueue 0: root"))
            done = self._act(box, env, "preflight")
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(node_guard_fakes.timers(env), [])
            done = self._act(box, env, "run")
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertTrue(box.root_qdisc().startswith("qdisc prio 1a7e: root"))
            # The rule's port to the other node's pods waits 300 ms; KCM's port, another port and the
            # node's own KCM pod do not.
            self.assertGreaterEqual(box.connect_ms(8082), 290)
            # Traffic masqueraded to the node's overlay address (NodePort entries) stays subject to the
            # rules; only its DNS lookups pass.
            self.assertGreaterEqual(box.connect_ms(8082, src=netns_sandbox.NODE_IP), 290)
            self.assertLess(box.connect_ms(4222), 100)
            self.assertLess(box.connect_ms(9000), 100)
            self.assertLess(box.connect_ms(8082, src=netns_sandbox.KCM_POD_IP), 100)
            # Armed before the change: 20m + 600s, a neutral unit, and a boot rule with only the guard's
            # own files (a qdisc ends with a reboot).
            self.assertEqual(node_guard_fakes.armed_seconds(env, self.JOB), [1800])
            self.assertEqual(node_guard_fakes.journal_words(env, self.JOB), [])
            rule = Path(node_guard_fakes.unit_record(env, self.JOB)[2])
            self.assertEqual(rule.read_text().splitlines(), [f"r! {tmp / 'state' / (self.JOB + '.undo')}",
                                                              f"r! {tmp / 'state' / (self.JOB + '.unit')}",
                                                              f"r! {rule}"])
            done = self._act(box, env, "cleanup")
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertNotIn(b"by itself", done.stderr)
            self.assertTrue(box.root_qdisc().startswith("qdisc noqueue 0: root"))
            self.assertLess(box.connect_ms(8082), 100)
            self.assertEqual(node_guard_fakes.timers(env), [])
            self.assertEqual(sorted(x.name for x in (tmp / "state").iterdir()), [])
            self.assertEqual(list((tmp / "runner-state").iterdir()), [])
            self.assertEqual(self._act(box, env, "recovery").returncode, 0)
            # A second cleanup has nothing to do.
            again = self._act(box, env, "cleanup")
            self.assertEqual(again.returncode, 0, again.stderr)
            self.assertEqual(node_guard_fakes.armed_seconds(env, self.JOB), [1800])
            # The node saw only `bash -s` command lines: no tc, no device, no port, no number.
            self.assertEqual(sorted(set((tmp / "ssh-log").read_text().splitlines())), ["bash -s", "sudo -n bash -s"])

    def test_the_node_removes_the_delay_by_itself_when_cleanup_never_comes(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            box, env = self._sandbox(tmp)
            box.listen(8082)
            self.assertEqual(self._act(box, env, "run").returncode, 0)
            undo = tmp / "state" / f"{self.JOB}.undo"
            spare = tmp / "undo-copy"
            spare.write_bytes(undo.read_bytes())
            # The run's random names (sandbox directory, boot rule) are fixed words here, so the absent
            # words below are absent from what the node program wrote, not by luck of the draw.
            body = node_guard_fakes.fixed_names(undo.read_text(), tmp)
            self.assertEqual(body.splitlines()[-2:], node_guard_fakes.undo_tail(self.JOB))
            self.assertIn("tc qdisc del dev flannel.1 root", body)
            for forbidden in ("eth0", "ens19", "8082", "netem", "filter", self.SCENARIO):
                self.assertNotIn(forbidden, body)
            # The runner loses the node: cleanup fails and the delay stays.
            (tmp / "down").touch()
            failed = self._act(box, env, "cleanup")
            self.assertNotEqual(failed.returncode, 0)
            self.assertTrue(box.root_qdisc().startswith("qdisc prio 1a7e: root"))
            self.assertGreaterEqual(box.connect_ms(8082), 290)
            # The deadline passes: the node deletes its own root qdisc and leaves only the time.
            fired = self._fire(box, env)
            self.assertEqual(fired.returncode, 0, fired.stderr)
            self.assertTrue(box.root_qdisc().startswith("qdisc noqueue 0: root"))
            self.assertLess(box.connect_ms(8082), 100)
            self.assertEqual(sorted(x.name for x in (tmp / "state").iterdir()), [f"{self.JOB}.expired"])
            for _ in range(2):
                rerun = box.in_node(["/bin/bash", str(spare)], env=env)
                self.assertEqual(rerun.returncode, 0, rerun.stderr)
                self.assertTrue(box.root_qdisc().startswith("qdisc noqueue 0: root"))
            # The node comes back: the late cleanup finds nothing and says when the node undid it.
            (tmp / "down").unlink()
            late = self._act(box, env, "cleanup")
            self.assertEqual(late.returncode, 0, late.stderr)
            self.assertIn(b"the node undid the change by itself at ", late.stderr)
            self.assertEqual(sorted(x.name for x in (tmp / "state").iterdir()), [])
            self.assertEqual(self._act(box, env, "recovery").returncode, 0)

    def test_monitoring_ports_pass_even_where_a_rule_would_match(self) -> None:
        # A rule on a source port also matches any connection that happens to leave from that port.
        # Packets to or from a protected port (here KCM's 4222) pass ahead of every rule.
        params = dict(self.PARAMS, rules=[{"dst": "10.244.1.0/24", "protocol": "tcp", "sport": 9100}])
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            box, env = self._sandbox(tmp)
            box.listen(4222, 9000)
            self.assertEqual(self._act(box, env, "run", params).returncode, 0)
            self.assertGreaterEqual(box.connect_ms(9000, sport=9100), 290)
            self.assertLess(box.connect_ms(4222, sport=9100), 100)
            self.assertEqual(self._act(box, env, "cleanup", params).returncode, 0)

    def test_name_lookups_of_host_network_agents_pass_a_dns_rule(self) -> None:
        # N1 review 2026-11-10: the kcm-monitoring node agent runs on the host network with
        # ClusterFirstWithHostNet, so its lookups of the headless master service leave the node from
        # the node's overlay address (kube-proxy masquerade), not from a pod. A DNS rule delayed them.
        params = dict(self.PARAMS, rules=[{"dst": "10.244.1.0/24", "protocol": "tcp", "dport": 53}])
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            box, env = self._sandbox(tmp)
            box.listen(53)
            done = self._act(box, env, "run", params)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertLess(box.connect_ms(53, src=netns_sandbox.NODE_IP), 100)
            self.assertLess(box.connect_ms(53, src=netns_sandbox.KCM_POD_IP), 100)
            # An application pod's lookup is the change itself.
            self.assertGreaterEqual(box.connect_ms(53, src=netns_sandbox.APP_POD_IP), 290)
            self.assertEqual(self._act(box, env, "cleanup", params).returncode, 0)

    def test_replies_to_monitoring_agents_on_other_nodes_pass_a_reply_rule(self) -> None:
        # N1 review 2026-11-10: a rule on a source port (a DNS answer on the CoreDNS node) also
        # delayed the answers to KCM agents on the other nodes, both pods and host-network agents.
        params = dict(self.PARAMS, rules=[{"dst": "10.244.1.0/24", "protocol": "tcp", "sport": 53}])
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            box, env = self._sandbox(tmp)
            box.listen(53, on_node=True)
            done = self._act(box, env, "run", params)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertLess(box.connect_from_peer_ms(53, netns_sandbox.PEER_KCM_IP), 100)
            self.assertLess(box.connect_from_peer_ms(53, netns_sandbox.PEER_NODE_IP), 100)
            # Answers to an application pod on that node are the change itself.
            self.assertGreaterEqual(box.connect_from_peer_ms(53, netns_sandbox.PEER_IP), 290)
            self.assertEqual(self._act(box, env, "cleanup", params).returncode, 0)

    def test_a_node_without_its_overlay_address_is_refused_before_anything_is_armed(self) -> None:
        # N1 re-review 2026-11-10: without the address the host-network lookups' pass-through would
        # silently drop out, so the run refuses instead (fail closed).
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            box, env = self._sandbox(tmp)
            box.in_node(["ip", "addr", "del", f"{netns_sandbox.NODE_IP}/32", "dev", "flannel.1"], check=True)
            for action in ("preflight", "run"):
                done = self._act(box, env, action)
                self.assertNotEqual(done.returncode, 0, action)
                self.assertIn(b"no IPv4 address on flannel.1", done.stderr)
            self.assertEqual(node_guard_fakes.timers(env), [])
            self.assertTrue(box.root_qdisc().startswith("qdisc noqueue 0: root"))
            self.assertEqual(self._act(box, env, "cleanup").returncode, 0)

    def test_a_qdisc_that_is_not_ours_is_neither_replaced_nor_removed(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            box, env = self._sandbox(tmp)
            box.in_node(["tc", "qdisc", "add", "dev", "flannel.1", "root", "handle", "1:", "prio"], check=True)
            for action in ("preflight", "run"):
                done = self._act(box, env, action)
                self.assertNotEqual(done.returncode, 0, action)
                self.assertIn(b"root qdisc is foreign", done.stderr)
            self.assertEqual(node_guard_fakes.timers(env), [])
            done = self._act(box, env, "cleanup")
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertTrue(box.root_qdisc().startswith("qdisc prio 1: root"))
            self.assertNotEqual(self._act(box, env, "recovery").returncode, 0)

    def test_the_run_refuses_before_arming_when_the_place_is_not_as_the_contract_says(self) -> None:
        own_pods = dict(self.PARAMS, rules=[{"dst": "10.244.3.0/24", "protocol": "tcp", "dport": 8082}])
        unrouted = dict(self.PARAMS, rules=[{"dst": "10.244.2.0/24", "protocol": "tcp", "dport": 8082}])
        cases = [
            ("sch_netem is not loaded", self.PARAMS, {"LINK_MODULE_DIR": "EMPTY"}),
            ("monitoring agent port", self.PARAMS, {"FAKE_KCM_PORTS": "8082"}),
            ("not a Ready node", self.PARAMS, {"FAKE_NODE_READY": "False"}),
            ("not inside another node's pod network", own_pods, {}),
            ("does not leave through flannel.1", unrouted, {}),
        ]
        for message, params, extra in cases:
            with self.subTest(message=message), tempfile.TemporaryDirectory() as raw:
                tmp = Path(raw)
                if extra.get("LINK_MODULE_DIR") == "EMPTY":
                    (tmp / "modules").mkdir()
                    extra = {"LINK_MODULE_DIR": str(tmp / "modules")}
                box, env = self._sandbox(tmp, **extra)
                done = self._act(box, env, "run", params)
                self.assertNotEqual(done.returncode, 0)
                self.assertIn(message.encode(), done.stderr)
                self.assertEqual(node_guard_fakes.timers(env), [])
                self.assertTrue(box.root_qdisc().startswith("qdisc noqueue 0: root"))
                # A run that failed on the node left its state file; cleanup clears it without touching the node.
                self.assertEqual(self._act(box, env, "cleanup", params).returncode, 0)
                self.assertFalse(any((tmp / "runner-state").glob("*")))

    def test_loss_is_a_queue_drop_that_no_interface_counter_shows(self) -> None:
        # What 119 can see (design principle 4): the agents read interface drop and error counters,
        # and netem's losses are not among them. Only the queue's own statistics count them.
        params = dict(self.PARAMS, delay_ms=0, loss_percent=50,
                      rules=[{"dst": "10.244.1.0/24", "protocol": "udp", "dport": 9999}])
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            box, env = self._sandbox(tmp)
            self.assertEqual(self._act(box, env, "run", params).returncode, 0)
            send = ("import socket\ns = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\n"
                    f"for _ in range(2000): s.sendto(b'x' * 100, ('{netns_sandbox.PEER_IP}', 9999))\n")
            box.in_node(["python3", "-c", send], check=True)
            stats = box.in_node(["tc", "-s", "qdisc", "show", "dev", "flannel.1"], check=True).stdout.decode()
            dropped = int(re.search(r"qdisc netem 1a7f:.*?\(dropped (\d+),", stats, re.S).group(1))
            self.assertGreater(dropped, 500)
            line = next(x for x in box.in_node(["cat", "/proc/net/dev"], check=True).stdout.decode().splitlines()
                        if x.strip().startswith("flannel.1:"))
            fields = [int(x) for x in line.split(":", 1)[1].split()]
            # rx errs, rx drop, tx errs, tx drop
            self.assertEqual((fields[2], fields[3], fields[10], fields[11]), (0, 0, 0, 0))
            self.assertLess(fields[9], 1600)
            self.assertEqual(self._act(box, env, "cleanup", params).returncode, 0)


import vm_sandbox  # noqa: E402

vm_common = load("vm_executor_common")
VM_EXECUTORS = {
    "vmlink.state": "vmlink_state_executor", "vmlink.qdisc": "vmlink_qdisc_executor",
    "router.qdisc": "router_qdisc_executor", "router.config": "router_config_executor",
    "router.resource": "router_resource_executor", "vmhost.stress": "vmhost_stress_executor",
    "vmhost.job": "vmhost_job_executor", "vmhost.firewall": "vmhost_firewall_executor",
    "vm.service": "vm_service_executor", "vmdb.lock": "vmdb_lock_executor",
    "vmdb.workload": "vmdb_workload_executor", "vmload.north_south": "vmload_north_south_executor",
}
HV_DIR = ROOT.parents[1] / "civil-petition" / "deploy" / "hypervisor"


def build_hv_helper(out: Path, inventory: Path | None = None) -> Path:
    """The installed root helper as build.py makes it from the T inventory (the repository keeps only its checksum)."""
    argv = [sys.executable, str(HV_DIR / "build.py"), "--out", str(out)]
    if inventory is not None:
        argv += ["--inventory", str(inventory)]
    subprocess.run(argv, check=True, capture_output=True, timeout=60)
    return out


def hv_helper_source() -> bytes:
    with tempfile.TemporaryDirectory() as raw:
        return build_hv_helper(Path(raw) / "t4-hv-exec-root").read_bytes()


class CivilPetitionVmExecutorTests(unittest.TestCase):
    """civil-petition VM executors (docs/spec-testbed-vm-3tier.md 6-1, 6-2, 3-5, 10 T4 «실행기 시험»).

    Each executor is checked for a normal cleanup, self-recovery when cleanup never comes (the guard's
    undo fires), idempotence, refusal of every interface outside the allow list, and refusal of every
    protected target by the content guard. tc, nft and ip run against a real kernel in a user and network
    namespace; ssh, sudo, setpriv, systemd units, psql and conntrack are fakes (vm_sandbox)."""

    SAMPLES = {**NodeGuardTests.UNUSED_NODE_EXECUTORS, **NodeGuardTests.USED_NODE_SAMPLES}

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.env = vm_sandbox.install(self.tmp)

    def tearDown(self) -> None:
        for pidfile in (self.tmp / "units").glob("*.pid") if (self.tmp / "units").exists() else []:
            try:
                os.killpg(int(pidfile.read_text()), signal.SIGKILL)
            except (ProcessLookupError, ValueError, PermissionError):
                pass
        self._tmp.cleanup()

    def module(self, profile_id: str):
        return load(VM_EXECUTORS[profile_id])

    def params(self, profile_id: str, **changes) -> dict:
        params = json.loads(json.dumps(self.SAMPLES[profile_id][1]))
        params.update(changes)
        return params

    def refused(self, profile_id: str, params: dict) -> None:
        module = self.module(profile_id)
        with self.assertRaises(ExecutorError):
            with unittest.mock.patch.dict(module.CONTRACTS, {"T4-CASE": params}):
                module.build_invocation(vm_sandbox.plan(profile_id, "T4-CASE", params), "run")

    @staticmethod
    def common_guard() -> bytes:
        return sys.modules["executor_common"].GUARD_FUNCTIONS

    def fire(self, job: str) -> subprocess.CompletedProcess:
        return node_guard_fakes.fire(self.env, job, extra_env=self.env)

    # ---------------------------------------------------------------- tables

    def test_fixed_tables_match_the_inventory(self) -> None:
        inv = json.loads(vm_common.INVENTORY.read_text())
        hosts = {h["name"]: h for h in inv["hosts"]}
        self.assertEqual(set(vm_common.VMS), set(hosts))
        mgmt_net = next(n for n, v in inv["networks"].items() if v.get("management"))
        for name, row in vm_common.VMS.items():
            host = hosts[name]
            mgmt = next(n for n in host["nics"] if n["net"] == mgmt_net)
            self.assertEqual((row["vmid"], row["mgmt"], row["role"]), (host["vmid"], mgmt["addr"], host["role"]), name)
            self.assertIn(mgmt["ifname"], vm_common.NEVER_INTERFACES[name])
        router = hosts["rt-core01"]
        self.assertEqual(set(vm_common.ROUTER_DOWNLINKS), {n["ifname"] for n in router["nics"] if n.get("downlink")})
        uplink = next(n for n in router["nics"] if n.get("gateway"))
        self.assertEqual((uplink["ifname"], uplink["addr"]), (vm_common.ROUTER_UPLINK_IF, vm_common.ROUTER_UPLINK_ADDR))
        # Proxmox names a VM's net<i> tap<vmid>i<i>; the allowed taps are exactly the allowed NICs.
        expected = {}
        for name, host in hosts.items():
            for i, nic in enumerate(host["nics"]):
                allowed = (nic.get("downlink") if name == "rt-core01" else
                           (name in vm_common.SERVER_NICS and nic["ifname"] == vm_common.SERVER_NICS[name]))
                if allowed:
                    expected[(host["vmid"], f"net{i}")] = f"tap{host['vmid']}i{i}"
                else:
                    self.assertIn(f"tap{host['vmid']}i{i}", vm_common.NEVER_INTERFACES["pve66"])
        self.assertEqual(vm_common.HV_LINKS, expected)
        # The root helper on 66 carries the same table and the same probe addresses.
        helper = hv_helper_source().decode()
        links = re.search(r'LINKS="([^"]*)"', helper).group(1).split("\n")
        self.assertEqual({(int(l.split()[0]), l.split()[1]): l.split()[2] for l in links}, expected)
        probes = re.search(r'PROBES="([^"]*)"', helper).group(1).split()
        business = [next(n["addr"] for n in hosts[s]["nics"] if n.get("gateway")) for s in vm_common.SERVERS]
        # One helper on 66 for both testbeds: S's server business addresses follow T's (S design 3-6 rule 3, the probe
        # right after a vmhost.firewall change on S); S has no 66-side executor, so the link table stays T's.
        s_tb = vm_common.s_testbed()
        self.assertEqual(probes, [vm_common.ROUTER_UPLINK_ADDR, *business, *(s_tb.business[n] for n in s_tb.servers)])
        self.assertEqual(inv["accounts"]["executor"]["name"], vm_common.EXECUTOR_USER)
        self.assertEqual(inv["accounts"]["operator"]["name"], vm_common.OPERATOR_USER)
        self.assertEqual(inv["domain"], vm_common.DOMAIN)
        # The rules derive_testbed reads the S tables by give exactly the T tables above from the T inventory.
        self.assertEqual(vm_common.derive_testbed(inv, "petition-"), vm_common.T_TESTBED)
        self.assertEqual(vm_common.T_TESTBED.business, {
            s: next(n["addr"] for n in hosts[s]["nics"] if n.get("gateway")) for s in vm_common.SERVERS})

    def test_registry_places_every_executor_on_its_vms(self) -> None:
        registry = json.loads((ROOT / "registry" / "profiles.json").read_text())["profiles"]
        locations = json.loads((ROOT / "registry" / "locations.json").read_text())["locations"]
        for profile_id, name in VM_EXECUTORS.items():
            profile = registry[profile_id]
            self.assertEqual(profile["executor"], f"profiles/{name}.py")
            # An executor goes live with its first exact contract (2026-11-25 F72-P on router.config): the contracts in
            # the executor are exactly the registry's, both ways (G2), and an executor without one stays off.
            contracts = self.module(profile_id).CONTRACTS
            self.assertEqual(contracts, profile.get("scenario_parameters", {}), profile_id)
            self.assertEqual(profile["live_supported"], bool(contracts), profile_id)
            if contracts:
                self.assertEqual(set(profile["parameter_contract"]["allowed_scenarios"]), set(contracts), profile_id)
            for location_id in profile["allowed_locations"]:
                loc = locations[location_id]
                self.assertIn(loc["domain"], ("civil-petition", "civil-petition-sms"))
                if loc["node"] == "pve66":
                    self.assertEqual((loc["host"], loc["user"]), (vm_common.HYPERVISOR["host"], "hvjob"))
                else:
                    tb = vm_common.testbed_named(loc["domain"])
                    self.assertEqual((loc["host"], loc["user"]), (tb.vms[loc["node"]]["mgmt"], "opsjob"))
                    self.assertEqual(tb.vms[loc["node"]]["location"], location_id)
            # Without a contract every scenario is refused, whatever its parameters.
            module = self.module(profile_id)
            with self.assertRaises(ExecutorError):
                module.validate("ANY", self.params(profile_id), profile)

    # ---------------------------------------------------------------- allow list (3-5 rule 2)

    def test_every_interface_outside_the_allow_list_is_refused(self) -> None:
        for ifname in vm_common.NEVER_INTERFACES["rt-core01"] + ("ens23", "lo"):
            with self.subTest(router=ifname):
                self.refused("router.qdisc", self.params("router.qdisc", device=ifname))
        refused_links = [(201, "net0"), (201, "net4"), (202, "net1"), (203, "net1"), (204, "net1"), (205, "net1"),
                         (206, "net0"), (206, "net1"), (101, "net0"), (201, "net9")]
        for vmid, net in refused_links:
            for profile_id in ("vmlink.state", "vmlink.qdisc"):
                with self.subTest(profile=profile_id, vmid=vmid, net=net):
                    self.refused(profile_id, self.params(profile_id, vmid=vmid, net=net))
        # Names alone: an interface name in a rule of the content-guarded executors.
        for ifname in ("ens18", "ens22"):
            rule = {"hook": "forward", "src": "192.168.124.0/24", "verdict": "drop", "proto": ifname}
            self.refused("router.config", self.params("router.config", rules=[rule]))
        # The node and the 66 helper refuse again whatever reaches them.
        router = load("router_qdisc_executor")
        program = vm_common.node_program(router.NODE_BODY)
        for ifname in ("ens18", "ens22"):
            done = vm_sandbox.node_call(program, ["run", ifname, "rate", "0", "0", "0", "1000", "32", "50"], self.env)
            self.assertEqual(done.returncode, 3, done.stderr)
            self.assertEqual(node_guard_fakes.timers(self.env), [])

    # ---------------------------------------------------------------- content guard (3-5 rule 6)

    def test_content_guard_refuses_every_protected_target(self) -> None:
        protected_nets = ["10.250.0.0/30", "10.250.0.1/32", "10.250.0.2/32", "192.168.127.0/24", "192.168.127.1/32",
                          "192.168.123.254/32", "0.0.0.0/0", "192.168.122.0/24", "192.168.230.119/32", "192.168.0.0/16"]
        for profile_id, hook in (("router.config", "forward"), ("vmhost.firewall", "output")):
            for side in ("src", "dst"):
                for net in protected_nets:
                    with self.subTest(profile=profile_id, side=side, net=net):
                        rule = {"hook": hook, "verdict": "drop", side: net}
                        self.refused(profile_id, self.params(profile_id, rules=[rule]))
            for port in vm_common.MONITOR_PORTS:
                for proto in ("tcp", "udp"):
                    with self.subTest(profile=profile_id, port=port, proto=proto):
                        rule = {"hook": hook, "verdict": "drop", "proto": proto, "dst": "192.168.125.0/24", "dport": port}
                        self.refused(profile_id, self.params(profile_id, rules=[rule]))
            for value in ("10.250.0.1", "10.250.0.2", "ens22", "ens19"):
                with self.subTest(profile=profile_id, named=value):
                    rule = {"hook": hook, "verdict": "drop", "dst": "192.168.125.0/24", "proto": value}
                    self.refused(profile_id, self.params(profile_id, rules=[rule]))
            for hook_name in ("prerouting", "postrouting", "ingress"):
                with self.subTest(profile=profile_id, hook=hook_name):
                    rule = {"hook": hook_name, "verdict": "drop", "dst": "192.168.125.0/24"}
                    self.refused(profile_id, self.params(profile_id, rules=[rule]))
        for dst in ("10.250.0.0/30", "10.250.0.1/32", "192.168.123.0/24", "192.168.123.254/32", "0.0.0.0/0",
                    "192.168.127.0/24", "192.168.127.5/32", "192.168.122.0/24", "192.168.0.0/16"):
            with self.subTest(route=dst):
                self.refused("router.config", self.params("router.config", rules=[], routes=[{"dst": dst, "type": "blackhole"}]))
        for via in ("10.250.0.1", "192.168.127.1", "192.168.123.254"):
            with self.subTest(via=via):
                route = {"dst": "192.168.126.11/32", "type": "via", "via": via}
                self.refused("router.config", self.params("router.config", rules=[], routes=[route]))
        for key in ("net.ipv4.ip_forward", "net.ipv4.conf.all.rp_filter", "kernel.panic"):
            with self.subTest(sysctl=key):
                self.refused("router.config", self.params("router.config", rules=[], sysctls={key: 1}))
        # A change of a configuration line that names the tunnel, management or report port.
        for text in ("Listen 10.250.0.1:80", "host=192.168.127.1", "port=18090"):
            with self.subTest(replace=text):
                self.refused("vm.service", self.params("vm.service", action="config", file="/etc/tomcat10/server.xml",
                                                       match="old", replace=text))
        # Names that reach the VM (tables, units, log prefixes, descriptions) stay neutral.
        for name in ("tb-acl", "t4-acl", "testbed", "scenario-x", "rca-lock", "fault-net", "inject-1"):
            with self.subTest(table=name):
                self.refused("router.config", self.params("router.config", table=name))
        for prefix in ("[TESTBED DROP] ", "[T4 DROP] ", "[RCA] ", "drop "):
            with self.subTest(prefix=prefix):
                self.refused("vmhost.firewall", self.params("vmhost.firewall", log_prefix=prefix))

    def test_a_reset_verdict_is_tcp_only_and_renders_a_tcp_reset(self) -> None:
        """reset = `reject with tcp reset`: a plain reject answers with ICMP port unreachable, which the kernel rate
        limits per destination (about one a second), so most refused connects would wait out their own timeout."""
        for profile_id, hook in (("router.config", "forward"), ("vmhost.firewall", "output")):
            for proto in (None, "udp"):
                with self.subTest(profile=profile_id, proto=proto):
                    rule = {"hook": hook, "verdict": "reset", "dst": "192.168.126.11/32"}
                    if proto:
                        rule["proto"] = proto
                    self.refused(profile_id, self.params(profile_id, rules=[rule]))
        rules = [{"hook": "forward", "proto": "tcp", "dst": "192.168.126.11/32", "dport": 5432, "verdict": "reset"},
                 {"hook": "forward", "proto": "tcp", "dst": "192.168.126.12/32", "dport": 5432, "verdict": "reject"}]
        text = vm_common.nft_table("db-acl", "router", "ens22", vm_common.filter_rules(rules, "router", ("ens18", "ens22")), "",
                                    vm_common.T_TESTBED)
        self.assertIn("ip daddr 192.168.126.11/32 meta l4proto tcp th dport 5432 counter reject with tcp reset", text)
        self.assertIn("ip daddr 192.168.126.12/32 meta l4proto tcp th dport 5432 counter reject\n", text)
        path = self.tmp / "reset.nft"
        path.write_text(text)
        done = subprocess.run(["unshare", "-rn", "bash", "-c", f"nft -f {shlex.quote(str(path))} && nft list table inet db-acl"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("tcp dport 5432 counter packets 0 bytes 0 reject with tcp reset", done.stdout)
        self.assertIn("reject with icmp port-unreachable", done.stdout)

    def test_f72p_router_table_refuses_forwarded_db_connects_at_once_and_cuts_open_ones(self) -> None:
        """F72-P's contract on a real kernel: a router namespace forwards between a WAS and a DB namespace. With the
        table loaded an open connection to 5432 is reset on its next packet and every new connect is refused at once
        (the portal then answers 503 within milliseconds, not after the 10 s connect timeout); ICMP still passes."""
        config = load("router_config_executor")
        params = config.CONTRACTS["F72-P"]
        text = config.check_parameters(params)[1]
        table = self.tmp / "db-acl.nft"
        table.write_text(text)
        script = r'''
set -e
mount -t tmpfs none /run
mkdir -p /run/netns
ip netns add was; ip netns add db
ip link add ens20 type veth peer name w1; ip link add ens21 type veth peer name d1
ip link set w1 netns was; ip link set d1 netns db
ip addr add 192.168.125.1/24 dev ens20; ip addr add 192.168.126.1/24 dev ens21
ip link set ens20 up; ip link set ens21 up; ip link set lo up
ip netns exec was sh -c 'ip addr add 192.168.125.11/24 dev w1; ip link set w1 up; ip link set lo up; ip route add default via 192.168.125.1'
ip netns exec db sh -c 'ip addr add 192.168.126.11/24 dev d1; ip link set d1 up; ip link set lo up; ip route add default via 192.168.126.1'
echo 1 > /proc/sys/net/ipv4/ip_forward
ip netns exec db python3 -c "
import socket, threading, time
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind(('192.168.126.11', 5432)); s.listen(8)
def echo(c):
    while True:
        d = c.recv(64)
        if not d: break
        c.send(d)
def serve():
    while True:
        c, _ = s.accept(); threading.Thread(target=echo, args=(c,), daemon=True).start()
threading.Thread(target=serve, daemon=True).start(); time.sleep(20)" >/dev/null 2>&1 &
server=$!
sleep 1
ip netns exec was python3 -c "
import os, socket, sys, time
c = socket.create_connection(('192.168.126.11', 5432), timeout=5); c.send(b'a'); assert c.recv(8) == b'a'
print('before ok', flush=True)
open(sys.argv[1] + '.open', 'w').close()
while not os.path.exists(sys.argv[1] + '.loaded'):
    time.sleep(0.05)
t = time.time()
try:
    c.settimeout(5); c.send(b'b'); c.recv(8); print('open kept')
except OSError as e:
    print('open', type(e).__name__, round(time.time() - t, 2))
for _ in range(10):
    t = time.time()
    try:
        socket.create_connection(('192.168.126.11', 5432), timeout=5); print('new ok')
    except OSError as e:
        print('new', type(e).__name__, round(time.time() - t, 2))
" "$1" &
client=$!
while [ ! -e "$1.open" ]; do sleep 0.05; done
nft -f "$1"
touch "$1.loaded"
wait $client
ip netns exec was ping -c 1 -W 2 192.168.126.11 >/dev/null && echo 'ping ok'
nft list table inet db-acl | grep -c 'reject with tcp reset'
kill $server
'''
        done = subprocess.run(["unshare", "-rnm", "bash", "-c", script, "bash", str(table)],
                              capture_output=True, text=True, timeout=90)
        self.assertEqual(done.returncode, 0, done.stderr)
        lines = done.stdout.splitlines()
        self.assertIn("before ok", lines)
        self.assertIn("open ConnectionResetError 0.0", lines)
        refused = [line for line in lines if line.startswith("new ")]
        self.assertEqual(refused, ["new ConnectionRefusedError 0.0"] * 10)
        self.assertIn("ping ok", lines)

    def test_chains_start_with_the_protected_lines_and_a_broad_rule_cannot_catch_them(self) -> None:
        """Mutation: the first lines are what keeps a broad rule off the reports to 10.250.0.1. With them the
        report leaves and the business flow is dropped; without them (lines removed) the report is dropped."""
        firewall = load("vmhost_firewall_executor")
        params = self.params("vmhost.firewall", rules=[{"hook": "output", "src": "192.168.124.0/24", "verdict": "drop"}])
        text = firewall.check_parameters(params)[1]
        chain = text.splitlines()
        first = [line.strip() for line in chain[3:3 + len(vm_common.protected_accept_lines("server", "ens19", vm_common.MGMT_NET))]]
        self.assertEqual(first, vm_common.protected_accept_lines("server", "ens19", vm_common.MGMT_NET))
        with unittest.mock.patch.object(vm_common, "protected_accept_lines", lambda kind, mgmt_if, mgmt_net=None: []):
            mutated = vm_common.nft_table("web-guard", "server", "ens19", vm_common.filter_rules(
                params["rules"], "server", ("ens19",)), "", vm_common.T_TESTBED)
        setup = ("ip link add dummy0 type dummy; ip addr add 192.168.124.11/24 dev dummy0; ip link set dummy0 up\n"
                 "ip route add 10.250.0.0/30 dev dummy0; ip route add 192.168.125.0/24 dev dummy0\n")
        probe = ("nft add table inet obs; nft add chain inet obs out '{ type filter hook output priority 100; policy accept; }'\n"
                 "nft add rule inet obs out ip daddr 10.250.0.1 counter; nft add rule inet obs out ip daddr 192.168.125.11 counter\n"
                 "nft -f {file}\n"
                 "echo r >/dev/udp/10.250.0.1/18090; echo r >/dev/udp/10.250.0.1/514; echo b >/dev/udp/192.168.125.11/8080 || true\n"
                 "nft list table inet obs\n")
        results = {}
        for name, body in (("guarded", text), ("mutated", mutated)):
            path = self.tmp / f"{name}.nft"
            path.write_text(body)
            done = subprocess.run(["unshare", "-rn", "bash", "-c", setup + probe.replace("{file}", str(path))],
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            results[name] = [int(n) for n in re.findall(r"counter packets (\d+)", done.stdout)]
        self.assertEqual(results["guarded"], [2, 0])
        self.assertEqual(results["mutated"], [0, 0])

    # ---------------------------------------------------------------- router.qdisc (real kernel)

    def test_router_queue_lifecycle_cleanup_self_recovery_and_idempotence(self) -> None:
        router = load("router_qdisc_executor")
        program = vm_common.node_program(router.NODE_BODY)
        shell = vm_sandbox.NetnsShell(self.tmp, self.env, "ip link add ens20 type veth peer name p20; ip link set ens20 up; ip link set p20 up")
        try:
            for kind, args in (("rate", ["rate", "0", "0", "0", "2000", "32", "50"]),
                               ("netem", ["netem", "100", "10", "1.5", "0", "0", "0"])):
                with self.subTest(kind=kind):
                    rc, out, err = shell.node(program, ["check", "ens20", *args])
                    self.assertEqual(rc, 0, err)
                    rc, out, err = shell.node(program, ["run", "ens20", *args])
                    self.assertEqual(rc, 0, err)
                    rc, out, _ = shell.run("tc qdisc show dev ens20 root\n")
                    self.assertIn(f"qdisc {'tbf' if kind == 'rate' else 'netem'} 1a7e: root", out)
                    self.assertEqual(node_guard_fakes.armed_seconds(self.env, "queue-ens20")[-1], 1800)
                    # Idempotent: a second run refuses while the change is in, cleanup twice is fine.
                    rc, _, err = shell.node(program, ["run", "ens20", *args])
                    self.assertEqual(rc, 1)
                    self.assertIn("the change is ours", err)
                    for _ in range(2):
                        rc, _, err = shell.node(program, ["cleanup", "ens20", *args])
                        self.assertEqual(rc, 0, err)
                    self.assertEqual(shell.node(program, ["state", "ens20", *args])[1].strip(), "default")
                    self.assertEqual(node_guard_fakes.unit_record(self.env, "queue-ens20"), [])
                    # Self-recovery: cleanup never comes, the guard fires and deletes exactly our root.
                    self.assertEqual(shell.node(program, ["run", "ens20", *args])[0], 0)
                    undo = Path(self.env["OPSJOB_STATE_ROOT"]) / "queue-ens20.undo"
                    rc, _, err = shell.run(f"bash {shlex.quote(str(undo))}\n")
                    self.assertEqual(rc, 0, err)
                    self.assertEqual(shell.node(program, ["state", "ens20", *args])[1].strip(), "default")
                    self.assertFalse(undo.exists())
                    rc, _, err = shell.node(program, ["cleanup", "ens20", *args])
                    self.assertEqual(rc, 0, err)
                    node_guard_fakes.timers(self.env)
                    for timer in node_guard_fakes.timers(self.env):
                        (Path(self.env["FAKE_SYSTEMD"]) / timer).unlink()
            # A foreign root is never touched.
            shell.run("tc qdisc add dev ens20 root handle 5: tbf rate 1mbit burst 32k latency 50ms\n")
            rc, _, err = shell.node(program, ["run", "ens20", "rate", "0", "0", "0", "2000", "32", "50"])
            self.assertEqual(rc, 1)
            self.assertIn("foreign", err)
            self.assertEqual(shell.node(program, ["cleanup", "ens20", "rate", "0", "0", "0", "2000", "32", "50"])[0], 0)
            self.assertIn("qdisc tbf 5: root", shell.run("tc qdisc show dev ens20 root\n")[1])
        finally:
            shell.close()

    def test_router_rate_limit_goes_the_operator_way_inside_its_load_window(self) -> None:
        """router.qdisc mode operator-rate (F82-R): preflight reads what the NIC sends now and refuses outside the
        contract's window (below, the limit never fills its queue; far above, it stalls the link); the operator logs in
        and types `sudo tc qdisc add ... tbf` (the syslog COMMAND line is the cause trace); cleanup has the operator
        delete the root, root deletes what is left, the guard deletes it when cleanup never comes, a foreign root is
        never touched. tc runs against a real kernel; the NIC's traffic is a UDP stream to a neighbour on its link."""
        router = load("router_qdisc_executor")
        contract = router.CONTRACTS["F82-R"]
        # The stream below sends roughly 400 to 900 kbit/s: a wide window passes, a high floor or a low ceiling refuses.
        params = dict(contract, rate_kbit=300, min_load_pct=100, max_load_pct=400)
        setup = ("ip link add ens20 type veth peer name p20; ip addr add 10.9.9.1/24 dev ens20; ip link set ens20 up; "
                 "ip link set p20 up; ip neigh add 10.9.9.2 lladdr 02:00:00:00:00:02 dev ens20; "
                 # The stream ends with the namespace shell (it must not hold the test's output open after close).
                 "( while kill -0 $$ 2>/dev/null; do printf '%1000s' x >/dev/udp/10.9.9.2/9 2>/dev/null; sleep 0.01; done ) "
                 ">/dev/null 2>&1 &")
        shell = vm_sandbox.NetnsShell(self.tmp, self.env, setup)
        call = lambda action, p=params: vm_sandbox.runner_call(router, "router.qdisc", p, action, self.env, shell=shell)  # noqa: E731
        # The contract's probe is 60 s since 2026-12-28 (test_router_rate_limit_parameters pins it). Six probes of 60 s
        # would pass runner_call's 120 s bound only one at a time and make this test six minutes; the window logic and
        # every path below are the same at the old 6 s, so the probe is 6 s here.
        probe = unittest.mock.patch.object(router, "PROBE_SECONDS", 6)
        probe.start()
        self.addCleanup(probe.stop)
        try:
            vm_sandbox.master(self.tmp, "192.168.127.2")
            rc, _, err = call("preflight", dict(params, min_load_pct=400))
            self.assertEqual(rc, 1)
            self.assertIn("would not fill its queue now", err)
            rc, _, err = call("preflight", dict(params, rate_kbit=64, max_load_pct=100))
            self.assertEqual(rc, 1)
            self.assertIn("would stall the link now", err)
            started = time.monotonic()
            rc, _, err = call("preflight")
            self.assertEqual(rc, 0, err)
            # Preflight reads the counter for the whole probe (outside the runner's coordinator lock).
            self.assertGreaterEqual(time.monotonic() - started, router.PROBE_SECONDS)
            self.assertRegex(err, r"ens20 sends \d+ kbit/s now, \d+ % of the 300 kbit/s limit \(window 100 to 400 %\)")
            self.assertFalse([l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")])
            # Run's arm still checks the operator's home before it arms (only the probe is left out): without it run is
            # refused, nothing is armed and the operator never logs in.
            home = Path(self.env["OPS_HOME"])
            home.rename(home.with_name(home.name + ".away"))
            try:
                rc, _, err = call("run")
            finally:
                home.with_name(home.name + ".away").rename(home)
            self.assertEqual(rc, 1, err)
            self.assertIn("no home for sysop", err)
            self.assertFalse((Path(self.env["OPSJOB_STATE_ROOT"]) / "queue-ens20.undo").exists())
            self.assertNotIn("tbf", shell.run("tc qdisc show dev ens20 root\n")[1])
            self.assertFalse([l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")])
            # Run's arm does not read it again (2026-12-29): run holds the runner's coordinator lock and the lease is
            # 30 s; the arm's 60 s probe expired it and the cleanup that followed was refused (F82-R-run-48c2c1cf).
            # At the contract's real 60 s a probing arm would take a minute; run must end well inside the lease.
            with unittest.mock.patch.object(router, "PROBE_SECONDS", 60):
                started = time.monotonic()
                rc, _, err = call("run")
                elapsed = time.monotonic() - started
            self.assertEqual(rc, 0, err)
            self.assertLess(elapsed, 30, err)
            self.assertNotIn("kbit/s now", err)
            logins = [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]
            self.assertEqual(len(logins), 1)
            self.assertTrue(logins[0].startswith("login sysop@192.168.127.2 bind=192.168.122.21 tty=yes "), logins[0])
            self.assertIn("qdisc tbf 1: root", shell.run("tc qdisc show dev ens20 root\n")[1])
            self.assertEqual(self._operator_lines(), [
                "sysop : TTY=pts/0 ; PWD={home} ; USER=root ; COMMAND=tc qdisc add dev ens20 root handle 1: tbf rate "
                f"300kbit burst {contract['burst_kb']}kb latency {contract['latency_ms']}ms"])
            # The guard is armed before the operator types; its undo deletes exactly a tbf root with handle 1:.
            undo = Path(self.env["OPSJOB_STATE_ROOT"]) / "queue-ens20.undo"
            self.assertIn("qdisc tbf 1: root", undo.read_text())
            self.assertNotIn("sysop", undo.read_text())
            # Idempotent: a second run refuses while the limit is in; cleanup is the operator's too.
            self.assertEqual(call("run")[0], 1)
            rc, _, err = call("cleanup")
            self.assertEqual(rc, 0, err)
            self.assertEqual(self._operator_lines()[1:], [
                "sysop : TTY=pts/0 ; PWD={home} ; USER=root ; COMMAND=tc qdisc del dev ens20 root"])
            self.assertNotIn("tbf", shell.run("tc qdisc show dev ens20 root\n")[1])
            self.assertEqual(call("recovery")[0], 0)
            self.assertEqual(call("cleanup")[0], 0)  # nothing left: no operator login
            self.assertEqual(len([l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]), 2)
            # Cleanup without the operator: root takes the limit back.
            self.assertEqual(call("run")[0], 0)
            (self.tmp / "operator-down").touch()
            rc, _, err = call("cleanup")
            self.assertEqual(rc, 0, err)
            self.assertIn("the executor takes the change back", err)
            self.assertEqual(call("recovery")[0], 0)
            (self.tmp / "operator-down").unlink()
            # Self-recovery: the guard's undo (root) deletes the limit when cleanup never comes.
            for timer in node_guard_fakes.timers(self.env):
                (Path(self.env["FAKE_SYSTEMD"]) / timer).unlink()
            self.assertEqual(call("run")[0], 0)
            rc, _, err = shell.run(f"bash {shlex.quote(str(undo))}\n")
            self.assertEqual(rc, 0, err)
            self.assertEqual(call("recovery")[0], 0)
            self.assertEqual(call("cleanup")[0], 0)
            # A foreign root is never touched: preflight refuses and cleanup leaves it.
            shell.run("tc qdisc add dev ens20 root handle 5: tbf rate 1mbit burst 32k latency 50ms\n")
            rc, _, err = call("preflight")
            self.assertEqual(rc, 1)
            self.assertIn("the change is foreign", err)
            self.assertEqual(call("cleanup")[0], 0)
            self.assertIn("qdisc tbf 5: root", shell.run("tc qdisc show dev ens20 root\n")[1])
        finally:
            shell.close()

    def test_router_rate_limit_parameters(self) -> None:
        router = load("router_qdisc_executor")
        contract = router.CONTRACTS["F82-R"]
        self.assertEqual(router.check_parameters(contract)[0], "ens20")
        self.assertEqual(router.check_parameters(contract)[-1], str(router.PROBE_SECONDS))
        # 2026-12-28 user decision: the preflight reads ens20 for 60 s, the span of the SNMP 60 s value the 102~112 %
        # window was set from (a single 6 s difference refused 1102 kbit/s on 12-25 while the SNMP 60 s values sat inside).
        self.assertEqual(router.PROBE_SECONDS, 60)
        self.assertEqual(router.check_parameters(contract)[-1], "60")
        # The raw mode's parameters and arguments are as before.
        self.assertEqual(router.check_parameters(self.params("router.qdisc")),
                         ["ens20", "rate", "0", "0", "0", "2000", "32", "50"])
        for change in ({"mode": "rate"}, {"device": "ens18"}, {"device": "ens22"}, {"rate_kbit": 10},
                       {"min_load_pct": 120, "max_load_pct": 110}, {"burst_kb": 0}, {"kind": "rate"}):
            with self.subTest(change=change):
                self.refused("router.qdisc", {**contract, **change})
        self.refused("router.qdisc", {k: v for k, v in contract.items() if k != "max_load_pct"})
        self.refused("router.qdisc", {**contract, "host": "192.168.127.21", "node": "web01"})
        with unittest.mock.patch.dict(router.CONTRACTS, {"T4-CASE": contract}):
            _, stdin = router.build_invocation(vm_sandbox.plan("router.qdisc", "T4-CASE", contract), "run")
        self.assertIn(b"op_session", stdin)
        self.assertIn(b"tbf rate", stdin)

    # ---------------------------------------------------------------- runner side (control connection)

    def test_run_refuses_without_the_runners_master_and_cleanup_still_reaches(self) -> None:
        router = load("router_qdisc_executor")
        params = self.params("router.qdisc", device="ens20")
        shell = vm_sandbox.NetnsShell(self.tmp, self.env, "ip link add ens20 type veth peer name p20; ip link set ens20 up")
        try:
            rc, _, err = vm_sandbox.runner_call(router, "router.qdisc", params, "run", self.env, shell=shell)
            self.assertEqual(rc, 1)
            self.assertIn("control connection to 192.168.127.2 is down", err)
            self.assertNotIn("call ", "\n".join(vm_sandbox.logged(self.tmp, "ssh-log")))
            vm_sandbox.master(self.tmp, "192.168.127.2")
            rc, _, err = vm_sandbox.runner_call(router, "router.qdisc", params, "run", self.env, shell=shell)
            self.assertEqual(rc, 0, err)
            calls = [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("call ")]
            self.assertEqual(calls, ["call opsjob@192.168.127.2 sudo -n bash -s"])
            # The master goes away: cleanup goes through a fresh connection anyway (undo first).
            vm_sandbox.master(self.tmp, "192.168.127.2", up=False)
            rc, _, err = vm_sandbox.runner_call(router, "router.qdisc", params, "cleanup", self.env, shell=shell)
            self.assertEqual(rc, 0, err)
            rc, _, err = vm_sandbox.runner_call(router, "router.qdisc", params, "recovery", self.env, shell=shell)
            self.assertEqual(rc, 0, err)
            # The ssh options are the runner contract's (one ControlPath per user, host and port).
            argv, stdin = None, None
            with unittest.mock.patch.dict(router.CONTRACTS, {"T4-CASE": params}):
                argv, stdin = router.build_invocation(vm_sandbox.plan("router.qdisc", "T4-CASE", params), "run")
            for option in (b"-F none", b'keys="${VM_OPS_KEY_DIR:-/root/.ssh/vm-ops}"', b'-i "$keys/t4-executor"',
                           b"IdentitiesOnly=yes", b"BatchMode=yes",
                           b"StrictHostKeyChecking=yes", b'"UserKnownHostsFile=$keys/known_hosts_civil-petition"',
                           b"ControlPath=$ctl/%r@%h:%p", b"ControlMaster=no", b"CIVIL_PETITION_SSH_CONTROL_DIR:-/app/state/ssh-control",
                           b'"opsjob@$host" sudo -n bash -s'):
                self.assertIn(option, stdin)
            self.assertNotIn("ens20", " ".join(argv[:3]))
        finally:
            shell.close()

    # ---------------------------------------------------------------- router.config, vmhost.firewall

    def _hv_ok(self, env: dict[str, str]) -> dict[str, str]:
        front = self.tmp / "hv-front.sh"
        front.write_text("#!/bin/bash\nread -r req; echo \"$req\" >>\"$VM_SANDBOX/hv-log\"\n")
        front.chmod(0o755)
        return {**env, "VM_SANDBOX_HV_FRONT": str(front)}

    def _operator_lines(self) -> list[str]:
        return [l.replace(self.env["OPS_HOME"], "{home}") for l in vm_sandbox.logged(self.tmp, "sudo-syslog")]

    def test_router_change_goes_the_operator_way_and_is_undone(self) -> None:
        """Q35 (나): the operator logs in with ssh from the operator terminal address (a new connection, a pty, key
        authentication) and types the change; the executor only arms before and takes back what is left after."""
        config = load("router_config_executor")
        params = self.params("router.config", routes=[{"dst": "192.168.126.11/32", "type": "blackhole"}],
                             sysctls={"net.netfilter.nf_conntrack_max": 4096}, log_prefix="[ACL DENY] ")
        env = self._hv_ok(self.env)
        shell = vm_sandbox.NetnsShell(self.tmp, env, "ip link add ens21 type dummy; ip addr add 192.168.126.1/24 dev ens21; ip link set ens21 up")
        call = lambda action: vm_sandbox.runner_call(config, "router.config", params, action, env, shell=shell)  # noqa: E731
        try:
            vm_sandbox.master(self.tmp, "192.168.127.2")
            rc, _, err = call("run")
            self.assertEqual(rc, 0, err)
            logins = [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]
            self.assertEqual(len(logins), 1)
            self.assertTrue(logins[0].startswith("login sysop@192.168.127.2 bind=192.168.122.21 tty=yes "), logins[0])
            self.assertIn("ControlPath=none", logins[0])
            self.assertIn('log prefix "[ACL DENY] "', shell.run("nft list table inet acl-change\n")[1])
            self.assertIn("blackhole 192.168.126.11", shell.run("ip route\n")[1])
            self.assertEqual((self.tmp / "sysctl" / "net.netfilter.nf_conntrack_max").read_text().strip(), "4096")
            self.assertEqual(self._operator_lines(), [
                "sysop : TTY=pts/0 ; PWD={home} ; USER=root ; COMMAND=nft -f {home}/acl-change.nft",
                "sysop : TTY=pts/0 ; PWD={home} ; USER=root ; COMMAND=ip route add blackhole 192.168.126.11/32",
                "sysop : TTY=pts/0 ; PWD={home} ; USER=root ; COMMAND=sysctl -w net.netfilter.nf_conntrack_max=4096",
            ])
            typed = (self.tmp / "operator-typed").read_text()
            self.assertNotIn("\t", typed)  # the operator's file has spaces: no tab reaches a terminal
            self.assertIn("cat > " + str(self.tmp / "home" / "acl-change.nft") + " <<'NFT_RULES'", typed)
            self.assertEqual(vm_sandbox.logged(self.tmp, "hv-log"), ["probe 192.168.123.254"])
            # The executor's own calls all went over its master; nothing of the executor logged in.
            self.assertTrue(all(l.startswith(("call opsjob@", "check opsjob@", "call hvjob@", "call sysop@", "login sysop@"))
                                for l in vm_sandbox.logged(self.tmp, "ssh-log")))
            # Idempotent: a second run refuses while the change is in; cleanup is the operator's too.
            self.assertEqual(call("run")[0], 1)
            rc, _, err = call("cleanup")
            self.assertEqual(rc, 0, err)
            self.assertEqual(len([l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]), 2)
            self.assertEqual(self._operator_lines()[3:], [
                "sysop : TTY=pts/0 ; PWD={home} ; USER=root ; COMMAND=nft delete table inet acl-change",
                "sysop : TTY=pts/0 ; PWD={home} ; USER=root ; COMMAND=ip route del blackhole 192.168.126.11/32",
                "sysop : TTY=pts/0 ; PWD={home} ; USER=root ; COMMAND=sysctl -w net.netfilter.nf_conntrack_max=65536",
            ])
            self.assertNotIn("acl-change", shell.run("nft list tables\n")[1])
            self.assertFalse((self.tmp / "home" / "acl-change.nft").exists())
            self.assertEqual(call("recovery")[0], 0)
            self.assertEqual(call("cleanup")[0], 0)
            # The operator cannot log in: the run fails and the executor takes the change back.
            (self.tmp / "operator-down").touch()
            rc, _, err = call("run")
            self.assertEqual(rc, 1)
            self.assertIn("the operator session failed", err)
            self.assertEqual(call("recovery")[0], 0)
            (self.tmp / "operator-down").unlink()
            # Cleanup without the operator: root takes everything back.
            self.assertEqual(call("run")[0], 0)
            (self.tmp / "operator-down").touch()
            rc, _, err = call("cleanup")
            self.assertEqual(rc, 0, err)
            self.assertIn("the executor takes the change back", err)
            self.assertEqual(call("recovery")[0], 0)
            self.assertEqual((self.tmp / "sysctl" / "net.netfilter.nf_conntrack_max").read_text().strip(), "65536")
            (self.tmp / "operator-down").unlink()
            # Self-recovery: the guard's undo (root) takes the change back when cleanup never comes.
            for timer in node_guard_fakes.timers(self.env):
                (Path(self.env["FAKE_SYSTEMD"]) / timer).unlink()
            self.assertEqual(call("run")[0], 0)
            undo = Path(self.env["OPSJOB_STATE_ROOT"]) / "cfg-acl-change.undo"
            self.assertNotIn("sysop", undo.read_text())
            rc, _, err = shell.run(f"bash {shlex.quote(str(undo))}\n")
            self.assertEqual(rc, 0, err)
            self.assertEqual(call("recovery")[0], 0)
        finally:
            shell.close()

    def test_a_change_that_cuts_the_tunnel_probe_is_undone_on_the_spot(self) -> None:
        firewall = load("vmhost_firewall_executor")
        params = self.params("vmhost.firewall")
        front = self.tmp / "hv-front.sh"
        front.write_text("#!/bin/bash\nread -r req; echo \"$req\" >>\"$VM_SANDBOX/hv-log\"; [[ -e \"$VM_SANDBOX/probe-ok\" ]]\n")
        front.chmod(0o755)
        env = {**self.env, "VM_SANDBOX_HV_FRONT": str(front)}
        shell = vm_sandbox.NetnsShell(self.tmp, env, "ip link add ens18 type dummy; ip addr add 192.168.124.11/24 dev ens18; ip link set ens18 up")
        try:
            vm_sandbox.master(self.tmp, "192.168.127.21")
            rc, _, err = vm_sandbox.runner_call(firewall, "vmhost.firewall", params, "run", env, shell=shell)
            self.assertEqual(rc, 1)
            self.assertIn("undoing it", err)
            self.assertEqual(vm_sandbox.logged(self.tmp, "hv-log"), ["probe 192.168.124.11"])
            self.assertNotIn("web-guard", shell.run("nft list tables\n")[1])
            (self.tmp / "probe-ok").touch()
            rc, _, err = vm_sandbox.runner_call(firewall, "vmhost.firewall", params, "run", env, shell=shell)
            self.assertEqual(rc, 0, err)
            self.assertIn("web-guard", shell.run("nft list tables\n")[1])
            self.assertEqual(vm_sandbox.runner_call(firewall, "vmhost.firewall", params, "cleanup", env, shell=shell)[0], 0)
            self.assertEqual(vm_sandbox.runner_call(firewall, "vmhost.firewall", params, "recovery", env, shell=shell)[0], 0)
            # Root mode leaves no operator command, no operator login and no file (rv-t4o2 N6).
            self.assertEqual(vm_sandbox.logged(self.tmp, "operator-log"), [])
            self.assertEqual([l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login sysop")], [])
        finally:
            shell.close()

    # ---------------------------------------------------------------- 66 helper

    def _helper_env(self) -> dict[str, str]:
        bindir = self.tmp / "hv"
        bindir.mkdir(exist_ok=True)
        (bindir / "t4-hv-exec").write_bytes((HV_DIR / "t4-hv-exec").read_bytes())
        (bindir / "t4-hv-exec").chmod(0o755)
        build_hv_helper(bindir / "t4-hv-exec-root")
        qmp = self.tmp / "qmp"
        qmp.mkdir(exist_ok=True)
        return {**self.env, "HV_HELPER_DIR": str(bindir), "HV_SUDO": str(self.tmp / "vm-bin" / "sudo"),
                "HV_QMP_DIR": str(qmp), "HV_LINK_DIR": str(self.tmp / "links"), "HV_VM_DIR": str(self.tmp / "vms"),
                "HV_SELF": str(bindir / "t4-hv-exec-root"),
                "HV_MODULE_DIR": "/sys/module", "VM_SANDBOX_HV_FRONT": str(bindir / "t4-hv-exec")}

    def _qmp_server(self, vmid: int):
        """A fake QMP socket for one VM: greets, accepts capabilities, records set_link."""
        import socket
        import threading
        path = self.tmp / "qmp" / f"{vmid}.qmp"
        server = socket.socket(socket.AF_UNIX)
        server.bind(str(path))
        server.listen(4)
        seen: list[dict] = []

        def serve() -> None:
            while True:
                try:
                    conn, _ = server.accept()
                except OSError:
                    return
                f = conn.makefile("rw")
                f.write(json.dumps({"QMP": {"version": {}}}) + "\n")
                f.flush()
                for line in f:
                    msg = json.loads(line)
                    seen.append(msg)
                    f.write(json.dumps({"return": {}}) + "\n")
                    f.flush()
                conn.close()
        threading.Thread(target=serve, daemon=True).start()
        self.addCleanup(server.close)
        return seen

    def _helper(self, env: dict[str, str], request: str, guard: str = "expire_after=1800 guard_hold=960") -> subprocess.CompletedProcess:
        return subprocess.run([env["VM_SANDBOX_HV_FRONT"]], input=f"{request}\n{guard}\n", env=env, capture_output=True,
                              text=True, timeout=60)

    def test_hypervisor_link_down_cleanup_self_recovery_and_refusals(self) -> None:
        env = self._helper_env()
        seen = self._qmp_server(202)
        self.assertEqual(self._helper(env, "link-check 202 net0").stdout.strip(), "up")
        done = self._helper(env, "link-down 202 net0")
        self.assertEqual(done.returncode, 0, done.stderr)
        sets = [m["arguments"] for m in seen if m.get("execute") == "set_link"]
        self.assertEqual(sets, [{"name": "net0", "up": False}])
        self.assertEqual(self._helper(env, "link-state 202 net0").stdout.strip(), "down")
        self.assertEqual(node_guard_fakes.armed_seconds(env, "link-202-net0"), [1800])
        self.assertEqual(self._helper(env, "link-down 202 net0").returncode, 1)
        for _ in range(2):
            done = self._helper(env, "link-cleanup 202 net0")
            self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([m["arguments"]["up"] for m in seen if m.get("execute") == "set_link"], [False, True, True])
        self.assertEqual(self._helper(env, "link-state 202 net0").stdout.strip(), "up")
        self.assertEqual(node_guard_fakes.unit_record(env, "link-202-net0"), [])
        # Self-recovery: the guard's undo calls the root helper's restore by itself.
        self.assertEqual(self._helper(env, "link-down 202 net0").returncode, 0)
        fired = node_guard_fakes.fire(env, "link-202-net0", extra_env=env)
        self.assertEqual(fired.returncode, 0, fired.stderr)
        self.assertEqual(seen[-1]["arguments"], {"name": "net0", "up": True})
        self.assertEqual(self._helper(env, "link-state 202 net0").stdout.strip(), "up")
        # 66 keeps no boot rule outside its state root (design 3-5 rule 5): the test roots stand in for /run.
        # Refusals: not in the table, malformed, actions the front does not pass, missing guard values.
        for request in ("link-down 201 net0", "link-down 201 net4", "link-down 202 net1", "link-down 206 net0",
                        "qdisc-apply tap201i0 100 0 0 0", "qdisc-apply tap206i1 100 0 0 0", "qdisc-apply wg0 1 0 0 0",
                        "link-restore 202 net0", "probe 192.168.230.119", "probe 10.250.0.1", "shell id",
                        "link-down 202 net0; id", "link-down $(id) net0"):
            with self.subTest(request=request):
                before = len(seen)
                done = self._helper(env, request)
                self.assertEqual(done.returncode, 3, (done.stdout, done.stderr))
                self.assertEqual(len(seen), before)
        done = self._helper(env, "link-down 202 net0", guard="")
        self.assertEqual(done.returncode, 3)

    def test_hypervisor_tap_queue_on_a_real_kernel(self) -> None:
        env = self._helper_env()
        shell = vm_sandbox.NetnsShell(self.tmp, env, "ip link add tap203i0 type veth peer name v203; ip link set tap203i0 up")
        front = env["VM_SANDBOX_HV_FRONT"]
        call = lambda req: shell.run(f"printf '%s\\nexpire_after=1800 guard_hold=960\\n' {shlex.quote(req)} | {shlex.quote(front)}\n")
        try:
            self.assertEqual(call("qdisc-check tap203i0")[1].strip(), "default")
            rc, _, err = call("qdisc-apply tap203i0 100 10 0.5 8000")
            self.assertEqual(rc, 0, err)
            self.assertIn("qdisc netem 1a7e: root", shell.run("tc qdisc show dev tap203i0 root\n")[1])
            self.assertEqual(call("qdisc-apply tap203i0 100 10 0.5 8000")[0], 1)
            self.assertEqual(call("qdisc-state tap203i0")[1].strip(), "ours")
            for _ in range(2):
                self.assertEqual(call("qdisc-cleanup tap203i0")[0], 0)
            self.assertEqual(call("qdisc-state tap203i0")[1].strip(), "default")
            self.assertEqual(call("qdisc-apply tap203i0 0 0 0 0")[0], 3)
            self.assertEqual(call("qdisc-apply tap203i0 100 200 0 0")[0], 3)
            # Self-recovery on the real kernel.
            self.assertEqual(call("qdisc-apply tap203i0 50 0 0 0")[0], 0)
            undo = Path(env["OPSJOB_STATE_ROOT"]) / "link-tap203i0.undo"
            self.assertEqual(shell.run(f"bash {shlex.quote(str(undo))}\n")[0], 0)
            self.assertEqual(call("qdisc-state tap203i0")[1].strip(), "default")
        finally:
            shell.close()

    def test_hypervisor_executors_send_one_request_through_the_forced_command(self) -> None:
        env = self._helper_env()
        seen = self._qmp_server(205)
        state = load("vmlink_state_executor")
        params = self.params("vmlink.state", vmid=205, net="net0")
        rc, _, err = vm_sandbox.runner_call(state, "vmlink.state", params, "run", env)
        self.assertEqual(rc, 1)
        self.assertIn("control connection to 192.168.122.1 is down", err)
        vm_sandbox.master(self.tmp, "192.168.122.1")
        rc, _, err = vm_sandbox.runner_call(state, "vmlink.state", params, "run", env)
        self.assertEqual(rc, 0, err)
        self.assertEqual(seen[-1]["arguments"], {"name": "net0", "up": False})
        self.assertEqual(vm_sandbox.runner_call(state, "vmlink.state", params, "recovery", env)[0], 1)
        self.assertEqual(vm_sandbox.runner_call(state, "vmlink.state", params, "cleanup", env)[0], 0)
        self.assertEqual(vm_sandbox.runner_call(state, "vmlink.state", params, "recovery", env)[0], 0)
        calls = [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("call ")]
        self.assertTrue(calls)
        self.assertTrue(all(l == "call hvjob@192.168.122.1 " for l in calls), calls)

    def _qmp_reset_server(self, vmid: int, on_reset=None):
        """A fake QMP socket that records commands and calls on_reset() at a system_reset (the VM reboots)."""
        import socket
        import threading
        path = self.tmp / "qmp" / f"{vmid}.qmp"
        server = socket.socket(socket.AF_UNIX)
        server.bind(str(path))
        server.listen(4)
        seen: list[dict] = []

        def serve() -> None:
            while True:
                try:
                    conn, _ = server.accept()
                except OSError:
                    return
                f = conn.makefile("rw")
                f.write(json.dumps({"QMP": {"version": {}}}) + "\n")
                f.flush()
                for line in f:
                    msg = json.loads(line)
                    seen.append(msg)
                    if msg.get("execute") == "system_reset" and on_reset is not None:
                        on_reset()
                    f.write(json.dumps({"return": {}}) + "\n")
                    f.flush()
                conn.close()
        threading.Thread(target=serve, daemon=True).start()
        self.addCleanup(server.close)
        return seen

    def test_hypervisor_vm_hold_reset_release_self_recovery_and_refusals(self) -> None:
        """vm-* (F83-R memload): hold arms 66's guard and marks the VM, changing nothing; reset resets only a held VM
        (a second cleanup does not reset again); release takes the mark back without a reset; the guard's undo resets a
        held VM by itself; only server VMs (web, WAS, DB) may be reset."""
        env = self._helper_env()
        env["HV_VM_DIR"] = str(self.tmp / "vms")
        seen = self._qmp_reset_server(205)
        resets = lambda: [m for m in seen if m.get("execute") == "system_reset"]  # noqa: E731
        self.assertEqual(self._helper(env, "vm-check 205").stdout.strip(), "free")
        done = self._helper(env, "vm-hold 205")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(resets(), [])
        self.assertEqual(self._helper(env, "vm-state 205").stdout.strip(), "held")
        self.assertEqual(node_guard_fakes.armed_seconds(env, "vm-205"), [1800])
        self.assertEqual(self._helper(env, "vm-hold 205").returncode, 1)
        self.assertEqual(self._helper(env, "vm-check 205").returncode, 1)
        done = self._helper(env, "vm-reset 205")
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "reset"), done.stderr)
        self.assertEqual(len(resets()), 1)
        done = self._helper(env, "vm-reset 205")
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "none"), done.stderr)
        self.assertEqual(len(resets()), 1)
        self.assertEqual(self._helper(env, "vm-state 205").stdout.strip(), "free")
        self.assertEqual(node_guard_fakes.unit_record(env, "vm-205"), [])
        # The failure path: the job never started, so the mark goes without a reset.
        self.assertEqual(self._helper(env, "vm-hold 205").returncode, 0)
        self.assertEqual(self._helper(env, "vm-release 205").returncode, 0)
        self.assertEqual(self._helper(env, "vm-state 205").stdout.strip(), "free")
        self.assertEqual(len(resets()), 1)
        # Self-recovery: no cleanup comes; the guard's undo resets the held VM.
        self.assertEqual(self._helper(env, "vm-hold 205").returncode, 0)
        fired = node_guard_fakes.fire(env, "vm-205", extra_env=env)
        self.assertEqual(fired.returncode, 0, fired.stderr)
        self.assertEqual(len(resets()), 2)
        self.assertEqual(self._helper(env, "vm-state 205").stdout.strip(), "free")
        # Refusals: the router, the load generator, other VMs, malformed, the undo verb, missing guard values.
        for request in ("vm-hold 201", "vm-reset 201", "vm-hold 206", "vm-hold 999", "vm-hold 205 205", "vm-restore 205",
                        "vm-hold 205; id", "vm-reset $(id)"):
            with self.subTest(request=request):
                before = len(seen)
                done = self._helper(env, request)
                self.assertEqual(done.returncode, 3, (done.stdout, done.stderr))
                self.assertEqual(len(seen), before)
        self.assertEqual(self._helper(env, "vm-hold 205", guard="").returncode, 3)
        self.assertEqual(self._helper(env, "vm-state 205").stdout.strip(), "free")

    def test_helper_arms_before_every_change_and_the_installed_copy_is_the_build(self) -> None:
        """Design 6-1 "66 도우미 가드 시험" (1): in every branch that changes something, arm comes first.
        (2) the installed copy's checksum is the repository's: build.py --check, and version answers it."""
        source = hv_helper_source().decode()
        self.assertTrue(NodeGuardTests._arms(source.encode()))
        self.assertIn(self.common_guard().decode(), source)
        self.assertNotIn("@LINKS@", source)
        branches = dict(re.findall(r"(?m)^  ([a-z-]+)\) (.*?)(?=^  [a-z-]+\)|^  \*\))", source, re.S))
        changes = {"link-down": "qmp_set_link", "qdisc-apply": "tc qdisc add", "vm-hold": ': >"$vmark"'}
        for action, change in changes.items():
            body = branches[action]
            self.assertLess(body.index('arm "$('), body.index(change), action)
            self.assertIn("need_guard", body.split('arm "$(')[0])
        # No other branch changes anything without a guard: restore is the guard's own undo, cleanup postpones first.
        for action, body in branches.items():
            if action in changes:
                continue
            if "qmp_set_link" in body or "link_restore" in body or "tc qdisc del" in body or "qdisc_remove" in body:
                self.assertIn(action, ("link-cleanup", "qdisc-cleanup", "link-restore"), action)
                if action != "link-restore":
                    self.assertLess(body.index("guard_postpone"), min(body.find(x) for x in ("link_restore", "qdisc_remove") if x in body))
            # The VM reset (F83-R) is a cleanup or the guard's own undo, never a change of its own.
            if "qmp_reset" in body:
                self.assertIn(action, ("vm-reset", "vm-restore"), action)
                if action == "vm-reset":
                    self.assertLess(body.index("guard_postpone"), body.index("qmp_reset"))
        done = subprocess.run([sys.executable, str(HV_DIR / "build.py"), "--check"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        expected = json.loads((HV_DIR / "t4-hv-exec.sha256.json").read_text())
        self.assertEqual(json.loads(subprocess.run([sys.executable, str(HV_DIR / "build.py"), "--sha256"], capture_output=True,
                                                   text=True, check=True).stdout), expected)
        # The repository keeps no copy with addresses (design 2-5): only the template and the checksums.
        self.assertFalse((HV_DIR / "t4-hv-exec-root").exists())
        env = self._helper_env()
        self.assertEqual(json.loads(self._helper(env, "version", guard="").stdout), expected)
        # A drifted copy shows: version answers a different checksum.
        (Path(env["HV_HELPER_DIR"]) / "t4-hv-exec-root").write_text(source + "# drift\n")
        self.assertNotEqual(json.loads(self._helper(env, "version", guard="").stdout), expected)
        # The helper names nothing of the testbed in what it leaves on 66's journal (units are run-r<hex>).
        self.assertIn("--description= ", source)

    # ---------------------------------------------------------------- processes and units

    def test_router_resource_cpu_and_conntrack_cleanup_and_self_recovery(self) -> None:
        res = load("router_resource_executor")
        program = vm_common.node_program(res.NODE_BODY)
        for mode, args, job in (("cpu", ["cpu", "1", "0", "60"], "burnin"), ("conntrack", ["conntrack", "0", "2000", "60"], "tablefill")):
            with self.subTest(mode=mode):
                done = vm_sandbox.node_call(program, ["run", *args], self.env)
                self.assertEqual(done.returncode, 0, done.stderr)
                pgid = int((Path(self.env["OPSJOB_STATE_ROOT"]) / f"{job}.pgid").read_text())
                os.killpg(pgid, 0)
                self.assertEqual(vm_sandbox.node_call(program, ["state", *args], self.env).stdout.decode().strip(), "ours")
                if mode == "conntrack":
                    for _ in range(100):
                        if len(vm_sandbox.logged(self.tmp, "conntrack")) >= 50:
                            break
                        time.sleep(0.1)
                    self.assertGreater(len(vm_sandbox.logged(self.tmp, "conntrack")), 0)
                done = vm_sandbox.node_call(program, ["cleanup", *args], self.env)
                self.assertEqual(done.returncode, 0, done.stderr)
                with self.assertRaises(ProcessLookupError):
                    os.killpg(pgid, 0)
                self.assertEqual(vm_sandbox.logged(self.tmp, "conntrack"), [])
                self.assertEqual(vm_sandbox.node_call(program, ["state", *args], self.env).stdout.decode().strip(), "default")
                # Self-recovery.
                self.assertEqual(vm_sandbox.node_call(program, ["run", *args], self.env).returncode, 0)
                pgid = int((Path(self.env["OPSJOB_STATE_ROOT"]) / f"{job}.pgid").read_text())
                fired = self.fire(job)
                self.assertEqual(fired.returncode, 0, fired.stderr)
                with self.assertRaises(ProcessLookupError):
                    os.killpg(pgid, 0)
                self.assertEqual(vm_sandbox.node_call(program, ["state", *args], self.env).stdout.decode().strip(), "default")
        # reboot arms nothing and asks systemd for a reboot (a fake here) a moment later.
        fake = self.tmp / "vm-bin" / "systemctl"
        fake.write_text("#!/bin/bash\necho \"$*\" >>\"$VM_SANDBOX/reboot-log\"\n")
        fake.chmod(0o755)
        done = vm_sandbox.node_call(program, ["run", "reboot", "0", "0", "0"], self.env)
        self.assertEqual(done.returncode, 0, done.stderr)
        for _ in range(50):
            if vm_sandbox.logged(self.tmp, "reboot-log"):
                break
            time.sleep(0.1)
        self.assertEqual(vm_sandbox.logged(self.tmp, "reboot-log"), ["reboot"])
        self.assertEqual(node_guard_fakes.unit_record(self.env, "restart"), [])

    def test_server_stress_modes_cleanup_and_self_recovery(self) -> None:
        stress = load("vmhost_stress_executor")
        program = vm_common.node_program(stress.NODE_BODY)
        work = self.tmp / "data"
        work.mkdir()
        cases = (("cpu", ["cpu", "1", "0", "-", "0", "0", "60"], "burnin", None),
                 ("memhog", ["memhog", "0", "16", "-", "0", "0", "60"], "memhold", None),
                 ("io", ["io", "0", "4", str(work), "0", "0", "60"], "iobench", work / ".iobench.dat"),
                 ("fill", ["fill", "0", "8", str(work), "99", "1", "0"], "bulkcopy", work / ".bulkcopy.part"))
        for mode, args, job, artifact in cases:
            with self.subTest(mode=mode):
                done = vm_sandbox.node_call(program, ["run", *args], self.env)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(vm_sandbox.node_call(program, ["state", *args], self.env).stdout.decode().strip(), "ours")
                self.assertEqual(vm_sandbox.node_call(program, ["run", *args], self.env).returncode, 1)
                if artifact is not None and mode == "fill":
                    self.assertEqual(artifact.stat().st_size, 8 * 1024 * 1024)
                for _ in range(2):
                    done = vm_sandbox.node_call(program, ["cleanup", *args], self.env)
                    self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(vm_sandbox.node_call(program, ["state", *args], self.env).stdout.decode().strip(), "default")
                if artifact is not None:
                    self.assertFalse(artifact.exists())
                self.assertEqual(vm_sandbox.node_call(program, ["run", *args], self.env).returncode, 0)
                record = node_guard_fakes.unit_record(self.env, job)
                rule = Path(record[2]).read_text()
                if artifact is not None:
                    self.assertIn(f"r! {artifact}", rule)
                fired = self.fire(job)
                self.assertEqual(fired.returncode, 0, fired.stderr)
                self.assertEqual(vm_sandbox.node_call(program, ["state", *args], self.env).stdout.decode().strip(), "default")

    def test_memprocs_job_splits_into_workers_and_brings_the_service_back(self) -> None:
        """memprocs (F80-P): a job of P python3 workers that together hold N MiB, each worker at most half the
        service's largest process, so the kernel's OOM killer picks the service and not the job. Preflight refuses
        when the service is down or its largest process is not twice a worker; cleanup and the guard's undo stop
        the job and start the service again (systemd's OOMPolicy=stop leaves it down)."""
        stress = load("vmhost_stress_executor")
        program = vm_common.node_program(stress.NODE_BODY)
        units = self.tmp / "units"
        units.mkdir(exist_ok=True)
        (units / "postgresql@16-main.service-state").write_text("active\n")
        (units / "postgresql@16-main.cgroup").write_text("/system.slice/pg.service\n")
        cg = self.tmp / "cgroup" / "system.slice" / "pg.service"
        cg.mkdir(parents=True)
        env = {**self.env, "UNIT_CGROUP_ROOT": str(self.tmp / "cgroup")}
        # The service's largest process: 48 MiB resident (twice a 16 MiB worker is 32).
        big = subprocess.Popen([sys.executable, "-c", "import time; b=bytearray(48*1048576); time.sleep(120)"])
        small = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        args = ["memprocs", "2", "32", "-", "0", "0", "60", "postgresql@16-main"]

        def state() -> str:
            return vm_sandbox.node_call(program, ["state", *args], env).stdout.decode().strip()

        def workers() -> list[int]:
            pgid = int((self.tmp / "state" / "extract.pgid").read_text())
            found = []
            for proc in Path("/proc").iterdir():
                if proc.name.isdigit():
                    try:
                        if os.getpgid(int(proc.name)) == pgid and (proc / "comm").read_text().startswith("python"):
                            found.append(int(proc.name))
                    except (ProcessLookupError, FileNotFoundError, PermissionError):
                        pass
            return found

        try:
            for _ in range(50):
                if "VmRSS" in (Path(f"/proc/{big.pid}/status").read_text()) and int(
                        [l for l in Path(f"/proc/{big.pid}/status").read_text().splitlines() if l.startswith("VmRSS")][0].split()[1]) > 40000:
                    break
                time.sleep(0.1)
            # Preflight: the service's largest process must be twice a worker.
            (cg / "cgroup.procs").write_text(f"{small.pid}\n")
            done = vm_sandbox.node_call(program, ["check", *args], env)
            self.assertEqual(done.returncode, 1)
            self.assertIn(b"is not twice a worker", done.stderr)
            (cg / "cgroup.procs").write_text(f"{small.pid}\n{big.pid}\n")
            # Preflight: the service must be up (a down service is not the default state either).
            (units / "postgresql@16-main.service-state").write_text("inactive\n")
            self.assertEqual(vm_sandbox.node_call(program, ["check", *args], env).returncode, 1)
            self.assertEqual(state(), "postgresql@16-main-down")
            (units / "postgresql@16-main.service-state").write_text("active\n")
            self.assertEqual(state(), "default")
            done = vm_sandbox.node_call(program, ["check", *args], env)
            self.assertEqual(done.returncode, 0, done.stderr)
            # Run: armed first, two workers of 16 MiB each, resident.
            done = vm_sandbox.node_call(program, ["run", *args], env)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(state(), "ours")
            self.assertEqual(vm_sandbox.node_call(program, ["run", *args], env).returncode, 1)
            pids = []
            for _ in range(100):
                pids = workers()
                rss = [int([l for l in Path(f"/proc/{pid}/status").read_text().splitlines() if l.startswith("VmRSS")][0].split()[1])
                       for pid in pids] if len(pids) == 2 else []
                if len(rss) == 2 and min(rss) >= 16 * 1024:
                    break
                time.sleep(0.1)
            self.assertEqual(len(pids), 2)
            self.assertGreaterEqual(min(rss), 16 * 1024)
            # What systemd does when the kernel kills one of the unit's processes (OOMPolicy=stop): the unit goes down.
            (units / "postgresql@16-main.service-state").write_text("inactive\n")
            self.assertEqual(state(), "ours")
            for _ in range(2):
                done = vm_sandbox.node_call(program, ["cleanup", *args], env)
                self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(workers() if (self.tmp / "state" / "extract.pgid").exists() else [], [])
            self.assertEqual(state(), "default")
            self.assertIn("start postgresql@16-main", vm_sandbox.logged(self.tmp, "service-log"))
            # Self-recovery: the connection is lost and cleanup never comes; the guard's undo stops the job and
            # starts the service. The undo has the same bounded bring-back (v4 REVIVE) with the bounds of the run that
            # armed it: here the stop hangs in deactivating, the undo kills that unit after the stop wait and starts it.
            bounded = {**env, "REVIVE_STOP_WAIT": "1", "REVIVE_TOTAL": "10"}
            done = vm_sandbox.node_call(program, ["run", *args], bounded)
            self.assertEqual(done.returncode, 0, done.stderr)
            undo = (Path(env["OPSJOB_STATE_ROOT"]) / "extract.undo").read_text()
            self.assertIn("revive_up ()", undo)
            self.assertIn("revive_up " + str(self.tmp / "vm-bin" / "unit-ctl") + " postgresql@16-main 1 10", undo)
            (units / "postgresql@16-main.service-state").write_text("deactivating\n")
            fired = node_guard_fakes.fire(env, "extract", extra_env=env)
            self.assertEqual(fired.returncode, 0, fired.stderr)
            self.assertEqual(state(), "default")
            self.assertEqual(vm_sandbox.logged(self.tmp, "service-log")[-2:], ["kill postgresql@16-main", "start postgresql@16-main"])
            self.assertEqual(vm_sandbox.logged(self.tmp, "service-log").count("start postgresql@16-main"), 2)
        finally:
            vm_sandbox.node_call(program, ["cleanup", *args], env)
            big.kill(); small.kill(); big.wait(); small.wait()

    def test_memprocs_revive_is_bounded_and_kills_a_hung_stop(self) -> None:
        """v4 REVIVE (F80-P third recording): when the kernel kills only the postmaster's children, the unit can hang in
        deactivating for its 1 hour stop timeout and a plain start waits behind it. The bring-back waits for the stop
        at most REVIVE_STOP_WAIT, then SIGKILLs that unit, resets it and starts it without blocking, all within
        REVIVE_TOTAL, and says each step; past the bound cleanup fails (DIRTY). The guard's undo does the same."""
        stress = load("vmhost_stress_executor")
        program = vm_common.node_program(stress.NODE_BODY)
        units = self.tmp / "units"
        units.mkdir(exist_ok=True)
        unit = units / "postgresql@16-main.service-state"
        args = ["memprocs", "2", "32", "-", "0", "0", "60", "postgresql@16-main"]
        env = {**self.env, "REVIVE_STOP_WAIT": "2", "REVIVE_TOTAL": "8"}

        def cleanup() -> tuple[subprocess.CompletedProcess, float]:
            started = time.monotonic()
            done = vm_sandbox.node_call(program, ["cleanup", *args], env, timeout=60)
            return done, time.monotonic() - started

        def service_log() -> list[str]:
            return vm_sandbox.logged(self.tmp, "service-log")
        # Already active: nothing to do, said once.
        unit.write_text("active\n")
        done, _ = cleanup()
        self.assertEqual(done.returncode, 0, done.stderr)
        # bash SECONDS can tick over between the start and the first read: +0s or +1s.
        self.assertRegex(done.stdout, rb"revive postgresql@16-main\.service: active at \+[01]s")
        self.assertEqual(service_log(), [])
        # Down (OOMPolicy=stop finished): reset-failed and a non-blocking start, then active.
        unit.write_text("failed\n")
        done, _ = cleanup()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(b"failed, reset-failed and start", done.stdout)
        self.assertEqual(unit.read_text().strip(), "active")
        self.assertIn("ctl start --no-block postgresql@16-main.service", vm_sandbox.logged(self.tmp, "unit-log"))
        self.assertIn("ctl reset-failed postgresql@16-main.service", vm_sandbox.logged(self.tmp, "unit-log"))
        # A hung stop: deactivating past REVIVE_STOP_WAIT, then SIGKILL to that unit only, then started.
        unit.write_text("deactivating\n")
        done, took = cleanup()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertRegex(done.stdout, rb"still deactivating after [23]s, systemctl kill -s SIGKILL at \+\d+s")
        self.assertEqual(unit.read_text().strip(), "active")
        self.assertIn("ctl kill -s SIGKILL postgresql@16-main.service", vm_sandbox.logged(self.tmp, "unit-log"))
        self.assertEqual(service_log()[-2:], ["kill postgresql@16-main", "start postgresql@16-main"])
        self.assertLess(took, 8)
        # Past the bound: the stop does not end even after the kill; cleanup fails within REVIVE_TOTAL (DIRTY).
        unit.write_text("deactivating\n")
        (units / "postgresql@16-main.kill-ignored").touch()
        done, took = cleanup()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(b"not active after 8s (last deactivating)", done.stderr)
        self.assertLess(took, 20)
        (units / "postgresql@16-main.kill-ignored").unlink()
        # A start that fails is not waited out.
        unit.write_text("failed\n")
        (units / "postgresql@16-main.start-fails").touch()
        done, took = cleanup()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(b"start failed at", done.stderr)
        self.assertLess(took, 5)
        (units / "postgresql@16-main.start-fails").unlink()
        # A start that is still inactive, then activating, a moment after the non-blocking start is waited for within
        # the bound (review RVREVIVE L), not taken as a failure.
        unit.write_text("failed\n")
        (units / "postgresql@16-main.start-slow").touch()
        done, took = cleanup()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(unit.read_text().strip(), "active")
        self.assertRegex(done.stdout, rb"revive postgresql@16-main\.service: active at \+\d+s")
        self.assertLess(took, 8)
        (units / "postgresql@16-main.start-slow").unlink()
        # Only the role's own unit can be named (the fixed table): nothing else is killed or started.
        base = {"host": "192.168.133.31", "node": "dbsvr01", "mode": "memprocs", "processes": 6, "mib": 6144,
                "runtime_seconds": 1500}
        for other in ("sshd", "systemd-journald", "lucida-agent", "tomcat10", "postgresql@16-main.service"):
            with self.subTest(revive_unit=other):
                with self.assertRaises(ExecutorError):
                    stress.check_parameters(dict(base, revive_unit=other))

    def test_memprocs_revive_bounds_fit_the_f80p_cleanup_bound(self) -> None:
        """v4 REVIVE: one cleanup bound for the executor and the dispatchers: the manifest's cleanup timeout, never below
        900 s (the executor's bound before; review RVREVIVE M: the k8s.image release cleanups can take about 510 s).
        F80-P says 5 minutes, so 900 s and the dispatcher waits 960 s; a manifest over 15 minutes gets its own value.
        A zero, negative or unreadable value falls back to the defaults with a warning, never refusing the cleanup. The
        bring-back's total (180 s) plus the job's own stop (TERM, 30 s, then KILL) fits even inside the manifest's 5
        minutes."""
        common = sys.modules["executor_common"]
        plan = compiler.compile_plan("f80-p-petition-db-job-memory-oom-stops-postgres")
        cleanup = common.plan_cleanup_seconds(plan)
        self.assertEqual(cleanup, 300)
        self.assertEqual(common.CLEANUP_FLOOR_SECONDS, common.EXECUTE_TIMEOUT_SECONDS)
        self.assertEqual(common.executor_timeout_seconds(plan, "cleanup"), 900)
        self.assertEqual(common.executor_timeout_seconds(plan, "run"), common.EXECUTE_TIMEOUT_SECONDS)
        self.assertEqual(common.dispatch_timeout_seconds(plan, "cleanup"), 960)
        self.assertEqual(common.dispatch_timeout_seconds(plan, "run"), 1200)
        for value, bounds in (("10m", (900, 960)), ("15m", (900, 960)), ("20m", (1200, 1260)), (1500, (1500, 1560))):
            with self.subTest(timeout=value):
                other = json.loads(json.dumps(plan))
                other["controller"]["runtime"]["cleanup"]["timeout"] = value
                self.assertEqual((common.executor_timeout_seconds(other, "cleanup"),
                                  common.dispatch_timeout_seconds(other, "cleanup")), bounds)
        import contextlib
        import io
        for value in ("0s", 0, -60, "soon", "5 minutes", True):
            with self.subTest(bad=value):
                other = json.loads(json.dumps(plan))
                other["controller"]["runtime"]["cleanup"]["timeout"] = value
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    bounds = (common.executor_timeout_seconds(other, "cleanup"), common.dispatch_timeout_seconds(other, "cleanup"))
                self.assertEqual(bounds, (common.EXECUTE_TIMEOUT_SECONDS, 1200))
                self.assertIn("is not a positive duration; the default bound applies", err.getvalue())
        no_bound = json.loads(json.dumps(plan))
        del no_bound["controller"]["runtime"]["cleanup"]["timeout"]
        self.assertEqual(common.executor_timeout_seconds(no_bound, "cleanup"), common.EXECUTE_TIMEOUT_SECONDS)
        self.assertEqual(common.dispatch_timeout_seconds(no_bound, "cleanup"), 1200)
        # The floor covers every executor's in-node cleanup wait (cleanup_wait=..., CLEANUP_WAIT) with 60 s to spare.
        waits = []
        for path in PROFILES.glob("*.py"):
            text = path.read_text()
            waits += [int(w) for w in re.findall(r'cleanup_wait=(\d+)s', text)]
            waits += [int(w) for w in re.findall(r'CLEANUP_WAIT = b"(\d+)s"', text)]
        self.assertGreater(len(waits), 10)
        self.assertLessEqual(max(waits) + 60, common.CLEANUP_FLOOR_SECONDS)
        body = load("vmhost_stress_executor").NODE_BODY.decode()
        total = int(re.search(r'revive_total="\$\{REVIVE_TOTAL:-(\d+)\}"', body).group(1))
        stop_wait = int(re.search(r'revive_stop_wait="\$\{REVIVE_STOP_WAIT:-(\d+)\}"', body).group(1))
        group_stop = 30   # GROUP_FUNCTIONS group_stop: TERM, up to 30 one-second waits, then KILL
        self.assertIn("for _ in $(seq 1 30); do group_live || break; sleep 1; done", vm_common.GROUP_FUNCTIONS.decode())
        self.assertLess(stop_wait, total)
        self.assertLess(total + group_stop + 30, cleanup)   # 30 s of room for ssh and the state reads

    def test_the_executor_cli_runs_cleanup_under_the_cleanup_bound(self) -> None:
        """Review RVREVIVE L: main_for hands execute the cleanup bound for cleanup and the default for the other actions.
        A plan whose manifest says 20m (over the floor) makes the two differ."""
        common = sys.modules["executor_common"]
        stress = load("vmhost_stress_executor")
        slug = "f80-p-petition-db-job-memory-oom-stops-postgres"
        real = common.compiler.compile_plan

        def twenty(name):
            plan = real(name)
            plan["controller"]["runtime"]["cleanup"]["timeout"] = "20m"
            return plan
        plan = real(slug)
        seen = []
        for action in ("cleanup", "run", "recovery"):
            argv = ["x", action, "--scenario", slug, "--live", "--plan-digest", plan["plan_digest"],
                    "--confirm", common.confirmation_for(plan)]
            with unittest.mock.patch.object(sys, "argv", argv), \
                    unittest.mock.patch.object(common.compiler, "compile_plan", twenty), \
                    unittest.mock.patch.object(common, "execute", lambda a, s, timeout: seen.append((action, timeout)) or 0):
                self.assertEqual(common.main_for("vmhost.stress", stress.build_invocation, stress.validate), 0)
        self.assertEqual(seen, [("cleanup", 1200), ("run", 900), ("recovery", 900)])

    def test_memprocs_parameters_name_the_role_service_and_even_workers(self) -> None:
        stress = load("vmhost_stress_executor")
        good = {"host": "192.168.133.31", "node": "dbsvr01", "mode": "memprocs", "processes": 6, "mib": 6144,
                "runtime_seconds": 1500, "revive_unit": "postgresql@16-main"}
        self.assertEqual(stress.check_parameters(good),
                         ["memprocs", "6", "6144", "-", "0", "0", "1500", "postgresql@16-main"])
        self.assertEqual(stress.check_parameters(dict(good, host="192.168.127.41", node="db01"))[-1], "postgresql@16-main")
        bad = (dict(good, revive_unit="tomcat10"), dict(good, processes=1), dict(good, processes=17),
               dict(good, mib=6145), dict(good, processes=8, mib=64), dict(good, runtime_seconds=30),
               dict(good, cpu_workers=0), {k: v for k, v in good.items() if k != "revive_unit"},
               dict(good, node="loadgen", host="192.168.133.10"),
               {"host": "192.168.133.31", "node": "dbsvr01", "mode": "memprocs", "cpu_workers": 6, "mib": 6144,
                "target_dir": "-", "watermark_percent": 0, "reserve_mib": 0, "runtime_seconds": 1500})
        for params in bad:
            with self.subTest(params=params):
                with self.assertRaises(ExecutorError):
                    stress.check_parameters(params)
        self.assertEqual(stress.check_parameters(dict(good, host="192.168.133.21", node="wassvr01",
                                                       revive_unit="tomcat10"))[-1], "tomcat10")
        # The other modes keep their keys exactly; memprocs words do not leak into them.
        cpu = {"host": "192.168.133.21", "node": "wassvr01", "mode": "cpu", "cpu_workers": 2, "mib": 0,
               "target_dir": "-", "watermark_percent": 0, "reserve_mib": 0, "runtime_seconds": 60}
        self.assertEqual(stress.check_parameters(cpu), ["cpu", "2", "0", "-", "0", "0", "60"])
        with self.assertRaises(ExecutorError):
            stress.check_parameters(dict(cpu, revive_unit="tomcat10"))

    def _memload_env(self, cache_mib: int) -> dict[str, str]:
        """The sandbox for memload: 66's helper, a fake /proc/meminfo, a fake runuser (pg_isready answers while the
        file pg-ready is there), a fake ss that logs, and short waits."""
        env = self._helper_env()
        env["HV_VM_DIR"] = str(self.tmp / "vms")
        meminfo = self.tmp / "meminfo"
        self._write_meminfo(cache_mib)
        fakes = self.tmp / "memload-bin"
        fakes.mkdir(exist_ok=True)
        # ss: -K logs the drop; -H (the count after it) prints the lines in the file ss-left (none by default).
        (fakes / "ss").write_text('#!/usr/bin/env bash\nif [[ "$1" == -H* ]]; then cat "$VM_SANDBOX/ss-left" 2>/dev/null; exit 0; fi\n'
                                  'printf "%s\\n" "$*" >>"$VM_SANDBOX/ss-log"\n')
        (fakes / "runuser").write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$*" >>"$VM_SANDBOX/runuser-log"\n'
                                       '[[ -e "$VM_SANDBOX/pg-ready" ]]\n')
        for name in ("ss", "runuser"):
            (fakes / name).chmod(0o755)
        (self.tmp / "pg-ready").touch()
        units = self.tmp / "units"
        units.mkdir(exist_ok=True)
        (units / "postgresql@16-main.service-state").write_text("active\n")
        lru = self.tmp / "lru_gen"
        lru.mkdir(exist_ok=True)
        (lru / "min_ttl_ms").write_text("0\n")
        procsys = self.tmp / "procsys" / "vm"
        procsys.mkdir(parents=True, exist_ok=True)
        (procsys / "min_free_kbytes").write_text("67584\n")
        # The server's boot time: long before any run (a later test step moves it past the run, as a reboot does).
        (self.tmp / "proc-stat").write_text("cpu 1 2 3\nbtime 1000\n")
        (self.tmp / "kconfig").write_text("CONFIG_INET_DIAG=m\nCONFIG_INET_DIAG_DESTROY=y\n")
        env.update({"OPSJOB_MEMINFO": str(meminfo), "OPSJOB_RUNUSER": str(fakes / "runuser"),
                    "OPSJOB_LRU_GEN_DIR": str(lru), "OPSJOB_PROC_SYS": str(self.tmp / "procsys"),
                    "OPSJOB_PROC_STAT": str(self.tmp / "proc-stat"), "OPSJOB_KERNEL_CONFIG": str(self.tmp / "kconfig"),
                    "PATH": f"{fakes}:{env['PATH']}", "MEM_BACK_POLL": "0.2", "MEM_BACK_WAIT": "20",
                    "OPSJOB_SERVICE_WAIT": "10"})
        return env

    def _write_meminfo(self, cache_mib: int, swap_kb: int = 0) -> None:
        text = (f"MemTotal:        8131784 kB\nMemAvailable:    {cache_mib * 1024} kB\nActive(file):    {cache_mib * 512} kB\n"
                f"Inactive(file):  {cache_mib * 512} kB\nSwapTotal:       {swap_kb} kB\n")
        tmp = self.tmp / "meminfo.tmp"
        tmp.write_text(text)
        tmp.replace(self.tmp / "meminfo")

    def _job_rss_kb(self) -> int:
        pidfile = self.tmp / "units" / "petition-export.pid"
        try:
            status = Path(f"/proc/{int(pidfile.read_text())}/status").read_text()
        except (OSError, ValueError):
            return -1
        line = [l for l in status.splitlines() if l.startswith("VmRSS")]
        return int(line[0].split()[1]) if line else -1

    def test_memload_holds_the_vm_runs_the_job_resets_from_66_and_drops_stale_connections(self) -> None:
        """memload (F83-R): preflight asks the server and 66; run has 66 hold the VM (its guard first), then arms the
        server's guard and starts the named job, which grows while the file cache is above its ceiling and hands a
        piece back under its floor; cleanup has 66 reset the VM, drops the WAS servers' connections to the database
        port, waits for the server and its service; a job that cannot start releases 66's hold without a reset."""
        job = load("vmhost_job_executor")
        params = dict(job.CONTRACTS["F83-R"], ramp_mib_s=4)
        env = self._memload_env(cache_mib=1100)
        seen = self._qmp_reset_server(205, on_reset=lambda: os.killpg(
            int((self.tmp / "units" / "petition-export.pid").read_text()), signal.SIGKILL))
        resets = lambda: [m for m in seen if m.get("execute") == "system_reset"]  # noqa: E731
        hv_state = lambda: self._helper(env, "vm-state 205").stdout.strip()  # noqa: E731
        try:
            # Preflight: the file cache must leave room for the job, the server must have no swap, PostgreSQL up.
            self._write_meminfo(1000)
            rc, _, err = vm_sandbox.runner_call(job, "vmhost.job", params, "preflight", env)
            self.assertEqual(rc, 1)
            self.assertIn("MiB of file cache to take", err)
            self._write_meminfo(1100, swap_kb=1024)
            self.assertEqual(vm_sandbox.runner_call(job, "vmhost.job", params, "preflight", env)[0], 1)
            self._write_meminfo(1100)
            # MGLRU's thrashing guard on would turn the hang into an OOM kill: refused.
            (self.tmp / "lru_gen" / "min_ttl_ms").write_text("1000\n")
            rc, _, err = vm_sandbox.runner_call(job, "vmhost.job", params, "preflight", env)
            self.assertEqual(rc, 1)
            self.assertIn("lru_gen min_ttl_ms is 1000", err)
            (self.tmp / "lru_gen" / "min_ttl_ms").write_text("0\n")
            rc, _, err = vm_sandbox.runner_call(job, "vmhost.job", params, "preflight", env)
            self.assertEqual(rc, 0, err)
            self.assertIn("lru_gen min_ttl_ms 0, min_free_kbytes 67584", err)
            # Run needs both control connections (the server's and 66's).
            rc, _, err = vm_sandbox.runner_call(job, "vmhost.job", params, "run", env)
            self.assertEqual(rc, 1)
            self.assertIn("control connection to 192.168.127.41 is down", err)
            vm_sandbox.master(self.tmp, "192.168.127.41")
            vm_sandbox.master(self.tmp, "192.168.122.1")
            rc, _, err = vm_sandbox.runner_call(job, "vmhost.job", params, "run", env)
            self.assertEqual(rc, 0, err)
            self.assertEqual(hv_state(), "held")
            self.assertEqual(node_guard_fakes.armed_seconds(env, "vm-205"), [600 + 600])
            start = [l for l in vm_sandbox.logged(self.tmp, "unit-log") if l.startswith("start ")][-1]
            self.assertTrue(start.startswith("start petition-export|Yearly petition statistics export|RuntimeMaxSec=1560|"
                                             "/usr/bin/python3 -c import ctypes"), start)
            # The job's code spans lines in the log; its arguments close the last one.
            self.assertTrue(any(l.endswith(" 32 48 4 1500") for l in vm_sandbox.logged(self.tmp, "unit-log")))
            # The job grows while the cache is above its ceiling (1100 MiB here) ...
            # (the interpreter alone is under 20 MiB resident even with its pages locked, so 24 MiB means a piece)
            for _ in range(100):
                if self._job_rss_kb() >= 24 * 1024:
                    break
                time.sleep(0.1)
            self.assertGreaterEqual(self._job_rss_kb(), 24 * 1024)
            self._write_meminfo(50)
            time.sleep(1)
            held = self._job_rss_kb()
            time.sleep(1.5)
            self.assertLess(abs(self._job_rss_kb() - held), 8 * 1024)  # inside the band it holds
            # ... and hands a piece back when the cache falls under its floor (other processes growing).
            self._write_meminfo(20)
            for _ in range(200):
                if self._job_rss_kb() < held - 8 * 1024:
                    break
                time.sleep(0.1)
            self.assertLess(self._job_rss_kb(), held - 8 * 1024)
            self.assertEqual(vm_sandbox.runner_call(job, "vmhost.job", params, "recovery", env)[0], 1)
            # Cleanup: 66 resets the VM (the fake reboot ends the job), the WAS connections go, the server and
            # PostgreSQL are back.
            rc, _, err = vm_sandbox.runner_call(job, "vmhost.job", params, "cleanup", env)
            self.assertEqual(rc, 0, err)
            self.assertIn("hypervisor: reset", err)
            self.assertEqual(len(resets()), 1)
            self.assertEqual(vm_sandbox.logged(self.tmp, "ss-log"),
                             ["-K -tn dst 192.168.126.11 dport = :5432"] * 2)
            calls = [l.split()[1] for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("call opsjob@192.168.127.3")]
            self.assertEqual(calls, ["opsjob@192.168.127.31", "opsjob@192.168.127.32"])
            self.assertIn("-u postgres -- pg_isready -q", vm_sandbox.logged(self.tmp, "runuser-log"))
            self.assertEqual(hv_state(), "free")
            self.assertEqual(vm_sandbox.runner_call(job, "vmhost.job", params, "recovery", env)[0], 0)
            # A second cleanup does not reset again, and owes no drop.
            rc, _, err = vm_sandbox.runner_call(job, "vmhost.job", params, "cleanup", env)
            self.assertEqual(rc, 0, err)
            self.assertIn("hypervisor: none", err)
            self.assertEqual(len(resets()), 1)
            self.assertEqual(len(vm_sandbox.logged(self.tmp, "ss-log")), 2)
            rebooted = lambda: (self.tmp / "proc-stat").write_text(f"btime {int(time.time()) + 5}\n")  # noqa: E731
            # A drop that fails after the reset (a WAS unreachable) fails the cleanup and stays owed: the next cleanup
            # gets none from 66, sees the server booted after the run, drops on both WAS servers (loose) and waits.
            self._write_meminfo(1100)
            self.assertEqual(vm_sandbox.runner_call(job, "vmhost.job", params, "run", env)[0], 0)
            (self.tmp / "down-192.168.127.32").touch()
            rc, _, err = vm_sandbox.runner_call(job, "vmhost.job", params, "cleanup", env)
            self.assertEqual(rc, 1)
            self.assertIn("could not drop 192.168.127.32's connections", err)
            self.assertIn("not dropped; cleanup again", err)
            self.assertEqual(len(resets()), 2)
            (self.tmp / "down-192.168.127.32").unlink()
            rebooted()
            (self.tmp / "ss-left").write_text("ESTAB 0 0 192.168.125.11:40000 192.168.126.11:5432\n")
            rc, _, err = vm_sandbox.runner_call(job, "vmhost.job", params, "cleanup", env)
            self.assertEqual(rc, 0, err)  # loose: the server is back with new connections
            self.assertIn("hypervisor: none", err)
            self.assertIn("after the run", err)
            self.assertEqual(len(resets()), 2)
            self.assertEqual(len(vm_sandbox.logged(self.tmp, "ss-log")), 5)
            rc, _, err = vm_sandbox.runner_call(job, "vmhost.job", params, "cleanup", env)
            self.assertEqual((rc, len(vm_sandbox.logged(self.tmp, "ss-log"))), (0, 5), err)
            # Strict right after a reset: a connection still established fails the cleanup.
            (self.tmp / "proc-stat").write_text("btime 1000\n")
            self.assertEqual(vm_sandbox.runner_call(job, "vmhost.job", params, "run", env)[0], 0)
            rc, _, err = vm_sandbox.runner_call(job, "vmhost.job", params, "cleanup", env)
            self.assertEqual(rc, 1)
            self.assertIn("still has 1 connection(s) to 192.168.126.11:5432", err)
            (self.tmp / "ss-left").unlink()
            rebooted()
            self.assertEqual(vm_sandbox.runner_call(job, "vmhost.job", params, "cleanup", env)[0], 0)
            self.assertEqual(len(resets()), 3)
            # 66's guard resets the VM by itself at its deadline (no cleanup came): the mark written at the run still
            # owes the drop, and the late cleanup (none from 66) drops after seeing the reboot. A kernel that cannot
            # destroy sockets is said in the output.
            (self.tmp / "proc-stat").write_text("btime 1000\n")
            self.assertEqual(vm_sandbox.runner_call(job, "vmhost.job", params, "run", env)[0], 0)
            fired = node_guard_fakes.fire(env, "vm-205", extra_env=env)
            self.assertEqual(fired.returncode, 0, fired.stderr)
            self.assertEqual(len(resets()), 4)
            rebooted()
            (self.tmp / "kconfig").write_text("CONFIG_INET_DIAG=m\n# CONFIG_INET_DIAG_DESTROY is not set\n")
            before = len(vm_sandbox.logged(self.tmp, "ss-log"))
            rc, _, err = vm_sandbox.runner_call(job, "vmhost.job", params, "cleanup", env)
            self.assertEqual(rc, 0, err)
            self.assertIn("hypervisor: none", err)
            self.assertIn("socket destroy (INET_DIAG_DESTROY) is no", err)
            self.assertEqual(len(vm_sandbox.logged(self.tmp, "ss-log")), before + 2)
            (self.tmp / "kconfig").write_text("CONFIG_INET_DIAG_DESTROY=y\n")
            # The mark is there but the server never rebooted (66 let go without a reset): its connections are live,
            # nothing is dropped.
            (self.tmp / "proc-stat").write_text("btime 1000\n")
            self.assertEqual(vm_sandbox.runner_call(job, "vmhost.job", params, "run", env)[0], 0)
            self.assertEqual(self._helper(env, "vm-release 205").returncode, 0)
            os.killpg(int((self.tmp / "units" / "petition-export.pid").read_text()), signal.SIGKILL)
            before = len(vm_sandbox.logged(self.tmp, "ss-log"))
            rc, _, err = vm_sandbox.runner_call(job, "vmhost.job", params, "cleanup", env)
            self.assertEqual(rc, 0, err)
            self.assertIn("did not reboot since the run", err)
            self.assertEqual(len(vm_sandbox.logged(self.tmp, "ss-log")), before)
            self.assertEqual(len(resets()), 4)
            # PostgreSQL not back within the wait: cleanup fails (DIRTY), loudly.
            self._write_meminfo(1100)
            self.assertEqual(vm_sandbox.runner_call(job, "vmhost.job", params, "run", env)[0], 0)
            (self.tmp / "pg-ready").unlink()
            rc, _, err = vm_sandbox.runner_call(job, "vmhost.job", params, "cleanup", env)
            self.assertNotEqual(rc, 0)
            self.assertIn("postgresql@16-main is not ready", err)
            (self.tmp / "pg-ready").touch()
            self.assertEqual(vm_sandbox.runner_call(job, "vmhost.job", params, "cleanup", env)[0], 0)
            self.assertEqual(len(resets()), 5)
            # A job that cannot start (PostgreSQL down at the run's own check) releases 66's hold without a reset.
            (self.tmp / "units" / "postgresql@16-main.service-state").write_text("inactive\n")
            rc, _, err = vm_sandbox.runner_call(job, "vmhost.job", params, "run", env)
            self.assertEqual(rc, 1)
            self.assertIn("releasing the hypervisor hold", err)
            self.assertEqual(hv_state(), "free")
            self.assertEqual(len(resets()), 5)
            self.assertFalse((self.tmp / "ctl" / "memload-drop-205").exists())
            self.assertEqual(node_guard_fakes.unit_record(env, "vm-205"), [])
        finally:
            pidfile = self.tmp / "units" / "petition-export.pid"
            if pidfile.exists():
                try:
                    os.killpg(int(pidfile.read_text()), signal.SIGKILL)
                except (ProcessLookupError, ValueError, PermissionError):
                    pass

    def test_memload_parameters_name_the_t_database_vm_and_keep_the_archive_keys(self) -> None:
        job = load("vmhost_job_executor")
        contract = job.CONTRACTS["F83-R"]
        self.assertEqual(job.check_parameters(contract),
                         ["petition-export", "Yearly petition statistics export", "32", "48", "24", "1500",
                          "postgresql@16-main", "205", "192.168.127.31,192.168.127.32", "192.168.126.11", "5432"])
        for change in ({"vmid": 204}, {"node": "was01", "host": "192.168.127.31", "vmid": 203},
                       {"node": "dbsvr01", "host": "192.168.133.31"}, {"file_floor_mib": 4},
                       {"file_ceiling_mib": 40}, {"ramp_mib_s": 0}, {"runtime_seconds": 60}, {"unit": "tb-export"},
                       {"source_dir": "/var/log"}):
            with self.subTest(change=change):
                with self.assertRaises(ExecutorError):
                    job.check_parameters(dict(contract, **change))
        # The floor goes down to 8 MiB (a server with few hot file pages), the ceiling stays 16 MiB above it.
        self.assertEqual(job.check_parameters(dict(contract, file_floor_mib=8, file_ceiling_mib=24))[2:4], ["8", "24"])
        # The archive job keeps its keys exactly; memload words do not leak into it.
        archive = self.params("vmhost.job")
        self.assertEqual(len(job.check_parameters(archive)), 8)
        with self.assertRaises(ExecutorError):
            job.check_parameters(dict(archive, vmid=205))
        # Nothing on the VM names the scenario (design principle 8): the run's stdin carries no scenario id.
        _, stdin = job.build_invocation(vm_sandbox.plan("vmhost.job", "F83-R", contract), "run")
        self.assertNotIn(b"F83", stdin)

    # vmdb.lock mode export as F86-R first used it (2026-12-08); no scenario holds this contract any more.
    EXPORT_SHARE_CONTRACT = {"host": "192.168.127.41", "node": "db01", "mode": "export", "unit": "records-audit-export",
                  "description": "Petition records export for the audit office", "app_name": "records-export",
                  "tables": "petition petition_history petition_answer petition_archive petition_history_archive",
                  "lock_mode": "SHARE", "out_dir": "/pgdata/backup", "probe_table": "petition_history",
                  "min_writes_per_min": 300, "runtime_seconds": 1200}

    def test_export_job_locks_the_tables_while_it_copies_and_is_taken_back(self) -> None:
        """vmdb.lock mode export (F86-R's first design): preflight refuses while the portal writes too little for the lock to fill the
        pools, or when a table, the directory or the space is missing; run arms the guard and starts the named job,
        whose psql reads one script (the lock over every table, one COPY each) and writes through xz; cleanup stops the
        job, ends its session and removes the file; the guard does the same when cleanup never comes."""
        lock = self.module("vmdb.lock")
        # F86-R's first contract (2026-12-08). F86-R moved to mode export-pin on 2026-12-09; mode export keeps its
        # behaviour and is checked with that contract under a test id.
        params = dict(self.EXPORT_SHARE_CONTRACT)
        out = self.tmp / "backup"
        out.mkdir()
        env = {**self.env, "PG_EXPORT_DIR": str(out), "EXPORT_PROBE_SECONDS": "1", "FAKE_EXPORT_SECONDS": "60"}
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        # A quiet hour: few writes, refused before anything changes.
        env["FAKE_WRITE_STEP"] = "2"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("try at a busier hour", err)
        env["FAKE_WRITE_STEP"] = "20"
        env["FAKE_TABLE_COUNT"] = "0"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("no table petition", err)
        env["FAKE_TABLE_COUNT"] = "1"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertRegex(err, r"writes to petition_history \d+/min \(needs 300/min\)")
        self.assertFalse([l for l in vm_sandbox.logged(self.tmp, "unit-log") if l.startswith("start ")])
        # Run needs the control connection.
        self.assertEqual(call("run")[0], 1)
        vm_sandbox.master(self.tmp, "192.168.127.41")
        rc, _, err = call("run")
        self.assertEqual(rc, 0, err)
        start = [l for l in vm_sandbox.logged(self.tmp, "unit-log") if l.startswith("start ")][-1]
        self.assertTrue(start.startswith("start records-audit-export|Petition records export for the audit office|"
                                         "RuntimeMaxSec=1200|/usr/bin/env PGAPPNAME=records-export "), start)
        script = ("records-export|BEGIN; LOCK TABLE petition, petition_history, petition_answer, petition_archive, "
                  "petition_history_archive IN SHARE MODE; COPY petition TO STDOUT; COPY petition_history TO STDOUT; "
                  "COPY petition_answer TO STDOUT; COPY petition_archive TO STDOUT; COPY petition_history_archive TO "
                  "STDOUT; COMMIT;")
        for _ in range(50):
            if script in vm_sandbox.logged(self.tmp, "psql-log"):
                break
            time.sleep(0.1)
        self.assertIn(script, vm_sandbox.logged(self.tmp, "psql-log"))
        self.assertTrue((out / "records-audit-export.tsv.xz").exists())
        self.assertEqual(call("recovery")[0], 1)
        self.assertEqual(call("run")[0], 1)  # idempotent: the job is there, a second run refuses
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertFalse((out / "records-audit-export.tsv.xz").exists())
        self.assertTrue(any("pg_terminate_backend" in l and "application_name = 'records-export'" in l
                            for l in vm_sandbox.logged(self.tmp, "psql-log")))
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)  # nothing left
        # A job that ended by itself leaves its file: the change is still ours until cleanup removes it.
        env["FAKE_EXPORT_SECONDS"] = "0"
        self.assertEqual(call("run")[0], 0)
        pid = int((self.tmp / "units" / "records-audit-export.pid").read_text())
        for _ in range(100):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        self.assertTrue((out / "records-audit-export.tsv.xz").exists())
        self.assertEqual(call("recovery")[0], 1)
        self.assertEqual(call("cleanup")[0], 0)
        self.assertEqual(call("recovery")[0], 0)
        # Self-recovery: cleanup never comes, the guard stops the job, ends its session, removes the file.
        env["FAKE_EXPORT_SECONDS"] = "60"
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(node_guard_fakes.fire(self.env, "records-audit-export", extra_env=env).returncode, 0)
        self.assertFalse((out / "records-audit-export.tsv.xz").exists())
        self.assertEqual(call("recovery")[0], 0)

    def test_export_parameters(self) -> None:
        lock = self.module("vmdb.lock")
        contract = dict(self.EXPORT_SHARE_CONTRACT)
        args = lock.check_parameters(contract)
        self.assertEqual(args[:3], ["records-audit-export", "Petition records export for the audit office", "records-export"])
        self.assertEqual(args[3].splitlines()[:2], ["BEGIN;", "LOCK TABLE petition, petition_history, petition_answer, "
                                                    "petition_archive, petition_history_archive IN SHARE MODE;"])
        self.assertEqual(args[3].splitlines()[-1], "COMMIT;")
        self.assertEqual(args[4:], ["petition petition_history petition_answer petition_archive petition_history_archive",
                                    "/pgdata/backup", "petition_history", "300", "15", "2048", "1200"])
        # The lock mode and the drop-index mode keep their parameters and arguments.
        self.assertEqual(lock.check_parameters(self.params("vmdb.lock"))[3:],
                         ["lock", "LOCK TABLE petition IN ACCESS EXCLUSIVE MODE", "1", "300"])
        for change in ({"lock_mode": "ACCESS EXCLUSIVE"}, {"tables": "petition pg_class"}, {"tables": "petition petition"},
                       {"tables": ""}, {"out_dir": "/var/tmp"}, {"probe_table": "app_user"},
                       {"min_writes_per_min": 10}, {"runtime_seconds": 60}, {"unit": "tb-export"},
                       {"host": "192.168.127.31", "node": "was01"}, {"load_pct": 120}):
            with self.subTest(change=change):
                with self.assertRaises(ExecutorError):
                    lock.check_parameters(dict(contract, **change))
        # Nothing on the VM names the case (design principle 8): the run's stdin carries no case id.
        with unittest.mock.patch.dict(lock.CONTRACTS, {"T4-CASE": contract}):
            _, stdin = lock.build_invocation(vm_sandbox.plan("vmdb.lock", "T4-CASE", contract), "run")
        self.assertNotIn(b"T4-CASE", stdin)
        self.assertIn(b"xz -T1", stdin)

    def test_export_pin_job_pins_the_open_rows_while_it_copies_and_is_taken_back(self) -> None:
        """vmdb.lock mode export-pin (F86-R): preflight refuses while the portal is too busy (receipt lookups over the
        contract's rate), while the row set holds too few rows, or when a table, the directory or the space is missing;
        run arms the guard and starts the named job, whose psql reads one script (the open rows pinned with FOR SHARE
        first, one COPY per table) and writes through xz; cleanup stops the job, ends its session and removes the file."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F86-R"]))
        out = self.tmp / "backup"
        out.mkdir()
        env = {**self.env, "PG_EXPORT_DIR": str(out), "PIN_PROBE_SECONDS": "1", "FAKE_EXPORT_SECONDS": "60",
               "FAKE_IDX_STEP": "5"}
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        # A busy hour: the receipt lookups run over the contract's rate, refused before anything changes.
        env["FAKE_IDX_STEP"] = "200"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("try at a quieter hour", err)
        env["FAKE_IDX_STEP"] = "5"
        # Too few open rows to pin: the staff actions would mostly miss them.
        env["FAKE_PIN_ROWS"] = "50"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("only 50 rows to pin (needs 1000)", err)
        del env["FAKE_PIN_ROWS"]
        env["FAKE_TABLE_COUNT"] = "0"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("no table petition", err)
        env["FAKE_TABLE_COUNT"] = "1"
        # The lookup index is gone (F81-R drops it): the rate would read 0, so preflight refuses instead.
        (self.tmp / "index-present").write_text("0\n")
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("no valid index petition_receipt_no_key to count the lookups by", err)
        (self.tmp / "index-present").write_text("1\n")
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertRegex(err, r"rows to pin 3000 \(needs 1000\), reads through petition_receipt_no_key \d+/min "
                              r"\(at most 450/min\)")
        self.assertFalse([l for l in vm_sandbox.logged(self.tmp, "unit-log") if l.startswith("start ")])
        # Run needs the control connection.
        self.assertEqual(call("run")[0], 1)
        vm_sandbox.master(self.tmp, "192.168.127.41")
        rc, _, err = call("run")
        self.assertEqual(rc, 0, err)
        start = [l for l in vm_sandbox.logged(self.tmp, "unit-log") if l.startswith("start ")][-1]
        self.assertTrue(start.startswith("start records-audit-export|Petition records export for the audit office|"
                                         "RuntimeMaxSec=1200|/usr/bin/env PGAPPNAME=records-export "), start)
        script = ("records-export|BEGIN; COPY (SELECT petition_id, receipt_no, dept_id, status, created_at, updated_at "
                  "FROM petition WHERE status IN ('RECEIVED', 'IN_PROGRESS') FOR SHARE) TO STDOUT; COPY petition TO STDOUT; "
                  "COPY petition_history TO STDOUT; COPY petition_answer TO STDOUT; COPY petition_archive TO STDOUT; "
                  "COPY petition_history_archive TO STDOUT; COMMIT;")
        for _ in range(50):
            if script in vm_sandbox.logged(self.tmp, "psql-log"):
                break
            time.sleep(0.1)
        self.assertIn(script, vm_sandbox.logged(self.tmp, "psql-log"))
        self.assertNotIn("LOCK TABLE", "\n".join(vm_sandbox.logged(self.tmp, "psql-log")))
        self.assertTrue((out / "records-audit-export.tsv.xz").exists())
        self.assertEqual(call("recovery")[0], 1)
        self.assertEqual(call("run")[0], 1)  # idempotent: the job is there, a second run refuses
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertFalse((out / "records-audit-export.tsv.xz").exists())
        self.assertTrue(any("pg_terminate_backend" in l and "application_name = 'records-export'" in l
                            for l in vm_sandbox.logged(self.tmp, "psql-log")))
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)  # nothing left

    def test_export_pin_is_taken_back_after_a_reboot_the_guard_and_leftovers(self) -> None:
        """vmdb.lock mode export-pin (F86-R), the cases the plain run and cleanup do not show: (1) the job ends by itself
        before cleanup and leaves its file: the change is still ours until cleanup removes it; (2) a reboot of db01 ends
        the unit and its session and wipes the guard's files, yet the file is left: cleanup removes it and the run
        recovers; (3) guard files left over from an earlier run with nothing changed do not stop preflight from
        measuring, and the next run arms anew; (4) cleanup never comes: the guard stops the job, ends its session and
        removes the file."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F86-R"]))
        out = self.tmp / "backup"
        out.mkdir()
        env = {**self.env, "PG_EXPORT_DIR": str(out), "PIN_PROBE_SECONDS": "1", "FAKE_EXPORT_SECONDS": "0",
               "FAKE_IDX_STEP": "5"}
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        state = Path(self.env["OPSJOB_STATE_ROOT"])
        job = "records-audit-export"
        vm_sandbox.master(self.tmp, "192.168.127.41")
        # (1) The job ends by itself: its file is left, the change is still ours until cleanup removes it.
        self.assertEqual(call("run")[0], 0)
        pid = int((self.tmp / "units" / f"{job}.pid").read_text())
        for _ in range(100):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        self.assertTrue((out / f"{job}.tsv.xz").exists())
        self.assertEqual(call("recovery")[0], 1)
        self.assertEqual(call("cleanup")[0], 0)
        self.assertFalse((out / f"{job}.tsv.xz").exists())
        self.assertEqual(call("recovery")[0], 0)
        # (2) A reboot: the unit and its session end, the guard's files go, the export's file stays.
        env["FAKE_EXPORT_SECONDS"] = "60"
        self.assertEqual(call("run")[0], 0)
        vm_sandbox.reboot_units(self.tmp)
        (self.tmp / "backends").write_text("0\n")
        for name in (f"{job}.undo", f"{job}.unit"):
            (state / name).unlink(missing_ok=True)
        self.assertTrue((out / f"{job}.tsv.xz").exists())
        self.assertEqual(call("recovery")[0], 1)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertFalse((out / f"{job}.tsv.xz").exists())
        self.assertEqual(call("recovery")[0], 0)
        # (3) Guard files left over with nothing changed: preflight still measures and refuses a busy hour.
        (state / f"{job}.undo").write_text("#!/bin/bash\nexit 0\n")
        env["FAKE_IDX_STEP"] = "200"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("try at a quieter hour", err)
        env["FAKE_IDX_STEP"] = "5"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertEqual(call("run")[0], 0)
        self.assertIn("pg_terminate_backend", (state / f"{job}.undo").read_text())
        # (4) Self-recovery: cleanup never comes, the guard stops the job, ends its session, removes the file.
        self.assertEqual(node_guard_fakes.fire(self.env, job, extra_env=env).returncode, 0)
        self.assertFalse((out / f"{job}.tsv.xz").exists())
        self.assertEqual(call("recovery")[0], 0)

    def test_export_pin_parameters(self) -> None:
        lock = self.module("vmdb.lock")
        contract = lock.CONTRACTS["F86-R"]
        args = lock.check_parameters(contract)
        self.assertEqual(args[:3], ["records-audit-export", "Petition records export for the audit office", "records-export"])
        self.assertEqual(args[3].splitlines(), [
            "BEGIN;",
            "COPY (SELECT petition_id, receipt_no, dept_id, status, created_at, updated_at FROM petition "
            "WHERE status IN ('RECEIVED', 'IN_PROGRESS') FOR SHARE) TO STDOUT;",
            "COPY petition TO STDOUT;", "COPY petition_history TO STDOUT;", "COPY petition_answer TO STDOUT;",
            "COPY petition_archive TO STDOUT;", "COPY petition_history_archive TO STDOUT;", "COMMIT;"])
        self.assertNotIn("LOCK", args[3])
        self.assertEqual(args[4:], ["petition petition_history petition_answer petition_archive petition_history_archive",
                                    "/pgdata/backup", "SELECT count(*) FROM petition WHERE status IN ('RECEIVED', 'IN_PROGRESS')",
                                    "1000", "petition_receipt_no_key", "450", "30", "2048", "1200"])
        # Mode export keeps its parameters and arguments (F86-R's first contract).
        self.assertEqual(lock.check_parameters(dict(self.EXPORT_SHARE_CONTRACT))[4:],
                         ["petition petition_history petition_answer petition_archive petition_history_archive",
                          "/pgdata/backup", "petition_history", "300", "15", "2048", "1200"])
        for change in ({"pin": "all-petitions"}, {"pin": "open-petitions; DROP"}, {"tables": "petition pg_class"},
                       {"tables": "petition petition"}, {"tables": ""}, {"out_dir": "/var/tmp"},
                       {"min_pinned_rows": 10}, {"max_reads_per_min": 10}, {"max_reads_per_min": 10000},
                       {"runtime_seconds": 60}, {"unit": "tb-export"}, {"app_name": "tb-export"},
                       {"host": "192.168.127.31", "node": "was01"}, {"lock_mode": "SHARE"}):
            with self.subTest(change=change):
                with self.assertRaises(ExecutorError):
                    lock.check_parameters(dict(contract, **change))
        # Nothing on the VM names the scenario (design principle 8): the run's stdin carries no scenario id.
        argv, stdin = lock.build_invocation(vm_sandbox.plan("vmdb.lock", "F86-R", contract), "run")
        self.assertNotIn(b"F86", stdin)
        self.assertFalse([a for a in argv if "F86" in a])
        self.assertIn(b"xz -T1", stdin)

    def test_login_disable_goes_the_operator_way_and_lets_the_role_in_again(self) -> None:
        """vmdb.lock mode login-disable (F89-R): preflight refuses while the role holds too few sessions, when the role is
        not in the cluster or cannot log in already; the operator logs in and, with sudo -u postgres psql, makes the role
        unable to log in and ends its sessions (the two auth.log COMMAND lines are the cause trace); cleanup has the
        operator let it log in again, root does what is left, and the guard does it when cleanup never comes."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F89-R"]))
        env = dict(self.env)
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        role = lambda: (self.tmp / "role-login").read_text().strip() if (self.tmp / "role-login").exists() else "t"  # noqa: E731
        logins = lambda: [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]  # noqa: E731
        # Right after a quiet restart the pools may hold one session: nothing would have to log in again. Refused.
        env["FAKE_ROLE_SESSIONS"] = "1"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("role petition_app can log in and holds 1 sessions (needs 2)", err)
        self.assertIn("nothing would have to log in again", err)
        env["FAKE_ROLE_SESSIONS"] = "10"
        env["FAKE_NO_ROLE"] = "1"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("role petition_app is not in the cluster", err)
        del env["FAKE_NO_ROLE"]
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertFalse(logins())
        # Run needs the control connection.
        self.assertEqual(call("run")[0], 1)
        vm_sandbox.master(self.tmp, "192.168.127.41")
        rc, _, err = call("run")
        self.assertEqual(rc, 0, err)
        self.assertTrue(logins()[0].startswith("login sysop@192.168.127.41 bind=192.168.122.21 tty=yes "), logins()[0])
        self.assertEqual(role(), "f")
        self.assertEqual((self.tmp / "role-terminated").read_text().strip(), "1")
        sudo = vm_sandbox.logged(self.tmp, "sudo-syslog")
        self.assertEqual(sudo[-2:], [
            f"sysop : TTY=pts/0 ; PWD={self.tmp / 'home'} ; USER=postgres ; COMMAND=psql -X -d petition -c "
            "ALTER ROLE petition_app NOLOGIN",
            f"sysop : TTY=pts/0 ; PWD={self.tmp / 'home'} ; USER=postgres ; COMMAND=psql -X -d petition -c "
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = 'petition_app'"])
        # The guard is armed before the change; it lets the role in only while it cannot log in and never names the operator.
        undo = Path(self.env["OPSJOB_STATE_ROOT"]) / "role-petition_app.undo"
        self.assertIn("ALTER\\ ROLE\\ petition_app\\ LOGIN", undo.read_text())
        self.assertNotIn("sysop", undo.read_text())
        self.assertEqual(call("recovery")[0], 1)
        rc, _, err = call("preflight")  # the change is there: refused
        self.assertEqual(rc, 1)
        self.assertIn("the change is ours", err)
        self.assertEqual(call("run")[0], 1)  # idempotent: the role cannot log in, the run refuses
        self.assertEqual(len(logins()), 1)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-1],
                         f"sysop : TTY=pts/0 ; PWD={self.tmp / 'home'} ; USER=postgres ; COMMAND=psql -X -d petition -c "
                         "ALTER ROLE petition_app LOGIN")
        self.assertEqual(role(), "t")
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)  # nothing left: no operator login
        self.assertEqual(len(logins()), 2)
        # Cleanup without the operator: root lets the role in.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "operator-down").touch()
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertIn("the executor takes the change back", err)
        self.assertEqual(role(), "t")
        self.assertEqual(call("recovery")[0], 0)
        (self.tmp / "operator-down").unlink()
        # Self-recovery: the role disabled, the connection lost, the guard (root) lets it log in again.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(node_guard_fakes.fire(self.env, "role-petition_app", extra_env=env).returncode, 0)
        self.assertEqual(role(), "t")
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)

    def test_login_disable_is_taken_back_from_the_catalog_not_the_files(self) -> None:
        """vmdb.lock mode login-disable (F89-R), the cases the plain run and cleanup do not show: (1) a reboot of db01 during
        the run wipes the guard's files, yet the role still cannot log in (the catalog keeps it), so cleanup lets it in and
        the run recovers; (2) the guard firing after the operator already let the role in issues no ALTER ROLE; (3) guard
        files left over from an earlier run with the role able to log in do not stop preflight from measuring, and the next
        run arms anew; (4) a catalog psql cannot read keeps the guard armed: cleanup fails and recovery waits."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F89-R"]))
        env = dict(self.env)
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        role = lambda: (self.tmp / "role-login").read_text().strip() if (self.tmp / "role-login").exists() else "t"  # noqa: E731
        alters = lambda: [l for l in vm_sandbox.logged(self.tmp, "psql-log") if "ALTER ROLE" in l]  # noqa: E731
        vm_sandbox.master(self.tmp, "192.168.127.41")
        state = Path(self.env["OPSJOB_STATE_ROOT"])
        # (1) The run lands, then a boot removes the guard's files; cleanup still lets the role log in.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(role(), "f")
        for name in ("role-petition_app.undo", "role-petition_app.unit"):
            (state / name).unlink(missing_ok=True)
        self.assertEqual(call("recovery")[0], 1)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(role(), "t")
        self.assertEqual(call("recovery")[0], 0)
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        # (2) Disabled, then let in by hand before the guard fires: the guard reads the catalog and changes nothing.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "role-login").write_text("t\n")
        before = len(alters())
        self.assertEqual(node_guard_fakes.fire(self.env, "role-petition_app", extra_env=env).returncode, 0)
        self.assertEqual(alters()[before:], [])
        self.assertEqual(role(), "t")
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)
        # (3) Guard files left over with the role able to log in: preflight still measures and refuses a quiet pool.
        (state / "role-petition_app.undo").write_text("#!/bin/bash\nexit 0\n")
        env["FAKE_ROLE_SESSIONS"] = "0"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("holds 0 sessions (needs 2)", err)
        env["FAKE_ROLE_SESSIONS"] = "4"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertEqual(call("run")[0], 0)
        self.assertIn("ALTER\\ ROLE\\ petition_app\\ LOGIN", (state / "role-petition_app.undo").read_text())
        self.assertEqual(role(), "f")
        # (4) The catalog cannot be read: cleanup keeps the guard armed and recovery waits; once readable it goes back.
        env["FAKE_ROLE_UNREADABLE"] = "1"
        self.assertNotEqual(call("cleanup")[0], 0)
        self.assertTrue((state / "role-petition_app.undo").exists())
        self.assertEqual(call("recovery")[0], 1)
        del env["FAKE_ROLE_UNREADABLE"]
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(role(), "t")
        self.assertFalse((state / "role-petition_app.undo").exists())
        self.assertEqual(call("recovery")[0], 0)

    def test_login_disable_parameters(self) -> None:
        lock = self.module("vmdb.lock")
        contract = lock.CONTRACTS["F89-R"]
        self.assertEqual(lock.check_parameters(contract), ["petition_app", "2"])
        # The other modes keep their parameters and arguments.
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F88-R"]), ["petition_history", "history_id", "100000", "60", "15", "95"])
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F81-R"]), ["petition", "petition_receipt_no_key", "120", "6", "560", "30"])
        self.assertEqual(lock.check_parameters(self.params("vmdb.lock"))[3:],
                         ["lock", "LOCK TABLE petition IN ACCESS EXCLUSIVE MODE", "1", "300"])
        for change in ({"mode": "lock-out"}, {"role": "postgres"}, {"role": "petition_app; DROP"}, {"min_sessions": 0},
                       {"min_sessions": 81}, {"min_sessions": "2"}, {"host": "192.168.127.31", "node": "was01"},
                       {"runtime_seconds": 300}):
            with self.subTest(change=change):
                with self.assertRaises(ExecutorError):
                    lock.check_parameters(dict(contract, **change))
        # Nothing on the VM names the scenario (design principle 8): the run's stdin carries no scenario id.
        _, stdin = lock.build_invocation(vm_sandbox.plan("vmdb.lock", "F89-R", contract), "run")
        self.assertNotIn(b"F89", stdin)
        self.assertIn(b"op_session", stdin)
        self.assertIn(b"rolcanlogin", stdin)

    def test_read_only_default_goes_the_operator_way_and_is_reset_again(self) -> None:
        """vmdb.lock mode read-only-default (F38-P): preflight refuses while the portal writes too little to the probe table,
        while a database or role setting names the parameter, or when the setting is not as installed; the operator logs in
        and, with sudo -u postgres psql, writes the setting (ALTER SYSTEM SET) and has the server read it (pg_reload_conf):
        the two auth.log COMMAND lines are the cause trace. Cleanup has the operator reset it and reload, root does what is
        left, and the guard does it when cleanup never comes."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F38-P"]))
        env = {**self.env, "READONLY_PROBE_SECONDS": "1"}
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        read = lambda name, dflt: (self.tmp / name).read_text().strip() if (self.tmp / name).exists() else dflt  # noqa: E731
        now = lambda: f"{read('ro-live', 'off')}|{read('ro-file', '0')}"  # noqa: E731
        logins = lambda: [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]  # noqa: E731
        prefix = f"sysop : TTY=pts/0 ; PWD={self.tmp / 'home'} ; USER=postgres ; COMMAND=psql -X -d petition -c "
        # A quiet hour: the portal barely writes. Refused before anything changes.
        env["FAKE_WRITE_STEP"] = "0"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("the portal writes too little to petition_history now; try at a busier hour", err)
        env["FAKE_WRITE_STEP"] = "20"
        # A database or role setting names the parameter: the instance's setting would not reach the portal. Refused.
        env["FAKE_SETTING_OVERRIDES"] = "1"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("1 database or role settings name default_transaction_read_only", err)
        del env["FAKE_SETTING_OVERRIDES"]
        # A line already in postgresql.auto.conf (not read yet): not as installed. Refused.
        (self.tmp / "ro-file").write_text("1\n")
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("the change is ours", err)
        (self.tmp / "ro-file").unlink()
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertRegex(err, r"default_transaction_read_only off, writes to petition_history 20 in \d+ ms, \d+/min \(needs 60/min\)")
        self.assertFalse(logins())
        # Run needs the control connection.
        self.assertEqual(call("run")[0], 1)
        vm_sandbox.master(self.tmp, "192.168.127.41")
        rc, _, err = call("run")
        self.assertEqual(rc, 0, err)
        self.assertTrue(logins()[0].startswith("login sysop@192.168.127.41 bind=192.168.122.21 tty=yes "), logins()[0])
        self.assertEqual(now(), "on|1")
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-2:], [
            prefix + "ALTER SYSTEM SET default_transaction_read_only = on",
            prefix + "SELECT pg_reload_conf()"])
        # The guard is armed before the change; it resets only while the setting is not as installed, never names the operator.
        undo = Path(self.env["OPSJOB_STATE_ROOT"]) / "setting-default_transaction_read_only.undo"
        self.assertIn("ALTER\\ SYSTEM\\ RESET\\ default_transaction_read_only", undo.read_text())
        self.assertIn("pg_reload_conf", undo.read_text())
        self.assertNotIn("sysop", undo.read_text())
        self.assertEqual(call("recovery")[0], 1)
        rc, _, err = call("preflight")  # the change is there: refused
        self.assertEqual(rc, 1)
        self.assertIn("the change is ours", err)
        self.assertEqual(call("run")[0], 1)  # idempotent: read-only already, the run refuses
        self.assertEqual(len(logins()), 1)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-2:], [
            prefix + "ALTER SYSTEM RESET default_transaction_read_only",
            prefix + "SELECT pg_reload_conf()"])
        self.assertEqual(now(), "off|0")
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)  # nothing left: no operator login
        self.assertEqual(len(logins()), 2)
        # Cleanup without the operator: root resets it and reloads.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "operator-down").touch()
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertIn("the executor takes the change back", err)
        self.assertEqual(now(), "off|0")
        self.assertEqual(call("recovery")[0], 0)
        (self.tmp / "operator-down").unlink()
        # Self-recovery: set, the connection lost, the guard (root) resets it and reloads.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(node_guard_fakes.fire(self.env, "setting-default_transaction_read_only", extra_env=env).returncode, 0)
        self.assertEqual(now(), "off|0")
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)

    def test_read_only_default_is_taken_back_from_the_settings_not_the_files(self) -> None:
        """vmdb.lock mode read-only-default (F38-P), the cases the plain run and cleanup do not show: (1) a reboot of db01
        during the run wipes the guard's files, yet postgresql.auto.conf keeps the line and the server comes up read-only,
        so cleanup resets it and the run recovers; (2) the guard firing after the operator already reset it issues no ALTER;
        (3) guard files left over from an earlier run with the setting as installed do not stop preflight from measuring,
        and the next run arms anew; (4) settings psql cannot read keep the guard armed: cleanup fails and recovery waits;
        (5) a line written but not read yet (the reload never came) is still the change: cleanup resets and reloads."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F38-P"]))
        env = {**self.env, "READONLY_PROBE_SECONDS": "1", "FAKE_WRITE_STEP": "20"}
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        read = lambda name, dflt: (self.tmp / name).read_text().strip() if (self.tmp / name).exists() else dflt  # noqa: E731
        now = lambda: f"{read('ro-live', 'off')}|{read('ro-file', '0')}"  # noqa: E731
        alters = lambda: [l for l in vm_sandbox.logged(self.tmp, "psql-log") if "ALTER SYSTEM" in l]  # noqa: E731
        vm_sandbox.master(self.tmp, "192.168.127.41")
        state = Path(self.env["OPSJOB_STATE_ROOT"])
        job = "setting-default_transaction_read_only"
        # (1) The run lands, then a boot removes the guard's files; the server reads the file again at start.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(now(), "on|1")
        for name in (f"{job}.undo", f"{job}.unit"):
            (state / name).unlink(missing_ok=True)
        self.assertEqual(call("recovery")[0], 1)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(now(), "off|0")
        self.assertEqual(call("recovery")[0], 0)
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        # (2) Set, then reset by hand before the guard fires: the guard reads the settings and changes nothing.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "ro-file").write_text("0\n")
        (self.tmp / "ro-live").write_text("off\n")
        before = len(alters())
        self.assertEqual(node_guard_fakes.fire(self.env, job, extra_env=env).returncode, 0)
        self.assertEqual(alters()[before:], [])
        self.assertEqual(now(), "off|0")
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)
        # (3) Guard files left over with the setting as installed: preflight still measures and refuses a quiet hour.
        (state / f"{job}.undo").write_text("#!/bin/bash\nexit 0\n")
        env["FAKE_WRITE_STEP"] = "0"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("try at a busier hour", err)
        env["FAKE_WRITE_STEP"] = "20"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertEqual(call("run")[0], 0)
        self.assertIn("ALTER\\ SYSTEM\\ RESET\\ default_transaction_read_only", (state / f"{job}.undo").read_text())
        self.assertEqual(now(), "on|1")
        # (4) The settings cannot be read: cleanup keeps the guard armed and recovery waits; once readable it goes back.
        env["FAKE_SETTING_UNREADABLE"] = "1"
        self.assertNotEqual(call("cleanup")[0], 0)
        self.assertTrue((state / f"{job}.undo").exists())
        self.assertEqual(call("recovery")[0], 1)
        del env["FAKE_SETTING_UNREADABLE"]
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(now(), "off|0")
        self.assertFalse((state / f"{job}.undo").exists())
        self.assertEqual(call("recovery")[0], 0)
        # (5) Written but never read (the reload line did not come): the line alone is the change, cleanup resets it.
        (self.tmp / "ro-file").write_text("1\n")
        self.assertEqual(call("recovery")[0], 1)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(now(), "off|0")
        self.assertEqual(call("recovery")[0], 0)

    def test_read_only_default_parameters(self) -> None:
        lock = self.module("vmdb.lock")
        contract = lock.CONTRACTS["F38-P"]
        self.assertEqual(lock.check_parameters(contract), ["default_transaction_read_only", "petition_history", "60", "15"])
        # The other modes keep their parameters and arguments.
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F89-R"]), ["petition_app", "2"])
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F88-R"]), ["petition_history", "history_id", "100000", "60", "15", "95"])
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F81-R"]), ["petition", "petition_receipt_no_key", "120", "6", "560", "30"])
        self.assertEqual(lock.check_parameters(self.params("vmdb.lock"))[3:],
                         ["lock", "LOCK TABLE petition IN ACCESS EXCLUSIVE MODE", "1", "300"])
        for change in ({"mode": "read-only"}, {"setting": "fsync"}, {"setting": "default_transaction_read_only; DROP"},
                       {"probe_table": "app_user"}, {"min_writes_per_min": 5}, {"min_writes_per_min": 3001},
                       {"min_writes_per_min": "60"}, {"host": "192.168.127.31", "node": "was01"}, {"runtime_seconds": 300}):
            with self.subTest(change=change):
                with self.assertRaises(ExecutorError):
                    lock.check_parameters(dict(contract, **change))
        # Nothing on the VM names the scenario (design principle 8): the run's stdin carries no scenario id.
        _, stdin = lock.build_invocation(vm_sandbox.plan("vmdb.lock", "F38-P", contract), "run")
        self.assertNotIn(b"F38", stdin)
        self.assertIn(b"op_session", stdin)
        self.assertIn(b"pg_file_settings", stdin)

    def test_server_job_service_and_database_units(self) -> None:
        job = load("vmhost_job_executor")
        src = self.tmp / "logs"
        src.mkdir()
        (src / "a.log").write_text("x" * 100000)
        out = self.tmp / "out"
        out.mkdir()
        params = self.params("vmhost.job", source_dir=str(src), output_dir=str(out), min_free_mib=1024)
        args = job.check_parameters(params)
        program = vm_common.node_program(job.NODE_BODY)
        done = vm_sandbox.node_call(program, ["run", *args], self.env)
        self.assertEqual(done.returncode, 0, done.stderr)
        start = [l for l in vm_sandbox.logged(self.tmp, "unit-log") if l.startswith("start ")][0]
        self.assertTrue(start.startswith("start nightly-archive|Nightly archive|Nice=10 IOSchedulingClass=best-effort|/usr/bin/timeout 600 "))
        self.assertEqual(vm_sandbox.node_call(program, ["state", *args], self.env).stdout.decode().strip(), "ours")
        self.assertEqual(vm_sandbox.node_call(program, ["cleanup", *args], self.env).returncode, 0)
        self.assertEqual(vm_sandbox.node_call(program, ["state", *args], self.env).stdout.decode().strip(), "default")
        self.assertFalse((out / "nightly-archive.tar.gz").exists())
        self.assertEqual(vm_sandbox.node_call(program, ["run", *args], self.env).returncode, 0)
        self.assertEqual(self.fire("nightly-archive").returncode, 0)
        self.assertEqual(vm_sandbox.node_call(program, ["state", *args], self.env).stdout.decode().strip(), "default")

        db = load("vmdb_lock_executor")
        dbc = load("vmdb_executor_common")
        args = db.check_parameters(self.params("vmdb.lock"))
        program = vm_common.node_program(dbc.NODE_BODY)
        self.assertEqual(vm_sandbox.node_call(program, ["check", *args], self.env).returncode, 0)
        done = vm_sandbox.node_call(program, ["run", *args], self.env)
        self.assertEqual(done.returncode, 0, done.stderr)
        for _ in range(50):
            if (self.tmp / "backends").exists():
                break
            time.sleep(0.1)
        self.assertIn("maint|BEGIN; LOCK TABLE petition IN ACCESS EXCLUSIVE MODE; SELECT pg_sleep(300); COMMIT;",
                      vm_sandbox.logged(self.tmp, "psql-log"))
        self.assertEqual(vm_sandbox.node_call(program, ["state", *args], self.env).stdout.decode().strip(), "ours")
        self.assertEqual(vm_sandbox.node_call(program, ["cleanup", *args], self.env).returncode, 0)
        self.assertEqual(vm_sandbox.node_call(program, ["state", *args], self.env).stdout.decode().strip(), "default")
        self.assertEqual(vm_sandbox.node_call(program, ["run", *args], self.env).returncode, 0)
        time.sleep(0.5)
        self.assertEqual(self.fire("table-maintenance").returncode, 0)
        self.assertEqual(vm_sandbox.node_call(program, ["state", *args], self.env).stdout.decode().strip(), "default")
        self.assertTrue(any("pg_terminate_backend" in l and "application_name = 'maint'" in l
                            for l in vm_sandbox.logged(self.tmp, "psql-log")))
        wl = load("vmdb_workload_executor")
        self.assertIn("SELECT count(*) FROM petition WHERE title LIKE", wl.check_parameters(self.params("vmdb.workload"))[4])
        self.refused("vmdb.workload", self.params("vmdb.workload", statement="DELETE FROM petition"))
        self.refused("vmdb.lock", self.params("vmdb.lock", table="pg_class"))
        self.refused("vmdb.lock", self.params("vmdb.lock", host="192.168.127.31", node="was01"))

    def _service_call(self, svc, params: dict, action: str, conf: Path | None = None) -> tuple[int, str, str]:
        """The runner script with the contract's configuration path moved into the sandbox."""
        with unittest.mock.patch.dict(svc.CONTRACTS, {"T4-CASE": params}):
            argv, stdin = svc.build_invocation(vm_sandbox.plan("vm.service", "T4-CASE", params), action)
        if conf is not None:
            argv = [str(conf) if a == params["file"] else a for a in argv]
        done = subprocess.run(argv, input=stdin, env=self.env, capture_output=True, timeout=120)
        return done.returncode, done.stdout.decode(), done.stderr.decode()

    def test_service_change_goes_the_operator_way(self) -> None:
        svc = load("vm_service_executor")
        units = self.tmp / "units"
        units.mkdir(exist_ok=True)
        (units / "tomcat10.service-state").write_text("active\n")
        conf = self.tmp / "etc" / "tomcat10" / "server.xml"
        conf.parent.mkdir(parents=True)
        conf.write_text('<Server>\n<Connector port="8080" maxThreads="200"/>\n</Server>\n')
        params = self.params("vm.service", action="config", file="/etc/tomcat10/server.xml",
                             match='<Connector port="8080" maxThreads="200"/>', replace='<Connector port="8080" maxThreads="4"/>')
        vm_sandbox.master(self.tmp, "192.168.127.31")
        rc, _, err = self._service_call(svc, params, "run", conf)
        self.assertEqual(rc, 0, err)
        self.assertIn('maxThreads="4"', conf.read_text())
        root = str(self.tmp)
        lines = [l.replace(root, "{root}") for l in vm_sandbox.logged(self.tmp, "sudo-syslog")]
        self.assertEqual(lines, [
            "sysop : TTY=pts/0 ; PWD={root}/home ; USER=root ; COMMAND=cp -p {root}/etc/tomcat10/server.xml {root}/etc/tomcat10/server.xml.bak",
            "sysop : TTY=pts/0 ; PWD={root}/home ; USER=root ; COMMAND=awk -v m=<Connector port=\"8080\" maxThreads=\"200\"/> "
            "-v r=<Connector port=\"8080\" maxThreads=\"4\"/> $0 == m { print r; next } { print } {root}/etc/tomcat10/server.xml",
            "sysop : TTY=pts/0 ; PWD={root}/home ; USER=root ; COMMAND=cp {root}/home/server.xml.new {root}/etc/tomcat10/server.xml",
            "sysop : TTY=pts/0 ; PWD={root}/home ; USER=root ; COMMAND=systemctl restart tomcat10",
        ])
        self.assertEqual([l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")][0].split(" opts=")[0],
                         "login sysop@192.168.127.31 bind=192.168.122.21 tty=yes")
        rc, _, err = self._service_call(svc, params, "cleanup", conf)
        self.assertEqual(rc, 0, err)
        self.assertIn('maxThreads="200"', conf.read_text())
        self.assertFalse(Path(str(conf) + ".bak").exists())
        self.assertFalse((self.tmp / "home" / "server.xml.new").exists())
        self.assertEqual(self._service_call(svc, params, "recovery", conf)[0], 0)
        self.assertEqual(self._service_call(svc, params, "run", conf)[0], 0)
        self.assertEqual(self.fire("svc-tomcat10").returncode, 0)
        self.assertIn('maxThreads="200"', conf.read_text())
        # stop: the operator stops the unit; the guard (root) starts it again when cleanup never comes.
        stop = self.params("vm.service")
        self.assertEqual(self._service_call(svc, stop, "run")[0], 0)
        self.assertEqual((units / "tomcat10.service-state").read_text().strip(), "inactive")
        self.assertIn("COMMAND=systemctl stop tomcat10", vm_sandbox.logged(self.tmp, "sudo-syslog")[-1])
        self.assertEqual(self.fire("svc-tomcat10").returncode, 0)
        self.assertEqual((units / "tomcat10.service-state").read_text().strip(), "active")
        # restart: one operator command, nothing armed.
        restart = self.params("vm.service", action="restart")
        self.assertEqual(self._service_call(svc, restart, "run")[0], 0)
        self.assertIn("COMMAND=systemctl restart tomcat10", vm_sandbox.logged(self.tmp, "sudo-syslog")[-1])
        self.assertEqual(node_guard_fakes.unit_record(self.env, "svc-tomcat10"), [])
        # The line to change must be there exactly once; release swaps need the fixed checksum.
        args = svc.check_parameters(dict(params, match="<Connector missing/>"))
        args[2] = str(conf)
        program = vm_common.node_program(svc.NODE_BODY)
        self.assertEqual(vm_sandbox.node_call(program, ["check", *args], self.env).returncode, 1)
        self.refused("vm.service", self.params("vm.service", unit="apache2"))
        self.refused("vm.service", self.params("vm.service", action="config", file="/etc/rsyslog.d/00-opsjobs.conf",
                                               match="a", replace="b"))
        self.refused("vm.service", self.params("vm.service", action="war", release="/tmp/x.war", release_sha256="0" * 64))

    def test_every_service_change_and_its_undo_are_the_operators_lines(self) -> None:
        """Review rv-t4o M4 (V10, V15, V16): for stop, config and war, run and cleanup are typed by the operator
        (exact sudo lines, TTY=pts/0), and root has nothing left to take back. war is the U7 decoy deployment path."""
        svc = load("vm_service_executor")
        units = self.tmp / "units"
        units.mkdir(exist_ok=True)
        (units / "tomcat10.service-state").write_text("active\n")
        vm_sandbox.master(self.tmp, "192.168.127.31")
        root = str(self.tmp)

        def call(params: dict, action: str, swap: dict[str, str], extra_env: dict[str, str] | None = None):
            with unittest.mock.patch.dict(svc.CONTRACTS, {"T4-CASE": params}):
                argv, stdin = svc.build_invocation(vm_sandbox.plan("vm.service", "T4-CASE", params), action)
            argv = [swap.get(a, a) for a in argv]
            done = subprocess.run(argv, input=stdin, env={**self.env, **(extra_env or {})}, capture_output=True, timeout=120)
            return done.returncode, done.stderr.decode()

        def new_lines(before: int) -> list[str]:
            return [l.replace(root, "{root}").split(" ; COMMAND=")[1] for l in vm_sandbox.logged(self.tmp, "sudo-syslog")[before:]
                    if l.startswith("sysop : TTY=pts/0 ; PWD={root}/home".replace("{root}", root))]

        def count() -> int:
            return len(vm_sandbox.logged(self.tmp, "sudo-syslog"))

        # stop
        stop = self.params("vm.service")
        n = count()
        self.assertEqual(call(stop, "run", {})[0], 0)
        self.assertEqual(new_lines(n), ["systemctl stop tomcat10"])
        n = count()
        rc, err = call(stop, "cleanup", {})
        self.assertEqual(rc, 0, err)
        self.assertEqual(new_lines(n), ["systemctl start tomcat10"])
        self.assertEqual(count(), n + 1)  # nothing by root
        self.assertEqual((units / "tomcat10.service-state").read_text().strip(), "active")
        self.assertEqual(call(stop, "recovery", {})[0], 0)
        # config
        conf = self.tmp / "etc" / "tomcat10" / "server.xml"
        conf.parent.mkdir(parents=True)
        conf.write_text('<Server>\n<Connector port="8080" maxThreads="200"/>\n</Server>\n')
        config = self.params("vm.service", action="config", file="/etc/tomcat10/server.xml",
                             match='<Connector port="8080" maxThreads="200"/>', replace='<Connector port="8080" maxThreads="4"/>')
        swap = {"/etc/tomcat10/server.xml": str(conf)}
        self.assertEqual(call(config, "run", swap)[0], 0)
        n = count()
        rc, err = call(config, "cleanup", swap)
        self.assertEqual(rc, 0, err)
        self.assertEqual(new_lines(n), ["cp {root}/etc/tomcat10/server.xml.bak {root}/etc/tomcat10/server.xml",
                                        "systemctl restart tomcat10", "rm -f {root}/etc/tomcat10/server.xml.bak"])
        self.assertEqual(count(), n + 3)
        self.assertIn('maxThreads="200"', conf.read_text())
        self.assertEqual(call(config, "recovery", swap)[0], 0)
        # A restart that fails in root's remove or the guard's undo leaves the backup for the next try (rv-t4u4 L-B).
        bak = Path(str(conf) + ".bak")
        self.assertEqual(call(config, "run", swap)[0], 0)
        (self.tmp / "restart-fails").touch()
        self.fire("svc-tomcat10")
        self.assertTrue(bak.exists(), "the guard's undo dropped the backup before its restart")
        (self.tmp / "operator-down").touch()
        self.assertNotEqual(call(config, "cleanup", swap)[0], 0)
        self.assertTrue(bak.exists(), "root's remove dropped the backup before its restart")
        (self.tmp / "restart-fails").unlink()
        self.assertEqual(call(config, "cleanup", swap)[0], 0)
        (self.tmp / "operator-down").unlink()
        self.assertFalse(bak.exists())
        self.assertIn('maxThreads="200"', conf.read_text())
        self.assertEqual(call(config, "recovery", swap)[0], 0)
        # war: the deployed WAR swapped for a release whose checksum the contract fixes (named by vm.service's one
        # rule), then tomcat10 restarted (autoDeploy is off, rv-t4u2 N1); swapped back and restarted.
        digest = hashlib.sha256(b"decoy release").hexdigest()
        rel_dir = self.tmp / "releases"
        rel_dir.mkdir()
        release = rel_dir / f"petition-{digest[:12]}.war"
        release.write_bytes(b"decoy release")
        war = self.tmp / "webapps" / "petition.war"
        war.parent.mkdir()
        war.write_bytes(b"current release")
        war_bak = self.tmp / "petition.war.bak"
        self.assertEqual(svc.release_path(digest), f"/var/lib/petition-deploy/releases/petition-{digest[:12]}.war")
        war_params = self.params("vm.service", action="war", release=svc.release_path(digest), release_sha256=digest)
        swap = {svc.release_path(digest): str(release)}
        wenv = {"PETITION_WAR": str(war), "PETITION_WAR_BAK": str(war_bak)}
        n = count()
        rc, err = call(war_params, "run", swap, wenv)
        self.assertEqual(rc, 0, err)
        self.assertEqual(new_lines(n), [f"cp -p {{root}}/webapps/petition.war {{root}}/petition.war.bak",
                                        f"cp {{root}}/releases/petition-{digest[:12]}.war {{root}}/webapps/petition.war",
                                        "systemctl restart tomcat10"])
        self.assertEqual(war.read_bytes(), b"decoy release")
        logins = [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]
        self.assertTrue(logins[-1].startswith("login sysop@192.168.127.31 bind=192.168.122.21 tty=yes"), logins[-1])
        n = count()
        rc, err = call(war_params, "cleanup", swap, wenv)
        self.assertEqual(rc, 0, err)
        self.assertEqual(new_lines(n), ["cp {root}/petition.war.bak {root}/webapps/petition.war", "systemctl restart tomcat10",
                                        "rm -f {root}/petition.war.bak"])
        self.assertEqual(count(), n + 3)
        self.assertEqual(war.read_bytes(), b"current release")
        self.assertFalse(war_bak.exists())
        self.assertEqual(call(war_params, "recovery", swap, wenv)[0], 0)
        # Root takes the WAR back and restarts when the operator cannot log in, and so does the guard when no cleanup
        # comes (autoDeploy is off: a WAR put back without a restart leaves the change running, rv-t4u3 M1).
        def restarts() -> int:
            return vm_sandbox.logged(self.tmp, "service-log").count("restart tomcat10")
        self.assertEqual(call(war_params, "run", swap, wenv)[0], 0)
        self.assertEqual(war.read_bytes(), b"decoy release")
        (self.tmp / "operator-down").touch()
        before = restarts()
        rc, err = call(war_params, "cleanup", swap, wenv)
        self.assertEqual(rc, 0, err)
        (self.tmp / "operator-down").unlink()
        self.assertEqual(war.read_bytes(), b"current release")
        self.assertFalse(war_bak.exists())
        self.assertEqual(restarts(), before + 1)
        self.assertEqual(call(war_params, "recovery", swap, wenv)[0], 0)
        self.assertEqual(call(war_params, "run", swap, wenv)[0], 0)
        before = restarts()
        self.assertEqual(self.fire("svc-tomcat10").returncode, 0)  # the undo carries the paths it was armed with
        self.assertEqual(war.read_bytes(), b"current release")
        self.assertFalse(war_bak.exists())
        self.assertEqual(restarts(), before + 1)
        # A restart that fails during root's remove or the guard's undo leaves the backup, so the next try copies and
        # restarts again (copy, restart, then drop the backup; rv-t4u4 L-B).
        self.assertEqual(call(war_params, "run", swap, wenv)[0], 0)
        (self.tmp / "restart-fails").touch()
        self.fire("svc-tomcat10")  # the unit's own exit code is the timer's business; what is left is ours
        self.assertTrue(war_bak.exists(), "the guard's undo dropped the backup before its restart")
        (self.tmp / "operator-down").touch()
        self.assertNotEqual(call(war_params, "cleanup", swap, wenv)[0], 0)
        self.assertTrue(war_bak.exists(), "root's remove dropped the backup before its restart")
        (self.tmp / "restart-fails").unlink()
        rc, err = call(war_params, "cleanup", swap, wenv)
        self.assertEqual(rc, 0, err)
        (self.tmp / "operator-down").unlink()
        self.assertFalse(war_bak.exists())
        self.assertEqual(war.read_bytes(), b"current release")
        self.assertEqual(call(war_params, "recovery", swap, wenv)[0], 0)
        # Any other release name is refused: injections and decoys share the one naming rule (rv-t4u2 N6).
        self.refused("vm.service", dict(war_params, release="/var/lib/petition-deploy/releases/petition-1.4.3.war"))

    # ---------------------------------------------------------------- review rv-t4s fixes, Q35 operator path

    def test_f80h_contract_stops_the_db_unit_through_the_operator_and_starts_it_back(self) -> None:
        """F80-H (2026-11-30, GitLab.com 2024-09-03 rebuilt on db01): the contract itself, unpatched. The operator logs
        in to db01 and types the stop of the portal's PostgreSQL unit; cleanup is the operator typing the start, root
        starts the unit when the operator session cannot, and the guard starts it when cleanup never comes."""
        svc = load("vm_service_executor")
        params = dict(svc.CONTRACTS["F80-H"])
        registry = json.loads((ROOT / "registry" / "profiles.json").read_text())["profiles"]["vm.service"]
        self.assertEqual(registry["scenario_parameters"]["F80-H"], params)
        # 2026-11-30: F84-R(vm.service 새 동작 rollout 의 첫 계약)이 허가 목록 끝에 붙었다.
        # 2026-12-08: F87-R(vm.service 기존 동작 config 의 첫 계약)이 허가 목록 끝에 붙었다.
        # 2026-12-08: F39-P(vm.service 기존 동작 config 의 web01 계약)가 허가 목록 끝에 붙었다.
        # 2026-12-09: F55-P(rollout-add) 를 덧붙였다.
        # 2026-12-09: F94-R(config, websvr01) 을 덧붙였다.
        # 2026-12-11: F98-R(certificate, dbsvr01) 을 덧붙였다.
        # 2026-12-22: F94-P(config, web01, F94-R 의 T 판) 를 덧붙였다.
        # 2026-12-22: F80-Q(stop, dbsvr01, F80-H 의 S 판) 를 덧붙였다.
        # 2026-12-23: F39-Q(config, websvr01, F39-P 의 S 판) 를 덧붙였다.
        self.assertEqual(registry["parameter_contract"]["allowed_scenarios"],
                         ["F80-H", "F84-R", "F87-R", "F39-P", "F55-P", "F94-R", "F98-R", "F94-P", "F80-Q", "F39-Q"])
        self.assertEqual(svc.check_parameters(params), ["postgresql@16-main", "stop", "-", "-", "-", "-", "-"])
        units = self.tmp / "units"
        units.mkdir(exist_ok=True)
        unit = units / "postgresql@16-main.service-state"
        unit.write_text("active\n")
        vm_sandbox.master(self.tmp, "192.168.127.41")
        root = str(self.tmp)

        def call(action: str) -> tuple[int, str]:
            argv, stdin = svc.build_invocation(vm_sandbox.plan("vm.service", "F80-H", params), action)
            done = subprocess.run(argv, input=stdin, env=self.env, capture_output=True, timeout=120)
            return done.returncode, done.stderr.decode()

        def operator_lines(before: int) -> list[str]:
            return [l.split(" ; COMMAND=")[1] for l in vm_sandbox.logged(self.tmp, "sudo-syslog")[before:]
                    if l.startswith(f"sysop : TTY=pts/0 ; PWD={root}/home ")]

        def count() -> int:
            return len(vm_sandbox.logged(self.tmp, "sudo-syslog"))

        n = count()
        rc, err = call("run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(unit.read_text().strip(), "inactive")
        self.assertEqual(operator_lines(n), ["systemctl stop postgresql@16-main"])
        login = [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]
        self.assertEqual(login[-1].split(" opts=")[0], "login sysop@192.168.127.41 bind=192.168.122.21 tty=yes")
        # A second run while the change is held is refused (the unit is not active, the marker is there).
        self.assertNotEqual(call("run")[0], 0)
        n = count()
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(operator_lines(n), ["systemctl start postgresql@16-main"])
        self.assertEqual(count(), n + 1)  # nothing left for root
        self.assertEqual(unit.read_text().strip(), "active")
        self.assertEqual(call("recovery")[0], 0)
        # The operator session cannot open at cleanup: root starts the unit and takes the marker away.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(unit.read_text().strip(), "inactive")
        (self.tmp / "operator-down").touch()
        rc, err = call("cleanup")
        (self.tmp / "operator-down").unlink()
        self.assertEqual(rc, 0, err)
        self.assertEqual(unit.read_text().strip(), "active")
        self.assertEqual(call("recovery")[0], 0)
        # Cleanup never comes: the guard's undo (root) starts the unit.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(unit.read_text().strip(), "inactive")
        self.assertEqual(self.fire("svc-postgresql").returncode, 0)
        self.assertEqual(unit.read_text().strip(), "active")
        # The contract is exact: another unit or action on db01 is refused.
        self.refused("vm.service", dict(params, unit="tomcat10"))
        with self.assertRaises(ExecutorError):
            svc.validate("F80-H", dict(params, action="restart"), registry)

    def test_f39p_contract_points_the_web_proxy_at_a_host_with_no_server_and_puts_it_back(self) -> None:
        """F39-P (2026-12-08, GitHub 2026-03-05 rebuilt on web01): the contract itself, unpatched. vm.service action
        config on web01: the operator backs the site file up next to itself, writes an edited copy in which the ProxyPass
        of /petition/ names a single backend at 192.168.125.10:8080 (no server there) instead of the balancer over both
        WAS, copies it over the file and restarts apache2. Cleanup is the operator copying the backup back and restarting
        again; root does it when the operator session cannot, and the guard does it when cleanup never comes."""
        svc = load("vm_service_executor")
        params = dict(svc.CONTRACTS["F39-P"])
        registry = json.loads((ROOT / "registry" / "profiles.json").read_text())["profiles"]["vm.service"]
        self.assertEqual(registry["scenario_parameters"]["F39-P"], params)
        self.assertIn("F39-P", registry["parameter_contract"]["allowed_scenarios"])
        conf_path = "/etc/apache2/sites-available/petition.conf"
        old = '\tProxyPass        "/petition/" "balancer://wascluster/petition/" timeout=30'
        new = '\tProxyPass        "/petition/" "http://192.168.125.10:8080/petition/" connectiontimeout=3 retry=30 timeout=30'
        self.assertEqual(svc.check_parameters(params), ["apache2", "config", conf_path, old, new, "-", "-"])
        # The line is the one render.py writes for the T inventory, and the decoys' proxy line is the same line.
        spec = importlib.util.spec_from_file_location("petition_render_f39p", vm_common.INVENTORY.parents[1] / "render.py")
        render = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = render  # render.py 의 dataclass 가 자기 모듈을 찾는다
        spec.loader.exec_module(render)
        inv = json.loads(vm_common.INVENTORY.read_text())
        web = next(h for h in inv["hosts"] if h["role"] == "web")
        rendered = {f["dest"]: f["text"] for f in render.render_host(inv, web)["files"]}
        self.assertEqual(rendered[conf_path].splitlines().count(old), 1)
        self.assertEqual(load("operator_session").PROXY_LINE, old)
        # No VM of the testbed has the new backend's address; the WAS are .11 and .12 in the same network.
        addresses = {nic["addr"] for h in inv["hosts"] for nic in h["nics"]}
        self.assertNotIn("192.168.125.10", addresses)
        self.assertIn("192.168.125.11", addresses)
        units = self.tmp / "units"
        units.mkdir(exist_ok=True)
        (units / "apache2.service-state").write_text("active\n")
        conf = self.tmp / "etc" / "apache2" / "sites-available" / "petition.conf"
        conf.parent.mkdir(parents=True)
        original = "<VirtualHost *:80>\n" + old + "\n" + '\tProxyPassReverse "/petition/" "balancer://wascluster/petition/"\n</VirtualHost>\n'
        conf.write_text(original)
        vm_sandbox.master(self.tmp, "192.168.127.21")
        root = str(self.tmp)

        def call(action: str) -> tuple[int, str]:
            argv, stdin = svc.build_invocation(vm_sandbox.plan("vm.service", "F39-P", params), action)
            argv = [str(conf) if a == conf_path else a for a in argv]
            done = subprocess.run(argv, input=stdin, env=self.env, capture_output=True, timeout=120)
            return done.returncode, done.stderr.decode()

        def operator_lines(before: int) -> list[str]:
            return [l.replace(root, "{root}").split(" ; COMMAND=")[1] for l in vm_sandbox.logged(self.tmp, "sudo-syslog")[before:]
                    if l.startswith(f"sysop : TTY=pts/0 ; PWD={root}/home ")]

        def count() -> int:
            return len(vm_sandbox.logged(self.tmp, "sudo-syslog"))

        n = count()
        rc, err = call("run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(conf.read_text(), original.replace(old, new))
        self.assertEqual(operator_lines(n), [
            "cp -p {root}/etc/apache2/sites-available/petition.conf {root}/etc/apache2/sites-available/petition.conf.bak",
            f"awk -v m={old} -v r={new} $0 == m {{ print r; next }} {{ print }} {{root}}/etc/apache2/sites-available/petition.conf",
            "cp {root}/home/petition.conf.new {root}/etc/apache2/sites-available/petition.conf",
            "systemctl restart apache2",
        ])
        login = [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")][-1]
        self.assertEqual(login.split(" opts=")[0], "login sysop@192.168.127.21 bind=192.168.122.21 tty=yes")
        # A second run while the change is held is refused (the backup is there, the line is gone).
        self.assertNotEqual(call("run")[0], 0)
        n = count()
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(operator_lines(n), [
            "cp {root}/etc/apache2/sites-available/petition.conf.bak {root}/etc/apache2/sites-available/petition.conf",
            "systemctl restart apache2",
            "rm -f {root}/etc/apache2/sites-available/petition.conf.bak"])
        self.assertEqual(conf.read_text(), original)
        self.assertFalse((self.tmp / "home" / "petition.conf.new").exists())  # the operator's own rm, no sudo line
        self.assertFalse(Path(str(conf) + ".bak").exists())
        self.assertEqual(call("recovery")[0], 0)
        # The operator session cannot open at cleanup: root copies the backup back and restarts apache2.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "operator-down").touch()
        rc, err = call("cleanup")
        (self.tmp / "operator-down").unlink()
        self.assertEqual(rc, 0, err)
        self.assertEqual(conf.read_text(), original)
        self.assertEqual(call("recovery")[0], 0)
        # Cleanup never comes: the guard's undo (root) copies the backup back and restarts the unit.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(self.fire("svc-apache2").returncode, 0)
        self.assertEqual(conf.read_text(), original)
        self.assertFalse(Path(str(conf) + ".bak").exists())
        # The contract is exact: another backend address or another action on web01 is refused.
        with self.assertRaises(ExecutorError):
            svc.validate("F39-P", dict(params, replace=new.replace("125.10:", "125.13:")), registry)
        with self.assertRaises(ExecutorError):
            svc.validate("F39-P", dict(params, action="restart", file="-", match="-", replace="-"), registry)

    # ---------------------------------------------------------------- F85-R (vmhost.stress diskfull, router decoy)

    def _disk_fakes(self, mount: Path, cap_kib: int) -> dict[str, str]:
        """df, findmnt and fallocate for a data mount without a real file system: the mount's size is a number in a
        file (a test can grow it, as PostgreSQL's own cleanup frees space), used is the apparent size of the files under
        it, fallocate only sets a file's size (nothing is allocated) and logs each call."""
        bindir = self.tmp / "disk-bin"
        bindir.mkdir(exist_ok=True)
        (self.tmp / "disk-cap").write_text(f"{cap_kib}\n")
        (bindir / "df").write_text(r'''#!/usr/bin/env bash
cap=$(cat "$VM_SANDBOX/disk-cap"); used=$(( $(find "$DISK_ROOT" -type f -printf '%s\n' | awk '{s+=$1} END{print s+0}') / 1024 ))
avail=$(( cap > used ? cap - used : 0 ))
echo "Filesystem 1024-blocks Used Available Capacity Mounted on"
echo "/dev/sdb $cap $used $avail 0% $DISK_ROOT"
''')
        (bindir / "findmnt").write_text(r'''#!/usr/bin/env bash
t="${@: -1}"
case "$t/" in "$DISK_ROOT"/*) echo "$DISK_ROOT" ;; *) echo / ;; esac
''')
        (bindir / "fallocate").write_text(r'''#!/usr/bin/env bash
off=0; len=""
while (( $# > 1 )); do case "$1" in -o) off=$2; shift 2 ;; -l) len=$2; shift 2 ;; *) shift ;; esac; done
f="$1"; n=${len%KiB}; bytes=$(( n * 1024 ))
echo "fallocate $off $len" >>"$VM_SANDBOX/fallocate-log"
truncate -s $(( off + bytes )) "$f"
''')
        for name in ("df", "findmnt", "fallocate"):
            (bindir / name).chmod(0o755)
        return {**self.env, "PATH": f"{bindir}:{self.env['PATH']}", "DISK_ROOT": str(mount)}

    def test_diskfull_fills_the_data_mount_keeps_it_full_and_gives_it_back(self) -> None:
        """F85-R (2026-11-30, GitLab.com 2026-11-04 rebuilt on db01): diskfull fills the database server's data mount to
        the last block an unprivileged process may use with one file, keeps it full while the database's own cleanup
        frees space, refuses the root file system, and its cleanup and the guard's undo remove the file, stop the loop
        and bring the role's service back when it is down."""
        stress = load("vmhost_stress_executor")
        program = vm_common.node_program(stress.DISK_NODE_BODY)
        mount = self.tmp / "pgdata"
        (mount / "backup").mkdir(parents=True)
        (mount / "16-main.dat").write_text("x" * 4096)  # what the cluster already holds
        path = mount / "backup" / "main.bak-20260907.tar"
        cap = 3 * 1024 * 1024  # KiB: 3 GiB, more than check's 1 GiB floor; nothing is allocated (fake fallocate)
        env = self._disk_fakes(mount, cap)
        units = self.tmp / "units"
        units.mkdir(exist_ok=True)
        unit = units / "postgresql@16-main.service-state"
        unit.write_text("active\n")
        args = ["diskfull", str(path), str(mount), "1", "60", "postgresql@16-main"]

        def state() -> str:
            return vm_sandbox.node_call(program, ["state", *args], env).stdout.decode().strip()

        def avail() -> int:
            return int(subprocess.run(["df", "-Pk", str(mount)], env=env, capture_output=True, text=True).stdout.split("\n")[1].split()[3])

        self.assertEqual(state(), "default")
        # Preflight refuses the root file system and a mount that is not the data directory's own.
        done = vm_sandbox.node_call(program, ["check", "diskfull", "/var/lib/x.tar", "/", "1", "60", "postgresql@16-main"], env)
        self.assertEqual(done.returncode, 1)
        self.assertIn(b"the root file system is never filled", done.stderr)
        unit.write_text("inactive\n")
        self.assertEqual(vm_sandbox.node_call(program, ["check", *args], env).returncode, 1)
        self.assertEqual(state(), "postgresql@16-main-down")
        unit.write_text("active\n")
        done = vm_sandbox.node_call(program, ["check", *args], env)
        self.assertEqual(done.returncode, 0, done.stderr)
        # Run: armed first, the file takes every free block, the loop runs.
        done = vm_sandbox.node_call(program, ["run", *args], env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(state(), "ours")
        self.assertEqual(avail(), 0)
        self.assertTrue(path.exists())
        self.assertEqual(vm_sandbox.node_call(program, ["run", *args], env).returncode, 1)
        # The database frees space (old WAL segments after a crash): the loop takes it back within a few periods.
        (self.tmp / "disk-cap").write_text(f"{cap + 16384}\n")
        self.assertEqual(avail(), 16384)
        for _ in range(50):
            if avail() == 0:
                break
            time.sleep(0.2)
        self.assertEqual(avail(), 0)
        self.assertGreaterEqual(len(vm_sandbox.logged(self.tmp, "fallocate-log")), 2)
        # PostgreSQL went down meanwhile (a restart that could not start): cleanup removes the file, stops the loop and
        # starts the unit; a second cleanup is a no-op.
        unit.write_text("inactive\n")
        for _ in range(2):
            done = vm_sandbox.node_call(program, ["cleanup", *args], env)
            self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(path.exists())
        self.assertEqual(state(), "default")
        self.assertIn("start postgresql@16-main", vm_sandbox.logged(self.tmp, "service-log"))
        self.assertFalse((Path(env["OPSJOB_STATE_ROOT"]) / "copykeep.pgid").exists())
        # Self-recovery: cleanup never comes; the guard's undo stops the loop, removes the file, starts the unit.
        bounded = {**env, "REVIVE_STOP_WAIT": "1", "REVIVE_TOTAL": "10"}
        done = vm_sandbox.node_call(program, ["run", *args], bounded)
        self.assertEqual(done.returncode, 0, done.stderr)
        undo = (Path(env["OPSJOB_STATE_ROOT"]) / "copykeep.undo").read_text()
        self.assertIn(f"rm -f {path}", undo)
        self.assertIn("revive_up ()", undo)
        record = node_guard_fakes.unit_record(env, "copykeep")
        self.assertIn(f"r! {path}", Path(record[2]).read_text())
        unit.write_text("inactive\n")
        fired = node_guard_fakes.fire(env, "copykeep", extra_env=env)
        self.assertEqual(fired.returncode, 0, fired.stderr)
        self.assertFalse(path.exists())
        self.assertEqual(state(), "default")
        self.assertEqual(vm_sandbox.logged(self.tmp, "service-log").count("start postgresql@16-main"), 2)

    def test_f85r_contracts_fill_only_the_db_data_mount_and_the_decoy_only_raises_a_ceiling(self) -> None:
        """F85-R: the two contracts as registered. diskfull names db01's data mount, a file outside the data directory
        with a neutral name, a lead the runner spends before touching the node, and the server role's service; the
        runner side passes every node word but the lead. The router decoy changes one conntrack sysctl only (no rule,
        route or log prefix), up from the kernel default the fake answers (65536)."""
        stress = load("vmhost_stress_executor")
        config = load("router_config_executor")
        registry = json.loads((ROOT / "registry" / "profiles.json").read_text())["profiles"]
        disk = dict(stress.CONTRACTS["F85-R"])
        decoy = dict(config.CONTRACTS["F85-R"])
        self.assertEqual(registry["vmhost.stress"]["scenario_parameters"]["F85-R"], disk)
        self.assertEqual(registry["router.config"]["scenario_parameters"]["F85-R"], decoy)
        self.assertEqual(registry["vmhost.stress"]["parameter_contract"]["allowed_scenarios"], ["F80-P", "F85-R"])
        self.assertEqual(registry["router.config"]["parameter_contract"]["allowed_scenarios"], ["F72-P", "F85-R", "F95-R"])
        self.assertEqual(stress.check_parameters(disk), ["diskfull", "/pgdata/backup/main.bak-20260907.tar", "/pgdata",
                                                         "2", "1500", "postgresql@16-main", "180"])
        self.assertEqual(config.check_parameters(decoy), ["conntrack", "-", "-", "net.netfilter.nf_conntrack_max=131072"])
        argv, stdin = stress.build_invocation(vm_sandbox.plan("vmhost.stress", "F85-R", disk), "run")
        self.assertEqual(argv[-7:], ["diskfull", "/pgdata/backup/main.bak-20260907.tar", "/pgdata", "2", "1500",
                                     "postgresql@16-main", "180"])
        self.assertIn(b'sleep "$lead"', stdin)
        for word in (b"F85", b"f85"):
            self.assertNotIn(word, stdin)
        # The runner side spends the lead and hands the node every other word.
        harness = (b'node_args=("$@"); action=run\nneed_master() { :; }\nnode_call() { echo "node $* ${node_args[*]}"; }\n'
                   + stress.DISK_DISPATCH)
        done = subprocess.run(["bash", "-c", harness.decode(), "x", "diskfull", "/p", "/m", "2", "1500", "pg", "0"],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), "node run diskfull /p /m 2 1500 pg")
        done = subprocess.run(["bash", "-c", harness.decode(), "x", "diskfull", "/p", "/m", "2", "1500", "pg", "x1"],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 2)
        # The contract is exact and the mode's guards hold for any contract.
        for bad in (dict(disk, mount="/"), dict(disk, path="/pgdata/16/main/base/1/2"), dict(disk, path="/var/backup/x.tar"),
                    dict(disk, path="/pgdata/backup/test-copy.tar"), dict(disk, path="/pgdata/backup/Main.tar"),
                    dict(disk, revive_unit="tomcat10"), dict(disk, keep_full_seconds=0), dict(disk, lead_seconds=601),
                    dict(disk, host="192.168.127.31", node="was01"), dict(disk, extra=1)):
            self.refused("vmhost.stress", bad)
        with self.assertRaises(ExecutorError):
            stress.validate("F85-R", dict(disk, lead_seconds=60), registry["vmhost.stress"])
        # The other modes keep their keys: a diskfull word does not pass in them.
        with self.assertRaises(ExecutorError):
            stress.check_parameters(dict(self.params("vmhost.stress"), mount="/pgdata"))
        # The decoy, through the operator path: one sysctl line in, the old value back at cleanup.
        env = self._hv_ok(self.env)
        vm_sandbox.master(self.tmp, "192.168.127.2")
        rc, _, err = vm_sandbox.runner_call(config, "router.config", decoy, "run", env)
        self.assertEqual(rc, 0, err)
        self.assertEqual(self._operator_lines(), [
            "sysop : TTY=pts/0 ; PWD={home} ; USER=root ; COMMAND=sysctl -w net.netfilter.nf_conntrack_max=131072"])
        self.assertEqual(vm_sandbox.logged(self.tmp, "hv-log"), ["probe 192.168.123.254"])
        rc, _, err = vm_sandbox.runner_call(config, "router.config", decoy, "cleanup", env)
        self.assertEqual(rc, 0, err)
        self.assertEqual(self._operator_lines()[1:], [
            "sysop : TTY=pts/0 ; PWD={home} ; USER=root ; COMMAND=sysctl -w net.netfilter.nf_conntrack_max=65536"])
        self.assertEqual((self.tmp / "sysctl" / "net.netfilter.nf_conntrack_max").read_text().strip(), "65536")
        self.assertEqual(vm_sandbox.runner_call(config, "router.config", decoy, "recovery", env)[0], 0)
        # The router already has the contract's value (review 1, 8): preflight and run refuse before arming and before
        # the operator types anything.
        (self.tmp / "sysctl" / "net.netfilter.nf_conntrack_max").write_text("131072\n")
        lines = len(self._operator_lines())
        logins = len([l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")])
        for action in ("preflight", "run"):
            rc, _, err = vm_sandbox.runner_call(config, "router.config", decoy, action, env)
            self.assertEqual(rc, 1, action)
            self.assertIn("net.netfilter.nf_conntrack_max is already 131072", err)
        self.assertEqual(len(self._operator_lines()), lines)
        self.assertEqual(len([l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]), logins)
        self.assertEqual(node_guard_fakes.unit_record(env, "cfg-conntrack"), [])

    # ---------------------------------------------------------------- F95-R (router.config links, WAS side downlink)

    def test_f95r_operator_takes_the_was_downlink_down_and_it_comes_back_every_way(self) -> None:
        """F95-R: the operator takes the router's WAS side downlink ens20 administratively down (one sudo ip link line)
        and the kernel drops the WAS network's connected route with it. Every way back brings the link up: the
        operator's cleanup, the root take-back when the operator cannot log in, the guard's undo when cleanup never
        comes, and a cleanup that finds the link already up again (after a reboot) types nothing. A link that is down
        before the run (someone else's) refuses preflight and run with nothing armed or typed. Earlier contracts keep
        their four words."""
        config = load("router_config_executor")
        registry = json.loads((ROOT / "registry" / "profiles.json").read_text())["profiles"]
        contract = dict(config.CONTRACTS["F95-R"])
        self.assertEqual(registry["router.config"]["scenario_parameters"]["F95-R"], contract)
        self.assertIn("F95-R", registry["router.config"]["parameter_contract"]["allowed_scenarios"])
        self.assertEqual(config.check_parameters(contract), ["port-check", "-", "-", "-", "ens20=down"])
        self.assertEqual(len(config.check_parameters(config.CONTRACTS["F72-P"])), 4)
        self.assertEqual(len(config.check_parameters(config.CONTRACTS["F85-R"])), 4)
        argv, stdin = config.build_invocation(vm_sandbox.plan("router.config", "F95-R", contract), "run")
        self.assertEqual(argv[-6:], ["operator", "port-check", "-", "-", "-", "ens20=down"])
        for word in (b"F95", b"f95"):
            self.assertNotIn(word, stdin)
        # Only a downlink, only down, exactly one; the upstream and management NICs never pass.
        for bad in ([{"ifname": "ens18", "state": "down"}], [{"ifname": "ens22", "state": "down"}],
                    [{"ifname": "eth0", "state": "down"}], [{"ifname": "ens20", "state": "up"}], [],
                    [{"ifname": "ens20", "state": "down"}, {"ifname": "ens21", "state": "down"}],
                    [{"ifname": "ens20"}], "ens20=down"):
            self.refused("router.config", dict(contract, links=bad))
        self.refused("router.config", dict(contract, host="192.168.127.21", node="web01"))
        env = self._hv_ok(self.env)
        shell = vm_sandbox.NetnsShell(self.tmp, env, "ip link add ens20 type dummy; ip addr add 192.168.125.1/24 dev ens20; "
                                                    "ip link set ens20 up")
        call = lambda action: vm_sandbox.runner_call(config, "router.config", contract, action, env, shell=shell)  # noqa: E731
        def is_up() -> bool:
            out = shell.run("ip -o link show dev ens20\n")[1]
            return "UP" in out.split("<", 1)[1].split(">", 1)[0].split(",")
        has_route = lambda: "192.168.125.0/24" in shell.run("ip route\n")[1]  # noqa: E731
        try:
            vm_sandbox.master(self.tmp, "192.168.127.2")
            self.assertTrue(is_up() and has_route())
            self.assertEqual(call("preflight")[0], 0)
            rc, _, err = call("run")
            self.assertEqual(rc, 0, err)
            self.assertFalse(is_up())
            self.assertFalse(has_route())
            self.assertEqual(self._operator_lines(), [
                "sysop : TTY=pts/0 ; PWD={home} ; USER=root ; COMMAND=ip link set dev ens20 down"])
            self.assertEqual(vm_sandbox.logged(self.tmp, "hv-log"), ["probe 192.168.123.254"])
            self.assertFalse((self.tmp / "home" / "port-check.nft").exists())
            # Idempotent: preflight and a second run refuse while the link is down.
            self.assertEqual(call("preflight")[0], 1)
            self.assertEqual(call("run")[0], 1)
            self.assertEqual(call("recovery")[0], 1)
            # Cleanup is the operator's: one line brings the link up, the kernel puts the route back.
            rc, _, err = call("cleanup")
            self.assertEqual(rc, 0, err)
            self.assertEqual(self._operator_lines()[1:], [
                "sysop : TTY=pts/0 ; PWD={home} ; USER=root ; COMMAND=ip link set dev ens20 up"])
            self.assertTrue(is_up() and has_route())
            self.assertEqual(call("recovery")[0], 0)
            # A second cleanup (and one after a reboot brought the link up) types nothing and succeeds.
            lines = len(self._operator_lines())
            self.assertEqual(call("cleanup")[0], 0)
            self.assertEqual(len(self._operator_lines()), lines)
            # The operator cannot log in: the run fails and the executor brings the link back as root.
            (self.tmp / "operator-down").touch()
            rc, _, err = call("run")
            self.assertEqual(rc, 1)
            self.assertIn("the operator session failed", err)
            self.assertTrue(is_up())
            self.assertEqual(call("recovery")[0], 0)
            (self.tmp / "operator-down").unlink()
            # Cleanup without the operator: root takes the link back up.
            self.assertEqual(call("run")[0], 0)
            (self.tmp / "operator-down").touch()
            rc, _, err = call("cleanup")
            self.assertEqual(rc, 0, err)
            self.assertIn("the executor takes the change back", err)
            self.assertTrue(is_up() and has_route())
            self.assertEqual(call("recovery")[0], 0)
            (self.tmp / "operator-down").unlink()
            # Self-recovery: the guard's undo (root, no operator) brings the link up when cleanup never comes.
            for timer in node_guard_fakes.timers(self.env):
                (Path(self.env["FAKE_SYSTEMD"]) / timer).unlink()
            self.assertEqual(call("run")[0], 0)
            undo = Path(self.env["OPSJOB_STATE_ROOT"]) / "cfg-port-check.undo"
            self.assertIn("ip link set dev ens20 up", undo.read_text())
            self.assertNotIn("sysop", undo.read_text())
            rc, _, err = shell.run(f"bash {shlex.quote(str(undo))}\n")
            self.assertEqual(rc, 0, err)
            self.assertTrue(is_up() and has_route())
            self.assertEqual(call("recovery")[0], 0)
            self.assertEqual(call("cleanup")[0], 0)
            # Someone else's down link (a stale state): preflight and run refuse before arming or typing anything.
            lines = len(self._operator_lines())
            logins = len([l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")])
            shell.run("ip link set ens20 down\n")
            for action in ("preflight", "run"):
                rc, _, err = call(action)
                self.assertEqual(rc, 1, action)
            self.assertEqual(len(self._operator_lines()), lines)
            self.assertEqual(len([l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]), logins)
            shell.run("ip link set ens20 up\n")
        finally:
            shell.close()

    def test_the_operator_path_is_a_real_login_and_its_lines_reach_119(self) -> None:
        """Q35 conditions ③ ④: the operator path leaves key authentication, a pty, a session that opens and closes
        and sudo lines with TTY=pts/N, all of which reach 119: a real rsyslogd with the repository's VM first rule
        forwards them and diverts only the executor's lines. The old form (setpriv over the executor's connection)
        is gone from every operator executor."""
        svc = load("vm_service_executor")
        units = self.tmp / "units"
        units.mkdir(exist_ok=True)
        (units / "tomcat10.service-state").write_text("active\n")
        vm_sandbox.master(self.tmp, "192.168.127.31")
        rc, _, err = self._service_call(svc, self.params("vm.service", action="restart"), "run")
        self.assertEqual(rc, 0, err)
        login = [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]
        self.assertEqual(len(login), 1)
        for word in ("bind=192.168.122.21", "tty=yes", "ControlPath=none", "BatchMode=yes", "StrictHostKeyChecking=yes"):
            self.assertIn(word, login[0])
        sudo = [l.replace(self.env["OPS_HOME"], "/home/sysop") for l in vm_sandbox.logged(self.tmp, "sudo-syslog")]
        self.assertEqual(sudo, ["sysop : TTY=pts/0 ; PWD=/home/sysop ; USER=root ; COMMAND=systemctl restart tomcat10"])
        for name in ("vm_executor_common.py", "vm_service_executor.py", "router_config_executor.py"):
            source = (PROFILES / name).read_text()
            self.assertNotIn("setpriv", source.split('"""', 2)[-1] if name != "vm_executor_common.py" else source.replace(
                "PG_SETPRIV", ""), name)
        if not (shutil.which("rsyslogd") and shutil.which("logger")):
            self.skipTest("rsyslogd 와 logger 가 필요")
        spec = importlib.util.spec_from_file_location(
            "pipeline_patterns_t", ROOT.parents[1] / "civil-petition" / "deploy" / "tools" / "pipeline_patterns.py")
        pat = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pat)
        rule = (ROOT.parents[1] / "civil-petition" / "deploy" / "templates" / "common" / "rsyslog-00-opsjobs.conf").read_text()
        for key, value in (("executor_name_re", pat.rainer(pat.name_ere("opsjob"))), ("executor_uid_re", pat.rainer(pat.uid_ere(1450))),
                           ("run_r_re", pat.rainer(pat.RUN_R)), ("executor_uid", "1450"), ("executor_name", "opsjob")):
            rule = rule.replace("{{" + key + "}}", value)
        self.assertNotIn("{{", rule)
        rule = rule.replace("/var/log/opsjobs.log", "{diverted}")
        operator = [("authpriv.info", "sshd", "Accepted publickey for sysop from 192.168.127.5 port 51234 ssh2: ED25519 SHA256:abc"),
                    ("authpriv.info", "sshd", "pam_unix(sshd:session): session opened for user sysop(uid=1000) by sysop(uid=0)"),
                    ("authpriv.info", "systemd-logind", "New session 31 of user sysop."),
                    ("daemon.info", "systemd", "Started session-31.scope - Session 31 of User sysop."),
                    # The operator's own user manager and slice (uid 1000 in the systemd places the executor pattern uses).
                    ("daemon.info", "systemd", "Created slice user-1000.slice - User Slice of UID 1000."),
                    ("daemon.info", "systemd", "Starting user@1000.service - User Manager for UID 1000..."),
                    ("daemon.info", "systemd", "run-user-1000.mount: Deactivated successfully."),
                    *[("authpriv.notice", "sudo", line) for line in sudo],
                    ("authpriv.info", "sudo", "pam_unix(sudo:session): session opened for user root(uid=0) by sysop(uid=1000)"),
                    ("authpriv.info", "sshd", "Received disconnect from 192.168.127.5 port 51234:11: disconnected by user"),
                    ("authpriv.info", "sshd", "pam_unix(sshd:session): session closed for user sysop")]
        executor = [("authpriv.info", "sshd", "Accepted publickey for opsjob from 192.168.127.1 port 40000 ssh2"),
                    ("authpriv.notice", "sudo", "opsjob : PWD=/home/opsjob ; USER=root ; COMMAND=/usr/bin/bash -s"),
                    ("daemon.info", "systemd", "Started run-r0123456789abcdef0123456789abcdef.timer.")]
        forward, diverted = vm_sandbox.run_rsyslogd(rule, executor + operator, self.tmp / "rs")
        for _, _, message in operator:
            self.assertIn(message, forward)
            self.assertNotIn(message, diverted)
        for _, _, message in executor:
            self.assertIn(message, diverted)
            self.assertNotIn(message, forward)

    def test_normal_time_operator_sessions_have_the_same_form(self) -> None:
        """Q35 condition ②: the runner's normal-time operator session (operator_session.py) is the injection's form:
        the same ssh words, the same account and source address, the same remote command, the same lock."""
        sess = load("operator_session")
        argv, text = sess.check_session("was01")
        self.assertEqual(argv[-2], "sysop@192.168.127.31")
        self.assertEqual(argv[-1], "bash -c " + shlex.quote(text))
        self.assertEqual(shlex.split(argv[-1]), ["bash", "-c", text])
        self.assertTrue(text.startswith(sess.SESSION_PROLOGUE + "set -e\n") and text.endswith("\nexit 0"))
        self.assertIn("sudo systemctl status tomcat10 --no-pager", text)
        # Read-only on every role (review rv-t4o M4 V4): no word that changes a VM in any role's lines.
        changing = (" rm ", " cp ", " mv ", " tee ", ">", "restart", "stop", "start", "kill", "flush", "delete",
                    " add ", " del ", " -w ", " -f ", "reload", "truncate", " dd ", "mkfs", "chmod", "chown", " sed ")
        self.assertEqual(sorted(sess.ROLE_CHECKS), ["db", "router", "was", "web"])
        for role, lines in sess.ROLE_CHECKS.items():
            for line in lines:
                for word in changing:
                    if word == ">" and "|" in line:
                        continue
                    with self.subTest(role=role, line=line, word=word):
                        self.assertNotIn(word, f" {line} ")
        # The bash op_session of the executors: the same ssh words, the same quoting of the same text.
        head = vm_common.RUNNER_HEAD.decode()
        bash_words = re.search(r"op_ssh=\((.*?)\)\n", head, re.S).group(1).split()
        self.assertEqual([w.strip('"').replace("$keys", "/root/.ssh/vm-ops") for w in bash_words], argv[:-2])
        self.assertIn('timeout --foreground -k 10 300 "${op_ssh[@]}" "sysop@$host" "bash -c $(op_quote "$text")"', head)
        self.assertIn('8>"$ctl/operator-$node.lock"', head)
        functions = re.search(r"^op_quote\(\).*?^\}\n", head, re.S | re.M).group(0)
        typed = "\n".join(sess.ROLE_CHECKS["was"])
        # op_session's own text line, run as it stands in the head (the prologue, set -e, the lines, exit 0).
        text_line = re.search(r'^  text=.*$', head, re.M).group(0)
        done = subprocess.run(["bash", "-c", functions + 'op_session() { local text\n' + text_line + '\nprintf "%s" "$text"; }\n'
                               'text=$(printf "%s\\n" "$1" | op_session); printf "bash -c %s" "$(op_quote "$text")"', "_", typed],
                              capture_output=True, text=True, check=True)
        self.assertEqual(done.stdout, argv[-1])
        self.assertEqual(sess.lock_path("was01").name, "operator-was01.lock")
        self.assertEqual(sess.SESSION_TIMEOUT_SECONDS, 90)
        # Routers and servers only, and the addresses are the inventory's.
        with self.assertRaises(sess.Refused):
            sess.check_session("loadgen")
        self.assertEqual(sess.routine_nodes(), [n for n, r in vm_common.VMS.items() if r["role"] != "loadgen"])
        listed = subprocess.run([sys.executable, str(PROFILES / "operator_session.py"), "--list-nodes"], capture_output=True,
                                text=True, check=True).stdout
        self.assertEqual(json.loads(listed), ["rt-core01", "web01", "was01", "was02", "db01"])
        inv = json.loads(vm_common.INVENTORY.read_text())
        self.assertEqual(inv["hypervisor"]["operator_addr"], vm_common.OPERATOR_BIND_ADDR)
        mgmt = next(n for n in inv["networks"].values() if n.get("management"))
        self.assertEqual(mgmt["operator_host_addr"], vm_common.OPERATOR_SOURCE_ADDR)
        self.assertNotEqual(mgmt["operator_host_addr"], mgmt["host_addr"])
        # A run through the fake ssh: one new login from the operator address, stdin closed, read-only commands run.
        env = {**self.env}
        done = subprocess.run([sys.executable, str(PROFILES / "operator_session.py"), "--node", "was01", "--check"],
                              env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        login = vm_sandbox.logged(self.tmp, "ssh-log")[-1]
        self.assertTrue(login.startswith("login sysop@192.168.127.31 bind=192.168.122.21 tty=yes"), login)
        self.assertIn("stdin=null lock=held", login)  # the CLI holds the VM lock while its session runs
        self.assertIn("ServerAliveInterval=15", login)
        # An executor's operator session holds the VM: the normal-time session does not wait, it says busy (75).
        import fcntl
        lock = sess.lock_path("was01")
        with open(Path(env["CIVIL_PETITION_SSH_CONTROL_DIR"]) / lock.name, "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            before = len(vm_sandbox.logged(self.tmp, "ssh-log"))
            done = subprocess.run([sys.executable, str(PROFILES / "operator_session.py"), "--node", "was01", "--check"],
                                  env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 75, done.stderr)
            self.assertIn("busy", done.stderr)
            self.assertEqual(len(vm_sandbox.logged(self.tmp, "ssh-log")), before)
        self.assertEqual(subprocess.run([sys.executable, str(PROFILES / "operator_session.py"), "--node", "loadgen", "--check"],
                                        env=env, capture_output=True, text=True, timeout=60).returncode, 3)

    def _decoy_box(self):
        """The sandbox VM for decoys: a deployed WAR (a real zip, the variant maker reads it), the site file with the
        proxy line once, the executor's master up, active units. Release paths are moved into the sandbox."""
        import zipfile
        sess = load("operator_session")
        root = self.tmp
        war = root / "webapps" / "petition.war"
        war.parent.mkdir()
        with zipfile.ZipFile(war, "w") as z:
            z.writestr("WEB-INF/web.xml", "<web-app/>\n")
            z.writestr("WEB-INF/classes/app.properties", "name=petition\n")
        self.deployed = war.read_bytes()
        digest = hashlib.sha256(self.deployed).hexdigest()
        (root / "war.sha256").write_text(f"{digest}  petition.war\n")
        releases = root / "releases"
        conf = root / "etc" / "apache2" / "petition.conf"
        conf.parent.mkdir(parents=True)
        conf.write_text("<VirtualHost *:80>\n" + sess.PROXY_LINE + "\n</VirtualHost>\n")
        units = root / "units"
        units.mkdir(exist_ok=True)
        for unit in ("tomcat10", "apache2"):
            (units / f"{unit}.service-state").write_text("active\n")
        for host in ("192.168.127.21", "192.168.127.31", "192.168.127.32"):
            vm_sandbox.master(root, host)
        env = {**self.env, "PETITION_WAR": str(war), "PETITION_WAR_BAK": str(root / "petition.war.bak"),
               "PETITION_WAR_SHA256": str(root / "war.sha256"), "PETITION_RELEASES": str(releases),
               "PETITION_DECOY_MADE": str(root / "decoy-made.list")}
        prefix = sess.decoy_release("0" * 64).rsplit("/", 1)[0] + "/"
        real = sess.decoy_invocation

        def moved(arg: str) -> str:
            if arg == sess.WEB_CONF:
                return str(conf)
            return str(releases) + "/" + arg[len(prefix):] if arg.startswith(prefix) else arg

        def invocation(params, hold, action):
            argv, stdin = real(params, hold, action)
            return [moved(a) for a in argv], stdin
        return sess, env, war, conf, digest, invocation

    def _sudo_commands(self, before: int) -> list[str]:
        root = str(self.tmp)
        return [l.split(" ; COMMAND=")[1].replace(root, "{root}") for l in vm_sandbox.logged(self.tmp, "sudo-syslog")[before:]
                if l.startswith("sysop : TTY=pts/0")]

    def test_the_operator_session_gives_its_terminal_a_size_so_no_pager_waits(self) -> None:
        """F88-R DIRTY (2026-12-11): `ssh -tt -n` gives the operator's pty 0 rows and 0 columns; psql then takes any result
        as longer than the screen and its pager waits for a key until the session's time limit. The session's first line
        gives the terminal a size (and sets the pagers to cat), so a result goes straight out. The stand-in below decides
        as psql does (a terminal on stdout and more lines than the screen's rows: the pager, which reads a key from the
        terminal); the fake ssh runs the session on a real pty that starts at 0 rows, as sshd's does here."""
        sess = load("operator_session")
        select = self.tmp / "long-select"
        select.write_text("#!/usr/bin/env bash\n"
                          "read -r rows cols < <(stty size </dev/tty)\n"
                          "if [[ -t 1 ]] && (( rows < 60 )); then echo \"(pager, ${rows} rows)\"; read -r _ </dev/tty; fi\n"
                          "seq 1 60\n")
        select.chmod(0o755)
        ssh = self.tmp / "vm-bin" / "ssh"
        line = f"sudo -u postgres {select}"
        env = {**self.env, "FAKE_PTY_LIMIT": "5"}
        run = lambda text: subprocess.run([str(ssh), "-tt", "-n", "sysop@192.168.133.31", sess.remote_command(text)],  # noqa: E731
                                          env=env, capture_output=True, text=True, timeout=60)
        # Without the size (the old session text): the pager waits and the session ends at its limit.
        old = run("set -e\n" + line + "\nexit 0")
        self.assertEqual(old.returncode, 124, old.stdout + old.stderr)
        self.assertIn("(pager, 0 rows)", old.stdout)
        # The session as it is now: the whole result, no pager, exit 0.
        new = run(sess.session_text([line]))
        self.assertEqual(new.returncode, 0, new.stdout + new.stderr)
        self.assertNotIn("(pager", new.stdout)
        self.assertEqual(new.stdout.split()[-60:], [str(i) for i in range(1, 61)])
        # The sudo COMMAND= line is the operator's line as before: nothing of the prologue reaches it.
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-1].split("COMMAND=")[1], str(select))
        # The executors' op_session builds the same text (the prologue first).
        self.assertIn(sess.SESSION_PROLOGUE.rstrip("\n"), vm_common.RUNNER_HEAD.decode())

    def test_decoys_are_vm_service_changes_with_harmless_values(self) -> None:
        """T4U, review rv-t4u R1 (가): a decoy is the vm.service executor's own change and undo, so its sudo COMMAND
        lines (backup files, word order, the restart) are an injection's; only the values are harmless (the WAR's own
        bytes as the release, the proxy timeout 30 -> 31). change and revert are two calls; the guard is armed with the
        policy's longest gap plus the margin. After each call the application answers its health check (R4). A revert
        with nothing to undo is 0."""
        sess, env, war, conf, digest, invocation = self._decoy_box()
        holds, stdins = [], []
        real = invocation
        conf.chmod(0o640)
        original = conf.read_text()

        def recorded(params, hold, action):
            holds.append(hold)
            argv, stdin = real(params, hold, action)
            stdins.append(stdin)
            return argv, stdin
        with unittest.mock.patch.dict(os.environ, env), unittest.mock.patch.object(sess, "decoy_invocation", recorded):
            self.assertEqual(sess.run_decoy("was02", "war_redeploy", "revert"), 0)  # nothing to undo
            self.assertFalse((self.tmp / "petition.war.bak").exists())
            # war_redeploy, apply then undo.
            n = len(vm_sandbox.logged(self.tmp, "sudo-syslog"))
            self.assertEqual(sess.run_decoy("was01", "war_redeploy", "change"), 0)
            lines = self._sudo_commands(n)
            self.assertEqual(lines[0], "cp -p {root}/webapps/petition.war {root}/petition.war.bak")
            variants = sorted((self.tmp / "releases").glob("petition-*.war"))
            self.assertEqual(len(variants), 1)  # made on the spot for this decoy (D-B)
            self.assertEqual(lines[1], f"cp {{root}}/releases/{variants[0].name} {{root}}/webapps/petition.war")
            self.assertEqual(lines[2:], ["systemctl restart tomcat10"])
            self.assertTrue((self.tmp / "petition.war.bak").exists())
            self.assertEqual(war.read_bytes(), variants[0].read_bytes())
            self.assertEqual(variants[0].name, f"petition-{hashlib.sha256(variants[0].read_bytes()).hexdigest()[:12]}.war")
            self.assertTrue(node_guard_fakes.timers(self.env), "the executor's guard is armed while the decoy holds")
            n = len(vm_sandbox.logged(self.tmp, "sudo-syslog"))
            self.assertEqual(sess.run_decoy("was01", "war_redeploy", "revert"), 0)
            self.assertEqual(self._sudo_commands(n), ["cp {root}/petition.war.bak {root}/webapps/petition.war",
                                                      "systemctl restart tomcat10", "rm -f {root}/petition.war.bak"])
            self.assertFalse((self.tmp / "petition.war.bak").exists())
            self.assertEqual(war.read_bytes(), self.deployed)
            self.assertEqual(list((self.tmp / "releases").glob("petition-*.war")), [])  # the revert removed its variant
            # config_reapply on web01: an injection's config lines and restart, the proxy timeout one second longer.
            n = len(vm_sandbox.logged(self.tmp, "sudo-syslog"))
            self.assertEqual(sess.run_decoy("web01", "config_reapply", "change"), 0)
            lines = self._sudo_commands(n)
            self.assertEqual(lines[0], "cp -p {root}/etc/apache2/petition.conf {root}/etc/apache2/petition.conf.bak")
            drawn = [t for t in sess.PROXY_TIMEOUTS if lines[1].startswith("awk -v m=" + sess.PROXY_LINE + " -v r=" + sess.proxy_line(t) + " ")]
            self.assertEqual(len(drawn), 1, lines[1])
            self.assertEqual(lines[2:], ["cp {root}/home/petition.conf.new {root}/etc/apache2/petition.conf",
                                         "systemctl restart apache2"])
            self.assertIn(f"timeout={drawn[0]}", conf.read_text())
            n = len(vm_sandbox.logged(self.tmp, "sudo-syslog"))
            self.assertEqual(sess.run_decoy("web01", "config_reapply", "revert"), 0)
            self.assertEqual(self._sudo_commands(n), ["cp {root}/etc/apache2/petition.conf.bak {root}/etc/apache2/petition.conf",
                                                      "systemctl restart apache2", "rm -f {root}/etc/apache2/petition.conf.bak"])
            # Back as it was, byte for byte and mode (rv-t4u2 N7).
            self.assertEqual(conf.read_text(), original)
            self.assertEqual(conf.stat().st_mode & 0o777, 0o640)
            self.assertIn("http://127.0.0.1:80/petition/api/health", vm_sandbox.logged(self.tmp, "curl-log"))
            self.assertIn("http://127.0.0.1:8080/petition/api/health", vm_sandbox.logged(self.tmp, "curl-log"))
            # The operator logins: one per phase, from the operator address with a pty.
            logins = [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]
            self.assertEqual(len(logins), 4)
            self.assertTrue(all(" bind=192.168.122.21 tty=yes " in l for l in logins), logins)
        policy = json.loads((PROFILES.parent / "registry" / "decoy-deployments.json").read_text())
        # The guard's deadline is the longest gap plus 600 seconds, as the invocation carries it (rv-t4u2 N2).
        self.assertEqual(set(holds), {policy["vm_hold_sec"]["max"]})
        expiry = policy["vm_hold_sec"]["max"] + 600
        self.assertTrue(all(f"expire_after={expiry} ".encode() in stdin for stdin in stdins), expiry)
        # The same lines as an injection by construction: the decoy goes through vm.service's own invocation.
        params = sess.decoy_params("was02", "war_redeploy", digest)
        svc = load("vm_service_executor")
        self.assertEqual(svc.check_parameters(params)[1], "war")
        self.assertEqual(sess.decoy_params("web01", "config_reapply")["action"], "config")

    def test_a_decoy_that_hurts_the_application_is_taken_back_at_once(self) -> None:
        """Review rv-t4u R4: the application must answer its health check after the change; otherwise the decoy is
        undone on the spot (the operator's undo, root for the rest) and the call fails."""
        sess, env, war, conf, digest, invocation = self._decoy_box()
        (self.tmp / "health-down").touch()
        with unittest.mock.patch.dict(os.environ, env), unittest.mock.patch.object(sess, "decoy_invocation", invocation), \
                unittest.mock.patch.object(sess, "HEALTH_WAIT_SECONDS", 3):
            self.assertEqual(sess.run_decoy("was01", "war_redeploy", "change"), 1)
        self.assertFalse((self.tmp / "petition.war.bak").exists())
        self.assertEqual(war.read_bytes(), self.deployed)

    def test_decoy_refusals_and_codes(self) -> None:
        sess, env, *_ = self._decoy_box()
        cli = [sys.executable, str(PROFILES / "operator_session.py")]
        for node, kind in (("web01", "war_redeploy"), ("was01", "config_reapply"), ("db01", "war_redeploy"),
                           ("rt-core01", "config_reapply"), ("was01", "restart")):
            with self.subTest(node=node, kind=kind):
                for flag in ("--decoy-change", "--decoy-revert"):
                    done = subprocess.run(cli + ["--node", node, flag, kind], env=env, capture_output=True, text=True, timeout=60)
                    self.assertEqual(done.returncode, 3, done.stderr)
        self.assertEqual(subprocess.run(cli + ["--decoy-change", "war_redeploy"], env=env,
                                        capture_output=True, text=True, timeout=60).returncode, 2)
        import fcntl
        Path(env["CIVIL_PETITION_SSH_CONTROL_DIR"]).mkdir(parents=True, exist_ok=True)
        with open(Path(env["CIVIL_PETITION_SSH_CONTROL_DIR"]) / "operator-was02.lock", "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            done = subprocess.run(cli + ["--node", "was02", "--decoy-change", "war_redeploy"],
                                  env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 75, done.stderr)
        # The executor's connection down: the WAR's checksum cannot be read, refused without a login.
        vm_sandbox.master(self.tmp, "192.168.127.31", up=False)
        before = [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]
        done = subprocess.run(cli + ["--node", "was01", "--decoy-change", "war_redeploy"],
                              env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 3, done.stderr)
        self.assertEqual([l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")], before)
        self.assertEqual(sorted(sess.decoy_nodes("war_redeploy")), ["was01", "was02"])
        self.assertEqual(sess.decoy_nodes("config_reapply"), ["web01"])

    def test_a_held_decoy_gets_its_own_guard_and_names_what_it_changed(self) -> None:
        """rv-t4u3 D1 (runner contract): --guard-sec sets the executor guard's deadline for a decoy the runner puts
        back only after the recording; a change that succeeded names, last, each file it left different from the
        runner's drift reads check ("@@ decoy-changed <path>"): the site file for config_reapply, the deployed WAR for
        the war decoy (war.sha256)."""
        import contextlib
        import io
        sess, env, war, conf, digest, invocation = self._decoy_box()
        stdins = []

        def recorded(params, hold, action):
            argv, stdin = invocation(params, hold, action)
            stdins.append((action, stdin))
            return argv, stdin
        with unittest.mock.patch.dict(os.environ, env), unittest.mock.patch.object(sess, "decoy_invocation", recorded):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(sess.run_decoy("web01", "config_reapply", "change", 12000), 0)
            self.assertEqual(out.getvalue().splitlines(), [f"@@ decoy-changed {sess.WEB_CONF}"])
            self.assertIn(b"expire_after=12000 ", stdins[-1][1])
            self.assertEqual(sess.run_decoy("web01", "config_reapply", "revert"), 0)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(sess.run_decoy("was01", "war_redeploy", "change", 9000), 0)
            self.assertEqual(out.getvalue().splitlines(), [f"@@ decoy-changed {sess.WAR}"])
            self.assertEqual(sess.WAR, "/var/lib/tomcat10/webapps/petition.war")
            self.assertIn(b"expire_after=9000 ", stdins[-1][1])
            self.assertEqual(sess.run_decoy("was01", "war_redeploy", "revert"), 0)
        cli = [sys.executable, str(PROFILES / "operator_session.py")]
        for args in (["--node", "web01", "--decoy-change", "config_reapply", "--guard-sec", "659"],
                     ["--node", "web01", "--decoy-change", "config_reapply", "--guard-sec", "16001"],
                     ["--node", "web01", "--decoy-revert", "config_reapply", "--guard-sec", "900"]):
            with self.subTest(args=args):
                done = subprocess.run(cli + args, env=env, capture_output=True, text=True, timeout=60)
                self.assertEqual(done.returncode, 3, done.stderr)
        self.assertEqual(sess.GUARD_SEC_RANGE, (660, 16000))

    def test_every_war_decoy_makes_a_new_release(self) -> None:
        """Command session D-B: two war decoys on the same VM make two different releases (fresh tokens), each
        removed by its revert."""
        sess, env, war, conf, digest, invocation = self._decoy_box()
        names = []
        with unittest.mock.patch.dict(os.environ, env), unittest.mock.patch.object(sess, "decoy_invocation", invocation):
            for _ in range(2):
                self.assertEqual(sess.run_decoy("was01", "war_redeploy", "change"), 0)
                names += [p.name for p in (self.tmp / "releases").glob("petition-*.war")]
                self.assertEqual(sess.run_decoy("was01", "war_redeploy", "revert"), 0)
                self.assertEqual(list((self.tmp / "releases").glob("petition-*.war")), [])
        self.assertEqual(len(names), 2)
        self.assertNotEqual(names[0], names[1])
        self.assertEqual(war.read_bytes(), self.deployed)

    def test_an_executor_failure_has_its_own_code(self) -> None:
        """rv-t4u2 N5: the executor's own failure (here its check: the unit is not active) is 4, not the
        1 that means "not healthy, taken back"; no operator login happens."""
        sess, env, war, conf, digest, invocation = self._decoy_box()
        (self.tmp / "units" / "tomcat10.service-state").write_text("inactive\n")  # the executor's check refuses
        with unittest.mock.patch.dict(os.environ, env), unittest.mock.patch.object(sess, "decoy_invocation", invocation):
            self.assertEqual(sess.run_decoy("was01", "war_redeploy", "change"), 4)
        self.assertEqual([l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")], [])
        self.assertEqual(war.read_bytes(), self.deployed)

    def test_a_stuck_normal_time_session_ends_with_its_whole_group(self) -> None:
        """Review rv-t4o M2: the CLI starts ssh in its own session and ends the whole group at its limit (the runner
        allows that plus 60 seconds), so no ssh or child stays on the VM or holds the lock."""
        sess = load("operator_session")
        fake = self.tmp / "slow-ssh"
        pidfile = self.tmp / "slow-child.pid"
        fake.write_text(f"#!/bin/bash\nsleep 300 & echo $! > {shlex.quote(str(pidfile))}\nwait\n")
        fake.chmod(0o755)
        argv, _ = sess.check_session("web01")
        with unittest.mock.patch.object(sess, "SESSION_TIMEOUT_SECONDS", 1), \
                unittest.mock.patch.dict(os.environ, {"CIVIL_PETITION_SSH_CONTROL_DIR": str(self.tmp / "ctl")}):
            started = time.monotonic()
            rc = sess.run("web01", [str(fake)] + argv[1:], "x")
            self.assertEqual(rc, 124)
            self.assertLess(time.monotonic() - started, 10)
            child = int(pidfile.read_text())
            for _ in range(50):
                if not Path(f"/proc/{child}").exists():
                    break
                time.sleep(0.1)
            self.assertFalse(Path(f"/proc/{child}").exists(), "the session's child outlived the limit")
            # The lock is free again for the next session.
            import fcntl
            with open(sess.lock_path("web01"), "a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _hung_pid(self) -> int:
        for _ in range(200):
            path = self.tmp / "operator-hang.pid"
            if path.exists() and path.read_text().strip():
                return int(path.read_text())
            time.sleep(0.05)
        self.fail("the hung session did not start")

    def _gone(self, pid: int, wait: float = 10) -> bool:
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            try:
                state = Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0]
            except FileNotFoundError:
                return True
            if state == "Z":
                return True
            time.sleep(0.05)
        return False

    def test_ending_the_executors_group_ends_a_hung_operator_session(self) -> None:
        """rv-t4o2 N2: the runner ends the scenario script's process group; the operator session (timeout and ssh)
        is in that group (timeout --foreground), so it ends with it and lets go of the VM's lock."""
        head = vm_common.RUNNER_HEAD.decode()
        functions = head[head.index("ctl="):head.index("\n}\n", head.index("op_session()")) + 3]
        (self.tmp / "operator-hang").touch()
        script = self.tmp / "hang.sh"
        script.write_text("set -euo pipefail\nhost=192.168.127.21; node=web01\n" + functions + "printf 'true\\n' | op_session\n")
        proc = subprocess.Popen(["bash", str(script)], env=self.env, start_new_session=True,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: proc.poll() is None and os.killpg(proc.pid, signal.SIGKILL))
        ssh = self._hung_pid()
        os.killpg(proc.pid, signal.SIGTERM)  # what the runner does to the scenario script's group
        proc.wait(timeout=20)
        self.assertTrue(self._gone(ssh), "the operator session outlived the script's group")
        import fcntl
        with open(Path(self.env["CIVIL_PETITION_SSH_CONTROL_DIR"]) / "operator-web01.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_stopping_the_cli_ends_its_ssh_group(self) -> None:
        """rv-t4o2 N3: ssh runs in its own session, out of reach of the runner's group kill; a TERM to the CLI ends
        ssh's group first (inside the runner's 5 seconds before KILL), so nothing holds the runner's pipe."""
        (self.tmp / "operator-hang").touch()
        cli = subprocess.Popen([sys.executable, str(PROFILES / "operator_session.py"), "--node", "web01", "--check"],
                               env=self.env, start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(lambda: cli.poll() is None and os.killpg(cli.pid, signal.SIGKILL))
        ssh = self._hung_pid()
        started = time.monotonic()
        cli.terminate()
        out, err = cli.communicate(timeout=20)  # returns only when nothing holds the pipes any more
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(cli.returncode, -signal.SIGTERM)
        self.assertTrue(self._gone(ssh, 2), "ssh outlived the stopped CLI")
        # ssh never holds the caller's pipes: its stderr goes to a file of the CLI, whose last line the CLI reports.
        (self.tmp / "operator-hang").unlink()
        (self.tmp / "operator-down").touch()
        done = subprocess.run([sys.executable, str(PROFILES / "operator_session.py"), "--node", "web01", "--check"],
                              env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 255)
        self.assertEqual(done.stderr.strip().splitlines(),
                         ["operator session on web01 ended with 255: ssh: connect to host 192.168.127.21 port 22: Connection refused"])

    def test_the_operator_session_survives_a_program_that_reads_the_terminal(self) -> None:
        """Review rv-t4o H1 on a real pty (vm_sandbox PTY_REMOTE): the operator's sudo reads the terminal, as sudo
        with use_pty relays it. The lines go as the remote command, so every later line still runs and the exit
        code comes back; the old form (lines typed into the pty) loses them and never ends."""
        head = vm_common.RUNNER_HEAD.decode()
        functions = head[head.index("ctl="):head.index("\n}\n", head.index("op_session()")) + 3]
        functions = functions.replace("timeout --foreground -k 10 300", "timeout --foreground -k 2 30")
        marks = self.tmp / "marks"
        call = lambda body: subprocess.run(  # noqa: E731
            ["bash", "-c", "set -euo pipefail\nhost=192.168.127.21; node=web01\n" + functions + body],
            env={**self.env, "FAKE_PTY_LIMIT": "15"}, capture_output=True, text=True, timeout=60)
        lines = f"sudo true\necho second >> {marks}\nsudo true\necho third >> {marks}\n"
        done = call(f"printf %s {shlex.quote(lines)} | op_session")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(marks.read_text().split(), ["second", "third"])
        login = [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")][-1]
        self.assertIn("stdin=null lock=held", login)  # the executor's session holds the VM's lock while it runs
        self.assertEqual(len([l for l in vm_sandbox.logged(self.tmp, "sudo-syslog") if "TTY=pts/0" in l]), 2)
        # A failing line ends the session with its code; later lines do not run.
        marks.unlink()
        done = call(f"printf %s {shlex.quote(f'sudo true; (exit 7)' + chr(10) + f'echo after >> {marks}' + chr(10))} | op_session")
        self.assertEqual(done.returncode, 7, done.stdout + done.stderr)
        self.assertFalse(marks.exists())
        # The old form: the same lines typed into the pty to `bash -s` are eaten by the first sudo.
        old = functions.replace("ssh -tt -n -F", "ssh -tt -F").replace(
            '"${op_ssh[@]}" "sysop@$host" "bash -c $(op_quote "$text")"',
            'printf "%s\\n" "$text" | "${op_ssh[@]}" "sysop@$host" bash -s')
        self.assertNotEqual(old, functions)
        done = subprocess.run(["bash", "-c", "set -euo pipefail\nhost=192.168.127.21; node=web01\n" + old +
                               f"printf %s {shlex.quote(lines)} | op_session"],
                              env={**self.env, "FAKE_PTY_LIMIT": "5"}, capture_output=True, text=True, timeout=60)
        self.assertNotEqual(done.returncode, 0)
        self.assertFalse(marks.exists() and "third" in marks.read_text())

    def _flows(self, kind: str, lines: list[str]) -> dict[str, bool]:
        """Which monitoring flows pass a broad drop rule when the chain starts with ``lines``(real kernel)."""
        rules = {"server": [{"hook": "input", "dst": "192.168.124.11/32", "verdict": "drop"},
                            {"hook": "output", "src": "192.168.124.11/32", "verdict": "drop"}],
                 # A router rule takes forward or input only; its own reports leave by output, which no rule reaches.
                 "router": [{"hook": "input", "dst": "192.168.124.0/24", "verdict": "drop"}]}[kind]
        mgmt_if = "ens19" if kind == "server" else "ens22"
        tokens = vm_common.filter_rules(rules, kind, (mgmt_if,))
        with unittest.mock.patch.object(vm_common, "protected_accept_lines", lambda k, m, n=None: lines):
            text = vm_common.nft_table("probe-guard", kind, mgmt_if, tokens, "", vm_common.T_TESTBED)
        target = "192.168.124.11" if kind == "server" else "192.168.124.1"
        path = self.tmp / f"{kind}-{len(lines)}-{abs(hash(tuple(lines)))}.nft"
        path.write_text(text)
        script = (
            f"ip link add dummy0 type dummy; ip addr add {target}/24 dev dummy0; ip addr add 10.250.0.1/32 dev dummy0; ip link set dummy0 up; ip link set lo up\n"
            "nft add table inet obs\n"
            "nft add chain inet obs in '{ type filter hook input priority 100; policy accept; }'\n"
            "nft add chain inet obs out '{ type filter hook output priority 100; policy accept; }'\n"
            "nft add rule inet obs in ip saddr 10.250.0.1 icmp type echo-request counter\n"
            "nft add rule inet obs in ip saddr 10.250.0.1 udp dport 161 counter\n"
            f"nft add rule inet obs out ip saddr {target} ip daddr 10.250.0.1 udp dport 18090 counter\n"
            f"nft -f {shlex.quote(str(path))}\n"
            f"ping -n -q -c 1 -W 1 -I 10.250.0.1 {target} >/dev/null 2>&1 || true\n"
            f"python3 -c \"import socket; s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(('10.250.0.1', 0)); s.sendto(b'x', ('{target}', 161))\"\n"
            f"python3 -c \"import socket; s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(('{target}', 0)); s.sendto(b'x', ('10.250.0.1', 18090))\"\n"
            "nft list table inet obs\n")
        done = subprocess.run(["unshare", "-rn", "bash", "-c", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        counts = [int(n) for n in re.findall(r"counter packets (\d+)", done.stdout)]
        return {"119 ping in": counts[0] > 0, "119 snmp in": counts[1] > 0, "report out": counts[2] > 0}

    def test_each_tunnel_line_alone_keeps_its_monitoring_flow_through_a_broad_rule(self) -> None:
        """M2 (1): inbound 119 ICMP and SNMP need `ip saddr 10.250.0.0/30 accept`, outbound reports need
        `ip daddr 10.250.0.0/30 accept`. Removing either one alone breaks exactly its flows on a real kernel. The
        management and router-upstream lines cover flows a rule cannot name (the content guard admits business
        networks only); removing one of them alone is an equivalent mutation, shown here as no flow lost. The router's
        forward path of the servers' reports uses the same generated destination line as the server's output chain."""
        for kind in ("server", "router"):
            lines = vm_common.protected_accept_lines(kind, "ens19" if kind == "server" else "ens22", vm_common.MGMT_NET)
            self.assertEqual(self._flows(kind, lines), {"119 ping in": True, "119 snmp in": True, "report out": True})
            for line in lines:
                with self.subTest(kind=kind, removed=line):
                    flows = self._flows(kind, [l for l in lines if l != line])
                    if line == "ip saddr 10.250.0.0/30 accept":
                        self.assertEqual(flows, {"119 ping in": False, "119 snmp in": False, "report out": True})
                    elif line == "ip daddr 10.250.0.0/30 accept" and kind == "server":
                        self.assertEqual(flows, {"119 ping in": True, "119 snmp in": True, "report out": False})
                    else:
                        self.assertEqual(flows, {"119 ping in": True, "119 snmp in": True, "report out": True})

    def test_a_lost_management_read_right_after_the_change_undoes_it(self) -> None:
        """M2 (2): the check right after the change is two reads (66 probe and the VM over its management
        connection). The probe passes, the management read fails: the run fails and cleanup is called."""
        firewall = load("vmhost_firewall_executor")
        params = self.params("vmhost.firewall")
        front = self.tmp / "hv-front.sh"
        front.write_text("#!/bin/bash\nread -r req; echo \"$req\" >>\"$VM_SANDBOX/hv-log\"\n")
        front.chmod(0o755)
        env = {**self.env, "VM_SANDBOX_HV_FRONT": str(front)}
        shell = vm_sandbox.NetnsShell(self.tmp, env, "ip link add ens18 type dummy; ip addr add 192.168.124.11/24 dev ens18; ip link set ens18 up")
        try:
            vm_sandbox.master(self.tmp, "192.168.127.21")
            (self.tmp / "fail-state").touch()
            rc, _, err = vm_sandbox.runner_call(firewall, "vmhost.firewall", params, "run", env, shell=shell)
            self.assertEqual(rc, 1)
            self.assertIn("undoing it", err)
            self.assertEqual(vm_sandbox.logged(self.tmp, "hv-log"), ["probe 192.168.124.11"])
            self.assertNotIn("web-guard", shell.run("nft list tables\n")[1])
        finally:
            shell.close()

    def test_service_config_refuses_a_linked_file(self) -> None:
        """L1: a configuration file that is a symbolic link is refused (the copy would follow it elsewhere)."""
        svc = load("vm_service_executor")
        units = self.tmp / "units"
        units.mkdir(exist_ok=True)
        (units / "tomcat10.service-state").write_text("active\n")
        real = self.tmp / "real.xml"
        real.write_text("old\n")
        link = self.tmp / "server.xml"
        link.symlink_to(real)
        args = svc.check_parameters(self.params("vm.service", action="config", file="/etc/tomcat10/server.xml",
                                                match="old", replace="new"))
        args[2] = str(link)
        program = vm_common.node_program(svc.NODE_BODY)
        done = vm_sandbox.node_call(program, ["check", *args], self.env)
        self.assertEqual(done.returncode, 1)
        self.assertIn(b"no ", done.stderr)
        args[2] = str(real)
        self.assertEqual(vm_sandbox.node_call(program, ["check", *args], self.env).returncode, 0)


    # ------------------------------------------------- vmdb.workload slot-fill (F86-H)

    def slot_fill_env(self, **extra) -> dict:
        meminfo = self.tmp / "meminfo"
        meminfo.write_text("MemTotal:        8131800 kB\nMemAvailable:    5120000 kB\n")
        return {**self.env, "MEMINFO_FILE": str(meminfo), "SLOT_FILL_PROBE_SECONDS": "1", "SLOT_FILL_END_PAUSE": "0.1",
                "FAKE_IDX_STEP": "60", **extra}

    def test_slot_fill_parameters(self) -> None:
        """vmdb.workload mode slot-fill (F86-H): the contract's arguments, and every value outside the mode's bounds or
        names is refused; the plain mode keeps its parameters (no contract uses it)."""
        wl = self.module("vmdb.workload")
        contract = wl.CONTRACTS["F86-H"]
        self.assertEqual(wl.check_parameters(contract), [
            "legacy-import-match", "Legacy petition import duplicate check", "import-match",
            "SELECT count(*) FROM petition WHERE title LIKE '%' || md5(random()::text) || '%'", "200",
            "petition_receipt_no_key", "1500", "30", "2048", "1200"])
        self.assertIn("SELECT count(*) FROM petition WHERE title LIKE", wl.check_parameters(self.params("vmdb.workload"))[4])
        for change in ({"mode": "flood"}, {"workers": 10}, {"workers": 1000}, {"statement": "DELETE FROM petition"},
                       {"unit": "tb-import"}, {"app_name": "test-match"}, {"description": "Import for the testbed"},
                       {"min_reads_per_min": 10}, {"min_available_mib": 100}, {"runtime_seconds": 60},
                       {"host": "192.168.127.31", "node": "was01"}, {"sessions": 16}):
            with self.subTest(change=change):
                with self.assertRaises(ExecutorError):
                    wl.check_parameters(dict(contract, **change))
        without = dict(contract)
        del without["workers"]
        with self.assertRaises(ExecutorError):
            wl.check_parameters(without)
        # Nothing on the VM names the case (design principle 8).
        with unittest.mock.patch.dict(wl.CONTRACTS, {"T4-CASE": contract}):
            _, stdin = wl.build_invocation(vm_sandbox.plan("vmdb.workload", "T4-CASE", contract), "run")
        self.assertNotIn(b"T4-CASE", stdin)
        self.assertNotIn(b"F86-H", stdin)

    def test_slot_fill_job_takes_the_slots_and_is_taken_back(self) -> None:
        """vmdb.workload mode slot-fill (F86-H): preflight refuses a quiet portal (receipt lookups under the contract's
        rate), too little memory, workers fewer than the server's slots, a missing lookup index or a session already
        named like the job; run arms the guard and starts the named job, whose workers each read the statement with
        \\watch 1 and keep one connection; cleanup stops the unit and ends the job's sessions, retrying while every slot
        is still taken (psql refused), and the run recovers."""
        wl = self.module("vmdb.workload")
        params = json.loads(json.dumps(wl.CONTRACTS["F86-H"]))
        env = self.slot_fill_env()
        call = lambda action: vm_sandbox.runner_call(wl, "vmdb.workload", params, action, env)  # noqa: E731
        env["FAKE_IDX_STEP"] = "5"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("too quiet now", err)
        env["FAKE_IDX_STEP"] = "60"
        (self.tmp / "meminfo").write_text("MemAvailable:    1024000 kB\n")
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("MiB available (needs 2048 MiB", err)
        (self.tmp / "meminfo").write_text("MemAvailable:    5120000 kB\n")
        env["FAKE_MAX_CONNECTIONS"] = "300"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("200 workers would leave some of the 300 connection slots free", err)
        del env["FAKE_MAX_CONNECTIONS"]
        (self.tmp / "index-present").write_text("0\n")
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("no valid index petition_receipt_no_key", err)
        (self.tmp / "index-present").write_text("1\n")
        (self.tmp / "backends").write_text("3\n")
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("a session named import-match is already there", err)
        (self.tmp / "backends").write_text("0\n")
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertRegex(err, r"connection slots 200, client sessions 0, workers 200, 5000 MiB available, "
                              r"reads through petition_receipt_no_key \d+/min \(at least 1500/min\)")
        self.assertFalse([l for l in vm_sandbox.logged(self.tmp, "unit-log") if l.startswith("start ")])
        # Run needs the control connection.
        self.assertEqual(call("run")[0], 1)
        vm_sandbox.master(self.tmp, "192.168.127.41")
        rc, _, err = call("run")
        self.assertEqual(rc, 0, err)
        start = [l for l in vm_sandbox.logged(self.tmp, "unit-log") if l.startswith("start ")][-1]
        self.assertTrue(start.startswith("start legacy-import-match|Legacy petition import duplicate check|"
                                         "RuntimeMaxSec=1200|/usr/bin/env PGAPPNAME=import-match "), start)
        worker = "import-match|SELECT count(*) FROM petition WHERE title LIKE '%' || md5(random()::text) || '%' \\watch 1"
        # 200 fake psql start in the background; a loaded host (heavy.sh caps CPU at two cores) may need many seconds.
        for _ in range(600):
            if vm_sandbox.logged(self.tmp, "psql-log").count(worker) >= 200:
                break
            time.sleep(0.1)
        self.assertEqual(vm_sandbox.logged(self.tmp, "psql-log").count(worker), 200)
        self.assertEqual(call("recovery")[0], 1)
        self.assertEqual(call("run")[0], 1)  # idempotent: the job is there, a second run refuses
        # Every slot is still taken for a few tries after the unit stops: cleanup keeps trying to end the sessions.
        (self.tmp / "psql-refuse").write_text("3\n")
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual((self.tmp / "psql-refuse").read_text().strip(), "0")
        self.assertTrue(any("pg_terminate_backend" in l and "application_name = 'import-match'" in l
                            for l in vm_sandbox.logged(self.tmp, "psql-log")))
        self.assertIn("ctl stop legacy-import-match.service", vm_sandbox.logged(self.tmp, "unit-log"))
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)  # nothing left

    def test_slot_fill_is_taken_back_after_a_reboot_the_guard_and_leftovers(self) -> None:
        """vmdb.workload mode slot-fill (F86-H), the cases the plain run and cleanup do not show: (1) a reboot of db01 ends
        the unit and the sessions and wipes the guard's files: nothing is left, the run recovers and cleanup is a no-op;
        (2) sessions named like the job are left with no unit (the unit ended, its sessions did not yet): the change is
        still ours and cleanup ends them; (3) guard files left over from an earlier run with nothing changed do not stop
        preflight, and the next run arms anew; (4) cleanup never comes: the guard stops the unit and ends the sessions
        once psql gets a connection again."""
        wl = self.module("vmdb.workload")
        params = json.loads(json.dumps(wl.CONTRACTS["F86-H"]))
        env = self.slot_fill_env()
        call = lambda action: vm_sandbox.runner_call(wl, "vmdb.workload", params, action, env)  # noqa: E731
        state = Path(self.env["OPSJOB_STATE_ROOT"])
        job = "legacy-import-match"
        vm_sandbox.master(self.tmp, "192.168.127.41")
        # (1) A reboot: the unit and its sessions end, the guard's files go.
        self.assertEqual(call("run")[0], 0)
        vm_sandbox.reboot_units(self.tmp)
        (self.tmp / "backends").write_text("0\n")
        for name in (f"{job}.undo", f"{job}.unit"):
            (state / name).unlink(missing_ok=True)
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)
        # (2) The unit is gone but sessions named like the job are left: ours until cleanup ends them.
        (self.tmp / "backends").write_text("7\n")
        self.assertEqual(call("recovery")[0], 1)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(call("recovery")[0], 0)
        # (3) Guard files left over with nothing changed: preflight still measures and passes, the next run arms anew.
        (state / f"{job}.undo").write_text("#!/bin/bash\nexit 0\n")
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertEqual(call("run")[0], 0)
        undo = (state / f"{job}.undo").read_text()
        self.assertIn("pg_terminate_backend", undo)
        self.assertIn("stop legacy-import-match.service", undo)
        # (4) Self-recovery: cleanup never comes; the first connections are still refused, the guard keeps trying.
        (self.tmp / "psql-refuse").write_text("2\n")
        self.assertEqual(node_guard_fakes.fire(self.env, job, extra_env=env).returncode, 0)
        self.assertEqual((self.tmp / "backends").read_text().strip(), "0")
        self.assertEqual(call("recovery")[0], 0)

    # ---------------------------------------------------------------- F94-P (vm.service config on web01, F94-R's T copy)

    def test_f94p_contract_adds_a_breaker_condition_to_the_web01_balancer_and_puts_it_back(self) -> None:
        """F94-P (2026-12-22, Spreedly 2022-03-28 rebuilt on web01, F94-R's fault on the T portal): the contract itself,
        unpatched. vm.service action config on web01: the operator backs the site file up next to itself, writes an edited
        copy in which the /petition/ ProxyPass line to the balancer carries failonstatus=404 forcerecovery=Off in place
        of the balancer's timeout=30, copies it over the file and restarts apache2. Cleanup is the operator copying the
        backup back and restarting again. Then the four ways a held change can end: a normal cleanup, a reboot that wiped
        the guard's files (cleanup restores), the guard firing after the operator already put it back (nothing to do), a
        backup left over from an earlier run (preflight and run refuse, cleanup takes it back), and cleanup that never
        comes (the guard restores); root restores when the operator session cannot open."""
        svc = load("vm_service_executor")
        params = dict(svc.CONTRACTS["F94-P"])
        registry = json.loads((ROOT / "registry" / "profiles.json").read_text())["profiles"]["vm.service"]
        self.assertEqual(registry["scenario_parameters"]["F94-P"], params)
        self.assertIn("F94-P", registry["parameter_contract"]["allowed_scenarios"])
        conf_path = "/etc/apache2/sites-available/petition.conf"
        old = '\tProxyPass        "/petition/" "balancer://wascluster/petition/" timeout=30'
        new = old.replace(" timeout=30", " failonstatus=404 forcerecovery=Off")
        self.assertNotIn("timeout", new)
        self.assertEqual(svc.check_parameters(params), ["apache2", "config", conf_path, old, new, "-", "-"])
        # The same line and the same arguments as F94-R; only the VM differs.
        self.assertEqual({k: v for k, v in params.items() if k not in ("host", "node")},
                         {k: v for k, v in svc.CONTRACTS["F94-R"].items() if k not in ("host", "node")})
        # The line is the one render.py writes for the T web server (the balancer over was01 and was02, its wait for a
        # usable member, no failure statuses), and the decoys' proxy line is the same line.
        spec = importlib.util.spec_from_file_location("petition_render_f94p", vm_common.INVENTORY.parents[1] / "render.py")
        render = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = render  # render.py 의 dataclass 가 자기 모듈을 찾는다
        spec.loader.exec_module(render)
        inv = json.loads(vm_common.INVENTORY.read_text())
        web = next(h for h in inv["hosts"] if h["role"] == "web")
        self.assertEqual(web["name"], "web01")
        site = {f["dest"]: f["text"] for f in render.render_host(inv, web)["files"]}[conf_path]
        self.assertEqual(site.splitlines().count(old), 1)
        self.assertNotIn("failonstatus", site)
        self.assertNotIn("forcerecovery", site)
        self.assertIn('BalancerMember "http://192.168.125.11:8080" route=was01 connectiontimeout=3 retry=30', site)
        self.assertIn('BalancerMember "http://192.168.125.12:8080" route=was02 connectiontimeout=3 retry=30', site)
        self.assertEqual(load("operator_session").PROXY_LINE, old)
        units = self.tmp / "units"
        units.mkdir(exist_ok=True)
        (units / "apache2.service-state").write_text("active\n")
        conf = self.tmp / "etc" / "apache2" / "sites-available" / "petition.conf"
        conf.parent.mkdir(parents=True)
        original = site
        conf.write_text(original)
        changed = original.replace(old + "\n", new + "\n")
        self.assertNotEqual(changed, original)
        backup = Path(str(conf) + ".bak")
        vm_sandbox.master(self.tmp, "192.168.127.21")
        root = str(self.tmp)

        def call(action: str) -> tuple[int, str]:
            argv, stdin = svc.build_invocation(vm_sandbox.plan("vm.service", "F94-P", params), action)
            self.assertNotIn(b"F94-P", stdin)
            argv = [str(conf) if a == conf_path else a for a in argv]
            done = subprocess.run(argv, input=stdin, env=self.env, capture_output=True, timeout=120)
            return done.returncode, done.stderr.decode()

        def operator_lines(before: int) -> list[str]:
            return [l.replace(root, "{root}").split(" ; COMMAND=")[1] for l in vm_sandbox.logged(self.tmp, "sudo-syslog")[before:]
                    if l.startswith(f"sysop : TTY=pts/0 ; PWD={root}/home ")]

        def count() -> int:
            return len(vm_sandbox.logged(self.tmp, "sudo-syslog"))

        def back() -> None:
            self.assertEqual(conf.read_text(), original)
            self.assertFalse(backup.exists())

        # (1) A normal run and cleanup through the operator.
        self.assertEqual(call("preflight")[0], 0)
        n = count()
        rc, err = call("run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(conf.read_text(), changed)
        self.assertEqual(backup.read_text(), original)
        self.assertEqual(operator_lines(n), [
            "cp -p {root}/etc/apache2/sites-available/petition.conf {root}/etc/apache2/sites-available/petition.conf.bak",
            f"awk -v m={old} -v r={new} $0 == m {{ print r; next }} {{ print }} {{root}}/etc/apache2/sites-available/petition.conf",
            "cp {root}/home/petition.conf.new {root}/etc/apache2/sites-available/petition.conf",
            "systemctl restart apache2",
        ])
        login = [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")][-1]
        self.assertEqual(login.split(" opts=")[0], "login sysop@192.168.127.21 bind=192.168.122.21 tty=yes")
        # A second run while the change is held is refused (the backup is there, the line is gone).
        self.assertNotEqual(call("run")[0], 0)
        self.assertEqual(conf.read_text(), changed)
        n = count()
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(operator_lines(n), [
            "cp {root}/etc/apache2/sites-available/petition.conf.bak {root}/etc/apache2/sites-available/petition.conf",
            "systemctl restart apache2",
            "rm -f {root}/etc/apache2/sites-available/petition.conf.bak"])
        back()
        self.assertFalse((self.tmp / "home" / "petition.conf.new").exists())  # the operator's own rm, no sudo line
        self.assertEqual(call("recovery")[0], 0)
        # (2) A reboot during the run wipes the guard's files; the file and its backup stay, so recovery waits and
        # cleanup restores.
        self.assertEqual(call("run")[0], 0)
        for state_file in Path(self.env["OPSJOB_STATE_ROOT"]).glob("svc-apache2.*"):
            state_file.unlink()
        self.assertEqual(call("recovery")[0], 1)
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        back()
        self.assertEqual(call("recovery")[0], 0)
        # (3) The operator already put it back by hand when the guard fires: the guard does nothing.
        self.assertEqual(call("run")[0], 0)
        backup.replace(conf)
        before = count()
        self.assertEqual(self.fire("svc-apache2").returncode, 0)
        self.assertEqual(count(), before)
        back()
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)
        # (4) A backup left over from an earlier run with the file as installed: preflight and run refuse, cleanup takes
        # it back, and the next preflight passes.
        backup.write_text(original)
        self.assertNotEqual(call("preflight")[0], 0)
        self.assertNotEqual(call("run")[0], 0)
        self.assertEqual(conf.read_text(), original)
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        back()
        self.assertEqual(call("preflight")[0], 0)
        # Cleanup never comes: the guard's undo (root) copies the backup back and restarts apache2.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(self.fire("svc-apache2").returncode, 0)
        back()
        self.assertEqual(call("recovery")[0], 0)
        # The operator session cannot open at cleanup: root restores the file.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "operator-down").touch()
        rc, err = call("cleanup")
        (self.tmp / "operator-down").unlink()
        self.assertEqual(rc, 0, err)
        back()
        # The contract is exact: another status list, another VM or another action is refused.
        with self.assertRaises(ExecutorError):
            svc.validate("F94-P", dict(params, replace=new.replace("=404", "=503")), registry)
        with self.assertRaises(ExecutorError):
            svc.validate("F94-P", dict(params, host="192.168.133.11", node="websvr01"), registry)
        with self.assertRaises(ExecutorError):
            svc.validate("F94-P", dict(params, action="restart", file="-", match="-", replace="-"), registry)
        # The other web config contracts keep their arguments.
        self.assertEqual(svc.check_parameters(svc.CONTRACTS["F39-P"])[1], "config")
        self.assertEqual(svc.check_parameters(svc.CONTRACTS["F94-R"])[1], "config")


class SmsVmExecutorTests(unittest.TestCase):
    """The same VM executors on the S testbed's places (civil-petition-sms, docs/spec-testbed-sms-only.md 7-1, 3-6,
    11 ST4 «실행기 시험»): a normal cleanup, self-recovery when cleanup never comes or the connection is lost (the
    guard's undo fires on the VM), idempotence, refusal outside the allow list, and refusal of every S protected
    target by the content guard. The node programs are T's byte for byte; what S changes is the runner side (its
    executor key, its host keys, its management and business addresses) and the guard's protected values."""

    SAMPLES = NodeGuardTests.UNUSED_NODE_EXECUTORS_S
    S_INV = ROOT.parents[1] / "civil-petition" / "deploy" / "inventory" / "s.json"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.env = vm_sandbox.install(self.tmp)
        self.s = vm_common.s_testbed()

    def tearDown(self) -> None:
        CivilPetitionVmExecutorTests.tearDown(self)

    def module(self, profile_id: str):
        return load(VM_EXECUTORS[profile_id])

    def params(self, profile_id: str, **changes) -> dict:
        params = json.loads(json.dumps(self.SAMPLES[profile_id][1]))
        params.update(changes)
        return params

    def refused(self, profile_id: str, params: dict) -> None:
        module = self.module(profile_id)
        with self.assertRaises(ExecutorError):
            with unittest.mock.patch.dict(module.CONTRACTS, {"ST4-CASE": params}):
                module.build_invocation(vm_sandbox.plan(profile_id, "ST4-CASE", params), "run")

    def refused_because(self, profile_id: str, params: dict, reason: str) -> None:
        module = self.module(profile_id)
        with self.assertRaisesRegex(ExecutorError, reason):
            with unittest.mock.patch.dict(module.CONTRACTS, {"ST4-CASE": params}):
                module.build_invocation(vm_sandbox.plan(profile_id, "ST4-CASE", params), "run")

    def invocation(self, profile_id: str, params: dict, action: str = "run") -> tuple[list[str], bytes]:
        module = self.module(profile_id)
        with unittest.mock.patch.dict(module.CONTRACTS, {"ST4-CASE": params}):
            return module.build_invocation(vm_sandbox.plan(profile_id, "ST4-CASE", params), action)

    # ---------------------------------------------------------------- tables and places

    def test_s_tables_come_from_the_s_inventory(self) -> None:
        inv = json.loads(self.S_INV.read_text())
        self.assertEqual(inv["domain"], vm_common.S_DOMAIN)
        self.assertEqual(vm_common.s_inventory_path(), self.S_INV)
        hosts = {h["name"]: h for h in inv["hosts"]}
        s = self.s
        self.assertEqual(set(s.vms), set(hosts))
        for name, host in hosts.items():
            mgmt = next(n for n in host["nics"] if n["net"] == "mgmt")
            self.assertEqual((s.vms[name]["vmid"], s.vms[name]["mgmt"], s.vms[name]["role"]),
                             (host["vmid"], mgmt["addr"], host["role"]), name)
            self.assertIn(mgmt["ifname"], s.never_interfaces[name])
        self.assertEqual(s.servers, ("websvr01", "wassvr01", "wassvr02", "dbsvr01"))
        self.assertEqual(s.business, {"websvr01": "192.168.131.11", "wassvr01": "192.168.131.21",
                                      "wassvr02": "192.168.131.22", "dbsvr01": "192.168.131.31"})
        self.assertEqual(s.server_nics, {n: "ens18" for n in s.servers})
        # The protected lines' management NIC comes from the S inventory too (review rv-st4s L).
        self.assertEqual({s.mgmt_if}, {next(n["ifname"] for n in hosts[name]["nics"] if n["net"] == "mgmt")
                                       for name in s.servers})
        mixed = json.loads(json.dumps(inv))
        next(n for n in mixed["hosts"][0]["nics"] if n["net"] == "mgmt")["ifname"] = "ens20"
        with self.assertRaisesRegex(ExecutorError, "one management NIC name"):
            vm_common.derive_testbed(mixed, "x-")
        self.assertEqual(s.never_interfaces["loadgen"], ("ens18", "ens19"))
        self.assertEqual((s.mgmt_net, s.mgmt_host, s.operator_source), ("192.168.133.0/24", "192.168.133.1", "192.168.133.5"))
        self.assertEqual(s.operator_source, inv["networks"]["mgmt"]["operator_host_addr"])
        self.assertEqual(s.business_nets, ("192.168.131.0/24", "192.168.132.0/24"))
        # The servers' default route (3-6 rule 3) and the user network's 66 address.
        self.assertEqual(s.protected_addrs, ("192.168.131.1", "192.168.132.1"))
        self.assertEqual((s.executor_key, s.known_hosts, s.router), ("s5-executor", "known_hosts_civil-petition-sms", None))
        self.assertEqual(inv["accounts"]["executor"]["name"], vm_common.EXECUTOR_USER)
        self.assertEqual(inv["accounts"]["operator"]["name"], vm_common.OPERATOR_USER)
        self.assertEqual(inv["hypervisor"]["operator_addr"], vm_common.OPERATOR_BIND_ADDR)
        self.assertEqual((s.loadgen_script, s.entry_url),
                         ("/opt/loadgen/civil-petition-sms/script.js", "http://192.168.131.11/petition"))
        # The registry places are the inventory's, one per VM, under the S domain.
        doc = json.loads((ROOT / "registry" / "locations.json").read_text())
        s_locations = {lid: loc for lid, loc in doc["locations"].items() if loc.get("domain") == vm_common.S_DOMAIN}
        self.assertEqual(s_locations, {row["location"]: {"transport": "ssh", "host": row["mgmt"], "node": name,
                                                          "user": "opsjob", "domain": vm_common.S_DOMAIN, "resolved": True}
                                       for name, row in s.vms.items()})
        for name, row in s.vms.items():
            self.assertEqual(doc["catalog_aliases"][f"{vm_common.S_DOMAIN} {name}"], row["location"])
        # In the runner container the inventory is the deploy folder the runner mounts (contract ST4 2).
        with unittest.mock.patch.dict(os.environ, {"CIVIL_PETITION_DEPLOY_DIR": "/opt/lucida/civil-petition-deploy"}):
            self.assertEqual(vm_common.s_inventory_path(), Path("/opt/lucida/civil-petition-deploy/inventory/s.json"))

    def test_s_places_per_executor(self) -> None:
        registry = json.loads((ROOT / "registry" / "profiles.json").read_text())["profiles"]
        servers = [f"petition-sms-{n}" for n in self.s.servers]
        expected = {"vmhost.stress": servers, "vmhost.job": servers, "vmhost.firewall": servers, "vm.service": servers,
                    "vmdb.lock": ["petition-sms-dbsvr01"], "vmdb.workload": ["petition-sms-dbsvr01"],
                    "vmload.north_south": ["petition-sms-loadgen"], "router.qdisc": [], "router.config": [],
                    "router.resource": [], "vmlink.state": [], "vmlink.qdisc": []}
        for profile_id, places in expected.items():
            with self.subTest(profile=profile_id):
                self.assertEqual([l for l in registry[profile_id]["allowed_locations"] if l.startswith("petition-sms-")],
                                 places)
                # Without a contract every S scenario is refused too.
                if profile_id in self.SAMPLES:
                    with self.assertRaises(ExecutorError):
                        self.module(profile_id).validate("ANY", self.params(profile_id), registry[profile_id])
        # The trial tool finds an S contract's place in the registry the same way.
        trial = importlib.util.spec_from_file_location("st4_trial", ROOT / "vm-executor-trial.py")
        module = importlib.util.module_from_spec(trial)
        trial.loader.exec_module(module)
        plan = module.plan_for("vm.service", self.params("vm.service"), "10m")
        self.assertEqual(plan["profile_instances"][0]["location_id"], "petition-sms-wassvr01")

    # ---------------------------------------------------------------- allow list (S 3-6 rule 2)

    def test_s_allow_list_refusals(self) -> None:
        # A node of one testbed with an address of the other, or a role the executor does not take.
        self.refused("vmhost.stress", self.params("vmhost.stress", host="192.168.127.31"))
        self.refused("vmhost.stress", self.params("vmhost.stress", node="was01"))
        self.refused("vmhost.stress", self.params("vmhost.stress", host="192.168.133.10", node="loadgen"))
        self.refused("vmdb.lock", self.params("vmdb.lock", host="192.168.133.21", node="wassvr01"))
        self.refused("vmload.north_south", self.params("vmload.north_south", host="192.168.133.11", node="websvr01"))
        self.refused("vmload.north_south", self.params("vmload.north_south", host="192.168.133.11"))
        for name, row in self.s.vms.items():
            with self.subTest(router_on=name):
                self.refused("router.qdisc", dict(NodeGuardTests.USED_NODE_SAMPLES["router.qdisc"][1],
                                                  host=row["mgmt"], node=name, device="ens18"))
                self.refused("router.resource", dict(NodeGuardTests.UNUSED_NODE_EXECUTORS["router.resource"][1],
                                                     host=row["mgmt"], node=name))
        # S has no 66-side executor: its VMs' links are not in the helper's table.
        for vmid in (211, 212, 213, 214, 215):
            for profile_id in ("vmlink.state", "vmlink.qdisc"):
                with self.subTest(profile=profile_id, vmid=vmid):
                    self.refused(profile_id, dict({**NodeGuardTests.UNUSED_NODE_EXECUTORS,
                                                   **NodeGuardTests.USED_NODE_SAMPLES}[profile_id][1], vmid=vmid, net="net0"))
        # The management NIC (and every NIC of the load generator) is never one an injection names.
        for name in self.s.servers:
            with self.subTest(server=name):
                self.assertEqual(vm_common.interface_allowed(name, "ens18", self.s), "ens18")
                with self.assertRaises(ExecutorError):
                    vm_common.interface_allowed(name, "ens19", self.s)
        for ifname in ("ens18", "ens19"):
            with self.assertRaises(ExecutorError):
                vm_common.interface_allowed("loadgen", ifname, self.s)
        rule = {"hook": "output", "verdict": "drop", "dst": "192.168.131.21/32", "proto": "ens19"}
        self.refused("vmhost.firewall", self.params("vmhost.firewall", rules=[rule]))

    # ---------------------------------------------------------------- content guard (S 3-6 rule 3)

    def test_s_content_guard_refuses_every_protected_target(self) -> None:
        protected_nets = ["10.250.0.0/30", "10.250.0.1/32", "10.250.0.2/32", "192.168.133.0/24", "192.168.133.1/32",
                          "192.168.133.5/32", "192.168.131.1/32", "192.168.132.1/32", "0.0.0.0/0", "192.168.122.0/24",
                          "192.168.230.119/32", "192.168.0.0/16", "192.168.124.0/24", "192.168.127.0/24"]
        for hook in ("output", "input"):
            for side in ("src", "dst"):
                for net in protected_nets:
                    with self.subTest(hook=hook, side=side, net=net):
                        self.refused("vmhost.firewall", self.params("vmhost.firewall",
                                                                    rules=[{"hook": hook, "verdict": "drop", side: net}]))
        for port in vm_common.MONITOR_PORTS:
            for proto in ("tcp", "udp"):
                with self.subTest(port=port, proto=proto):
                    rule = {"hook": "output", "verdict": "drop", "proto": proto, "dst": "192.168.131.21/32", "dport": port}
                    self.refused("vmhost.firewall", self.params("vmhost.firewall", rules=[rule]))
        # Named in any field: refused by the protected-name check itself, not by a later field check (rv-st4s L).
        for value in ("10.250.0.1", "10.250.0.2", "ens19"):
            for key in ("proto", "hook", "verdict"):
                with self.subTest(named=value, field=key):
                    rule = {"hook": "output", "verdict": "drop", "dst": "192.168.131.21/32", key: value}
                    self.refused_because("vmhost.firewall", self.params("vmhost.firewall", rules=[rule]),
                                         f"rule {key} names a protected interface or address")
        for hook_name in ("forward", "prerouting", "ingress"):
            with self.subTest(hook=hook_name):
                rule = {"hook": hook_name, "verdict": "drop", "dst": "192.168.131.21/32"}
                self.refused("vmhost.firewall", self.params("vmhost.firewall", rules=[rule]))
        # A changed configuration line may not name the tunnel, the S management network or the report port.
        for text in ("Listen 10.250.0.1:80", "host=192.168.133.1", "port=18090"):
            with self.subTest(replace=text):
                self.refused("vm.service", self.params("vm.service", action="config", file="/etc/tomcat10/server.xml",
                                                       match="old", replace=text))
        # Business flows inside S pass: the user network to the web server, WAS to the database.
        firewall = self.module("vmhost.firewall")
        for rule in ({"hook": "input", "proto": "tcp", "src": "192.168.132.0/24", "dport": 80, "verdict": "drop"},
                     {"hook": "output", "proto": "tcp", "dst": "192.168.131.31/32", "dport": 5432, "verdict": "reject"}):
            with self.subTest(allowed=rule):
                text = firewall.check_parameters(self.params("vmhost.firewall", rules=[rule]))[1]
                self.assertIn("ip saddr 192.168.133.0/24 accept", text)
                self.assertNotIn("192.168.127.", text)

    def test_s_chains_start_with_the_s_protected_lines_and_a_broad_rule_cannot_catch_them(self) -> None:
        """Mutation, on a real kernel: with S's first lines the report to 10.250.0.1 and the management ssh reply
        leave through a broad drop of the server's own address; without them both are dropped."""
        firewall = self.module("vmhost.firewall")
        params = self.params("vmhost.firewall", rules=[{"hook": "output", "src": "192.168.131.11/32", "verdict": "drop"}])
        text = firewall.check_parameters(params)[1]
        lines = vm_common.protected_accept_lines("server", "ens19", "192.168.133.0/24")
        self.assertEqual([l.strip() for l in text.splitlines()[3:3 + len(lines)]], lines)
        with unittest.mock.patch.object(vm_common, "protected_accept_lines", lambda kind, mgmt_if, mgmt_net=None: []):
            mutated = vm_common.nft_table("web-guard", "server", "ens19", vm_common.filter_rules(
                params["rules"], "server", ("ens19",), self.s), "", self.s)
        setup = ("ip link add dummy0 type dummy; ip addr add 192.168.131.11/24 dev dummy0; ip addr add 192.168.133.11/24 dev dummy0;"
                 " ip link set dummy0 up; ip route add 10.250.0.0/30 dev dummy0\n")
        probe = ("nft add table inet obs; nft add chain inet obs out '{ type filter hook output priority 100; policy accept; }'\n"
                 "nft add rule inet obs out ip daddr 10.250.0.1 counter; nft add rule inet obs out ip daddr 192.168.133.1 counter\n"
                 "nft -f {file}\n"
                 "python3 -c \"import socket; s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(('192.168.131.11', 0)); s.sendto(b'r', ('10.250.0.1', 18090))\" || true\n"
                 "python3 -c \"import socket; s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(('192.168.131.11', 0)); s.sendto(b'm', ('192.168.133.1', 22))\" || true\n"
                 "nft list table inet obs\n")
        results = {}
        for name, body in (("guarded", text), ("mutated", mutated)):
            path = self.tmp / f"{name}.nft"
            path.write_text(body)
            done = subprocess.run(["unshare", "-rn", "bash", "-c", setup + probe.replace("{file}", str(path))],
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            results[name] = [int(n) for n in re.findall(r"counter packets (\d+)", done.stdout)]
        self.assertEqual(results["guarded"], [1, 1])
        self.assertEqual(results["mutated"], [0, 0])

    # ---------------------------------------------------------------- lifecycles on S places

    def test_s_firewall_probe_cleanup_idempotence_and_self_recovery(self) -> None:
        firewall = self.module("vmhost.firewall")
        params = self.params("vmhost.firewall")
        front = self.tmp / "hv-front.sh"
        front.write_text("#!/bin/bash\nread -r req; echo \"$req\" >>\"$VM_SANDBOX/hv-log\"; [[ -e \"$VM_SANDBOX/probe-ok\" ]]\n")
        front.chmod(0o755)
        env = {**self.env, "VM_SANDBOX_HV_FRONT": str(front)}
        shell = vm_sandbox.NetnsShell(self.tmp, env, "ip link add ens18 type dummy; ip addr add 192.168.131.11/24 dev ens18; ip link set ens18 up")
        try:
            # No master: refused before any call.
            rc, _, err = vm_sandbox.runner_call(firewall, "vmhost.firewall", params, "run", env, shell=shell)
            self.assertEqual(rc, 1)
            self.assertIn("control connection to 192.168.133.11 is down", err)
            self.assertNotIn("call ", "\n".join(vm_sandbox.logged(self.tmp, "ssh-log")))
            vm_sandbox.master(self.tmp, "192.168.133.11")
            # 66 cannot reach the S business address after the change: undone on the spot.
            rc, _, err = vm_sandbox.runner_call(firewall, "vmhost.firewall", params, "run", env, shell=shell)
            self.assertEqual(rc, 1)
            self.assertIn("undoing it", err)
            self.assertEqual(vm_sandbox.logged(self.tmp, "hv-log"), ["probe 192.168.131.11"])
            self.assertNotIn("web-guard", shell.run("nft list tables\n")[1])
            (self.tmp / "probe-ok").touch()
            rc, _, err = vm_sandbox.runner_call(firewall, "vmhost.firewall", params, "run", env, shell=shell)
            self.assertEqual(rc, 0, err)
            self.assertIn("ip saddr 192.168.133.0/24 accept", shell.run("nft list table inet web-guard\n")[1])
            calls = {l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("call ")}
            self.assertEqual(calls, {"call opsjob@192.168.133.11 sudo -n bash -s", "call hvjob@192.168.122.1 "})
            # Idempotent: a second run refuses while the table is in (the executor undoes nothing of ours), cleanup
            # twice is fine.
            rc, _, err = vm_sandbox.runner_call(firewall, "vmhost.firewall", params, "run", env, shell=shell)
            self.assertNotEqual(rc, 0)
            self.assertIn("web-guard", shell.run("nft list tables\n")[1])
            for _ in range(2):
                self.assertEqual(vm_sandbox.runner_call(firewall, "vmhost.firewall", params, "cleanup", env, shell=shell)[0], 0)
            self.assertNotIn("web-guard", shell.run("nft list tables\n")[1])
            self.assertEqual(vm_sandbox.runner_call(firewall, "vmhost.firewall", params, "recovery", env, shell=shell)[0], 0)
            # The connection is lost after a run: cleanup cannot reach, the guard's undo on the VM takes it back.
            self.assertEqual(vm_sandbox.runner_call(firewall, "vmhost.firewall", params, "run", env, shell=shell)[0], 0)
            (self.tmp / "down-192.168.133.11").touch()
            self.assertNotEqual(vm_sandbox.runner_call(firewall, "vmhost.firewall", params, "cleanup", env, shell=shell)[0], 0)
            undo = Path(self.env["OPSJOB_STATE_ROOT"]) / "cfg-web-guard.undo"
            rc, _, err = shell.run(f"bash {shlex.quote(str(undo))}\n")
            self.assertEqual(rc, 0, err)
            self.assertNotIn("web-guard", shell.run("nft list tables\n")[1])
            (self.tmp / "down-192.168.133.11").unlink()
            self.assertEqual(vm_sandbox.runner_call(firewall, "vmhost.firewall", params, "recovery", env, shell=shell)[0], 0)
        finally:
            shell.close()
        # The runner side is S's: its executor key and host keys; 66 is the one helper connection.
        _, stdin = self.invocation("vmhost.firewall", params)
        self.assertIn(b'ssh_vm=(ssh -F none -i "$keys/s5-executor" -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=yes\n'
                      b'  -o "UserKnownHostsFile=$keys/known_hosts_civil-petition-sms"', stdin)
        # 66's host key lives with T's (runbook 15-1 step 5): the helper connection is the same for both testbeds.
        self.assertIn(b'ssh_hv=(ssh -F none -i "$keys/t4-hv" -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=yes\n'
                      b'  -o "UserKnownHostsFile=$keys/known_hosts_civil-petition"', stdin)
        self.assertNotIn(b"t4-executor", stdin)

    def test_s_stress_job_database_and_load_runs_clean_up_and_recover(self) -> None:
        for profile_id in ("vmhost.stress", "vmhost.job", "vmdb.lock", "vmdb.workload", "vmload.north_south"):
            with self.subTest(profile=profile_id):
                params = self.params(profile_id)
                t_params = dict({**NodeGuardTests.UNUSED_NODE_EXECUTORS, **NodeGuardTests.USED_NODE_SAMPLES}[profile_id][1])
                _, s_stdin = self.invocation(profile_id, params)
                module = self.module(profile_id)
                with unittest.mock.patch.dict(module.CONTRACTS, {"T4-CASE": t_params}):
                    _, t_stdin = module.build_invocation(vm_sandbox.plan(profile_id, "T4-CASE", t_params), "run")
                s_head, s_rest = s_stdin.split(b"<<'VM_NODE_PROGRAM'\n", 1)
                _, t_rest = t_stdin.split(b"<<'VM_NODE_PROGRAM'\n", 1)
                s_node, t_node = s_rest.split(b"\nVM_NODE_PROGRAM\n")[0], t_rest.split(b"\nVM_NODE_PROGRAM\n")[0]
                if profile_id == "vmload.north_south":
                    # The companion load runs S's own script against S's web server.
                    self.assertIn(b"/opt/loadgen/civil-petition-sms/script.js", s_node)
                    self.assertIn(b"ENTRY_URL=http://192.168.131.11/petition", s_node)
                    self.assertNotIn(b"192.168.124.", s_node)
                else:
                    self.assertEqual(s_node, t_node)  # the same node program, byte for byte
                self.assertIn(b'-i "$keys/s5-executor"', s_head)
                self.assertNotIn(b"t4-executor", s_head)
        # One server job end to end on an S place: refused without the master, run, idempotence, cleanup twice,
        # recovery, and the guard's undo when the connection is lost and cleanup never comes.
        stress = self.module("vmhost.stress")
        params = self.params("vmhost.stress", runtime_seconds=60)
        rc, _, err = vm_sandbox.runner_call(stress, "vmhost.stress", params, "run", self.env)
        self.assertEqual(rc, 1)
        self.assertIn("control connection to 192.168.133.21 is down", err)
        vm_sandbox.master(self.tmp, "192.168.133.21")
        program = vm_common.node_program(stress.NODE_BODY)
        args = stress.check_parameters(params)
        rc, _, err = vm_sandbox.runner_call(stress, "vmhost.stress", params, "run", self.env)
        self.assertEqual(rc, 0, err)
        self.assertEqual(vm_sandbox.node_call(program, ["state", *args], self.env).stdout.decode().strip(), "ours")
        self.assertEqual(vm_sandbox.runner_call(stress, "vmhost.stress", params, "run", self.env)[0], 1)
        for _ in range(2):
            rc, _, err = vm_sandbox.runner_call(stress, "vmhost.stress", params, "cleanup", self.env)
            self.assertEqual(rc, 0, err)
        self.assertEqual(vm_sandbox.runner_call(stress, "vmhost.stress", params, "recovery", self.env)[0], 0)
        self.assertEqual(vm_sandbox.runner_call(stress, "vmhost.stress", params, "run", self.env)[0], 0)
        (self.tmp / "down-192.168.133.21").touch()
        self.assertNotEqual(vm_sandbox.runner_call(stress, "vmhost.stress", params, "cleanup", self.env)[0], 0)
        fired = node_guard_fakes.fire(self.env, "burnin", extra_env=self.env)
        self.assertEqual(fired.returncode, 0, fired.stderr)
        self.assertEqual(vm_sandbox.node_call(program, ["state", *args], self.env).stdout.decode().strip(), "default")
        (self.tmp / "down-192.168.133.21").unlink()
        self.assertEqual(vm_sandbox.runner_call(stress, "vmhost.stress", params, "recovery", self.env)[0], 0)
        calls = {l.split(" ", 2)[1] for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("call ")}
        self.assertEqual(calls, {"opsjob@192.168.133.21"})

    def test_s_service_change_goes_the_operator_way_from_the_same_terminal(self) -> None:
        svc = self.module("vm.service")
        units = self.tmp / "units"
        units.mkdir(exist_ok=True)
        (units / "tomcat10.service-state").write_text("active\n")
        params = self.params("vm.service")
        vm_sandbox.master(self.tmp, "192.168.133.21")
        rc, _, err = vm_sandbox.runner_call(svc, "vm.service", params, "run", self.env)
        self.assertEqual(rc, 0, err)
        self.assertEqual((units / "tomcat10.service-state").read_text().strip(), "inactive")
        self.assertIn("sysop : TTY=pts/0", vm_sandbox.logged(self.tmp, "sudo-syslog")[-1])
        self.assertIn("COMMAND=systemctl stop tomcat10", vm_sandbox.logged(self.tmp, "sudo-syslog")[-1])
        login = [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")][0]
        # The S VM sees the operator's login from the same terminal address and key as T (runbook 15-4), checked
        # against S's host keys.
        self.assertTrue(login.startswith("login sysop@192.168.133.21 bind=192.168.122.21 tty=yes "), login)
        self.assertIn("UserKnownHostsFile=", login)
        self.assertIn("known_hosts_civil-petition-sms", login)
        self.assertIn(" stdin=null", login)
        self.assertEqual(vm_sandbox.runner_call(svc, "vm.service", params, "run", self.env)[0], 1)  # idempotent
        for _ in range(2):
            self.assertEqual(vm_sandbox.runner_call(svc, "vm.service", params, "cleanup", self.env)[0], 0)
        self.assertEqual((units / "tomcat10.service-state").read_text().strip(), "active")
        self.assertEqual(vm_sandbox.runner_call(svc, "vm.service", params, "recovery", self.env)[0], 0)
        # Self-recovery: stopped, the connection lost, the guard (root) starts it again.
        self.assertEqual(vm_sandbox.runner_call(svc, "vm.service", params, "run", self.env)[0], 0)
        self.assertEqual(node_guard_fakes.fire(self.env, "svc-tomcat10", extra_env=self.env).returncode, 0)
        self.assertEqual((units / "tomcat10.service-state").read_text().strip(), "active")
        _, stdin = self.invocation("vm.service", params)
        self.assertIn(b'op_ssh=(ssh -tt -n -F none -i "$keys/t4-operator"', stdin)
        self.assertIn(b'-o "UserKnownHostsFile=$keys/known_hosts_civil-petition-sms" -o ConnectTimeout=10 -o ServerAliveInterval=15', stdin)

    def test_f84r_contract_rolls_the_db_address_out_to_both_was_and_back(self) -> None:
        """F84-R (2026-11-30, E2B 2026-06-25 rebuilt on the S portal): the contract itself, unpatched. vm.service action
        rollout goes to wassvr01, then wassvr02: on each the operator backs the data source file up next to itself,
        puts the outdated database port and lazy pool start back in place with one sed of two expressions (no edited
        copy anywhere: the file holds the database password), restarts tomcat10 and reads its status. Cleanup puts both back in the same order. A run that cannot
        go on undoes the servers it went to, a refused start undoes nothing it did not do, and the guard on each server
        puts that server back when cleanup never comes."""
        svc = self.module("vm.service")
        params = dict(svc.CONTRACTS["F84-R"])
        registry = json.loads((ROOT / "registry" / "profiles.json").read_text())["profiles"]["vm.service"]
        self.assertEqual(registry["scenario_parameters"]["F84-R"], params)
        self.assertIn("F84-R", registry["parameter_contract"]["allowed_scenarios"])
        conf_path = "/etc/tomcat10/Catalina/localhost/petition.xml"
        self.assertEqual(svc.check_parameters(params), ["tomcat10", "rollout", conf_path,
                                                        '192.168.131.31:5432/petition;initialSize="5" minIdle="5"',
                                                        '192.168.131.31:5433/petition;initialSize="0" minIdle="0"',
                                                        "-", "-"])
        self.assertEqual(svc.rollout_targets(params), [("192.168.133.21", "wassvr01"), ("192.168.133.22", "wassvr02")])
        # The file as render.py writes it (the 3 second wait included); the password stays a placeholder here.
        original = ('<Context>\n  <Resource name="jdbc/petitionDS"\n'
                    '            url="jdbc:postgresql://192.168.131.31:5432/petition?connectTimeout=3&amp;loginTimeout=3"\n'
                    '            username="petition_app" password="placeholder"\n'
                    '            initialSize="5" minIdle="5" maxIdle="20" maxActive="40" maxWait="3000"\n'
                    '            jmxEnabled="false" />\n</Context>\n')
        hosts = {"192.168.133.21": "wassvr01", "192.168.133.22": "wassvr02"}
        vms: dict[str, dict[str, str]] = {}
        for host in hosts:
            box = self.tmp / f"vm-{host}"
            env = {"FAKE_UNITS_DIR": str(box / "units"), "VM_FILE_ROOT": str(box),
                   "FAKE_SYSTEMD": str(box / "systemd"), "OPSJOB_STATE_ROOT": str(box / "state"),
                   "OPSJOB_LOCK_DIR": str(box / "locks"), "OPSJOB_TMPFILES_DIR": str(box / "tmpfiles.d")}
            (box / "units").mkdir(parents=True)
            (box / "units" / "tomcat10.service-state").write_text("active\n")
            (box / "systemd").mkdir()
            (box / "systemd" / "log").touch()
            conf = box / conf_path.lstrip("/")
            conf.parent.mkdir(parents=True)
            conf.write_text(original)
            conf.chmod(0o640)
            (self.tmp / f"env-{host}").write_text("".join(f"{k}={shlex.quote(v)}\n" for k, v in env.items()))
            vm_sandbox.master(self.tmp, host)
            vms[host] = {**env, "conf": str(conf)}
        env = {**self.env, "VM_ROLLOUT_PAUSE": "0", "VM_RESTORE_PAUSE": "0"}
        root = str(self.tmp)

        def call(action: str) -> tuple[int, str]:
            argv, stdin = svc.build_invocation(vm_sandbox.plan("vm.service", "F84-R", params), action)
            done = subprocess.run(argv, input=stdin, env=env, capture_output=True, timeout=120)
            return done.returncode, done.stderr.decode()

        def text(host: str) -> str:
            return Path(vms[host]["conf"]).read_text()

        def operator_lines(before: int) -> list[str]:
            return [l.replace(root, "{root}").split(" ; COMMAND=")[1] for l in vm_sandbox.logged(self.tmp, "sudo-syslog")[before:]
                    if l.startswith(f"sysop : TTY=pts/0 ; PWD={root}/home ")]

        def count() -> int:
            return len(vm_sandbox.logged(self.tmp, "sudo-syslog"))

        def fire(host: str) -> subprocess.CompletedProcess:
            box_env = {k: v for k, v in vms[host].items() if k != "conf"}
            return node_guard_fakes.fire({**self.env, **box_env}, "svc-tomcat10", extra_env={**self.env, **box_env})

        self.assertEqual(call("preflight")[0], 0)
        n = count()
        rc, err = call("run")
        self.assertEqual(rc, 0, err)
        changed = original.replace(":5432/petition", ":5433/petition").replace('initialSize="5" minIdle="5"',
                                                                               'initialSize="0" minIdle="0"')
        self.assertNotEqual(changed.count(":5433/"), 0)
        self.assertIn('password="placeholder"', changed)
        for host, name in hosts.items():
            conf = "{root}/vm-" + host + conf_path
            self.assertEqual(text(host), changed, name)
            self.assertEqual(Path(vms[host]["conf"] + ".bak").read_text(), original, name)
            self.assertEqual(oct(Path(vms[host]["conf"] + ".bak").stat().st_mode & 0o777), "0o640", name)
        expected = []
        for host in hosts:
            conf = "{root}/vm-" + host + conf_path
            expected += [f"cp -p {conf} {conf}.bak",
                         f"sed -i -e s|192.168.131.31:5432/petition|192.168.131.31:5433/petition| "
                         f'-e s|initialSize="5" minIdle="5"|initialSize="0" minIdle="0"| {conf}',
                         "systemctl restart tomcat10", "systemctl status tomcat10 --no-pager"]
        self.assertEqual(operator_lines(n), expected)
        logins = [l.split(" opts=")[0] for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]
        self.assertEqual(logins, [f"login sysop@{h} bind=192.168.122.21 tty=yes" for h in hosts])
        # No edited copy of the file (it holds the password) is left in the operator's home or anywhere else.
        self.assertEqual(sorted(p.name for p in (self.tmp / "home").iterdir()), [])
        # A second run while the change is held is refused and leaves both servers changed (nothing undone).
        self.assertNotEqual(call("run")[0], 0)
        for host in hosts:
            self.assertEqual(text(host), changed)
        n = count()
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        expected = []
        for host in hosts:
            conf = "{root}/vm-" + host + conf_path
            expected += [f"cp {conf}.bak {conf}", "systemctl restart tomcat10", f"rm -f {conf}.bak"]
        self.assertEqual(operator_lines(n), expected)
        self.assertEqual(count(), n + 6)  # nothing left for root
        for host in hosts:
            self.assertEqual(text(host), original)
            self.assertFalse(Path(vms[host]["conf"] + ".bak").exists())
        self.assertEqual(call("recovery")[0], 0)
        # The operator cannot log in to wassvr02: the run stops there and root puts wassvr01 back as well.
        (self.tmp / "operator-down-192.168.133.22").touch()
        self.assertNotEqual(call("run")[0], 0)
        (self.tmp / "operator-down-192.168.133.22").unlink()
        for host in hosts:
            self.assertEqual(text(host), original)
            self.assertFalse(Path(vms[host]["conf"] + ".bak").exists())
        self.assertEqual(call("recovery")[0], 0)
        # wassvr02's unit is down before the run: its check refuses, root puts wassvr01 back, wassvr02 is not touched.
        (Path(vms["192.168.133.22"]["FAKE_UNITS_DIR"]) / "tomcat10.service-state").write_text("inactive\n")
        self.assertNotEqual(call("preflight")[0], 0)
        self.assertNotEqual(call("run")[0], 0)
        self.assertEqual(text("192.168.133.21"), original)
        self.assertEqual(text("192.168.133.22"), original)
        (Path(vms["192.168.133.22"]["FAKE_UNITS_DIR"]) / "tomcat10.service-state").write_text("active\n")
        # The operator session cannot open at cleanup: root restores both servers.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "operator-down").touch()
        rc, err = call("cleanup")
        (self.tmp / "operator-down").unlink()
        self.assertEqual(rc, 0, err)
        for host in hosts:
            self.assertEqual(text(host), original)
        self.assertEqual(call("recovery")[0], 0)
        # Cleanup never comes: the guard on each server puts that server back.
        self.assertEqual(call("run")[0], 0)
        for host in hosts:
            self.assertEqual(fire(host).returncode, 0, host)
            self.assertEqual(text(host), original, host)
            self.assertFalse(Path(vms[host]["conf"] + ".bak").exists(), host)
        self.assertEqual(call("recovery")[0], 0)
        # The contract is exact and the pieces are plain text: anything else is refused.
        with self.assertRaises(ExecutorError):
            svc.validate("F84-R", dict(params, replace='192.168.131.31:5434/petition;initialSize="0" minIdle="0"'), registry)
        self.refused_because("vm.service", dict(params, match="5432/petition;password='x'"), "plain text")
        self.refused_because("vm.service", dict(params, replace="192.168.131.31:5433/petition"), "same number")
        # A piece that is not on exactly one line of the file is refused on the server before anything changes.
        args = svc.check_parameters(dict(params, match='192.168.131.31:5432/petition;maxIdle="99"',
                                         replace='192.168.131.31:5433/petition;maxIdle="1"'))
        args[2] = vms["192.168.133.21"]["conf"]
        program = vm_common.node_program(svc.NODE_BODY)
        box_env = {k: v for k, v in vms["192.168.133.21"].items() if k not in ("conf", "VM_FILE_ROOT")}
        self.assertEqual(vm_sandbox.node_call(program, ["check", *args], {**self.env, **box_env}).returncode, 1)
        self.refused_because("vm.service", dict(params, replace='192.168.133.31:5432/petition;initialSize="0" minIdle="0"'),
                             "monitoring or management")
        self.refused_because("vm.service", dict(params, file="/etc/rsyslog.d/00-opsjobs.conf"), "allow-listed")
        self.refused_because("vm.service", dict(params, host="192.168.133.11", node="websvr01", unit="apache2",
                                                 file="/etc/apache2/sites-available/petition.conf"), "two or more VMs")
        self.refused_because("vm.service", dict(params, release="/tmp/x.war"), "names no release")

    def test_f55p_contract_adds_the_request_limit_filter_to_both_was_and_takes_it_back(self) -> None:
        """F55-P (2026-12-09, PostHog 2025-10-24 rebuilt on the portal's WAS): the contract itself, unpatched. vm.service
        action rollout-add goes to was01, then was02: on each the operator backs Tomcat's global web.xml up next to itself,
        puts the request limit filter block in front of the closing </web-app> line with one sed, restarts tomcat10 and
        reads its status. Cleanup puts both back in the same order. Then the four ways a held change can end: a reboot
        that wiped the guard's files (the file and its backup stay, cleanup restores), the guard firing after the
        operator already put it back (nothing to do), a backup left over from an earlier run (preflight refuses, cleanup
        takes it back, the next preflight passes) and cleanup that never comes (the guard on each server restores)."""
        svc = self.module("vm.service")
        params = dict(svc.CONTRACTS["F55-P"])
        registry = json.loads((ROOT / "registry" / "profiles.json").read_text())["profiles"]["vm.service"]
        self.assertEqual(registry["scenario_parameters"]["F55-P"], params)
        self.assertIn("F55-P", registry["parameter_contract"]["allowed_scenarios"])
        conf_path = "/etc/tomcat10/web.xml"
        block = params["replace"]
        self.assertEqual(svc.check_parameters(params), ["tomcat10", "rollout-add", conf_path, "</web-app>", block, "-", "-"])
        self.assertEqual(svc.rollout_targets(params), [("192.168.127.31", "was01"), ("192.168.127.32", "was02")])
        self.assertIn("org.apache.catalina.filters.RateLimitFilter", block)
        self.assertIn("<param-value>503</param-value>", block)
        # The end of the file as the tomcat10 package ships it (one closing line, read on was01 2026-12-09).
        original = ('<?xml version="1.0" encoding="UTF-8"?>\n<web-app xmlns="https://jakarta.ee/xml/ns/jakartaee"\n'
                    '  version="6.0">\n    <welcome-file-list>\n        <welcome-file>index.jsp</welcome-file>\n'
                    '    </welcome-file-list>\n\n</web-app>\n')
        changed = original.replace("\n</web-app>\n", "\n" + block + "</web-app>\n")
        hosts = {"192.168.127.31": "was01", "192.168.127.32": "was02"}
        vms: dict[str, dict[str, str]] = {}
        for host in hosts:
            box = self.tmp / f"vm-{host}"
            env = {"FAKE_UNITS_DIR": str(box / "units"), "VM_FILE_ROOT": str(box),
                   "FAKE_SYSTEMD": str(box / "systemd"), "OPSJOB_STATE_ROOT": str(box / "state"),
                   "OPSJOB_LOCK_DIR": str(box / "locks"), "OPSJOB_TMPFILES_DIR": str(box / "tmpfiles.d")}
            (box / "units").mkdir(parents=True)
            (box / "units" / "tomcat10.service-state").write_text("active\n")
            (box / "systemd").mkdir()
            (box / "systemd" / "log").touch()
            conf = box / conf_path.lstrip("/")
            conf.parent.mkdir(parents=True)
            conf.write_text(original)
            conf.chmod(0o640)
            (self.tmp / f"env-{host}").write_text("".join(f"{k}={shlex.quote(v)}\n" for k, v in env.items()))
            vm_sandbox.master(self.tmp, host)
            vms[host] = {**env, "conf": str(conf)}
        env = {**self.env, "VM_ROLLOUT_PAUSE": "0", "VM_RESTORE_PAUSE": "0"}
        root = str(self.tmp)

        def call(action: str) -> tuple[int, str]:
            argv, stdin = svc.build_invocation(vm_sandbox.plan("vm.service", "F55-P", params), action)
            done = subprocess.run(argv, input=stdin, env=env, capture_output=True, timeout=120)
            return done.returncode, done.stderr.decode()

        def text(host: str) -> str:
            return Path(vms[host]["conf"]).read_text()

        def backup(host: str) -> Path:
            return Path(vms[host]["conf"] + ".bak")

        def operator_lines(before: int) -> list[str]:
            return [l.replace(root, "{root}").split(" ; COMMAND=")[1] for l in vm_sandbox.logged(self.tmp, "sudo-syslog")[before:]
                    if l.startswith(f"sysop : TTY=pts/0 ; PWD={root}/home ")]

        def count() -> int:
            return len(vm_sandbox.logged(self.tmp, "sudo-syslog"))

        def fire(host: str) -> subprocess.CompletedProcess:
            box_env = {k: v for k, v in vms[host].items() if k != "conf"}
            return node_guard_fakes.fire({**self.env, **box_env}, "svc-tomcat10", extra_env={**self.env, **box_env})

        def all_back() -> None:
            for host, name in hosts.items():
                self.assertEqual(text(host), original, name)
                self.assertFalse(backup(host).exists(), name)

        self.assertEqual(call("preflight")[0], 0)
        n = count()
        rc, err = call("run")
        self.assertEqual(rc, 0, err)
        for host, name in hosts.items():
            self.assertEqual(text(host), changed, name)
            self.assertEqual(text(host).count("</web-app>"), 1, name)
            self.assertEqual(backup(host).read_text(), original, name)
            self.assertEqual(oct(backup(host).stat().st_mode & 0o777), "0o640", name)
        expected = []
        for host in hosts:
            conf = "{root}/vm-" + host + conf_path
            expected += [f"cp -p {conf} {conf}.bak", f"sed -i -e s|^</web-app>$|{block}</web-app>| {conf}",
                         "systemctl restart tomcat10", "systemctl status tomcat10 --no-pager"]
        self.assertEqual(operator_lines(n), expected)
        logins = [l.split(" opts=")[0] for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]
        self.assertEqual(logins, [f"login sysop@{h} bind=192.168.122.21 tty=yes" for h in hosts])
        self.assertEqual(sorted(p.name for p in (self.tmp / "home").iterdir()), [])
        # A second run while the change is held is refused and leaves both servers changed.
        self.assertNotEqual(call("run")[0], 0)
        for host in hosts:
            self.assertEqual(text(host), changed)
        n = count()
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        expected = []
        for host in hosts:
            conf = "{root}/vm-" + host + conf_path
            expected += [f"cp {conf}.bak {conf}", "systemctl restart tomcat10", f"rm -f {conf}.bak"]
        self.assertEqual(operator_lines(n), expected)
        self.assertEqual(count(), n + 6)  # nothing left for root
        all_back()
        self.assertEqual(call("recovery")[0], 0)
        # The operator cannot log in to was02: the run stops there and root puts was01 back as well.
        (self.tmp / "operator-down-192.168.127.32").touch()
        self.assertNotEqual(call("run")[0], 0)
        (self.tmp / "operator-down-192.168.127.32").unlink()
        all_back()
        self.assertEqual(call("recovery")[0], 0)
        # (1) A reboot during the run wipes the guard's files on both servers; the file and its backup stay, so
        # recovery waits and cleanup restores both.
        self.assertEqual(call("run")[0], 0)
        for host in hosts:
            for state_file in Path(vms[host]["OPSJOB_STATE_ROOT"]).glob("svc-tomcat10.*"):
                state_file.unlink()
        self.assertEqual(call("recovery")[0], 1)
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        all_back()
        self.assertEqual(call("recovery")[0], 0)
        # (2) The operator already put it back by hand when the guard fires: the guard does nothing.
        self.assertEqual(call("run")[0], 0)
        for host in hosts:
            backup(host).replace(vms[host]["conf"])
        before = count()
        for host in hosts:
            self.assertEqual(fire(host).returncode, 0, host)
        self.assertEqual(count(), before)
        all_back()
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)
        # (3) A backup left over from an earlier run with the file as installed: preflight and run refuse, cleanup takes
        # it back, and the next preflight passes.
        backup("192.168.127.32").write_text(original)
        self.assertNotEqual(call("preflight")[0], 0)
        self.assertNotEqual(call("run")[0], 0)
        self.assertEqual(text("192.168.127.31"), original)
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        all_back()
        self.assertEqual(call("preflight")[0], 0)
        # (4) Cleanup never comes: the guard on each server puts that server back.
        self.assertEqual(call("run")[0], 0)
        for host in hosts:
            self.assertEqual(fire(host).returncode, 0, host)
        all_back()
        self.assertEqual(call("recovery")[0], 0)
        # The operator session cannot open at cleanup: root restores both servers.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "operator-down").touch()
        rc, err = call("cleanup")
        (self.tmp / "operator-down").unlink()
        self.assertEqual(rc, 0, err)
        all_back()
        # On the server: the closing line twice, or the block already there, is refused before anything changes.
        args = svc.check_parameters(params)
        args[2] = vms["192.168.127.31"]["conf"]
        program = vm_common.node_program(svc.NODE_BODY + svc.ADD_BODY)
        box_env = {k: v for k, v in vms["192.168.127.31"].items() if k not in ("conf", "VM_FILE_ROOT")}
        self.assertEqual(vm_sandbox.node_call(program, ["check", *args], {**self.env, **box_env}).returncode, 0)
        Path(vms["192.168.127.31"]["conf"]).write_text(original + "</web-app>\n")
        self.assertEqual(vm_sandbox.node_call(program, ["check", *args], {**self.env, **box_env}).returncode, 1)
        Path(vms["192.168.127.31"]["conf"]).write_text(changed)
        self.assertEqual(vm_sandbox.node_call(program, ["check", *args], {**self.env, **box_env}).returncode, 1)
        Path(vms["192.168.127.31"]["conf"]).write_text(original)
        # The contract is exact and the block is plain text: anything else is refused.
        with self.assertRaises(ExecutorError):
            svc.validate("F55-P", dict(params, replace=block.replace(">100<", ">10<")), registry)
        self.refused_because("vm.service", dict(params, replace=block + "<x a='1'/>"), "plain configuration text")
        self.refused_because("vm.service", dict(params, replace=block + "&amp;"), "plain configuration text")
        self.refused_because("vm.service", dict(params, match="<web-app>"), "closing element line")
        self.refused_because("vm.service", dict(params, match="</web-app>.*"), "closing element line")
        self.refused_because("vm.service", dict(params, replace=block + "</web-app>"), "names no release")
        self.refused_because("vm.service", dict(params, replace=block + "<x>192.168.127.1</x>"), "monitoring or management")
        self.refused_because("vm.service", dict(params, file="/etc/rsyslog.d/00-opsjobs.conf"), "allow-listed")
        self.refused_because("vm.service", dict(params, host="192.168.127.21", node="web01", unit="apache2",
                                                 file="/etc/apache2/apache2.conf"), "two or more VMs")
        self.refused_because("vm.service", dict(params, release="/tmp/x.war"), "names no release")
        # The other actions keep their arguments.
        self.assertEqual(svc.check_parameters(svc.CONTRACTS["F84-R"])[1], "rollout")
        self.assertEqual(svc.check_parameters(svc.CONTRACTS["F39-P"])[1], "config")

    def test_f87r_contract_narrows_the_db_access_rule_through_the_operator_and_puts_it_back(self) -> None:
        """F87-R (2026-12-08, Harness 2024-09-01 rebuilt on the S portal's database VM): the contract itself, unpatched.
        vm.service action config on dbsvr01: the operator backs pg_hba.conf up next to itself, writes an edited copy in
        which the application account's line names wassvr01's address alone instead of the business network, copies it
        over the file and restarts PostgreSQL. Cleanup is the operator copying the backup back and restarting again; root
        does it when the operator session cannot, and the guard does it when cleanup never comes."""
        svc = self.module("vm.service")
        params = dict(svc.CONTRACTS["F87-R"])
        registry = json.loads((ROOT / "registry" / "profiles.json").read_text())["profiles"]["vm.service"]
        self.assertEqual(registry["scenario_parameters"]["F87-R"], params)
        self.assertIn("F87-R", registry["parameter_contract"]["allowed_scenarios"])
        conf_path = "/etc/postgresql/16/main/pg_hba.conf"
        old = "host    petition        petition_app    192.168.131.0/24        scram-sha-256"
        new = "host    petition        petition_app    192.168.131.21/32       scram-sha-256"
        self.assertEqual(svc.check_parameters(params), ["postgresql@16-main", "config", conf_path, old, new, "-", "-"])
        # The line is the one render.py writes for the S inventory (one business network for both WAS).
        spec = importlib.util.spec_from_file_location("petition_render_f87r", self.S_INV.parents[1] / "render.py")
        render = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = render  # render.py 의 dataclass 가 자기 모듈을 찾는다
        spec.loader.exec_module(render)
        inv = json.loads(self.S_INV.read_text())
        db = next(h for h in inv["hosts"] if h["role"] == "db")
        rendered = {f["dest"]: f["text"] for f in render.render_host(inv, db)["files"]}
        self.assertEqual(rendered[conf_path].splitlines().count(old), 1)
        units = self.tmp / "units"
        units.mkdir(exist_ok=True)
        unit = units / "postgresql@16-main.service-state"
        unit.write_text("active\n")
        conf = self.tmp / "etc" / "postgresql" / "16" / "main" / "pg_hba.conf"
        conf.parent.mkdir(parents=True)
        original = ("local   all             postgres                                peer\n"
                    "host    all             all             127.0.0.1/32            scram-sha-256\n" + old + "\n")
        conf.write_text(original)
        vm_sandbox.master(self.tmp, "192.168.133.31")
        root = str(self.tmp)

        def call(action: str) -> tuple[int, str]:
            argv, stdin = svc.build_invocation(vm_sandbox.plan("vm.service", "F87-R", params), action)
            argv = [str(conf) if a == conf_path else a for a in argv]
            done = subprocess.run(argv, input=stdin, env=self.env, capture_output=True, timeout=120)
            return done.returncode, done.stderr.decode()

        def operator_lines(before: int) -> list[str]:
            return [l.replace(root, "{root}").split(" ; COMMAND=")[1] for l in vm_sandbox.logged(self.tmp, "sudo-syslog")[before:]
                    if l.startswith(f"sysop : TTY=pts/0 ; PWD={root}/home ")]

        def count() -> int:
            return len(vm_sandbox.logged(self.tmp, "sudo-syslog"))

        n = count()
        rc, err = call("run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(conf.read_text(), original.replace(old, new))
        self.assertEqual(operator_lines(n), [
            "cp -p {root}/etc/postgresql/16/main/pg_hba.conf {root}/etc/postgresql/16/main/pg_hba.conf.bak",
            f"awk -v m={old} -v r={new} $0 == m {{ print r; next }} {{ print }} {{root}}/etc/postgresql/16/main/pg_hba.conf",
            "cp {root}/home/pg_hba.conf.new {root}/etc/postgresql/16/main/pg_hba.conf",
            "systemctl restart postgresql@16-main",
        ])
        login = [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")][-1]
        self.assertTrue(login.startswith("login sysop@192.168.133.31 bind=192.168.122.21 tty=yes "), login)
        self.assertIn("known_hosts_civil-petition-sms", login)
        # A second run while the change is held is refused (the backup is there, the line is gone).
        self.assertNotEqual(call("run")[0], 0)
        n = count()
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(operator_lines(n), ["cp {root}/etc/postgresql/16/main/pg_hba.conf.bak {root}/etc/postgresql/16/main/pg_hba.conf",
                                             "systemctl restart postgresql@16-main",
                                             "rm -f {root}/etc/postgresql/16/main/pg_hba.conf.bak"])
        self.assertEqual(conf.read_text(), original)
        self.assertFalse((self.tmp / "home" / "pg_hba.conf.new").exists())  # the operator's own rm, no sudo line
        self.assertFalse(Path(str(conf) + ".bak").exists())
        self.assertEqual(call("recovery")[0], 0)
        # Cleanup never comes: the guard's undo (root) copies the backup back and restarts the unit.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(node_guard_fakes.fire(self.env, "svc-postgresql", extra_env=self.env).returncode, 0)
        self.assertEqual(conf.read_text(), original)
        self.assertFalse(Path(str(conf) + ".bak").exists())
        # The contract is exact: another address or another unit on dbsvr01 is refused.
        with self.assertRaises(ExecutorError):
            svc.validate("F87-R", dict(params, replace=new.replace("131.21/32", "131.22/32")), registry)
        with self.assertRaises(ExecutorError):
            svc.validate("F87-R", dict(params, action="restart", file="-", match="-", replace="-"), registry)

    def test_f94r_contract_adds_a_breaker_condition_to_the_web_balancer_and_puts_it_back(self) -> None:
        """F94-R (2026-12-09, Spreedly 2022-03-28 rebuilt on the S portal's web VM): the contract itself, unpatched.
        vm.service action config on websvr01: the operator backs the site file up next to itself, writes an edited copy in
        which the /petition/ ProxyPass line to the balancer carries failonstatus=404 forcerecovery=Off in place of the
        balancer's timeout=30 (no more waiting for a usable member), copies it over the file and restarts apache2. Cleanup is the operator copying the backup back and restarting again. Then the four ways a held
        change can end: a normal cleanup, a reboot that wiped the guard's files (the file and its backup stay, cleanup
        restores), the guard firing after the operator already put it back (nothing to do), a backup left over from an
        earlier run (preflight and run refuse, cleanup takes it back) and cleanup that never comes (the guard restores)."""
        svc = self.module("vm.service")
        params = dict(svc.CONTRACTS["F94-R"])
        registry = json.loads((ROOT / "registry" / "profiles.json").read_text())["profiles"]["vm.service"]
        self.assertEqual(registry["scenario_parameters"]["F94-R"], params)
        self.assertIn("F94-R", registry["parameter_contract"]["allowed_scenarios"])
        conf_path = "/etc/apache2/sites-available/petition.conf"
        old = '\tProxyPass        "/petition/" "balancer://wascluster/petition/" timeout=30'
        new = old.replace(" timeout=30", " failonstatus=404 forcerecovery=Off")
        self.assertNotIn("timeout", new)
        self.assertEqual(svc.check_parameters(params), ["apache2", "config", conf_path, old, new, "-", "-"])
        # The line is the one render.py writes for the S web server (the balancer over both WAS, its wait for a usable
        # member, no failure statuses).
        spec = importlib.util.spec_from_file_location("petition_render_f94r", self.S_INV.parents[1] / "render.py")
        render = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = render  # render.py 의 dataclass 가 자기 모듈을 찾는다
        spec.loader.exec_module(render)
        inv = json.loads(self.S_INV.read_text())
        web = next(h for h in inv["hosts"] if h["role"] == "web")
        self.assertEqual(web["name"], "websvr01")
        rendered = {f["dest"]: f["text"] for f in render.render_host(inv, web)["files"]}
        site = rendered[conf_path]
        self.assertEqual(site.splitlines().count(old), 1)
        self.assertNotIn("failonstatus", site)
        self.assertNotIn("forcerecovery", site)
        self.assertIn("retry=30", site)
        units = self.tmp / "units"
        units.mkdir(exist_ok=True)
        (units / "apache2.service-state").write_text("active\n")
        conf = self.tmp / "etc" / "apache2" / "sites-available" / "petition.conf"
        conf.parent.mkdir(parents=True)
        original = site
        conf.write_text(original)
        changed = original.replace(old + "\n", new + "\n")
        self.assertNotEqual(changed, original)
        backup = Path(str(conf) + ".bak")
        vm_sandbox.master(self.tmp, "192.168.133.11")
        root = str(self.tmp)

        def call(action: str) -> tuple[int, str]:
            argv, stdin = svc.build_invocation(vm_sandbox.plan("vm.service", "F94-R", params), action)
            argv = [str(conf) if a == conf_path else a for a in argv]
            done = subprocess.run(argv, input=stdin, env=self.env, capture_output=True, timeout=120)
            return done.returncode, done.stderr.decode()

        def operator_lines(before: int) -> list[str]:
            return [l.replace(root, "{root}").split(" ; COMMAND=")[1] for l in vm_sandbox.logged(self.tmp, "sudo-syslog")[before:]
                    if l.startswith(f"sysop : TTY=pts/0 ; PWD={root}/home ")]

        def count() -> int:
            return len(vm_sandbox.logged(self.tmp, "sudo-syslog"))

        def fire() -> subprocess.CompletedProcess:
            return node_guard_fakes.fire(self.env, "svc-apache2", extra_env=self.env)

        def back() -> None:
            self.assertEqual(conf.read_text(), original)
            self.assertFalse(backup.exists())

        # (1) A normal run and cleanup through the operator.
        self.assertEqual(call("preflight")[0], 0)
        n = count()
        rc, err = call("run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(conf.read_text(), changed)
        self.assertEqual(backup.read_text(), original)
        self.assertEqual(operator_lines(n), [
            "cp -p {root}/etc/apache2/sites-available/petition.conf {root}/etc/apache2/sites-available/petition.conf.bak",
            f"awk -v m={old} -v r={new} $0 == m {{ print r; next }} {{ print }} {{root}}/etc/apache2/sites-available/petition.conf",
            "cp {root}/home/petition.conf.new {root}/etc/apache2/sites-available/petition.conf",
            "systemctl restart apache2",
        ])
        login = [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")][-1]
        self.assertTrue(login.startswith("login sysop@192.168.133.11 bind=192.168.122.21 tty=yes "), login)
        self.assertIn("known_hosts_civil-petition-sms", login)
        # A second run while the change is held is refused (the backup is there, the line is gone).
        self.assertNotEqual(call("run")[0], 0)
        self.assertEqual(conf.read_text(), changed)
        n = count()
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(operator_lines(n), [
            "cp {root}/etc/apache2/sites-available/petition.conf.bak {root}/etc/apache2/sites-available/petition.conf",
            "systemctl restart apache2",
            "rm -f {root}/etc/apache2/sites-available/petition.conf.bak"])
        back()
        self.assertFalse((self.tmp / "home" / "petition.conf.new").exists())  # the operator's own rm, no sudo line
        self.assertEqual(call("recovery")[0], 0)
        # (2) A reboot during the run wipes the guard's files; the file and its backup stay, so recovery waits and
        # cleanup restores.
        self.assertEqual(call("run")[0], 0)
        for state_file in Path(self.env["OPSJOB_STATE_ROOT"]).glob("svc-apache2.*"):
            state_file.unlink()
        self.assertEqual(call("recovery")[0], 1)
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        back()
        self.assertEqual(call("recovery")[0], 0)
        # (3) The operator already put it back by hand when the guard fires: the guard does nothing.
        self.assertEqual(call("run")[0], 0)
        backup.replace(conf)
        before = count()
        self.assertEqual(fire().returncode, 0)
        self.assertEqual(count(), before)
        back()
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)
        # (4) A backup left over from an earlier run with the file as installed: preflight and run refuse, cleanup takes
        # it back, and the next preflight passes.
        backup.write_text(original)
        self.assertNotEqual(call("preflight")[0], 0)
        self.assertNotEqual(call("run")[0], 0)
        self.assertEqual(conf.read_text(), original)
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        back()
        self.assertEqual(call("preflight")[0], 0)
        # Cleanup never comes: the guard's undo (root) copies the backup back and restarts apache2.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(fire().returncode, 0)
        back()
        self.assertEqual(call("recovery")[0], 0)
        # The operator session cannot open at cleanup: root restores the file.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "operator-down").touch()
        rc, err = call("cleanup")
        (self.tmp / "operator-down").unlink()
        self.assertEqual(rc, 0, err)
        back()
        # The contract is exact: another status list or another unit on websvr01 is refused.
        with self.assertRaises(ExecutorError):
            svc.validate("F94-R", dict(params, replace=new.replace("=404", "=503")), registry)
        with self.assertRaises(ExecutorError):
            svc.validate("F94-R", dict(params, action="restart", file="-", match="-", replace="-"), registry)
        # The other config contracts keep their arguments.
        self.assertEqual(svc.check_parameters(svc.CONTRACTS["F39-P"])[1], "config")
        self.assertEqual(svc.check_parameters(svc.CONTRACTS["F87-R"])[1], "config")

    def test_f98r_contract_swaps_the_db_certificate_with_an_unreadable_key_and_puts_it_back(self) -> None:
        """F98-R (2026-12-11, Open Build Service 2023-02-23 rebuilt on the S portal's database VM): the contract itself,
        unpatched. vm.service action certificate on dbsvr01: the operator makes a new key and certificate with openssl
        under sudo (the key comes out mode 0600, the account that ran openssl's), backs postgresql.conf up next to
        itself, points ssl_cert_file and ssl_key_file at the new pair with sed, restarts PostgreSQL (the restart may fail,
        the session goes on) and reads the unit's status. Cleanup is the operator copying the backup back, removing the
        new pair and restarting. Then the ways a held change can end: a normal cleanup, a restart that failed during the
        run, a reboot that wiped the guard's files, the guard firing after the operator already put it back, a backup or
        a new key left over from an earlier run, cleanup that never comes and an operator session that cannot open."""
        svc = self.module("vm.service")
        params = dict(svc.CONTRACTS["F98-R"])
        registry = json.loads((ROOT / "registry" / "profiles.json").read_text())["profiles"]["vm.service"]
        self.assertEqual(registry["scenario_parameters"]["F98-R"], params)
        self.assertIn("F98-R", registry["parameter_contract"]["allowed_scenarios"])
        conf_path = "/etc/postgresql/16/main/postgresql.conf"
        old_cert, old_key = "/etc/ssl/certs/ssl-cert-snakeoil.pem", "/etc/ssl/private/ssl-cert-snakeoil.key"
        new_cert, new_key = "/etc/postgresql/16/main/server.crt", "/etc/postgresql/16/main/server.key"
        self.assertEqual(svc.check_parameters(params), ["postgresql@16-main", "certificate", conf_path,
                                                        f"{old_cert};{old_key}", f"{new_cert};{new_key}", "-", "-"])
        units = self.tmp / "units"
        units.mkdir(exist_ok=True)
        state = units / "postgresql@16-main.service-state"
        state.write_text("active\n")
        root = str(self.tmp)
        env = {**self.env, "VM_FILE_ROOT": root}
        conf = self.tmp / conf_path.lstrip("/")
        conf.parent.mkdir(parents=True)
        # The lines pg_createcluster writes when the snakeoil pair is there (postgresql-common set_conf_value).
        original = ("listen_addresses = 'localhost'\n"
                    "ssl = on\n"
                    f"ssl_cert_file = '{old_cert}'\n"
                    "#ssl_crl_dir = ''\n"
                    f"ssl_key_file = '{old_key}'\n")
        conf.write_text(original)
        changed = original.replace(old_cert, new_cert).replace(old_key, new_key)
        backup = Path(str(conf) + ".bak")
        cert = self.tmp / new_cert.lstrip("/")
        key = self.tmp / new_key.lstrip("/")
        vm_sandbox.master(self.tmp, "192.168.133.31")
        host = subprocess.run(["hostname", "-s"], capture_output=True, text=True, check=True).stdout.strip()

        def call(action: str) -> tuple[int, str]:
            argv, stdin = svc.build_invocation(vm_sandbox.plan("vm.service", "F98-R", params), action)
            done = subprocess.run(argv, input=stdin, env=env, capture_output=True, timeout=120)
            return done.returncode, done.stderr.decode()

        def operator_lines(before: int) -> list[str]:
            return [l.replace(root, "{root}").split(" ; COMMAND=")[1] for l in vm_sandbox.logged(self.tmp, "sudo-syslog")[before:]
                    if l.startswith(f"sysop : TTY=pts/0 ; PWD={root}/home ")]

        def count() -> int:
            return len(vm_sandbox.logged(self.tmp, "sudo-syslog"))

        def fire() -> subprocess.CompletedProcess:
            return node_guard_fakes.fire(env, "svc-postgresql", extra_env=env)

        def back() -> None:
            self.assertEqual(conf.read_text(), original)
            self.assertFalse(backup.exists())
            self.assertFalse(cert.exists())
            self.assertFalse(key.exists())

        # (1) A normal run and cleanup through the operator.
        self.assertEqual(call("preflight")[0], 0)
        n = count()
        rc, err = call("run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(conf.read_text(), changed)
        self.assertEqual(backup.read_text(), original)
        # openssl writes the new private key for its own account only: on the VM that account is root (sudo), so the
        # postgres account cannot read it.
        self.assertTrue(key.exists() and cert.exists())
        self.assertEqual(key.stat().st_mode & 0o777, 0o600)
        self.assertIn(b"PRIVATE KEY", key.read_bytes())
        self.assertIn(b"BEGIN CERTIFICATE", cert.read_bytes())
        self.assertEqual(operator_lines(n), [
            "openssl req -x509 -newkey rsa:2048 -nodes -days 825 -subj /CN=" + host
            + " -keyout {root}/etc/postgresql/16/main/server.key -out {root}/etc/postgresql/16/main/server.crt",
            "cp -p {root}/etc/postgresql/16/main/postgresql.conf {root}/etc/postgresql/16/main/postgresql.conf.bak",
            f"sed -i -e s|{old_cert}|{new_cert}| -e s|{old_key}|{new_key}| {{root}}/etc/postgresql/16/main/postgresql.conf",
            "systemctl restart postgresql@16-main",
            "systemctl status postgresql@16-main --no-pager",
        ])
        login = [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")][-1]
        self.assertTrue(login.startswith("login sysop@192.168.133.31 bind=192.168.122.21 tty=yes "), login)
        self.assertIn("known_hosts_civil-petition-sms", login)
        # A second run while the change is held is refused (the backup and the new pair are there).
        self.assertNotEqual(call("run")[0], 0)
        self.assertEqual(conf.read_text(), changed)
        n = count()
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(operator_lines(n), [
            "cp {root}/etc/postgresql/16/main/postgresql.conf.bak {root}/etc/postgresql/16/main/postgresql.conf",
            "rm -f {root}/etc/postgresql/16/main/server.key {root}/etc/postgresql/16/main/server.crt",
            "systemctl restart postgresql@16-main",
            "rm -f {root}/etc/postgresql/16/main/postgresql.conf.bak"])
        back()
        self.assertEqual(state.read_text(), "active\n")
        self.assertEqual(call("recovery")[0], 0)
        # (2) The restart fails during the run (PostgreSQL cannot load the new key and stays down): the operator's session
        # goes on, the run stands on the backup, and cleanup brings the unit back.
        (self.tmp / "restart-fails").touch()
        rc, err = call("run")
        (self.tmp / "restart-fails").unlink()
        self.assertEqual(rc, 0, err)
        self.assertIn("failed restart postgresql@16-main", vm_sandbox.logged(self.tmp, "service-log"))
        state.write_text("failed\n")
        self.assertEqual(conf.read_text(), changed)
        self.assertNotEqual(call("preflight")[0], 0)
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        back()
        self.assertEqual(state.read_text(), "active\n")
        self.assertEqual(call("recovery")[0], 0)
        # (3) A reboot during the run wipes the guard's files; the file, its backup and the new pair stay, so recovery
        # waits and cleanup restores.
        self.assertEqual(call("run")[0], 0)
        for state_file in Path(env["OPSJOB_STATE_ROOT"]).glob("svc-postgresql.*"):
            state_file.unlink()
        self.assertEqual(call("recovery")[0], 1)
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        back()
        self.assertEqual(call("recovery")[0], 0)
        # (4) The operator already put it back by hand when the guard fires: the guard does nothing but find no pair.
        self.assertEqual(call("run")[0], 0)
        backup.replace(conf)
        key.unlink()
        cert.unlink()
        before = count()
        self.assertEqual(fire().returncode, 0)
        self.assertEqual(count(), before)
        back()
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)
        # (5) A backup left over from an earlier run with the file as installed: preflight and run refuse, cleanup takes
        # it back, and the next preflight passes.
        backup.write_text(original)
        self.assertNotEqual(call("preflight")[0], 0)
        self.assertNotEqual(call("run")[0], 0)
        self.assertEqual(conf.read_text(), original)
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        back()
        self.assertEqual(call("preflight")[0], 0)
        # (6) A run cut right after openssl leaves only the new key: preflight refuses, cleanup removes it without a restart.
        key.write_text("left over\n")
        self.assertNotEqual(call("preflight")[0], 0)
        self.assertEqual(call("recovery")[0], 1)
        restarts = vm_sandbox.logged(self.tmp, "service-log").count("restart postgresql@16-main")
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        back()
        self.assertEqual(vm_sandbox.logged(self.tmp, "service-log").count("restart postgresql@16-main"), restarts)
        self.assertEqual(call("preflight")[0], 0)
        # (7) Cleanup never comes: the guard's undo (root) copies the backup back, removes the pair and restarts.
        self.assertEqual(call("run")[0], 0)
        state.write_text("failed\n")
        self.assertEqual(fire().returncode, 0)
        back()
        self.assertEqual(state.read_text(), "active\n")
        self.assertEqual(call("recovery")[0], 0)
        # (8) The operator session cannot open at cleanup: root restores the file and removes the pair.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "operator-down").touch()
        rc, err = call("cleanup")
        (self.tmp / "operator-down").unlink()
        self.assertEqual(rc, 0, err)
        back()
        # The contract is exact: another key path, another file, another VM or another unit is refused.
        with self.assertRaises(ExecutorError):
            svc.validate("F98-R", dict(params, replace=f"{new_cert};/etc/postgresql/16/main/other.key"), registry)
        with self.assertRaises(ExecutorError):
            svc.validate("F98-R", dict(params, action="config", match=old_cert, replace=new_cert), registry)
        # The action itself keeps the new pair under the unit's directory, on the database VM only.
        for bad in (dict(params, replace=f"{new_cert};/tmp/server.key"),
                    dict(params, replace=f"{new_key};{new_cert}"),
                    dict(params, replace=f"{old_cert};{new_key}"),
                    dict(params, file="/etc/postgresql/16/main/pg_hba.conf"),
                    dict(params, host="192.168.133.21", node="wassvr01", unit="tomcat10"),
                    dict(params, release="/tmp/x")):
            self.refused("vm.service", bad)
        # The other contracts keep their arguments.
        self.assertEqual(svc.check_parameters(svc.CONTRACTS["F87-R"])[1], "config")
        self.assertEqual(svc.check_parameters(svc.CONTRACTS["F94-R"])[1], "config")
        self.assertEqual(svc.check_parameters(svc.CONTRACTS["F55-P"])[1], "rollout-add")
        self.assertEqual(svc.check_parameters(svc.CONTRACTS["F84-R"])[1], "rollout")

    def test_s_index_drop_goes_the_operator_way_and_is_built_again(self) -> None:
        """vmdb.lock mode drop-index (F81-R): preflight refuses while the reads through the index would fit in the
        cores; the operator logs in and drops the constraint with sudo -u postgres psql (the auth.log COMMAND line is the
        cause trace); cleanup has the operator build the same definition again, root builds what is left, and the guard
        builds it when cleanup never comes."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F81-R"]))
        env = {**self.env, "DB_CORES": "4"}
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        vm_sandbox.master(self.tmp, "192.168.133.31")
        # A quiet hour: the index is barely read, so the change would not hurt. Refused before anything changes.
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("would not fill the cores", err)
        self.assertFalse([l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")])
        # The busiest hours (2026-12-09 resident load): about a thousand reads in the probe window fill the cores, but the
        # requests waiting out the pool would hold every web server worker and the runner would abort. Refused too.
        env["FAKE_IDX_STEP"] = "1000"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("reads through petition_receipt_no_key too often", err)
        self.assertRegex(err, r"reads \d+ a minute, at most 560")
        self.assertFalse([l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")])
        # An early-morning hour: about 50 reads in the 6-second window (about 500 a minute), each scan about 0.8 s.
        env["FAKE_IDX_STEP"] = "50"
        env["FAKE_SCAN_SECONDS"] = "0.8"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertRegex(err, r"demand \d+ of 4800 milli-cores \(4 cores x 120 %\)")
        self.assertRegex(err, r"reads \d+ a minute, at most 560")
        rc, _, err = call("run")
        self.assertEqual(rc, 0, err)
        login = [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")][0]
        self.assertTrue(login.startswith("login sysop@192.168.133.31 bind=192.168.122.21 tty=yes "), login)
        self.assertEqual((self.tmp / "index-present").read_text().strip(), "0")
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-1],
                         f"sysop : TTY=pts/0 ; PWD={self.tmp / 'home'} ; USER=postgres ; "
                         "COMMAND=psql -X -d petition -c ALTER TABLE petition DROP CONSTRAINT petition_receipt_no_key")
        # The guard is armed with the catalog's definition before the change; it never names the operator.
        undo = Path(self.env["OPSJOB_STATE_ROOT"]) / "ddl-petition_receipt_no_key.undo"
        self.assertIn("ADD\\ CONSTRAINT\\ petition_receipt_no_key\\ UNIQUE\\ \\(receipt_no\\)", undo.read_text())
        self.assertNotIn("sysop", undo.read_text())
        self.assertEqual(call("run")[0], 1)  # idempotent: the index is gone, the run refuses
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-1],
                         f"sysop : TTY=pts/0 ; PWD={self.tmp / 'home'} ; USER=postgres ; COMMAND=psql -X -d petition -c "
                         "ALTER TABLE petition ADD CONSTRAINT petition_receipt_no_key UNIQUE (receipt_no)")
        self.assertEqual((self.tmp / "index-present").read_text().strip(), "1")
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)  # nothing left: no operator login
        self.assertEqual(len([l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]), 2)
        # Cleanup without the operator: root builds it again.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "operator-down").touch()
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertIn("the executor takes the change back", err)
        self.assertEqual(call("recovery")[0], 0)
        (self.tmp / "operator-down").unlink()
        # Self-recovery: dropped, the connection lost, the guard (root) builds the same definition again.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(node_guard_fakes.fire(self.env, "ddl-petition_receipt_no_key", extra_env=env).returncode, 0)
        self.assertEqual((self.tmp / "index-present").read_text().strip(), "1")
        self.assertEqual(call("recovery")[0], 0)

    def test_s_index_drop_parameters(self) -> None:
        lock = self.module("vmdb.lock")
        contract = lock.CONTRACTS["F81-R"]
        self.assertEqual(lock.check_parameters(contract), ["petition", "petition_receipt_no_key", "120", "6", "560", "30"])
        # The lock mode's parameters and arguments are as before.
        self.assertEqual(lock.check_parameters(self.params("vmdb.lock"))[3:],
                         ["lock", "LOCK TABLE petition IN ACCESS EXCLUSIVE MODE", "1", "300"])
        drop = lambda **c: {**contract, **c}  # noqa: E731
        self.refused_because("vmdb.lock", drop(mode="truncate"), "mode must be one of")
        self.refused_because("vmdb.lock", drop(index="Petition_Key"), "lowercase PostgreSQL identifier")
        self.refused_because("vmdb.lock", drop(index="petition_test_idx"), "must not carry the word test")
        self.refused_because("vmdb.lock", drop(table="pg_class"), "table must be one of")
        self.refused_because("vmdb.lock", drop(load_pct=80), "load_pct must be an integer between 100 and 400")
        self.refused_because("vmdb.lock", drop(max_reads_per_min=10),
                             "max_reads_per_min must be an integer between 60 and 6000")
        self.refused_because("vmdb.lock", drop(host="192.168.133.21", node="wassvr01"), "not a db VM")
        self.refused_because("vmdb.lock", {**drop(), "runtime_seconds": 300}, "parameters must be exactly")
        _, stdin = self.invocation("vmdb.lock", contract)
        self.assertIn(b"op_session", stdin)
        self.assertIn(b'"$pg_setpriv" --reuid=postgres', stdin)

    def test_s_sequence_rewind_goes_the_operator_way_and_is_set_forward_again(self) -> None:
        """vmdb.lock mode sequence-rewind (F88-R): preflight refuses while the portal writes too little, while the rewound
        keys are not taken or when the column has no sequence; the operator logs in and runs the dump's sequence line with
        sudo -u postgres psql (the auth.log COMMAND line is the cause trace); cleanup has the operator set the saved value
        again, root sets what is left, and the guard sets it forward when cleanup never comes."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F88-R"]))
        env = {**self.env, "SEQUENCE_PROBE_SECONDS": "1"}
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        vm_sandbox.master(self.tmp, "192.168.133.31")
        (self.tmp / "seq-newest").write_text("7000000\n")
        # A quiet hour: few history rows written, refused before anything changes.
        env["FAKE_WRITE_STEP"] = "0"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("try at a busier hour", err)
        env["FAKE_WRITE_STEP"] = "20"
        # The rewound keys are mostly free: few inserts would collide, refused.
        env["FAKE_SEQ_TAKEN"] = "90000"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("only 90000 of the 100000 keys below 7000000 are taken (needs 95 %)", err)
        env["FAKE_SEQ_TAKEN"] = "99800"
        env["FAKE_NO_SEQ"] = "1"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("petition_history.history_id has no sequence", err)
        del env["FAKE_NO_SEQ"]
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertRegex(err, r"newest history_id 7000000, 99800 of the 100000 keys below it taken, "
                              r"writes to petition_history \d+/min \(needs 60/min\)")
        self.assertFalse([l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")])
        rc, _, err = call("run")
        self.assertEqual(rc, 0, err)
        login = [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")][0]
        self.assertTrue(login.startswith("login sysop@192.168.133.31 bind=192.168.122.21 tty=yes "), login)
        self.assertEqual((self.tmp / "seq-next").read_text().strip(), "6900001")
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-1],
                         f"sysop : TTY=pts/0 ; PWD={self.tmp / 'home'} ; USER=postgres ; COMMAND=psql -X -d petition -c "
                         "SELECT pg_catalog.setval('public.petition_history_history_id_seq', 6900000, true)")
        # The guard is armed with the value saved before the change; it never names the operator and never goes back.
        undo = Path(self.env["OPSJOB_STATE_ROOT"]) / "seq-petition_history.undo"
        self.assertIn("greatest\\(7000000\\,", undo.read_text())
        self.assertNotIn("sysop", undo.read_text())
        self.assertEqual(call("recovery")[0], 1)
        self.assertEqual(call("run")[0], 1)  # idempotent: the generator is behind, the run refuses
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-1],
                         f"sysop : TTY=pts/0 ; PWD={self.tmp / 'home'} ; USER=postgres ; COMMAND=psql -X -d petition -c "
                         "SELECT pg_catalog.setval('public.petition_history_history_id_seq', 7000000, true)")
        self.assertEqual((self.tmp / "seq-next").read_text().strip(), "7000001")
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)  # nothing left: no operator login
        self.assertEqual(len([l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]), 2)
        # Cleanup without the operator: root sets it forward.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "operator-down").touch()
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertIn("the executor takes the change back", err)
        self.assertEqual(call("recovery")[0], 0)
        (self.tmp / "operator-down").unlink()
        # Self-recovery: rewound, the connection lost, the guard (root) sets it forward.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(node_guard_fakes.fire(self.env, "seq-petition_history", extra_env=env).returncode, 0)
        self.assertEqual((self.tmp / "seq-next").read_text().strip(), "7000001")
        self.assertEqual(call("recovery")[0], 0)

    def test_s_sequence_rewind_is_set_forward_from_the_database_not_the_files(self) -> None:
        """vmdb.lock mode sequence-rewind (F88-R), the cases the plain run and cleanup do not show: (1) a reboot of dbsvr01
        during the run wipes the guard's files and the state directory, yet the rewound generator is still in the database,
        so cleanup sets it forward from the newest key and the run recovers; (2) rows that land after the value was saved
        (the newest key above the saved value) are not handed out again: the operator's undo and the guard take the larger;
        (3) a saved value above the newest key (keys consumed by calls that failed before the change) is kept by the guard."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F88-R"]))
        env = {**self.env, "SEQUENCE_PROBE_SECONDS": "1", "FAKE_WRITE_STEP": "20", "FAKE_SEQ_TAKEN": "99800"}
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        vm_sandbox.master(self.tmp, "192.168.133.31")
        state = Path(self.env["OPSJOB_STATE_ROOT"])
        next_key = lambda: (self.tmp / "seq-next").read_text().strip()  # noqa: E731
        (self.tmp / "seq-newest").write_text("7000000\n")
        # (1) The run lands, then a boot removes the state files and the guard; cleanup still sets the generator forward.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(next_key(), "6900001")
        for name in ("seq-petition_history.value", "seq-petition_history.target", "seq-petition_history.undo",
                     "seq-petition_history.unit"):
            (state / name).unlink(missing_ok=True)
        self.assertEqual(call("recovery")[0], 1)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(next_key(), "7000001")
        self.assertEqual(call("recovery")[0], 0)
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        # (2) A row lands between the saved value and the operator's undo: the undo uses the newest key.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "seq-newest").write_text("7000050\n")
        self.assertEqual(call("cleanup")[0], 0)
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-1],
                         f"sysop : TTY=pts/0 ; PWD={self.tmp / 'home'} ; USER=postgres ; COMMAND=psql -X -d petition -c "
                         "SELECT pg_catalog.setval('public.petition_history_history_id_seq', 7000050, true)")
        self.assertEqual(next_key(), "7000051")
        # The same through the guard: it takes the newest key over the saved value.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(next_key(), "6900051")
        (self.tmp / "seq-newest").write_text("7000080\n")
        self.assertEqual(node_guard_fakes.fire(self.env, "seq-petition_history", extra_env=env).returncode, 0)
        self.assertEqual(next_key(), "7000081")
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)
        # (3) The saved value is above the newest key: the guard sets the generator back to the saved value, not below it.
        (self.tmp / "seq-next").write_text("7000201\n")
        self.assertEqual(call("run")[0], 0)
        self.assertEqual((state / "seq-petition_history.value").read_text().strip(), "7000200")
        self.assertEqual(node_guard_fakes.fire(self.env, "seq-petition_history", extra_env=env).returncode, 0)
        self.assertEqual(next_key(), "7000201")
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)

    def test_s_sequence_rewind_guard_and_preflight_with_files_left_over(self) -> None:
        """vmdb.lock mode sequence-rewind (F88-R): (1) the guard firing after the operator already set the generator
        forward (cleanup cut between its operator undo and finish) issues no setval at all, so it cannot move a generator
        that other sessions draw from; (2) a saved value and target left over from an earlier run (they outlive a reboot)
        with the generator ahead do not let preflight skip its measurements, and the next run writes them anew."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F88-R"]))
        env = {**self.env, "SEQUENCE_PROBE_SECONDS": "1", "FAKE_WRITE_STEP": "20", "FAKE_SEQ_TAKEN": "99800"}
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        vm_sandbox.master(self.tmp, "192.168.133.31")
        state = Path(self.env["OPSJOB_STATE_ROOT"])
        next_key = lambda: (self.tmp / "seq-next").read_text().strip()  # noqa: E731
        setvals = lambda: [l for l in vm_sandbox.logged(self.tmp, "psql-log") if "setval(" in l]  # noqa: E731
        (self.tmp / "seq-newest").write_text("7000000\n")
        # (1) Rewound, then set forward by the operator (and drawn from) before finish: the guard leaves it alone.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(next_key(), "6900001")
        (self.tmp / "seq-next").write_text("7000004\n")
        before = len(setvals())
        self.assertEqual(node_guard_fakes.fire(self.env, "seq-petition_history", extra_env=env).returncode, 0)
        fired = setvals()[before:]
        self.assertEqual(len(fired), 1, fired)
        self.assertIn("WHERE (SELECT CASE WHEN is_called THEN last_value + 1 ELSE last_value END FROM "
                      "public.petition_history_history_id_seq) <= (SELECT coalesce(max(history_id), 0) FROM petition_history)",
                      fired[0])
        self.assertEqual(next_key(), "7000004")
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)
        self.assertEqual(next_key(), "7000004")
        # (2) A saved value and target left over with the generator ahead: preflight still measures and refuses.
        (state / "seq-petition_history.value").write_text("6000000\n")
        (state / "seq-petition_history.target").write_text("5900000\n")
        env["FAKE_WRITE_STEP"] = "0"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("try at a busier hour", err)
        env["FAKE_WRITE_STEP"] = "20"
        env["FAKE_SEQ_TAKEN"] = "90000"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("only 90000 of the 100000 keys below 7000000 are taken", err)
        env["FAKE_SEQ_TAKEN"] = "99800"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertIn("writes to petition_history", err)
        # The next run writes the saved value and the target anew and rewinds from the newest key, not the old target.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual((state / "seq-petition_history.value").read_text().strip(), "7000003")
        self.assertEqual(next_key(), "6900001")
        self.assertEqual(call("cleanup")[0], 0)
        self.assertEqual(next_key(), "7000004")
        self.assertEqual(call("recovery")[0], 0)

    def test_s_sequence_rewind_is_not_seen_behind_while_the_portal_writes(self) -> None:
        """vmdb.lock mode sequence-rewind (F88-R, 2026-12-21): the portal commits a history row between any two
        statements. A sound generator must still read ahead: preflight passes (not "the change is behind"), a cleanup with
        nothing changed finishes, and a run rewinds and is set forward again. The check that read the generator and the
        newest key in two psql calls saw the generator caught up after every such commit and refused or failed."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F88-R"]))
        env = {**self.env, "SEQUENCE_PROBE_SECONDS": "1", "FAKE_WRITE_STEP": "20", "FAKE_SEQ_TAKEN": "99800",
               "FAKE_SEQ_WRITER": "1"}
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        vm_sandbox.master(self.tmp, "192.168.133.31")
        (self.tmp / "seq-newest").write_text("7000000\n")
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertNotIn("behind", err)
        self.assertIn("writes to petition_history", err)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertFalse([l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")])
        self.assertEqual(call("recovery")[0], 0)
        rc, _, err = call("run")
        self.assertEqual(rc, 0, err)
        newest = int((self.tmp / "seq-newest").read_text())
        self.assertLess(int((self.tmp / "seq-next").read_text()), newest)  # rewound: the portal's inserts collide
        self.assertEqual(call("recovery")[0], 1)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertGreater(int((self.tmp / "seq-next").read_text()), int((self.tmp / "seq-newest").read_text()))
        self.assertEqual(call("recovery")[0], 0)

    def test_s_sequence_rewind_parameters(self) -> None:
        lock = self.module("vmdb.lock")
        contract = lock.CONTRACTS["F88-R"]
        self.assertEqual(lock.check_parameters(contract), ["petition_history", "history_id", "100000", "60", "15", "95"])
        # The other modes keep their parameters and arguments.
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F81-R"]), ["petition", "petition_receipt_no_key", "120", "6", "560", "30"])
        self.assertEqual(lock.check_parameters(self.params("vmdb.lock"))[3:],
                         ["lock", "LOCK TABLE petition IN ACCESS EXCLUSIVE MODE", "1", "300"])
        rewind = lambda **c: {**contract, **c}  # noqa: E731
        self.refused_because("vmdb.lock", rewind(mode="restart"), "mode must be one of")
        self.refused_because("vmdb.lock", rewind(table="pg_class"), "table must be one of")
        self.refused_because("vmdb.lock", rewind(column="petition_id"), "column must be the key of petition_history")
        self.refused_because("vmdb.lock", rewind(rewind_rows=10), "rewind_rows must be an integer between 1000 and 1000000")
        self.refused_because("vmdb.lock", rewind(min_writes_per_min=0), "min_writes_per_min must be an integer between 10")
        self.refused_because("vmdb.lock", rewind(host="192.168.133.21", node="wassvr01"), "not a db VM")
        self.refused_because("vmdb.lock", {**rewind(), "runtime_seconds": 300}, "parameters must be exactly")
        _, stdin = self.invocation("vmdb.lock", contract)
        self.assertIn(b"op_session", stdin)
        self.assertIn(b"pg_get_serial_sequence", stdin)
        self.assertNotIn(b"F88", stdin)

    def test_s_sequence_rewind_on_the_petition_key_of_db01(self) -> None:
        """vmdb.lock mode sequence-rewind, second contract (F88-P, the SMS + NMS testbed's db01): the same mode on the petition
        table's own key. Preflight refuses a quiet hour and a rewound range that is not taken; the operator runs the dump's
        sequence line for public.petition_petition_id_seq; the four take-backs set it forward: the operator's cleanup, root
        when the operator cannot log in, the guard when cleanup never comes, and cleanup after a reboot of db01 wiped the
        state files (the rewound generator is in the database, not in the files)."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F88-P"]))
        self.assertEqual(lock.check_parameters(params), ["petition", "petition_id", "100000", "12", "15", "95"])
        # The first contract keeps its arguments.
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F88-R"]), ["petition_history", "history_id", "100000", "60", "15", "95"])
        self.refused_because("vmdb.lock", {**params, "column": "receipt_no"}, "column must be the key of petition")
        self.refused_because("vmdb.lock", {**params, "host": "192.168.127.31", "node": "was01"}, "not a db VM")
        env = {**self.env, "SEQUENCE_PROBE_SECONDS": "1"}
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        vm_sandbox.master(self.tmp, "192.168.127.41")
        state = Path(self.env["OPSJOB_STATE_ROOT"])
        next_key = lambda: (self.tmp / "seq-next").read_text().strip()  # noqa: E731
        (self.tmp / "seq-newest").write_text("2900000\n")
        env["FAKE_WRITE_STEP"] = "0"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("try at a busier hour", err)
        env["FAKE_WRITE_STEP"] = "20"
        env["FAKE_SEQ_TAKEN"] = "90000"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("only 90000 of the 100000 keys below 2900000 are taken (needs 95 %)", err)
        env["FAKE_SEQ_TAKEN"] = "99900"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertRegex(err, r"newest petition_id 2900000, 99900 of the 100000 keys below it taken, "
                              r"writes to petition \d+/min \(needs 12/min\)")
        # (1) The operator's change and the operator's take-back.
        rc, _, err = call("run")
        self.assertEqual(rc, 0, err)
        login = [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")][0]
        self.assertTrue(login.startswith("login sysop@192.168.127.41 bind=192.168.122.21 tty=yes "), login)
        self.assertEqual(next_key(), "2800001")
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-1],
                         f"sysop : TTY=pts/0 ; PWD={self.tmp / 'home'} ; USER=postgres ; COMMAND=psql -X -d petition -c "
                         "SELECT pg_catalog.setval('public.petition_petition_id_seq', 2800000, true)")
        undo = state / "seq-petition.undo"
        self.assertIn("greatest\\(2900000\\,", undo.read_text())
        self.assertIn("public.petition_petition_id_seq", undo.read_text())
        self.assertNotIn("sysop", undo.read_text())
        self.assertEqual(call("recovery")[0], 1)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-1],
                         f"sysop : TTY=pts/0 ; PWD={self.tmp / 'home'} ; USER=postgres ; COMMAND=psql -X -d petition -c "
                         "SELECT pg_catalog.setval('public.petition_petition_id_seq', 2900000, true)")
        self.assertEqual(next_key(), "2900001")
        self.assertEqual(call("recovery")[0], 0)
        # (2) Cleanup without the operator: root sets it forward.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "operator-down").touch()
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertIn("the executor takes the change back", err)
        self.assertEqual(next_key(), "2900001")
        self.assertEqual(call("recovery")[0], 0)
        (self.tmp / "operator-down").unlink()
        # (3) Self-recovery: rewound, the connection lost, the guard (root) sets it forward.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(node_guard_fakes.fire(self.env, "seq-petition", extra_env=env).returncode, 0)
        self.assertEqual(next_key(), "2900001")
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)
        # (4) A reboot during the run wipes the guard's files and the state directory; cleanup still sets it forward.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(next_key(), "2800001")
        for name in ("seq-petition.value", "seq-petition.target", "seq-petition.undo", "seq-petition.unit"):
            (state / name).unlink(missing_ok=True)
        self.assertEqual(call("recovery")[0], 1)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(next_key(), "2900001")
        self.assertEqual(call("recovery")[0], 0)
        _, stdin = self.invocation("vmdb.lock", params)
        self.assertNotIn(b"F88", stdin)
        self.assertNotIn(b"f88", stdin)

    def test_s_column_rename_goes_the_operator_way_and_is_renamed_back(self) -> None:
        """vmdb.lock mode column-rename (F90-R): preflight refuses while the portal reads the table too little through the
        probe index, while a long transaction is open, or when the table does not carry the old column alone; the operator
        logs in and renames the column with sudo -u postgres psql (the auth.log COMMAND line is the cause trace); cleanup
        has the operator rename it back, root renames what is left, and the guard renames it when cleanup never comes."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F90-R"]))
        env = {**self.env, "COLUMN_PROBE_SECONDS": "1"}
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        cols = lambda: (self.tmp / "col-state").read_text().strip() if (self.tmp / "col-state").exists() else "1|0"  # noqa: E731
        logins = lambda: [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]  # noqa: E731
        vm_sandbox.master(self.tmp, "192.168.133.31")
        # A quiet hour: the lookups barely read through the index. Refused before anything changes.
        env["FAKE_IDX_STEP"] = "0"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("too little now; try at a busier hour", err)
        env["FAKE_IDX_STEP"] = "50"
        # A long transaction (the night's archive move): the rename would queue behind it. Refused.
        env["FAKE_LONG_XACTS"] = "1"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("1 sessions hold a transaction open longer than 30 s", err)
        del env["FAKE_LONG_XACTS"]
        # Both names there (or neither): not the installed table. Refused.
        (self.tmp / "col-state").write_text("1|1\n")
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("petition does not have category alone (old|new: 1|1)", err)
        (self.tmp / "col-state").unlink()
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertRegex(err, r"reads of petition through petition_receipt_no_key 50 in \d+ ms, \d+/min \(needs 60/min\)")
        self.assertFalse(logins())
        # Run needs the control connection.
        vm_sandbox.master(self.tmp, "192.168.133.31")
        rc, _, err = call("run")
        self.assertEqual(rc, 0, err)
        self.assertTrue(logins()[0].startswith("login sysop@192.168.133.31 bind=192.168.122.21 tty=yes "), logins()[0])
        self.assertEqual(cols(), "0|1")
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-1],
                         f"sysop : TTY=pts/0 ; PWD={self.tmp / 'home'} ; USER=postgres ; COMMAND=psql -X -d petition -c "
                         "ALTER TABLE petition RENAME COLUMN category TO petition_type")
        # The guard is armed before the change; it renames back only while the new name stands and never names the operator.
        undo = Path(self.env["OPSJOB_STATE_ROOT"]) / "col-petition-category.undo"
        self.assertIn("RENAME\\ COLUMN\\ petition_type\\ TO\\ category", undo.read_text())
        self.assertNotIn("sysop", undo.read_text())
        self.assertEqual(call("recovery")[0], 1)
        rc, _, err = call("preflight")  # the change is there: refused
        self.assertEqual(rc, 1)
        self.assertIn("the change is ours", err)
        self.assertEqual(call("run")[0], 1)  # idempotent: renamed already, the run refuses
        self.assertEqual(len(logins()), 1)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-1],
                         f"sysop : TTY=pts/0 ; PWD={self.tmp / 'home'} ; USER=postgres ; COMMAND=psql -X -d petition -c "
                         "ALTER TABLE petition RENAME COLUMN petition_type TO category")
        self.assertEqual(cols(), "1|0")
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)  # nothing left: no operator login
        self.assertEqual(len(logins()), 2)
        # Cleanup without the operator: root renames it back.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "operator-down").touch()
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertIn("the executor takes the change back", err)
        self.assertEqual(cols(), "1|0")
        self.assertEqual(call("recovery")[0], 0)
        (self.tmp / "operator-down").unlink()
        # Self-recovery: renamed, the connection lost, the guard (root) renames it back.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(node_guard_fakes.fire(self.env, "col-petition-category", extra_env=env).returncode, 0)
        self.assertEqual(cols(), "1|0")
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)

    def test_s_column_rename_is_taken_back_from_the_catalog_not_the_files(self) -> None:
        """vmdb.lock mode column-rename (F90-R), the cases the plain run and cleanup do not show: (1) a reboot of dbsvr01
        during the run wipes the guard's files, yet the column keeps its new name (the catalog keeps it), so cleanup renames
        it back and the run recovers; (2) the guard firing after the operator already renamed it back issues no ALTER;
        (3) guard files left over from an earlier run with the installed name do not stop preflight from measuring, and the
        next run arms anew; (4) a catalog psql cannot read keeps the guard armed: cleanup fails and recovery waits."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F90-R"]))
        env = {**self.env, "COLUMN_PROBE_SECONDS": "1", "FAKE_IDX_STEP": "50"}
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        cols = lambda: (self.tmp / "col-state").read_text().strip() if (self.tmp / "col-state").exists() else "1|0"  # noqa: E731
        # The statements themselves (the take-back's pg_stat_activity query also names the rename, since 2026-12-10).
        alters = lambda: [l for l in vm_sandbox.logged(self.tmp, "psql-log")  # noqa: E731
                          if "RENAME COLUMN" in l and l.split("|", 1)[1].startswith("ALTER TABLE")]
        vm_sandbox.master(self.tmp, "192.168.133.31")
        state = Path(self.env["OPSJOB_STATE_ROOT"])
        # (1) The run lands, then a boot removes the guard's files; cleanup still renames the column back.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(cols(), "0|1")
        for name in ("col-petition-category.undo", "col-petition-category.unit"):
            (state / name).unlink(missing_ok=True)
        self.assertEqual(call("recovery")[0], 1)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(cols(), "1|0")
        self.assertEqual(call("recovery")[0], 0)
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        # (2) Renamed, then renamed back by hand before the guard fires: the guard reads the catalog and changes nothing.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "col-state").write_text("1|0\n")
        before = len(alters())
        self.assertEqual(node_guard_fakes.fire(self.env, "col-petition-category", extra_env=env).returncode, 0)
        self.assertEqual(alters()[before:], [])
        self.assertEqual(cols(), "1|0")
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)
        # (3) Guard files left over with the installed name: preflight still measures and refuses a quiet hour.
        (state / "col-petition-category.undo").write_text("#!/bin/bash\nexit 0\n")
        env["FAKE_IDX_STEP"] = "0"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("try at a busier hour", err)
        env["FAKE_IDX_STEP"] = "50"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertEqual(call("run")[0], 0)
        self.assertIn("RENAME\\ COLUMN\\ petition_type\\ TO\\ category", (state / "col-petition-category.undo").read_text())
        self.assertEqual(cols(), "0|1")
        # (4) The catalog cannot be read: cleanup keeps the guard armed and recovery waits; once readable it goes back.
        env["FAKE_COLS_UNREADABLE"] = "1"
        self.assertNotEqual(call("cleanup")[0], 0)
        self.assertTrue((state / "col-petition-category.undo").exists())
        self.assertEqual(call("recovery")[0], 1)
        del env["FAKE_COLS_UNREADABLE"]
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(cols(), "1|0")
        self.assertFalse((state / "col-petition-category.undo").exists())
        self.assertEqual(call("recovery")[0], 0)

    def test_s_column_rename_parameters(self) -> None:
        lock = self.module("vmdb.lock")
        contract = lock.CONTRACTS["F90-R"]
        self.assertEqual(lock.check_parameters(contract),
                         ["petition", "category", "petition_type", "petition_receipt_no_key", "60", "15", "30"])
        # The other modes keep their parameters and arguments.
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F88-R"]), ["petition_history", "history_id", "100000", "60", "15", "95"])
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F89-R"]), ["petition_app", "2"])
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F81-R"]), ["petition", "petition_receipt_no_key", "120", "6", "560", "30"])
        rename = lambda **c: {**contract, **c}  # noqa: E731
        self.refused_because("vmdb.lock", rename(mode="column-drop"), "mode must be one of")
        self.refused_because("vmdb.lock", rename(table="petition_history"), "table must be one of")
        self.refused_because("vmdb.lock", rename(column="title"), "column must be one of")
        self.refused_because("vmdb.lock", rename(new_name="Petition_Type"), "new_name must be a lowercase PostgreSQL identifier")
        self.refused_because("vmdb.lock", rename(new_name="petition_type; DROP"), "new_name must be a lowercase PostgreSQL identifier")
        self.refused_because("vmdb.lock", rename(new_name="test_category"), "new_name must not carry the word test")
        self.refused_because("vmdb.lock", rename(new_name="category"), "new_name must differ from column")
        self.refused_because("vmdb.lock", rename(probe_index="petition_created_idx"), "probe_index must be one of")
        self.refused_because("vmdb.lock", rename(min_reads_per_min=5), "min_reads_per_min must be an integer between 10")
        self.refused_because("vmdb.lock", rename(host="192.168.133.21", node="wassvr01"), "not a db VM")
        self.refused_because("vmdb.lock", {**rename(), "runtime_seconds": 300}, "parameters must be exactly")
        _, stdin = self.invocation("vmdb.lock", contract)
        self.assertIn(b"op_session", stdin)
        self.assertIn(b"pg_attribute", stdin)
        self.assertNotIn(b"F90", stdin)

    # ---------------------------------------------------------------- F96-R (vmdb.lock table-drop)

    def _table_drop_env(self) -> dict:
        restore_dir = self.tmp / "pg-home"
        restore_dir.mkdir(exist_ok=True)
        return {**self.env, "TABLE_PROBE_SECONDS": "1", "FAKE_IDX_STEP": "50", "TABLE_RESTORE_DIR": str(restore_dir),
                "TABLE_RESTORE_OWNER": str(os.getuid())}

    def test_s_table_drop_goes_the_operator_way_and_is_restored_from_the_copy(self) -> None:
        """vmdb.lock mode table-drop (F96-R): preflight refuses while the portal reads too little through the probe index,
        while a long transaction is open, or when the table is empty; run writes the copy (the table's rows and the
        foreign keys that point at it) before anything changes and refuses when the copy is short; the operator logs in
        and drops the table with sudo -u postgres psql (the auth.log COMMAND line is the cause trace); cleanup has the
        operator restore the copy with psql -f, root restores what is left, and the guard restores it when cleanup never
        comes."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F96-R"]))
        env = self._table_drop_env()
        restore = Path(env["TABLE_RESTORE_DIR"]) / "department.sql"
        state = Path(self.env["OPSJOB_STATE_ROOT"])
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        present = lambda: (self.tmp / "tbl-present").read_text().strip() if (self.tmp / "tbl-present").exists() else "t"  # noqa: E731
        valid = lambda: (self.tmp / "tbl-valid").read_text().strip() if (self.tmp / "tbl-valid").exists() else "3"  # noqa: E731
        logins = lambda: [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]  # noqa: E731
        vm_sandbox.master(self.tmp, "192.168.133.31")
        # A quiet hour: the lookups barely read through the index. Refused before anything changes.
        env["FAKE_IDX_STEP"] = "0"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("too little now; try at a busier hour", err)
        env["FAKE_IDX_STEP"] = "50"
        # A long transaction: the drop would queue behind it. Refused.
        env["FAKE_LONG_XACTS"] = "1"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("1 sessions hold a transaction open longer than 30 s", err)
        del env["FAKE_LONG_XACTS"]
        # An empty table: nothing would be lost, nothing would fail. Refused.
        env["FAKE_DEPT_ROWS"] = "0"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("department is empty", err)
        del env["FAKE_DEPT_ROWS"]
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertIn("department holds 300 rows; 3 foreign keys point at it", err)
        self.assertRegex(err, r"reads through petition_receipt_no_key 50 in \d+ ms, \d+/min \(needs 60/min\)")
        self.assertFalse(logins())
        self.assertFalse(restore.exists())
        # A copy that is short of rows (or a dump that fails): the run refuses before the guard and before any login.
        for bad in ({"FAKE_DUMP_ROWS": "299"}, {"FAKE_DUMP_FAILS": "1"}):
            env.update(bad)
            rc, _, err = call("run")
            self.assertEqual(rc, 1)
            for key in bad:
                del env[key]
            self.assertFalse(logins())
            self.assertEqual(present(), "t")
            self.assertFalse(restore.exists())
            self.assertFalse((state / "tbl-department.fks").exists())
            self.assertFalse((state / "tbl-department.undo").exists())
        rc, _, err = call("run")
        self.assertEqual(rc, 0, err)
        self.assertTrue(logins()[0].startswith("login sysop@192.168.133.31 bind=192.168.122.21 tty=yes "), logins()[0])
        self.assertEqual((present(), valid()), ("f", "0"))
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-1],
                         f"sysop : TTY=pts/0 ; PWD={self.tmp / 'home'} ; USER=postgres ; COMMAND=psql -X -d petition -c "
                         "DROP TABLE department CASCADE")
        # The copy: the dump inside one transaction with the three keys added NOT VALID, then validated after it.
        text = restore.read_text()
        self.assertEqual(oct(restore.stat().st_mode & 0o777), "0o600")
        self.assertTrue(text.startswith("BEGIN;\nSET statement_timeout = 0;\n"))
        self.assertIn("COPY public.department (dept_id, name, parent_id) FROM stdin;", text)
        self.assertEqual(text.splitlines()[-7:], [
            "ALTER TABLE app_user ADD CONSTRAINT app_user_dept_id_fkey FOREIGN KEY (dept_id) REFERENCES department(dept_id) NOT VALID;",
            "ALTER TABLE petition ADD CONSTRAINT petition_dept_id_fkey FOREIGN KEY (dept_id) REFERENCES department(dept_id) NOT VALID;",
            "ALTER TABLE stats_dept_monthly ADD CONSTRAINT stats_dept_monthly_dept_id_fkey FOREIGN KEY (dept_id) REFERENCES department(dept_id) NOT VALID;",
            "COMMIT;",
            "ALTER TABLE app_user VALIDATE CONSTRAINT app_user_dept_id_fkey;",
            "ALTER TABLE petition VALIDATE CONSTRAINT petition_dept_id_fkey;",
            "ALTER TABLE stats_dept_monthly VALIDATE CONSTRAINT stats_dept_monthly_dept_id_fkey;"])
        self.assertIn("SELECT pg_catalog.set_config('search_path', 'public', false);", text)
        # The guard is armed before the change; it restores from the copy only while the table is gone and never names
        # the operator.
        undo = (state / "tbl-department.undo").read_text()
        self.assertIn(str(restore), undo)
        self.assertNotIn("sysop", undo)
        self.assertEqual(call("recovery")[0], 1)
        rc, _, err = call("preflight")  # the change is there: refused
        self.assertEqual(rc, 1)
        self.assertIn("the change is ours", err)
        self.assertEqual(call("run")[0], 1)  # idempotent: dropped already, the run refuses
        self.assertEqual(len(logins()), 1)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-1],
                         f"sysop : TTY=pts/0 ; PWD={self.tmp / 'home'} ; USER=postgres ; COMMAND=psql -X -q -v ON_ERROR_STOP=1 "
                         f"-d petition -f {restore}")
        self.assertEqual((present(), valid()), ("t", "3"))
        self.assertFalse(restore.exists())
        self.assertFalse((state / "tbl-department.fks").exists())
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)  # nothing left: no operator login
        self.assertEqual(len(logins()), 2)
        # Cleanup without the operator: root restores it from the copy.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "operator-down").touch()
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertIn("the executor takes the change back", err)
        self.assertEqual((present(), valid()), ("t", "3"))
        self.assertEqual(call("recovery")[0], 0)
        (self.tmp / "operator-down").unlink()
        # Self-recovery: dropped, the connection lost, the guard (root) restores it.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(node_guard_fakes.fire(self.env, "tbl-department", extra_env=env).returncode, 0)
        self.assertEqual((present(), valid()), ("t", "3"))
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)
        self.assertFalse(restore.exists())

    def test_s_table_drop_is_taken_back_from_the_catalog_and_the_copy(self) -> None:
        """vmdb.lock mode table-drop (F96-R), the cases the plain run and cleanup do not show: (1) a reboot of dbsvr01 during
        the run wipes the guard's files, yet the table stays gone (the catalog keeps it) and the copy and key list stay,
        so cleanup restores it and the run recovers; (2) the guard firing after the operator already restored it issues
        no restore; (3) a table back but its keys gone (a restore cut half way) counts as the change still there and root
        adds and validates them; (4) a copy and key list left over from an earlier run with the table there do not stop
        preflight from measuring, and the next run writes them anew; (5) a catalog psql cannot read keeps the guard armed:
        cleanup fails, recovery waits and the copy stays."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F96-R"]))
        env = self._table_drop_env()
        restore = Path(env["TABLE_RESTORE_DIR"]) / "department.sql"
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        present = lambda: (self.tmp / "tbl-present").read_text().strip() if (self.tmp / "tbl-present").exists() else "t"  # noqa: E731
        valid = lambda: (self.tmp / "tbl-valid").read_text().strip() if (self.tmp / "tbl-valid").exists() else "3"  # noqa: E731
        restores = lambda: [l for l in vm_sandbox.logged(self.tmp, "psql-log") if "CREATE TABLE public.department" in l]  # noqa: E731
        vm_sandbox.master(self.tmp, "192.168.133.31")
        state = Path(self.env["OPSJOB_STATE_ROOT"])
        # (1) The run lands, then a boot removes the guard's files; cleanup still restores the table from the copy.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(present(), "f")
        for name in ("tbl-department.undo", "tbl-department.unit"):
            (state / name).unlink(missing_ok=True)
        self.assertTrue(restore.exists() and (state / "tbl-department.fks").exists())
        self.assertEqual(call("recovery")[0], 1)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual((present(), valid()), ("t", "3"))
        self.assertEqual(call("recovery")[0], 0)
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        # (2) Dropped, then restored by hand before the guard fires: the guard reads the catalog and restores nothing.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "tbl-present").write_text("t\n")
        (self.tmp / "tbl-valid").write_text("3\n")
        before = len(restores())
        self.assertEqual(node_guard_fakes.fire(self.env, "tbl-department", extra_env=env).returncode, 0)
        self.assertEqual(restores()[before:], [])
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)
        # (3) The table is back but its keys are gone: still ours; root adds them NOT VALID and validates them.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "tbl-present").write_text("t\n")
        self.assertEqual(call("recovery")[0], 1)
        (self.tmp / "operator-down").touch()
        before = len(vm_sandbox.logged(self.tmp, "psql-log"))
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        (self.tmp / "operator-down").unlink()
        added = [l for l in vm_sandbox.logged(self.tmp, "psql-log")[before:] if "ADD CONSTRAINT" in l or "VALIDATE" in l]
        # (The fake keeps one count for the three keys: the first VALIDATE brings them all back.)
        self.assertTrue(added and added[0].endswith("NOT VALID") and "VALIDATE CONSTRAINT" in added[1], added)
        self.assertEqual([l for l in vm_sandbox.logged(self.tmp, "psql-log")[before:]
                          if "CREATE TABLE public.department" in l], [])
        self.assertEqual(valid(), "3")
        self.assertEqual(call("recovery")[0], 0)
        # (4) A copy and key list left over with the table there: preflight still measures and refuses a quiet hour.
        restore.write_text("stale\n")
        (state / "tbl-department.fks").write_text("petition|petition_dept_id_fkey|FOREIGN KEY (dept_id) REFERENCES department(dept_id)\n")
        env["FAKE_IDX_STEP"] = "0"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("try at a busier hour", err)
        env["FAKE_IDX_STEP"] = "50"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertEqual(call("run")[0], 0)
        self.assertIn("COPY public.department", restore.read_text())
        self.assertEqual(len((state / "tbl-department.fks").read_text().splitlines()), 3)
        self.assertEqual(present(), "f")
        # (5) The catalog cannot be read: cleanup keeps the guard armed, recovery waits, the copy stays; once readable it
        # comes back.
        env["FAKE_TBL_UNREADABLE"] = "1"
        self.assertNotEqual(call("cleanup")[0], 0)
        self.assertTrue((state / "tbl-department.undo").exists())
        self.assertTrue(restore.exists())
        self.assertEqual(call("recovery")[0], 1)
        del env["FAKE_TBL_UNREADABLE"]
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual((present(), valid()), ("t", "3"))
        self.assertFalse((state / "tbl-department.undo").exists())
        self.assertFalse(restore.exists())
        self.assertEqual(call("recovery")[0], 0)

    def test_s_table_drop_parameters(self) -> None:
        lock = self.module("vmdb.lock")
        contract = lock.CONTRACTS["F96-R"]
        self.assertEqual(lock.check_parameters(contract), ["department", "petition_receipt_no_key", "60", "15", "30"])
        # The other modes keep their parameters and arguments.
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F90-R"]),
                         ["petition", "category", "petition_type", "petition_receipt_no_key", "60", "15", "30"])
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F88-R"]), ["petition_history", "history_id", "100000", "60", "15", "95"])
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F89-R"]), ["petition_app", "2"])
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F81-R"]), ["petition", "petition_receipt_no_key", "120", "6", "560", "30"])
        drop = lambda **c: {**contract, **c}  # noqa: E731
        self.refused_because("vmdb.lock", drop(mode="table-truncate"), "mode must be one of")
        self.refused_because("vmdb.lock", drop(table="petition"), "table must be one of")
        self.refused_because("vmdb.lock", drop(table="department; DROP"), "table must be one of")
        self.refused_because("vmdb.lock", drop(probe_index="petition_created_idx"), "probe_index must be one of")
        self.refused_because("vmdb.lock", drop(min_reads_per_min=5), "min_reads_per_min must be an integer between 10")
        self.refused_because("vmdb.lock", drop(host="192.168.133.21", node="wassvr01"), "not a db VM")
        self.refused_because("vmdb.lock", {**drop(), "runtime_seconds": 300}, "parameters must be exactly")
        _, stdin = self.invocation("vmdb.lock", contract)
        self.assertIn(b"op_session", stdin)
        argv, stdin = lock.build_invocation(vm_sandbox.plan("vmdb.lock", "F96-R", contract), "run")
        for word in (b"F96", b"f96"):
            self.assertNotIn(word, stdin)
            self.assertNotIn(word.decode(), " ".join(argv))

    # ---------------------------------------------------------------- F96-H (vmdb.lock grant-reconcile)

    def _grant_env(self) -> dict:
        return {**self.env, "GRANT_PROBE_SECONDS": "1", "FAKE_IDX_STEP": "50"}

    def _grant_missing(self) -> str:
        path = self.tmp / "grant-missing"
        return path.read_text().strip() if path.exists() else "0"

    def test_s_grant_reconcile_goes_the_operator_way_and_grants_everything_back(self) -> None:
        """vmdb.lock mode grant-reconcile (F96-H): preflight refuses while the portal reads too little through the probe
        index, when the schema's tables are not the declared set, or when the role is not in the cluster; the operator logs
        in and, with sudo -u postgres psql, reconciles the role's table privileges in one command (the auth.log COMMAND line
        is the cause trace); cleanup has the operator grant everything back, root does what is left, and the guard does it
        when cleanup never comes."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F96-H"]))
        env = self._grant_env()
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        logins = lambda: [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]  # noqa: E731
        prefix = f"sysop : TTY=pts/0 ; PWD={self.tmp / 'home'} ; USER=postgres ; COMMAND=psql -X -d petition -c "
        # A quiet hour: the lookups barely read through the index. Refused before anything changes.
        env["FAKE_IDX_STEP"] = "0"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("the portal reads through petition_receipt_no_key too little now; try at a busier hour", err)
        env["FAKE_IDX_STEP"] = "50"
        # A table the declaration does not know would lose its privileges too. Refused.
        env["FAKE_GRANT_TABLES"] = "app_user batch_run department petition petition_answer petition_archive " \
                                   "petition_attachment petition_history petition_history_archive petition_note stats_dept_monthly"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("the tables of petition are not the declared set", err)
        del env["FAKE_GRANT_TABLES"]
        env["FAKE_GRANT_NO_ROLE"] = "1"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("role petition_app is not in the cluster", err)
        del env["FAKE_GRANT_NO_ROLE"]
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertIn("(needs 60/min)", err)
        self.assertFalse(logins())
        # Run needs the control connection.
        self.assertEqual(call("run")[0], 1)
        vm_sandbox.master(self.tmp, "192.168.133.31")
        rc, _, err = call("run")
        self.assertEqual(rc, 0, err)
        self.assertTrue(logins()[0].startswith("login sysop@192.168.133.31 bind=192.168.122.21 tty=yes "), logins()[0])
        self.assertEqual(self._grant_missing(), "34")
        # One command, one transaction: the revoke of every table and the grant of the declared tables, department left out.
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-1],
                         prefix + "REVOKE ALL ON ALL TABLES IN SCHEMA public FROM petition_app; GRANT SELECT, INSERT, "
                         "UPDATE, DELETE ON app_user, batch_run, petition, petition_answer, petition_archive, "
                         "petition_attachment, petition_history, petition_history_archive, stats_dept_monthly TO petition_app")
        # The guard is armed before the change; it grants everything back and never names the operator.
        undo = Path(self.env["OPSJOB_STATE_ROOT"]) / "grant-petition_app.undo"
        self.assertIn("GRANT\\ ALL\\ ON\\ ALL\\ TABLES\\ IN\\ SCHEMA\\ public\\ TO\\ petition_app", undo.read_text())
        self.assertNotIn("sysop", undo.read_text())
        self.assertEqual(call("recovery")[0], 1)
        rc, _, err = call("preflight")  # the change is there: refused
        self.assertEqual(rc, 1)
        self.assertIn("the change is ours", err)
        self.assertEqual(call("run")[0], 1)  # idempotent: a privilege is missing, the run refuses
        self.assertEqual(len(logins()), 1)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-1],
                         prefix + "GRANT ALL ON ALL TABLES IN SCHEMA public TO petition_app")
        self.assertEqual(self._grant_missing(), "0")
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)  # nothing left: no operator login
        self.assertEqual(len(logins()), 2)
        # Cleanup without the operator: root grants everything back.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "operator-down").touch()
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertIn("the executor takes the change back", err)
        self.assertEqual(self._grant_missing(), "0")
        self.assertEqual(call("recovery")[0], 0)
        (self.tmp / "operator-down").unlink()
        # Self-recovery: the change in, the connection lost, the guard (root) grants everything back.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(node_guard_fakes.fire(self.env, "grant-petition_app", extra_env=env).returncode, 0)
        self.assertEqual(self._grant_missing(), "0")
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)

    def test_s_grant_reconcile_is_taken_back_from_the_catalog_not_the_files(self) -> None:
        """vmdb.lock mode grant-reconcile (F96-H), the cases the plain run and cleanup do not show: (1) a reboot of dbsvr01
        during the run wipes the guard's files, yet the privileges are still missing (the catalog keeps them), so cleanup
        grants them back and the run recovers; (2) the guard firing after the operator already granted them back issues no
        GRANT; (3) guard files left over from an earlier run with every privilege held do not stop preflight from
        measuring, and the next run arms anew; (4) a catalog psql cannot read keeps the guard armed: cleanup fails and
        recovery waits."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F96-H"]))
        env = self._grant_env()
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        grants = lambda: [l for l in vm_sandbox.logged(self.tmp, "psql-log") if "|GRANT ALL ON ALL TABLES" in l]  # noqa: E731
        vm_sandbox.master(self.tmp, "192.168.133.31")
        state = Path(self.env["OPSJOB_STATE_ROOT"])
        # (1) The run lands, then a boot removes the guard's files; cleanup still grants everything back.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(self._grant_missing(), "34")
        for name in ("grant-petition_app.undo", "grant-petition_app.unit"):
            (state / name).unlink(missing_ok=True)
        self.assertEqual(call("recovery")[0], 1)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self._grant_missing(), "0")
        self.assertEqual(call("recovery")[0], 0)
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        # (2) Reconciled, then granted back by hand before the guard fires: the guard reads the catalog and grants nothing.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "grant-missing").write_text("0\n")
        before = len(grants())
        self.assertEqual(node_guard_fakes.fire(self.env, "grant-petition_app", extra_env=env).returncode, 0)
        self.assertEqual(grants()[before:], [])
        self.assertEqual(self._grant_missing(), "0")
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)
        # (3) Guard files left over with every privilege held: preflight still measures and refuses a quiet hour.
        (state / "grant-petition_app.undo").write_text("#!/bin/bash\nexit 0\n")
        env["FAKE_IDX_STEP"] = "0"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("too little now; try at a busier hour", err)
        env["FAKE_IDX_STEP"] = "50"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertEqual(call("run")[0], 0)
        self.assertIn("GRANT\\ ALL\\ ON\\ ALL\\ TABLES", (state / "grant-petition_app.undo").read_text())
        self.assertEqual(self._grant_missing(), "34")
        # (4) The catalog cannot be read: cleanup keeps the guard armed and recovery waits; once readable it goes back.
        env["FAKE_GRANT_UNREADABLE"] = "1"
        self.assertNotEqual(call("cleanup")[0], 0)
        self.assertTrue((state / "grant-petition_app.undo").exists())
        self.assertEqual(call("recovery")[0], 1)
        del env["FAKE_GRANT_UNREADABLE"]
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self._grant_missing(), "0")
        self.assertFalse((state / "grant-petition_app.undo").exists())
        self.assertEqual(call("recovery")[0], 0)

    def test_s_grant_reconcile_parameters(self) -> None:
        lock = self.module("vmdb.lock")
        contract = lock.CONTRACTS["F96-H"]
        self.assertEqual(lock.check_parameters(contract),
                         ["petition_app", "department", "app_user batch_run department petition petition_answer "
                          "petition_archive petition_attachment petition_history petition_history_archive "
                          "stats_dept_monthly", "petition_receipt_no_key", "60", "15"])
        # The other modes keep their parameters and arguments.
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F96-R"]), ["department", "petition_receipt_no_key", "60", "15", "30"])
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F89-R"]), ["petition_app", "2"])
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F88-R"]), ["petition_history", "history_id", "100000", "60", "15", "95"])
        grant = lambda **c: {**contract, **c}  # noqa: E731
        self.refused_because("vmdb.lock", grant(mode="grant-revoke"), "mode must be one of")
        self.refused_because("vmdb.lock", grant(role="postgres"), "role must be one of")
        self.refused_because("vmdb.lock", grant(role="petition_app; DROP"), "role must be one of")
        self.refused_because("vmdb.lock", grant(leave_out="petition"), "leave_out must be one of")
        self.refused_because("vmdb.lock", grant(leave_out="department; DROP"), "leave_out must be one of")
        self.refused_because("vmdb.lock", grant(probe_index="petition_created_idx"), "probe_index must be one of")
        self.refused_because("vmdb.lock", grant(min_reads_per_min=5), "min_reads_per_min must be an integer between 10")
        self.refused_because("vmdb.lock", grant(host="192.168.133.21", node="wassvr01"), "not a db VM")
        self.refused_because("vmdb.lock", {**grant(), "runtime_seconds": 300}, "parameters must be exactly")
        _, stdin = self.invocation("vmdb.lock", contract)
        self.assertIn(b"op_session", stdin)
        self.assertIn(b"has_table_privilege", stdin)
        argv, stdin = lock.build_invocation(vm_sandbox.plan("vmdb.lock", "F96-H", contract), "run")
        for word in (b"F96", b"f96"):
            self.assertNotIn(word, stdin)
            self.assertNotIn(word.decode(), " ".join(argv))

    # ---------------------------------------------------------------- F97-R (vmdb.lock backfill-cancel)

    def test_backfill_cancel_goes_the_operator_way_and_moves_the_table_back(self) -> None:
        """vmdb.lock mode backfill-cancel (F97-R): preflight refuses while the portal writes too little to the table or a
        long transaction is open; the operator logs in and, with sudo -u postgres psql, builds the shadow table, its index
        and a first batch of rows, then moves the live table to the hold name (the auth.log COMMAND lines are the cause
        trace). Cleanup has the operator move the table back and drop the shadow, root does what is left, and the guard
        does it when cleanup never comes."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F97-R"]))
        env = {**self.env, "BACKFILL_PROBE_SECONDS": "1", "FAKE_WRITE_STEP": "20"}
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        names = lambda: (self.tmp / "bf-names").read_text().strip() if (self.tmp / "bf-names").exists() else "1|0|0"  # noqa: E731
        logins = lambda: [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]  # noqa: E731
        prefix = f"sysop : TTY=pts/0 ; PWD={self.tmp / 'home'} ; USER=postgres ; COMMAND=psql -X -d petition -c "
        # A quiet hour: the portal barely writes. Refused before anything changes.
        env["FAKE_WRITE_STEP"] = "0"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("the portal writes too little to petition_history now; try at a busier hour", err)
        env["FAKE_WRITE_STEP"] = "20"
        # A long transaction: the rename would queue behind it and stop every statement on the table. Refused.
        env["FAKE_LONG_XACTS"] = "1"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("1 sessions hold a transaction open longer than 30 s", err)
        del env["FAKE_LONG_XACTS"]
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertRegex(err, r"petition_history alone, writes to it 20 in \d+ ms, \d+/min \(needs 60/min\)")
        self.assertFalse(logins())
        # Run needs the control connection.
        self.assertEqual(call("run")[0], 1)
        vm_sandbox.master(self.tmp, "192.168.127.41")
        rc, _, err = call("run")
        self.assertEqual(rc, 0, err)
        self.assertTrue(logins()[0].startswith("login sysop@192.168.127.41 bind=192.168.122.21 tty=yes "), logins()[0])
        self.assertEqual(names(), "0|1|1")
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-4:], [
            prefix + "CREATE TABLE _petition_history_new (LIKE petition_history INCLUDING ALL)",
            prefix + "CREATE INDEX ON _petition_history_new (actor_id, created_at)",
            prefix + "INSERT INTO _petition_history_new SELECT * FROM petition_history ORDER BY 1 LIMIT 100000",
            prefix + "ALTER TABLE petition_history RENAME TO _petition_history_old"])
        # The guard is armed before the change; it moves the table back only while the hold stands alone and never names
        # the operator.
        undo = (Path(self.env["OPSJOB_STATE_ROOT"]) / "bf-petition_history.undo").read_text()
        self.assertIn("RENAME TO $table", undo)
        self.assertIn("DROP TABLE $shadow", undo)
        self.assertNotIn("sysop", undo)
        self.assertEqual(call("recovery")[0], 1)
        rc, _, err = call("preflight")  # the change is there: refused
        self.assertEqual(rc, 1)
        self.assertIn("the change is ours", err)
        self.assertEqual(call("run")[0], 1)  # idempotent: moved already, the run refuses
        self.assertEqual(len(logins()), 1)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-2:], [
            prefix + "ALTER TABLE _petition_history_old RENAME TO petition_history",
            prefix + "DROP TABLE _petition_history_new"])
        self.assertEqual(names(), "1|0|0")
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)  # nothing left: no operator login
        self.assertEqual(len(logins()), 2)
        # Cleanup without the operator: root moves it back and drops the shadow.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "operator-down").touch()
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertIn("the executor takes the change back", err)
        self.assertEqual(names(), "1|0|0")
        self.assertEqual(call("recovery")[0], 0)
        (self.tmp / "operator-down").unlink()
        # Self-recovery: moved, the connection lost, the guard (root) moves it back and drops the shadow.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(node_guard_fakes.fire(self.env, "bf-petition_history", extra_env=env).returncode, 0)
        self.assertEqual(names(), "1|0|0")
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)

    def test_backfill_cancel_is_taken_back_from_the_catalog(self) -> None:
        """vmdb.lock mode backfill-cancel (F97-R), the cases the plain run and cleanup do not show: (1) a reboot of db01
        during the run wipes the guard's files, yet the catalog keeps the hold name, so cleanup moves the table back and
        the run recovers; (2) the guard firing after the operator already put it back issues no rename and no drop;
        (3) guard files left over from an earlier run with the names as installed do not stop preflight from measuring,
        and the next run arms anew; (4) a shadow left beside the live table (an operator session cut before the rename)
        is not the change landing: preflight and recovery refuse it and cleanup drops it as root without an operator
        login; (5) a catalog psql cannot read keeps the guard armed: cleanup fails and recovery waits; (6) a rename still
        waiting for its lock (its client gone, review 13a) is the change on its way: preflight and recovery refuse it,
        cleanup and the guard end it (pg_terminate_backend) before they read and repair the names, so it cannot land
        after the guard is gone, and a waiting rename that will not end keeps the guard armed."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F97-R"]))
        env = {**self.env, "BACKFILL_PROBE_SECONDS": "1", "FAKE_WRITE_STEP": "20"}
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        names = lambda: (self.tmp / "bf-names").read_text().strip() if (self.tmp / "bf-names").exists() else "1|0|0"  # noqa: E731
        changes = lambda: [l for l in vm_sandbox.logged(self.tmp, "psql-log")  # noqa: E731
                           if l.split("|", 1)[1].startswith(("ALTER TABLE", "DROP TABLE"))]
        logins = lambda: [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]  # noqa: E731
        vm_sandbox.master(self.tmp, "192.168.127.41")
        state = Path(self.env["OPSJOB_STATE_ROOT"])
        job = "bf-petition_history"
        # (1) The run lands, then a boot removes the guard's files; the catalog still holds the hold name.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(names(), "0|1|1")
        for name in (f"{job}.undo", f"{job}.unit"):
            (state / name).unlink(missing_ok=True)
        self.assertEqual(call("recovery")[0], 1)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(names(), "1|0|0")
        self.assertEqual(call("recovery")[0], 0)
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        # (2) Moved, then put back by hand before the guard fires: the guard reads the catalog and changes nothing.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "bf-names").write_text("1|0|0\n")
        before = len(changes())
        self.assertEqual(node_guard_fakes.fire(self.env, job, extra_env=env).returncode, 0)
        self.assertEqual(changes()[before:], [])
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)
        # (3) Guard files left over with the names as installed: preflight still measures and refuses a quiet hour.
        (state / f"{job}.undo").write_text("#!/bin/bash\nexit 0\n")
        env["FAKE_WRITE_STEP"] = "0"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("try at a busier hour", err)
        env["FAKE_WRITE_STEP"] = "20"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertEqual(call("run")[0], 0)
        self.assertIn("RENAME TO $table", (state / f"{job}.undo").read_text())
        self.assertEqual(names(), "0|1|1")
        self.assertEqual(call("cleanup")[0], 0)
        self.assertEqual(names(), "1|0|0")
        # (4) A shadow left beside the live table: not as installed (preflight refuses) and not landed (recovery waits);
        # cleanup has nothing for the operator and root drops the shadow.
        (self.tmp / "bf-names").write_text("1|0|1\n")
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("the change is shadow-left", err)
        self.assertEqual(call("recovery")[0], 1)
        before = len(logins())
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(logins()), before)
        self.assertEqual(names(), "1|0|0")
        self.assertEqual(changes()[-1].split("|", 1)[1], "DROP TABLE _petition_history_new")
        self.assertEqual(call("recovery")[0], 0)
        # (5) The catalog cannot be read: cleanup keeps the guard armed and recovery waits; once readable it goes back.
        self.assertEqual(call("run")[0], 0)
        env["FAKE_BF_UNREADABLE"] = "1"
        self.assertNotEqual(call("cleanup")[0], 0)
        self.assertTrue((state / f"{job}.undo").exists())
        self.assertEqual(call("recovery")[0], 1)
        del env["FAKE_BF_UNREADABLE"]
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(names(), "1|0|0")
        self.assertFalse((state / f"{job}.undo").exists())
        self.assertEqual(call("recovery")[0], 0)
        # (6) The operator's rename waits for its lock behind a long transaction and its session ends: the shadow stands
        # beside the live table and one backend still waits to rename it.
        pending = self.tmp / "bf-pending"
        terminations = lambda: [l for l in vm_sandbox.logged(self.tmp, "psql-log") if "pg_terminate_backend" in l]  # noqa: E731
        (self.tmp / "bf-names").write_text("1|0|1\n")
        pending.write_text("1\n")
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("the change is ours", err)
        self.assertEqual(call("recovery")[0], 1)
        before = len(vm_sandbox.logged(self.tmp, "psql-log"))
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(pending.read_text().strip(), "0")
        self.assertEqual(names(), "1|0|0")
        after = vm_sandbox.logged(self.tmp, "psql-log")[before:]
        # The operator drops the shadow (no lock on the live table); root ends the waiting rename before it disarms.
        self.assertEqual(sum("pg_terminate_backend" in l for l in after), 1)
        self.assertIn("|DROP TABLE _petition_history_new", after)
        self.assertNotIn("|ALTER TABLE petition_history RENAME TO _petition_history_old", after)
        self.assertEqual(call("recovery")[0], 0)
        # The same with the guard: armed by a run, then the rename waits again; the guard ends it and repairs the names.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "bf-names").write_text("1|0|1\n")
        pending.write_text("1\n")
        before = len(terminations())
        self.assertEqual(node_guard_fakes.fire(self.env, job, extra_env=env).returncode, 0)
        self.assertEqual(len(terminations()), before + 1)
        self.assertEqual((pending.read_text().strip(), names()), ("0", "1|0|0"))
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)
        # A waiting rename that will not end: cleanup fails and keeps the guard armed, recovery waits.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "bf-names").write_text("1|0|1\n")
        pending.write_text("1\n")
        env["FAKE_BF_PENDING_STAYS"] = "1"
        self.assertNotEqual(call("cleanup")[0], 0)
        self.assertTrue((state / f"{job}.undo").exists())
        self.assertEqual(call("recovery")[0], 1)
        del env["FAKE_BF_PENDING_STAYS"]
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual((pending.read_text().strip(), names()), ("0", "1|0|0"))
        self.assertFalse((state / f"{job}.undo").exists())
        self.assertEqual(call("recovery")[0], 0)

    def test_backfill_cancel_parameters(self) -> None:
        lock = self.module("vmdb.lock")
        contract = lock.CONTRACTS["F97-R"]
        self.assertEqual(lock.check_parameters(contract), ["petition_history", "actor_id, created_at", "100000", "60", "15", "30"])
        # The other modes keep their parameters and arguments.
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F96-R"]), ["department", "petition_receipt_no_key", "60", "15", "30"])
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F38-P"]), ["default_transaction_read_only", "petition_history", "60", "15"])
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F90-R"]),
                         ["petition", "category", "petition_type", "petition_receipt_no_key", "60", "15", "30"])
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F88-R"]), ["petition_history", "history_id", "100000", "60", "15", "95"])
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F89-R"]), ["petition_app", "2"])
        for change in ({"mode": "backfill"}, {"table": "petition"}, {"table": "petition_history; DROP"},
                       {"index_columns": "note"}, {"index_columns": "actor_id, created_at); DROP TABLE petition; --"},
                       {"copy_rows": 999}, {"copy_rows": 500001}, {"copy_rows": "100000"}, {"min_writes_per_min": 5},
                       {"min_writes_per_min": 3001}, {"host": "192.168.127.31", "node": "was01"}, {"runtime_seconds": 300}):
            with self.subTest(change=change):
                with self.assertRaises(ExecutorError):
                    lock.check_parameters(dict(contract, **change))
        # Nothing on the VM names the scenario (design principle 8): the run's stdin and arguments carry no scenario id.
        argv, stdin = lock.build_invocation(vm_sandbox.plan("vmdb.lock", "F97-R", contract), "run")
        for word in (b"F97", b"f97"):
            self.assertNotIn(word, stdin)
            self.assertNotIn(word.decode(), " ".join(argv))
        self.assertIn(b"op_session", stdin)
        self.assertIn(b"to_regclass", stdin)

    # ---------------------------------------------------------------- operator DDL waiting for its lock (F81-R, F90-R, F96-R)

    def _ddl_case(self, scenario: str) -> dict:
        """What the lock-wait cases need per mode: params, env, the node program, whether the change landed, the job."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS[scenario]))
        flag = lambda name, default: (self.tmp / name).read_text().strip() if (self.tmp / name).exists() else default  # noqa: E731
        if scenario == "F90-R":
            env = {**self.env, "COLUMN_PROBE_SECONDS": "1", "FAKE_IDX_STEP": "50"}
            body, job, landed = lock.db.COLUMN_BODY, "col-petition-category", lambda: flag("col-state", "1|0") == "0|1"
            files = []
        elif scenario == "F96-R":
            env = self._table_drop_env()
            body, job, landed = lock.db.TABLE_DROP_BODY, "tbl-department", lambda: flag("tbl-present", "t") == "f"
            files = [Path(env["TABLE_RESTORE_DIR"]) / "department.sql", Path(self.env["OPSJOB_STATE_ROOT"]) / "tbl-department.fks"]
        else:
            # DB_CORES 0: the load floor is empty, so the probe passes at any read rate (the audit harness did the same).
            env = {**self.env, "DB_CORES": "0", "FAKE_IDX_STEP": "0", "FAKE_SCAN_SECONDS": "0.01"}
            body, job, landed = lock.db.DDL_BODY, "ddl-petition_receipt_no_key", lambda: flag("index-present", "1") == "0"
            files = [Path(self.env["OPSJOB_STATE_ROOT"]) / "ddl-petition_receipt_no_key.sql"]
        env["OP_DDL_END_SECONDS"] = "2"
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        program = lock.vm.node_program(body)
        node = lambda act: vm_sandbox.node_call(program, [act, *lock.check_parameters(params)], env)  # noqa: E731
        return {"lock": lock, "params": params, "env": env, "call": call, "node": node, "landed": landed, "job": job,
                "files": files, "undo": Path(self.env["OPSJOB_STATE_ROOT"]) / f"{job}.undo"}

    def _wait_for(self, what, seconds: float = 20) -> None:
        deadline = time.monotonic() + seconds
        while not what():
            if time.monotonic() > deadline:
                self.fail("timed out")
            time.sleep(0.05)

    def _end_ddl_backend(self) -> None:
        """Whatever fake backend is left: the blocker goes away and the backend (its own session) is killed."""
        (self.tmp / "ddl-blocker").unlink(missing_ok=True)
        pid = self.tmp / "ddl-backend.pid"
        if pid.exists():
            try:
                os.killpg(int(pid.read_text()), signal.SIGKILL)
            except (ProcessLookupError, ValueError, PermissionError):
                pass

    def _arm_and_wait(self, c: dict) -> None:
        """The run's node side arms the guard and prints the operator's line; the operator types it behind a transaction
        that holds the table, then the session ends (the client is killed) while the server backend keeps waiting."""
        armed = c["node"]("arm")
        self.assertEqual(armed.returncode, 0, armed.stderr.decode())
        line = armed.stdout.decode().strip()
        self.assertTrue(line.startswith("sudo -u postgres psql -X -d petition -c "), line)
        (self.tmp / "ddl-blocker").touch()
        self.addCleanup(self._end_ddl_backend)
        client = subprocess.Popen(["bash", "-c", line], env=c["env"], start_new_session=True,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._wait_for(lambda: (self.tmp / "ddl-waiting").exists())
        os.killpg(client.pid, signal.SIGKILL)
        client.wait(timeout=10)
        time.sleep(0.3)
        self.assertTrue((self.tmp / "ddl-waiting").exists(), "the server backend must outlive its client")
        self.assertFalse(c["landed"]())

    def _blocker_ends_and_nothing_lands(self, c: dict) -> None:
        (self.tmp / "ddl-blocker").unlink()
        time.sleep(0.5)
        self.assertFalse(c["landed"](), "the waiting statement committed after the take-back")
        self.assertEqual((self.tmp / "ddl-done").read_text().strip(), "terminated")
        self.assertFalse((self.tmp / "ddl-waiting").exists())

    def _ddl_waiting_cases(self, scenario: str) -> None:
        """Audit lockwait 2026-12-10: the operator's DDL waits for its lock behind a transaction that holds the table and
        the run ends meanwhile. (1) The operator session reaches its limit: the run fails, its own cleanup ends the waiting
        backend before it reads the catalog, and when the transaction ends nothing lands. (2) The run is stopped (abort)
        with the statement waiting: state counts it as the change (preflight refuses, recovery waits), the runner's
        cleanup has no operator line to type (the catalog is as installed) and root ends it; the files the take-back
        needs go only after. (3) The guard fires while it waits: its undo ends it first. (4) A backend that outlives
        pg_terminate_backend: cleanup fails, the guard stays armed, recovery waits and the files stay; once it is gone
        cleanup succeeds. (5) A reboot while it waits (the server ends the backend, nothing commits; boot removes the guard
        and its boot files): cleanup and recovery see the installed state."""
        c = self._ddl_case(scenario)
        call, env, landed = c["call"], c["env"], c["landed"]
        logins = lambda: [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]  # noqa: E731
        vm_sandbox.master(self.tmp, "192.168.133.31")
        # (1) The operator session ends at its limit (300 s on the VM, 3 s here) with the statement still waiting.
        (self.tmp / "ddl-blocker").touch()
        self.addCleanup(self._end_ddl_backend)
        env["FAKE_PTY_LIMIT"] = "3"
        rc, _, err = call("run")
        del env["FAKE_PTY_LIMIT"]
        self.assertEqual(rc, 1)
        self.assertIn("the operator session failed; undoing", err)
        self.assertEqual(len(logins()), 1)
        self.assertGreaterEqual(int((self.tmp / "ddl-terminated").read_text()), 1)
        self.assertFalse(c["undo"].exists(), "the take-back saw the statement gone and disarmed")
        self._blocker_ends_and_nothing_lands(c)
        for path in c["files"]:
            self.assertFalse(path.exists(), path)
        self.assertEqual(call("recovery")[0], 0)
        # (2) Stopped while the statement waits: it is the change until root ends it.
        self._arm_and_wait(c)
        self.assertEqual(c["node"]("state").stdout.decode().strip(), "ours")
        self.assertEqual(call("recovery")[0], 1)
        before = len(vm_sandbox.logged(self.tmp, "psql-log"))
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("the change is ours: 1 statements of it still wait for their lock", err)
        # Refused first of all: nothing that would queue behind the waiting statement's lock request was read.
        read = vm_sandbox.logged(self.tmp, "psql-log")[before:]
        self.assertFalse([l for l in read if "idx_scan" in l or "enable_indexscan" in l or "FROM department" in l
                          or "FROM pg_attribute" in l or "indisvalid" in l], read)
        for path in c["files"]:
            self.assertTrue(path.exists(), path)
        before = len(logins())
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(logins()), before, "nothing for the operator to type: the catalog is as installed")
        self.assertTrue((self.tmp / "ddl-terminate").exists())
        self.assertFalse(c["undo"].exists())
        for path in c["files"]:
            self.assertFalse(path.exists(), path)
        self._blocker_ends_and_nothing_lands(c)
        self.assertEqual(call("recovery")[0], 0)
        # (3) The guard fires while the statement waits: its undo ends it before it reads the catalog.
        self._arm_and_wait(c)
        fired = node_guard_fakes.fire(self.env, c["job"], extra_env=env)
        self.assertEqual(fired.returncode, 0, fired.stderr)
        self.assertFalse(c["undo"].exists())
        self._blocker_ends_and_nothing_lands(c)
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)
        for path in c["files"]:
            self.assertFalse(path.exists(), path)
        # (4) A backend that outlives pg_terminate_backend: cleanup fails and keeps everything; then it goes.
        (self.tmp / "ddl-stuck").touch()
        self._arm_and_wait(c)
        rc, _, err = call("cleanup")
        self.assertNotEqual(rc, 0)
        self.assertIn("a waiting statement is still there after 2s", err)
        self.assertTrue(c["undo"].exists())
        for path in c["files"]:
            self.assertTrue(path.exists(), path)
        self.assertEqual(call("recovery")[0], 1)
        fired = node_guard_fakes.fire(self.env, c["job"], extra_env=env)
        self.assertNotEqual(fired.returncode, 0, "the guard's undo stops while the statement is still there")
        self.assertIn("a waiting statement is still there after 2s", fired.stderr.decode())
        self.assertTrue(c["undo"].exists())
        self.assertFalse(landed())
        (self.tmp / "ddl-stuck").unlink()
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self._blocker_ends_and_nothing_lands(c)
        self.assertEqual(call("recovery")[0], 0)
        # (5) A reboot while the statement waits: the server ends it (nothing commits) and boot removes the guard's
        # files and its boot files; what is left reads as installed.
        self._arm_and_wait(c)
        os.killpg(int((self.tmp / "ddl-backend.pid").read_text()), signal.SIGKILL)
        (self.tmp / "ddl-waiting").unlink()
        self._boot()
        (self.tmp / "ddl-blocker").unlink()
        self.assertFalse(landed())
        self.assertEqual(c["node"]("state").stdout.decode().strip(), "default")
        self.assertEqual(call("recovery")[0], 0)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        for path in c["files"]:
            self.assertFalse(path.exists(), path)

    def _boot(self) -> None:
        """systemd-tmpfiles --boot: every r! rule of the guard's boot files removes its path."""
        rules = Path(self.env["OPSJOB_TMPFILES_DIR"])
        for conf in sorted(rules.glob("*.conf")) if rules.exists() else []:
            for line in conf.read_text().splitlines():
                if line.startswith("r! "):
                    Path(line[3:]).unlink(missing_ok=True)

    def test_s_column_rename_waiting_for_its_lock_is_ended_by_every_take_back(self) -> None:
        self._ddl_waiting_cases("F90-R")

    def test_s_table_drop_waiting_for_its_locks_is_ended_by_every_take_back(self) -> None:
        self._ddl_waiting_cases("F96-R")

    def test_s_index_drop_waiting_for_its_lock_is_ended_by_every_take_back(self) -> None:
        self._ddl_waiting_cases("F81-R")

    def test_s_index_drop_survives_a_reboot_and_preflight_refuses_a_long_transaction(self) -> None:
        """vmdb.lock mode drop-index (F81-R) since the lock-wait fix: (1) the saved definition is not a boot file, so a
        drop that landed before a reboot of dbsvr01 is still built again by cleanup (it used to be wiped with the guard's
        files, leaving the state missing and nothing to build from); (2) a definition left over from an earlier run with
        the index there does not stop preflight, and the next run writes it anew; (3) preflight refuses, after its probe,
        while a client session holds a transaction open for long, but not for an autovacuum worker."""
        c = self._ddl_case("F81-R")
        call, env, landed = c["call"], c["env"], c["landed"]
        deffile = c["files"][0]
        vm_sandbox.master(self.tmp, "192.168.133.31")
        # (1) Dropped, then a reboot: the boot rules remove the guard's files but not the definition.
        rc, _, err = call("run")
        self.assertEqual(rc, 0, err)
        self.assertTrue(landed())
        self.assertNotIn(str(deffile), "".join(p.read_text() for p in Path(self.env["OPSJOB_TMPFILES_DIR"]).glob("*.conf")))
        self._boot()
        self.assertFalse(c["undo"].exists())
        self.assertTrue(deffile.exists())
        self.assertEqual(c["node"]("state").stdout.decode().strip(), "ours")
        self.assertEqual(call("recovery")[0], 1)
        (self.tmp / "operator-down").touch()
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        (self.tmp / "operator-down").unlink()
        self.assertFalse(landed())
        self.assertFalse(deffile.exists())
        self.assertEqual(call("recovery")[0], 0)
        # (2) A definition left over with the index there: installed, preflight passes, the next run writes it anew.
        deffile.write_text("stale\n")
        self.assertEqual(c["node"]("state").stdout.decode().strip(), "default")
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        rc, _, err = call("run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(deffile.read_text().strip(), "ALTER TABLE petition ADD CONSTRAINT petition_receipt_no_key UNIQUE (receipt_no)")
        self.assertEqual(call("cleanup")[0], 0)
        self.assertFalse(landed())
        # (3) A long transaction refuses, after the probe; an autovacuum worker's does not.
        env["FAKE_LONG_XACTS"] = "1"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("1 sessions hold a transaction open longer than 30 s (or a lock on its tables for over 5 s); the change would queue behind them", err)
        self.assertIn("reads 0 a minute, at most 560", err)  # the probe ran first
        del env["FAKE_LONG_XACTS"]
        env["FAKE_AUTOVACUUM_XACTS"] = "1"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)

    def test_long_transaction_preflights_leave_autovacuum_out(self) -> None:
        """The long-transaction check of column-rename (F90-R), table-drop (F96-R), drop-index (F81-R) and
        migration-queue (F92-R) counts client backends and anti-wraparound autovacuum workers (audit lockwait, addition
        1: a petition autovacuum of 98 s refused F90-R locally; review fix05: an anti-wraparound one does not give way to
        an ACCESS EXCLUSIVE request, so it still counts). An ordinary autovacuum worker gives way by itself. F92-R's own
        query got the same filter; its other behaviour is unchanged. The three operator DDL modes also refuse a younger
        transaction that has held a lock on the change's tables for more than 5 s (2026-12-11)."""
        lock = self.module("vmdb.lock")
        for scenario in ("F90-R", "F96-R", "F81-R", "F92-R"):
            _, stdin = self.invocation("vmdb.lock", lock.CONTRACTS[scenario])
            queries = re.findall(rb"[^\n]*xact_start < now\(\)[^\n]*", stdin)
            self.assertTrue(queries, scenario)
            blockers = re.search(rb'op_ddl_blockers="([^"]*)"', stdin)
            for q in queries:
                if b"$op_ddl_blockers" in q:  # the shared helper's filter
                    self.assertIsNotNone(blockers, scenario)
                    q = blockers.group(1)
                self.assertIn(b"backend_type = 'client backend'", q, scenario)
                self.assertIn(b"(to prevent wraparound)", q, scenario)
        vm_sandbox.master(self.tmp, "192.168.133.31")
        cases = {
            "F90-R": {"COLUMN_PROBE_SECONDS": "1", "FAKE_IDX_STEP": "50"},
            "F96-R": {k: v for k, v in self._table_drop_env().items() if k not in self.env},
            "F81-R": {"DB_CORES": "0", "FAKE_IDX_STEP": "0", "FAKE_SCAN_SECONDS": "0.01"},
            "F92-R": {"QUEUE_PROBE_SECONDS": "1", "FAKE_SCAN_STEP": "50", "PG_EXPORT_DIR": str(self.tmp)},
        }
        for scenario, extra in cases.items():
            preflight = lambda env: vm_sandbox.runner_call(lock, "vmdb.lock", lock.CONTRACTS[scenario], "preflight", env)  # noqa: E731
            env = {**self.env, **extra, "FAKE_AUTOVACUUM_XACTS": "1"}
            rc, _, err = preflight(env)
            self.assertEqual(rc, 0, f"{scenario}: {err}")
            for key, said in (("FAKE_LONG_XACTS", "1 sessions hold a transaction open longer than 30 s"),
                              ("FAKE_WRAPAROUND_XACTS", "1 sessions hold a transaction open longer than 30 s")):
                rc, _, err = preflight({**env, key: "1"})
                self.assertEqual(rc, 1, f"{scenario} {key}")
                self.assertIn(said, err, f"{scenario} {key}")
            # A count psql cannot read refuses the run in the three operator DDL modes (review fix05b: fail closed);
            # F92-R keeps its own query as before.
            if scenario != "F92-R":
                rc, _, err = preflight({**env, "FAKE_XACTS_UNREADABLE": "1"})
                self.assertEqual(rc, 1, scenario)
                self.assertIn("cannot read pg_stat_activity", err, scenario)
            rc, _, err = preflight({**env, "FAKE_LOCK_HOLDERS": "1"})
            if scenario == "F92-R":
                self.assertEqual(rc, 0, f"{scenario}: {err}")  # its own query, without the lock holders
            else:
                self.assertEqual(rc, 1, scenario)
                self.assertIn("1 sessions have held a lock on the change's tables for more than 5 s", err, scenario)
        # The tables whose locks count: the table itself, and for table-drop the tables whose keys point at it.
        functions = lock.db.OP_DDL_WAIT_FUNCTIONS.decode()
        done = subprocess.run(["bash", "-c", functions + "\ntable=department; op_ddl_relations; echo; op_ddl_referencing=1; op_ddl_relations"],
                              capture_output=True, text=True, timeout=10)
        self.assertEqual(done.stdout.splitlines(), [
            "SELECT to_regclass('public.department')",
            "SELECT to_regclass('public.department') UNION SELECT c.conrelid FROM pg_constraint c WHERE c.contype = 'f' "
            "AND c.confrelid = to_regclass('public.department')"])

    def test_operator_ddl_with_an_unreadable_activity_view_stays_the_change(self) -> None:
        """Review fix05: when psql cannot read pg_stat_activity the three modes count the change as still there. State
        says ours and preflight refuses before it measures; on a landed change the operator's undo runs, but root's
        take-back cannot see whether a statement still waits, so cleanup fails and the guard stays armed; once readable
        cleanup ends it and recovery passes."""
        vm_sandbox.master(self.tmp, "192.168.133.31")
        for scenario in ("F90-R", "F96-R", "F81-R"):
            with self.subTest(scenario=scenario):
                c = self._ddl_case(scenario)
                call, env = c["call"], c["env"]
                env["FAKE_DDL_ACTIVITY_UNREADABLE"] = "1"
                self.assertEqual(c["node"]("state").stdout.decode().strip(), "ours")
                self.assertEqual(call("recovery")[0], 1)
                rc, _, err = call("preflight")
                self.assertEqual(rc, 1)
                self.assertIn("cannot read pg_stat_activity", err)
                del env["FAKE_DDL_ACTIVITY_UNREADABLE"]
                rc, _, err = call("run")
                self.assertEqual(rc, 0, err)
                self.assertTrue(c["landed"]())
                env["FAKE_DDL_ACTIVITY_UNREADABLE"] = "1"
                self.assertNotEqual(call("cleanup")[0], 0)
                self.assertTrue(c["undo"].exists())
                self.assertEqual(call("recovery")[0], 1)
                del env["FAKE_DDL_ACTIVITY_UNREADABLE"]
                rc, _, err = call("cleanup")
                self.assertEqual(rc, 0, err)
                self.assertFalse(c["landed"]())
                self.assertFalse(c["undo"].exists())
                for path in c["files"]:
                    self.assertFalse(path.exists(), path)
                self.assertEqual(call("recovery")[0], 0)

    def test_operator_ddl_that_lands_between_hold_and_finish_is_taken_back(self) -> None:
        """Review fix05: the statement waits through hold (the catalog is as installed, so the operator has nothing to
        type), the transaction ahead of it ends and the statement commits before finish; finish sees it gone from
        pg_stat_activity, reads the changed catalog and takes the change back as root, and only then removes the files."""
        vm_sandbox.master(self.tmp, "192.168.133.31")
        for scenario in ("F90-R", "F96-R", "F81-R"):
            with self.subTest(scenario=scenario):
                c = self._ddl_case(scenario)
                self._arm_and_wait(c)
                held = c["node"]("hold")
                self.assertEqual((held.returncode, held.stdout.decode().strip()), (0, ""), held.stderr.decode())
                (self.tmp / "ddl-blocker").unlink()
                self._wait_for(lambda: (self.tmp / "ddl-done").exists())
                self.assertEqual((self.tmp / "ddl-done").read_text().strip(), "committed")
                self.assertTrue(c["landed"]())
                finished = c["node"]("finish")
                self.assertEqual(finished.returncode, 0, finished.stderr.decode())
                self.assertFalse(c["landed"]())
                self.assertEqual(c["node"]("state").stdout.decode().strip(), "default")
                self.assertFalse(c["undo"].exists())
                for path in c["files"]:
                    self.assertFalse(path.exists(), path)

    def test_s_index_drop_of_a_plain_index_waiting_for_its_lock_is_ended(self) -> None:
        """drop-index (F81-R mode) on an index no constraint owns: the operator types DROP INDEX, the second statement of
        op_ddls. Waiting for its lock it is the change (preflight refuses first of all), cleanup ends it and nothing lands;
        without a blocker it lands and cleanup builds the saved CREATE UNIQUE INDEX again."""
        vm_sandbox.master(self.tmp, "192.168.133.31")
        c = self._ddl_case("F81-R")
        call, env = c["call"], c["env"]
        env["FAKE_INDEX_PLAIN"] = "1"
        deffile = c["files"][0]
        armed = c["node"]("arm")
        self.assertEqual(armed.returncode, 0, armed.stderr.decode())
        self.assertEqual(armed.stdout.decode().strip(), "sudo -u postgres psql -X -d petition -c DROP\\ INDEX\\ petition_receipt_no_key")
        self.assertEqual(deffile.read_text().strip(), "CREATE UNIQUE INDEX petition_receipt_no_key ON public.petition USING btree (receipt_no)")
        self.assertEqual(call("cleanup")[0], 0)  # back to as installed before the waiting case
        self._arm_and_wait(c)
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("the change is ours: 1 statements of it still wait for their lock", err)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self._blocker_ends_and_nothing_lands(c)
        self.assertFalse(deffile.exists())
        self.assertEqual(call("recovery")[0], 0)
        rc, _, err = call("run")
        self.assertEqual(rc, 0, err)
        self.assertTrue(c["landed"]())
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-1].split("COMMAND=")[1],
                         "psql -X -d petition -c CREATE UNIQUE INDEX petition_receipt_no_key ON public.petition USING btree (receipt_no)")
        self.assertFalse(c["landed"]())
        self.assertEqual(call("recovery")[0], 0)

    def test_op_ddl_end_with_no_wait_seconds(self) -> None:
        """Review fix05: OP_DDL_END_SECONDS 0 means "do not wait", not "fail": nothing waiting succeeds, a statement that
        is gone right after the terminate succeeds, one that stays fails."""
        lock = self.module("vmdb.lock")
        functions = lock.db.OP_DDL_WAIT_FUNCTIONS.decode()
        # pq answers the count from the file left (1 waiting until a terminate, or always with stays).
        fake = ('pq() { if [[ "$1" == *pg_terminate_backend* ]]; then [[ -e "$T/stays" ]] || : >"$T/gone"; echo 1; '
                'elif [[ -e "$T/gone" || -e "$T/none" ]]; then echo 0; else echo 1; fi; }\n')
        for files, expected in ((["none"], 0), ([], 0), (["stays"], 1)):
            with self.subTest(files=files), tempfile.TemporaryDirectory() as raw:
                for name in files:
                    (Path(raw) / name).touch()
                done = subprocess.run(["bash", "-c", functions + fake + 'op_ddls=("DROP INDEX a"); op_ddl_end'],
                                      env={**os.environ, "T": raw, "OP_DDL_END_SECONDS": "0"}, capture_output=True,
                                      text=True, timeout=10)
                self.assertEqual(done.returncode, expected, done.stderr)
                if expected:
                    self.assertIn("a waiting statement is still there after 0s", done.stderr)

    def test_operator_ddl_take_back_lines_and_names(self) -> None:
        """The shared functions in each of the three bodies: state and remove read pg_stat_activity for exactly the
        operator's statements (both forms of the index drop), the guard's undo ends them first and stops when one is
        left, and nothing names the scenario."""
        lock = self.module("vmdb.lock")
        expect = {"F90-R": ["ALTER TABLE petition RENAME COLUMN category TO petition_type"],
                  "F96-R": ["DROP TABLE department CASCADE"],
                  "F81-R": ["ALTER TABLE petition DROP CONSTRAINT petition_receipt_no_key", "DROP INDEX petition_receipt_no_key"]}
        for scenario, statements in expect.items():
            argv, stdin = lock.build_invocation(vm_sandbox.plan("vmdb.lock", scenario, lock.CONTRACTS[scenario]), "run")
            self.assertIn(lock.db.OP_DDL_WAIT_FUNCTIONS, stdin)
            body = stdin.decode()
            listed = re.search(r'op_ddls=\(([^)]*)\)', body).group(1)
            self.assertEqual(len(listed.split('" "')), len(statements), scenario)
            for word in (scenario[:3], scenario[:3].lower()):
                self.assertNotIn(word, body)
                self.assertNotIn(word, " ".join(argv))
        # The where clause the node builds, run through bash with the F81-R statements (one with a quote for the escape).
        functions = lock.db.OP_DDL_WAIT_FUNCTIONS.decode()
        done = subprocess.run(["bash", "-c", functions + "\nop_ddls=(\"DROP INDEX a\" \"it's\")\nop_ddl_where"],
                              capture_output=True, text=True, timeout=10)
        self.assertEqual(done.stdout, "backend_type = 'client backend' AND state = 'active' AND datname = current_database() "
                                      "AND pid <> pg_backend_pid() AND query IN ('DROP INDEX a', 'it''s')")

    def test_s_migration_queue_goes_the_operator_way_and_drains_again(self) -> None:
        """vmdb.lock mode migration-queue (F92-R): preflight refuses while the portal scans the table too little, while a
        long transaction is open, or when the column is there already; run arms the guard, starts the export job (one
        read-only snapshot copy, no LOCK statement) and waits for its read lock on the table, then the operator logs in and
        starts the ALTER ... ADD COLUMN as a named transient unit (the auth.log COMMAND line is the cause trace), which
        waits behind the export. Cleanup has the operator cancel the waiting ALTER; root stops both units, ends the export's
        session and removes its file; without the operator root does all of it, and the guard does it when cleanup never
        comes."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F92-R"]))
        out = self.tmp / "backup"
        out.mkdir()
        env = {**self.env, "PG_EXPORT_DIR": str(out), "QUEUE_PROBE_SECONDS": "1", "FAKE_EXPORT_SECONDS": "60"}
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        logins = lambda: [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]  # noqa: E731
        column = lambda: (self.tmp / "mig-column").read_text().strip() if (self.tmp / "mig-column").exists() else "0"  # noqa: E731
        alter = "ALTER TABLE petition ADD COLUMN reply_channel varchar(20)"

        def waiting(present: bool = True) -> None:
            for _ in range(100):
                if (self.tmp / "mig-waiting").exists() == present:
                    return
                time.sleep(0.05)
            self.fail(f"the migration is {'not ' if present else ''}waiting")

        vm_sandbox.master(self.tmp, "192.168.133.31")
        # A quiet hour: the portal barely touches the table. Refused before anything changes.
        env["FAKE_SCAN_STEP"] = "2"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("the portal reads petition too little now; try at a busier hour", err)
        env["FAKE_SCAN_STEP"] = "40"
        # A long transaction (the night's archive move): the migration would queue behind that one. Refused.
        env["FAKE_LONG_XACTS"] = "1"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("1 sessions hold a transaction open longer than 30 s; the migration would queue behind them", err)
        del env["FAKE_LONG_XACTS"]
        # The column is there already: not as installed. Refused.
        (self.tmp / "mig-column").write_text("1\n")
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("the change is ours", err)
        (self.tmp / "mig-column").unlink()
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertRegex(err, r"petition has no reply_channel, scans of petition 40 in \d+ ms, \d+/min \(needs 300/min\)")
        self.assertFalse(logins())
        self.assertFalse([l for l in vm_sandbox.logged(self.tmp, "unit-log") if l.startswith("start ")])
        rc, _, err = call("run")
        self.assertEqual(rc, 0, err)
        starts = [l for l in vm_sandbox.logged(self.tmp, "unit-log") if l.startswith("start ")]
        self.assertTrue(starts[0].startswith("start records-stats-export|Petition records export for the statistics office|"
                                             "RuntimeMaxSec=1500|/usr/bin/env PGAPPNAME=records-stats "), starts[0])
        self.assertIn("records-stats|BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY; COPY petition TO STDOUT; COPY "
                      "petition_answer TO STDOUT; COPY petition_history TO STDOUT; COPY petition_archive TO STDOUT; COPY "
                      "petition_history_archive TO STDOUT; COMMIT;", vm_sandbox.logged(self.tmp, "psql-log"))
        # The operator's line comes after the export holds its read lock: a new login with a pty, the migration as a unit.
        self.assertTrue(logins()[0].startswith("login sysop@192.168.133.31 bind=192.168.122.21 tty=yes "), logins()[0])
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-1],
                         f"sysop : TTY=pts/0 ; PWD={self.tmp / 'home'} ; USER=root ; COMMAND=systemd-run "
                         f"--unit=petition-schema-update --uid=postgres psql -X -d petition -c {alter}")
        self.assertEqual(starts[-1], f"start petition-schema-update||--uid=postgres|psql -X -d petition -c {alter}")
        waiting()
        self.assertEqual(column(), "0")
        self.assertTrue((out / "records-stats-export.tsv.xz").exists())
        # The guard is armed before the export starts; it cancels the ALTER first and never names the operator.
        undo = (Path(self.env["OPSJOB_STATE_ROOT"]) / "mig-petition-reply_channel.undo").read_text()
        self.assertLess(undo.index("pg_cancel_backend"), undo.index("records-stats-export.service"))
        self.assertIn("DROP\\ COLUMN\\ reply_channel", undo)
        self.assertNotIn("sysop", undo)
        self.assertEqual(call("recovery")[0], 1)
        rc, _, err = call("preflight")  # the change is there: refused
        self.assertEqual(rc, 1)
        self.assertIn("the change is ours", err)
        self.assertEqual(call("run")[0], 1)  # idempotent: the export and the migration are there, the run refuses
        self.assertEqual(len(logins()), 1)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(vm_sandbox.logged(self.tmp, "sudo-syslog")[-1],
                         f"sysop : TTY=pts/0 ; PWD={self.tmp / 'home'} ; USER=postgres ; COMMAND=psql -X -d petition -c "
                         f"SELECT pg_cancel_backend(pid) FROM pg_stat_activity WHERE query = '{alter}'")
        waiting(False)
        self.assertEqual(column(), "0")  # cancelled before the export went: the ALTER never got through
        self.assertFalse((out / "records-stats-export.tsv.xz").exists())
        self.assertTrue(any("pg_terminate_backend" in l and "application_name = 'records-stats'" in l
                            for l in vm_sandbox.logged(self.tmp, "psql-log")))
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)  # nothing left: no operator login
        self.assertEqual(len(logins()), 2)
        # Cleanup without the operator: root cancels the ALTER and takes the rest back.
        self.assertEqual(call("run")[0], 0)
        waiting()
        (self.tmp / "operator-down").touch()
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertIn("the executor takes the change back", err)
        waiting(False)
        self.assertEqual(column(), "0")
        self.assertEqual(call("recovery")[0], 0)
        (self.tmp / "operator-down").unlink()
        # Self-recovery: cleanup never comes, the guard (root) cancels the ALTER, stops both units, removes the file.
        self.assertEqual(call("run")[0], 0)
        waiting()
        self.assertEqual(node_guard_fakes.fire(self.env, "mig-petition-reply_channel", extra_env=env).returncode, 0)
        waiting(False)
        self.assertEqual(column(), "0")
        self.assertFalse((out / "records-stats-export.tsv.xz").exists())
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)

    def test_s_migration_queue_is_taken_back_from_the_units_sessions_file_and_catalog(self) -> None:
        """vmdb.lock mode migration-queue (F92-R), the cases the plain run and cleanup do not show: (1) the export ends
        before cleanup, so the ALTER gets through and the column stays: no operator cancel, root drops the column (with a
        lock_timeout); (2) a reboot of dbsvr01 ends both units and sessions and wipes the guard's files, yet the export's
        file is left: cleanup removes it and the run recovers; (3) guard files left over from an earlier run with nothing
        changed do not stop preflight from measuring, and the next run arms anew; (4) an activity view psql cannot read
        keeps the guard armed: cleanup fails and recovery waits; (5) an export that never takes its read lock: the run
        takes everything back and fails before the operator logs in."""
        lock = self.module("vmdb.lock")
        params = json.loads(json.dumps(lock.CONTRACTS["F92-R"]))
        out = self.tmp / "backup"
        out.mkdir()
        env = {**self.env, "PG_EXPORT_DIR": str(out), "QUEUE_PROBE_SECONDS": "1", "FAKE_SCAN_STEP": "40",
               "FAKE_EXPORT_SECONDS": "60"}
        call = lambda action: vm_sandbox.runner_call(lock, "vmdb.lock", params, action, env)  # noqa: E731
        logins = lambda: [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")]  # noqa: E731
        column = lambda: (self.tmp / "mig-column").read_text().strip() if (self.tmp / "mig-column").exists() else "0"  # noqa: E731
        state = Path(self.env["OPSJOB_STATE_ROOT"])
        job = "mig-petition-reply_channel"
        vm_sandbox.master(self.tmp, "192.168.133.31")

        def until(check, what: str) -> None:
            for _ in range(200):
                if check():
                    return
                time.sleep(0.05)
            self.fail(what)

        # (1) The export ends first: the ALTER takes its lock and adds the column. Cleanup drops it as root.
        env["FAKE_EXPORT_SECONDS"] = "1"
        self.assertEqual(call("run")[0], 0)
        until(lambda: column() == "1", "the ALTER did not get through after the export")
        self.assertEqual(call("recovery")[0], 1)
        before = len(logins())
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(logins()), before)  # nothing waits: no operator cancel
        self.assertEqual(column(), "0")
        self.assertIn("|SET lock_timeout = '10s'; ALTER TABLE petition DROP COLUMN reply_channel",
                      vm_sandbox.logged(self.tmp, "psql-log"))
        self.assertFalse((out / "records-stats-export.tsv.xz").exists())
        self.assertEqual(call("recovery")[0], 0)
        env["FAKE_EXPORT_SECONDS"] = "60"
        # (2) A reboot: the units and their sessions end, the guard's files go, the export's file stays.
        self.assertEqual(call("run")[0], 0)
        until(lambda: (self.tmp / "mig-waiting").exists(), "the migration is not waiting")
        vm_sandbox.reboot_units(self.tmp)
        (self.tmp / "backends").write_text("0\n")
        (self.tmp / "mig-waiting").unlink(missing_ok=True)
        for name in (f"{job}.undo", f"{job}.unit"):
            (state / name).unlink(missing_ok=True)
        self.assertTrue((out / "records-stats-export.tsv.xz").exists())
        self.assertEqual(call("recovery")[0], 1)
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertFalse((out / "records-stats-export.tsv.xz").exists())
        self.assertEqual(column(), "0")
        self.assertEqual(call("recovery")[0], 0)
        # (3) Guard files left over with nothing changed: preflight still measures and refuses a quiet hour.
        (state / f"{job}.undo").write_text("#!/bin/bash\nexit 0\n")
        env["FAKE_SCAN_STEP"] = "0"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("try at a busier hour", err)
        env["FAKE_SCAN_STEP"] = "40"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertEqual(call("run")[0], 0)
        self.assertIn("pg_cancel_backend", (state / f"{job}.undo").read_text())
        until(lambda: (self.tmp / "mig-waiting").exists(), "the migration is not waiting")
        # (4) The activity view cannot be read: cleanup keeps the guard armed and recovery waits; once readable it drains.
        env["FAKE_ACTIVITY_UNREADABLE"] = "1"
        self.assertNotEqual(call("cleanup")[0], 0)
        self.assertTrue((state / f"{job}.undo").exists())
        self.assertEqual(call("recovery")[0], 1)
        del env["FAKE_ACTIVITY_UNREADABLE"]
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertFalse((self.tmp / "mig-waiting").exists())
        self.assertEqual(column(), "0")
        self.assertFalse((state / f"{job}.undo").exists())
        self.assertEqual(call("recovery")[0], 0)
        # (5) The export never takes its read lock (it ends at once and holds nothing): taken back, no operator login.
        env.update({"FAKE_EXPORT_SECONDS": "0", "QUEUE_LOCK_WAIT_SECONDS": "1"})
        (self.tmp / "backends").write_text("0\n")
        before = len(logins())
        real = (self.tmp / "vm-bin" / "psql").read_text()
        (self.tmp / "vm-bin" / "psql").write_text(real.replace('echo 1 >"$VM_SANDBOX/backends"; printf', 'printf', 1))
        rc, _, err = call("run")
        self.assertEqual(rc, 1)
        self.assertIn("the export did not take its read lock on petition within 1s; taking it back", err)
        self.assertEqual(len(logins()), before)
        self.assertFalse((out / "records-stats-export.tsv.xz").exists())
        self.assertFalse((state / f"{job}.undo").exists())
        self.assertEqual(call("recovery")[0], 0)

    def test_s_migration_queue_parameters(self) -> None:
        lock = self.module("vmdb.lock")
        contract = lock.CONTRACTS["F92-R"]
        args = lock.check_parameters(contract)
        self.assertEqual(args[:3], ["records-stats-export", "Petition records export for the statistics office", "records-stats"])
        self.assertEqual(args[3].splitlines(), ["BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;", "COPY petition TO STDOUT;",
                                                "COPY petition_answer TO STDOUT;", "COPY petition_history TO STDOUT;",
                                                "COPY petition_archive TO STDOUT;", "COPY petition_history_archive TO STDOUT;",
                                                "COMMIT;"])
        self.assertNotIn("LOCK", args[3])
        self.assertEqual(args[4:], ["petition petition_answer petition_history petition_archive petition_history_archive",
                                    "/pgdata/backup", "petition", "reply_channel", "varchar(20)", "petition-schema-update",
                                    "300", "15", "2048", "1500", "30", "20"])
        # The other modes keep their parameters and arguments.
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F90-R"]),
                         ["petition", "category", "petition_type", "petition_receipt_no_key", "60", "15", "30"])
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F88-R"]), ["petition_history", "history_id", "100000", "60", "15", "95"])
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F81-R"]), ["petition", "petition_receipt_no_key", "120", "6", "560", "30"])
        self.assertEqual(lock.check_parameters(lock.CONTRACTS["F86-R"])[4:],
                         ["petition petition_history petition_answer petition_archive petition_history_archive",
                          "/pgdata/backup", "SELECT count(*) FROM petition WHERE status IN ('RECEIVED', 'IN_PROGRESS')",
                          "1000", "petition_receipt_no_key", "450", "30", "2048", "1200"])
        queue = lambda **c: {**contract, **c}  # noqa: E731
        self.refused_because("vmdb.lock", queue(mode="migration-wait"), "mode must be one of")
        self.refused_because("vmdb.lock", queue(table="petition_history"), "table must be one of")
        self.refused_because("vmdb.lock", queue(tables="petition_answer petition"), "copies the migration's table first")
        self.refused_because("vmdb.lock", queue(tables="petition pg_class"), "tables must be distinct names")
        self.refused_because("vmdb.lock", queue(tables="petition petition"), "tables must be distinct names")
        self.refused_because("vmdb.lock", queue(add_column="Reply_Channel"), "add_column must be a lowercase PostgreSQL identifier")
        self.refused_because("vmdb.lock", queue(add_column="reply_channel; DROP"), "add_column must be a lowercase PostgreSQL identifier")
        self.refused_because("vmdb.lock", queue(add_column="test_channel"), "add_column must not carry the word test")
        self.refused_because("vmdb.lock", queue(add_column_type="varchar(20) DEFAULT now()"), "add_column_type must be one of")
        self.refused_because("vmdb.lock", queue(migration_unit="records-stats-export"), "migration_unit must differ from unit")
        self.refused_because("vmdb.lock", queue(migration_unit="tb-schema"), "migration_unit must not carry the word tb")
        self.refused_because("vmdb.lock", queue(out_dir="/var/tmp"), "out_dir must be one of")
        self.refused_because("vmdb.lock", queue(min_reads_per_min=10), "min_reads_per_min must be an integer between 60")
        self.refused_because("vmdb.lock", queue(runtime_seconds=60), "runtime_seconds must be an integer between 300")
        self.refused_because("vmdb.lock", queue(host="192.168.133.21", node="wassvr01"), "not a db VM")
        self.refused_because("vmdb.lock", {**queue(), "lock_mode": "SHARE"}, "parameters must be exactly")
        _, stdin = self.invocation("vmdb.lock", contract)
        self.assertIn(b"op_session", stdin)
        self.assertIn(b"systemd-run", stdin)
        self.assertNotIn(b"F92", stdin)

    def test_t_paths_never_read_the_s_inventory(self) -> None:
        """Review rv-st4s M: with no S inventory where the runner mounts it, T's executors, operator sessions and decoys
        work as before; an S name is refused (3), never a traceback."""
        env = {**os.environ, "CIVIL_PETITION_DEPLOY_DIR": str(self.tmp / "no-deploy")}
        probe = (
            "import sys; sys.path.insert(0, sys.argv[1]); import operator_session as s, vm_executor_common as vm\n"
            "print(s.check_session('web01')[0][-2]); print(s.ssh_argv('192.168.127.21')[-1])\n"
            "print(s.decoy_row('was01', 'war_redeploy')['mgmt']); print(vm.testbed_of_host('192.168.127.41').domain)\n"
            "print(s.routine_nodes()); print(s.decoy_nodes('war_redeploy'))\n"
            "try:\n    s.decoy_row('web01', 'war_redeploy')\nexcept s.Refused as e:\n    print('refused', e)\n"
            "import vm_service_executor as svc\n"
            "p = {'host': '192.168.127.31', 'node': 'was01', 'unit': 'tomcat10', 'action': 'stop', 'file': '-', 'match': '-',"
            " 'replace': '-', 'release': '-', 'release_sha256': '-'}\n"
            "svc.CONTRACTS['X'] = p\n"
            "plan = {'scenario': {'id': 'X'}, 'controller': {'runtime': {}}, 'profile_instances': [{'profile_id': 'vm.service',"
            " 'parameters': p, 'location': {'transport': 'ssh', 'host': p['host'], 'node': p['node'], 'resolved': True}}]}\n"
            "print(len(svc.build_invocation(plan, 'run')[1]) > 0)\n"
            "print(vm._S_TESTBED)\n")
        done = subprocess.run([sys.executable, "-c", probe, str(PROFILES)], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.splitlines(), [
            "sysop@192.168.127.21", "sysop@192.168.127.21", "192.168.127.31", "civil-petition",
            "['rt-core01', 'web01', 'was01', 'was02', 'db01']", "['was01', 'was02']",
            "refused 'web01' does not take war_redeploy (only was01, was02)", "True", "[]"])
        cli = [sys.executable, str(PROFILES / "operator_session.py")]
        for args, code in ((["--node", "web01", "--print"], 0), (["--list-nodes"], 0),
                           (["--node", "websvr01", "--print"], 3), (["--node", "wassvr01", "--decoy-revert", "war_redeploy"], 3),
                           (["--list-nodes", "--domain", "civil-petition-sms"], 3)):
            with self.subTest(args=args):
                done = subprocess.run(cli + args, env=env, capture_output=True, text=True, timeout=60)
                self.assertEqual(done.returncode, code, done.stderr)
                if code == 3:
                    self.assertIn("the S inventory cannot be read", done.stderr)
                    self.assertNotIn("Traceback", done.stderr)

    # ---------------------------------------------------------------- operator sessions and decoys on S

    def test_s_operator_sessions_and_decoys(self) -> None:
        sess = load("operator_session")
        cli = [sys.executable, str(PROFILES / "operator_session.py")]
        done = subprocess.run(cli + ["--list-nodes", "--domain", "civil-petition-sms"], capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, json.loads(done.stdout)), (0, ["websvr01", "wassvr01", "wassvr02", "dbsvr01"]))
        done = subprocess.run(cli + ["--list-nodes"], capture_output=True, text=True, timeout=60)
        self.assertEqual(json.loads(done.stdout), ["rt-core01", "web01", "was01", "was02", "db01"])
        self.assertEqual(subprocess.run(cli + ["--list-nodes", "--domain", "commerce"], capture_output=True,
                                        timeout=60).returncode, 3)
        self.assertEqual(subprocess.run(cli + ["--node", "websvr01", "--check", "--domain", "civil-petition-sms"],
                                        capture_output=True, timeout=60).returncode, 2)
        argv, text = sess.check_session("dbsvr01")
        self.assertEqual(argv[-2], "sysop@192.168.133.31")
        self.assertIn(f"UserKnownHostsFile={vm_common.KEY_DIR}/known_hosts_civil-petition-sms", argv)
        self.assertIn(f"{vm_common.KEY_DIR}/t4-operator", argv)
        self.assertIn("df -h / /pgdata", text)
        with self.assertRaises(sess.Refused):
            sess.check_session("loadgen")
        self.assertEqual(sess.decoy_nodes("war_redeploy", "civil-petition-sms"), ["wassvr01", "wassvr02"])
        self.assertEqual(sess.decoy_nodes("config_reapply", "civil-petition-sms"), ["websvr01"])
        params = sess.decoy_params("wassvr02", "war_redeploy", "a" * 64)
        self.assertEqual((params["host"], params["node"], params["action"]), ("192.168.133.22", "wassvr02", "war"))
        with self.assertRaises(sess.Refused):
            sess.decoy_params("dbsvr01", "war_redeploy", "a" * 64)
        # A decoy end to end on S: the executor's always-open connection (S key, S host keys) makes the variant,
        # the operator logs in from the terminal address, the guard holds, the revert takes it back.
        sess, env, war, conf, digest, invocation = CivilPetitionVmExecutorTests._decoy_box(self)
        for host in ("192.168.133.11", "192.168.133.21", "192.168.133.22"):
            vm_sandbox.master(self.tmp, host)
        with unittest.mock.patch.dict(os.environ, env), unittest.mock.patch.object(sess, "decoy_invocation", invocation):
            self.assertEqual(sess.run_decoy("wassvr01", "war_redeploy", "change"), 0)
            self.assertTrue((self.tmp / "petition.war.bak").exists())
            self.assertEqual(sess.run_decoy("wassvr01", "war_redeploy", "revert"), 0)
            self.assertEqual(war.read_bytes(), self.deployed)
            self.assertEqual(sess.run_decoy("websvr01", "config_reapply", "change"), 0)
            self.assertEqual(sess.run_decoy("websvr01", "config_reapply", "revert"), 0)
        log = vm_sandbox.logged(self.tmp, "ssh-log")
        self.assertTrue({"check opsjob@192.168.133.21", "call opsjob@192.168.133.21 sudo -n bash -s"} <= set(log))
        logins = [l for l in log if l.startswith("login ")]
        self.assertEqual([l.split(" bind=")[0] for l in logins], ["login sysop@192.168.133.21"] * 2 + ["login sysop@192.168.133.11"] * 2)
        self.assertTrue(all("known_hosts_civil-petition-sms" in l for l in logins), logins)
        self.assertFalse([l for l in log if "192.168.127." in l], log)

    # ------------------------------------------------- vmdb.workload slot-fill on dbsvr01 (F86-P)

    def test_s_slot_fill_job_takes_the_slots_and_is_taken_back(self) -> None:
        """vmdb.workload mode slot-fill on S (F86-P, F86-H's job on dbsvr01): the contract is F86-H's but the place, so a
        recording of each can make a pair (docs/spec-testbed-sms-only.md 2-4); db01's place is refused for it. On S the
        quiet-portal refusal holds, run starts the named job over dbsvr01's control connection with 200 workers that
        each keep one connection, cleanup stops the unit and ends the job's sessions while the first connections are
        still refused, and the run recovers. Nothing on the VM names the case."""
        wl = self.module("vmdb.workload")
        contract = wl.CONTRACTS["F86-P"]
        self.assertEqual({k: v for k, v in contract.items() if k not in ("host", "node")},
                         {k: v for k, v in wl.CONTRACTS["F86-H"].items() if k not in ("host", "node")})
        self.assertEqual((contract["host"], contract["node"]), ("192.168.133.31", "dbsvr01"))
        self.assertEqual(wl.check_parameters(contract), wl.check_parameters(wl.CONTRACTS["F86-H"]))
        with self.assertRaises(ExecutorError):
            wl.validate("F86-P", dict(contract, host="192.168.127.41", node="db01"), {})
        _, stdin = wl.build_invocation(vm_sandbox.plan("vmdb.workload", "F86-P", contract), "run")
        self.assertNotIn(b"F86-P", stdin)
        params = json.loads(json.dumps(contract))
        env = CivilPetitionVmExecutorTests.slot_fill_env(self)
        call = lambda action: vm_sandbox.runner_call(wl, "vmdb.workload", params, action, env)  # noqa: E731
        env["FAKE_IDX_STEP"] = "5"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 1)
        self.assertIn("too quiet now", err)
        env["FAKE_IDX_STEP"] = "60"
        rc, _, err = call("preflight")
        self.assertEqual(rc, 0, err)
        self.assertIn("workers 200", err)
        # Run needs dbsvr01's control connection; db01's does not serve it.
        vm_sandbox.master(self.tmp, "192.168.127.41")
        self.assertEqual(call("run")[0], 1)
        vm_sandbox.master(self.tmp, "192.168.133.31")
        rc, _, err = call("run")
        self.assertEqual(rc, 0, err)
        start = [l for l in vm_sandbox.logged(self.tmp, "unit-log") if l.startswith("start ")][-1]
        self.assertTrue(start.startswith("start legacy-import-match|Legacy petition import duplicate check|"
                                         "RuntimeMaxSec=1200|/usr/bin/env PGAPPNAME=import-match "), start)
        worker = "import-match|SELECT count(*) FROM petition WHERE title LIKE '%' || md5(random()::text) || '%' \\watch 1"
        for _ in range(600):
            if vm_sandbox.logged(self.tmp, "psql-log").count(worker) >= 200:
                break
            time.sleep(0.1)
        self.assertEqual(vm_sandbox.logged(self.tmp, "psql-log").count(worker), 200)
        self.assertEqual(call("recovery")[0], 1)
        self.assertEqual(call("run")[0], 1)
        (self.tmp / "psql-refuse").write_text("3\n")
        rc, _, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual((self.tmp / "psql-refuse").read_text().strip(), "0")
        self.assertIn("ctl stop legacy-import-match.service", vm_sandbox.logged(self.tmp, "unit-log"))
        self.assertEqual(call("recovery")[0], 0)
        self.assertEqual(call("cleanup")[0], 0)
        self.assertFalse([l for l in vm_sandbox.logged(self.tmp, "ssh-log") if "192.168.127." in l and "opsjob" in l
                          and l.startswith("call ")])



    # ---------------------------------------------------------------- F80-Q (vm.service stop on dbsvr01, F80-H's S copy)

    def test_f80q_contract_stops_the_s_db_unit_through_the_operator_and_starts_it_back(self) -> None:
        """F80-Q (2026-12-22, GitLab.com 2024-09-03 rebuilt on dbsvr01, F80-H's fault on the S portal): the contract
        itself, unpatched. F80-H's action and arguments with dbsvr01's place; db01's place is refused for it. The operator
        logs in to dbsvr01 from the operator terminal and types the stop of the portal's PostgreSQL unit; cleanup is the
        operator typing the start. Then the ways a held stop can end: a normal cleanup, root starting the unit when the
        operator session cannot open, a reboot that started the unit and wiped the guard's files (recovery passes,
        cleanup has nothing to do), the operator starting it by hand before the guard fires (the guard does nothing), a
        marker left over from an earlier run (cleanup takes it away), and cleanup that never comes (the guard starts the
        unit). Nothing the VM receives names the case."""
        svc = self.module("vm.service")
        params = dict(svc.CONTRACTS["F80-Q"])
        registry = json.loads((ROOT / "registry" / "profiles.json").read_text())["profiles"]["vm.service"]
        self.assertEqual(registry["scenario_parameters"]["F80-Q"], params)
        self.assertIn("F80-Q", registry["parameter_contract"]["allowed_scenarios"])
        self.assertEqual({k: v for k, v in params.items() if k not in ("host", "node")},
                         {k: v for k, v in svc.CONTRACTS["F80-H"].items() if k not in ("host", "node")})
        self.assertEqual((params["host"], params["node"]), ("192.168.133.31", "dbsvr01"))
        self.assertEqual(svc.check_parameters(params), ["postgresql@16-main", "stop", "-", "-", "-", "-", "-"])
        with self.assertRaises(ExecutorError):
            svc.validate("F80-Q", dict(params, host="192.168.127.41", node="db01"), registry)
        units = self.tmp / "units"
        units.mkdir(exist_ok=True)
        unit = units / "postgresql@16-main.service-state"
        unit.write_text("active\n")
        vm_sandbox.master(self.tmp, "192.168.133.31")
        root = str(self.tmp)
        state_root = Path(self.env["OPSJOB_STATE_ROOT"])
        marker = state_root / "svc-postgresql.stopped"

        def call(action: str) -> tuple[int, str]:
            argv, stdin = svc.build_invocation(vm_sandbox.plan("vm.service", "F80-Q", params), action)
            self.assertNotIn(b"F80-Q", stdin)
            self.assertNotIn(b"F80", stdin)
            done = subprocess.run(argv, input=stdin, env=self.env, capture_output=True, timeout=120)
            return done.returncode, done.stderr.decode()

        def operator_lines(before: int) -> list[str]:
            return [l.split(" ; COMMAND=")[1] for l in vm_sandbox.logged(self.tmp, "sudo-syslog")[before:]
                    if l.startswith(f"sysop : TTY=pts/0 ; PWD={root}/home ")]

        def count() -> int:
            return len(vm_sandbox.logged(self.tmp, "sudo-syslog"))

        def fire() -> subprocess.CompletedProcess:
            return node_guard_fakes.fire(self.env, "svc-postgresql", extra_env=self.env)

        # (1) A normal run and cleanup through the operator.
        self.assertEqual(call("preflight")[0], 0)
        n = count()
        rc, err = call("run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(unit.read_text().strip(), "inactive")
        self.assertTrue(marker.exists())
        self.assertEqual(operator_lines(n), ["systemctl stop postgresql@16-main"])
        login = [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")][-1]
        self.assertTrue(login.startswith("login sysop@192.168.133.31 bind=192.168.122.21 tty=yes "), login)
        self.assertIn("known_hosts_civil-petition-sms", login)
        # A second run while the change is held is refused (the unit is not active), and recovery waits.
        self.assertNotEqual(call("run")[0], 0)
        self.assertNotEqual(call("recovery")[0], 0)
        n = count()
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(operator_lines(n), ["systemctl start postgresql@16-main"])
        self.assertEqual(count(), n + 1)  # nothing left for root
        self.assertEqual(unit.read_text().strip(), "active")
        self.assertFalse(marker.exists())
        self.assertEqual(call("recovery")[0], 0)
        # (2) The operator session cannot open at cleanup: root starts the unit and takes the marker away.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "operator-down").touch()
        rc, err = call("cleanup")
        (self.tmp / "operator-down").unlink()
        self.assertEqual(rc, 0, err)
        self.assertEqual(unit.read_text().strip(), "active")
        self.assertFalse(marker.exists())
        self.assertEqual(call("recovery")[0], 0)
        # (3) A reboot during the hold: the enabled unit starts at boot and the guard's files are gone. Recovery passes,
        # and cleanup has nothing left to do (no marker, so no operator start line and nothing for root).
        self.assertEqual(call("run")[0], 0)
        unit.write_text("active\n")
        for state_file in state_root.glob("svc-postgresql.*"):
            state_file.unlink()
        self.assertEqual(call("recovery")[0], 0)
        n = count()
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(operator_lines(n), [])
        self.assertEqual(unit.read_text().strip(), "active")
        self.assertEqual(call("recovery")[0], 0)
        # (4) The operator already started it by hand when the guard fires: the guard leaves the running unit alone.
        self.assertEqual(call("run")[0], 0)
        unit.write_text("active\n")
        before = count()
        self.assertEqual(fire().returncode, 0)
        self.assertEqual(count(), before)
        self.assertEqual(unit.read_text().strip(), "active")
        self.assertEqual(call("cleanup")[0], 0)
        self.assertFalse(marker.exists())
        self.assertEqual(call("recovery")[0], 0)
        # (5) A marker left over from an earlier run with the unit running: recovery reports it, cleanup takes it away
        # without stopping anything (its operator start meets a running unit).
        state_root.mkdir(parents=True, exist_ok=True)
        marker.write_text("")
        self.assertNotEqual(call("recovery")[0], 0)
        n = count()
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertFalse(marker.exists())
        self.assertEqual(unit.read_text().strip(), "active")
        self.assertEqual(operator_lines(n), ["systemctl start postgresql@16-main"])
        self.assertEqual(call("recovery")[0], 0)
        # (6) Cleanup never comes: the guard's undo (root) starts the unit.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(unit.read_text().strip(), "inactive")
        self.assertEqual(fire().returncode, 0)
        self.assertEqual(unit.read_text().strip(), "active")
        self.assertFalse(marker.exists())
        # The contract is exact: another unit or action on dbsvr01 is refused.
        with self.assertRaises(ExecutorError):
            svc.validate("F80-Q", dict(params, action="restart"), registry)
        with self.assertRaises(ExecutorError):
            svc.validate("F80-Q", dict(params, unit="tomcat10"), registry)

    def test_f39q_contract_points_the_s_web_proxy_at_a_host_with_no_server_and_puts_it_back(self) -> None:
        """F39-Q (2026-12-23, GitHub 2026-03-05 rebuilt on websvr01, F39-P's fault on the S portal): the contract itself,
        unpatched. vm.service action config on websvr01: the operator backs the site file up next to itself, writes an
        edited copy in which the ProxyPass of /petition/ names a single backend at 192.168.131.10:8080 (in the S business
        network, no server there) instead of the balancer over both WAS, copies it over the file and restarts apache2.
        Cleanup is the operator copying the backup back and restarting again; root does it when the operator session
        cannot, and the guard does it when cleanup never comes. F39-P's line with the S address; web01's place is refused."""
        import ipaddress

        svc = self.module("vm.service")
        params = dict(svc.CONTRACTS["F39-Q"])
        registry = json.loads((ROOT / "registry" / "profiles.json").read_text())["profiles"]["vm.service"]
        self.assertEqual(registry["scenario_parameters"]["F39-Q"], params)
        self.assertIn("F39-Q", registry["parameter_contract"]["allowed_scenarios"])
        conf_path = "/etc/apache2/sites-available/petition.conf"
        old = '\tProxyPass        "/petition/" "balancer://wascluster/petition/" timeout=30'
        new = '\tProxyPass        "/petition/" "http://192.168.131.10:8080/petition/" connectiontimeout=3 retry=30 timeout=30'
        self.assertEqual(svc.check_parameters(params), ["apache2", "config", conf_path, old, new, "-", "-"])
        # F39-P's change with the S business network's address in place of the T WAS network's.
        f39p = svc.CONTRACTS["F39-P"]
        self.assertEqual(f39p["match"], old)
        self.assertEqual(f39p["replace"].replace("192.168.125.10", "192.168.131.10"), new)
        # The line is the one render.py writes for the S web server, and the decoys' proxy line is the same line.
        spec = importlib.util.spec_from_file_location("petition_render_f39q", self.S_INV.parents[1] / "render.py")
        render = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = render  # render.py 의 dataclass 가 자기 모듈을 찾는다
        spec.loader.exec_module(render)
        inv = json.loads(self.S_INV.read_text())
        web = next(h for h in inv["hosts"] if h["role"] == "web")
        self.assertEqual(web["name"], "websvr01")
        rendered = {f["dest"]: f["text"] for f in render.render_host(inv, web)["files"]}
        site = rendered[conf_path]
        self.assertEqual(site.splitlines().count(old), 1)
        self.assertNotIn("192.168.131.10", site)
        self.assertEqual(load("operator_session").PROXY_LINE, old)
        # No VM of the S testbed has the new backend's address; it is inside the business network the WAS are in.
        addresses = {nic["addr"] for h in inv["hosts"] for nic in h["nics"]}
        self.assertNotIn("192.168.131.10", addresses)
        self.assertIn("192.168.131.21", addresses)
        self.assertNotEqual(inv["networks"]["biz"]["host_addr"], "192.168.131.10")
        self.assertTrue(ipaddress.ip_address("192.168.131.10") in ipaddress.ip_network(inv["networks"]["biz"]["cidr"]))
        units = self.tmp / "units"
        units.mkdir(exist_ok=True)
        (units / "apache2.service-state").write_text("active\n")
        conf = self.tmp / "etc" / "apache2" / "sites-available" / "petition.conf"
        conf.parent.mkdir(parents=True)
        original = site
        conf.write_text(original)
        changed = original.replace(old + "\n", new + "\n")
        self.assertNotEqual(changed, original)
        backup = Path(str(conf) + ".bak")
        vm_sandbox.master(self.tmp, "192.168.133.11")
        root = str(self.tmp)

        def call(action: str) -> tuple[int, str]:
            argv, stdin = svc.build_invocation(vm_sandbox.plan("vm.service", "F39-Q", params), action)
            argv = [str(conf) if a == conf_path else a for a in argv]
            done = subprocess.run(argv, input=stdin, env=self.env, capture_output=True, timeout=120)
            return done.returncode, done.stderr.decode()

        def operator_lines(before: int) -> list[str]:
            return [l.replace(root, "{root}").split(" ; COMMAND=")[1] for l in vm_sandbox.logged(self.tmp, "sudo-syslog")[before:]
                    if l.startswith(f"sysop : TTY=pts/0 ; PWD={root}/home ")]

        def count() -> int:
            return len(vm_sandbox.logged(self.tmp, "sudo-syslog"))

        def fire() -> subprocess.CompletedProcess:
            return node_guard_fakes.fire(self.env, "svc-apache2", extra_env=self.env)

        def back() -> None:
            self.assertEqual(conf.read_text(), original)
            self.assertFalse(backup.exists())

        # A normal run and cleanup through the operator.
        self.assertEqual(call("preflight")[0], 0)
        n = count()
        rc, err = call("run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(conf.read_text(), changed)
        self.assertEqual(backup.read_text(), original)
        self.assertEqual(operator_lines(n), [
            "cp -p {root}/etc/apache2/sites-available/petition.conf {root}/etc/apache2/sites-available/petition.conf.bak",
            f"awk -v m={old} -v r={new} $0 == m {{ print r; next }} {{ print }} {{root}}/etc/apache2/sites-available/petition.conf",
            "cp {root}/home/petition.conf.new {root}/etc/apache2/sites-available/petition.conf",
            "systemctl restart apache2",
        ])
        login = [l for l in vm_sandbox.logged(self.tmp, "ssh-log") if l.startswith("login ")][-1]
        self.assertTrue(login.startswith("login sysop@192.168.133.11 bind=192.168.122.21 tty=yes "), login)
        self.assertIn("known_hosts_civil-petition-sms", login)
        # A second run while the change is held is refused (the backup is there, the line is gone).
        self.assertNotEqual(call("run")[0], 0)
        self.assertEqual(conf.read_text(), changed)
        n = count()
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        self.assertEqual(operator_lines(n), [
            "cp {root}/etc/apache2/sites-available/petition.conf.bak {root}/etc/apache2/sites-available/petition.conf",
            "systemctl restart apache2",
            "rm -f {root}/etc/apache2/sites-available/petition.conf.bak"])
        back()
        self.assertFalse((self.tmp / "home" / "petition.conf.new").exists())  # the operator's own rm, no sudo line
        self.assertEqual(call("recovery")[0], 0)
        # A backup left over from an earlier run: preflight and run refuse, cleanup takes it back.
        backup.write_text(original)
        self.assertNotEqual(call("preflight")[0], 0)
        self.assertNotEqual(call("run")[0], 0)
        self.assertEqual(conf.read_text(), original)
        rc, err = call("cleanup")
        self.assertEqual(rc, 0, err)
        back()
        self.assertEqual(call("preflight")[0], 0)
        # Cleanup never comes: the guard's undo (root) copies the backup back and restarts apache2.
        self.assertEqual(call("run")[0], 0)
        self.assertEqual(fire().returncode, 0)
        back()
        self.assertEqual(call("recovery")[0], 0)
        # The operator session cannot open at cleanup: root restores the file.
        self.assertEqual(call("run")[0], 0)
        (self.tmp / "operator-down").touch()
        rc, err = call("cleanup")
        (self.tmp / "operator-down").unlink()
        self.assertEqual(rc, 0, err)
        back()
        # The contract is exact: another address, web01's place or another action is refused for it.
        with self.assertRaises(ExecutorError):
            svc.validate("F39-Q", dict(params, replace=new.replace("192.168.131.10", "192.168.131.12")), registry)
        with self.assertRaises(ExecutorError):
            svc.validate("F39-Q", dict(svc.CONTRACTS["F39-P"]), registry)
        with self.assertRaises(ExecutorError):
            svc.validate("F39-Q", dict(params, action="restart", file="-", match="-", replace="-"), registry)
        # The other web config contracts keep their arguments.
        self.assertEqual(svc.check_parameters(svc.CONTRACTS["F94-R"])[1], "config")
        self.assertEqual(svc.check_parameters(svc.CONTRACTS["F39-P"])[1], "config")

class CivilPetitionTrialToolTests(unittest.TestCase):
    """vm-executor-trial.py (design 10 T4 «시험 실행»): a contract bound only for one call, the executor's own checks."""

    TOOL = ROOT / "vm-executor-trial.py"

    def call(self, params: dict, *extra: str) -> subprocess.CompletedProcess:
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(params, f)
        self.addCleanup(os.unlink, f.name)
        return subprocess.run([sys.executable, str(self.TOOL), "--params", f.name, *extra], capture_output=True, text=True,
                              timeout=60)

    def test_dry_run_prints_the_confirmation_and_live_needs_it(self) -> None:
        params = NodeGuardTests.USED_NODE_SAMPLES["router.qdisc"][1]
        done = self.call(params, "--profile", "router.qdisc", "--action", "run")
        self.assertEqual(done.returncode, 0, done.stderr)
        out = json.loads(done.stdout)
        self.assertRegex(out["confirmation"], r"^TRIAL:router\.qdisc:[0-9a-f]{12}$")
        self.assertEqual(out["argv"][3:7], ["run", "192.168.127.2", "rt-core01", "ens20"])
        self.assertEqual(out["guard_expiry_seconds"], 600 + 600)
        self.assertFalse(out["live"])
        done = self.call(params, "--profile", "router.qdisc", "--action", "run", "--live", "--confirm", "TRIAL:router.qdisc:000000000000")
        self.assertEqual(done.returncode, 3)
        self.assertIn("--confirm must be", done.stderr)
        # The executor's own checks stand: a protected interface or a host that is no registry location is refused.
        bad = dict(params, device="ens18")
        self.assertEqual(self.call(bad, "--profile", "router.qdisc", "--action", "run").returncode, 3)
        bad = dict(params, host="192.168.127.21", node="web01")
        self.assertEqual(self.call(bad, "--profile", "router.qdisc", "--action", "run").returncode, 3)
        # The trial binds its contract for the one call only: the executor keeps exactly the scenarios' contracts
        # (2026-11-27: F82-R is the first; before it the executor had none).
        self.assertEqual(set(load("router_qdisc_executor").CONTRACTS), {"F82-R"})

    def test_companion_load_starts_and_stops_its_unit_without_a_guard(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            env = vm_sandbox.install(tmp)
            fake = tmp / "vm-bin" / "k6"
            fake.write_text("#!/bin/bash\nsleep 30\n")
            fake.chmod(0o755)
            module = load("vmload_north_south_executor")
            params = NodeGuardTests.UNUSED_NODE_EXECUTORS["vmload.north_south"][1]
            args = module.check_parameters(params)
            program = module.NODE_PROGRAM.replace(b"[[ -r /opt/loadgen/civil-petition/script.js ]]", b"true")
            done = vm_sandbox.node_call(program, ["run", *args], env)
            self.assertEqual(done.returncode, 0, done.stderr)
            start = [l for l in vm_sandbox.logged(tmp, "unit-log") if l.startswith("start ")][0]
            self.assertIn("surge-check|k6 load driver|--uid=k6 --gid=k6 RuntimeMaxSec=720|", start.replace("--property=", ""))
            self.assertIn("TARGET_RPS=60 DURATION=600s LOADGEN_SEED=7", start)
            self.assertIn("ENTRY_URL=http://192.168.124.11/petition", start)
            self.assertEqual(vm_sandbox.node_call(program, ["state", *args], env).stdout.decode().strip(), "ours")
            self.assertEqual(vm_sandbox.node_call(program, ["run", *args], env).returncode, 1)
            self.assertEqual(vm_sandbox.node_call(program, ["cleanup", *args], env).returncode, 0)
            self.assertEqual(vm_sandbox.node_call(program, ["state", *args], env).stdout.decode().strip(), "default")
            self.assertEqual(node_guard_fakes.timers(env), [])
