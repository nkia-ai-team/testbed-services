#!/usr/bin/env python3
"""vmdb.lock: one session on db01 holds a table lock for a bounded time (§6-1, the VM counterpart of
db.lock). Writers and readers that need a conflicting lock wait behind it; the application's pool
fills and its requests time out. Shared body and what reaches 119: vmdb_executor_common.

Self-recovery (U8): armed before the unit starts, with an undo that stops exactly this unit and ends
exactly the backends that carry the contract's application_name.

Mode drop-index (added for F81-R, the parameters above stay as they were): an operator's schema change through the
operator path (design 6-1 change cause, 6-2 Q35). The operator logs in to the database VM and drops one index of an
application table with `sudo -u postgres psql` (ALTER TABLE ... DROP CONSTRAINT when a constraint owns it); a table
lock is taken for that statement only. Preflight refuses unless the reads through that index, at their rate now, would
need more than the contract's percent of the server's cores once each becomes a full scan (vmdb_executor_common
DDL_BODY). The guard is armed first with the same definition read from the catalog; cleanup has the operator build it
again, and the executor builds whatever is left as root.

The executor is the means only; until a scenario adds an exact contract every scenario is refused.

Mode login-disable (added for F89-R, the modes above stay as they were): an operator's step of a credential rotation
through the operator path. The operator logs in to the database VM and, with `sudo -u postgres psql`, makes the
application's role unable to log in and ends its remaining sessions, before the application has moved off it
(vmdb_executor_common ROLE_BODY). The guard is armed first and lets the role log in again; cleanup has the operator do
it, and the executor does whatever is left as root.

F81-R (Chargebee 2018-03-02 rebuilt on the SMS testbed): the operator removes the unique constraint on
petition.receipt_no, whose index was the only path of the portal's receipt lookup (30 % of the journeys). Each lookup
then reads the whole table (about 2 million rows, about 0.8 s of one core); at a resident load of about 6 lookups a
second and more the four cores fill, the connection pools fill behind the scans and the portal answers 503 after the
pool's 3-second wait. Since 2026-12-09 the resident load adds a read-only scenario (lookups about 6 a second at the 4 am
trough, about 36 at the 4 pm peak): above about 9 lookups a second (max_reads_per_min 560) the requests waiting out the
pool hold all 150 web server workers and every request, the submissions the runner watches included, times out, so
preflight refuses then too and the fault runs in the early-morning hours (KST about 05 to 07).
"""
from __future__ import annotations

from typing import Any

from executor_common import ExecutorError, cli, profile_instance
import vm_executor_common as vm
import vmdb_executor_common as db

PROFILE_ID = "vmdb.lock"
CONTRACTS: dict[str, dict[str, Any]] = {
    "F81-R": {
        "host": "192.168.133.31",
        "node": "dbsvr01",
        "mode": "drop-index",
        "table": "petition",
        "index": "petition_receipt_no_key",
        "load_pct": 120,
        "max_reads_per_min": 560,
    },
    "F86-R": {
        "host": "192.168.127.41",
        "node": "db01",
        "mode": "export-pin",
        "unit": "records-audit-export",
        "description": "Petition records export for the audit office",
        "app_name": "records-export",
        "pin": "open-petitions",
        "tables": "petition petition_history petition_answer petition_archive petition_history_archive",
        "out_dir": "/pgdata/backup",
        "min_pinned_rows": 1000,
        "max_reads_per_min": 450,
        "runtime_seconds": 1200,
    },
    "F88-R": {
        "host": "192.168.133.31",
        "node": "dbsvr01",
        "mode": "sequence-rewind",
        "table": "petition_history",
        "column": "history_id",
        "rewind_rows": 100000,
        "min_writes_per_min": 60,
    },
    "F89-R": {
        "host": "192.168.127.41",
        "node": "db01",
        "mode": "login-disable",
        "role": "petition_app",
        "min_sessions": 2,
    },
    "F90-R": {
        "host": "192.168.133.31",
        "node": "dbsvr01",
        "mode": "column-rename",
        "table": "petition",
        "column": "category",
        "new_name": "petition_type",
        "probe_index": "petition_receipt_no_key",
        "min_reads_per_min": 60,
    },
    "F38-P": {
        "host": "192.168.127.41",
        "node": "db01",
        "mode": "read-only-default",
        "setting": "default_transaction_read_only",
        "probe_table": "petition_history",
        "min_writes_per_min": 60,
    },
    "F92-R": {
        "host": "192.168.133.31",
        "node": "dbsvr01",
        "mode": "migration-queue",
        "unit": "records-stats-export",
        "description": "Petition records export for the statistics office",
        "app_name": "records-stats",
        "tables": "petition petition_answer petition_history petition_archive petition_history_archive",
        "out_dir": "/pgdata/backup",
        "table": "petition",
        "add_column": "reply_channel",
        "add_column_type": "varchar(20)",
        "migration_unit": "petition-schema-update",
        "min_reads_per_min": 300,
        "runtime_seconds": 1500,
    },
    "F96-R": {
        "host": "192.168.133.31",
        "node": "dbsvr01",
        "mode": "table-drop",
        "table": "department",
        "probe_index": "petition_receipt_no_key",
        "min_reads_per_min": 60,
    },
    "F97-R": {
        "host": "192.168.127.41",
        "node": "db01",
        "mode": "backfill-cancel",
        "table": "petition_history",
        "index_columns": "actor_id, created_at",
        "copy_rows": 100000,
        "min_writes_per_min": 60,
    },
    "F88-P": {
        "host": "192.168.127.41",
        "node": "db01",
        "mode": "sequence-rewind",
        "table": "petition",
        "column": "petition_id",
        "rewind_rows": 100000,
        "min_writes_per_min": 12,
    },
    "F96-H": {
        "host": "192.168.133.31",
        "node": "dbsvr01",
        "mode": "grant-reconcile",
        "role": "petition_app",
        "leave_out": "department",
        "probe_index": "petition_receipt_no_key",
        "min_reads_per_min": 60,
    },
}
KEYS = {"host", "node", "unit", "description", "app_name", "table", "lock_mode", "runtime_seconds"}
DROP_INDEX_KEYS = {"host", "node", "mode", "table", "index", "load_pct", "max_reads_per_min"}
EXPORT_KEYS = {"host", "node", "mode", "unit", "description", "app_name", "tables", "lock_mode", "out_dir",
               "probe_table", "min_writes_per_min", "runtime_seconds"}
