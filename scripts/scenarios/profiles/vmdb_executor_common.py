#!/usr/bin/env python3
"""Shared body of the db01 executors vmdb.lock and vmdb.workload (docs/spec-testbed-vm-3tier.md §6-1).

The VM counterparts of the db.* executors, through psql on db01 itself. The session runs as the
postgres OS account (setpriv, no PAM session and no log line) inside a named transient unit (the
contract's unit name and description, a maintenance job's plain words), and it names itself with the
contract's application_name so the undo can end exactly its own backends: stopping psql does not end a
backend that sits in pg_sleep or a long statement (no client_connection_check_interval).

What reaches 119 (no DPM here, design §1): the unit's journal lines, the processes in the process
sample, db01's CPU, memory and IO series, and server log lines that match the log monitor patterns
(lock waits past deadlock_timeout, statement errors). The connection lines are LOG level and stay in
db01's local server log (§6-4).
"""
from __future__ import annotations

import re
from typing import Any

from executor_common import ExecutorError
import vm_executor_common as vm

DB_NAME = "petition"
TABLES = ("petition", "petition_history", "petition_answer", "petition_attachment", "app_user",
          "department", "stats_dept_monthly", "batch_run")
LOCK_MODES = ("ACCESS EXCLUSIVE", "EXCLUSIVE", "SHARE ROW EXCLUSIVE", "SHARE")
# Read statements a workload may repeat. Each scans a large table the application reads with an index.
STATEMENTS = {
    "petition-title-scan": "SELECT count(*) FROM petition WHERE title LIKE '%' || md5(random()::text) || '%'",
    "history-note-scan": "SELECT count(*) FROM petition_history WHERE note LIKE '%' || md5(random()::text) || '%'",
    "petition-body-scan": "SELECT count(*) FROM petition WHERE body LIKE '%' || md5(random()::text) || '%'",
}
APP_NAME_KEYS = ("app_name",)


def app_name(value: Any) -> str:
    return vm.neutral_name(value, "app_name")


def common_args(p: dict[str, Any]) -> list[str]:
    node = vm.vm_named(p, ("db",))
    if node != vm.testbed_of(p).role_vm("db"):
        raise ExecutorError("vmdb executors run on the testbed's database VM")
    return [vm.neutral_name(p["unit"], "unit"), vm.description(p["description"]), app_name(p["app_name"])]


# set -- <act> <unit> <description> <app name> <kind> <sql> <sessions> <runtime>
NODE_BODY = vm.UNIT_FUNCTIONS + br'''act="$1"; unit="$2"; description="$3"; app="$4"; kind="$5"; sql="$6"; sessions="$7"; runtime="$8"
job="$unit"
db="${PETITION_DB:-petition}"
pg_setpriv="${PG_SETPRIV:-setpriv}"
as_postgres() { "$pg_setpriv" --reuid=postgres --regid=postgres --init-groups --reset-env -- "$@"; }
backends() {
  as_postgres psql -X -q -At -d "$db" -c "SELECT count(*) FROM pg_stat_activity WHERE application_name = '$app' AND pid <> pg_backend_pid()"
}
end_backends() {
  as_postgres psql -X -q -At -d "$db" -c "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE application_name = '$app' AND pid <> pg_backend_pid()" >/dev/null
}
state() {
  if unit_active || [[ "$(backends)" != 0 ]]; then echo ours; return 0; fi
  echo default
}
check() {
  command -v psql >/dev/null
  [[ "$(as_postgres psql -X -q -At -d "$db" -c 'SELECT 1')" == 1 ]] || { echo "psql cannot reach $db" >&2; exit 1; }
  if unit_active; then echo "$unit is already running" >&2; exit 1; fi
}
undo_body() {
  unit_undo
  printf '%q --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -At -d %q -c %q >/dev/null || true\n' \
    "$pg_setpriv" "$db" "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE application_name = '$app' AND pid <> pg_backend_pid()"
}
apply() {
  if [[ "$kind" == lock ]]; then
    unit_start /usr/bin/env PGAPPNAME="$app" "$pg_setpriv" --reuid=postgres --regid=postgres --init-groups -- \
      psql -X -q -d "$db" -c "BEGIN; $sql; SELECT pg_sleep($runtime); COMMIT;"
  else
    unit_start /usr/bin/env PGAPPNAME="$app" "$pg_setpriv" --reuid=postgres --regid=postgres --init-groups -- \
      /bin/bash -c 'end=$(( SECONDS + $2 )); for _ in $(seq 1 "$3"); do ( while (( SECONDS < end )); do psql -X -q -d "$4" -c "$1" >/dev/null || sleep 1; done ) & done; wait' \
      workload "$sql" "$runtime" "$sessions" "$db"
  fi
  local _
  for _ in $(seq 1 25); do if unit_active; then return 0; fi; sleep 0.2; done
  unit_active
}
remove() { unit_stop; end_backends; }
'''


# vmdb.lock mode drop-index (an operator's DDL, design 6-1 change cause through the operator path, 6-2 Q35): the operator
# logs in and drops one index of an application table with `sudo -u postgres psql` (ALTER TABLE ... DROP CONSTRAINT when a
# constraint owns the index). The sudo COMMAND= line in auth.log is the change's own trace. The undo builds the same
# definition again, read from the catalog right before the change (pg_get_constraintdef or pg_get_indexdef), so the
# undo cannot drift from what the server had.
#
# Preflight measures whether the change will hurt (principle 9): how often the application reads through the index now
# (the index's idx_scan over a few seconds) times what one read costs without it (one serial full scan of the table with
# the index's first column compared, timed), against the server's cores. Below the contract's percent the run is refused:
# at a quiet hour the scans fit in the cores and only slow the reads a little. Above the contract's reads per minute the
# run is refused too (added 2026-12-09 with the heavier resident load, when the web server had 150 workers): above it,
# in the simulation, the requests waiting out the pool held every web server worker and the run would end in the abort.
# The web server has 400 workers since 2026-12-31; the bound stays so the fault runs in the hours worked out for it.
INDEX_NAME = re.compile(r"^[a-z][a-z0-9_]{2,62}$")
PROBE_SECONDS = 6


def index_name(value: Any) -> str:
    if not isinstance(value, str) or not INDEX_NAME.fullmatch(value):
        raise ExecutorError("index must be a lowercase PostgreSQL identifier")
    words = set(re.split(r"_", value))
    for word in vm.FORBIDDEN_WORDS:
        if word in words or (len(word) > 3 and word in value):
            raise ExecutorError(f"index must not carry the word {word}")
    return value


# set -- <act> <table> <index> <load percent> <probe seconds> <max reads per minute> <long transaction seconds>
DDL_BODY = vm.OPERATOR_FUNCTIONS + br'''act="$1"; table="$2"; index="$3"; load_pct="$4"; probe="$5"; max_reads="$6"; long_s="$7"
job="ddl-$index"; op_ddls=("ALTER TABLE $table DROP CONSTRAINT $index" "DROP INDEX $index")
db="${PETITION_DB:-petition}"
pg_setpriv="${PG_SETPRIV:-setpriv}"
state_root="${OPSJOB_STATE_ROOT:-/var/lib/opsjobs}"
deffile="$state_root/$job.sql"
as_postgres() { "$pg_setpriv" --reuid=postgres --regid=postgres --init-groups --reset-env -- "$@"; }
pq() { as_postgres psql -X -q -At -d "$db" -c "$1"; }
# The index, valid, on the contract's table (a constraint's index included).
present() {
  [[ "$(pq "SELECT count(*) FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid WHERE c.relname = '$index' AND i.indrelid = '$table'::regclass AND i.indisvalid")" == 1 ]]
}
# The statement that builds it again: the owning constraint's when there is one, else the index's own.
definition() {
  pq "SELECT coalesce((SELECT format('ALTER TABLE %s ADD CONSTRAINT %I %s', con.conrelid::regclass, con.conname, pg_get_constraintdef(con.oid)) FROM pg_constraint con WHERE con.conindid = c.oid AND con.conrelid = '$table'::regclass), pg_get_indexdef(c.oid)) FROM pg_class c WHERE c.relname = '$index' AND c.relkind = 'i'"
}
owned_by_constraint() {
  [[ "$(pq "SELECT count(*) FROM pg_constraint WHERE conname = '$index' AND conrelid = '$table'::regclass")" == 1 ]]
}
state() {
  if present && op_ddl_settled; then echo default; return 0; fi
  if [[ -s "$deffile" ]] || ! op_ddl_settled; then echo ours; return 0; fi
  echo missing
}
# One serial full read of the table comparing the index's first column, the way a read that lost the index runs.
scan_ms() {
  local col t0 t1
  col=$(pq "SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = i.indkey[0] JOIN pg_class c ON c.oid = i.indexrelid WHERE c.relname = '$index'")
  [[ -n "$col" ]] || { echo "cannot read the first column of $index" >&2; return 1; }
  t0=$(date +%s%N)
  pq "SET max_parallel_workers_per_gather = 0; SET enable_indexscan = off; SET enable_bitmapscan = off; SET enable_indexonlyscan = off; SELECT count(*) FROM $table WHERE $col::text = ''" >/dev/null
  t1=$(date +%s%N)
  echo $(( (t1 - t0) / 1000000 ))
}
reads() { pq "SELECT coalesce(sum(idx_scan), 0) FROM pg_stat_user_indexes WHERE indexrelname = '$index'"; }
check() {
  local a b ms t0 t1 cores need have per_min
  command -v psql >/dev/null
  [[ "$(pq 'SELECT 1')" == 1 ]] || { echo "psql cannot reach $db" >&2; exit 1; }; op_ddl_refuse_waiting
  if [[ ! -s "$deffile" ]] && ! present; then echo "$index is not on $table" >&2; exit 1; fi
  if ! present; then return 0; fi
  if [[ -z "$op_home" || ! -d "$op_home" ]]; then echo "no home for $operator" >&2; exit 1; fi
  cores="${DB_CORES:-$(nproc)}"
  t0=$(date +%s%N); a=$(reads)
  ms=$(scan_ms)
  t1=$(date +%s%N); sleep "$(awk -v p="$probe" -v d="$(( (t1 - t0) / 1000000 ))" 'BEGIN { s = p - d / 1000; if (s < 0) s = 0; printf "%.2f", s }')"
  b=$(reads); t1=$(date +%s%N)
  # demand in milli-cores: reads per second x one scan in ms; it has to reach cores x load percent.
  have=$(( (b - a) * ms * 1000000000 / (t1 - t0) ))
  need=$(( cores * 10 * load_pct ))
  echo "reads $(( b - a )) in $(( (t1 - t0) / 1000000 )) ms, one scan ${ms} ms, demand ${have} of ${need} milli-cores (${cores} cores x ${load_pct} %)" >&2
  if (( have < need )); then echo "the reads through $index would not fill the cores now; try at a busier hour" >&2; exit 1; fi
  # reads per minute now; above the contract the hour is busier than the early-morning band worked out for the change.
  per_min=$(( (b - a) * 60000000000 / (t1 - t0) ))
  echo "reads ${per_min} a minute, at most ${max_reads}" >&2
  if (( per_min > max_reads )); then echo "the portal reads through $index too often now; try at a quieter hour" >&2; exit 1; fi
  op_ddl_refuse_long_xacts "$long_s"; }
prepare() {
  mkdir -p "$state_root"; chmod 700 "$state_root"
  definition >"$deffile.tmp"
  [[ -s "$deffile.tmp" ]] || { echo "cannot read the definition of $index" >&2; exit 1; }
  mv -T "$deffile.tmp" "$deffile"
  # Not a boot file: a drop that landed stays in the catalog through a reboot, and cleanup needs this to build it again.
}
undo_body() {
  local def
  op_ddl_end_script; def=$(cat "$deffile")
  printf 'if [[ "$(%q --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -At -d %q -c %q)" != 1 ]]; then\n' \
    "$pg_setpriv" "$db" "SELECT count(*) FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid WHERE c.relname = '$index' AND i.indisvalid"
  printf '  %q --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -d %q -c %q\n' "$pg_setpriv" "$db" "$def"
  printf 'fi\n'
  printf 'rm -f %q\n' "$deffile"
}
apply() { echo "an operator change goes through the operator session" >&2; exit 2; }
# What is left after the operator's undo (or all of it when the operator session could not run): root builds it again.
remove() {
  op_ddl_end; if ! present && [[ -s "$deffile" ]]; then pq "$(cat "$deffile")"; fi
  if present && op_ddl_settled; then rm -f "$deffile"; fi
}
# The operator's commands: psql as the database's own account, one statement each.
op_apply_script() {
  if owned_by_constraint; then
    op_line sudo -u postgres psql -X -d "$db" -c "ALTER TABLE $table DROP CONSTRAINT $index"
  else
    op_line sudo -u postgres psql -X -d "$db" -c "DROP INDEX $index"
  fi
}
op_remove_script() {
  if ! present && [[ -s "$deffile" ]]; then op_line sudo -u postgres psql -X -d "$db" -c "$(cat "$deffile")"; fi
}
'''


