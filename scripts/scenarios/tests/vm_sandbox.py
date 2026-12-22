"""Fakes for the civil-petition VM executors (profiles/vm_executor_common.py and its executors).

Not a test module. The executors' node programs run as root on a VM and their runner side runs ssh in
the runner container. The tests run the real programs: tc, nft and ip against a real kernel inside an
unprivileged user and network namespace (`unshare -rn`), everything else against small fakes that keep
state as files and log every call:

- ssh: `-O check` answers from the file ``master-<host>`` (present = the runner's master is up); any
  other call runs the remote command locally (sudo -n dropped) and logs the destination. A file
  ``down-<host>`` makes every call fail like an unreachable host. A file ``env-<host>`` (shell assignments) is read
  before the remote command, so a test can keep two VMs apart (their units, guard and files); ``operator-down-<host>``
  refuses the operator's login on that VM only.
- ssh as the operator (sysop): a login on a real pty (PTY_REMOTE, `pty.fork`), the remote command run by
  `bash -c` as sshd runs it with the login shell, and whatever came on ssh's stdin typed into that pty. The
  operator's sudo reads the terminal (as sudo with use_pty relays it), so lines typed ahead are eaten exactly
  where a real session would lose them (review rv-t4o H1). A held operator-*.lock is noted on the login line.
- setpriv, sudo: setpriv (the database executors' account switch) logs and runs; sudo logs its syslog line.
- systemd-run, systemctl (UNIT_SYSTEMD_RUN, UNIT_SYSTEMCTL): named units and services; a unit's
  command runs in the background and the unit is active while it lives.
- psql, conntrack, sysctl: just enough to answer the executors' queries (vmdb.lock drop-index: index-present, idx-scans;
  vmdb.lock export: the script on stdin, tup-ins; vmdb.lock login-disable: role-login, role-terminated;
  vmdb.lock grant-reconcile: grant-missing;
  vmdb.lock column-rename: col-state; vmdb.lock read-only-default: ro-live, ro-file; vmdb.lock migration-queue:
  mig-waiting, mig-cancel, mig-column, the export's backends; the operator's DDL waiting for its lock behind a
  transaction, in a backend that outlives its client: ddl-blocker, ddl-waiting, ddl-terminate, ddl-stuck, ddl-done).
The U8 guard keeps its own fake systemd (node_guard_fakes).
"""
from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
import time
from pathlib import Path

import node_guard_fakes

SSH = r'''#!/usr/bin/env bash
d="$VM_SANDBOX"
dest=""; check=no; bind=""; tty=no; nostdin=no; opts=()
while (( $# )); do
  case "$1" in
    -O) [[ "$2" == check ]] && check=yes; shift 2 ;;
    -b) bind="$2"; shift 2 ;;
    -o) opts+=("$2"); shift 2 ;;
    -F|-i|-p|-l) shift 2 ;;
    -tt|-t) tty=yes; shift ;;
    -n) nostdin=yes; shift ;;
    -*) shift ;;
    *) dest="$1"; shift; break ;;
  esac
done
host="${dest#*@}"
# A file env-<host> gives that VM its own state (units, guard, files) where a test needs two VMs apart (vm.service rollout).
if [[ -e "$d/env-$host" ]]; then set -a; . "$d/env-$host"; set +a; fi
if [[ -e "$d/down-$host" ]]; then echo "ssh: connect to host $host port 22: No route to host" >&2; exit 255; fi
if [[ "$check" == yes ]]; then
  printf 'check %s\n' "$dest" >>"$d/ssh-log"
  [[ -e "$d/master-$host" ]] && exit 0
  echo "Control socket connect: No such file or directory" >&2; exit 255
fi
args="$*"
printf 'call %s %s\n' "$dest" "${args//$'\n'/\\n}" >>"$d/ssh-log"
if [[ "${dest%@*}" == hvjob ]]; then exec "$VM_SANDBOX_HV_FRONT"; fi
# An operator login: a new connection (never the master), from the bind address, with a pty. The commands run as the
# operator in its home; sudo then logs TTY=pts/0 like a real login's.
if [[ "${dest%@*}" == sysop ]]; then
  lock=free
  for f in "${CIVIL_PETITION_SSH_CONTROL_DIR:-/nonexistent}"/operator-*.lock; do
    [[ -e "$f" ]] && ! flock -n "$f" true && lock=held
  done
  printf 'login %s bind=%s tty=%s opts=%s stdin=%s lock=%s\n' "$dest" "$bind" "$tty" "${opts[*]}" \
    "$([[ $nostdin == yes ]] && echo null || echo open)" "$lock" >>"$d/ssh-log"
  [[ -e "$d/operator-down" || -e "$d/operator-down-$host" ]] && { echo "ssh: connect to host $host port 22: Connection refused" >&2; exit 255; }
  # A hung session: this process itself (standing for ssh) waits; its pid is noted for the test.
  if [[ -e "$d/operator-hang" ]]; then echo $$ >"$d/operator-hang.pid"; exec sleep 300; fi
  export FAKE_SUDO_USER=sysop FAKE_TTY=pts/0 FAKE_SUDO_READS_TTY=1 PATH="$d/op-bin:$PATH" HOME="$OPS_HOME"
  cd "$OPS_HOME"
  [[ $nostdin == yes ]] && exec </dev/null
  exec python3 "$d/vm-bin/pty-remote" "$*"
fi
if [[ "$1" == sudo ]]; then shift; [[ "$1" == -n ]] && shift; fi
# A file fail-state makes the read of the change's state fail (the management connection lost right after a run).
if [[ -e "$d/fail-state" ]]; then
  IFS= read -r first || true
  if [[ "$first" == "set -- state"* ]]; then echo "ssh: connection lost" >&2; exit 255; fi
  { printf '%s\n' "$first"; cat; } | "$@"
  exit "${PIPESTATUS[1]}"
fi
exec "$@"
'''

SETPRIV = r'''#!/usr/bin/env bash
user=""
while [[ "$1" != -- ]]; do case "$1" in --reuid=*) user="${1#--reuid=}" ;; esac; shift; done
shift
printf '%s: %s\n' "$user" "$*" >>"$VM_SANDBOX/operator-log"
printf '%s %s\n' "$(pwd)" "$*" >>"$VM_SANDBOX/operator-cwd"
export FAKE_SUDO_USER="$user"
exec "$@"
'''

# curl on the VM: the application's health answers unless the file health-down is there; every URL is logged.
CURL = r'''#!/usr/bin/env bash
printf '%s\n' "${@: -1}" >>"$VM_SANDBOX/curl-log"
[[ ! -e "$VM_SANDBOX/health-down" ]]
'''

SUDO = r'''#!/usr/bin/env bash
[[ "$1" == -n ]] && shift
# sudo -u <account> (the operator's psql as the database's own account): logged as USER=<account>.
as=root; if [[ "$1" == -u ]]; then as="$2"; shift 2; fi
# The operator's sudo on a pty reads the terminal (use_pty relays it): it eats whatever was typed ahead.
if [[ -n "${FAKE_SUDO_READS_TTY:-}" ]]; then while IFS= read -r -t 0.2 _ </dev/tty 2>/dev/null; do :; done; fi
printf 'sudo %s\n' "$*" >>"$VM_SANDBOX/sudo-log"
# The line sudo itself sends to syslog (auth facility), with the working directory it would log.
printf '%s : TTY=%s ; PWD=%s ; USER=%s ; COMMAND=%s\n' "${FAKE_SUDO_USER:-root}" "${FAKE_TTY:-unknown}" "$(pwd)" "$as" "$*" >>"$VM_SANDBOX/sudo-syslog"
exec "$@"
'''