SEQUENCE_KEYS = {"host", "node", "mode", "table", "column", "rewind_rows", "min_writes_per_min"}
ROLE_KEYS = {"host", "node", "mode", "role", "min_sessions"}
COLUMN_KEYS = {"host", "node", "mode", "table", "column", "new_name", "probe_index", "min_reads_per_min"}
READONLY_KEYS = {"host", "node", "mode", "setting", "probe_table", "min_writes_per_min"}
QUEUE_KEYS = {"host", "node", "mode", "unit", "description", "app_name", "tables", "out_dir", "table", "add_column",
              "add_column_type", "migration_unit", "min_reads_per_min", "runtime_seconds"}
EXPORT_PIN_KEYS = {"host", "node", "mode", "unit", "description", "app_name", "pin", "tables", "out_dir",
                   "min_pinned_rows", "max_reads_per_min", "runtime_seconds"}
TABLE_DROP_KEYS = {"host", "node", "mode", "table", "probe_index", "min_reads_per_min"}
BACKFILL_KEYS = {"host", "node", "mode", "table", "index_columns", "copy_rows", "min_writes_per_min"}
GRANT_KEYS = {"host", "node", "mode", "role", "leave_out", "probe_index", "min_reads_per_min"}
MODES = ("drop-index", "export", "sequence-rewind", "login-disable", "column-rename", "read-only-default",
         "migration-queue", "export-pin", "table-drop", "backfill-cancel", "grant-reconcile")


# Mode drop-index (F81-R) since the lock-wait fix of 2026-12-10: preflight also refuses, last, while a client session has
# held a transaction open for more than 30 seconds (the drop would queue behind it); state counts the operator's DROP
# still waiting for its lock as the change, and every take-back ends that statement first (vmdb_executor_common
# OP_DDL_WAIT_FUNCTIONS). The saved definition is no longer a boot file: a drop that landed survives a reboot and cleanup
# needs the definition to build it again.
def check_drop_index(p: dict[str, Any]) -> list[str]:
    vm.exact_keys(p, DROP_INDEX_KEYS, PROFILE_ID)
    node = vm.vm_named(p, ("db",))
    if node != vm.testbed_of(p).role_vm("db"):
        raise ExecutorError("vmdb executors run on the testbed's database VM")
    if p["table"] not in db.TABLES:
        raise ExecutorError(f"table must be one of {db.TABLES}")
    index = db.index_name(p["index"])
    load = vm.integer(p["load_pct"], "load_pct", 100, 400)
    max_reads = vm.integer(p["max_reads_per_min"], "max_reads_per_min", 60, 6000)
    return [p["table"], index, str(load), str(db.PROBE_SECONDS), str(max_reads), str(db.LONG_XACT_SECONDS)]