# vmdb.lock mode export (added for F86-R, the modes above stay as they were): a records export job on the database VM.
# A named transient unit (the contract's name and description, a data job's plain words, started as root like the
# other named jobs) runs psql as the postgres account with the contract's application_name; psql reads one script from
# stdin (BEGIN; LOCK TABLE <tables> IN <mode> MODE; COPY <table> TO STDOUT, once per table; COMMIT) and its output goes
# through xz into <out_dir>/<unit>.tsv.xz. The lock is a real one held for as long as the copy and the compressor take:
# what the job holds and for how long is set by the data, not by a sleep. The unit carries RuntimeMaxSec (the contract's
# runtime) so it ends by itself if nothing stops it.
#
# What reaches 119 (no DPM, design §1): the unit's start and stop lines (syslog), psql and xz run by postgres in the
# process sample, db01's CPU (xz) and the application's side (connections, its own log lines). Lock waits are LOG level
# and stay in db01's local server log.
#
# Preflight measures whether the lock will hurt (principle 9): how many rows the application writes to the contract's
# probe table now (the statistics collector's n_tup_ins over a few seconds). Below the contract's rate the run is
# refused: at a quiet hour the pools fill slowly and the submissions that wait first time out at the client.
EXPORT_TABLES = TABLES + ("petition_archive", "petition_history_archive")
EXPORT_LOCK_MODES = ("SHARE", "SHARE ROW EXCLUSIVE", "EXCLUSIVE")
EXPORT_PROBE_SECONDS = 15
EXPORT_MIN_FREE_MIB = 2048
EXPORT_OUT_DIRS = ("/pgdata/backup",)


def export_script(tables: list[str], lock_mode: str) -> str:
    """The job's psql script: one transaction, the lock over every table it copies, one COPY per table."""
    lines = ["BEGIN;", f"LOCK TABLE {', '.join(tables)} IN {lock_mode} MODE;"]
    lines += [f"COPY {table} TO STDOUT;" for table in tables]
    lines.append("COMMIT;")
    return "\n".join(lines)


# set -- <act> <unit> <description> <app name> <script> <tables, space separated> <out dir> <probe table>
#        <min writes per minute> <probe seconds> <min free MiB> <runtime>
EXPORT_BODY = vm.UNIT_FUNCTIONS + br'''act="$1"; unit="$2"; description="$3"; app="$4"; script="$5"; tables="$6"; out_dir="$7"
probe_table="$8"; min_writes="$9"; probe="${10}"; min_free="${11}"; runtime="${12}"
job="$unit"
db="${PETITION_DB:-petition}"
pg_setpriv="${PG_SETPRIV:-setpriv}"
out_dir="${PG_EXPORT_DIR:-$out_dir}"
probe="${EXPORT_PROBE_SECONDS:-$probe}"
out="$out_dir/$unit.tsv.xz"
as_postgres() { "$pg_setpriv" --reuid=postgres --regid=postgres --init-groups --reset-env -- "$@"; }
pq() { as_postgres psql -X -q -At -d "$db" -c "$1"; }
backends() { pq "SELECT count(*) FROM pg_stat_activity WHERE application_name = '$app' AND pid <> pg_backend_pid()"; }
end_backends() {
  pq "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE application_name = '$app' AND pid <> pg_backend_pid()" >/dev/null
}
state() {
  if unit_active || [[ "$(backends)" != 0 ]] || [[ -e "$out" ]]; then echo ours; return 0; fi
  echo default
}
written() { pq "SELECT coalesce(sum(n_tup_ins), 0) FROM pg_stat_user_tables WHERE relname = '$probe_table'"; }
check() {
  local t a b t0 t1 per_min free
  command -v psql >/dev/null
  command -v xz >/dev/null || { echo "xz is not installed" >&2; exit 1; }
  [[ "$(pq 'SELECT 1')" == 1 ]] || { echo "psql cannot reach $db" >&2; exit 1; }
  if unit_active; then echo "$unit is already running" >&2; exit 1; fi
  if [[ "$(backends)" != 0 ]]; then echo "a session named $app is already there" >&2; exit 1; fi
  for t in $tables; do
    [[ "$(pq "SELECT count(*) FROM pg_class WHERE relname = '$t' AND relkind = 'r'")" == 1 ]] || { echo "no table $t" >&2; exit 1; }
  done
  as_postgres test -d "$out_dir" -a -w "$out_dir" || { echo "postgres cannot write $out_dir" >&2; exit 1; }
  free=$(df -Pm "$out_dir" | awk 'NR == 2 { print $4 }')
  if (( free < min_free )); then echo "only ${free} MiB free under $out_dir" >&2; exit 1; fi
  t0=$(date +%s%N); a=$(written)
  sleep "$probe"
  b=$(written); t1=$(date +%s%N)
  per_min=$(( (b - a) * 60000000000 / (t1 - t0) ))
  echo "writes to $probe_table ${per_min}/min (needs ${min_writes}/min), ${free} MiB free" >&2
  if (( per_min < min_writes )); then echo "the portal writes too little now for the lock to fill the pools; try at a busier hour" >&2; exit 1; fi
}
undo_body() {
  unit_undo
  printf '%q --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -At -d %q -c %q >/dev/null || true\n' \
    "$pg_setpriv" "$db" "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE application_name = '$app' AND pid <> pg_backend_pid()"
  printf 'rm -f %q\n' "$out"
}
apply() {
  unit_start --property=RuntimeMaxSec="$runtime" /usr/bin/env PGAPPNAME="$app" "$pg_setpriv" --reuid=postgres --regid=postgres --init-groups -- \
    /bin/bash -c 'set -o pipefail; printf "%s\n" "$1" | psql -X -q -v ON_ERROR_STOP=1 -d "$2" | xz -T1 >"$3"' export "$script" "$db" "$out"
  # Started when its session is there; a job that already ended has left its file (state reads it as ours).
  local _
  for _ in $(seq 1 50); do if [[ "$(backends)" != 0 ]]; then return 0; fi; sleep 0.2; done
  unit_active || [[ -e "$out" ]]
}
remove() { unit_stop; end_backends; rm -f "$out"; }
'''


# vmdb.lock mode sequence-rewind (added for F88-R, the modes above stay as they were): an operator's change to a key
# generator through the operator path (design 6-1 change cause, 6-2 Q35). The operator logs in to the database VM and,
# with `sudo -u postgres psql`, sets the identity sequence of an application table to a value behind the table's newest
# key: SELECT pg_catalog.setval('<sequence>', <newest key - rewind rows>, true), the sequence line a dump carries for
# the moment it was taken. Every insert that takes a key from the generator then gets a key that is already in the
# table and the primary key refuses it (23505). The sudo COMMAND= line in auth.log is the change's own trace; setval is
# a SELECT, so log_statement 'ddl' writes no statement line for it. The undo sets the generator to the value saved
# right before the change, or the table's newest key if that is larger, never backwards.
#
# Preflight measures whether the change will hurt (principle 9): the keys below the newest one must be taken (at least
# the contract's share of the rewound range, so nearly every rewound key collides) and the application must write to the
# table at the contract's rate now (the statistics collector's n_tup_ins over a few seconds); at a quiet hour the run is
# refused.
SEQUENCE_KEYS = {"petition": "petition_id", "petition_history": "history_id", "petition_attachment": "attachment_id"}
SEQUENCE_PROBE_SECONDS = 15
SEQUENCE_TAKEN_PCT = 95

# set -- <act> <table> <column> <rewind rows> <min writes per minute> <probe seconds> <min taken percent>
SEQUENCE_BODY = vm.OPERATOR_FUNCTIONS + br'''act="$1"; table="$2"; column="$3"; rewind="$4"; min_writes="$5"; probe="$6"; taken_pct="$7"
job="seq-$table"
db="${PETITION_DB:-petition}"
pg_setpriv="${PG_SETPRIV:-setpriv}"
state_root="${OPSJOB_STATE_ROOT:-/var/lib/opsjobs}"
savefile="$state_root/$job.value"
targetfile="$state_root/$job.target"
probe="${SEQUENCE_PROBE_SECONDS:-$probe}"
seq=""
as_postgres() { "$pg_setpriv" --reuid=postgres --regid=postgres --init-groups --reset-env -- "$@"; }
pq() { as_postgres psql -X -q -At -d "$db" -c "$1"; }
# The column's own sequence (an identity or serial column), schema qualified.
need_seq() {
  if [[ -z "$seq" ]]; then seq=$(pq "SELECT coalesce(pg_get_serial_sequence('$table', '$column'), '')"); fi
  [[ -n "$seq" ]] || { echo "$table.$column has no sequence" >&2; exit 1; }
}
newest() { pq "SELECT coalesce(max($column), 0) FROM $table"; }
# The value that setval(v, true) needs to hand out the same next key the generator hands out now.
current_value() { need_seq; pq "SELECT CASE WHEN is_called THEN last_value ELSE last_value - 1 END FROM $seq"; }
# Ahead: the next key the generator hands out is above the table's newest key, compared by the database in one statement. Read in two (the generator, then the newest key), an insert committed in between made a sound generator look behind (dbsvr01, about 290 writes a minute: 12 % of reads). In one statement the table is read in the snapshot taken at its start and the generator (outside any snapshot) after that; every key the snapshot sees was drawn before its commit and the generator never goes back by itself, so a sound generator is always seen ahead; a key drawn but not yet committed only raises the generator side.
ahead() { need_seq; [[ "$(pq "SELECT (SELECT CASE WHEN is_called THEN last_value + 1 ELSE last_value END FROM $seq) > (SELECT coalesce(max($column), 0) FROM $table)")" == t ]]; }
state() {
  if ahead; then echo default; return 0; fi
  if [[ -s "$savefile" ]]; then echo ours; return 0; fi
  echo behind
}
written() { pq "SELECT coalesce(sum(n_tup_ins), 0) FROM pg_stat_user_tables WHERE relname = '$table'"; }
check() {
  local top low taken a b t0 t1 per_min
  command -v psql >/dev/null
  [[ "$(pq 'SELECT 1')" == 1 ]] || { echo "psql cannot reach $db" >&2; exit 1; }
  need_seq
  # Behind: not_default refuses next. Ahead with a saved value left from an earlier run (the files outlive a reboot) is
  # measured like any other run; prepare writes the saved value and the target anew.
  if ! ahead; then return 0; fi
  if [[ -z "$op_home" || ! -d "$op_home" ]]; then echo "no home for $operator" >&2; exit 1; fi
  top=$(newest)
  if (( top <= rewind )); then echo "$table has fewer than $rewind keys" >&2; exit 1; fi
  low=$(( top - rewind ))
  taken=$(pq "SELECT count(*) FROM $table WHERE $column > $low AND $column <= $top")
  if (( taken * 100 < rewind * taken_pct )); then
    echo "only $taken of the $rewind keys below $top are taken (needs ${taken_pct} %)" >&2; exit 1
  fi
  t0=$(date +%s%N); a=$(written)
  sleep "$probe"
  b=$(written); t1=$(date +%s%N)
  per_min=$(( (b - a) * 60000000000 / (t1 - t0) ))
  echo "newest $column $top, $taken of the $rewind keys below it taken, writes to $table ${per_min}/min (needs ${min_writes}/min)" >&2
  if (( per_min < min_writes )); then echo "the portal writes too little to $table now; try at a busier hour" >&2; exit 1; fi
}
prepare() {
  local top
  need_seq
  mkdir -p "$state_root"; chmod 700 "$state_root"
  current_value >"$savefile.tmp"
  [[ -s "$savefile.tmp" ]] || { echo "cannot read $seq" >&2; exit 1; }
  mv -T "$savefile.tmp" "$savefile"
  top=$(newest)
  echo $(( top - rewind )) >"$targetfile"
  # The saved value and the target stay through a reboot (not boot_files): the rewound generator stays in the database
  # across a reboot, so cleanup must still find what to set it forward to.
}
# Forward to the saved value or the newest key, never backwards from where the generator stands then, and only while
# the generator is still behind the newest key: one statement, so a generator the operator already set forward (and
# that other sessions draw from) is left alone.
forward_sql() {
  printf "SELECT setval('%s', greatest(%s, (SELECT coalesce(max(%s), 0) FROM %s), (SELECT CASE WHEN is_called THEN last_value ELSE last_value - 1 END FROM %s)), true) WHERE (SELECT CASE WHEN is_called THEN last_value + 1 ELSE last_value END FROM %s) <= (SELECT coalesce(max(%s), 0) FROM %s)" \
    "$seq" "$1" "$column" "$table" "$seq" "$seq" "$column" "$table"
}
undo_body() {
  need_seq
  printf '%q --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -At -d %q -c %q >/dev/null\n' \
    "$pg_setpriv" "$db" "$(forward_sql "$(cat "$savefile")")"
  printf 'rm -f %q %q\n' "$savefile" "$targetfile"
}
apply() { echo "an operator change goes through the operator session" >&2; exit 2; }
# The saved value, or 0 when it is gone (forward_sql then takes the newest key or where the generator stands).
saved_value() { if [[ -s "$savefile" ]]; then cat "$savefile"; else echo 0; fi; }
# What is left after the operator's undo (or all of it when the operator session could not run): root sets it forward.
# A generator behind the newest key is set forward even when the saved value is gone (a lost state directory): the
# change is in the database, not in the files.
remove() {
  need_seq
  if ! ahead; then pq "$(forward_sql "$(saved_value)")" >/dev/null; fi
  if ahead; then rm -f "$savefile" "$targetfile"; fi
}
# The operator's commands: psql as the database's own account, the dump's sequence line with a literal value.
op_apply_script() {
  need_seq
  op_line sudo -u postgres psql -X -d "$db" -c "SELECT pg_catalog.setval('$seq', $(cat "$targetfile"), true)"
}
op_remove_script() {
  local saved top
  need_seq
  if ! ahead; then
    saved=$(saved_value); top=$(newest)
    if (( top > saved )); then saved=$top; fi
    op_line sudo -u postgres psql -X -d "$db" -c "SELECT pg_catalog.setval('$seq', $saved, true)"
  fi
}
'''