UNIT_RUN = r'''#!/usr/bin/env bash
d="$VM_SANDBOX/units"; mkdir -p "$d"
unit=""; desc=""; props=()
while [[ "${1:-}" == --* ]]; do
  case "$1" in
    --unit=*) unit="${1#--unit=}" ;;
    --description=*) desc="${1#--description=}" ;;
    --property=*) props+=("${1#--property=}") ;;
    --uid=*|--gid=*) props+=("$1") ;;
  esac
  shift
done
[[ -n "$unit" && $# -gt 0 ]] || { echo "fake systemd-run: bad call" >&2; exit 1; }
if [[ -e "$d/$unit.pid" ]] && kill -0 "$(cat "$d/$unit.pid")" 2>/dev/null; then echo "Unit $unit.service was already loaded" >&2; exit 1; fi
printf 'start %s|%s|%s|%s\n' "$unit" "$desc" "${props[*]}" "$*" >>"$VM_SANDBOX/unit-log"
# A unit outlives the login that started it (the operator's systemd-run in a pty session that then hangs up): the
# command ignores the hangup the closing terminal sends before it has its own session, and like a unit systemd starts
# it holds none of its starter's other descriptors (here the runner's operator lock would otherwise stay held).
# One difference stays: the ignored HUP carries over the exec, so the command ignores HUP for its whole life, while a
# real unit simply never gets the terminal's HUP and keeps the default handling. The fakes stop units with TERM, so no
# test depends on it. The hangup is ignored here, before the fork (2026-12-10): ignored in the child only, a hangup that
# came between the fork and the child's trap (a loaded host) killed the command before it ran.
trap '' HUP
( for f in /proc/$BASHPID/fd/*; do n=${f##*/}; if (( n > 2 )); then eval "exec $n>&-" 2>/dev/null || true; fi; done
  exec setsid "$@" ) >"$d/$unit.out" 2>&1 </dev/null &
echo $! >"$d/$unit.pid"
'''

UNIT_CTL = r'''#!/usr/bin/env bash
d="${FAKE_UNITS_DIR:-$VM_SANDBOX/units}"; mkdir -p "$d"
q=no; args=()
for a in "$@"; do if [[ "$a" == --quiet ]]; then q=yes; else args+=("$a"); fi; done
# The unit is the last word (start --no-block <unit>, kill -s SIGKILL <unit>, reset-failed <unit>).
name="${args[${#args[@]}-1]:-}"; name="${name%.service}"
alive() { [[ -e "$d/$name.pid" ]] && kill -0 "$(cat "$d/$name.pid")" 2>/dev/null; }
printf 'ctl %s\n' "${args[*]}" >>"$VM_SANDBOX/unit-log"
case "${args[0]}" in
  is-active)
    # Like systemctl: the state word unless --quiet, success only for active. A state file holds the state; a unit
    # whose state file says deactivating stays so until a kill (systemd's stop job waiting on a hung main process).
    # A start-slow unit reads inactive, then activating, then active on the next reads after a start.
    if [[ -e "$d/$name.coming" ]]; then
      n=$(( $(cat "$d/$name.coming") + 1 )); echo "$n" >"$d/$name.coming"
      case $n in 1) echo inactive >"$d/$name.service-state" ;; 2) echo activating >"$d/$name.service-state" ;;
        *) echo active >"$d/$name.service-state"; rm -f "$d/$name.coming" ;; esac
    fi
    if [[ -e "$d/$name.service-state" ]]; then
      st=$(cat "$d/$name.service-state"); [[ $q == yes ]] || echo "$st"; [[ "$st" == active ]]; exit
    fi
    if alive; then [[ $q == yes ]] || echo active; exit 0; fi
    [[ $q == yes ]] || echo inactive; exit 3 ;;
  # kill -s SIGKILL <unit>: a deactivating unit ends failed, unless the file <unit>.kill-ignored says it does not.
  kill)
    printf 'kill %s\n' "$name" >>"$VM_SANDBOX/service-log"
    if [[ -e "$d/$name.service-state" && "$(cat "$d/$name.service-state")" == deactivating && ! -e "$d/$name.kill-ignored" ]]; then
      echo failed >"$d/$name.service-state"; fi ;;
  reset-failed)
    if [[ -e "$d/$name.service-state" && "$(cat "$d/$name.service-state")" == failed ]]; then echo inactive >"$d/$name.service-state"; fi ;;
  cat) [[ -e "$d/$name.pid" || -e "$d/$name.service-state" ]] ;;
  stop)
    if [[ -e "$d/$name.service-state" ]]; then echo inactive >"$d/$name.service-state"; exit 0; fi
    if alive; then kill -TERM -- -"$(cat "$d/$name.pid")" 2>/dev/null || kill "$(cat "$d/$name.pid")"; for _ in $(seq 1 50); do alive || break; sleep 0.1; done; fi
    rm -f "$d/$name.pid" ;;
  start|restart)
    # A file restart-fails makes a restart fail (the unit does not come up), to test what is left for the next try.
    if [[ "${args[0]}" == restart && -e "$VM_SANDBOX/restart-fails" ]]; then printf 'failed restart %s\n' "$name" >>"$VM_SANDBOX/service-log"; exit 1; fi
    # A file <unit>.start-fails makes the unit fail to come up.
    if [[ -e "$d/$name.start-fails" ]]; then echo failed >"$d/$name.service-state"; printf 'failed start %s\n' "$name" >>"$VM_SANDBOX/service-log"; exit 0; fi
    if [[ -e "$d/$name.start-slow" ]]; then echo inactive >"$d/$name.service-state"; echo 0 >"$d/$name.coming"; printf '%s %s\n' "${args[0]}" "$name" >>"$VM_SANDBOX/service-log"; exit 0; fi
    echo active >"$d/$name.service-state"; printf '%s %s\n' "${args[0]}" "$name" >>"$VM_SANDBOX/service-log" ;;
  reload) printf '%s %s\n' "${args[0]}" "$name" >>"$VM_SANDBOX/service-log" ;;
  # show -P ControlGroup <unit>: the unit's control group, from the file <unit>.cgroup (the test writes it).
  show) n="${args[${#args[@]}-1]}"; n="${n%.service}"; [[ -e "$d/$n.cgroup" ]] && cat "$d/$n.cgroup" ;;
  *) exit 9 ;;
esac
'''