# Mode export (added for F86-R, the modes above stay as they were): a records export job on the database VM (no operator
# path: a named data job, started as root like the other named jobs). The named transient unit runs psql as the postgres
# account under the contract's application_name; psql reads one script (BEGIN; LOCK TABLE <tables> IN <mode> MODE; COPY
# <table> TO STDOUT per table; COMMIT) and its output goes through xz into <out_dir>/<unit>.tsv.xz, so the lock lasts as
# long as the copy and the compressor take. Preflight refuses unless the portal writes to the probe table at the
# contract's rate now (vmdb_executor_common EXPORT_BODY). The guard is armed first (stop the unit, end the sessions of the
# application_name, remove the file); cleanup does the same.
#
# F86-R's first design (2026-12-08, KnowBe4 2025-10-13 rebuilt on db01) used this mode: an export for the audit office
# locked the five petition tables IN SHARE MODE, so every submission waited too and, under the heavier resident load of
# 2026-12-09, the waiting submissions timed out at the client (the runner's mandatory abort). F86-R now uses mode
# export-pin below; this mode keeps its behaviour and parameters and has no contract.
def check_export(p: dict[str, Any]) -> list[str]:
    vm.exact_keys(p, EXPORT_KEYS, PROFILE_ID)
    head = db.common_args(p)
    tables = p["tables"].split(" ") if isinstance(p["tables"], str) else []
    if not tables or len(set(tables)) != len(tables) or any(t not in db.EXPORT_TABLES for t in tables):
        raise ExecutorError(f"tables must be distinct names from {db.EXPORT_TABLES}, space separated")
    if p["lock_mode"] not in db.EXPORT_LOCK_MODES:
        raise ExecutorError(f"lock_mode must be one of {db.EXPORT_LOCK_MODES}")
    if p["out_dir"] not in db.EXPORT_OUT_DIRS:
        raise ExecutorError(f"out_dir must be one of {db.EXPORT_OUT_DIRS}")
    if p["probe_table"] not in tables:
        raise ExecutorError("probe_table must be one of the exported tables")
    writes = vm.integer(p["min_writes_per_min"], "min_writes_per_min", 60, 3000)
    runtime = vm.integer(p["runtime_seconds"], "runtime_seconds", 300, 1800)
    return [*head, db.export_script(tables, p["lock_mode"]), " ".join(tables), p["out_dir"], p["probe_table"],
            str(writes), str(db.EXPORT_PROBE_SECONDS), str(db.EXPORT_MIN_FREE_MIB), str(runtime)]


# Mode sequence-rewind (added for F88-R, the modes above stay as they were): an operator's change to a key generator
# through the operator path. The operator logs in to the database VM and, with `sudo -u postgres psql`, runs the sequence
# line of a dump taken earlier, SELECT pg_catalog.setval('<the column's sequence>', <newest key - rewind_rows>, true), so
# the identity generator of the table stands behind its newest key and every insert that takes a key from it hits the
# primary key (vmdb_executor_common SEQUENCE_BODY). Preflight refuses unless the rewound keys are taken and the portal
# writes to the table at the contract's rate now. The guard is armed first with the value saved right before the
# change; cleanup has the operator set it forward again, and the executor sets whatever is left as root.
#
# F88-R (RevenueCat 2022-11-23 rebuilt on the SMS testbed): the operator finishes a reload of petition_history by
# running the sequence line of the dump taken when the work began; history_id's generator stands about 100,000 keys
# (about nine hours of the portal's history writes) behind the newest row. Every submission and staff action inserts a
# history row in its transaction, so all of them fail on petition_history_pkey with 503; reads are untouched.
def check_sequence_rewind(p: dict[str, Any]) -> list[str]:
    vm.exact_keys(p, SEQUENCE_KEYS, PROFILE_ID)
    node = vm.vm_named(p, ("db",))
    if node != vm.testbed_of(p).role_vm("db"):
        raise ExecutorError("vmdb executors run on the testbed's database VM")
    if p["table"] not in db.SEQUENCE_KEYS:
        raise ExecutorError(f"table must be one of {tuple(db.SEQUENCE_KEYS)}")
    if p["column"] != db.SEQUENCE_KEYS[p["table"]]:
        raise ExecutorError(f"column must be the key of {p['table']} ({db.SEQUENCE_KEYS[p['table']]})")
    rewind = vm.integer(p["rewind_rows"], "rewind_rows", 1000, 1000000)
    writes = vm.integer(p["min_writes_per_min"], "min_writes_per_min", 10, 3000)
    return [p["table"], p["column"], str(rewind), str(writes), str(db.SEQUENCE_PROBE_SECONDS),
            str(db.SEQUENCE_TAKEN_PCT)]