# vmdb.lock mode login-disable (added for F89-R, the modes above stay as they were): an operator's step of a credential
# rotation through the operator path. The operator logs in to the database VM and, with `sudo -u postgres psql`, retires
# the application's database role before the application has moved off it: ALTER ROLE <role> NOLOGIN, then ends the
# role's remaining sessions (SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = '<role>'). Every
# pooled connection ends with 'terminating connection due to administrator command' and every connection the pools open
# again is refused after authentication with 'role "<role>" is not permitted to log in' (both FATAL, in the server log
# the log monitor tails). The sudo COMMAND= lines in auth.log are the change's own trace; ALTER ROLE is a DDL line of
# log_statement 'ddl' at LOG level, which stays in db01's local server log.
#
# No state file of its own: the change is the role's login attribute in the catalog, which a reboot keeps, so state,
# cleanup and the guard read the catalog (rolcanlogin) and set it back to LOGIN whenever it is not. The application role
# can always log in on this testbed, so a role that cannot is this change.
#
# Preflight measures whether the change will hurt (principle 9): the role must be able to log in now and hold at least
# the contract's number of sessions (the portal's pools: about 5 per WAS, about 2 right after a database restart), so the
# terminate step cuts connections the portal is using and the pools have to log in again.
APP_ROLES = ("petition_app",)

# set -- <act> <role> <min sessions>
ROLE_BODY = vm.OPERATOR_FUNCTIONS + br'''act="$1"; role="$2"; min_sessions="$3"
job="role-$role"
db="${PETITION_DB:-petition}"
pg_setpriv="${PG_SETPRIV:-setpriv}"
as_postgres() { "$pg_setpriv" --reuid=postgres --regid=postgres --init-groups --reset-env -- "$@"; }
pq() { as_postgres psql -X -q -At -d "$db" -c "$1"; }
# t, f, or nothing when the role is not in the cluster.
can_login() { pq "SELECT rolcanlogin FROM pg_roles WHERE rolname = '$role'"; }
# A catalog that cannot be read counts as the change still there: cleanup then keeps the guard armed and recovery waits.
state() {
  local c
  if ! c=$(can_login); then echo ours; return 0; fi
  case "$c" in
    t) echo default ;;
    f) echo ours ;;
    *) echo missing ;;
  esac
}
sessions() { pq "SELECT count(*) FROM pg_stat_activity WHERE usename = '$role' AND backend_type = 'client backend'"; }
check() {
  local c n
  command -v psql >/dev/null
  [[ "$(pq 'SELECT 1')" == 1 ]] || { echo "psql cannot reach $db" >&2; exit 1; }
  c=$(can_login)
  [[ -n "$c" ]] || { echo "role $role is not in the cluster" >&2; exit 1; }
  # Cannot log in: not_default refuses next.
  if [[ "$c" != t ]]; then return 0; fi
  if [[ -z "$op_home" || ! -d "$op_home" ]]; then echo "no home for $operator" >&2; exit 1; fi
  n=$(sessions)
  echo "role $role can log in and holds $n sessions (needs $min_sessions)" >&2
  if (( n < min_sessions )); then echo "the portal holds too few sessions of $role now; nothing would have to log in again" >&2; exit 1; fi
}
undo_body() {
  printf 'if [[ "$(%q --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -At -d %q -c %q)" == f ]]; then\n' \
    "$pg_setpriv" "$db" "SELECT rolcanlogin FROM pg_roles WHERE rolname = '$role'"
  printf '  %q --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -d %q -c %q\n' "$pg_setpriv" "$db" "ALTER ROLE $role LOGIN"
  printf 'fi\n'
}
apply() { echo "an operator change goes through the operator session" >&2; exit 2; }
# What is left after the operator's undo (or all of it when the operator session could not run): root lets it log in.
remove() { if [[ "$(can_login)" == f ]]; then pq "ALTER ROLE $role LOGIN" >/dev/null; fi; }
# The operator's commands: psql as the database's own account, one statement each.
op_apply_script() {
  op_line sudo -u postgres psql -X -d "$db" -c "ALTER ROLE $role NOLOGIN"
  op_line sudo -u postgres psql -X -d "$db" -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = '$role'"
}
op_remove_script() {
  if [[ "$(can_login)" == f ]]; then op_line sudo -u postgres psql -X -d "$db" -c "ALTER ROLE $role LOGIN"; fi
}
'''


# vmdb.lock mode column-rename (added for F90-R, the modes above stay as they were): an operator applies the schema step
# of the next release before the release itself, through the operator path. The operator logs in to the database VM and,
# with `sudo -u postgres psql`, renames one column of an application table (ALTER TABLE <table> RENAME COLUMN <old> TO
# <new>) while the running WAR still names the old column. Every statement of the running application that names the
# column fails at once with 'column ... does not exist' (ERROR, in the server log the log monitor tails); the others run
# as before. The sudo COMMAND= line in auth.log is the change's own trace; ALTER TABLE is a DDL line of log_statement
# 'ddl' at LOG level, which stays in the server's local log.
#
# No state file of its own: the change is the column's name in the catalog, which a reboot keeps, so state, cleanup and
# the guard read the catalog (pg_attribute) and rename it back whenever the new name stands where the old one did. A
# catalog psql cannot read counts as the change still there: cleanup then keeps the guard armed and recovery waits.
#
# Preflight measures whether the change will hurt (principle 9): the portal has to read the table through the contract's
# index (the path whose statements name the column) at the contract's rate now, measured from the index's idx_scan over
# the probe window. It also refuses while any session of the database holds a transaction open for more than 30 seconds:
# the rename needs an ACCESS EXCLUSIVE lock for an instant and would otherwise queue behind that transaction and stop
# every statement on the table (another failure, F60, F66).
RENAME_COLUMNS = {"petition": ("category",)}
RENAME_INDEXES = {"petition": ("petition_receipt_no_key",)}
COLUMN_PROBE_SECONDS = 15
LONG_XACT_SECONDS = 30


def column_name(value: Any, field: str) -> str:
    if not isinstance(value, str) or not INDEX_NAME.fullmatch(value):
        raise ExecutorError(f"{field} must be a lowercase PostgreSQL identifier")
    words = set(re.split(r"_", value))
    for word in vm.FORBIDDEN_WORDS:
        if word in words or (len(word) > 3 and word in value):
            raise ExecutorError(f"{field} must not carry the word {word}")
    return value


# set -- <act> <table> <column> <new name> <index> <min reads per minute> <probe seconds> <long transaction seconds>
COLUMN_BODY = vm.OPERATOR_FUNCTIONS + br'''act="$1"; table="$2"; column="$3"; new="$4"; index="$5"; min_reads="$6"; probe="$7"; long_s="$8"
job="col-$table-$column"; op_ddls=("ALTER TABLE $table RENAME COLUMN $column TO $new")
db="${PETITION_DB:-petition}"
pg_setpriv="${PG_SETPRIV:-setpriv}"
probe="${COLUMN_PROBE_SECONDS:-$probe}"
as_postgres() { "$pg_setpriv" --reuid=postgres --regid=postgres --init-groups --reset-env -- "$@"; }
pq() { as_postgres psql -X -q -At -d "$db" -c "$1"; }
cols_sql="SELECT count(*) FILTER (WHERE attname = '$column') || '|' || count(*) FILTER (WHERE attname = '$new') FROM pg_attribute WHERE attrelid = '$table'::regclass AND attnum > 0 AND NOT attisdropped"
# "<old there>|<new there>": 1|0 as installed, 0|1 renamed.
cols() { pq "$cols_sql"; }
state() {
  local c
  if ! c=$(cols) || ! op_ddl_settled; then echo ours; return 0; fi
  case "$c" in
    "1|0") echo default ;;
    "0|1") echo ours ;;
    *) echo missing ;;
  esac
}
reads() { pq "SELECT coalesce(sum(idx_scan), 0) FROM pg_stat_user_indexes WHERE indexrelname = '$index' AND relname = '$table'"; }
long_xacts() { op_ddl_long_xacts "$long_s"; }
check() {
  local c a b t0 t1 rate n
  command -v psql >/dev/null
  [[ "$(pq 'SELECT 1')" == 1 ]] || { echo "psql cannot reach $db" >&2; exit 1; }; op_ddl_refuse_waiting
  c=$(cols) || { echo "cannot read the columns of $table" >&2; exit 1; }
  # Renamed already: not_default refuses next.
  if [[ "$c" == "0|1" ]]; then return 0; fi
  [[ "$c" == "1|0" ]] || { echo "$table does not have $column alone (old|new: $c)" >&2; exit 1; }
  if [[ -z "$op_home" || ! -d "$op_home" ]]; then echo "no home for $operator" >&2; exit 1; fi
  t0=$(date +%s%N); a=$(reads)
  sleep "$probe"
  b=$(reads); t1=$(date +%s%N)
  rate=$(( (b - a) * 60000000000 / (t1 - t0) ))
  echo "reads of $table through $index $(( b - a )) in $(( (t1 - t0) / 1000000 )) ms, ${rate}/min (needs ${min_reads}/min)" >&2
  if (( rate < min_reads )); then echo "the portal reads $table through $index too little now; try at a busier hour" >&2; exit 1; fi
  n=$(long_xacts)
  if (( n > 0 )); then echo "$n sessions hold a transaction open longer than $long_s s (or a lock on its tables for over $op_ddl_hold_s s); the rename would queue behind them" >&2; exit 1; fi
}
undo_body() {
  op_ddl_end_script; printf 'if [[ "$(%q --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -At -d %q -c %q)" == "0|1" ]]; then\n' \
    "$pg_setpriv" "$db" "$cols_sql"
  printf '  %q --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -d %q -c %q\n' "$pg_setpriv" "$db" \
    "ALTER TABLE $table RENAME COLUMN $new TO $column"
  printf 'fi\n'
}
apply() { echo "an operator change goes through the operator session" >&2; exit 2; }
# What is left after the operator's undo (or all of it when the operator session could not run): root renames it back.
remove() { op_ddl_end; if [[ "$(cols)" == "0|1" ]]; then pq "ALTER TABLE $table RENAME COLUMN $new TO $column" >/dev/null; fi; }
# The operator's commands: psql as the database's own account, one statement.
op_apply_script() {
  op_line sudo -u postgres psql -X -d "$db" -c "ALTER TABLE $table RENAME COLUMN $column TO $new"
}
op_remove_script() {
  if [[ "$(cols)" == "0|1" ]]; then op_line sudo -u postgres psql -X -d "$db" -c "ALTER TABLE $table RENAME COLUMN $new TO $column"; fi
}
'''


# vmdb.lock mode read-only-default (added for F38-P, the modes above stay as they were): an operator's SQL session makes
# the whole instance read-only, through the operator path. The operator logs in to the database VM and, with
# `sudo -u postgres psql`, writes the instance setting default_transaction_read_only = on into postgresql.auto.conf
# (ALTER SYSTEM SET) and has the server read its settings again (SELECT pg_reload_conf()). Every session, the pools' open
# connections included, starts its next transaction read-only, so every INSERT, UPDATE and SELECT ... FOR UPDATE of the
# portal fails at once with 'cannot execute <statement> in a read-only transaction' (ERROR, in the server log the log
# monitor tails) while every plain read, every login and every connection goes on as before. The sudo COMMAND= lines in
# auth.log are the change's own trace; the reload's 'received SIGHUP' and 'parameter ... changed' lines are LOG level and
# stay in the server's local log. ALTER SYSTEM and pg_reload_conf() run in a read-only transaction too (PostgreSQL counts
# ALTER SYSTEM as strictly read-only), so the operator and the executor can take it back from the read-only state.
#
# No state file of its own: the change is a line of postgresql.auto.conf, which a reboot keeps (the server comes up
# read-only), so state, cleanup and the guard read the setting in force and the file's lines (pg_settings,
# pg_file_settings) and reset it whenever either is not as installed. A setting psql cannot read counts as the change
# still there: cleanup then keeps the guard armed and recovery waits.
#
# Preflight measures whether the change will hurt (principle 9): the portal has to write to the probe table at the
# contract's rate now (the statistics collector's n_tup_ins over the probe window). It also refuses when a database or
# role setting names the parameter: such a setting outranks the instance's and the portal's sessions would not follow.
READONLY_SETTINGS = ("default_transaction_read_only",)
READONLY_PROBE_TABLES = ("petition", "petition_history")
READONLY_PROBE_SECONDS = 15

