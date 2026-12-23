#!/usr/bin/env python3
"""vm.service: an operator stops or restarts a service, edits its configuration, or swaps the WAR
(docs/spec-testbed-vm-3tier.md §6-1; also the U7 decoy deployment's path).

Every change goes the operator's way (design §6-1 "변경 원인 주입 위치", §6-2 운영자 경로, Q35): the operator
logs in with ssh from the operator terminal address (key, pty, a session that opens and closes) and types
`sudo systemctl stop|start|restart <unit>`, `sudo cp -p <file> <file>.bak`, `sudo awk ... > <edited copy>`,
`sudo cp <edited copy> <file>`, `sudo cp <release> <webapps>/petition.war` and `sudo systemctl restart tomcat10`. The login, those sudo lines (TTY=pts/N),
the unit's journal lines and the application's own log lines are the change's trace and reach 119; the executor's
own lines do not (§6-2). The executor only checks and arms before, and takes back what is left after.
No unnamed systemd-run is used (its run-r line is diverted by the first rsyslog rule, which must not
swallow a cause trace of the same form).

- stop: the unit stops; cleanup starts it again.
- restart: the unit restarts once. Nothing stays changed, so nothing is armed.
- config: one exact line of one allow-listed file becomes another line; the file is backed up next to
  itself as <file>.bak, the unit restarts. Cleanup copies the backup back and restarts.
- war: the deployed WAR is backed up to /var/lib/petition-deploy/petition.war.bak and replaced by a
  release file already on the VM whose sha256 the contract fixes, named releases/petition-<sha256 first 12>.war
  (release_path, the one naming rule for injections and the U7 decoy), then tomcat10 restarts: the VMs run Tomcat
  with autoDeploy off (templates/was/server.xml), so a swapped WAR does nothing until a restart, and an operator of
  such a server restarts after placing it (command session 11-21, rv-t4u2 N1). Cleanup copies the backup back and
  restarts.

Self-recovery (U8): stop, config and war arm the guard before the change; its undo (root) starts the
unit, copies the backup back or the previous WAR back, exactly when the backup is still there.

The executor is the means only; a scenario without an exact contract below is refused.

F80-H (GitLab.com 2024-09-03 rebuilt on db01): during routine work an operator logs in to the database VM to stop a job
unit there (the rebuild assumes the table statistics snapshot pg-table-stats) and names the database unit instead:
`sudo systemctl stop postgresql@16-main`, the database the portal runs on (GitLab's operator meant another cluster and
named the production one). PostgreSQL shuts down fast (open connections end with 'terminating connection due to
administrator command'), nothing listens on 5432 any more and both WAS answer 503 or 500 within milliseconds. Cleanup
is the operator starting the unit again; root starts it when the operator session could not.
"""
from __future__ import annotations

import re
from typing import Any

from executor_common import ExecutorError, cli, profile_instance
import vm_executor_common as vm

PROFILE_ID = "vm.service"
CONTRACTS: dict[str, dict[str, Any]] = {
    "F80-H": {"host": "192.168.127.41", "node": "db01", "unit": "postgresql@16-main", "action": "stop",
              "file": "-", "match": "-", "replace": "-", "release": "-", "release_sha256": "-"},
}
KEYS = {"host", "node", "unit", "action", "file", "match", "replace", "release", "release_sha256"}
UNITS = {"web": {"apache2": ("/etc/apache2/",)},
         "was": {"tomcat10": ("/etc/tomcat10/", "/etc/default/tomcat10", "/var/lib/tomcat10/conf/")},
         "db": {"postgresql@16-main": ("/etc/postgresql/16/main/",)}}
WAR = "/var/lib/tomcat10/webapps/petition.war"
RELEASES = "/var/lib/petition-deploy/releases/"
LINE = re.compile(r"^[^\n\r'\\\\]{1,200}$")
# Text a changed line may not carry: the tunnel, the testbed's management network, the report port, the product.
PROTECTED_WORDS = ("10.250.0.", "18090", "lucida")


def protected_text(tb: vm.Testbed) -> tuple[str, ...]:
    return (PROTECTED_WORDS[0], tb.mgmt_prefix, *PROTECTED_WORDS[1:])


def release_path(release_sha256: str) -> str:
    """The one naming rule for a release on the VM, injections and decoys alike (rv-t4u2 N6 (가)): the content's
    sha256, first 12 characters. The was step leaves the deployed WAR under this name too (steps/was.sh)."""
    return f"{RELEASES}petition-{release_sha256[:12]}.war"