PSQL = r'''#!/usr/bin/env bash
sql=""
while (( $# )); do case "$1" in -c) sql="$2"; shift 2 ;; -d) shift 2 ;; -f) sql=$(cat "$2"); sql="${sql//$'\n'/ }"; shift 2 ;; *) shift ;; esac; done
# vmdb.lock mode export: the job's script comes on stdin (psql reads a file of statements); every other call uses -c.
if [[ -z "$sql" && ! -t 0 ]]; then sql=$(cat); sql="${sql//$'\n'/ }"; fi
# vmdb.workload mode slot-fill: the file psql-refuse holds how many connections the server still refuses (every slot
# taken, the postgres account's too); each refused call counts it down and ran no statement.
if [[ -s "$VM_SANDBOX/psql-refuse" ]]; then
  n=$(cat "$VM_SANDBOX/psql-refuse")
  if (( n > 0 )); then
    echo $(( n - 1 )) >"$VM_SANDBOX/psql-refuse"
    echo 'psql: error: connection to server on socket "/var/run/postgresql/.s.PGSQL.5432" failed: FATAL:  sorry, too many clients already' >&2
    exit 2
  fi
fi
printf '%s|%s\n' "${PGAPPNAME:-}" "$sql" >>"$VM_SANDBOX/psql-log"
# vmdb.lock mode sequence-rewind, FAKE_SEQ_WRITER: the portal commits one insert just before every statement that reads
# the table's newest key, its key drawn from the generator (refused, the key still spent, while the generator is behind),
# so a check that reads the generator and the newest key in two statements sees a sound generator caught up.
if [[ -n "${FAKE_SEQ_WRITER:-}" && "$sql" == *"coalesce(max("* ]]; then
  t=$(cat "$VM_SANDBOX/seq-newest" 2>/dev/null || echo 7000000); n=$(cat "$VM_SANDBOX/seq-next" 2>/dev/null || echo $(( t + 1 )))
  if (( n > t )); then echo "$n" >"$VM_SANDBOX/seq-newest"; fi
  echo $(( n + 1 )) >"$VM_SANDBOX/seq-next"
fi
# The operator's DDL (drop-index, column-rename, table-drop) behind a transaction that holds its table (the file
# ddl-blocker): the statement waits for its lock in a server backend of its own (setsid) that outlives the client, as a
# real backend does when the operator's session ends (client_connection_check_interval 0). ddl-waiting holds 1 while it
# waits; it commits (runs the statement) once ddl-blocker is gone, unless pg_terminate_backend ended it first (the file
# ddl-terminate; the file ddl-stuck makes it outlive that). The client waits for the backend and reports what happened.
if [[ -z "${FAKE_DDL_BACKEND:-}" && -e "$VM_SANDBOX/ddl-blocker" ]]; then
  case "$sql" in
    "ALTER TABLE "*" RENAME COLUMN "*" TO "*|"ALTER TABLE "*" DROP CONSTRAINT "*|"DROP INDEX "*|"DROP TABLE "*" CASCADE")
      rm -f "$VM_SANDBOX/ddl-done" "$VM_SANDBOX/ddl-terminate"
      # The backend names itself and only then counts as waiting, so a client killed at any point leaves either both or
      # neither.
      FAKE_DDL_BACKEND=1 setsid bash -c '
        b="$VM_SANDBOX"
        echo $$ >"$b/ddl-backend.pid"; echo 1 >"$b/ddl-waiting"
        while [[ -e "$b/ddl-blocker" ]]; do
          if [[ -e "$b/ddl-terminate" && ! -e "$b/ddl-stuck" ]]; then rm -f "$b/ddl-waiting"; echo terminated >"$b/ddl-done"; exit 0; fi
          sleep 0.1
        done
        "$0" -c "$1" >/dev/null 2>&1; rm -f "$b/ddl-waiting"; echo committed >"$b/ddl-done"' "$0" "$sql" </dev/null >/dev/null 2>&1 &
      while [[ ! -e "$VM_SANDBOX/ddl-done" ]]; do sleep 0.1; done
      if [[ "$(cat "$VM_SANDBOX/ddl-done")" == terminated ]]; then echo "FATAL:  terminating connection due to administrator command" >&2; exit 2; fi
      echo "ALTER TABLE"; exit 0 ;;
  esac
fi
case "$sql" in
  # vmdb.lock mode grant-reconcile: the table privileges the application role lacks are the file grant-missing (absent =
  # 0, as installed); FAKE_GRANT_UNREADABLE for a catalog psql cannot read, FAKE_GRANT_TABLES for the schema's tables
  # (default the ten of the portal), FAKE_GRANT_NO_ROLE for a role not in the cluster. The operator's reconciliation
  # takes the left-out table's seven and the other nine tables' TRUNCATE, REFERENCES and TRIGGER (34); GRANT ALL gives
  # them all back.
  *"NOT has_table_privilege("*) if [[ -n "${FAKE_GRANT_UNREADABLE:-}" ]]; then exit 2; fi
    cat "$VM_SANDBOX/grant-missing" 2>/dev/null || echo 0 ;;
  *"string_agg(relname, ' ' ORDER BY relname) FROM pg_class"*) if [[ -n "${FAKE_GRANT_UNREADABLE:-}" ]]; then exit 2; fi
    echo "${FAKE_GRANT_TABLES:-app_user batch_run department petition petition_answer petition_archive petition_attachment petition_history petition_history_archive stats_dept_monthly}" ;;
  "SELECT count(*) FROM pg_roles WHERE rolname = "*) if [[ -n "${FAKE_GRANT_NO_ROLE:-}" ]]; then echo 0; else echo 1; fi ;;
  "REVOKE ALL ON ALL TABLES IN SCHEMA public FROM "*"; GRANT SELECT, INSERT, UPDATE, DELETE ON "*) echo 34 >"$VM_SANDBOX/grant-missing"; printf 'REVOKE\nGRANT\n' ;;
  "GRANT ALL ON ALL TABLES IN SCHEMA public TO "*) echo 0 >"$VM_SANDBOX/grant-missing"; echo GRANT ;;
  # vmdb.lock mode backfill-cancel: the names of petition_history are the file bf-names "<live>|<hold>|<shadow>"
  # (absent = 1|0|0, as installed); FAKE_BF_UNREADABLE for a catalog psql cannot read. The operator's CREATE TABLE of the
  # shadow, RENAME of the live table to the hold name and back, DROP of the shadow move the three fields; CREATE INDEX and
  # the copy answer as psql does. These come before table-drop's to_regclass line, which they would match.
  # A rename still waiting for its lock is the file bf-pending (absent = 0, the backends whose statement is the rename);
  # pg_terminate_backend of them empties it, unless FAKE_BF_PENDING_STAYS (a backend that will not go).
  "SELECT count(*) FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND state = 'active' AND query = 'ALTER TABLE petition_history RENAME TO _petition_history_old'")
    if [[ -n "${FAKE_BF_UNREADABLE:-}" ]]; then exit 2; fi
    cat "$VM_SANDBOX/bf-pending" 2>/dev/null || echo 0 ;;
  *"pg_terminate_backend(pid)"*"query = 'ALTER TABLE petition_history RENAME TO _petition_history_old'"*)
    n=$(cat "$VM_SANDBOX/bf-pending" 2>/dev/null || echo 0)
    if [[ -z "${FAKE_BF_PENDING_STAYS:-}" ]]; then echo 0 >"$VM_SANDBOX/bf-pending"; fi
    echo "$n" ;;
  *"SELECT (to_regclass('public.petition_history') IS NOT NULL)::int"*) if [[ -n "${FAKE_BF_UNREADABLE:-}" ]]; then exit 2; fi
    printf '%s|%s\n' "$(cat "$VM_SANDBOX/bf-names" 2>/dev/null || echo "1|0|0")" "$(cat "$VM_SANDBOX/bf-pending" 2>/dev/null || echo 0)" ;;
  "SELECT to_regclass('public.petition_history') IS NOT NULL"|"SELECT to_regclass('public._petition_history_old') IS NOT NULL"|"SELECT to_regclass('public._petition_history_new') IS NOT NULL")
    if [[ -n "${FAKE_BF_UNREADABLE:-}" ]]; then exit 2; fi
    IFS='|' read -r bl bh bs < <(cat "$VM_SANDBOX/bf-names" 2>/dev/null || echo "1|0|0")
    case "$sql" in *"_old')"*) v=$bh ;; *"_new')"*) v=$bs ;; *) v=$bl ;; esac
    if [[ "$v" == 1 ]]; then echo t; else echo f; fi ;;
  "CREATE TABLE _petition_history_new (LIKE petition_history INCLUDING ALL)"|"INSERT INTO _petition_history_new SELECT "*|"CREATE INDEX ON _petition_history_new "*|"ALTER TABLE petition_history RENAME TO _petition_history_old"|"ALTER TABLE _petition_history_old RENAME TO petition_history"|"DROP TABLE _petition_history_new")
    IFS='|' read -r bl bh bs < <(cat "$VM_SANDBOX/bf-names" 2>/dev/null || echo "1|0|0")
    case "$sql" in
      "CREATE TABLE "*) if [[ "$bs" == 1 ]]; then echo 'ERROR:  relation "_petition_history_new" already exists' >&2; exit 3; fi; bs=1; echo "CREATE TABLE" ;;
      "CREATE INDEX "*) echo "CREATE INDEX" ;;
      "INSERT INTO "*) echo "INSERT 0 ${FAKE_BF_COPIED:-100000}" ;;
      "ALTER TABLE petition_history RENAME"*) if [[ "$bl" != 1 ]]; then echo 'ERROR:  relation "petition_history" does not exist' >&2; exit 3; fi; bl=0; bh=1; echo "ALTER TABLE" ;;
      "ALTER TABLE _petition_history_old RENAME"*) if [[ "$bh" != 1 || "$bl" == 1 ]]; then echo 'ERROR:  cannot rename' >&2; exit 3; fi; bl=1; bh=0; echo "ALTER TABLE" ;;
      "DROP TABLE "*) if [[ "$bs" != 1 ]]; then echo 'ERROR:  table "_petition_history_new" does not exist' >&2; exit 3; fi; bs=0; echo "DROP TABLE" ;;
    esac
    printf '%s|%s|%s\n' "$bl" "$bh" "$bs" >"$VM_SANDBOX/bf-names" ;;
  # The operator's DDL in pg_stat_activity (op_ddl_where: active client backends whose statement is one of op_ddls): the
  # count is ddl-waiting (absent = 0), FAKE_DDL_ACTIVITY_UNREADABLE for a view psql cannot read; a terminate sets
  # ddl-terminate and counts in ddl-terminated.
  *"FROM pg_stat_activity WHERE backend_type = 'client backend' AND state = 'active'"*"query IN ("*)
    if [[ -n "${FAKE_DDL_ACTIVITY_UNREADABLE:-}" ]]; then exit 2; fi
    n=$(cat "$VM_SANDBOX/ddl-waiting" 2>/dev/null || echo 0)
    if [[ "$sql" == *pg_terminate_backend* ]]; then
      echo $(( $(cat "$VM_SANDBOX/ddl-terminated" 2>/dev/null || echo 0) + 1 )) >"$VM_SANDBOX/ddl-terminated"
      if (( n > 0 )); then touch "$VM_SANDBOX/ddl-terminate"; fi
    fi
    echo "$n" ;;
  # vmdb.lock mode table-drop: the table is there while the file tbl-present says t (absent = t); the foreign keys that
  # point at it are validated while tbl-valid says 3 (absent = 3, the three keys of department), gone at 0.
  # FAKE_TBL_UNREADABLE for a catalog psql cannot read. psql -f of the copy (pg_dump's CREATE TABLE) brings both back and
  # fails while the table is there; VALIDATE CONSTRAINT brings the keys back; FAKE_DEPT_ROWS rows (default 300).
  *"SELECT to_regclass('public."*"IS NOT NULL"*) if [[ -n "${FAKE_TBL_UNREADABLE:-}" ]]; then exit 2; fi
    cat "$VM_SANDBOX/tbl-present" 2>/dev/null || echo t ;;
  *"pg_get_constraintdef(c.oid) FROM pg_constraint c WHERE c.contype = 'f'"*)
    if [[ "$(cat "$VM_SANDBOX/tbl-present" 2>/dev/null || echo t)" == t && "$(cat "$VM_SANDBOX/tbl-valid" 2>/dev/null || echo 3)" == 3 ]]; then
      printf '%s\n' "app_user|app_user_dept_id_fkey|FOREIGN KEY (dept_id) REFERENCES department(dept_id)" \
        "petition|petition_dept_id_fkey|FOREIGN KEY (dept_id) REFERENCES department(dept_id)" \
        "stats_dept_monthly|stats_dept_monthly_dept_id_fkey|FOREIGN KEY (dept_id) REFERENCES department(dept_id)"
    fi ;;
  *"SELECT convalidated FROM pg_constraint WHERE conname"*) if [[ -n "${FAKE_TBL_UNREADABLE:-}" ]]; then exit 2; fi
    if [[ "$(cat "$VM_SANDBOX/tbl-valid" 2>/dev/null || echo 3)" == 3 ]]; then echo t; fi ;;
  "SELECT count(*) FROM department") echo "${FAKE_DEPT_ROWS:-300}" ;;
  "DROP TABLE "*" CASCADE") echo f >"$VM_SANDBOX/tbl-present"; echo 0 >"$VM_SANDBOX/tbl-valid"; echo "DROP TABLE" ;;
  *"CREATE TABLE public.department "*)
    if [[ "$(cat "$VM_SANDBOX/tbl-present" 2>/dev/null || echo t)" == t ]]; then echo 'ERROR:  relation "department" already exists' >&2; exit 3; fi
    echo t >"$VM_SANDBOX/tbl-present"; echo 3 >"$VM_SANDBOX/tbl-valid" ;;
  "ALTER TABLE "*" ADD CONSTRAINT "*" FOREIGN KEY "*" NOT VALID") echo "ALTER TABLE" ;;
  "ALTER TABLE "*" VALIDATE CONSTRAINT "*) echo 3 >"$VM_SANDBOX/tbl-valid"; echo "ALTER TABLE" ;;
  # vmdb.lock mode migration-queue: the export's snapshot copy holds a session and the table's read lock (backends 1)
  # for FAKE_EXPORT_SECONDS. The operator's ALTER ... ADD COLUMN waits (mig-waiting) while that read lock is held and
  # ends with an error once cancelled (the cancel ends the waiting at once: mig-waiting goes, mig-cancel tells the client),
  # or adds the column (mig-column) once the export is gone. A client killed without a cancel leaves mig-waiting, as a
  # server backend keeps waiting on its lock after its client is gone.
  *"REPEATABLE READ READ ONLY"*"COPY "*"TO STDOUT"*) echo 1 >"$VM_SANDBOX/backends"; printf '1\tCP00000001\n'
    sleep "${FAKE_EXPORT_SECONDS:-60}"; echo 0 >"$VM_SANDBOX/backends" ;;
  *"FROM pg_locks l JOIN pg_stat_activity a"*) cat "$VM_SANDBOX/backends" 2>/dev/null || echo 0 ;;
  *"FILTER (WHERE query = 'ALTER TABLE "*) if [[ -n "${FAKE_ACTIVITY_UNREADABLE:-}" ]]; then exit 2; fi
    if [[ -e "$VM_SANDBOX/mig-waiting" ]]; then echo 1; else echo 0; fi ;;
  *"pg_cancel_backend(pid)"*"WHERE query = 'ALTER TABLE "*)
    if [[ -e "$VM_SANDBOX/mig-waiting" ]]; then rm -f "$VM_SANDBOX/mig-waiting"; touch "$VM_SANDBOX/mig-cancel"; echo 1; else echo 0; fi ;;
  *"pg_catalog.pg_attribute a WHERE a.attrelid"*) cat "$VM_SANDBOX/mig-column" 2>/dev/null || echo 0 ;;
  "ALTER TABLE "*" ADD COLUMN "*) rm -f "$VM_SANDBOX/mig-cancel"; touch "$VM_SANDBOX/mig-waiting"
    while [[ "$(cat "$VM_SANDBOX/backends" 2>/dev/null || echo 0)" == 1 && ! -e "$VM_SANDBOX/mig-cancel" ]]; do sleep 0.1; done
    rm -f "$VM_SANDBOX/mig-waiting"
    if [[ -e "$VM_SANDBOX/mig-cancel" ]]; then rm -f "$VM_SANDBOX/mig-cancel"; echo "ERROR:  canceling statement due to user request" >&2; exit 1; fi
    echo 1 >"$VM_SANDBOX/mig-column"; echo "ALTER TABLE" ;;
  *"ALTER TABLE "*" DROP COLUMN "*) echo 0 >"$VM_SANDBOX/mig-column"; echo "ALTER TABLE" ;;
  *"coalesce(sum(seq_scan + idx_scan), 0)"*) n=$(cat "$VM_SANDBOX/scans" 2>/dev/null || echo 0); n=$(( n + ${FAKE_SCAN_STEP:-0} )); echo "$n" >"$VM_SANDBOX/scans"; echo "$n" ;;
  # vmdb.lock mode export: the copy holds a session (backends 1) and writes rows for FAKE_EXPORT_SECONDS; a table
  # count per name (FAKE_TABLE_COUNT, 1 = there) and a row counter of the probe table that grows by FAKE_WRITE_STEP.
  *"LOCK TABLE"*"COPY "*"TO STDOUT"*) echo 1 >"$VM_SANDBOX/backends"; printf '1\tCP00000001\n'
    sleep "${FAKE_EXPORT_SECONDS:-60}"; echo 0 >"$VM_SANDBOX/backends" ;;
  # vmdb.lock mode export-pin: the same copy, its first statement pins a row set (FOR SHARE); the row set holds
  # FAKE_PIN_ROWS rows (default 3000). The reads through the traffic index are the idx_scan counter below.
  *"FOR SHARE) TO STDOUT"*) echo 1 >"$VM_SANDBOX/backends"; printf '1\tCP00000001\n'
    sleep "${FAKE_EXPORT_SECONDS:-60}"; echo 0 >"$VM_SANDBOX/backends" ;;
  "SELECT count(*) FROM petition WHERE status IN ('RECEIVED', 'IN_PROGRESS')") echo "${FAKE_PIN_ROWS:-3000}" ;;
  *"FROM pg_class WHERE relname"*"relkind"*) echo "${FAKE_TABLE_COUNT:-1}" ;;
  # vmdb.lock mode login-disable: the application role's login attribute is the file role-login (absent = t),
  # FAKE_NO_ROLE for a role not in the cluster, FAKE_ROLE_UNREADABLE for a catalog psql cannot read; the role holds
  # FAKE_ROLE_SESSIONS sessions (default 5) until the operator's terminate ends them (role-terminated counts the calls).
  *"SELECT rolcanlogin FROM pg_roles"*) if [[ -n "${FAKE_ROLE_UNREADABLE:-}" ]]; then exit 2; fi
    if [[ -n "${FAKE_NO_ROLE:-}" ]]; then echo ""; else cat "$VM_SANDBOX/role-login" 2>/dev/null || echo t; fi ;;
  *"ALTER ROLE "*" NOLOGIN") echo f >"$VM_SANDBOX/role-login"; echo "ALTER ROLE" ;;
  *"ALTER ROLE "*" LOGIN") echo t >"$VM_SANDBOX/role-login"; echo "ALTER ROLE" ;;
  *"FROM pg_stat_activity WHERE usename = "*"backend_type"*) echo "${FAKE_ROLE_SESSIONS:-5}" ;;
  *"pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = "*)
    n=$(cat "$VM_SANDBOX/role-terminated" 2>/dev/null || echo 0); echo $(( n + 1 )) >"$VM_SANDBOX/role-terminated"; printf 't\nt\n' ;;
  # vmdb.lock mode column-rename: the table's columns are the file col-state ("<old there>|<new there>", absent = 1|0),
  # FAKE_COLS_UNREADABLE for a catalog psql cannot read; FAKE_LONG_XACTS sessions hold a long transaction (default 0).
  *"FROM pg_attribute WHERE attrelid"*) if [[ -n "${FAKE_COLS_UNREADABLE:-}" ]]; then exit 2; fi
    cat "$VM_SANDBOX/col-state" 2>/dev/null || echo "1|0" ;;
  *"RENAME COLUMN category TO "*) echo "0|1" >"$VM_SANDBOX/col-state"; echo "ALTER TABLE" ;;
  *"RENAME COLUMN "*" TO category") echo "1|0" >"$VM_SANDBOX/col-state"; echo "ALTER TABLE" ;;
  # FAKE_AUTOVACUUM_XACTS autovacuum workers with an old transaction: only a query that does not keep to client
  # backends counts them. FAKE_WRAPAROUND_XACTS anti-wraparound ones: counted by such a query and by one that names them.
  # FAKE_LOCK_HOLDERS younger transactions that have held a lock on the statement's tables (the query with pg_locks).
  # FAKE_XACTS_UNREADABLE: psql cannot read these counts.
  *"xact_start < now()"*)
    if [[ -n "${FAKE_XACTS_UNREADABLE:-}" ]]; then exit 2; fi
    if [[ "$sql" == *"l.relation IN ("* ]]; then echo "${FAKE_LOCK_HOLDERS:-0}"; exit 0; fi
    n="${FAKE_LONG_XACTS:-0}"
    if [[ "$sql" != *"backend_type = 'client backend'"* ]]; then n=$(( n + ${FAKE_AUTOVACUUM_XACTS:-0} + ${FAKE_WRAPAROUND_XACTS:-0} ));
    elif [[ "$sql" == *"to prevent wraparound"* ]]; then n=$(( n + ${FAKE_WRAPAROUND_XACTS:-0} )); fi
    echo "$n" ;;
  # vmdb.lock mode read-only-default: the setting in force is the file ro-live (absent = off), its lines in
  # postgresql.auto.conf the file ro-file (absent = 0); ALTER SYSTEM writes the file, pg_reload_conf() makes it the
  # setting in force. FAKE_SETTING_UNREADABLE for settings psql cannot read, FAKE_SETTING_OVERRIDES database or role
  # settings naming it (default 0).
  *"FROM pg_file_settings WHERE name"*) if [[ -n "${FAKE_SETTING_UNREADABLE:-}" ]]; then exit 2; fi
    printf '%s|%s\n' "$(cat "$VM_SANDBOX/ro-live" 2>/dev/null || echo off)" "$(cat "$VM_SANDBOX/ro-file" 2>/dev/null || echo 0)" ;;
  *"FROM pg_db_role_setting"*) echo "${FAKE_SETTING_OVERRIDES:-0}" ;;
  "ALTER SYSTEM SET "*" = on") echo 1 >"$VM_SANDBOX/ro-file"; echo "ALTER SYSTEM" ;;
  "ALTER SYSTEM RESET "*) echo 0 >"$VM_SANDBOX/ro-file"; echo "ALTER SYSTEM" ;;
  "SELECT pg_reload_conf()") if [[ "$(cat "$VM_SANDBOX/ro-file" 2>/dev/null || echo 0)" == 0 ]]; then echo off; else echo on; fi >"$VM_SANDBOX/ro-live"; echo t ;;
  # vmdb.lock mode sequence-rewind: one identity sequence whose next key is the file seq-next (absent = newest + 1), the
  # table's newest key seq-newest (absent = 7000000), FAKE_SEQ_TAKEN keys taken below it, FAKE_NO_SEQ for no sequence.
  # setval with greatest() (the undo) moves it to the largest of its three values; the operator's literal setval moves it there.
  # The petition table's own key (F88-P) answers with its own sequence name; everything else is the history table (F88-R).
  *"pg_get_serial_sequence('petition', 'petition_id')"*) if [[ -n "${FAKE_NO_SEQ:-}" ]]; then echo ""; else echo public.petition_petition_id_seq; fi ;;
  *pg_get_serial_sequence*) if [[ -n "${FAKE_NO_SEQ:-}" ]]; then echo ""; else echo public.petition_history_history_id_seq; fi ;;
  # setval(seq, greatest(<saved>, <newest>, <current>), true) [WHERE behind]: the largest of the three, as PostgreSQL would.
  *"setval("*"greatest("*) t=$(cat "$VM_SANDBOX/seq-newest" 2>/dev/null || echo 7000000)
    c=$(( $(cat "$VM_SANDBOX/seq-next" 2>/dev/null || echo $(( t + 1 ))) - 1 ))
    v=$(printf '%s' "$sql" | sed -E 's/.*greatest\(([0-9]+),.*/\1/')
    (( t > v )) && v=$t; (( c > v )) && v=$c
    # ... WHERE <next key> <= <newest key>: nothing happens (no row) once the generator is ahead.
    if [[ "$sql" == *"WHERE (SELECT CASE WHEN is_called THEN last_value + 1"* ]] && (( c + 1 > t )); then exit 0; fi
    echo $(( v + 1 )) >"$VM_SANDBOX/seq-next"; echo "$v" ;;
  *"pg_catalog.setval("*) v=$(printf '%s' "$sql" | sed -E 's/.*, ([0-9]+), true.*/\1/'); echo $(( v + 1 )) >"$VM_SANDBOX/seq-next"; echo "$v" ;;
  # The generator ahead of the newest key, compared in one statement: t or f.
  *"END FROM "*") > (SELECT coalesce(max("*) t=$(cat "$VM_SANDBOX/seq-newest" 2>/dev/null || echo 7000000)
    n=$(cat "$VM_SANDBOX/seq-next" 2>/dev/null || echo $(( t + 1 ))); if (( n > t )); then echo t; else echo f; fi ;;
  *"last_value + 1"*) t=$(cat "$VM_SANDBOX/seq-newest" 2>/dev/null || echo 7000000); cat "$VM_SANDBOX/seq-next" 2>/dev/null || echo $(( t + 1 )) ;;
  *"last_value - 1 END FROM"*) t=$(cat "$VM_SANDBOX/seq-newest" 2>/dev/null || echo 7000000); n=$(cat "$VM_SANDBOX/seq-next" 2>/dev/null || echo $(( t + 1 ))); echo $(( n - 1 )) ;;
  *"max(history_id), 0) FROM petition_history"*) cat "$VM_SANDBOX/seq-newest" 2>/dev/null || echo 7000000 ;;
  *"count(*) FROM petition_history WHERE history_id >"*) echo "${FAKE_SEQ_TAKEN:-100000}" ;;
  *"max(petition_id), 0) FROM petition"*) cat "$VM_SANDBOX/seq-newest" 2>/dev/null || echo 7000000 ;;
  *"count(*) FROM petition WHERE petition_id >"*) echo "${FAKE_SEQ_TAKEN:-100000}" ;;
  *n_tup_ins*) n=$(cat "$VM_SANDBOX/tup-ins" 2>/dev/null || echo 0); n=$(( n + ${FAKE_WRITE_STEP:-0} )); echo "$n" >"$VM_SANDBOX/tup-ins"; echo "$n" ;;
  "SELECT 1") echo 1 ;;
  *"count(*) FROM pg_stat_activity"*) cat "$VM_SANDBOX/backends" 2>/dev/null || echo 0 ;;
  *pg_terminate_backend*) echo 0 >"$VM_SANDBOX/backends"; echo 0 ;;
  *pg_sleep*) echo 1 >"$VM_SANDBOX/backends"; sleep 60 ;;
  # vmdb.workload mode slot-fill: a worker's statement followed by \watch keeps its connection until it is ended;
  # max_connections is FAKE_MAX_CONNECTIONS (absent = 200, as installed).
  *'\watch 1'*) echo 1 >"$VM_SANDBOX/backends"; sleep 60 ;;
  *"current_setting('max_connections')"*) echo "${FAKE_MAX_CONNECTIONS:-200}" ;;
  # vmdb.lock mode drop-index: one index whose presence is the file index-present (absent = present), its owning
  # constraint, its first column, a read counter that grows by FAKE_IDX_STEP per read, and a short full scan.
  *indisvalid*) cat "$VM_SANDBOX/index-present" 2>/dev/null || echo 1 ;;
  # FAKE_INDEX_PLAIN: an index no constraint owns (its definition is CREATE UNIQUE INDEX, the drop DROP INDEX).
  *pg_get_indexdef*) if [[ -n "${FAKE_INDEX_PLAIN:-}" ]]; then echo "CREATE UNIQUE INDEX petition_receipt_no_key ON public.petition USING btree (receipt_no)"
    else echo "ALTER TABLE petition ADD CONSTRAINT petition_receipt_no_key UNIQUE (receipt_no)"; fi ;;
  *"FROM pg_constraint WHERE conname"*) if [[ -n "${FAKE_INDEX_PLAIN:-}" ]]; then echo 0; else echo 1; fi ;;
  *a.attname*) echo receipt_no ;;
  *idx_scan*) n=$(cat "$VM_SANDBOX/idx-scans" 2>/dev/null || echo 0); n=$(( n + ${FAKE_IDX_STEP:-0} )); echo "$n" >"$VM_SANDBOX/idx-scans"; echo "$n" ;;
  *enable_indexscan*) sleep "${FAKE_SCAN_SECONDS:-0.05}"; echo 0 ;;
  *"DROP CONSTRAINT"*|*"DROP INDEX"*) echo 0 >"$VM_SANDBOX/index-present"; echo "ALTER TABLE" ;;
  *"ADD CONSTRAINT"*|*"CREATE UNIQUE INDEX"*|*"CREATE INDEX"*) echo 1 >"$VM_SANDBOX/index-present"; echo "ALTER TABLE" ;;
  *) sleep 0.2 ;;
esac
'''