# set -- <act> <setting> <probe table> <min writes per minute> <probe seconds>
READONLY_BODY = vm.OPERATOR_FUNCTIONS + br'''act="$1"; setting="$2"; table="$3"; min_writes="$4"; probe="$5"
job="setting-$setting"
db="${PETITION_DB:-petition}"
pg_setpriv="${PG_SETPRIV:-setpriv}"
probe="${READONLY_PROBE_SECONDS:-$probe}"
as_postgres() { "$pg_setpriv" --reuid=postgres --regid=postgres --init-groups --reset-env -- "$@"; }
pq() { as_postgres psql -X -q -At -d "$db" -c "$1"; }
now_sql="SELECT (SELECT setting FROM pg_settings WHERE name = '$setting') || '|' || (SELECT count(*) FROM pg_file_settings WHERE name = '$setting' AND sourcefile LIKE '%postgresql.auto.conf')"
# "<in force>|<lines in postgresql.auto.conf>": off|0 as installed; on|1 once the operator's change is read.
current() { pq "$now_sql"; }
state() {
  local c
  if ! c=$(current); then echo ours; return 0; fi
  case "$c" in
    "off|0") echo default ;;
    "on|"*|*"|"[1-9]*) echo ours ;;
    *) echo missing ;;
  esac
}
written() { pq "SELECT coalesce(sum(n_tup_ins), 0) FROM pg_stat_user_tables WHERE relname = '$table'"; }
overrides() { pq "SELECT count(*) FROM pg_db_role_setting WHERE array_to_string(setconfig, ',') LIKE '%$setting=%'"; }
check() {
  local c n a b t0 t1 per_min
  command -v psql >/dev/null
  [[ "$(pq 'SELECT 1')" == 1 ]] || { echo "psql cannot reach $db" >&2; exit 1; }
  c=$(current) || { echo "cannot read $setting" >&2; exit 1; }
  # Set already (or half set): not_default refuses next.
  if [[ "$c" != "off|0" ]]; then return 0; fi
  n=$(overrides)
  if (( n > 0 )); then echo "$n database or role settings name $setting; the instance's setting would not reach the portal's sessions" >&2; exit 1; fi
  if [[ -z "$op_home" || ! -d "$op_home" ]]; then echo "no home for $operator" >&2; exit 1; fi
  t0=$(date +%s%N); a=$(written)
  sleep "$probe"
  b=$(written); t1=$(date +%s%N)
  per_min=$(( (b - a) * 60000000000 / (t1 - t0) ))
  echo "$setting off, writes to $table $(( b - a )) in $(( (t1 - t0) / 1000000 )) ms, ${per_min}/min (needs ${min_writes}/min)" >&2
  if (( per_min < min_writes )); then echo "the portal writes too little to $table now; try at a busier hour" >&2; exit 1; fi
}
undo_body() {
  printf 'ro_now=$(%q --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -At -d %q -c %q || true)\n' \
    "$pg_setpriv" "$db" "$now_sql"
  printf 'if [[ "$ro_now" == "on|"* || "$ro_now" == *"|"[1-9]* ]]; then\n'
  printf '  %q --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -d %q -c %q\n' "$pg_setpriv" "$db" \
    "ALTER SYSTEM RESET $setting"
  printf '  %q --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -d %q -c %q\n' "$pg_setpriv" "$db" \
    "SELECT pg_reload_conf()"
  printf 'fi\n'
}
apply() { echo "an operator change goes through the operator session" >&2; exit 2; }
# What is left after the operator's undo (or all of it when the operator session could not run): root resets the line and
# has the server read its settings again, then waits a few seconds for the reload to reach new sessions.
remove() {
  local c _
  c=$(current)
  if [[ "$c" == "off|0" ]]; then return 0; fi
  pq "ALTER SYSTEM RESET $setting" >/dev/null
  pq "SELECT pg_reload_conf()" >/dev/null
  for _ in 1 2 3 4 5 6 7 8 9 10; do if [[ "$(current)" == "off|0" ]]; then return 0; fi; sleep 0.5; done
}
# The operator's commands: psql as the database's own account, one statement each.
op_apply_script() {
  op_line sudo -u postgres psql -X -d "$db" -c "ALTER SYSTEM SET $setting = on"
  op_line sudo -u postgres psql -X -d "$db" -c "SELECT pg_reload_conf()"
}
op_remove_script() {
  if [[ "$(current)" != "off|0" ]]; then
    op_line sudo -u postgres psql -X -d "$db" -c "ALTER SYSTEM RESET $setting"
    op_line sudo -u postgres psql -X -d "$db" -c "SELECT pg_reload_conf()"
  fi
}
'''


# vmdb.lock mode migration-queue (added for F92-R, the modes above stay as they were): an operator's schema migration
# queues behind a long reader and every statement on the table queues behind the migration (the PostgreSQL lock queue).
# Two parts on the database VM:
#  - a records export job, a named transient unit started as root like the other named jobs (the contract's name and
#    description, a data job's plain words): psql as the postgres account under the contract's application_name reads
#    one script from stdin (BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY; COPY <table> TO STDOUT, once per table;
#    COMMIT) and its output goes through xz into <out_dir>/<unit>.tsv.xz. It takes no lock of its own: the read takes
#    ACCESS SHARE on each table it copies and keeps it until COMMIT, so the first table stays held for as long as the
#    whole copy and the compressor take (set by the data, no sleep). Alone it hinders nothing.
#  - the operator's migration through the operator path (design 6-1 change cause, 6-2 Q35): the operator logs in and
#    starts ALTER TABLE <table> ADD COLUMN <column> <type> (a nullable column without a default: a catalog change, but
#    it needs ACCESS EXCLUSIVE for that instant) as a named transient unit so it outlives the login:
#    `sudo systemd-run --unit=<migration unit> --uid=postgres psql -X -d petition -c "<ALTER>"`. lock_timeout is 0 as
#    installed, so the ALTER waits behind the export's ACCESS SHARE, and every later statement on the table (reads too)
#    waits behind the ALTER's pending ACCESS EXCLUSIVE. The sudo COMMAND= line in auth.log is the change's own trace.
# The run starts the export after the guard is armed, waits until it holds its read lock on the migration's table, and
# only then prints the operator's line. State reads the units, the sessions, the file and the catalog, so a reboot (the
# units and sessions gone) leaves exactly the file or the added column for cleanup. Cleanup has the operator cancel the
# waiting ALTER (pg_cancel_backend: the queue drains at once); root cancels what is left, stops both units, ends the
# export's sessions, removes the file and drops the column if the ALTER got through (the export ended first), the drop
# with a lock_timeout so it can never queue the table again.
#
# Preflight measures whether the queue will hurt (principle 9): how often the portal reads or writes the table now
# (seq_scan + idx_scan of pg_stat_user_tables over a few seconds). It refuses while a transaction has been open for long
# (the ALTER would queue behind that one instead) or the column is already there.
QUEUE_TABLES = ("petition",)
QUEUE_COLUMN_TYPES = ("varchar(20)", "varchar(40)", "boolean", "integer", "text")
QUEUE_PROBE_SECONDS = 15
QUEUE_LOCK_WAIT_SECONDS = 20


def queue_export_script(tables: list[str]) -> str:
    """The export job's psql script: one read-only snapshot transaction, one COPY per table, no LOCK statement."""
    lines = ["BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;"]
    lines += [f"COPY {table} TO STDOUT;" for table in tables]
    lines.append("COMMIT;")
    return "\n".join(lines)


# set -- <act> <unit> <description> <app name> <script> <tables, space separated> <out dir> <table> <column> <type>
#        <migration unit> <min accesses per minute> <probe seconds> <min free MiB> <runtime> <long transaction seconds>
#        <lock wait seconds>
QUEUE_BODY = vm.OPERATOR_FUNCTIONS + vm.UNIT_FUNCTIONS + br'''act="$1"; unit="$2"; description="$3"; app="$4"; script="$5"; tables="$6"
out_dir="$7"; table="$8"; column="$9"; ctype="${10}"; mig_unit="${11}"; min_reads="${12}"; probe="${13}"; min_free="${14}"
runtime="${15}"; long_s="${16}"; wait_s="${17}"
job="mig-$table-$column"
db="${PETITION_DB:-petition}"
pg_setpriv="${PG_SETPRIV:-setpriv}"
out_dir="${PG_EXPORT_DIR:-$out_dir}"
probe="${QUEUE_PROBE_SECONDS:-$probe}"
wait_s="${QUEUE_LOCK_WAIT_SECONDS:-$wait_s}"
out="$out_dir/$unit.tsv.xz"
alter="ALTER TABLE $table ADD COLUMN $column $ctype"
cancel_sql="SELECT count(pg_cancel_backend(pid)) FROM pg_stat_activity WHERE query = '$alter' AND pid <> pg_backend_pid()"
column_sql="SELECT count(*) FROM pg_catalog.pg_attribute a WHERE a.attrelid = '$table'::regclass AND a.attname = '$column' AND NOT a.attisdropped"
drop_sql="SET lock_timeout = '10s'; ALTER TABLE $table DROP COLUMN $column"
as_postgres() { "$pg_setpriv" --reuid=postgres --regid=postgres --init-groups --reset-env -- "$@"; }
pq() { as_postgres psql -X -q -At -d "$db" -c "$1"; }
named_active() { "$unit_ctl" is-active --quiet "$1.service" </dev/null 2>/dev/null; }
named_stop() { if named_active "$1"; then "$unit_ctl" stop "$1.service" </dev/null; fi; }
backends() { pq "SELECT count(*) FROM pg_stat_activity WHERE application_name = '$app' AND pid <> pg_backend_pid()"; }
holds() { pq "SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid WHERE a.application_name = '$app' AND l.relation = '$table'::regclass AND l.mode = 'AccessShareLock' AND l.granted"; }
migrating() { pq "SELECT count(*) FILTER (WHERE query = '$alter') FROM pg_stat_activity WHERE pid <> pg_backend_pid()"; }
has_column() { pq "$column_sql"; }
long_xacts() { pq "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid() AND (backend_type = 'client backend' OR (backend_type = 'autovacuum worker' AND query LIKE '%(to prevent wraparound)%')) AND xact_start < now() - interval '$long_s seconds'"; }
accesses() { pq "SELECT coalesce(sum(seq_scan + idx_scan), 0) FROM pg_stat_user_tables WHERE relname = '$table'"; }
state() {
  local c m b
  # A catalog or activity view psql cannot read counts as the change still there: cleanup keeps the guard armed.
  if ! c=$(has_column) || ! m=$(migrating) || ! b=$(backends); then echo ours; return 0; fi
  if named_active "$unit" || named_active "$mig_unit" || [[ "$c" != 0 || "$m" != 0 || "$b" != 0 || -e "$out" ]]; then
    echo ours; return 0
  fi
  echo default
}
check() {
  local t c n a b t0 t1 per_min free
  command -v psql >/dev/null
  command -v xz >/dev/null || { echo "xz is not installed" >&2; exit 1; }
  [[ "$(pq 'SELECT 1')" == 1 ]] || { echo "psql cannot reach $db" >&2; exit 1; }
  for t in $tables; do
    [[ "$(pq "SELECT count(*) FROM pg_class WHERE relname = '$t' AND relkind = 'r'")" == 1 ]] || { echo "no table $t" >&2; exit 1; }
  done
  c=$(has_column) || { echo "cannot read the columns of $table" >&2; exit 1; }
  # Added already (or a run half there): not_default refuses next.
  if [[ "$c" != 0 ]] || named_active "$unit" || named_active "$mig_unit" || [[ -e "$out" ]]; then return 0; fi
  if [[ -z "$op_home" || ! -d "$op_home" ]]; then echo "no home for $operator" >&2; exit 1; fi
  if [[ "$(backends)" != 0 ]]; then echo "a session named $app is already there" >&2; exit 1; fi
  n=$(long_xacts)
  if (( n > 0 )); then echo "$n sessions hold a transaction open longer than $long_s s; the migration would queue behind them" >&2; exit 1; fi
  as_postgres test -d "$out_dir" -a -w "$out_dir" || { echo "postgres cannot write $out_dir" >&2; exit 1; }
  free=$(df -Pm "$out_dir" | awk 'NR == 2 { print $4 }')
  if (( free < min_free )); then echo "only ${free} MiB free under $out_dir" >&2; exit 1; fi
  t0=$(date +%s%N); a=$(accesses)
  sleep "$probe"
  b=$(accesses); t1=$(date +%s%N)
  per_min=$(( (b - a) * 60000000000 / (t1 - t0) ))
  echo "$table has no $column, scans of $table $(( b - a )) in $(( (t1 - t0) / 1000000 )) ms, ${per_min}/min (needs ${min_reads}/min), ${free} MiB free" >&2
  if (( per_min < min_reads )); then echo "the portal reads $table too little now; try at a busier hour" >&2; exit 1; fi
}
undo_body() {
  local q
  q="$(printf '%q --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -At -d %q -c' "$pg_setpriv" "$db")"
  printf '%s %q >/dev/null || true\n' "$q" "$cancel_sql"
  printf 'if %q is-active --quiet %q; then %q stop %q; fi\n' "$unit_ctl" "$mig_unit.service" "$unit_ctl" "$mig_unit.service"
  unit_undo
  printf '%s %q >/dev/null || true\n' "$q" \
    "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE application_name = '$app' AND pid <> pg_backend_pid()"
  printf 'rm -f %q\n' "$out"
  printf 'if [[ "$(%s %q)" != 0 ]]; then %s %q; fi\n' "$q" "$column_sql" "$q" "$drop_sql"
}
apply() { echo "an operator change goes through the operator session" >&2; exit 2; }
# What is left after the operator's undo (or all of it when the operator session could not run): root cancels the ALTER
# first (the queue drains), then stops both units, ends the export's sessions, removes the file and drops the column if
# the ALTER got through.
remove() {
  local _
  pq "$cancel_sql" >/dev/null
  for _ in $(seq 1 25); do if [[ "$(migrating)" == 0 ]]; then break; fi; sleep 0.2; done
  named_stop "$mig_unit"
  unit_stop
  pq "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE application_name = '$app' AND pid <> pg_backend_pid()" >/dev/null
  rm -f "$out"
  if [[ "$(has_column)" != 0 ]]; then pq "$drop_sql" >/dev/null; fi
}
start_export() {
  local _
  unit_start --property=RuntimeMaxSec="$runtime" /usr/bin/env PGAPPNAME="$app" "$pg_setpriv" --reuid=postgres --regid=postgres --init-groups -- \
    /bin/bash -c 'set -o pipefail; printf "%s\n" "$1" | psql -X -q -v ON_ERROR_STOP=1 -d "$2" | xz -T1 >"$3"' export "$script" "$db" "$out"
  for _ in $(seq 1 $(( wait_s * 5 ))); do if [[ "$(holds)" != 0 ]]; then return 0; fi; sleep 0.2; done
  return 1
}
# The operator's commands. Before them (the guard is armed by then) root starts the export and waits until it holds its
# read lock on the table; only the operator's line goes to stdout.
op_apply_script() {
  if ! start_export >&2; then
    echo "the export did not take its read lock on $table within ${wait_s}s; taking it back" >&2
    remove >&2
    guard_disarm "$job" >&2
    exit 1
  fi
  op_line sudo systemd-run --unit="$mig_unit" --uid=postgres psql -X -d "$db" -c "$alter"
}
op_remove_script() {
  if [[ "$(migrating)" != 0 ]]; then
    op_line sudo -u postgres psql -X -d "$db" -c "SELECT pg_cancel_backend(pid) FROM pg_stat_activity WHERE query = '$alter'"
  fi
}
'''