def check_parameters(p: dict[str, Any]) -> list[str]:
    vm.exact_keys(p, KEYS, PROFILE_ID)
    node = vm.vm_named(p, ("web", "was", "db"))
    tb = vm.testbed_of(p)
    role = tb.vms[node]["role"]
    unit = p["unit"]
    if unit not in UNITS[role]:
        raise ExecutorError(f"unit must be one of {sorted(UNITS[role])} on a {role} VM")
    action = p["action"]
    blank = {"file": "-", "match": "-", "replace": "-", "release": "-", "release_sha256": "-"}
    if action in ("stop", "restart"):
        if any(p[k] != v for k, v in blank.items()):
            raise ExecutorError(f"{action} takes the unit only")
    elif action == "config":
        f = p["file"]
        if not isinstance(f, str) or ".." in f or not any(f == pre or (pre.endswith("/") and f.startswith(pre)) for pre in UNITS[role][unit]):
            raise ExecutorError("file is not an allow-listed configuration file of the unit")
        for key in ("match", "replace"):
            if not isinstance(p[key], str) or not LINE.fullmatch(p[key]):
                raise ExecutorError(f"{key} must be one line without quotes or backslashes")
        if any(word in p["replace"] for word in protected_text(tb)):
            raise ExecutorError("replace names a monitoring or management address or port")
        if p["match"] == p["replace"] or p["release"] != "-" or p["release_sha256"] != "-":
            raise ExecutorError("config changes one line to a different line and names no release")
    elif action == "war":
        if unit != "tomcat10":
            raise ExecutorError("war swaps the Tomcat application only")
        rel = p["release"]
        if not isinstance(p["release_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", p["release_sha256"]):
            raise ExecutorError("release_sha256 must be a sha256")
        if rel != release_path(p["release_sha256"]):
            raise ExecutorError(f"release must be {release_path('<sha256>')} (petition-<sha256 first 12>.war)")
        if p["file"] != "-" or p["match"] != "-" or p["replace"] != "-":
            raise ExecutorError("war names the release only")
    else:
        raise ExecutorError("action must be stop, restart, config or war")
    return [unit, action, p["file"], p["match"], p["replace"], p["release"], p["release_sha256"]]


def validate(scenario_id: str, params: dict[str, Any], profile: dict[str, Any]) -> None:
    vm.contract_lookup(CONTRACTS, scenario_id, params, profile, "service change")
    check_parameters(params)


# set -- <act> <unit> <action> <file> <match> <replace> <release> <release sha256>
NODE_BODY = vm.OPERATOR_FUNCTIONS + br'''act="$1"; svc="$2"; action="$3"; file="$4"; match="$5"; replace="$6"; release="$7"; release_sum="$8"
job="svc-${svc%%@*}"
ctl="${UNIT_SYSTEMCTL:-systemctl}"
war="${PETITION_WAR:-/var/lib/tomcat10/webapps/petition.war}"
war_bak="${PETITION_WAR_BAK:-/var/lib/petition-deploy/petition.war.bak}"
state_root="${OPSJOB_STATE_ROOT:-/var/lib/opsjobs}"
mark="$state_root/$job.stopped"
edited="$op_home/$(basename "$file").new"
svc_active() { "$ctl" is-active --quiet "$svc" </dev/null 2>/dev/null; }
state() {
  case "$action" in
    stop) if [[ -e "$mark" ]]; then echo ours; else echo default; fi ;;
    restart) echo default ;;
    config) if [[ -e "$file.bak" ]]; then echo ours; else echo default; fi ;;
    war) if [[ -e "$war_bak" ]]; then echo ours; else echo default; fi ;;
  esac
}
check() {
  [[ -n "$op_home" && -d "$op_home" ]] || { echo "no home for $operator" >&2; exit 1; }
  svc_active || { echo "$svc is not active" >&2; exit 1; }
  case "$action" in
    config) [[ -f "$file" && ! -L "$file" ]] || { echo "no $file" >&2; exit 1; }
      [[ "$(grep -cxF -- "$match" "$file")" == 1 ]] || { echo "the line to change is not in $file exactly once" >&2; exit 1; } ;;
    war) [[ -f "$release" && -f "$war" ]] || { echo "release or deployed WAR missing" >&2; exit 1; }
      [[ "$(sha256sum "$release" | cut -d' ' -f1)" == "$release_sum" ]] || { echo "release checksum differs" >&2; exit 1; } ;;
  esac
}
prepare() {
  mkdir -p "$state_root"; chmod 700 "$state_root"
  case "$action" in
    stop) : >"$mark"; boot_files=("$mark") ;;
    config) boot_files=("$edited") ;;
  esac
}
undo_body() {
  case "$action" in
    stop) printf 'if [[ -e %q ]]; then %q start %q; rm -f %q; fi\n' "$mark" "$ctl" "$svc" "$mark" ;;
    config) printf 'if [[ -e %q ]]; then cp %q %q && %q restart %q && rm -f %q %q; fi\n' "$file.bak" "$file.bak" "$file" "$ctl" "$svc" "$file.bak" "$edited" ;;
    war) printf 'if [[ -e %q ]]; then cp %q %q && %q restart %q && rm -f %q; fi\n' "$war_bak" "$war_bak" "$war" "$ctl" "$svc" "$war_bak" ;;
  esac
}
# The operator's commands (typed in the operator's ssh session, design 6-2 operator path).
op_apply_script() {
  case "$action" in
    stop) op_line sudo systemctl stop "$svc" ;;
    config)
      op_line sudo cp -p "$file" "$file.bak"
      # The operator's own edited copy in the operator's home, then copied over the file.
      printf 'sudo awk -v %q -v %q %q %q > %q\n' "m=$match" "r=$replace" '$0 == m { print r; next } { print }' "$file" "$edited"
      op_line sudo cp "$edited" "$file"
      op_line sudo systemctl restart "$svc" ;;
    war)
      op_line sudo cp -p "$war" "$war_bak"
      op_line sudo cp "$release" "$war"
      op_line sudo systemctl restart "$svc" ;;
    restart) op_line sudo systemctl restart "$svc" ;;
  esac
}
op_remove_script() {
  case "$action" in
    stop) op_line sudo systemctl start "$svc" ;;
    # The restart comes before the backup goes (rv-t4u3 L3): a session cut before the restart leaves the backup, so
    # root's remove copies and restarts again instead of reporting a file put back under a unit still running the change.
    config)
      op_line sudo cp "$file.bak" "$file"
      op_line sudo systemctl restart "$svc"
      op_line sudo rm -f "$file.bak"
      op_line rm -f "$edited" ;;
    war)
      op_line sudo cp "$war_bak" "$war"
      op_line sudo systemctl restart "$svc"
      op_line sudo rm -f "$war_bak" ;;
  esac
}
# Root takes back what the operator's undo left (or everything when the operator session could not run). The guard's
# undo and root's remove go in the operator's order, copy, restart, then drop the backup (rv-t4u4 L-B): cut before the
# restart, the backup stays and the next try copies and restarts again.
remove() {
  case "$action" in
    stop) if [[ -e "$mark" ]]; then if ! svc_active; then "$ctl" start "$svc"; fi; rm -f "$mark"; fi ;;
    config) if [[ -e "$file.bak" ]]; then cp "$file.bak" "$file" && "$ctl" restart "$svc" && rm -f "$file.bak"; fi
      rm -f "$edited" ;;
    war) if [[ -e "$war_bak" ]]; then cp "$war_bak" "$war" && "$ctl" restart "$svc" && rm -f "$war_bak"; fi ;;
  esac
}
apply() { echo "an operator change goes through the operator session" >&2; exit 2; }
if [[ "$action" == restart ]]; then
  # One restart is the whole change; nothing stays changed, so nothing is armed.
  case "$act" in
    check) check ;;
    state) echo default ;;
    arm) check >&2; op_apply_script ;;
    hold) : ;;
    finish|cleanup) : ;;
    *) exit 2 ;;
  esac
  exit 0
fi
# rollout (added 2026-11-30, below the other actions so their lines stay where they were): the same pieces of
# an allow-listed file (match and replace hold one to four pieces, ';' between them, each piece on exactly one line)
# replaced in place on this VM, the unit restarted, the unit's status read. The
# runner side goes over every VM of the role in turn (ROLLOUT_DISPATCH). No edited copy is written anywhere: the file
# may hold a secret (the WAS data source holds the database password), so it is changed where it is, by sed -i, and
# its backup stays next to it with the same owner and mode (cp -p). VM_FILE_ROOT exists for the tests only (each
# sandbox VM keeps its own copy of the file); on a VM it is unset.
if [[ "$action" == rollout ]]; then
  file="${VM_FILE_ROOT:-}$file"
  IFS=';' read -r -a old_pieces <<<"$match"
  IFS=';' read -r -a new_pieces <<<"$replace"
  state() { if [[ -e "$file.bak" ]]; then echo ours; else echo default; fi; }
  check() {
    [[ -n "$op_home" && -d "$op_home" ]] || { echo "no home for $operator" >&2; exit 1; }
    svc_active || { echo "$svc is not active" >&2; exit 1; }
    [[ -f "$file" && ! -L "$file" ]] || { echo "no $file" >&2; exit 1; }
    # Exactly one line holds each piece, read as text and as the operator's sed reads it (a regular expression).
    local piece
    [[ ${#old_pieces[@]} -ge 1 && ${#old_pieces[@]} -eq ${#new_pieces[@]} ]] || { echo "pieces do not pair" >&2; exit 1; }
    for piece in "${old_pieces[@]}"; do
      [[ "$(grep -cF -- "$piece" "$file")" == 1 && "$(grep -c -- "$piece" "$file")" == 1 ]] \
        || { echo "a piece to change is not on exactly one line of $file" >&2; exit 1; }
    done
  }
  prepare() { :; }
  undo_body() { printf 'if [[ -e %q ]]; then cp %q %q && %q restart %q && rm -f %q; fi\n' "$file.bak" "$file.bak" "$file" "$ctl" "$svc" "$file.bak"; }
  op_apply_script() {
    op_line sudo cp -p "$file" "$file.bak"
    local k exprs=()
    for k in "${!old_pieces[@]}"; do exprs+=(-e "s|${old_pieces[$k]}|${new_pieces[$k]}|"); done
    op_line sudo sed -i "${exprs[@]}" "$file"
    op_line sudo systemctl restart "$svc"
    # What the operator looks at before going on to the next server: the unit is active (the application in it is
    # not checked; that is the change's blind spot, as in the original).
    printf 'sudo systemctl status %q --no-pager | head -n 15 || true\n' "$svc"
  }
  op_remove_script() {
    op_line sudo cp "$file.bak" "$file"
    op_line sudo systemctl restart "$svc"
    op_line sudo rm -f "$file.bak"
  }
  remove() { if [[ -e "$file.bak" ]]; then cp "$file.bak" "$file" && "$ctl" restart "$svc" && rm -f "$file.bak"; fi; }
fi
'''

# ---------------------------------------------------------------- rollout (F84-R)
#
# rollout: one operator change made on every VM of a role, one VM after another (a deployment to both WAS). The contract
# names the first VM (host, node); the others are the testbed's other VMs of the same role, in inventory order (S:
# wassvr01, then wassvr02). On each VM in turn the runner arms the guard over the executor's connection, opens an
# operator session and types: `sudo cp -p <file> <file>.bak`, `sudo sed -i -e 's|<piece>|<new piece>|' ... <file>`,
# `sudo systemctl restart <unit>`, `sudo systemctl status <unit> --no-pager | head -n 15 || true`. Between two VMs it
# waits ROLLOUT_PAUSE_SECONDS: the operator watches the first server for a while (the balancer takes a restarted WAS
# back after its retry of 30 seconds, templates/web/petition-site.conf via render.py balancer_members), then goes on.
# A run that fails on any VM undoes every VM (root, the guard's undo). Cleanup restores the VMs in the same order, each
# one the operator's `sudo cp <file>.bak <file>`, restart and `rm -f <file>.bak` (root when the session cannot), with
# RESTORE_PAUSE_SECONDS between two restarts so the first WAS is back in the balancer before the second goes down.
# match and replace hold one to four pieces with ';' between them, paired in order (one sed expression each). The pieces
# are short plain text (PIECE): no single quote, backslash, ';' or regular expression character but the dot.
#
# F84-R (E2B 2026-06-25 rebuilt on the SMS-only portal): the operator deploys an outdated version of the WAS data source
# setting to both WAS: the database address in petition.xml goes from 192.168.131.31:5432 to :5433, where nothing
# listens, and the pool goes back to its old lazy start (initialSize and minIdle 0, no connection opened at start).
# The application starts, and every request that needs the database has its new connection refused at once: 503
# 'database unavailable' (500 for submission and processing) with an ERROR line; after the second WAS no healthy WAS is
# left.
ROLLOUT_PAUSE_SECONDS = 120
RESTORE_PAUSE_SECONDS = 45
# One piece: letters, digits, the dot (the only regular expression character), : / _ = - double quote and space.
PIECE = re.compile(r'^[A-Za-z0-9.:/_=" -]{3,120}$')

CONTRACTS["F84-R"] = {
    "host": "192.168.133.21", "node": "wassvr01", "unit": "tomcat10", "action": "rollout",
    "file": "/etc/tomcat10/Catalina/localhost/petition.xml",
    "match": '192.168.131.31:5432/petition;initialSize="5" minIdle="5"',
    "replace": '192.168.131.31:5433/petition;initialSize="0" minIdle="0"',
    "release": "-", "release_sha256": "-",
}


# ---------------------------------------------------------------- config on the database VM (F87-R)
#
# F87-R (Harness 2024-09-01 rebuilt on the SMS-only portal's database VM): an operator tightens the database server's
# client access rule to "the application server" and leaves the second WAS out. The one pg_hba.conf line that lets the
# application account in from the whole business network (192.168.131.0/24) becomes a line for wassvr01's address alone
# (192.168.131.21/32), and the operator restarts the PostgreSQL unit to apply it (action config: cp -p backup, the
# operator's edited copy, cp over the file, systemctl restart). The restart ends every open pool connection; wassvr01
# opens its connections again, and every new connection from wassvr02 (192.168.131.22) is refused by PostgreSQL itself
# with FATAL 'no pg_hba.conf entry for host'. Requests the balancer sends or sticks to wassvr02 answer 503 or 500.
# Cleanup is the operator copying the backup back and restarting the unit again.
CONTRACTS["F87-R"] = {
    "host": "192.168.133.31", "node": "dbsvr01", "unit": "postgresql@16-main", "action": "config",
    "file": "/etc/postgresql/16/main/pg_hba.conf",
    "match": "host    petition        petition_app    192.168.131.0/24        scram-sha-256",
    "replace": "host    petition        petition_app    192.168.131.21/32       scram-sha-256",
    "release": "-", "release_sha256": "-",
}


# ---------------------------------------------------------------- config on the web VM (F39-P)
#
# F39-P (GitHub 2026-03-05 rebuilt on the portal's web VM): an operator changes the front's routing so that traffic goes
# to the wrong host. The one ProxyPass line of the site configuration that hands /petition/ to the balancer over both WAS
# becomes a line that hands it to a single backend at 192.168.125.10:8080, an address in the WAS network no server uses
# (the new line carries the balancer members' connectiontimeout=3 retry=30), and the operator restarts apache2 (action
# config: cp -p backup, the operator's edited copy, cp over the file, systemctl restart). Every connect to that address
# fails within three seconds, Apache keeps the backend in error for 30 seconds at a time and answers /petition/ with 503;
# the WAS, the database and the router are untouched and receive nothing. Cleanup is the operator copying the backup
# back and restarting apache2 again.
CONTRACTS["F39-P"] = {
    "host": "192.168.127.21", "node": "web01", "unit": "apache2", "action": "config",
    "file": "/etc/apache2/sites-available/petition.conf",
    "match": '\tProxyPass        "/petition/" "balancer://wascluster/petition/" timeout=30',
    "replace": '\tProxyPass        "/petition/" "http://192.168.125.10:8080/petition/" connectiontimeout=3 retry=30 timeout=30',
    "release": "-", "release_sha256": "-",
}

def rollout_targets(p: dict[str, Any]) -> list[tuple[str, str]]:
    """(management address, VM name) of every VM the rollout goes to: the contract's VM first, then the testbed's other
    VMs of the same role in inventory order."""
    tb = vm.testbed_of(p)
    node = p["node"]
    role = tb.vms[node]["role"]
    names = [node] + [name for name, row in tb.vms.items() if row["role"] == role and name != node]
    return [(tb.vms[name]["mgmt"], name) for name in names]


_check_one_vm = check_parameters


def check_parameters(p: dict[str, Any]) -> list[str]:  # noqa: F811 - rollout first, the other actions as before
    if not isinstance(p, dict) or p.get("action") != "rollout":
        return _check_one_vm(p)
    vm.exact_keys(p, KEYS, PROFILE_ID)
    node = vm.vm_named(p, ("web", "was", "db"))
    tb = vm.testbed_of(p)
    role = tb.vms[node]["role"]
    unit = p["unit"]
    if unit not in UNITS[role]:
        raise ExecutorError(f"unit must be one of {sorted(UNITS[role])} on a {role} VM")
    if len(rollout_targets(p)) < 2:
        raise ExecutorError("rollout goes to two or more VMs of one role; one VM takes action config")
    f = p["file"]
    if not isinstance(f, str) or ".." in f or not any(f == pre or (pre.endswith("/") and f.startswith(pre)) for pre in UNITS[role][unit]):
        raise ExecutorError("file is not an allow-listed configuration file of the unit")
    pieces = {}
    for key in ("match", "replace"):
        if not isinstance(p[key], str):
            raise ExecutorError(f"{key} must be text")
        pieces[key] = p[key].split(";")
        if not 1 <= len(pieces[key]) <= 4 or not all(PIECE.fullmatch(piece) for piece in pieces[key]):
            raise ExecutorError(f"{key} must be one to four short pieces of plain text (letters, digits, . : / _ = - \" "
                                "and space), ';' between them")
    if len(pieces["match"]) != len(pieces["replace"]):
        raise ExecutorError("match and replace must have the same number of pieces")
    if any(word in p["replace"] for word in protected_text(tb)):
        raise ExecutorError("replace names a monitoring or management address or port")
    if (any(a == b for a, b in zip(pieces["match"], pieces["replace"])) or len(set(pieces["match"])) != len(pieces["match"])
            or p["release"] != "-" or p["release_sha256"] != "-"):
        raise ExecutorError("rollout changes each piece to a different piece and names no release")
    return [unit, "rollout", f, p["match"], p["replace"], "-", "-"]


# The runner side of rollout: the operator path of OPERATOR_DISPATCH, once per VM, in order.
ROLLOUT_DISPATCH = br'''targets=(@TARGETS@)
at() { host="${targets[$1]%% *}"; node="${targets[$1]#* }"; }
# Root takes the change back on the VMs 0..$1 (the ones this run went to), as cleanup does when the operator cannot.
undo_through() { local j; for (( j = 0; j <= $1; j++ )); do at "$j"; node_call cleanup || true; done; }
case "$action" in
  preflight) for k in "${!targets[@]}"; do at "$k"; node_call check; done ;;
  run) for k in "${!targets[@]}"; do at "$k"; need_master; done
    for k in "${!targets[@]}"; do
      at "$k"
      if (( k > 0 )); then sleep "${VM_ROLLOUT_PAUSE:-@PAUSE@}"; fi
      # A refused check arms nothing on this VM (a change already held, the unit down): only the VMs before it go back.
      if ! script=$(node_call arm); then
        echo "the change cannot start on $node; undoing the servers before it" >&2
        if (( k > 0 )); then undo_through $(( k - 1 )); fi
        exit 1
      fi
      if ! printf '%s\n' "$script" | op_session || ! { s=$(node_call state) && [[ "$s" == ours ]]; }; then
        echo "the operator session on $node failed or the change did not land; undoing every server so far" >&2
        undo_through "$k"
        exit 1
      fi
    done ;;
  cleanup) rc=0; restarted=0
    for k in "${!targets[@]}"; do
      at "$k"
      if ! script=$(node_call hold); then rc=1; script=""; fi
      if [[ -n "$script" ]]; then
        if (( restarted )); then sleep "${VM_RESTORE_PAUSE:-@RESTORE@}"; fi
        restarted=1
        if ! printf '%s\n' "$script" | op_session; then
          echo "the operator session on $node failed; the executor takes the change back" >&2
        fi
      fi
      node_call finish || rc=1
    done
    exit "$rc" ;;
  recovery) for k in "${!targets[@]}"; do at "$k"; s=$(node_call state); [[ "$s" == default ]] || exit 1; done ;;
  *) exit 2 ;;
esac
'''


def rollout_dispatch(p: dict[str, Any]) -> bytes:
    targets = " ".join(vm.quoted([f"{host} {name}"]) for host, name in rollout_targets(p))
    return (ROLLOUT_DISPATCH.replace(b"@TARGETS@", targets.encode())
            .replace(b"@PAUSE@", str(ROLLOUT_PAUSE_SECONDS).encode())
            .replace(b"@RESTORE@", str(RESTORE_PAUSE_SECONDS).encode()))


def build_invocation(plan: dict[str, Any], action: str) -> tuple[list[str], bytes]:
    instance = profile_instance(plan, PROFILE_ID)
    p = instance["parameters"]
    validate(plan["scenario"]["id"], p, {})
    args = check_parameters(p)
    vm.check_vm_location(instance, p)
    if p["action"] == "rollout":
        return vm.vm_invocation(plan, action, p, NODE_BODY, args, rollout_dispatch(p))
    # A restart leaves nothing changed, so there is no state to read back after the operator's session.
    landed = b"true" if p["action"] == "restart" else vm.LANDED
    return vm.vm_invocation(plan, action, p, NODE_BODY, args, vm.operator_dispatch(landed))



# ---------------------------------------------------------------- rollout-add (F55-P)
#
# rollout-add (added 2026-12-09 below everything else so the lines above, which other answer keys cite, stay where
# they were): one block of configuration text put in front of a closing line of an allow-listed file on every VM of a
# role, one VM after another, the same way as rollout (the contract names the first VM, the runner side is
# ROLLOUT_DISPATCH, 120 seconds between two VMs, 45 seconds between two restores). On each VM the operator types
# `sudo cp -p <file> <file>.bak`, `sudo sed -i -e 's|^<closing line>$|<block><closing line>|' <file>`,
# `sudo systemctl restart <unit>` and reads `systemctl status <unit>`. The closing line (match) must be on exactly one
# line of the file, as a whole line; the block (replace) must not be in the file yet. The backup stays next to the
# file with its owner and mode; cleanup, the guard and root put it back and restart, as for rollout.
# The block is plain configuration text (ADD_BLOCK): letters, digits, < > / . _ : = * - and space; no quote,
# backslash, '&', '|' or ';', so it reads the same as text and as a sed replacement.
#
# F55-P (PostHog 2025-10-24 rebuilt on the portal's WAS): as a protection against automated clients the operator
# turns on Tomcat's own request limit filter (org.apache.catalina.filters.RateLimitFilter, Tomcat 10.1, the one the
# VMs' tomcat10 package ships) for every application of both WAS, in Tomcat's global /etc/tomcat10/web.xml: at most
# 100 requests a minute per client address (the filter rounds the window to 65.536 seconds and the count to 109),
# answered 503 beyond that. The filter counts by the request's remote address, and every request reaches the WAS
# from the web VM's Apache balancer, one address, with nothing in front of the filter that puts the client's address
# back (the filter's own documentation warns that behind a proxy this counts everyone as one client). So on each WAS
# the first 109 requests of a window pass and the rest of the window gets 503 at once, before the application or
# the database sees them. Cleanup puts both files back, server by server.
ADD_BODY = br'''
if [[ "$action" == rollout-add ]]; then
  file="${VM_FILE_ROOT:-}$file"
  anchor="$match"; block="$replace"
  state() { if [[ -e "$file.bak" ]]; then echo ours; else echo default; fi; }
  check() {
    [[ -n "$op_home" && -d "$op_home" ]] || { echo "no home for $operator" >&2; exit 1; }
    svc_active || { echo "$svc is not active" >&2; exit 1; }
    [[ -f "$file" && ! -L "$file" ]] || { echo "no $file" >&2; exit 1; }
    [[ "$(grep -cxF -- "$anchor" "$file")" == 1 && "$(grep -cF -- "$anchor" "$file")" == 1 ]] \
      || { echo "the closing line is not on exactly one line of $file" >&2; exit 1; }
    [[ "$(grep -cF -- "$block" "$file")" == 0 ]] || { echo "the block is already in $file" >&2; exit 1; }
  }
  prepare() { :; }
  undo_body() { printf 'if [[ -e %q ]]; then cp %q %q && %q restart %q && rm -f %q; fi\n' "$file.bak" "$file.bak" "$file" "$ctl" "$svc" "$file.bak"; }
  op_apply_script() {
    op_line sudo cp -p "$file" "$file.bak"
    op_line sudo sed -i -e "s|^${anchor}\$|${block}${anchor}|" "$file"
    op_line sudo systemctl restart "$svc"
    printf 'sudo systemctl status %q --no-pager | head -n 15 || true\n' "$svc"
  }
  op_remove_script() {
    op_line sudo cp "$file.bak" "$file"
    op_line sudo systemctl restart "$svc"
    op_line sudo rm -f "$file.bak"
  }
  remove() { if [[ -e "$file.bak" ]]; then cp "$file.bak" "$file" && "$ctl" restart "$svc" && rm -f "$file.bak"; fi; }
fi
'''
# A closing element line, as a whole line (the sed pattern's only special characters are its ^ and $).
ADD_ANCHOR = re.compile(r"^</[A-Za-z][A-Za-z0-9-]{0,40}>$")
ADD_BLOCK = re.compile(r"^[A-Za-z0-9<>/._:=* -]{20,600}$")

CONTRACTS["F55-P"] = {
    "host": "192.168.127.31", "node": "was01", "unit": "tomcat10", "action": "rollout-add",
    "file": "/etc/tomcat10/web.xml",
    "match": "</web-app>",
    "replace": ("<filter><filter-name>RateLimit</filter-name>"
                "<filter-class>org.apache.catalina.filters.RateLimitFilter</filter-class>"
                "<init-param><param-name>bucketRequests</param-name><param-value>100</param-value></init-param>"
                "<init-param><param-name>statusCode</param-name><param-value>503</param-value></init-param></filter>"
                "<filter-mapping><filter-name>RateLimit</filter-name><url-pattern>/*</url-pattern></filter-mapping>"),
    "release": "-", "release_sha256": "-",
}

_check_before_add = check_parameters


def check_parameters(p: dict[str, Any]) -> list[str]:  # noqa: F811 - rollout-add first, the other actions as before
    if not isinstance(p, dict) or p.get("action") != "rollout-add":
        return _check_before_add(p)
    vm.exact_keys(p, KEYS, PROFILE_ID)
    node = vm.vm_named(p, ("web", "was", "db"))
    tb = vm.testbed_of(p)
    role = tb.vms[node]["role"]
    unit = p["unit"]
    if unit not in UNITS[role]:
        raise ExecutorError(f"unit must be one of {sorted(UNITS[role])} on a {role} VM")
    if len(rollout_targets(p)) < 2:
        raise ExecutorError("rollout-add goes to two or more VMs of one role")
    f = p["file"]
    if not isinstance(f, str) or ".." in f or not any(f == pre or (pre.endswith("/") and f.startswith(pre)) for pre in UNITS[role][unit]):
        raise ExecutorError("file is not an allow-listed configuration file of the unit")
    if not isinstance(p["match"], str) or not ADD_ANCHOR.fullmatch(p["match"]):
        raise ExecutorError("match must be one closing element line such as </web-app>")
    if not isinstance(p["replace"], str) or not ADD_BLOCK.fullmatch(p["replace"]):
        raise ExecutorError("replace must be one block of plain configuration text (letters, digits, < > / . _ : = * - "
                            "and space)")
    if any(word in p["replace"] for word in protected_text(tb)):
        raise ExecutorError("replace names a monitoring or management address or port")
    if p["match"] in p["replace"] or p["release"] != "-" or p["release_sha256"] != "-":
        raise ExecutorError("rollout-add puts a new block before the closing line and names no release")
    return [unit, "rollout-add", f, p["match"], p["replace"], "-", "-"]


_build_before_add = build_invocation


def build_invocation(plan: dict[str, Any], action: str) -> tuple[list[str], bytes]:  # noqa: F811
    instance = profile_instance(plan, PROFILE_ID)
    p = instance["parameters"]
    if not isinstance(p, dict) or p.get("action") != "rollout-add":
        return _build_before_add(plan, action)
    validate(plan["scenario"]["id"], p, {})
    args = check_parameters(p)
    vm.check_vm_location(instance, p)
    return vm.vm_invocation(plan, action, p, NODE_BODY + ADD_BODY, args, rollout_dispatch(p))


# ---------------------------------------------------------------- config on the S web VM (F94-R)
#
# F94-R (Spreedly 2022-03-28 rebuilt on the SMS-only portal's web VM): an operator turns the web server's balancer into a
# fail-fast circuit breaker with an errant trip condition. The one ProxyPass line that hands /petition/ to the balancer
# over both WAS ends in the balancer parameter timeout=30 (wait up to 30 seconds for a usable member when none is);
# the operator writes two other balancer parameters in its place (action config: cp -p backup, the operator's edited
# copy, cp over the file, systemctl restart apache2): failonstatus=404 forces the member that answered 404 into the
# error state for its retry of 30 seconds, and forcerecovery=Off keeps both members out when both are in error (Apache
# 2.4 mod_proxy_balancer post_request 01174, force_recovery); with no timeout a request that finds no usable member
# fails at once (find_best_worker) instead of waiting. The application answers 404 as an ordinary result (a receipt
# number that does not exist), so healthy WAS are taken out again and again, and while both are out Apache answers
# /petition/ with 503 at once (01170 'All workers are in error state') without asking either WAS. The WAS, the database
# and the network are untouched. Cleanup is the operator copying the backup back and restarting apache2 again.
CONTRACTS["F94-R"] = {
    "host": "192.168.133.11", "node": "websvr01", "unit": "apache2", "action": "config",
    "file": "/etc/apache2/sites-available/petition.conf",
    "match": '\tProxyPass        "/petition/" "balancer://wascluster/petition/" timeout=30',
    "replace": '\tProxyPass        "/petition/" "balancer://wascluster/petition/" failonstatus=404 forcerecovery=Off',
    "release": "-", "release_sha256": "-",
}


# ---------------------------------------------------------------- certificate (F98-R)
#
# certificate (added 2026-12-11 below everything else so the lines above, which other answer keys cite, stay where they
# were): the operator replaces the database server's TLS certificate by hand on the one database VM. The operator makes
# a new key and certificate with `sudo openssl req -x509 -newkey rsa:2048 -nodes -days 825 -subj /CN=<host name> -keyout
# <new key> -out <new certificate>` (openssl writes the private key mode 0600, and under sudo its owner is root), backs
# postgresql.conf up next to itself (`sudo cp -p`), points ssl_cert_file and ssl_key_file at the new pair (`sudo sed -i
# -e 's|<old certificate>|<new certificate>|' -e 's|<old key>|<new key>|' <file>`), restarts the unit and reads its
# status. match holds the two old paths and replace the two new ones, certificate first, ';' between them; the new pair
# goes under /etc/postgresql/16/main/. The new files must not be there yet, and each old path must be on exactly one
# line of the file. The restart may fail (that is what the original's change did to its server); the operator's session
# goes on to read the status, so the run stands on the backup being there. The backup stays next to the file with its
# owner and mode; cleanup is the operator copying it back, removing the new pair and restarting (root when the session
# cannot, the guard when cleanup never comes), the restart before the backup goes, as for config.
#
# F98-R (Open Build Service 2023-02-23 rebuilt on the SMS-only portal's database VM): the operator replaces the default
# self-signed (snakeoil) certificate PostgreSQL serves with a new pair and leaves the new private key as openssl wrote
# it, root's and mode 0600, so the postgres account cannot read it. PostgreSQL reads its TLS files only when it starts
# (or reloads, when a failure keeps the old ones); at the restart's start it cannot load the private key and stops with
# FATAL, systemd leaves postgresql@16-main failed, and with nothing listening on 5432 every new connection from both
# WAS is refused at once: the portal answers 503 (500 for submission and processing) until the operator puts the old
# file back and starts PostgreSQL again.
CERT_BODY = br'''
if [[ "$action" == certificate ]]; then
  file="${VM_FILE_ROOT:-}$file"
  IFS=';' read -r old_cert old_key <<<"$match"
  IFS=';' read -r new_cert new_key <<<"$replace"
  new_cert="${VM_FILE_ROOT:-}$new_cert"; new_key="${VM_FILE_ROOT:-}$new_key"
  state() { if [[ -e "$file.bak" || -e "$new_key" || -e "$new_cert" ]]; then echo ours; else echo default; fi; }
  check() {
    [[ -n "$op_home" && -d "$op_home" ]] || { echo "no home for $operator" >&2; exit 1; }
    command -v openssl >/dev/null || { echo "no openssl" >&2; exit 1; }
    svc_active || { echo "$svc is not active" >&2; exit 1; }
    [[ -f "$file" && ! -L "$file" ]] || { echo "no $file" >&2; exit 1; }
    local piece
    for piece in "$old_cert" "$old_key"; do
      [[ "$(grep -cF -- "$piece" "$file")" == 1 && "$(grep -c -- "$piece" "$file")" == 1 ]] \
        || { echo "a path to change is not on exactly one line of $file" >&2; exit 1; }
    done
    for piece in "$new_cert" "$new_key"; do
      [[ ! -e "$piece" ]] || { echo "$piece is already there" >&2; exit 1; }
    done
  }
  prepare() { :; }
  undo_body() {
    printf 'if [[ -e %q ]]; then cp %q %q && rm -f %q %q && %q restart %q && rm -f %q; else rm -f %q %q; fi\n' \
      "$file.bak" "$file.bak" "$file" "$new_key" "$new_cert" "$ctl" "$svc" "$file.bak" "$new_key" "$new_cert"
  }
  op_apply_script() {
    op_line sudo openssl req -x509 -newkey rsa:2048 -nodes -days 825 -subj "/CN=$(hostname -s)" \
      -keyout "$new_key" -out "$new_cert"
    op_line sudo cp -p "$file" "$file.bak"
    op_line sudo sed -i -e "s|${old_cert}|${new_cert#"${VM_FILE_ROOT:-}"}|" -e "s|${old_key}|${new_key#"${VM_FILE_ROOT:-}"}|" "$file"
    printf 'sudo systemctl restart %q || true\n' "$svc"
    printf 'sudo systemctl status %q --no-pager | head -n 15 || true\n' "$svc"
  }
  op_remove_script() {
    op_line sudo cp "$file.bak" "$file"
    op_line sudo rm -f "$new_key" "$new_cert"
    op_line sudo systemctl restart "$svc"
    op_line sudo rm -f "$file.bak"
  }
  remove() {
    if [[ -e "$file.bak" ]]; then cp "$file.bak" "$file" && rm -f "$new_key" "$new_cert" && "$ctl" restart "$svc" && rm -f "$file.bak"
    else rm -f "$new_key" "$new_cert"; fi
  }
fi
'''
# A new path of the pair: a plain file name under the unit's configuration directory.
CERT_DIR = "/etc/postgresql/16/main/"
CERT_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}\.(crt|key)$")