# pg_dump -t public.department: the shape of the plain format (settings, table, owner, COPY rows, \., key); FAKE_DUMP_ROWS
# data rows (default FAKE_DEPT_ROWS, 300); FAKE_DUMP_FAILS makes it fail.
PG_DUMP = r'''#!/usr/bin/env bash
printf '%s\n' "$*" >>"$VM_SANDBOX/pg-dump-log"
if [[ -n "${FAKE_DUMP_FAILS:-}" ]]; then echo "pg_dump: error: connection failed" >&2; exit 1; fi
printf '%s\n' "SET statement_timeout = 0;" "SELECT pg_catalog.set_config('search_path', '', false);" \
  "CREATE TABLE public.department (" "    dept_id integer NOT NULL," "    name character varying(80) NOT NULL," \
  "    parent_id integer" ");" "ALTER TABLE public.department OWNER TO petition_app;" \
  "COPY public.department (dept_id, name, parent_id) FROM stdin;"
n="${FAKE_DUMP_ROWS:-${FAKE_DEPT_ROWS:-300}}"
for i in $(seq 1 "$n"); do printf '%s\t%s\t\\N\n' "$i" "dept $i"; done
printf '%s\n' '\.' "ALTER TABLE ONLY public.department" "    ADD CONSTRAINT department_pkey PRIMARY KEY (dept_id);"
'''