# Mode login-disable (added for F89-R, the modes above stay as they were): an operator's step of a credential rotation
# through the operator path. The operator logs in to the database VM and, with `sudo -u postgres psql`, retires the
# application's role while the application still uses it: ALTER ROLE <role> NOLOGIN, then
# SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = '<role>' (vmdb_executor_common ROLE_BODY).
# Preflight refuses unless the role can log in and holds the contract's number of sessions now. The guard is armed first
# and lets the role log in again; cleanup has the operator do it, and the executor does whatever is left as root.
#
# F89-R (Harness 2026-01-08 rebuilt on db01): during a scheduled credential rotation the step that disables the old
# database account runs while the portal still connects with it. Both WAS pools lose their connections at once and every
# connection they open again is refused ('role "petition_app" is not permitted to log in'), so every portal request that
# needs the database answers 503 or 500 within milliseconds until the role can log in again.
def check_login_disable(p: dict[str, Any]) -> list[str]:
    vm.exact_keys(p, ROLE_KEYS, PROFILE_ID)
    node = vm.vm_named(p, ("db",))
    if node != vm.testbed_of(p).role_vm("db"):
        raise ExecutorError("vmdb executors run on the testbed's database VM")
    if p["role"] not in db.APP_ROLES:
        raise ExecutorError(f"role must be one of {db.APP_ROLES}")
    sessions = vm.integer(p["min_sessions"], "min_sessions", 1, 80)
    return [p["role"], str(sessions)]


# Mode column-rename (added for F90-R, the modes above stay as they were): an operator applies the next release's schema
# step before the release, through the operator path. The operator logs in to the database VM and, with
# `sudo -u postgres psql`, runs ALTER TABLE <table> RENAME COLUMN <column> TO <new_name> while the running WAR still names
# <column> (vmdb_executor_common COLUMN_BODY). Preflight refuses unless the portal reads the table through the probe index
# (the path whose statements name the column) at the contract's rate now and no transaction has been open for long. The
# guard is armed first and renames the column back; cleanup has the operator do it, and the executor does what is left.
# Since the lock-wait fix of 2026-12-10 the rename still waiting for its lock counts as the change and every take-back
# ends it first (vmdb_executor_common OP_DDL_WAIT_FUNCTIONS); the long-transaction check runs last in preflight.
#
# F90-R (Onfido 2024-10-18 rebuilt on the SMS testbed): the next release of the portal renames petition.category to
# petition_type, and its schema step runs before its WAR. The receipt lookup (30 % of the journeys, no login) and the
# submission (8 %) name category, so both answer 503 within milliseconds ('column p.category does not exist', 'column
# "category" of relation "petition" does not exist'); every other path runs as before.
def check_column_rename(p: dict[str, Any]) -> list[str]:
    vm.exact_keys(p, COLUMN_KEYS, PROFILE_ID)
    node = vm.vm_named(p, ("db",))
    if node != vm.testbed_of(p).role_vm("db"):
        raise ExecutorError("vmdb executors run on the testbed's database VM")
    table = p["table"]
    if table not in db.RENAME_COLUMNS:
        raise ExecutorError(f"table must be one of {tuple(db.RENAME_COLUMNS)}")
    if p["column"] not in db.RENAME_COLUMNS[table]:
        raise ExecutorError(f"column must be one of {db.RENAME_COLUMNS[table]} of {table}")
    new = db.column_name(p["new_name"], "new_name")
    if new == p["column"]:
        raise ExecutorError("new_name must differ from column")
    if p["probe_index"] not in db.RENAME_INDEXES[table]:
        raise ExecutorError(f"probe_index must be one of {db.RENAME_INDEXES[table]}")
    reads = vm.integer(p["min_reads_per_min"], "min_reads_per_min", 10, 3000)
    return [table, p["column"], new, p["probe_index"], str(reads), str(db.COLUMN_PROBE_SECONDS),
            str(db.LONG_XACT_SECONDS)]