CONTRACTS["F98-R"] = {
    "host": "192.168.133.31", "node": "dbsvr01", "unit": "postgresql@16-main", "action": "certificate",
    "file": "/etc/postgresql/16/main/postgresql.conf",
    "match": "/etc/ssl/certs/ssl-cert-snakeoil.pem;/etc/ssl/private/ssl-cert-snakeoil.key",
    "replace": "/etc/postgresql/16/main/server.crt;/etc/postgresql/16/main/server.key",
    "release": "-", "release_sha256": "-",
}

_check_before_cert = check_parameters


def check_parameters(p: dict[str, Any]) -> list[str]:  # noqa: F811 - certificate first, the other actions as before
    if not isinstance(p, dict) or p.get("action") != "certificate":
        return _check_before_cert(p)
    vm.exact_keys(p, KEYS, PROFILE_ID)
    node = vm.vm_named(p, ("db",))
    tb = vm.testbed_of(p)
    if tb.vms[node]["role"] != "db" or p["unit"] != "postgresql@16-main":
        raise ExecutorError("certificate changes the database server's PostgreSQL unit only")
    if p["file"] != CERT_DIR + "postgresql.conf":
        raise ExecutorError(f"certificate changes {CERT_DIR}postgresql.conf only")
    old = p["match"].split(";") if isinstance(p["match"], str) else []
    new = p["replace"].split(";") if isinstance(p["replace"], str) else []
    if len(old) != 2 or not all(PIECE.fullmatch(piece) and piece.startswith("/") for piece in old):
        raise ExecutorError("match must be the old certificate path and the old key path, ';' between them")
    if (len(new) != 2 or not all(piece.startswith(CERT_DIR) and CERT_NAME.fullmatch(piece[len(CERT_DIR):]) for piece in new)
            or not new[0].endswith(".crt") or not new[1].endswith(".key")):
        raise ExecutorError(f"replace must be a new certificate (.crt) and a new key (.key) under {CERT_DIR}")
    if set(old) & set(new) or len(set(old)) != 2 or len(set(new)) != 2:
        raise ExecutorError("certificate changes two different paths to two new ones")
    if any(word in p["replace"] for word in protected_text(tb)) or p["release"] != "-" or p["release_sha256"] != "-":
        raise ExecutorError("certificate names no release and no protected address")
    return [p["unit"], "certificate", p["file"], p["match"], p["replace"], "-", "-"]


