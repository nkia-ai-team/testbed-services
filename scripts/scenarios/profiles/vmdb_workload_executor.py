#!/usr/bin/env python3
"""vmdb.workload: N sessions on db01 repeat one heavy read statement for a bounded time (§6-1, the VM
counterpart of db.workload). The statement comes from a fixed list (vmdb_executor_common.STATEMENTS),
never from the contract text. Shared body and what reaches 119: vmdb_executor_common.

Self-recovery (U8): armed before the unit starts, with an undo that stops exactly this unit and ends
exactly the backends that carry the contract's application_name.

The executor is the means only; until a scenario adds an exact contract every scenario is refused.
"""
from __future__ import annotations

from typing import Any

from executor_common import ExecutorError, cli, profile_instance
import vm_executor_common as vm
import vmdb_executor_common as db

PROFILE_ID = "vmdb.workload"
CONTRACTS: dict[str, dict[str, Any]] = {
    "F86-H": {
        "host": "192.168.127.41",
        "node": "db01",
        "mode": "slot-fill",
        "unit": "legacy-import-match",
        "description": "Legacy petition import duplicate check",
        "app_name": "import-match",
        "statement": "petition-title-scan",
        "workers": 200,
        "min_reads_per_min": 1500,
        "min_available_mib": 2048,
        "runtime_seconds": 1200,
    },
}
KEYS = {"host", "node", "unit", "description", "app_name", "statement", "sessions", "runtime_seconds"}
MODES = ("slot-fill",)
# Mode slot-fill (added for F86-H, the plain mode above stays as it was): a data job whose parallel sessions each keep
# one connection and repeat one heavy read, as many as the server has connection slots (vmdb_executor_common
# SLOT_FILL_BODY). F86-H (GitHub 2026-10-06 rebuilt on the SMS + NMS portal): an import's duplicate check on db01 runs 200
# workers that take every connection slot the application pools do not already hold; the pools cannot open the
# connections they need, so the portal's requests fail with a 5xx (503 outside a transaction) while the job's scans
# raise db01's CPU use well above its usual level.
SLOT_FILL_KEYS = {"host", "node", "mode", "unit", "description", "app_name", "statement", "workers",
                  "min_reads_per_min", "min_available_mib", "runtime_seconds"}


def check_slot_fill(p: dict[str, Any]) -> list[str]:
    vm.exact_keys(p, SLOT_FILL_KEYS, PROFILE_ID)
    head = db.common_args(p)
    if p["statement"] not in db.STATEMENTS:
        raise ExecutorError(f"statement must be one of {sorted(db.STATEMENTS)}")
    workers = vm.integer(p["workers"], "workers", 50, 400)
    reads = vm.integer(p["min_reads_per_min"], "min_reads_per_min", 60, 6000)
    free = vm.integer(p["min_available_mib"], "min_available_mib", 512, 6144)
    runtime = vm.integer(p["runtime_seconds"], "runtime_seconds", 300, 1800)
    return [*head, db.STATEMENTS[p["statement"]], str(workers), db.SLOT_FILL_INDEX, str(reads),
            str(db.SLOT_FILL_PROBE_SECONDS), str(free), str(runtime)]


# F86-P (added 2026-12-21, after F86-H's lines so they stay where its answer cites them): F86-H's job on the SMS testbed's
# database server dbsvr01 (civil-petition-sms), the same unit, statement, workers and bounds, only the place differs, so
# that a recording of each makes a pair that differs only in what is monitored (docs/spec-testbed-sms-only.md §2-4).
CONTRACTS["F86-P"] = {
    "host": "192.168.133.31",
    "node": "dbsvr01",
    "mode": "slot-fill",
    "unit": "legacy-import-match",
    "description": "Legacy petition import duplicate check",
    "app_name": "import-match",
    "statement": "petition-title-scan",
    "workers": 200,
    "min_reads_per_min": 1500,
    "min_available_mib": 2048,
    "runtime_seconds": 1200,
}


def check_parameters(p: dict[str, Any]) -> list[str]:
    if isinstance(p, dict) and "mode" in p:
        if p["mode"] not in MODES:
            raise ExecutorError(f"mode must be one of {MODES}")
        return check_slot_fill(p)
    vm.exact_keys(p, KEYS, PROFILE_ID)
    head = db.common_args(p)
    if p["statement"] not in db.STATEMENTS:
        raise ExecutorError(f"statement must be one of {sorted(db.STATEMENTS)}")
    sessions = vm.integer(p["sessions"], "sessions", 1, 16)
    runtime = vm.integer(p["runtime_seconds"], "runtime_seconds", 60, 1800)
    return [*head, "workload", db.STATEMENTS[p["statement"]], str(sessions), str(runtime)]


def validate(scenario_id: str, params: dict[str, Any], profile: dict[str, Any]) -> None:
    vm.contract_lookup(CONTRACTS, scenario_id, params, profile, "database workload")
    check_parameters(params)


def build_invocation(plan: dict[str, Any], action: str) -> tuple[list[str], bytes]:
    instance = profile_instance(plan, PROFILE_ID)
    p = instance["parameters"]
    validate(plan["scenario"]["id"], p, {})
    args = check_parameters(p)
    vm.check_vm_location(instance, p)
    if p.get("mode") == "slot-fill":
        return vm.vm_invocation(plan, action, p, db.SLOT_FILL_BODY, args)
    return vm.vm_invocation(plan, action, p, db.NODE_BODY, args)


if __name__ == "__main__":
    cli(PROFILE_ID, build_invocation, validate)
