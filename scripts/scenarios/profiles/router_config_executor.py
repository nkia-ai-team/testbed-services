#!/usr/bin/env python3
"""router.config: an operator's configuration change on the router (docs/spec-testbed-vm-3tier.md §6-1).

What it changes, in the operator's own way (design §6-1 "변경 원인 주입 위치", §6-2 운영자 경로, Q35): the
operator logs in with ssh from the operator terminal address (key, pty, a session that opens and closes),
writes an nftables file in its home and loads it with `sudo nft -f`, adds or blackholes a route with
`sudo ip route add`, or sets a conntrack sysctl with `sudo sysctl -w`. The login and those sudo lines
(TTY=pts/N) are the change's own trace and reach 119 as a real operator's would. Nothing of the executor
does: its connection, sudo and the guard are diverted by the router's first rsyslog rule (§6-2); its new
connections stay at zero (Q7c is judged by source address, the operator's address is a cause trace).

Content guard (§3-5 rule 6): the change is not tied to an interface, so every item is checked before
anything connects. A rule may name only addresses inside the business networks (never the router's
upstream address), no monitoring, management or tunnel port, and no protected interface; a route may
not touch the tunnel, upstream, default or management routes; only conntrack sysctls may change. The
table the executor builds starts every chain with fixed lines that accept the protected flows
(tunnel, management, the router's upstream address), so a broad rule below them cannot catch those.
Right after the change, 66 pings the router's upstream address through a tunnel source and the
executor reads the router over the management connection; if either fails the change is undone on the
spot and the run fails.

Self-recovery (U8): armed before the change, with an undo that deletes exactly this table, these
routes and puts the sysctls back. The file in the operator's home is removed at the next boot.

The executor is the means only; a scenario without an exact contract below is refused.

F72-P (Harness 2024-09-01 rebuilt on the router): the operator narrows who may reach the DB server's PostgreSQL port
through the router. The file keeps the monitoring, management and router lines first (the protected lines every
chain starts with) and then refuses every other forwarded TCP connection to 192.168.126.11:5432 with a TCP reset and
a rate-limited kernel log line; the WAS network, the only real client of that port, is not on the list. A reset (not
a drop) because the portal's connect timeout (PgJDBC 10 s) and pool wait (10 s) equal the load generator's request
timeout: dropped connects would read as "no response" at the entry instead of the 503 the application answers.
"""
from __future__ import annotations

from typing import Any

from executor_common import ExecutorError, cli, profile_instance
import vm_executor_common as vm

PROFILE_ID = "router.config"
CONTRACTS: dict[str, dict[str, Any]] = {
    "F72-P": {
        "host": "192.168.127.2",
        "node": "rt-core01",
        "table": "db-acl",
        "rules": [{"hook": "forward", "proto": "tcp", "dst": "192.168.126.11/32", "dport": 5432, "verdict": "reset"}],
        "routes": [],
        "sysctls": {},
        "log_prefix": "[DB ACL] ",
    },
    # F85-R (decoy, companion): a few minutes before db01's data disk fills, the operator raises the router's connection
    # tracking ceiling (2 GB router: kernel default 65536, the hash table size) to twice that. Only the ceiling moves: no
    # rule, route, ACL or interface changes, and the router tracks a few thousand flows at most, so traffic does not
    # change. The sudo line stands in the router's syslog as the change just before the incident.
    "F85-R": {
        "host": "192.168.127.2",
        "node": "rt-core01",
        "table": "conntrack",
        "rules": [],
        "routes": [],
        "sysctls": {"net.netfilter.nf_conntrack_max": 131072},
        "log_prefix": "",
    },
    # F95-R (Meta 2021-10-04 rebuilt on the router): during a maintenance session the operator takes the WAS side
    # downlink ens20 (192.168.125.1, the default gateway of was01 and was02) administratively down. The kernel drops the
    # connected route for the WAS network with it, so the web server's balancer cannot reach either WAS: each member's
    # connect fails and is put in error for its retry time, and portal requests get an immediate 5xx from the web server.
    # No rule, route or sysctl: the table name only names the guard job. Why that interface is data the run does not
    # hold (the original's command was meant to assess capacity).
    "F95-R": {
        "host": "192.168.127.2",
        "node": "rt-core01",
        "table": "port-check",
        "rules": [],
        "routes": [],
        "sysctls": {},
        "log_prefix": "",
        "links": [{"ifname": "ens20", "state": "down"}],
    },
}
KEYS = {"host", "node", "table", "rules", "routes", "sysctls", "log_prefix"}
OPTIONAL_KEYS = {"links"}
LINK_STATES = ("down",)
SYSCTLS = {
    "net.netfilter.nf_conntrack_max": (1024, 1_048_576),
    "net.netfilter.nf_conntrack_tcp_timeout_established": (30, 432_000),
    "net.netfilter.nf_conntrack_udp_timeout": (5, 3600),
}
ROUTE_TYPES = ("blackhole", "unreachable", "via")