CONNTRACK = r'''#!/usr/bin/env bash
f="$VM_SANDBOX/conntrack"; touch "$f"
case "$1" in
  -I) echo entry >>"$f" ;;
  -L) cat "$f" ;;
  -D) : >"$f" ;;
esac
'''

SYSCTL = r'''#!/usr/bin/env bash
d="$VM_SANDBOX/sysctl"; mkdir -p "$d"
case "$1" in
  -n) cat "$d/$2" 2>/dev/null || echo 65536 ;;
  -w|-q)
    [[ "$1" == -q ]] && shift
    shift; kv="$1"; printf '%s\n' "${kv#*=}" >"$d/${kv%%=*}"; echo "$kv" ;;
esac
'''


# The operator's end of an ssh -tt login: argv[1] is the remote command, run as sshd runs it (`bash -c`, standing in
# for the login shell) on a new pty; what arrives on stdin is typed into the pty while the session runs. Output comes
# back with the pty's line ends; the exit code is the session's, 124 when it does not end within FAKE_PTY_LIMIT.
PTY_REMOTE = r'''#!/usr/bin/env python3
import os, pty, select, shlex, signal, sys, time
remote = sys.argv[1]
box = os.environ["VM_SANDBOX"]
try:
    words = shlex.split(remote)
except ValueError:
    words = []
typed = words[2] + "\n" if words[:2] == ["bash", "-c"] and len(words) == 3 else ""
pending = sys.stdin.buffer.read()
with open(os.path.join(box, "operator-typed"), "a") as log:
    log.write(typed + pending.decode(errors="replace"))
pid, fd = pty.fork()
if pid == 0:
    os.execvp("bash", ["bash", "-c", remote])
deadline = time.monotonic() + float(os.environ.get("FAKE_PTY_LIMIT", "20"))
out = bytearray()
status = None
while True:
    if time.monotonic() > deadline:
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        sys.stdout.buffer.write(bytes(out).replace(b"\r\n", b"\n"))
        print("pty session did not end", file=sys.stderr)
        sys.exit(124)
    want_w = [fd] if pending else []
    r, w, _ = select.select([fd], want_w, [], 0.1)
    if w:
        n = os.write(fd, pending[:256])
        pending = pending[n:]
    if r:
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            chunk = b""
        if not chunk:
            break
        out += chunk
done, status = os.waitpid(pid, 0)
sys.stdout.buffer.write(bytes(out).replace(b"\r\n", b"\n"))
sys.exit(os.waitstatus_to_exitcode(status) if os.waitstatus_to_exitcode(status) >= 0 else 128 - os.waitstatus_to_exitcode(status))
'''