# Mode read-only-default (added for F38-P, the modes above stay as they were): an operator's SQL session makes the whole
# instance read-only through the operator path. The operator logs in to the database VM and, with `sudo -u postgres psql`,
# runs ALTER SYSTEM SET <setting> = on and SELECT pg_reload_conf() (vmdb_executor_common READONLY_BODY). Preflight refuses
# unless the setting is off as installed with no database or role setting naming it, and the portal writes to the probe
# table at the contract's rate now. The guard is armed first and resets the setting; cleanup has the operator do it, and
# the executor does whatever is left as root.
#
# F38-P (Vapi 2025-01-21 rebuilt on db01, the PostgreSQL counterpart of F38-R): after the reload every session of the
# instance starts its transactions read-only. The portal's submissions (INSERT) and staff actions (SELECT ... FOR UPDATE,
# UPDATE) answer 503 within milliseconds ('cannot execute ... in a read-only transaction'); its lookups, lists, searches,
# logins and statistics run as before.
def check_read_only_default(p: dict[str, Any]) -> list[str]:
    vm.exact_keys(p, READONLY_KEYS, PROFILE_ID)
    node = vm.vm_named(p, ("db",))
    if node != vm.testbed_of(p).role_vm("db"):
        raise ExecutorError("vmdb executors run on the testbed's database VM")
    if p["setting"] not in db.READONLY_SETTINGS:
        raise ExecutorError(f"setting must be one of {db.READONLY_SETTINGS}")
    if p["probe_table"] not in db.READONLY_PROBE_TABLES:
        raise ExecutorError(f"probe_table must be one of {db.READONLY_PROBE_TABLES}")
    writes = vm.integer(p["min_writes_per_min"], "min_writes_per_min", 10, 3000)
    return [p["setting"], p["probe_table"], str(writes), str(db.READONLY_PROBE_SECONDS)]


# Mode migration-queue (added for F92-R, the modes above stay as they were): an operator's schema migration queues behind
# a long reader and the table's statements queue behind the migration. A records export job (a named transient unit as
# root, psql as postgres under the contract's application_name, one REPEATABLE READ READ ONLY transaction that copies
# the contract's tables in order through xz, no LOCK statement) holds the first table's ACCESS SHARE until it commits;
# once it holds it, the operator logs in and starts ALTER TABLE <table> ADD COLUMN <column> <type> as a named transient
# unit (`sudo systemd-run --unit=<migration_unit> --uid=postgres psql -X -d petition -c "<ALTER>"`), lock_timeout 0 as
# installed (vmdb_executor_common QUEUE_BODY). Preflight refuses unless the portal scans the table at the contract's rate
# now and no transaction has been open for long. The guard is armed before the export starts; cleanup has the operator
# cancel the waiting ALTER, and root stops both units, ends the export's sessions, removes the file and drops the column
# if the ALTER got through.
#
# F92-R (Honeycomb 2024-08-06 rebuilt on the SMS testbed, the VM counterpart of F66-R): while an export for the statistics
# office copies the petition tables (about 15 minutes of COPY and xz on dbsvr01), the operator runs the next release's
# migration that adds a nullable column to petition. The ALTER waits behind the export's read; every lookup, list,
# search, submission and staff action on petition waits behind the ALTER holding its pool connection, both pools of 40
# fill within seconds and every further request fails after the pool's 3-second wait.
def check_migration_queue(p: dict[str, Any]) -> list[str]:
    vm.exact_keys(p, QUEUE_KEYS, PROFILE_ID)
    head = db.common_args(p)
    tables = p["tables"].split(" ") if isinstance(p["tables"], str) else []
    if not tables or len(set(tables)) != len(tables) or any(t not in db.EXPORT_TABLES for t in tables):
        raise ExecutorError(f"tables must be distinct names from {db.EXPORT_TABLES}, space separated")
    if p["table"] not in db.QUEUE_TABLES:
        raise ExecutorError(f"table must be one of {db.QUEUE_TABLES}")
    if tables[0] != p["table"]:
        raise ExecutorError("the export copies the migration's table first (it holds that table from the start)")
    if p["out_dir"] not in db.EXPORT_OUT_DIRS:
        raise ExecutorError(f"out_dir must be one of {db.EXPORT_OUT_DIRS}")
    column = db.column_name(p["add_column"], "add_column")
    if p["add_column_type"] not in db.QUEUE_COLUMN_TYPES:
        raise ExecutorError(f"add_column_type must be one of {db.QUEUE_COLUMN_TYPES}")
    mig_unit = vm.neutral_name(p["migration_unit"], "migration_unit")
    if mig_unit == head[0]:
        raise ExecutorError("migration_unit must differ from unit")
    reads = vm.integer(p["min_reads_per_min"], "min_reads_per_min", 60, 6000)
    runtime = vm.integer(p["runtime_seconds"], "runtime_seconds", 300, 1800)
    return [*head, db.queue_export_script(tables), " ".join(tables), p["out_dir"], p["table"], column,
            p["add_column_type"], mig_unit, str(reads), str(db.QUEUE_PROBE_SECONDS), str(db.EXPORT_MIN_FREE_MIB),
            str(runtime), str(db.LONG_XACT_SECONDS), str(db.QUEUE_LOCK_WAIT_SECONDS)]