def check_routes(routes: Any) -> str:
    if not isinstance(routes, list) or len(routes) > 4:
        raise ExecutorError("routes must be a list of at most 4 routes")
    tokens = []
    for route in routes:
        if not isinstance(route, dict) or set(route) - {"dst", "type", "via"} or route.get("type") not in ROUTE_TYPES:
            raise ExecutorError("a route names dst, type (blackhole, unreachable or via) and via for type via")
        dst = vm.routable_destination(route.get("dst"), "route dst")
        via = "-"
        if route["type"] == "via":
            via = str(vm._network(route.get("via"), "route via").network_address)
            vm.business_network(via + "/32", "route via")
        elif "via" in route:
            raise ExecutorError("only a via route names via")
        tokens.append(f"{dst}={route['type']}={via}")
    return ",".join(tokens) or "-"


def check_sysctls(values: Any) -> str:
    if not isinstance(values, dict) or len(values) > 3:
        raise ExecutorError("sysctls must be an object of at most 3 keys")
    tokens = []
    for key, value in sorted(values.items()):
        if key not in SYSCTLS:
            raise ExecutorError(f"sysctl {key} is not one a router change may set")
        low, high = SYSCTLS[key]
        tokens.append(f"{key}={vm.integer(value, key, low, high)}")
    return ",".join(tokens) or "-"


# Links (added 2026-12-09 for F95-R, optional key): the operator takes one of the router's downlinks administratively
# down with `sudo ip link set dev <if> down` (Meta 2021-10-04 rebuilt on the router: a maintenance command takes the
# links that carry production traffic out of service). Only the web, WAS and DB side NICs may be named (§3-5 rule 2:
# never the upstream or management NIC), only "down", at most one. The link's admin flag is the state: a downlink that
# is already down refuses preflight and run (nothing armed, nothing typed); the guard's undo, cleanup and the root
# take-back bring it up with `ip link set dev <if> up`, and the kernel puts the NIC's connected route back with it. A
# contract without the key keeps the earlier arguments and behaviour exactly.
def check_links(links: Any) -> str:
    """One router downlink taken administratively down (F95-R). The upstream and management NICs never pass."""
    if not isinstance(links, list) or not 1 <= len(links) <= 1:
        raise ExecutorError("links must be a list of exactly one link")
    tokens = []
    for link in links:
        if not isinstance(link, dict) or set(link) != {"ifname", "state"}:
            raise ExecutorError("a link names ifname and state")
        ifname = vm.interface_allowed(vm.ROUTER, link["ifname"])
        if link["state"] not in LINK_STATES:
            raise ExecutorError("a link change only takes a downlink down")
        tokens.append(f"{ifname}={link['state']}")
    return ",".join(tokens)


def check_parameters(p: dict[str, Any]) -> list[str]:
    if not isinstance(p, dict):
        raise ExecutorError(f"{PROFILE_ID} parameters must be an object")
    vm.exact_keys({k: v for k, v in p.items() if k not in OPTIONAL_KEYS}, KEYS, PROFILE_ID)
    if vm.vm_named(p, ("router",)) != vm.ROUTER:
        raise ExecutorError("router.config runs on the router")
    table = vm.neutral_name(p["table"], "table")
    prefix = vm.log_prefix(p["log_prefix"])
    protected_ifs = (vm.ROUTER_UPLINK_IF, vm.ROUTER_MGMT_IF)
    text = "-"
    if p["rules"]:
        tokens = vm.filter_rules(p["rules"], "router", protected_ifs)
        text = vm.nft_table(table, "router", vm.ROUTER_MGMT_IF, tokens, prefix, vm.T_TESTBED)
    routes = check_routes(p["routes"])
    sysctls = check_sysctls(p["sysctls"])
    if "links" in p:
        links = check_links(p["links"])
        return [table, text, routes, sysctls, links]
    if text == "-" and routes == "-" and sysctls == "-":
        raise ExecutorError("a router change needs rules, routes or sysctls")
    return [table, text, routes, sysctls]