_build_before_cert = build_invocation


def build_invocation(plan: dict[str, Any], action: str) -> tuple[list[str], bytes]:  # noqa: F811
    instance = profile_instance(plan, PROFILE_ID)
    p = instance["parameters"]
    if not isinstance(p, dict) or p.get("action") != "certificate":
        return _build_before_cert(plan, action)
    validate(plan["scenario"]["id"], p, {})
    args = check_parameters(p)
    vm.check_vm_location(instance, p)
    return vm.vm_invocation(plan, action, p, NODE_BODY + CERT_BODY, args, vm.operator_dispatch(vm.LANDED))


# ---------------------------------------------------------------- config on the T web VM (F94-P)
#
# F94-P (added 2026-12-22 below everything else so the lines above, which other answer keys cite, stay where they
# were): F94-R's change on the SMS + NMS portal's web VM (Spreedly 2022-03-28 rebuilt again). The operator writes the
# same two balancer parameters in place of timeout=30 on the one ProxyPass line that hands /petition/ to the balancer
# over was01 and was02 (action config, the same operator path), so the application's ordinary 404 (a receipt number
# that does not exist) takes a healthy WAS out for its retry of 30 seconds and, while both are out, Apache answers
# /petition/ with 503 at once without asking either WAS. The WAS, the database, the router and the links are
# untouched. Cleanup is the operator copying the backup back and restarting apache2 again.
CONTRACTS["F94-P"] = {
    "host": "192.168.127.21", "node": "web01", "unit": "apache2", "action": "config",
    "file": "/etc/apache2/sites-available/petition.conf",
    "match": '\tProxyPass        "/petition/" "balancer://wascluster/petition/" timeout=30',
    "replace": '\tProxyPass        "/petition/" "balancer://wascluster/petition/" failonstatus=404 forcerecovery=Off',
    "release": "-", "release_sha256": "-",
}