# vmdb.lock mode export-pin (added for F86-R's rebuild 2026-12-09, the modes above stay as they were): a records export
# job on the database VM whose first statement pins a row set. The named transient unit (the contract's name and
# description, started as root like the other named jobs) runs psql as the postgres account with the contract's
# application_name; psql reads one script from stdin (BEGIN; COPY (<the row set's SELECT ... FOR SHARE>) TO STDOUT;
# COPY <table> TO STDOUT, once per table; COMMIT) and its output goes through xz into <out_dir>/<unit>.tsv.xz. FOR SHARE
# takes a shared row lock on every row of the set (the table itself only gets ROW SHARE): readers and inserts of new
# rows go through, but an UPDATE, DELETE or SELECT ... FOR UPDATE of a pinned row waits until the transaction ends, so
# the pin lasts as long as the copy and the compressor take (set by the data, not by a sleep). RuntimeMaxSec ends it.
#
# What reaches 119 (no DPM, design §1): the unit's start and stop lines (syslog), psql and xz run by postgres in the
# process sample, db01's CPU (xz) and the application's side (connections, its own log lines). Row lock waits are LOG
# level and stay in db01's local server log.
#
# Preflight measures whether the pin will hurt (principle 9): the row set must hold at least the contract's rows now
# (the rows the staff actions pick), and the portal must not read through the row set's traffic index more often than
# the contract's rate (the receipt lookups grow with the whole resident load). The rate keeps the run to the KST 4 and
# 5 o'clock values simulated 2026-12-10 at 150 web server workers (from the 7 o'clock value all were held and the run
# aborted). The web server has 400 workers since 2026-12-31; the rate stays, and the same model fills them at no hour.
PIN_ROWSETS = {
    "open-petitions": {
        "select": "SELECT petition_id, receipt_no, dept_id, status, created_at, updated_at FROM petition "
                  "WHERE status IN ('RECEIVED', 'IN_PROGRESS') FOR SHARE",
        "count": "SELECT count(*) FROM petition WHERE status IN ('RECEIVED', 'IN_PROGRESS')",
        "traffic_index": "petition_receipt_no_key",
    },
}
PIN_PROBE_SECONDS = 30


def export_pin_script(pin: str, tables: list[str]) -> str:
    """The job's psql script: one transaction, the pinned row set first, then one COPY per table."""
    lines = ["BEGIN;", f"COPY ({PIN_ROWSETS[pin]['select']}) TO STDOUT;"]
    lines += [f"COPY {table} TO STDOUT;" for table in tables]
    lines.append("COMMIT;")
    return "\n".join(lines)


# set -- <act> <unit> <description> <app name> <script> <tables, space separated> <out dir> <count SQL> <min pinned rows>
#        <traffic index> <max reads per minute> <probe seconds> <min free MiB> <runtime>
EXPORT_PIN_BODY = vm.UNIT_FUNCTIONS + br'''act="$1"; unit="$2"; description="$3"; app="$4"; script="$5"; tables="$6"; out_dir="$7"
count_sql="$8"; min_pinned="$9"; tindex="${10}"; max_reads="${11}"; probe="${12}"; min_free="${13}"; runtime="${14}"
job="$unit"
db="${PETITION_DB:-petition}"
pg_setpriv="${PG_SETPRIV:-setpriv}"
out_dir="${PG_EXPORT_DIR:-$out_dir}"
probe="${PIN_PROBE_SECONDS:-$probe}"
out="$out_dir/$unit.tsv.xz"
as_postgres() { "$pg_setpriv" --reuid=postgres --regid=postgres --init-groups --reset-env -- "$@"; }
pq() { as_postgres psql -X -q -At -d "$db" -c "$1"; }
backends() { pq "SELECT count(*) FROM pg_stat_activity WHERE application_name = '$app' AND pid <> pg_backend_pid()"; }
end_backends() {
  pq "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE application_name = '$app' AND pid <> pg_backend_pid()" >/dev/null
}
state() {
  if unit_active || [[ "$(backends)" != 0 ]] || [[ -e "$out" ]]; then echo ours; return 0; fi
  echo default
}
reads() { pq "SELECT coalesce(sum(idx_scan), 0) FROM pg_stat_user_indexes WHERE indexrelname = '$tindex'"; }
check() {
  local t a b t0 t1 per_min free pinned
  command -v psql >/dev/null
  command -v xz >/dev/null || { echo "xz is not installed" >&2; exit 1; }
  [[ "$(pq 'SELECT 1')" == 1 ]] || { echo "psql cannot reach $db" >&2; exit 1; }
  if unit_active; then echo "$unit is already running" >&2; exit 1; fi
  if [[ "$(backends)" != 0 ]]; then echo "a session named $app is already there" >&2; exit 1; fi
  for t in $tables; do
    [[ "$(pq "SELECT count(*) FROM pg_class WHERE relname = '$t' AND relkind = 'r'")" == 1 ]] || { echo "no table $t" >&2; exit 1; }
  done
  # The lookup rate is read off this index; without it (dropped, or invalid) the count would stay 0 and pass.
  [[ "$(pq "SELECT count(*) FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid WHERE c.relname = '$tindex' AND i.indisvalid")" == 1 ]] \
    || { echo "no valid index $tindex to count the lookups by" >&2; exit 1; }
  as_postgres test -d "$out_dir" -a -w "$out_dir" || { echo "postgres cannot write $out_dir" >&2; exit 1; }
  free=$(df -Pm "$out_dir" | awk 'NR == 2 { print $4 }')
  if (( free < min_free )); then echo "only ${free} MiB free under $out_dir" >&2; exit 1; fi
  pinned=$(pq "$count_sql")
  [[ "$pinned" =~ ^[0-9]+$ ]] || { echo "cannot count the rows to pin" >&2; exit 1; }
  if (( pinned < min_pinned )); then echo "only $pinned rows to pin (needs $min_pinned); the staff actions would mostly miss them" >&2; exit 1; fi
  t0=$(date +%s%N); a=$(reads)
  sleep "$probe"
  b=$(reads); t1=$(date +%s%N)
  per_min=$(( (b - a) * 60000000000 / (t1 - t0) ))
  echo "rows to pin $pinned (needs $min_pinned), reads through $tindex ${per_min}/min (at most ${max_reads}/min), ${free} MiB free" >&2
  if (( per_min > max_reads )); then echo "the portal is too busy now for a full pool to stay under the web server's workers; try at a quieter hour" >&2; exit 1; fi
}
undo_body() {
  unit_undo
  printf '%q --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -At -d %q -c %q >/dev/null || true\n' \
    "$pg_setpriv" "$db" "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE application_name = '$app' AND pid <> pg_backend_pid()"
  printf 'rm -f %q\n' "$out"
}
apply() {
  unit_start --property=RuntimeMaxSec="$runtime" /usr/bin/env PGAPPNAME="$app" "$pg_setpriv" --reuid=postgres --regid=postgres --init-groups -- \
    /bin/bash -c 'set -o pipefail; printf "%s\n" "$1" | psql -X -q -v ON_ERROR_STOP=1 -d "$2" | xz -T1 >"$3"' export "$script" "$db" "$out"
  # Started when its session is there; a job that already ended has left its file (state reads it as ours).
  local _
  for _ in $(seq 1 50); do if [[ "$(backends)" != 0 ]]; then return 0; fi; sleep 0.2; done
  unit_active || [[ -e "$out" ]]
}
remove() { unit_stop; end_backends; rm -f "$out"; }
'''


# vmdb.lock mode table-drop (added for F96-R, the modes above stay as they were): an operator runs, on the live database,
# the first step of a migration meant for another database, through the operator path. The operator logs in to the
# database VM and, with `sudo -u postgres psql`, drops one application table with the foreign keys that point at it
# (DROP TABLE <table> CASCADE). Every statement of the running application that names the table fails at once with
# 'relation "<table>" does not exist' (ERROR, in the server log the log monitor tails); the statements that do not name it
# run as before (the foreign keys that pointed at it are gone with it, so writes that carry its key still go in). The sudo
# COMMAND= line in auth.log is the change's own trace; DROP TABLE is a DDL line of log_statement 'ddl' at LOG level, which
# stays in the server's local log.
#
# Taking it back needs the table's rows, so before anything changes (prepare, then the guard is armed) the node writes a
# copy the database's own account can read: pg_dump of the table, then the foreign keys that point at it added NOT VALID
# in the same transaction and validated after it (validation reads the referencing table under SHARE UPDATE EXCLUSIVE,
# which does not stop its reads and writes). The copy refuses unless it carries as many rows as the table. The foreign
# keys are also listed in the job's state directory, so state, cleanup and the guard read the catalog for the table and
# for each listed key (gone or not yet validated counts as the change still there). Cleanup has the operator restore the
# copy with psql -f; root brings back whatever is still missing from the same copy and list, then removes them. A
# catalog psql cannot read counts as the change still there: cleanup then keeps the guard armed and recovery waits.
#
# Preflight measures whether the change will hurt (principle 9): the portal has to read through the probe index (the
# path whose statement names the table) at the contract's rate now, from the index's idx_scan over the probe window. Last,
# it refuses while a client session holds a transaction open for more than 30 seconds: DROP TABLE ... CASCADE would queue
# behind it on the referencing tables and stop every statement on them (F60, F66). A drop still waiting for its locks is
# the change too and every take-back ends it first (OP_DDL_WAIT_FUNCTIONS at the end of this file, fix of 2026-12-10).
TABLE_DROP_TABLES = ("department",)
TABLE_DROP_INDEXES = ("petition_receipt_no_key",)
TABLE_PROBE_SECONDS = 15