def install(root: Path) -> dict[str, str]:
    """The fakes under ``root``; returns the environment a node program or runner script reads."""
    env = node_guard_fakes.install(root)
    bindir = root / "vm-bin"
    bindir.mkdir(parents=True, exist_ok=True)
    for name, body in (("ssh", SSH), ("setpriv", SETPRIV), ("sudo", SUDO), ("unit-run", UNIT_RUN),
                       ("unit-ctl", UNIT_CTL), ("psql", PSQL), ("conntrack", CONNTRACK), ("sysctl", SYSCTL),
                       ("pty-remote", PTY_REMOTE), ("curl", CURL), ("pg_dump", PG_DUMP)):
        path = bindir / name
        path.write_text(body)
        path.chmod(0o755)
    home = root / "home"
    home.mkdir(exist_ok=True)
    # The operator's own tools: systemctl answers from the same fake units and services.
    op_bin = root / "op-bin"
    op_bin.mkdir(exist_ok=True)
    (op_bin / "systemctl").symlink_to(bindir / "unit-ctl")
    # vmdb.lock migration-queue: the operator starts the migration as a named transient unit.
    (op_bin / "systemd-run").symlink_to(bindir / "unit-run")
    env.update({
        "VM_SANDBOX": str(root),
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "OPS_SETPRIV": str(bindir / "setpriv"),
        "OPS_SUDO": str(bindir / "sudo"),
        "OPS_HOME": str(home),
        "PG_SETPRIV": str(bindir / "setpriv"),
        "UNIT_SYSTEMD_RUN": str(bindir / "unit-run"),
        "UNIT_SYSTEMCTL": str(bindir / "unit-ctl"),
        "LINK_MODULE_DIR": "/sys/module",
        "CIVIL_PETITION_SSH_CONTROL_DIR": str(root / "ctl"),
    })
    return env