# ---------------------------------------------------------------- stop on the S database VM (F80-Q)
#
# F80-Q (added 2026-12-22 below everything else so the lines above, which other answer keys cite, stay where they
# were): F80-H's change on the SMS-only portal's database VM (GitLab.com 2024-09-03 rebuilt again). During routine work
# the operator logs in to dbsvr01 to stop a job unit there (the rebuild assumes the table statistics snapshot
# pg-table-stats, which runs on dbsvr01 as on db01) and names the database unit instead: `sudo systemctl stop
# postgresql@16-main` (action stop, the same operator path). PostgreSQL shuts down fast, nothing listens on 5432 any
# more and both WAS answer 503 or 500 within milliseconds. Cleanup is the operator starting the unit again; root
# starts it when the operator session could not. Only the place differs from F80-H.
CONTRACTS["F80-Q"] = {
    "host": "192.168.133.31", "node": "dbsvr01", "unit": "postgresql@16-main", "action": "stop",
    "file": "-", "match": "-", "replace": "-", "release": "-", "release_sha256": "-",
}


# ---------------------------------------------------------------- config on the S web VM (F39-Q)
#
# F39-Q (added 2026-12-23 below everything else so the lines above, which other answer keys cite, stay where they
# were): F39-P's change on the SMS-only portal's web VM (GitHub 2026-03-05 rebuilt again: a load balancer's wrong
# configuration sends traffic to the wrong host). The operator replaces the one ProxyPass line that hands /petition/ to
# the balancer over wassvr01 and wassvr02 with a line that hands it to a single backend at 192.168.131.10:8080, an
# address in the S business network that no server uses (the new line carries the balancer members' connectiontimeout=3
# retry=30), and restarts apache2 (action config, the same operator path as F39-P and F94-R). S has one business network
# and no router, so websvr01 itself asks for the address and nobody answers: a connect that starts the neighbour lookup
# gives up at the three second limit and the ones that came during it fail together with 'No route to host' when the
# lookup ends (measured on websvr01 on 2026-12-23). Every /petition/ request is answered 503; the WAS, the database and
# the network are untouched and receive nothing. Cleanup is the operator copying the backup back and restarting apache2
# again. Only the place and the address (the S network) differ from F39-P.
CONTRACTS["F39-Q"] = {
    "host": "192.168.133.11", "node": "websvr01", "unit": "apache2", "action": "config",
    "file": "/etc/apache2/sites-available/petition.conf",
    "match": '\tProxyPass        "/petition/" "balancer://wascluster/petition/" timeout=30',
    "replace": '\tProxyPass        "/petition/" "http://192.168.131.10:8080/petition/" connectiontimeout=3 retry=30 timeout=30',
    "release": "-", "release_sha256": "-",
}

if __name__ == "__main__":
    cli(PROFILE_ID, build_invocation, validate)