# set -- <act> <table> <index> <min reads per minute> <probe seconds> <long transaction seconds>
TABLE_DROP_BODY = vm.OPERATOR_FUNCTIONS + br'''act="$1"; table="$2"; index="$3"; min_reads="$4"; probe="$5"; long_s="$6"
job="tbl-$table"; op_ddls=("DROP TABLE $table CASCADE"); op_ddl_referencing=1
db="${PETITION_DB:-petition}"
pg_setpriv="${PG_SETPRIV:-setpriv}"
probe="${TABLE_PROBE_SECONDS:-$probe}"
fks="${OPSJOB_STATE_ROOT:-/var/lib/opsjobs}/$job.fks"
restore="${TABLE_RESTORE_DIR:-/var/lib/postgresql}/$table.sql"
as_postgres() { "$pg_setpriv" --reuid=postgres --regid=postgres --init-groups --reset-env -- "$@"; }
pq() { as_postgres psql -X -q -At -d "$db" -c "$1" </dev/null; }
present_sql="SELECT to_regclass('public.$table') IS NOT NULL"
# t while the table is there, f once it is gone.
present() { pq "$present_sql"; }
# Every foreign key that points at the table, one "<referencing table>|<name>|<definition>" per line.
fk_list() { pq "SELECT c.conrelid::regclass || '|' || c.conname || '|' || pg_get_constraintdef(c.oid) FROM pg_constraint c WHERE c.contype = 'f' AND c.confrelid = to_regclass('public.$table') ORDER BY 1"; }
# t when the key is there and validated, f when it is there unvalidated, nothing when it is gone.
fk_valid() { pq "SELECT convalidated FROM pg_constraint WHERE conname = '$2' AND conrelid = to_regclass('public.$1')"; }
state() {
  local p t n d v
  if ! op_ddl_settled || ! p=$(present); then echo ours; return 0; fi
  if [[ "$p" != t ]]; then echo ours; return 0; fi
  if [[ -s "$fks" ]]; then
    while IFS='|' read -r t n d; do
      if ! v=$(fk_valid "$t" "$n"); then echo ours; return 0; fi
      if [[ "$v" != t ]]; then echo ours; return 0; fi
    done <"$fks"
  fi
  echo default
}
reads() { pq "SELECT coalesce(sum(idx_scan), 0) FROM pg_stat_user_indexes WHERE indexrelname = '$index'"; }
long_xacts() { op_ddl_long_xacts "$long_s"; }
rows=0
check() {
  local p n a b t0 t1 rate
  command -v psql >/dev/null
  command -v pg_dump >/dev/null || { echo "pg_dump is not installed" >&2; exit 1; }
  [[ "$(pq 'SELECT 1')" == 1 ]] || { echo "psql cannot reach $db" >&2; exit 1; }; op_ddl_refuse_waiting
  p=$(present) || { echo "cannot read the catalog for $table" >&2; exit 1; }
  # Gone already: not_default refuses next.
  if [[ "$p" != t ]]; then return 0; fi
  if [[ -z "$op_home" || ! -d "$op_home" ]]; then echo "no home for $operator" >&2; exit 1; fi
  [[ -d "${restore%/*}" ]] || { echo "no directory ${restore%/*} for the copy of $table" >&2; exit 1; }
  rows=$(pq "SELECT count(*) FROM $table")
  n=$(fk_list | grep -c . || true)
  echo "$table holds $rows rows; $n foreign keys point at it" >&2
  if (( rows < 1 )); then echo "$table is empty; there is nothing to lose" >&2; exit 1; fi
  t0=$(date +%s%N); a=$(reads)
  sleep "$probe"
  b=$(reads); t1=$(date +%s%N)
  rate=$(( (b - a) * 60000000000 / (t1 - t0) ))
  echo "reads through $index $(( b - a )) in $(( (t1 - t0) / 1000000 )) ms, ${rate}/min (needs ${min_reads}/min)" >&2
  if (( rate < min_reads )); then echo "the portal reads through $index too little now; try at a busier hour" >&2; exit 1; fi
  n=$(long_xacts)
  if (( n > 0 )); then echo "$n sessions hold a transaction open longer than $long_s s (or a lock on its tables for over $op_ddl_hold_s s); the drop would queue behind them" >&2; exit 1; fi
}
# Before the guard is armed: the copy the database's own account restores from, and the list of foreign keys.
prepare() {
  local t n d copied
  mkdir -p "${fks%/*}"; chmod 700 "${fks%/*}"
  fk_list >"$fks.tmp"
  if ! as_postgres pg_dump --no-password -d "$db" -t "public.$table" </dev/null >"$restore.dump"; then
    echo "pg_dump of $table failed" >&2; rm -f "$restore.dump" "$fks.tmp"; exit 1
  fi
  {
    printf 'BEGIN;\n'
    cat "$restore.dump"
    printf "SELECT pg_catalog.set_config('search_path', 'public', false);\n"
    while IFS='|' read -r t n d; do printf 'ALTER TABLE %s ADD CONSTRAINT %s %s NOT VALID;\n' "$t" "$n" "$d"; done <"$fks.tmp"
    printf 'COMMIT;\n'
    while IFS='|' read -r t n d; do printf 'ALTER TABLE %s VALIDATE CONSTRAINT %s;\n' "$t" "$n"; done <"$fks.tmp"
  } >"$restore.tmp"
  rm -f "$restore.dump"
  grep -q "^CREATE TABLE public\.$table " "$restore.tmp" || { echo "the copy of $table has no table definition" >&2; rm -f "$restore.tmp" "$fks.tmp"; exit 1; }
  copied=$(awk -v t="public.$table" '$1 == "COPY" && $2 == t {f = 1; next} $0 == "\\." {f = 0} f {c++} END {print c + 0}' "$restore.tmp")
  if [[ "$copied" != "$rows" ]]; then
    echo "the copy of $table holds $copied rows, the table $rows" >&2; rm -f "$restore.tmp" "$fks.tmp"; exit 1
  fi
  chown "${TABLE_RESTORE_OWNER:-postgres}" "$restore.tmp"; chmod 600 "$restore.tmp"
  mv -T "$restore.tmp" "$restore"
  mv -T "$fks.tmp" "$fks"
}
# The take-back, as a script of its own (the guard's undo runs it as root; remove pipes it to bash): a waiting drop ended
# first, then the copy when the table is gone, then each listed key gone (added NOT VALID) or not validated (validated).
repair_script() {
  op_ddl_end_script; printf 'sp=%q; db=%q; table=%q; restore=%q; fks=%q\n' "$pg_setpriv" "$db" "$table" "$restore" "$fks"
  cat <<'TABLE_REPAIR'
rq() { "$sp" --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -At -d "$db" -c "$1" </dev/null; }
if [[ "$(rq "SELECT to_regclass('public.$table') IS NOT NULL")" == f ]]; then
  "$sp" --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -v ON_ERROR_STOP=1 -d "$db" -f "$restore" </dev/null >/dev/null
fi
if [[ -s "$fks" ]]; then
  while IFS='|' read -r t n d; do
    v=$(rq "SELECT convalidated FROM pg_constraint WHERE conname = '$n' AND conrelid = to_regclass('public.$t')")
    if [[ -z "$v" ]]; then rq "ALTER TABLE $t ADD CONSTRAINT $n $d NOT VALID" >/dev/null; v=f; fi
    if [[ "$v" == f ]]; then rq "ALTER TABLE $t VALIDATE CONSTRAINT $n" >/dev/null; fi
  done <"$fks"
fi
TABLE_REPAIR
}
undo_body() { repair_script; }
apply() { echo "an operator change goes through the operator session" >&2; exit 2; }
# What is left after the operator's restore (or all of it when the operator session could not run): root brings it back
# from the same copy and list; the copy and the list go once the table and every listed key are back.
remove() {
  if [[ "$(state)" != default ]]; then repair_script | bash -euo pipefail; fi
  if [[ "$(state)" == default ]]; then rm -f "$restore" "$restore.tmp" "$fks" "$fks.tmp"; fi
}
# The operator's commands: psql as the database's own account, one statement; the restore is psql -f of the copy.
op_apply_script() {
  op_line sudo -u postgres psql -X -d "$db" -c "DROP TABLE $table CASCADE"
}
op_remove_script() {
  if [[ "$(present)" == f && -s "$restore" ]]; then op_line sudo -u postgres psql -X -q -v ON_ERROR_STOP=1 -d "$db" -f "$restore"; fi
}
'''


# vmdb.lock mode backfill-cancel (added for F97-R, the modes above stay as they were): an operator's online backfill,
# run by hand and cancelled, through the operator path. The operator logs in to the database VM and, with
# `sudo -u postgres psql`, starts the backfill of a new index the way online schema tools do it: a shadow table built
# like the live one (CREATE TABLE _<table>_new (LIKE <table> INCLUDING ALL)), the new index on it, a first batch of rows
# copied in key order. Then the operator cancels, and the cleanup step moves the live table to the hold name instead of
# the shadow (ALTER TABLE <table> RENAME TO _<table>_old). Every statement of the running application that names the
# table fails at once with 'relation "<table>" does not exist' (ERROR, in the server log the log monitor tails; a
# prepared statement is parsed again by name after the rename, PostgreSQL 16 local trial); the statements that do not
# name it run as before. The rows stay where they were, under the hold name. The sudo COMMAND= lines in auth.log are the
# change's own trace; CREATE, ALTER and DROP are DDL lines of log_statement 'ddl' at LOG level, which stay in the server's
# local log.
#
# No state file of its own: the change is three names in the catalog, which a reboot keeps, so state, cleanup and the
# guard read the catalog (to_regclass of the live, hold and shadow names). Live alone is as installed; the hold name
# without the live one is the change; a shadow left beside the live table (an operator session that stopped half way)
# is neither and keeps recovery waiting until cleanup drops it. Cleanup has the operator move the table back and drop the
# shadow; root does whatever is left. A catalog psql cannot read counts as the change still there: cleanup then keeps
# the guard armed and recovery waits.
#
# A rename still waiting for its lock is the change too (review 13a, PostgreSQL 16 trial): the rename needs ACCESS
# EXCLUSIVE, and when a transaction that holds the table outlives the operator session (its 300-second limit, or a run
# the runner stops), the server keeps the rename waiting with its client gone and commits it once that transaction ends.
# So the state counts the active backends whose statement is exactly that rename (pg_stat_activity), and the take-back
# ends them (pg_terminate_backend) and waits until none is left before it reads and repairs the names. Otherwise cleanup
# would see the live table, drop the shadow and disarm, and the rename would land afterwards with no guard.
#
# Preflight measures whether the change will hurt (principle 9): the portal has to write to the table at the contract's
# rate now (the statistics collector's n_tup_ins over the probe window). Then, right before the guard and the operator,
# it refuses while any session of the database holds a transaction open for more than 30 seconds: the rename would
# queue behind it and stop every statement on the table (another failure, F60, F66). The copy reads the live table under
# ACCESS SHARE only, which no statement of the portal waits for.
BACKFILL_TABLES = {"petition_history": ("actor_id, created_at",)}
BACKFILL_PROBE_SECONDS = 15