def master(root: Path, host: str, up: bool = True) -> None:
    path = root / f"master-{host}"
    if up:
        path.touch()
    elif path.exists():
        path.unlink()


def node_call(program: bytes, args: list[str], env: dict[str, str], *, expire_after: int = 1800,
              guard_hold: int = 960, timeout: int = 120) -> subprocess.CompletedProcess:
    """Runs a node program the way node_call sends it: `set --` line, guard values, program on stdin."""
    stdin = ("set -- " + " ".join(shlex.quote(a) for a in args) + "\n"
             + f"expire_after={expire_after} guard_hold={guard_hold}\n").encode() + program
    return subprocess.run(["bash", "-s"], input=stdin, env=env, capture_output=True, timeout=timeout)


class NetnsShell:
    """One long-lived `unshare -rn` shell; every call runs inside the same network namespace."""

    def __init__(self, root: Path, env: dict[str, str], setup: str) -> None:
        self.root = root
        self.env = env
        self.n = 0
        script = root / "netns-shell.sh"
        script.write_text(setup + "\nwhile IFS= read -r cmd; do bash \"$cmd\"; echo \"$?\" >\"$cmd.rc.part\"; mv \"$cmd.rc.part\" \"$cmd.rc\"; done\n")
        self.proc = subprocess.Popen(["unshare", "-rn", "bash", str(script)], stdin=subprocess.PIPE, env=env,
                                     text=True)

    def run(self, body: str, timeout: int = 120) -> tuple[int, str, str]:
        self.n += 1
        cmd = self.root / f"cmd{self.n}.sh"
        out, err = Path(f"{cmd}.out"), Path(f"{cmd}.err")
        cmd.write_text(f"exec >{shlex.quote(str(out))} 2>{shlex.quote(str(err))}\n" + body)
        rc = Path(f"{cmd}.rc")
        assert self.proc.stdin
        self.proc.stdin.write(f"{cmd}\n")
        self.proc.stdin.flush()
        import time
        deadline = time.time() + timeout
        while not rc.exists():
            if time.time() > deadline:
                raise TimeoutError(body[:200])
            time.sleep(0.02)
        # The shell writes the code to a side file and renames it, so rc never exists half written (rv-t4o2).
        return int(rc.read_text().strip()), out.read_text(), err.read_text()

    def node(self, program: bytes, args: list[str], expire_after: int = 1800, guard_hold: int = 960) -> tuple[int, str, str]:
        prog = self.root / f"prog{self.n + 1}.sh"
        prog.write_bytes(program)
        line = "set -- " + " ".join(shlex.quote(a) for a in args)
        return self.run(f"{{ printf '%s\\n' {shlex.quote(line)}; echo 'expire_after={expire_after} guard_hold={guard_hold}'; "
                        f"cat {shlex.quote(str(prog))}; }} | bash -s\n")

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        self.proc.wait(timeout=30)