# Mode export-pin (added for F86-R's rebuild 2026-12-09, the modes above stay as they were): a records export job on the
# database VM (no operator path: a named data job, started as root like the other named jobs) whose first statement pins
# a row set with SELECT ... FOR SHARE. The named transient unit runs psql as the postgres account under the contract's
# application_name; psql reads one script (BEGIN; COPY (<row set> FOR SHARE) TO STDOUT; COPY <table> TO STDOUT per table;
# COMMIT) and its output goes through xz into <out_dir>/<unit>.tsv.xz, so the pinned rows stay locked as long as the copy
# and the compressor take. Preflight refuses unless the row set holds the contract's rows now and the portal's receipt
# lookups stay at or under the contract's rate (vmdb_executor_common EXPORT_PIN_BODY). The guard is armed first (stop the
# unit, end the sessions of the application_name, remove the file); cleanup does the same.
#
# F86-R (KnowBe4 2025-10-13 rebuilt on db01): an export for the audit office first copies the open petitions with
# SELECT ... FOR SHARE (so their state cannot change until the copies of history and answers are done), then streams the
# five petition tables, about 3.2 GB of text, through xz (about 15 minutes on db01). The shared row locks let lookups,
# lists, searches and new submissions through, but every staff action on an open petition (SELECT ... FOR UPDATE, then
# UPDATE) waits behind them holding its pool connection; each pool of 40 fills with waiting staff actions within minutes
# and every further request fails after the pool's 3-second wait. The waiting staff actions also hold their web server
# workers until the server's own read timeout (Ubuntu's Timeout 300; the timeout=30 on the balancer ProxyPass only bounds
# the wait for a free member), so only at the quietest resident load (receipt lookups up to about 450 a minute, the
# values of KST 4 and 5 o'clock) do the remaining workers take the pool-wait failures and the submissions the runner
# watches still answer within the load generator's time limit.
def check_export_pin(p: dict[str, Any]) -> list[str]:
    vm.exact_keys(p, EXPORT_PIN_KEYS, PROFILE_ID)
    head = db.common_args(p)
    if p["pin"] not in db.PIN_ROWSETS:
        raise ExecutorError(f"pin must be one of {tuple(db.PIN_ROWSETS)}")
    tables = p["tables"].split(" ") if isinstance(p["tables"], str) else []
    if not tables or len(set(tables)) != len(tables) or any(t not in db.EXPORT_TABLES for t in tables):
        raise ExecutorError(f"tables must be distinct names from {db.EXPORT_TABLES}, space separated")
    if p["out_dir"] not in db.EXPORT_OUT_DIRS:
        raise ExecutorError(f"out_dir must be one of {db.EXPORT_OUT_DIRS}")
    pinned = vm.integer(p["min_pinned_rows"], "min_pinned_rows", 100, 100000)
    reads = vm.integer(p["max_reads_per_min"], "max_reads_per_min", 60, 6000)
    runtime = vm.integer(p["runtime_seconds"], "runtime_seconds", 300, 1800)
    rowset = db.PIN_ROWSETS[p["pin"]]
    return [*head, db.export_pin_script(p["pin"], tables), " ".join(tables), p["out_dir"], rowset["count"], str(pinned),
            rowset["traffic_index"], str(reads), str(db.PIN_PROBE_SECONDS), str(db.EXPORT_MIN_FREE_MIB), str(runtime)]


# Mode table-drop (added for F96-R, the modes above stay as they were): an operator runs, on the live database, the first
# step of a migration meant for another database, through the operator path. The operator logs in to the database VM and,
# with `sudo -u postgres psql`, runs DROP TABLE <table> CASCADE (vmdb_executor_common TABLE_DROP_BODY). Preflight refuses
# unless the table holds rows, no transaction has been open for long and the portal reads through the probe index (the
# path whose statement names the table) at the contract's rate now. Before the guard is armed the node writes a copy of
# the table and of the foreign keys that point at it; cleanup has the operator restore the copy, and the executor brings
# back whatever is still missing as root. Since the lock-wait fix of 2026-12-10 the drop still waiting for its locks counts
# as the change, every take-back ends it first and the copy goes only once nothing waits and everything is back
# (vmdb_executor_common OP_DDL_WAIT_FUNCTIONS); the long-transaction check runs last in preflight.
#
# F96-R (Resend 2024-02-21 rebuilt on the SMS testbed): the department table (300 rows) is dropped with the three foreign
# keys that point at it. The receipt lookup (no login) and the department statistics join it, so both answer 503 within
# milliseconds ('relation "department" does not exist'); submissions, lists, searches, staff work and logins run as before.
def check_table_drop(p: dict[str, Any]) -> list[str]:
    vm.exact_keys(p, TABLE_DROP_KEYS, PROFILE_ID)
    node = vm.vm_named(p, ("db",))
    if node != vm.testbed_of(p).role_vm("db"):
        raise ExecutorError("vmdb executors run on the testbed's database VM")
    if p["table"] not in db.TABLE_DROP_TABLES:
        raise ExecutorError(f"table must be one of {db.TABLE_DROP_TABLES}")
    if p["probe_index"] not in db.TABLE_DROP_INDEXES:
        raise ExecutorError(f"probe_index must be one of {db.TABLE_DROP_INDEXES}")
    reads = vm.integer(p["min_reads_per_min"], "min_reads_per_min", 10, 3000)
    return [p["table"], p["probe_index"], str(reads), str(db.TABLE_PROBE_SECONDS), str(db.LONG_XACT_SECONDS)]