# set -- <act> <table> <index columns> <copy rows> <min writes per minute> <probe seconds> <long transaction seconds>
BACKFILL_BODY = vm.OPERATOR_FUNCTIONS + br'''act="$1"; table="$2"; columns="$3"; copy_rows="$4"; min_writes="$5"; probe="$6"; long_s="$7"
job="bf-$table"
db="${PETITION_DB:-petition}"
pg_setpriv="${PG_SETPRIV:-setpriv}"
probe="${BACKFILL_PROBE_SECONDS:-$probe}"
shadow="_${table}_new"
hold="_${table}_old"
as_postgres() { "$pg_setpriv" --reuid=postgres --regid=postgres --init-groups --reset-env -- "$@"; }
pq() { as_postgres psql -X -q -At -d "$db" -c "$1"; }
rename_sql="ALTER TABLE $table RENAME TO $hold"
pending_sql="SELECT count(*) FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND state = 'active' AND query = '$rename_sql'"
names_sql="SELECT (to_regclass('public.$table') IS NOT NULL)::int || '|' || (to_regclass('public.$hold') IS NOT NULL)::int || '|' || (to_regclass('public.$shadow') IS NOT NULL)::int || '|' || ($pending_sql)"
# "<live>|<hold>|<shadow>|<renames waiting>": 1|0|0|0 as installed; 0|1|<0 or 1>|0 once the live table is under the hold
# name; a rename still waiting for its lock (last field above 0) is the change on its way.
names() { pq "$names_sql"; }
state() {
  local c
  if ! c=$(names); then echo ours; return 0; fi
  if [[ "${c##*|}" =~ ^[1-9][0-9]*$ ]]; then echo ours; return 0; fi
  case "$c" in
    "1|0|0|0") echo default ;;
    "0|1|0|0"|"0|1|1|0") echo ours ;;
    "1|0|1|0") echo shadow-left ;;
    *) echo missing ;;
  esac
}
written() { pq "SELECT coalesce(sum(n_tup_ins), 0) FROM pg_stat_user_tables WHERE relname = '$table' AND schemaname = 'public'"; }
long_xacts() { pq "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid() AND xact_start < now() - interval '$long_s seconds'"; }
check() {
  local c n a b t0 t1 per_min
  command -v psql >/dev/null
  [[ "$(pq 'SELECT 1')" == 1 ]] || { echo "psql cannot reach $db" >&2; exit 1; }
  c=$(names) || { echo "cannot read the catalog for $table" >&2; exit 1; }
  # Moved already, a rename waiting, or a shadow or hold left behind: not_default refuses next.
  if [[ "$c" != "1|0|0|0" ]]; then return 0; fi
  if [[ -z "$op_home" || ! -d "$op_home" ]]; then echo "no home for $operator" >&2; exit 1; fi
  t0=$(date +%s%N); a=$(written)
  sleep "$probe"
  b=$(written); t1=$(date +%s%N)
  per_min=$(( (b - a) * 60000000000 / (t1 - t0) ))
  echo "$table alone, writes to it $(( b - a )) in $(( (t1 - t0) / 1000000 )) ms, ${per_min}/min (needs ${min_writes}/min)" >&2
  if (( per_min < min_writes )); then echo "the portal writes too little to $table now; try at a busier hour" >&2; exit 1; fi
  # Last, so that the window between this look and the operator's rename is as short as it can be.
  n=$(long_xacts)
  if (( n > 0 )); then echo "$n sessions hold a transaction open longer than $long_s s; the rename would queue behind them" >&2; exit 1; fi
}
# The take-back, as a script of its own (the guard's undo runs it as root; remove pipes it to bash): first the renames
# still waiting for their lock are ended and gone (else one would land after the repair), then the live table back from
# the hold name when only the hold stands, then the shadow dropped when the live table stands.
repair_script() {
  printf 'sp=%q; db=%q; table=%q; hold=%q; shadow=%q; pending_sql=%q\n' "$pg_setpriv" "$db" "$table" "$hold" "$shadow" "$pending_sql"
  cat <<'BACKFILL_REPAIR'
rq() { "$sp" --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -At -d "$db" -c "$1" </dev/null; }
if [[ "$(rq "$pending_sql")" != 0 ]]; then
  rq "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND state = 'active' AND query = 'ALTER TABLE $table RENAME TO $hold'" >/dev/null
  for _ in $(seq 1 20); do [[ "$(rq "$pending_sql")" == 0 ]] && break; sleep 0.5; done
  [[ "$(rq "$pending_sql")" == 0 ]]
fi
live=$(rq "SELECT to_regclass('public.$table') IS NOT NULL")
if [[ "$live" == f && "$(rq "SELECT to_regclass('public.$hold') IS NOT NULL")" == t ]]; then
  rq "ALTER TABLE $hold RENAME TO $table" >/dev/null
  live=t
fi
if [[ "$live" == t && "$(rq "SELECT to_regclass('public.$shadow') IS NOT NULL")" == t ]]; then
  rq "DROP TABLE $shadow" >/dev/null
fi
BACKFILL_REPAIR
}
undo_body() { repair_script; }
apply() { echo "an operator change goes through the operator session" >&2; exit 2; }
# What is left after the operator's undo (or all of it when the operator session could not run): root moves the table
# back and drops the shadow.
remove() { if [[ "$(state)" != default ]]; then repair_script | bash -euo pipefail; fi; }
# The operator's commands: psql as the database's own account, one statement each.
op_apply_script() {
  op_line sudo -u postgres psql -X -d "$db" -c "CREATE TABLE $shadow (LIKE $table INCLUDING ALL)"
  op_line sudo -u postgres psql -X -d "$db" -c "CREATE INDEX ON $shadow ($columns)"
  op_line sudo -u postgres psql -X -d "$db" -c "INSERT INTO $shadow SELECT * FROM $table ORDER BY 1 LIMIT $copy_rows"
  op_line sudo -u postgres psql -X -d "$db" -c "ALTER TABLE $table RENAME TO $hold"
}
op_remove_script() {
  local live held shadowed waiting
  IFS='|' read -r live held shadowed waiting < <(names)
  if [[ "$live" == 0 && "$held" == 1 ]]; then op_line sudo -u postgres psql -X -d "$db" -c "ALTER TABLE $hold RENAME TO $table"; fi
  if [[ "$shadowed" == 1 ]]; then op_line sudo -u postgres psql -X -d "$db" -c "DROP TABLE $shadow"; fi
}
'''


# The operator's DDL that waits for its lock (lock-wait fix 2026-12-10, audit-lockwait; drop-index F81-R, column-rename
# F90-R and table-drop F96-R, the other modes stay as they were). The operator's `sudo -u postgres psql -c "<DDL>"` has
# no lock_timeout (the installed 0, as in the original incidents), so behind a transaction that holds the table it waits
# for ACCESS EXCLUSIVE. If the run ends meanwhile (the operator session's 300-second limit, an abort, a lost client), the
# server keeps the statement waiting with its client gone (client_connection_check_interval 0) and commits it once that
# transaction ends: a change with no guard and no run. The catalog cannot tell (nothing has changed yet), so a body that
# takes these functions lists its operator's statements, exactly as typed, in op_ddls, and
#  - state counts an active client backend running one of them as ours (op_ddl_settled false): cleanup then keeps the
#    guard armed and recovery waits, as F92-R does for its migration (pg_stat_activity query = the statement);
#  - every take-back (remove for cleanup and a reboot's leftovers, the guard's undo) first ends them with
#    pg_terminate_backend (op_ddl_end, op_ddl_end_script; a terminated wait rolls back, nothing lands) and sees none left
#    before it reads and repairs the catalog; if one outlives the wait the take-back fails and the guard stays armed;
#  - files the take-back needs (F96-R's copy and key list, F81-R's definition) go only after that.
# A reboot ends the waiting backend itself (nothing commits). Matching is on the statement text, as F92-R does; F86-R
# ends its own sessions by application_name. The long-transaction preflight (op_ddl_long_xacts) counts client backends
# and anti-wraparound autovacuum workers: an ordinary autovacuum gives way to an ACCESS EXCLUSIVE request by itself and
# its open transaction used to refuse a run for nothing (F92-R keeps its own query with the same filter). It also counts,
# since 2026-12-11, a younger transaction that has held a lock on the statement's tables for more than 5 seconds, and
# preflight refuses first of all while a statement of the change still waits (review fix05 of 2026-12-10).
OP_DDL_WAIT_FUNCTIONS = br'''op_ddl_end_seconds="${OP_DDL_END_SECONDS:-10}"
op_ddl_hold_s="${OP_DDL_HOLD_SECONDS:-5}"
# The client backends of this database other than this one running one of the operator's statements (or waiting for
# its lock).
op_ddl_where() {
  local s list="" sq="'" q2="''"
  for s in "${op_ddls[@]}"; do list+="${list:+, }'${s//$sq/$q2}'"; done
  printf "backend_type = 'client backend' AND state = 'active' AND datname = current_database() AND pid <> pg_backend_pid() AND query IN (%s)" "$list"
}
op_ddl_waiting() { pq "SELECT count(*) FROM pg_stat_activity WHERE $(op_ddl_where)"; }
# None of them: the catalog tells the whole state. False while one runs or waits, and when psql cannot read the view.
op_ddl_settled() { local n; n=$(op_ddl_waiting) && [[ "$n" == 0 ]]; }
# Ends them and waits until none is left; fails when one outlives the wait (the change stays ours, the guard armed).
op_ddl_end() {
  local _
  if op_ddl_settled; then return 0; fi
  pq "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE $(op_ddl_where)" >/dev/null
  for _ in $(seq 1 $(( op_ddl_end_seconds * 2 ))); do if op_ddl_settled; then return 0; fi; sleep 0.5; done
  if op_ddl_settled; then return 0; fi
  echo "a waiting statement is still there after ${op_ddl_end_seconds}s" >&2
  return 1
}
# Preflight and run, before anything else is read: a statement of the change still waiting from an earlier run refuses
# at once (the reads that follow would queue behind its lock request until the executor's time limit).
op_ddl_refuse_waiting() {
  local n
  n=$(op_ddl_waiting) || { echo "cannot read pg_stat_activity" >&2; exit 1; }
  if [[ "$n" != 0 ]]; then echo "the change is ours: $n statements of it still wait for their lock" >&2; exit 1; fi
}
# The same as the first lines of the guard's undo (run as root, set -euo pipefail): it stops there when one is left.
op_ddl_end_script() {
  local w
  w=$(op_ddl_where)
  printf 'ddl_q() { %q --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -At -d %q -c "$1" </dev/null; }\n' "$pg_setpriv" "$db"
  printf 'ddl_none() { local n; n=$(ddl_q %q) && [[ "$n" == 0 ]]; }\n' "SELECT count(*) FROM pg_stat_activity WHERE $w"
  printf 'if ! ddl_none; then\n'
  printf '  ddl_q %q >/dev/null\n' "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE $w"
  printf '  for _ in $(seq 1 %d); do if ddl_none; then break; fi; sleep 0.5; done\n' $(( op_ddl_end_seconds * 2 ))
  printf '  ddl_none || { echo %q >&2; exit 1; }\n' "a waiting statement is still there after ${op_ddl_end_seconds}s"
  printf 'fi\n'
}
# Sessions the statement would wait behind: client backends and anti-wraparound autovacuum workers (an ordinary
# autovacuum gives way to an ACCESS EXCLUSIVE request by itself, an anti-wraparound one does not).
op_ddl_blockers="(backend_type = 'client backend' OR (backend_type = 'autovacuum worker' AND query LIKE '%(to prevent wraparound)%'))"
# The relations the statement locks: the table, and with op_ddl_referencing the tables whose foreign keys point at it.
op_ddl_relations() {
  printf "SELECT to_regclass('public.%s')" "$table"
  if [[ -n "${op_ddl_referencing:-}" ]]; then
    printf " UNION SELECT c.conrelid FROM pg_constraint c WHERE c.contype = 'f' AND c.confrelid = to_regclass('public.%s')" "$table"
  fi
}
# Such sessions with a transaction open for longer than $1 seconds, plus (said on stderr) those whose younger transaction
# has held a lock on one of the statement's relations for more than op_ddl_hold_s seconds: the application's own hold
# them for well under a second, so a longer holder would keep the statement waiting just the same.
# A count psql cannot read counts as one such session (fail closed: the run is refused, nothing changes).
op_ddl_long_xacts() {
  local long held
  if ! long=$(pq "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid() AND $op_ddl_blockers AND xact_start < now() - interval '$1 seconds'") \
    || ! held=$(pq "SELECT count(*) FROM pg_stat_activity a WHERE a.datname = current_database() AND a.pid <> pg_backend_pid() AND $op_ddl_blockers AND a.xact_start >= now() - interval '$1 seconds' AND a.xact_start < now() - interval '$op_ddl_hold_s seconds' AND EXISTS (SELECT 1 FROM pg_locks l WHERE l.pid = a.pid AND l.granted AND l.relation IN ($(op_ddl_relations)))") \
    || [[ ! "$long" =~ ^[0-9]+$ || ! "$held" =~ ^[0-9]+$ ]]; then
    echo "cannot read pg_stat_activity" >&2; echo 1; return 0
  fi
  if (( held > 0 )); then echo "$held sessions have held a lock on the change's tables for more than ${op_ddl_hold_s} s" >&2; fi
  echo $(( long + held ))
}
op_ddl_refuse_long_xacts() {
  local n
  n=$(op_ddl_long_xacts "$1")
  if (( n > 0 )); then echo "$n sessions hold a transaction open longer than $1 s (or a lock on its tables for over $op_ddl_hold_s s); the change would queue behind them" >&2; exit 1; fi
}
'''
# Put in front of the three bodies here, so that the bodies above keep their line numbers (other scenarios' code anchors
# point below them). A new body writes `vm.OPERATOR_FUNCTIONS + OP_DDL_WAIT_FUNCTIONS + br'''...'''` and sets op_ddls.
DDL_BODY = OP_DDL_WAIT_FUNCTIONS + DDL_BODY
COLUMN_BODY = OP_DDL_WAIT_FUNCTIONS + COLUMN_BODY
TABLE_DROP_BODY = OP_DDL_WAIT_FUNCTIONS + TABLE_DROP_BODY


# vmdb.lock mode grant-reconcile (added for F96-H, the modes and bodies above stay as they were; added at the end so
# their line numbers do not move): an operator reconciles the application role's table privileges with a declared set,
# through the operator path. The operator logs in to the database VM and, with `sudo -u postgres psql`, runs one command
# of two statements, which psql sends as one transaction: REVOKE ALL ON ALL TABLES IN SCHEMA public FROM <role>, then
# GRANT SELECT, INSERT, UPDATE, DELETE ON <the declared tables> TO <role>. The declared tables are every table of the
# schema but one (GRANT_LEAVE_OUT), so the role (the tables' owner on this testbed) keeps reading and writing the others
# and loses every privilege on that one. Every statement of the running application that reads it fails at once with
# 'permission denied for table <table>' (ERROR, in the server log the log monitor tails), and so does every insert into
# a table whose foreign key points at it: the key check runs as that table's owner, which is the role. GRANT and REVOKE
# take no table lock (local PostgreSQL 16 test, design sheet F96-H §4-1), so nothing queues. The sudo COMMAND= line in
# auth.log is the change's own trace; GRANT and REVOKE are DDL lines of log_statement 'ddl' at LOG level, which stay in
# the server's local log. The output is two command tags, no result table, so psql never opens a pager.
#
# No state file of its own: the change is the privileges in the catalog, which a reboot keeps, so state, cleanup and the
# guard read the catalog (has_table_privilege of the role on every table of the schema, for the seven table privileges)
# and grant everything back whenever one is missing: GRANT ALL ON ALL TABLES IN SCHEMA public TO <role>. As installed the
# role owns every table and holds every privilege, so a missing one is this change. A catalog psql cannot read counts as
# the change still there: cleanup then keeps the guard armed and recovery waits.
#
# Preflight measures whether the change will hurt (principle 9): the portal has to read through the probe index (the
# receipt lookup, whose statement joins the left-out table) at the contract's rate now, from the index's idx_scan over
# the probe window. It also refuses unless the schema's tables are exactly GRANT_TABLES (a table the declaration does not
# know would lose its privileges too) and the role exists.
GRANT_TABLES = ("app_user", "batch_run", "department", "petition", "petition_answer", "petition_archive",
                "petition_attachment", "petition_history", "petition_history_archive", "stats_dept_monthly")