def validate(scenario_id: str, params: dict[str, Any], profile: dict[str, Any]) -> None:
    vm.contract_lookup(CONTRACTS, scenario_id, params, profile, "router change")
    check_parameters(params)


# Right after the operator's change: 66 pings the router's upstream address through a tunnel source and the change
# reads as landed over the management connection (design 3-5 rule 6).
DISPATCH = vm.operator_dispatch(b'hv_call "probe ' + vm.ROUTER_UPLINK_ADDR.encode() + b'" && ' + vm.LANDED)

# The node program: the shared body, with a check that refuses a sysctl the router already has at the contract's value
# (F85-R decoy, review 1: the change would not land and the run would fail after the operator typed it). It runs where
# check runs, so preflight and the arm before the guard both refuse, nothing armed, nothing typed.
NODE_BODY = vm.FIREWALL_BODY + br'''eval "shared_$(declare -f check)"
check() {
  local t
  shared_check
  while read -r t; do
    if [[ -n "$t" && "$(sysctl -n "${t%%=*}")" == "${t#*=}" ]]; then echo "${t%%=*} is already ${t#*=}" >&2; exit 1; fi
  done < <(items "$sysctls")
}
# Links: the seventh word names downlinks to take administratively down (ifname=down,...), "-" or absent for
# the earlier contracts, which then run exactly the shared body. The admin flag (UP in the flags, not LOWER_UP) is
# the state; the guard's undo, cleanup and the root take-back bring the link up again.
links="${7:--}"
link_parts() { lif="${1%%=*}"; lwant="${1#*=}"; }
link_admin_up() { ip -o link show dev "$1" | grep -q '[<,]UP[,>]'; }
eval "shared_$(declare -f state)"
state() {
  local t
  while read -r t; do
    [[ -n "$t" ]] || continue
    link_parts "$t"
    if [[ "$lwant" == down ]] && ! link_admin_up "$lif"; then echo ours; return 0; fi
  done < <(items "$links")
  shared_state
}
eval "shared_link_$(declare -f check)"
check() {
  local t
  shared_link_check
  while read -r t; do
    [[ -n "$t" ]] || continue
    link_parts "$t"
    ip -o link show dev "$lif" >/dev/null
    if ! link_admin_up "$lif"; then echo "$lif is already down" >&2; exit 1; fi
  done < <(items "$links")
}
eval "shared_$(declare -f undo_body)"
undo_body() {
  local t
  shared_undo_body
  while read -r t; do
    [[ -n "$t" ]] || continue
    link_parts "$t"
    printf 'ip link set dev %q up\n' "$lif"
  done < <(items "$links")
}
eval "shared_$(declare -f remove)"
remove() {
  local t
  shared_remove
  while read -r t; do
    [[ -n "$t" ]] || continue
    link_parts "$t"
    if ! link_admin_up "$lif"; then ip link set dev "$lif" up; fi
  done < <(items "$links")
}
eval "shared_$(declare -f op_apply_script)"
op_apply_script() {
  local t
  shared_op_apply_script
  while read -r t; do
    [[ -n "$t" ]] || continue
    link_parts "$t"
    op_line sudo ip link set dev "$lif" "$lwant"
  done < <(items "$links")
}
eval "shared_$(declare -f op_remove_script)"
op_remove_script() {
  local t
  shared_op_remove_script
  while read -r t; do
    [[ -n "$t" ]] || continue
    link_parts "$t"
    if ! link_admin_up "$lif"; then op_line sudo ip link set dev "$lif" up; fi
  done < <(items "$links")
}
'''


def build_invocation(plan: dict[str, Any], action: str) -> tuple[list[str], bytes]:
    instance = profile_instance(plan, PROFILE_ID)
    p = instance["parameters"]
    validate(plan["scenario"]["id"], p, {})
    args = check_parameters(p)
    vm.check_vm_location(instance, p)
    return vm.vm_invocation(plan, action, p, NODE_BODY, ["operator", *args], DISPATCH)


if __name__ == "__main__":
    cli(PROFILE_ID, build_invocation, validate)