def logged(root: Path, name: str) -> list[str]:
    path = root / name
    return path.read_text().splitlines() if path.exists() else []


def _alive(pid: int) -> bool:
    """The process is there and not a zombie (a zombie writes nothing)."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (FileNotFoundError, ProcessLookupError, IndexError):
        return False


def _group_alive(pgid: int) -> bool:
    """A process of the group that is not a zombie is left (a zombie writes nothing)."""
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            fields = stat.read_text().rsplit(")", 1)[1].split()
        except (FileNotFoundError, ProcessLookupError, IndexError):
            continue
        if fields[2] == str(pgid) and fields[0] != "Z":
            return True
    return False


def reboot_units(root: Path, wait: float = 30) -> None:
    """A reboot as far as the fake units go: every unit's process group is killed and its pid file removed. Returns once
    no process of those groups is left: SIGKILL is only queued when killpg returns, and a fake client still in its
    `echo 1 >"$VM_SANDBOX/backends"` (the open that truncates the file, or the write) would change the fake server's
    state after the test set it to what a rebooted server holds (2026-12-22, F86-H's 200 clients: about 3 in 10 runs).
    A unit not yet in a group of its own (killed before its setsid) is killed by its pid and waited for the same way."""
    groups: list[int] = []
    pids: list[int] = []
    for pidfile in (root / "units").glob("*.pid"):
        try:
            pid = int(pidfile.read_text())
        except ValueError:
            pid = 0
        if pid > 0:
            try:
                os.killpg(pid, signal.SIGKILL)
                groups.append(pid)
            except ProcessLookupError:
                try:
                    os.kill(pid, signal.SIGKILL)
                    pids.append(pid)
                except ProcessLookupError:
                    pass
        pidfile.unlink()
    deadline = time.monotonic() + wait
    while any(_group_alive(g) for g in groups) or any(_alive(p) for p in pids):
        if time.monotonic() > deadline:
            raise AssertionError(f"the units' processes (groups {groups}, pids {pids}) did not end after SIGKILL")
        time.sleep(0.05)


def plan(profile_id: str, scenario_id: str, params: dict) -> dict:
    """The shape build_invocation reads (the U8 list test builds the same)."""
    return {"scenario": {"id": scenario_id}, "controller": {"runtime": {"max_injection_duration": "10m"}},
            "profile_instances": [{"profile_id": profile_id, "parameters": params, "location": {
                "transport": "ssh", "host": params["host"], "node": params["node"], "resolved": True}}]}


def runner_call(module, profile_id: str, params: dict, action: str, env: dict[str, str], timeout: int = 120,
                shell: NetnsShell | None = None) -> tuple[int, str, str]:
    """build_invocation then the runner script, exactly as executor_common.execute would run it."""
    import unittest.mock
    with unittest.mock.patch.dict(module.CONTRACTS, {"T4-CASE": params}):
        argv, stdin = module.build_invocation(plan(profile_id, "T4-CASE", params), action)
    if shell is None:
        done = subprocess.run(argv, input=stdin, env=env, capture_output=True, timeout=timeout)
        return done.returncode, done.stdout.decode(), done.stderr.decode()
    script = shell.root / f"runner{shell.n + 1}.sh"
    script.write_bytes(stdin)
    return shell.run(" ".join(shlex.quote(a) for a in [argv[0], str(script), *argv[3:]]) + "\n", timeout=timeout)


def run_rsyslogd(rules: str, lines: list[tuple[str, str, str]], workdir: Path) -> tuple[str, str]:
    """A real rsyslogd (-n, user, own socket) with ``rules`` (a first rule that writes diverted lines to
    {diverted} and stops) in front of a catch-all file. ``lines`` are (facility.priority, tag, message), sent with
    logger. Returns (forwarded text, diverted text)."""
    import tempfile
    import time
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="rs") as short:
        sock = Path(short)
        conf_d = workdir / "rsyslog.d"
        conf_d.mkdir(parents=True, exist_ok=True)
        (conf_d / "00-first.conf").write_text(rules.replace("{diverted}", str(sock / "diverted.log")))
        (workdir / "work").mkdir(exist_ok=True)
        conf = workdir / "rsyslog.conf"
        conf.write_text(f'global(workDirectory="{workdir / "work"}")\nmodule(load="imuxsock" SysSock.Use="off")\n'
                        f'input(type="imuxsock" Socket="{sock / "l.sock"}")\ninclude(file="{conf_d}/*.conf")\n'
                        f'*.* action(type="omfile" file="{sock / "forward.log"}")\n')
        check = subprocess.run(["rsyslogd", "-N1", "-f", str(conf)], capture_output=True, text=True, timeout=30)
        if check.returncode != 0:
            raise AssertionError(check.stderr)
        proc = subprocess.Popen(["rsyslogd", "-n", "-f", str(conf), "-i", str(sock / "pid")],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(50):
                if (sock / "l.sock").exists():
                    break
                time.sleep(0.1)
            for prio, tag, message in lines:
                subprocess.run(["logger", "-u", str(sock / "l.sock"), "-p", prio, "-t", tag, message], check=True, timeout=10)
            expected = len(lines)
            for _ in range(60):
                got = sum((sock / f).read_text().count("\n") for f in ("forward.log", "diverted.log") if (sock / f).exists())
                if got >= expected:
                    break
                time.sleep(0.1)
        finally:
            proc.terminate()
            proc.wait(timeout=10)
        read = lambda name: (sock / name).read_text() if (sock / name).exists() else ""
        return read("forward.log"), read("diverted.log")


def dump(obj) -> str:
    return json.dumps(obj, sort_keys=True)