GRANT_LEAVE_OUT = ("department",)
GRANT_INDEXES = ("petition_receipt_no_key",)
GRANT_PROBE_SECONDS = 15

# set -- <act> <role> <left-out table> <the schema's tables, space separated> <probe index> <min reads per minute>
#        <probe seconds>
GRANT_BODY = vm.OPERATOR_FUNCTIONS + br'''act="$1"; role="$2"; leave_out="$3"; tables="$4"; index="$5"; min_reads="$6"; probe="$7"
job="grant-$role"
db="${PETITION_DB:-petition}"
pg_setpriv="${PG_SETPRIV:-setpriv}"
probe="${GRANT_PROBE_SECONDS:-$probe}"
as_postgres() { "$pg_setpriv" --reuid=postgres --regid=postgres --init-groups --reset-env -- "$@"; }
pq() { as_postgres psql -X -q -At -d "$db" -c "$1" </dev/null; }
declared=""
for t in $tables; do if [[ "$t" != "$leave_out" ]]; then declared+="${declared:+, }$t"; fi; done
reconcile="REVOKE ALL ON ALL TABLES IN SCHEMA public FROM $role; GRANT SELECT, INSERT, UPDATE, DELETE ON $declared TO $role"
restore="GRANT ALL ON ALL TABLES IN SCHEMA public TO $role"
# The table privileges the role lacks, counted over every table of the schema: 0 as installed.
missing_sql="SELECT count(*) FROM pg_class c CROSS JOIN unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) AS p(priv) WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p') AND NOT has_table_privilege('$role', c.oid, p.priv)"
missing() { pq "$missing_sql"; }
table_set() { pq "SELECT string_agg(relname, ' ' ORDER BY relname) FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r', 'p')"; }
state() {
  local n
  if ! n=$(missing); then echo ours; return 0; fi
  if [[ "$n" == 0 ]]; then echo default; else echo ours; fi
}
reads() { pq "SELECT coalesce(sum(idx_scan), 0) FROM pg_stat_user_indexes WHERE indexrelname = '$index'"; }
check() {
  local n t a b t0 t1 rate
  command -v psql >/dev/null
  [[ "$(pq 'SELECT 1')" == 1 ]] || { echo "psql cannot reach $db" >&2; exit 1; }
  [[ "$(pq "SELECT count(*) FROM pg_roles WHERE rolname = '$role'")" == 1 ]] || { echo "role $role is not in the cluster" >&2; exit 1; }
  t=$(table_set) || { echo "cannot read the tables of $db" >&2; exit 1; }
  if [[ "$t" != "$tables" ]]; then echo "the tables of $db are not the declared set: $t" >&2; exit 1; fi
  n=$(missing) || { echo "cannot read the privileges of $role" >&2; exit 1; }
  # A privilege missing already: not_default refuses next.
  if [[ "$n" != 0 ]]; then return 0; fi
  if [[ -z "$op_home" || ! -d "$op_home" ]]; then echo "no home for $operator" >&2; exit 1; fi
  t0=$(date +%s%N); a=$(reads)
  sleep "$probe"
  b=$(reads); t1=$(date +%s%N)
  rate=$(( (b - a) * 60000000000 / (t1 - t0) ))
  echo "reads through $index $(( b - a )) in $(( (t1 - t0) / 1000000 )) ms, ${rate}/min (needs ${min_reads}/min)" >&2
  if (( rate < min_reads )); then echo "the portal reads through $index too little now; try at a busier hour" >&2; exit 1; fi
}
# The guard's undo (root): grant everything back while a privilege is missing, and also when the catalog cannot be read
# (granting what the role holds already changes nothing).
undo_body() {
  printf 'n=$(%q --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -At -d %q -c %q </dev/null || true)\n' \
    "$pg_setpriv" "$db" "$missing_sql"
  printf 'if [[ "$n" != 0 ]]; then\n'
  printf '  %q --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -d %q -c %q </dev/null\n' "$pg_setpriv" "$db" "$restore"
  printf 'fi\n'
}
apply() { echo "an operator change goes through the operator session" >&2; exit 2; }
# What is left after the operator's undo (or all of it when the operator session could not run): root grants it back.
remove() { local n; n=$(missing); if [[ "$n" != 0 ]]; then pq "$restore" >/dev/null; fi; }
# The operator's commands: psql as the database's own account; the reconciliation is one command, one transaction.
op_apply_script() {
  op_line sudo -u postgres psql -X -d "$db" -c "$reconcile"
}
op_remove_script() {
  local n
  if n=$(missing) && [[ "$n" != 0 ]]; then op_line sudo -u postgres psql -X -d "$db" -c "$restore"; fi
}
'''


# vmdb.workload mode slot-fill (added for F86-H, the plain workload mode stays as it was): a data job on the database VM
# that runs many parallel sessions, each one connection that repeats one heavy read statement and never lets go. A named
# transient unit (the contract's name and description, started as root like the other named jobs) runs `workers` psql
# clients as the postgres account with the contract's application_name; each reads the statement followed by `\watch 1`
# from stdin, so it keeps its one connection and runs the statement again a second after the last one ended. The job
# does not lower its own parallelism when the server is full: a worker that cannot get a connection ends. With as many
# workers as the server has connection slots (max_connections, the superuser's reserved slots included) the job takes
# every slot the application is not holding at that moment, and the application's new connections are refused
# ('sorry, too many clients already' or 'remaining connection slots are reserved ...'). The unit carries RuntimeMaxSec
# (the contract's runtime) so it ends by itself if nothing stops it.
#
# Stopping the unit ends only the psql clients (the unit's control group); the backends live under the postmaster and
# end once the statement they are on is done and its result cannot be sent. Until then every slot may still be taken,
# also for the postgres account, so the take-back tries to end the job's sessions again and again for a while instead of
# failing on its first refused connection. Nothing here signals a server process (signalling a backend from outside
# makes the postmaster restart the whole server).
#
# What reaches 119 (no DPM, design §1): the unit's start and stop lines (syslog), about `workers` psql processes run by
# postgres and as many postgres backends in the process sample, db01's CPU, and the server log lines of the refused
# connections (FATAL, matched by the log monitor). The application's side: its refused new connections as
# 'database access failed' ERROR and 503 outside a transaction, another 5xx for the transactional writes.
#
# Preflight measures whether the job will hurt (principle 9): the workers must reach the server's connection slots, the
# server must have the memory for that many sessions, and the portal must look up receipts (petition_receipt_no_key) at
# least at the contract's rate now: at a quiet hour the few connections the pools already hold serve most requests.
SLOT_FILL_PROBE_SECONDS = 30
SLOT_FILL_INDEX = "petition_receipt_no_key"

# set -- <act> <unit> <description> <app name> <sql> <workers> <index> <min reads per minute> <probe seconds>
#        <min available MiB> <runtime>
SLOT_FILL_BODY = vm.UNIT_FUNCTIONS + br'''act="$1"; unit="$2"; description="$3"; app="$4"; sql="$5"; workers="$6"
tindex="$7"; min_reads="$8"; probe="$9"; min_free="${10}"; runtime="${11}"
job="$unit"
db="${PETITION_DB:-petition}"
pg_setpriv="${PG_SETPRIV:-setpriv}"
probe="${SLOT_FILL_PROBE_SECONDS:-$probe}"
end_tries="${SLOT_FILL_END_TRIES:-90}"
end_pause="${SLOT_FILL_END_PAUSE:-2}"
as_postgres() { "$pg_setpriv" --reuid=postgres --regid=postgres --init-groups --reset-env -- "$@"; }
pq() { as_postgres psql -X -q -At -d "$db" -c "$1"; }
end_sql="SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE application_name = '$app' AND pid <> pg_backend_pid()"
# The job's sessions; empty when psql cannot get a connection (every slot taken), which state reads as ours.
backends() { pq "SELECT count(*) FROM pg_stat_activity WHERE application_name = '$app' AND pid <> pg_backend_pid()" 2>/dev/null || true; }
state() {
  if unit_active || [[ "$(backends)" != 0 ]]; then echo ours; return 0; fi
  echo default
}
available_mib() { awk '/^MemAvailable:/ { print int($2 / 1024) }' "${MEMINFO_FILE:-/proc/meminfo}"; }
reads() { pq "SELECT coalesce(sum(idx_scan), 0) FROM pg_stat_user_indexes WHERE indexrelname = '$tindex'"; }
check() {
  local slots used free a b t0 t1 per_min
  command -v psql >/dev/null
  [[ "$(pq 'SELECT 1')" == 1 ]] || { echo "psql cannot reach $db" >&2; exit 1; }
  if unit_active; then echo "$unit is already running" >&2; exit 1; fi
  if [[ "$(backends)" != 0 ]]; then echo "a session named $app is already there" >&2; exit 1; fi
  slots=$(pq "SELECT current_setting('max_connections')")
  used=$(pq "SELECT count(*) FROM pg_stat_activity WHERE backend_type = 'client backend'")
  [[ "$slots" =~ ^[0-9]+$ && "$used" =~ ^[0-9]+$ ]] || { echo "cannot read the connection slots" >&2; exit 1; }
  if (( workers < slots )); then echo "$workers workers would leave some of the $slots connection slots free" >&2; exit 1; fi
  # The lookup rate is read off this index; without it (dropped, or invalid) the count would stay 0.
  [[ "$(pq "SELECT count(*) FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid WHERE c.relname = '$tindex' AND i.indisvalid")" == 1 ]] \
    || { echo "no valid index $tindex to count the lookups by" >&2; exit 1; }
  free=$(available_mib)
  [[ "$free" =~ ^[0-9]+$ ]] || { echo "cannot read the available memory" >&2; exit 1; }
  if (( free < min_free )); then echo "only ${free} MiB available (needs ${min_free} MiB for $workers sessions)" >&2; exit 1; fi
  t0=$(date +%s%N); a=$(reads)
  sleep "$probe"
  b=$(reads); t1=$(date +%s%N)
  per_min=$(( (b - a) * 60000000000 / (t1 - t0) ))
  echo "connection slots $slots, client sessions $used, workers $workers, ${free} MiB available, reads through $tindex ${per_min}/min (at least ${min_reads}/min)" >&2
  if (( per_min < min_reads )); then echo "the portal is too quiet now for its pools to run short; try at a busier hour" >&2; exit 1; fi
}
# The guard's undo (root): stop the unit, then end the job's sessions once a connection can be had again.
undo_body() {
  unit_undo
  printf 'for _ in $(seq 1 %q); do\n' "$end_tries"
  printf '  if n=$(%q --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -At -d %q -c %q </dev/null 2>/dev/null); then\n' \
    "$pg_setpriv" "$db" "$end_sql"
  printf '    if [[ "$(%q --reuid=postgres --regid=postgres --init-groups --reset-env -- psql -X -q -At -d %q -c %q </dev/null 2>/dev/null)" == 0 ]]; then break; fi\n' \
    "$pg_setpriv" "$db" "SELECT count(*) FROM pg_stat_activity WHERE application_name = '$app' AND pid <> pg_backend_pid()"
  printf '  fi\n  sleep %q\ndone\n' "$end_pause"
}
apply() {
  local line="$sql \\watch 1"
  unit_start --property=RuntimeMaxSec="$runtime" /usr/bin/env PGAPPNAME="$app" "$pg_setpriv" --reuid=postgres --regid=postgres --init-groups -- \
    /bin/bash -c 'for _ in $(seq 1 "$3"); do printf "%s\n" "$1" | psql -X -q -d "$2" >/dev/null 2>&1 & done; wait' match "$line" "$db" "$workers"
  local _
  for _ in $(seq 1 50); do if [[ "$(backends)" != 0 ]] || unit_active; then return 0; fi; sleep 0.2; done
  unit_active
}
remove() {
  local _
  unit_stop
  for _ in $(seq 1 "$end_tries"); do
    if pq "$end_sql" >/dev/null 2>&1 && [[ "$(backends)" == 0 ]]; then return 0; fi
    sleep "$end_pause"
  done
}
'''