# Mode backfill-cancel (added for F97-R, the modes above stay as they were): an operator's online backfill, started by
# hand and then cancelled, through the operator path. The operator logs in to the database VM and, with
# `sudo -u postgres psql`, builds a shadow copy of one application table with the new index (CREATE TABLE ... (LIKE ...
# INCLUDING ALL), CREATE INDEX, a first batch of rows), then cancels; the cleanup step moves the live table to the hold
# name instead of the shadow (ALTER TABLE <table> RENAME TO _<table>_old) (vmdb_executor_common BACKFILL_BODY). Preflight
# refuses unless the live table stands alone (no hold, no shadow), no transaction has been open for long and the portal
# writes to the table at the contract's rate now. Cleanup has the operator move the table back and drop the shadow, and
# the executor does whatever is left as root.
#
# F97-R (GitHub 2026-07-24 rebuilt on the civil-petition testbed): the petition history table moves to the hold name.
# Submissions and staff actions write a history row in their transaction, so both answer 503 within milliseconds
# ('relation "petition_history" does not exist'); lookups, lists, searches, the staff inbox, statistics and logins run
# as before, and the rows wait under the hold name.
def check_backfill_cancel(p: dict[str, Any]) -> list[str]:
    vm.exact_keys(p, BACKFILL_KEYS, PROFILE_ID)
    node = vm.vm_named(p, ("db",))
    if node != vm.testbed_of(p).role_vm("db"):
        raise ExecutorError("vmdb executors run on the testbed's database VM")
    if p["table"] not in db.BACKFILL_TABLES:
        raise ExecutorError(f"table must be one of {tuple(db.BACKFILL_TABLES)}")
    if p["index_columns"] not in db.BACKFILL_TABLES[p["table"]]:
        raise ExecutorError(f"index_columns must be one of {db.BACKFILL_TABLES[p['table']]}")
    rows = vm.integer(p["copy_rows"], "copy_rows", 1000, 500000)
    writes = vm.integer(p["min_writes_per_min"], "min_writes_per_min", 10, 3000)
    return [p["table"], p["index_columns"], str(rows), str(writes), str(db.BACKFILL_PROBE_SECONDS),
            str(db.LONG_XACT_SECONDS)]


# Mode grant-reconcile (added for F96-H, the modes above stay as they were): an operator reconciles the application
# role's table privileges with a declared set, through the operator path. The operator logs in to the database VM and,
# with `sudo -u postgres psql`, runs REVOKE ALL ON ALL TABLES IN SCHEMA public FROM <role>; GRANT SELECT, INSERT, UPDATE,
# DELETE ON <every table but the left-out one> TO <role> as one command (vmdb_executor_common GRANT_BODY). Preflight
# refuses unless the role holds every privilege on every table, the schema's tables are the known set, and the portal
# reads through the probe index at the contract's rate now. The guard is armed first and grants everything back; cleanup
# has the operator do it, and the executor does whatever is left as root. The state is read from the catalog.
#
# F96-H (Inngest 2026-07-16 rebuilt on the SMS testbed): the declared set leaves out the department table, so the role
# loses every privilege on it. The receipt lookup (no login) and the department statistics join it, and a submission's
# foreign key check reads it as its owner, the role: all three answer 503 within milliseconds ('permission denied for
# table department'); lists, searches, staff work and logins run as before.
def check_grant_reconcile(p: dict[str, Any]) -> list[str]:
    vm.exact_keys(p, GRANT_KEYS, PROFILE_ID)
    node = vm.vm_named(p, ("db",))
    if node != vm.testbed_of(p).role_vm("db"):
        raise ExecutorError("vmdb executors run on the testbed's database VM")
    if p["role"] not in db.APP_ROLES:
        raise ExecutorError(f"role must be one of {db.APP_ROLES}")
    if p["leave_out"] not in db.GRANT_LEAVE_OUT:
        raise ExecutorError(f"leave_out must be one of {db.GRANT_LEAVE_OUT}")
    if p["probe_index"] not in db.GRANT_INDEXES:
        raise ExecutorError(f"probe_index must be one of {db.GRANT_INDEXES}")
    reads = vm.integer(p["min_reads_per_min"], "min_reads_per_min", 10, 3000)
    return [p["role"], p["leave_out"], " ".join(db.GRANT_TABLES), p["probe_index"], str(reads),
            str(db.GRANT_PROBE_SECONDS)]


def check_parameters(p: dict[str, Any]) -> list[str]:
    if isinstance(p, dict) and "mode" in p:
        if p["mode"] not in MODES:
            raise ExecutorError(f"mode must be one of {MODES}")
        if p["mode"] == "export":
            return check_export(p)
        if p["mode"] == "sequence-rewind":
            return check_sequence_rewind(p)
        if p["mode"] == "login-disable":
            return check_login_disable(p)
        if p["mode"] == "column-rename":
            return check_column_rename(p)
        if p["mode"] == "read-only-default":
            return check_read_only_default(p)
        if p["mode"] == "migration-queue":
            return check_migration_queue(p)
        if p["mode"] == "export-pin":
            return check_export_pin(p)
        if p["mode"] == "table-drop":
            return check_table_drop(p)
        if p["mode"] == "backfill-cancel":
            return check_backfill_cancel(p)
        if p["mode"] == "grant-reconcile":
            return check_grant_reconcile(p)
        return check_drop_index(p)
    vm.exact_keys(p, KEYS, PROFILE_ID)
    head = db.common_args(p)
    if p["table"] not in db.TABLES:
        raise ExecutorError(f"table must be one of {db.TABLES}")
    if p["lock_mode"] not in db.LOCK_MODES:
        raise ExecutorError(f"lock_mode must be one of {db.LOCK_MODES}")
    runtime = vm.integer(p["runtime_seconds"], "runtime_seconds", 30, 1800)
    sql = f"LOCK TABLE {p['table']} IN {p['lock_mode']} MODE"
    return [*head, "lock", sql, "1", str(runtime)]


def validate(scenario_id: str, params: dict[str, Any], profile: dict[str, Any]) -> None:
    vm.contract_lookup(CONTRACTS, scenario_id, params, profile, "database lock")
    check_parameters(params)


def build_invocation(plan: dict[str, Any], action: str) -> tuple[list[str], bytes]:
    instance = profile_instance(plan, PROFILE_ID)
    p = instance["parameters"]
    validate(plan["scenario"]["id"], p, {})
    args = check_parameters(p)
    vm.check_vm_location(instance, p)
    if p.get("mode") == "drop-index":
        return vm.vm_invocation(plan, action, p, db.DDL_BODY, args, vm.operator_dispatch())
    if p.get("mode") == "export":
        return vm.vm_invocation(plan, action, p, db.EXPORT_BODY, args)
    if p.get("mode") == "sequence-rewind":
        return vm.vm_invocation(plan, action, p, db.SEQUENCE_BODY, args, vm.operator_dispatch())
    if p.get("mode") == "login-disable":
        return vm.vm_invocation(plan, action, p, db.ROLE_BODY, args, vm.operator_dispatch())
    if p.get("mode") == "column-rename":
        return vm.vm_invocation(plan, action, p, db.COLUMN_BODY, args, vm.operator_dispatch())
    if p.get("mode") == "read-only-default":
        return vm.vm_invocation(plan, action, p, db.READONLY_BODY, args, vm.operator_dispatch())
    if p.get("mode") == "migration-queue":
        return vm.vm_invocation(plan, action, p, db.QUEUE_BODY, args, vm.operator_dispatch())
    if p.get("mode") == "export-pin":
        return vm.vm_invocation(plan, action, p, db.EXPORT_PIN_BODY, args)
    if p.get("mode") == "table-drop":
        return vm.vm_invocation(plan, action, p, db.TABLE_DROP_BODY, args, vm.operator_dispatch())
    if p.get("mode") == "backfill-cancel":
        return vm.vm_invocation(plan, action, p, db.BACKFILL_BODY, args, vm.operator_dispatch())
    if p.get("mode") == "grant-reconcile":
        return vm.vm_invocation(plan, action, p, db.GRANT_BODY, args, vm.operator_dispatch())
    return vm.vm_invocation(plan, action, p, db.NODE_BODY, args)


if __name__ == "__main__":
    cli(PROFILE_ID, build_invocation, validate)
