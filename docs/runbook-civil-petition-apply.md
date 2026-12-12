---
title: 전통 3계층 테스트베드(civil-petition) 적용 runbook
status: Planned (적용 전, 코드와 적용물만 준비됨)
owner: project
last_reviewed: 2026-11-18
tags:
  - runbook
  - testbed
  - sms
  - nms
summary: SMS, NMS 전용 전통 3계층 테스트베드(T)와 같은 코드를 쓰는 S 테스트베드를 66 에 짓는 순서. 66 망 파일, VM 생성, 서버별 설치, 부하 시작, T2 완료 조건 점검, 평시 24시간과 규모 축 판정, SMS 에이전트 설치 자리, 되돌리기, S 에서 다른 단계(§14).
---

# 전통 3계층 테스트베드(civil-petition) 적용 runbook

설계 정본은 [SMS, NMS 전용 전통 3계층 테스트베드 설계](spec-testbed-vm-3tier.md)(이하 "설계")와 [SMS 에이전트만 쓰는 고객사 테스트베드 설계](spec-testbed-sms-only.md)(이하 "S 문서")다. 코드는 저장소 `civil-petition/` 하나이고, 테스트베드별 값은 `civil-petition/deploy/inventory/t.json`, `s.json` 둘뿐이다. 이 runbook 은 T 를 기준으로 적고 S 에서 다른 단계는 §14 한 곳에 모아 적는다.

**이 runbook 의 모든 단계는 적용 에이전트가 지휘 세션의 지시로 한다.** 66 에 닿는 단계(망 파일, VM 생성, 이름 바꾸기, 스냅숏)는 테스트베드 잠금과 녹화 정지 창 아래에서만 한다(설계 §11). 시각은 KST 로 적는다.

## 1. 결론

| 질문 | 답 |
|---|---|
| 무엇을 하나 | 66 망 파일 하나와 VM 6대를 더하고, 서버마다 묶음 하나로 설치한 뒤 부하를 켠다 |
| 순서 | 비밀값 파일 → 66 망 → VM 생성 → 라우터 → DB → WAS 두 대 → 웹 → 부하기 → Proxmox 이름 바꾸기 → 점검 → 부하 시작 → 24시간 판정 → 규모 축 → 스냅숏 |
| 시간 | 설치 약 2시간(DB 시드 포함), 평시 판정 24시간, 규모 축 30분 |
| 66 자원 | vCPU 14, 메모리 22GB, 디스크 256GB(thin). 할당 26 → 40 vCPU(48 스레드), 메모리 여유 약 183GB → 약 161GB |
| 되돌리기 | §10. 사람 승인 뒤 사람이 66 에서 직접 |

## 2. 무엇이 어디에 있나

| 경로 | 내용 |
|---|---|
| `civil-petition/petition-web/` | WAR 소스(Spring Boot 3.4, 독립 Tomcat 10.1 배포, JNDI 데이터소스). `mvn -B package` 로 `petition-web/target/petition.war` |
| `civil-petition/db/schema.sql`, `seed.sql` | 스키마와 결정적 시드(민원 200만, 처리 이력 약 450만, 사용자 5만, 부서 300. 곧 정상 상태 꼴, 설계 §2-3) |
| `civil-petition/loadgen/` | k6 스크립트와 진입 스크립트(하루 모양은 기존 도메인과 같은 표) |
| `civil-petition/deploy/inventory/` | 테스트베드별 값(주소, 이름, 도메인 값, 켜기 값, 비밀값 파일 경로) |
| `civil-petition/deploy/render.py` | 인벤토리 → 서버별 묶음, 66 망 파일 |
| `civil-petition/deploy/templates/` | 설정 틀(주소와 이름을 쓰지 않는다) |
| `civil-petition/deploy/steps/`, `install-host.sh` | VM 안 설치 단계 |
| `civil-petition/deploy/apply.sh` | 묶음을 만들어 관리망으로 보내고 설치 |
| `civil-petition/deploy/provision/plan.py` | 66 Proxmox 명령을 찍기만 한다(실행 안 함) |
| `civil-petition/deploy/router/ifdiscards.py` | 라우터 ifOutDiscards 도우미(GT0 결정 4) |
| `civil-petition/deploy/tools/` | 평시 판정(`stability_check.py`, `host-facts.sh`, `db-facts.sh`), 규모 축 판정(`scale_verdict.py`, `cpu-sample.sh`), 라우터 큐 버림 실기 점검, 적용 전 rsyslog 설정 확인(`rsyslog-check.sh`), T 와 S 짝 서버의 패키지 판 대조(`pair_packages.py`, §14) |

## 3. 비밀값 파일 (적용 단계에서 적용 에이전트가 만든다)

지금은 하나도 없다. 값은 화면에 내지 않는다(아래 명령은 값을 출력하지 않는다). 모든 파일은 `~/.config/testbed/` 아래 0600, 디렉터리는 0700. 인벤토리는 경로만 적는다. 개인 키는 만든 호스트 밖으로 복사하지 않는다.

| 파일(경로) | 권한 | 만드는 명령 | 쓰는 곳 |
|---|---|---|---|
| tb-ops `/root/.ssh/t4-executor`(개인 키) → 적용 호스트 `~/.config/testbed/t4-executor.pub`(공개 키) | 개인 0600, 공개 0600 | tb-ops: `ssh-keygen -q -t ed25519 -N '' -C opsjob -f /root/.ssh/t4-executor`, 공개 키만 `install -m 0600` 으로 복사 | 실행기 계정 `authorized_keys`(러너가 쓰는 키) |
| `~/.config/testbed/t4-operator.pub` | 0600 | 적용 호스트의 운영자 개인 키(예: 104 `~/.ssh/id_ed25519`)의 공개 키를 `install -m 0600 ~/.ssh/id_ed25519.pub ~/.config/testbed/t4-operator.pub` | cloud-init 사용자(운영자 계정), 66 에 복사해 `plan.py --sshkeys` |
| `~/.config/testbed/t4-petition-db` | 0600 | `(umask 077; tr -dc A-Za-z0-9 </dev/urandom \| head -c 24 > ~/.config/testbed/t4-petition-db)` | DB 앱 계정, Tomcat JNDI. 영문, 숫자 16자 이상이어야 설치가 받는다 |
| `~/.config/testbed/t4-snmp-community` | 0600 | `(umask 077; tr -dc A-Za-z0-9 </dev/urandom \| head -c 20 > ~/.config/testbed/t4-snmp-community)` | 라우터 snmpd 와 trap, 119 NMS 등록(T3) |

확인은 값이 아니라 크기와 권한만 본다: `stat -c '%a %s %n' ~/.config/testbed/t4-*`.
S 는 §14 의 차례 1.

## 4. 66 망 (잠금, 녹화 정지 창)

전제: T0 의 WireGuard 적용(66 `wg0`, 119 `wg0`)이 이 파일과 따로 있다. `wg0` 인터페이스, `wg0` 의 FORWARD 허용과 거절(체인 TBWG-FWD), MSS 클램프는 T0 의 터널 스크립트가 터널과 함께 걸고 지운다(testbed-services `docs/runbook-testbed-tunnel.md` §3). 이 파일에는 `wg0` 가 나오지 않는다. 대신 터널이 내려가 있을 때 VM 의 관제 주소 행 보고가 사내망 NAT 로 새지 않게 `-d 10.250.0.0/30 -o vmbr0.200 DROP` 을 대역마다 둔다. 66 의 업무망 경로 3개는 T0 가 만들지 않으므로 이 파일이 둔다.

```
python3 civil-petition/deploy/render.py --inventory civil-petition/deploy/inventory/t.json --hypervisor /tmp/t4-hv
# /tmp/t4-hv/etc/network/interfaces.d/t4-net        브리지 5개(vmbr7~11), 업무망 경로 3개, MASQUERADE 4, 러너 SNAT 1,
#                                                   브리지마다 자기 훅(FORWARD 들고 남, 주소 있는 브리지는 INPUT),
#                                                   브리지마다 IPv6 끔(disable-ipv6 yes)과 그 확인(post-up)
# /tmp/t4-hv/etc/network/t4-net.rules               전용 체인 T4-FWD, T4-IN 의 선언과 규칙 전부(iptables-restore 꼴)
# /tmp/t4-hv/etc/chrony/conf.d/t4-net.conf          allow 192.168.127.0/24 (VM 이 66 시간을 따른다)
# /tmp/t4-hv/etc/modules-load.d/t4-net-qdisc.conf   sch_netem, sch_tbf, sch_prio, cls_flower
python3 civil-petition/deploy/render.py --inventory .../t.json --hypervisor-commands up     # ifup vmbr7 vmbr8 vmbr9 vmbr10 vmbr11
python3 civil-petition/deploy/render.py --inventory .../t.json --hypervisor-commands down   # ifdown vmbr11 vmbr10 vmbr9 vmbr8 vmbr7
python3 civil-petition/deploy/render.py --inventory .../t.json --hypervisor-commands ipv6-state   # 브리지마다 IPv6 상태 한 줄을 찍는 명령
```

**브리지 IPv6 는 끈다.** 66 의 sshd(`[::]:22`), pveproxy(`*:8006`)는 IPv6 로도 듣고 ip6tables 는 비어 있다. 아래 INPUT, FORWARD 격리는 IPv4 만 막으므로, 브리지에 IPv6 링크 로컬 주소가 있으면 VM 이 그 주소로 66 관리면에 닿는다(11-18 ap-t2 적용 중 발견). 그래서 브리지마다 ifupdown2 속성 `disable-ipv6 yes` 를 둔다. 66 의 ifupdown2(3.3.0-1+pmx12)는 이 값을 브리지를 만든 뒤, 관리상 올리기 전(pre-up 의 address 애드온)에 걸므로 주소가 한 번도 생기지 않는다. 내렸다 올려도(ifdown 은 브리지를 지우고 ifup 이 다시 만든다), 재부팅 뒤에도 같다. 그 뒤 post-up 한 줄이 `disable_ipv6=1` 이고 IPv6 주소가 0 인지 보고, 아니면 그 브리지를 내린다(체인 훅과 같은 fail closed). 기존 vmbr0, vmbr0.200, vmbr1 과 전역 값(`all`, `default`)은 건드리지 않는다. **66 에서 `net.ipv6.conf.all.disable_ipv6` 를 쓰지 않는다**(손 `sysctl -w` 든 sysctl.d 파일이든). 커널은 `all` 에 쓴 값을 모든 인터페이스에 퍼뜨려 이 브리지들의 IPv6 가 다시 켜지고, post-up 확인은 다시 돌지 않아 아무도 모른다. `all` 을 만졌거나 의심되면 `ipv6-state` 명령 출력을 다시 떠서 브리지마다 `1 0` 인지 본다.

**새로 만드는 길의 확인(재부팅 뒤, ifdown 뒤 ifup, S 첫 적용).** 속성의 본뜻(브리지를 새로 만들 때 올리기 전에 꺼서 주소가 한 번도 생기지 않음)은 손 sysctl 이 없는 새 브리지에서만 보인다. 66 을 재부팅했거나 이 파일의 브리지를 새로 만든 뒤에는: `ipv6-state` 명령 출력이 브리지마다 `<이름> 1 0 <MAC>`, `ip -br link show <브리지>` 가 UP, 그리고 위 3 의 검사기가 `PASS up`. 브리지가 DOWN 이면 post-up 확인이 내린 것이니(아래 문단) `journalctl -u networking` 의 `post-up cmd` 경고를 본다.

**`ifreload -a` 를 쓰지 않는다.** 66 의 ifupdown2 는 reload 때 모든 auto 인터페이스의 post-up 을 다시 돌려, 확인 없는 `iptables -A` 로 된 기존 `tb-nat` 의 122 MASQUERADE 와 8091 DNAT 를 한 벌씩 더 만든다(리뷰 rv-t2 지적 1, 66 ifupdown2 3.3.0 소스). 이 테스트베드 브리지 이름만 `ifup`, `ifdown` 으로 다룬다.

체인은 어느 브리지가 먼저 올라오든 없을 때만 규칙 파일로 한 번에 만들고, 브리지마다 자기 훅만 걸고 지운다. 체인은 훅이 하나도 남지 않을 때만 비우고 지운다. 그래서 관리 브리지 하나만 내렸다 올려도 업무 브리지의 격리(122 와 123~126 사이, 119 실주소, 10.250 누수)는 그대로다. 규칙을 고쳐 다시 넣을 때는 `iptables-restore --noflush /etc/network/t4-net.rules` 한 번(두 체인을 통째로 바꾸고 훅은 그대로).

**T0 와 같은 정비 창에서 적용할 때의 순서와 기준 시점.** 검사기(`hv_iptables_check.py`)는 기준과 확인 사이에 끼어든 다른 iptables 변경을 "이 테스트베드 몫이 아님" 으로 센다(T0 의 wg0, TBWG 줄이 들어 있으면 그 사실을 따로 알린다). 그래서 둘을 겹치지 않게 차례로 한다.

| 차례 | 할 일 | 기준과 확인 |
|---|---|---|
| 1 | T0 터널 적용(T0 runbook) | T0 의 검사(T0 몫) |
| 2 | T2 기준 뜨기 | **T0 적용이 끝난 뒤** `iptables-save > /root/t4-net.before` |
| 3 | T2 적용(아래 1~3) | 직후 `t4-net.after`, `--mode up` |
| 되돌리기 1 | T2 되돌리기(아래 4) | 직후 `t4-net.rollback`, `--mode down`(기준은 2 의 before) |
| 되돌리기 2 | T0 되돌리기 | T0 의 검사 |

T2 만 적용하는 창이면 2 를 적용 직전에 뜬다. 되돌리기는 늘 T2 가 먼저다(T0 를 먼저 되돌리면 T2 의 down 확인이 T0 줄 차이로 실패한다).

브리지는 격리 없이 올라오지 않는다: 규칙 파일이 없거나 `iptables-restore` 나 훅 걸기가 실패하면 post-up 이 그 브리지를 내린다(재부팅 뒤 규칙 파일을 잃은 경우 포함). **`ifup` 의 종료 코드는 그래도 0 이다.** 66 ifupdown2 는 post-up 명령 실패를 `warning: <브리지>: post-up cmd ... failed` 로만 남기고 다음 명령으로 간다(`addons/usercmds.py`, 재부팅 때 `networking.service` 도 성공으로 끝남). 그래서 판정은 종료 코드가 아니라 검사기(`PASS up`)와 `ip -br link show <브리지>` 의 UP 으로 한다. 그때는 `/etc/network/t4-net.rules` 를 다시 렌더해 놓고 그 브리지를 `ifup` 한다. IPv6 가 꺼지지 않았을 때도 같다(stderr `<브리지>: IPv6 가 꺼지지 않아 내림`, 종료 코드 0). 그때는 망 파일에 `disable-ipv6 yes` 가 있는지, ifupdown2 가 그 속성을 아는지(`ifquery --check <브리지>` 의 `disable-ipv6` 줄)를 본다.

66 에서(파일 넷을 같은 경로로 놓은 뒤):

1. 사전 확인: `ip -br link | grep -E 'vmbr(7|8|9|10|11)'` 빈 출력, `iptables-save > /root/t4-net.before`(적용 전 기준, T0 와 같은 창이면 T0 적용 뒤), chrony 의 `confdir /etc/chrony/conf.d` 있음(11-16 리뷰 조회로 있음).
2. `ifup vmbr7 vmbr8 vmbr9 vmbr10 vmbr11`, `systemctl restart chrony`, `modprobe` 넷.
3. 확인(설계 §10 T2 "기존 테스트베드 영향 없음"):
   - `iptables-save > /root/t4-net.after`, `--hypervisor-commands ipv6-state` 가 찍은 명령을 66 에서 돌려 `/root/t4-net.ipv6` 에 받는다. 셋을 가져와 `python3 civil-petition/deploy/tools/hv_iptables_check.py --inventory .../t.json --mode up --before t4-net.before --after t4-net.after --ipv6-state t4-net.ipv6` 가 `PASS up`(지워진 줄 0, 늘어난 줄은 전용 체인과 MASQUERADE 4, SNAT 1 뿐, 같은 줄 두 벌 0, 브리지 5개 모두 `disable_ipv6=1` 과 IPv6 주소 0). `--ipv6-state` 없이는 검사기가 up 을 거절한다. PASS 와 함께 찍히는 `IPV6` 줄의 링크 로컬 주소는 그 순간 브리지 MAC 으로 셈한 참고값이다(브리지 MAC 은 첫 포트를 따라 바뀐다, §7 관리망 격리 (3)).
   - `iptables -t nat -S | grep -c 192.168.122.0/24` 가 1.
   - `iptables -S FORWARD` 정책 ACCEPT 그대로, 앞쪽에 T4-FWD 로 가는 줄 10개(브리지 5개의 들고 남).
   - 러너 API: 104 에서 `curl -s -o /dev/null -w '%{http_code}' http://192.168.200.66:8091/` 가 200, tb-ops 에서 `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8091/` 가 200. tb-ops 에서 192.168.200.66:8091 로 묻는 길은 T2 전에도 안 되는 길이라 판정에 쓰지 않는다(66 의 8091 DNAT 는 `-i vmbr0.200` 에만 걸려 있고 66 자신은 8091 을 듣지 않아 vmbr1 에서 오면 거절된다, 11-18 ap-t2 확인).
   - 사내망 핑, 기존 VM 6대의 바깥 통신.
4. 되돌리기(VM 을 지운 뒤): **파일을 지우기 전에** `ifdown vmbr11 vmbr10 vmbr9 vmbr8 vmbr7`(pre-down 이 훅, NAT, 경로를 지우고 마지막 훅이 빠질 때 체인도 지운다). 그 다음 `rm` 파일 넷, `systemctl restart chrony`. 끝으로 `iptables-save > /root/t4-net.rollback` 와 `hv_iptables_check.py --mode down --before t4-net.before --after t4-net.rollback` 가 `PASS down`.

**IPv6 끄기가 없던 판으로 이미 브리지를 올린 66 에 이 판을 놓을 때.** 파일 넷을 새로 렌더해 같은 경로에 놓고 `ifup vmbr7 vmbr8 vmbr9 vmbr10 vmbr11` 을 한 번 더 돈다(post-up 은 다시 돌아도 한 벌, `bridge-ports-condone-regex` 기본값이 VM 의 tap 포트를 떼지 않는다). 손 sysctl 이 없으면 address 애드온이 `disable_ipv6=1` 을 써 이미 붙은 링크 로컬이 지워진다. 그 뒤 위 3 의 확인(기준은 처음의 `t4-net.before`)을 다시 한다. **손으로 건 `sysctl -w net.ipv6.conf.<브리지>.disable_ipv6=1` 이 이미 1 이면 이번 `ifup` 은 속성 동작을 증명하지 않는다**: address 애드온은 지금 값과 설정 값이 같으면 아무것도 쓰지 않으므로(66 `addons/address.py` 1182~1185행) `PASS up` 은 손으로 건 값을 다시 볼 뿐이고, `ifquery --check <브리지>` 의 `disable-ipv6` pass 는 "ifupdown2 가 이 속성을 안다" 까지만 보인다. 손 sysctl 은 같은 값이라 그대로 두어도 되고, 재부팅이나 ifdown, ifup 뒤에는 망 파일의 속성이 같은 값을 건다. VM 이 붙은 뒤에는 ifdown 이 브리지를 지워 tap 이 떨어지므로 ifdown, ifup 으로 확인하지 않는다. 새로 만드는 길을 66 에서 처음 보는 것은 **S 첫 적용**(`ifup vmbr12 vmbr13 vmbr14` 뒤 S 의 `--ipv6-state` 가 `PASS up`, 손 sysctl 을 걸지 않고 판정) 또는 66 재부팅 뒤다(위 "새로 만드는 길의 확인").

S 는 §14 의 차례 2.

## 5. VM 생성

```
python3 civil-petition/deploy/provision/plan.py --inventory .../t.json --phase precheck   # 66 에서 읽기 확인
scp ~/.config/testbed/t4-operator.pub root@192.168.200.66:/root/t4-operator.pub
python3 civil-petition/deploy/provision/plan.py --inventory .../t.json --phase create --sshkeys /root/t4-operator.pub
```

`create` 는 Proxmox 이름을 **게스트 호스트 이름**(rt-core01, web01 ...)으로 복제한다. cloud-init 이 Proxmox 이름을 게스트 호스트 이름으로 쓰기 때문에 처음부터 t4-* 로 만들면 게스트에 그 이름이 남는다(원칙 8). Proxmox 이름은 설치가 cloud-init 을 끈 뒤 `--phase rename` 으로 t4-* 로 바꾼다. 출력은 사람이 읽고 66 에 넘긴다(`plan.py` 는 66 에 접속하지 않는다).

확인: `qm list` 에 201~206 Running, 크기는 설계 §2-2 와 같다(vCPU 14, 메모리 22GB, 디스크 256GB). 각 VM 관리 주소로 66 에서 `ssh sysop@192.168.127.x hostname`.

NIC 이름: 새 VM 안의 NIC 이름은 **eth0, eth1 ...** 이다. Proxmox cloud-init 이 NIC 를 MAC 으로 맞춰 `set-name: eth0` 을 쓰기 때문이다(커널 예측 이름은 ens18 ~ ens22). 인벤토리와 설치 코드는 ens18 ~ 을 쓰고, 이름은 §6 의 network 단계가 바꾼다. 여기서는 각 VM `ip -br link` 가 eth0 부터 NIC 수만큼이고, 그 MAC 이 66 `qm config <vmid> | grep ^net` 의 netN MAC(대소문자 무시)과 같은 번호끼리 같은지만 본다. netN 과 ipconfigN 을 같은 번호로 주므로 인벤토리 주소를 가진 NIC 가 그 netN 이다.

첫 접속 호스트 키: `apply.sh` 는 이 테스트베드 전용 `~/.ssh/known_hosts_<도메인 값>` 에 `StrictHostKeyChecking=accept-new` 로 받아 둔다. VM 을 지우고 다시 만들었으면 먼저 `ssh-keygen -f ~/.ssh/known_hosts_civil-petition -R 192.168.127.x` 로 옛 키를 지운다. 적용 때 `ssh sysop@... id -u` 가 1000 인지 본다(운영자 uid 가정).

## 6. 서버 설치 (순서가 중요하다)

**적용 전 점검: rsyslog 설정(104, docker).** 서버 설치 전에, 그리고 설치에 쓰는 커밋을 옮길 때마다 저장소 뿌리에서 돌린다.

```
flock ~/dev/testbed-ops/v4/locks/heavy systemd-run --user --scope -q -p MemoryMax=4G -- civil-petition/deploy/tools/rsyslog-check.sh
```

다이제스트로 고정한 일회 `ubuntu:24.04` 컨테이너에 apt 로 rsyslog 를 받아(대상 VM 과 같은 패키지. `RSYSLOG_CHECK_VERSION` 을 주면 그 꼬리 판으로 고정) T, S 모든 서버의 렌더한 rsyslog 설정을 `rsyslogd -N1 -d` 로 읽는다. 오류 없음, 놓은 `rsyslog.d` 파일을 파서가 실제로 읽음, 읽는 파일과 포함 대상이 모두 `/etc/rsyslog.conf`, `/etc/rsyslog.d/` 안(Ubuntu rsyslogd AppArmor 프로필의 읽기 범위를 경로로 흉내 냄)을 본다. 이어 rsyslog 를 띄워 첫 규칙에 실행기 줄(계정 이름이나 uid 가 줄 끝에 오는 줄, 실행기 uid 로 보낸 줄 포함)과 아닌 줄을 보내 실행기 줄은 `/var/log/opsjobs.log` 에만, 아닌 줄은 syslog 나 auth.log 에만 가는지 본다. 원격 전달 파일은 읽기 검사만 하고 띄울 때는 빼서 검사 줄이 관제 서버로 가지 않는다. `CHECK ...|t` 줄이 모두 t 이고 끝 줄이 `failed=0`(지금 인벤토리 T 6대, S 5대로 `checks=264`) 이면 통과다. 첫 줄의 rsyslog 꼬리 판을 대상 VM 의 `dpkg-query -W rsyslog` 와 견준다. 기본 단위 시험은 큰따옴표 문자열 안의 맨 `$`(rsyslog 가 설정 전체를 거절한다. `\$` 로 쓴다) 같은 꼴만 본다. 컨테이너 안에서 rsyslog 를 받으므로 바깥 길이 있어야 하고, 끝에 컨테이너를 지운다.

이 점검이 대상 VM 과 다른 점과 그것을 보는 곳: (1) 컨테이너 커널에는 AppArmor 가 없다. 프로필 범위는 경로로 흉내 내고, `/proc` 거부 조각은 패키지 rsyslogd 프로필에 포함해 파싱되는지만 본다(`apparmor-fragment`, `apparmor_parser -QTK` 와 `-p`). 실제 거부는 설치 단계의 읽기 확인과 재시작 뒤 `/proc` 거부 감사 0 확인(아래), `verify` 의 `rsyslog-no-apparmor-denial`, `rsyslog-no-proc-audit` 이 본다. (2) 줄이 journald 를 거치지 않고 `/dev/log` 로 바로 들어온다. VM 의 길(journald 가 넘겨 주는 자격 증명의 uid)은 `syslog` 단계의 실행기 uid 줄 확인과 §7 이 본다. (3) VM 의 `rsyslog.d` 에만 있는 파일(`20-ufw.conf`, `21-cloudinit.conf`, WAS 의 tomcat10 파일)은 없다. 그 파일과 함께 읽는 검사는 설치 단계의 사본 검사가 VM 에서 한다.

WAR 는 한 번 빌드해 T 와 S 가 같은 파일을 쓴다(`project.build.outputTimestamp` 로 같은 커밋이면 같은 체크섬). k6 는 tb-runner 의 `/usr/local/bin/k6`(v0.57.0, md5 c7e01ff21ecd3a2f2c43362a285a5906)를 복사해 쓴다.

```
cd civil-petition && mvn -B package            # 104 무거운 잠금 아래
I=deploy/inventory/t.json
deploy/apply.sh --inventory $I --host rt-core01                     # 1. 라우터(서버의 바깥 통신 길)
deploy/apply.sh --inventory $I --host db01                          # 2. DB, 스키마, 시드(시드 수십 분)
deploy/apply.sh --inventory $I --host was01 --host was02 --war petition-web/target/petition.war
deploy/apply.sh --inventory $I --host web01
deploy/apply.sh --inventory $I --host loadgen --k6 <k6 바이너리>      # 설치만, 부하는 켜지 않는다
```

`deploy/apply.sh` 는 저장소에서 실행 비트를 가진다(이 고침 전 체크아웃에서 `Permission denied` 이면 `bash deploy/apply.sh`). 각 서버는 `verify-host → os-base → network → accounts → time → syslog → syslog-forward → kernel-modules → firewall → lldpd → (역할) → sms-agent(웹, WAS, DB 만, 관제 서버 등록 창에서, §11) → verify` 를 돈다. 등록 창 전에는 `--skip-steps sms-agent` 로 뺀다(서버마다 묶음의 단계 목록에서 그 단계만 빠진다. `--steps` 와 함께 쓰지 않는다). `verify` 의 CHECK 줄이 모두 PASS 여야 끝난다(NIC 이름은 `nic-names`, `no-network-rollback-pending`). 한 단계만 다시 돌릴 때는 `--steps "web verify"`. `--dry-run` 은 묶음 목록과 명령만 찍는다.

**패키지 색인 시각.** `apply.sh` 는 `t.json` 의 서버별 `apt_snapshot`(처음 apt 설치 때의 Ubuntu snapshot 색인 시각, UTC, §14-3-1 과 같은 값)을 묶음 값에 넣고, 설치 단계 `os-base` 는 그 시각 색인으로 받고 깐다. T 서버를 다시 깔 때도 같은 시각 색인이라 의존 패키지까지 처음 판과 같다(S 의 쌍 조건 2 를 지킨다). 값이 없는 서버는 보내지 않는다. `os-base` 는 쓴 시각을 `/var/lib/petition-deploy/apt-snapshot` 에 남기고, 다음에 다른 시각이나 시각 없이 돌면 apt 앞에서 멈춘다. T 서버는 이 기록 없이 깔렸으므로 처음 다시 돌 때 기록이 생긴다. 스냅숏 색인을 못 받았을 때의 멈춤과 대응은 §14-3-1.

`syslog`, `syslog-forward` 단계는 새 rsyslog 설정을 먼저 검사 사본에서 본다. 사본은 `/etc/rsyslog.d/.check-<pid>/` 에 둔다(Ubuntu 의 rsyslogd AppArmor 프로필이 설정으로 읽게 두는 곳은 `/etc/rsyslog.conf` 와 `/etc/rsyslog.d/**` 뿐이라 `/tmp` 사본은 `Permission denied` 로 막힌다. 숨은 하위 디렉터리라 `*.conf` 포함에 들지 않는다). 지금 `rsyslog.conf`, `rsyslog.d` 의 `*.conf`, `rsyslog.d/remote` 의 `*.conf` 위에 새 파일을 놓고 포함 경로를 사본으로 바꿔 `rsyslogd -N1 -d` 로 읽은 뒤, 오류가 없고 이 단계의 rsyslog 파일을 파서가 모두 실제로 읽었을 때만 `/etc` 에 놓는다(`include(... mode="optional")` 는 AppArmor 가 막아도 오류가 아니므로 읽었는지를 따로 본다). 사본 검사가 실패하면 `/etc` 의 설정을 바꾸지 않고 `rsyslog 설정 검사(놓기 전, 단계 <단계>)` 로 멈춘다. 놓기나 놓은 뒤 진짜 설정 검사가 실패하면 그 단계가 놓은 파일을 앞 내용으로 되돌리고(없던 파일은 지운다. 되돌리지 못한 파일은 경로를 적는다) 멈춘다. 어느 쪽이든 rsyslog 를 재시작하지 않으므로 돌던 rsyslog 는 앞 설정 그대로다. 사본은 끝나면 지우고, 끊겨 남은 `.check-*` 는 다음 실행이 처음에 지운다.

원격 전달 설정은 `/etc/rsyslog.d/remote/10-forward.conf` 에 놓이고 `rsyslog.conf` 끝의 `include(file="/etc/rsyslog.d/remote/*.conf")` 가 모든 로컬 규칙 뒤에 읽는다(설계 §2-4). 옛 자리 `/etc/rsyslog.remote.d/` 는 AppArmor 범위 밖이라 rsyslog 가 읽지 못했다. `syslog` 단계가 비어 있으면 지운다. `syslog` 단계는 원격 전달이 꺼진 첫 설치에서 실행기 계정으로 한 줄(`setpriv ... logger`)을 보내 journald 를 거친 줄이 `/var/log/opsjobs.log` 에만 있고 syslog, auth.log 에는 없는지 본다(아니면 실패). 전달을 손으로 끄기: `sudo rm /etc/rsyslog.d/remote/10-forward.conf && sudo systemctl restart rsyslog`(다시 켤 때는 `--steps "syslog-forward verify"`).

`syslog` 단계는 rsyslog 설정을 놓기 전에 AppArmor 조각 `/etc/apparmor.d/rsyslog.d/annotate-proc`(rsyslogd 프로필의 `include if exists <rsyslog.d>` 자리)를 놓고 `apparmor_parser -r /etc/apparmor.d/usr.sbin.rsyslogd` 로 프로필을 다시 읽는다. 로컬 소켓 주석(`SysSock.Annotate`)이 보낸 프로세스의 `/proc/<pid>/comm`, `cmdline`, `exe` 를 읽으려다 거부될 때 줄마다 감사 기록(그리고 119 로 가는 커널 줄)이 남지 않게, 그 읽기를 감사 없이 거부하는 deny 규칙만 둔다(허용 범위를 넓히지 않는다). 다시 읽기가 실패하면 조각을 앞 상태로 되돌리고 프로필을 한 번 더 읽은 뒤 `AppArmor 프로필 다시 읽기 실패(단계 syslog)` 로 멈춘다(그때 rsyslog 설정은 아직 놓이지 않았다). 재시작 뒤 rsyslog 가 선 이후 `profile="rsyslogd"` 의 `/proc` 또는 ptrace 거부 줄이 하나라도 있으면 `rsyslogd 의 /proc 읽기 거부가 감사됨` 으로 멈춘다. 조각을 손으로 빼기: `sudo rm /etc/apparmor.d/rsyslog.d/annotate-proc && sudo apparmor_parser -r /etc/apparmor.d/usr.sbin.rsyslogd`.

### 6-1. NIC 이름 바꾸기(network 단계)와 관리망

`verify-host` 는 NIC 를 이름이 아니라 인벤토리 주소로 찾는다(처음엔 eth0 ~ 이라도 통과하고 `nic ens18 = eth0 <MAC>` 줄을 찍는다). `os-base` 가 cloud-init 을 끈다(`/etc/cloud/cloud-init.disabled`, 망 설정 `config: disabled`). 그래서 다음 부팅에 cloud-init 이 eth 이름과 자기 망 설정을 되살리지 않는다. `network` 는 이 둘이 없으면 아무것도 바꾸지 않고 멈춘다.

`network` 단계 순서:

0. 앞 실행의 되돌림 타이머가 기다리는 중이거나 되돌림이 도는 중이거나 실패한 채면 아무것도 바꾸지 않고 멈춘다(실패면 `journalctl -u netplan-rollback` 을 보고 `systemctl reset-failed netplan-rollback.service`).
1. 인벤토리 NIC 마다 지금 그 주소를 가진 장치의 MAC 을 `/var/lib/petition-deploy/nic-macs` 에 적는다. 이미 적힌 MAC 과 다르면 멈춘다.
2. 지금 `/etc/netplan/*.yaml` 사본을 `/var/lib/petition-deploy/netplan-before/` 에 둔다. 처음 한 번은 cloud-init 설정을 `netplan-cloud-init/` 에도 남긴다.
3. 되돌림 타이머 `netplan-rollback.timer` 를 건다(300초 뒤 `/usr/local/sbin/netplan-rollback` 이 사본으로 되돌리고 `netplan apply`).
4. `/etc/netplan/01-host.yaml`(NIC 마다 `match: macaddress` 와 `set-name: ens18 ...`)을 놓고 `50-cloud-init.yaml` 을 지운 뒤 `netplan generate` 로 먼저 시험한다.
5. `netplan apply` 를 세션과 떨어진 유닛 `netplan-switch` 로 돌린다(120초 넘으면 끊는다. 적용 120 + 확인 60 이 타이머 300 안에 들게). 이름이 바뀌는 NIC 는 netplan 이 잠깐 내렸다 올린다(관리 NIC 포함, 몇 초). 주소는 같아 SSH 세션은 보통 이어진다.
6. 60초 안에 확인: NIC 마다 인벤토리 이름, 적어 둔 MAC, 인벤토리 주소. 인벤토리에 없는 물리 NIC 없음. 관리 NIC 에 기본 경로 없음. 관리 NIC 로 66 관리 주소(T 192.168.127.1, S 192.168.133.1)가 ARP 에 답함(66 은 VM 의 핑에 답하지 않으므로 이웃 표로 본다).
7. 타이머가 아직 기다리는 중일 때만 끄고 확정한다(`network ok: eth0->ens18 ...` 줄). 그 사이 발화했으면 `network ok` 를 내지 않고 실패한다. 확인이 안 되면 바로 사본으로 되돌리고 실패한다(`사본으로 되돌림`). 세션이 끊겨 6, 7 에 닿지 못하면 300초 뒤 타이머가 되돌린다. 어느 쪽이든 관리 접속은 cloud-init 설정(eth 이름)으로 돌아온다.

첫 서버는 망 단계까지만 먼저 돌리고 바깥에서 본다:

```
deploy/apply.sh --inventory $I --host loadgen --k6 <k6 바이너리> --steps "verify-host os-base network"
ssh -o UserKnownHostsFile=~/.ssh/known_hosts_civil-petition -J root@192.168.200.66 sysop@192.168.127.10 'ip -br link; cat /var/lib/petition-deploy/nic-macs; systemctl is-active netplan-rollback.timer'
```

| 확인 | 기대 |
|---|---|
| 새 SSH 세션(66 을 거쳐 관리 주소) | 붙는다 |
| `ip -br link` | ens18 부터 NIC 수만큼, eth 이름 없음 |
| `nic-macs` | 66 `qm config <vmid>` 의 netN MAC 과 같은 번호끼리 같음 |
| `systemctl is-active netplan-rollback.timer` | `inactive` |

그다음 같은 서버를 단계 없이 다시 돌린다(망 단계는 다시 돌아도 이름을 바꾸지 않는다). 나머지 서버는 순서대로 그냥 돌린다.

서버마다 MAC 대조: 66 에서 `plan.py --inventory .../t.json --phase nics` 출력을 `bash -s` 로 돌리면 `<호스트> <NIC 이름> <주소> <MAC>` 이 인벤토리 NIC 순서로 나온다(읽기만). 각 서버 설치 출력의 `nic <NIC 이름> = <장치> <MAC>` 줄과 같은 NIC 이름끼리 MAC 이 같아야 한다. VM 을 다시 만든 뒤에도 같은 대조를 한다.

**NIC 이름에 기대는 단계(firewall, lldpd, router)는 첫 줄에서 이름을 본다.** 이름이 인벤토리와 다르면(network 앞, 또는 손으로 cloud-init 설정으로 되돌린 뒤) 아무것도 바꾸지 않고 `NIC 이름이 인벤토리와 다름(network 단계를 먼저)` 으로 멈춘다. eth 이름 위에서 이 단계들이 돌면 라우터 보호 표(`iifname != "ens22" ... drop`)가 66 → 관리 SSH 를 막고 nftables 는 부팅 때도 올라와 재부팅으로 풀리지 않는다. 서버 보호 표는 관리 NIC 에 걸리지 않아 보호가 조용히 사라진다. 그래서 `--steps` 로 부분만 돌릴 때도 이름이 바뀐 서버에서만 이 단계들을 돌린다.

세션이 network 단계에서 끊겼으면: VM 을 재부팅하지 말고 5분 기다린 뒤 다시 접속한다(타이머가 cloud-init 설정으로 되돌렸다. 타이머는 일시 유닛이라 재부팅하면 사라진다). `journalctl -u netplan-switch -u netplan-rollback` 로 무엇이 있었는지 보고 `--steps "verify-host network"` 로 다시 돈다. 5분 뒤에도 닿지 않으면 66 에서 `qm reboot <vmid>`(디스크의 netplan 으로 부팅 때 망이 선다. 되돌림이 돌았으면 cloud-init 설정이다). 직렬 콘솔(`qm terminal`)은 있지만 운영자 계정에 비밀번호가 없어 로그인할 수 없다.

손으로 cloud-init 설정까지 되돌리기: **firewall 단계가 아직 돌지 않은 서버에서만** 한다. `cp -p /var/lib/petition-deploy/netplan-cloud-init/50-cloud-init.yaml /etc/netplan/ && rm -f /etc/netplan/01-host.yaml && netplan apply`(이름이 eth0 ~ 으로 돌아온다). cloud-init 은 꺼진 채 둔다. firewall 뒤라면 같은 세션에서 먼저 `nft delete table inet mgmtguard` 를 한 뒤에 되돌린다(라우터는 그러지 않으면 되돌리는 순간 관리 SSH 가 막힌다). 이어서 `mv /etc/nftables.d/10-mgmt-guard.nft /var/lib/petition-deploy/` 로 보호 표 파일도 옮긴다. 그러지 않으면 `qm reboot` 뒤 `nftables.service` 가 그 파일을 다시 올려 관리 SSH 를 또 막는다. 옮긴 파일은 다시 설치할 때 firewall 단계가 묶음에서 새로 놓으므로 되돌려 둘 필요가 없다. 되돌린 뒤 다시 설치할 때는 `--steps "verify-host network"` 로 이름을 먼저 바꾸고 그다음 단계 없이 전체를 돌린다(firewall 이 보호 표를 다시 놓는다).

S 는 §14 의 차례 5.

설치 뒤: `plan.py --phase rename` 출력을 66 에 넘긴다.

### 6-2. 라우터 ICMP redirect 끄기 (router 단계)

라우터는 ICMP redirect 를 보내지 않는다. 커널은 `all` 과 NIC 값 중 하나라도 1 이면 보내고 `default` 는 나중에 생기는 NIC 몫이라, 부팅 때 먼저 선 NIC 는 1 로 남는다(11-19 T 라우터: all, default 0, ens18 ~ ens22 1). T3 차례 4(APT3 §2-5)에서 하향 링크가 내려간 동안 라우터가 loadgen 에 다음 홉 66 redirect 를 보냈고, 66 의 123 → 124 DROP 에 막혀 장애가 90초 뒤에도 redirect 캐시 300초만큼 이어졌다. `router` 단계가 `/etc/sysctl.d/61-router-redirects.conf`(all, default, 인벤토리 NIC 마다 `send_redirects = 0`)를 놓고 그 값을 커널에 바로 쓴다(이미 0 인 키는 쓰지 않는다. 출력 `router send_redirects off: changed <키>` 또는 `already`). 재부팅 뒤에는 systemd-sysctl 과, NIC 가 생길 때 udev(`99-systemd.rules` 의 `systemd-sysctl --prefix=/net/ipv4/conf/$name`)가 같은 파일을 읽는다. `verify` 의 `send-redirects-off` 가 all, default, 인벤토리 NIC 와 지금 있는 모든 NIC(lo 뺌)의 0 을 본다. 포워딩, rp_filter, nftables, snmpd, lldpd 설정은 바꾸지 않는다(redirect 를 안 보낼 뿐 패킷은 그대로 다음 홉으로 나간다). 서버 쪽 `accept_redirects` 는 그대로 둔다.

이미 설치된 라우터에 반영(라우터 단계만 다시):

```
deploy/apply.sh --inventory deploy/inventory/t.json --host rt-core01 --steps "router verify"
ssh -o UserKnownHostsFile=~/.ssh/known_hosts_civil-petition -J root@192.168.200.66 sysop@192.168.127.2 \
    'sysctl -a 2>/dev/null | grep "ipv4.conf.*send_redirects"; cat /etc/sysctl.d/61-router-redirects.conf; grep OutRedirects -A1 /proc/net/snmp'
```

기대: 설치 출력에 `router send_redirects off: changed net.ipv4.conf.ens18.send_redirects ... ens22.send_redirects`(다시 돌면 `already`), `CHECK send-redirects-off PASS`, `verify ok`. 사후 확인에서 all, default, ens18 ~ ens22 가 0(lo 는 1 그대로), 파일이 있음, `OutRedirects` 가 이후 하향 링크 주입에서 늘지 않음. `router` 단계는 앞과 같이 snmpd 를 다시 띄우므로(119 로 snmpd 종료, 시작 trap 이 가고 폴링이 몇 초 빈다) 66 변경 창에서 돌리고 시각을 남긴다.

## 7. T2 완료 조건 점검 (설계 §10 T2)

| 조건 | 명령(어디서) | 기대 |
|---|---|---|
| VM 6대 크기와 주소 | 66 `qm list`, 각 VM `ip -br addr` | §2-2 표 |
| 업무망 경로 | 각 서버 `ip route get 192.168.126.11` 등 | via 라우터 .1. 66 `ip -br addr show vmbr8 vmbr9 vmbr10` 주소 0(IPv4, IPv6 모두. IPv6 는 §4 의 `PASS up` 이 브리지 5개 모두 보았다) |
| 관리망 격리 (1) | web01 `curl -m 3 --interface 192.168.124.11 http://192.168.127.31:22` | 실패 |
| 관리망 격리 (2) | web01, loadgen `ping -I ens18 -c 3 192.168.127.1`, `192.168.127.2`. 거절이 남는 곳은 핑 앞뒤로 읽는다: web01 쪽은 라우터 `nft list chain inet mgmtguard prerouting`, loadgen 쪽은 66 `iptables -nvxL T4-IN`, `iptables -nvxL T4-FWD`(읽기) | 모두 실패. web01 의 핑은 라우터 `prerouting` 의 `iifname != "ens22" ip daddr 192.168.127.0/24 counter drop` 패킷 수가 는다(이 거절이 forward 훅보다 먼저라 `forward` 의 `oifname ... counter drop` 은 늘지 않는다). loadgen 의 업무 NIC 는 기본 경로가 66(123.1)이라 라우터에 닿지 않는다. 127.1 은 66 `T4-IN` 의 `-i vmbr7 -j DROP`(vmbr7 ICMP 허용은 목적지 192.168.123.1 만), 127.2 는 `T4-FWD` 의 `-o vmbr11 -j DROP` 패킷 수가 는다 |
| 관리망 격리 (3) | IPv4: 각 VM `nc -z -w 3 192.168.127.1 22`, `8006`. IPv6: 66 에서 `--hypervisor-commands ipv6-state` 명령 출력을 지금 떠서 `hv_iptables_check.py --inventory .../t.json --mode ipv6 --ipv6-state <그 출력>` 가 `PASS ipv6`(판정의 본체). §4 의 3 의 `--mode up` 을 기준 `t4-net.before` 로 다시 돌리지 않는다(그 뒤 다른 적용, S 의 망과 add-net, 이 iptables 를 바꾸면 늘 FAIL 이다. iptables 쪽은 §4 의 3 의 `PASS up` 이 판정한다). 덧확인으로 각 VM 에서 자기 NIC 마다 `ping -6 -c 2 -w 3 -I <NIC> ff02::1` 의 응답 출발지를 66 `qm config <vmid>` 의 그 세그먼트 VM NIC MAC(EUI-64)과 맞춘다 | IPv4 연결 실패. IPv6 는 `PASS ipv6` 이고, 멀티캐스트 핑 응답 출발지가 모두 그 세그먼트 VM NIC 의 주소뿐(66 이 답하지 않음). 검사기 `IPV6` 줄의 링크 로컬은 그 순간 브리지 MAC 으로 셈한 참고값이다. 브리지 MAC 은 첫 포트(tap)를 따라 바뀌므로 그 주소로 `nc -6` 이 실패하는 것은 판정이 되지 않는다 |
| 관리망 격리 (4) | 각 VM `ping -I ens19 -c 2 192.168.230.119`, `10.250.0.1` | 실패 |
| 관리망 격리 (5) | 119(읽기) `ping -c 2 192.168.127.21` | 실패 |
| 서비스 기동 | `systemctl is-active apache2 tomcat10 postgresql@16-main`, WAS `cd /var/lib/tomcat10/webapps && sha256sum -c /var/lib/petition-deploy/war.sha256`(체크섬 파일에 파일 이름만 적혀 있어 webapps 에서 돌린다. 다른 곳에서 돌리면 "could not be read") | active, `petition.war: OK` |
| 시드 크기 | db01 `sudo -u postgres psql -Atc 'select count(*) from petition' petition` | 2,000,000 ±5% |
| 시간, 자동 갱신, APM 흔적, 커널 모듈 | 설치의 `verify` CHECK 줄 | PASS |
| rsyslog 설정을 실제로 읽음 | 설치의 `verify` 의 `rsyslog-first-rule`, `syslog-forward-matches-inventory`(파일이 아니라 `rsyslogd -N1 -d` 가 그 파일을 읽었는지), `rsyslog-no-apparmor-denial`(rsyslog 가 마지막으로 선 뒤 `profile="rsyslogd"` 의 `apparmor="DENIED"` 줄 0), `rsyslog-no-proc-audit`(그 가운데 `/proc` 읽기와 ptrace 거부 0) | PASS |
| rsyslog 첫 규칙 | 실행기 계정으로 한 번 접속, `sudo -n bash -s` 로 U8 가드 arm 하나, 연결을 닫고 1분 기다림(세션이 닫힐 때 systemd 가 `user-runtime-dir@<uid>.service` 같은 uid 줄을 낸다) → 셀 꼴은 거르기와 같은 정의에서 가져온다: `P=$(python3 civil-petition/deploy/tools/pipeline_patterns.py --account opsjob:1450)`(VM 에서 `grep -E -c "$P" /var/log/syslog /var/log/auth.log`), 119 는 `--format clickhouse` 의 출력을 `match(message, '<출력>')` 에 넣어 `syslog_local` 을 센다 | 0, `/var/log/opsjobs.log` 에 있음, 운영자 계정 sudo 한 줄은 119 에 있음 |
| 큐 버림 보고 | 라우터 `sudo civil-petition/deploy/tools/router-discards-selftest.sh ens19 192.168.124.11`(부하 켜기 전) | PASS 4줄 |
| 라우터 관제 흐름 notrack | 라우터 `sysctl -w net.netfilter.nf_conntrack_max=<지금 수 + 50>`, loadgen 에서 웹 80 으로 새 연결 수백 개, 라우터 `dmesg` 에 `table full` → 119(읽기) 라우터 상향 주소 SNMP 응답, `syslog_local` 에 그 줄. 표가 찬 동안 66 에서 라우터 관리 NIC 로 새 SSH 하나(관리 SSH 는 `mgmtguard` 에서 notrack). 끝나면 원래 값(그 새 SSH 로 되돌린다) | 셋 다 됨(SNMP 응답, 그 줄, 새 관리 SSH) |
| 가드 단독 시험 | U8 시운전 절차 2번(`v4/agent-out/U8.md`)을 라우터와 web01 에서. 2-4 의 부팅 규칙 확인은 `sudo systemd-tmpfiles --boot --remove <probe.unit 셋째 칸>` 이다(규칙이 `r!` 부팅 전용이라 `--boot` 없이는 아무것도 지우지 않는다). 그 뒤 남은 일시 타이머는 파일이 없어 disarm 이 못 찾으므로 `systemctl stop <run-r 타이머>` 로 손으로 멈춘다(실제 재부팅이면 사라지는 것). 2-3 의 "disarm 이 앞 발화 시각을 낸다" 는 바로 앞에 발화가 있었을 때만이다(arm 이 표지를 지운다) | 통과 |
| S 와 같이 쓰는 코드 | 저장소 시험 `test_civil_petition_deploy.py` 의 SharedCodeTests | OK |
| PostgreSQL 서버 로그 | §9 의 값, 24시간 동안 `wc -l /var/log/postgresql/postgresql-16-main.log` 증가와 T3 로그 감시 줄 수 | 결과에 적음 |
| DPM 흔적 없음 | 설치의 `verify` 의 `no-dpm-traces`, `ls ~/.config/testbed/ \| grep -c t4-dpm` | PASS, 0 |

66 쪽 가드(하이퍼바이저 실행기 도우미 `t4-hv-exec`)는 실행기와 함께 T4 에서 짓는다. 66 가드 단독 시험은 그때 한다.

## 8. 부하 시작과 판정

```
deploy/apply.sh --inventory $I --start-load
```

부하기는 `loadgen.service`(k6, 사용자 k6) 하나이고 관제 서버로 아무것도 보내지 않는다. 요약은 `/tmp/k6-civil-petition-live.json`(30초 창, `http_abnormal_rate`, `http_p95_ms` 포함), 5분 창 기록은 `/var/lib/k6/k6-civil-petition-windows.jsonl`(창마다 공개 민원 검색 `search`, 내 민원 목록 `my-list`, 담당자 함 `inbox` 의 p95 도 `step_p95_ms` 로 싣는다).

**부하기를 다시 띄우면 기록한다.** k6 는 유닛이 뜬 때부터 1시간씩 되풀이하므로 반복 시작 분이 그때 정해진다. `apply.sh --start-load` 는 104 의 `~/dev/testbed-ops/operator/loadgen-restarts.log` 에 스스로 한 줄을 남긴다. 손으로 다시 띄우면(`systemctl restart`, `stop` 뒤 `start`, 아래 규모 축 포함) 같은 파일에 `<UTC 시각, 예 2026-12-09T05:36:15Z> <도메인> <사유>` 한 줄을 직접 남긴다. 녹화 하네스가 그 뒤 새 분을 다시 확인하기 전까지 조회 회복 조건이 있는 민원 시나리오를 시작하지 않게 하려는 것이다.

**평시 24시간(Q3).** 시작과 끝에 서버마다 사실을 모은다.

```
# web01: host-facts.sh apache2.service / was01, was02: tomcat10.service / db01: postgresql@16-main.service / rt-core01: snmpd.service nftables.service
ssh ... 'sh -s apache2.service' < deploy/tools/host-facts.sh >> facts-before.jsonl     # 24시간 뒤 facts-after.jsonl
ssh db01 'sudo -n sh -s petition' < deploy/tools/db-facts.sh > db-before.jsonl         # 24시간 뒤 db-after.jsonl
scp loadgen:/var/lib/k6/k6-civil-petition-windows.jsonl .                              # db-after 를 뜬 뒤에 가져온다
python3 deploy/tools/stability_check.py --windows k6-civil-petition-windows.jsonl \
    --end "$(python3 -c 'import json,sys; print(json.loads(open(sys.argv[1]).read())["at"])' db-after.jsonl)" \
    --facts-before facts-before.jsonl --facts-after facts-after.jsonl \
    --db-before db-before.jsonl --db-after db-after.jsonl
```

`--end` 는 db-after 를 뜬 시각(`at`)이다. 그래야 행 수(사실 시각 기준)와 보관 배치, 창 판정이 같은 구간을 본다. db-before 는 그보다 24시간 앞(판정 구간 시작)에 뜬다. 대표 질의는 판정 구간 앞 2시간의 창도 쓰므로 부하 시작에서 26시간이 넘은 뒤에 판정한다. 그 전에 돌리면 짧게 견주지 않고 `INCOMPLETE_Q3_24H` 다. 구간마다 search 표본이 있는 5분 창이 22개보다 적으면(부하가 멈춤) 실패다.

기준(설계 값): 전체 비정상(5xx 와 응답 없음) 0.1% 이하, 5분 창의 99% 이상에서 0.5% 이하(기록이 없는 창은 못 지킨 창), 피크(KST 15~17시) p95 800ms 이하, 서비스 재시작 0, 커널 OOM 0, chrony 50ms 이하, 창 안 재부팅 없음. 정상 상태(검토 세션 Q21 답 ③): 주 표(민원, 처리 이력) 행 수가 처음과 끝에 같은 자릿수, 보관 배치가 구간 안에서 결과 `ok` 로 한 번 이상, 대표 질의(공개 민원 검색 `search`) p95 가 정확히 24시간 떨어진 같은 시계 구간, 즉 판정 구간 바로 앞 2시간과 마지막 2시간(5분 창 p95 의 중앙값)에서 10% 안(부하기가 시간별 일주기로 돌기 때문, 어느 쪽이든 창이 없으면 실패). DB 사실 파일이 없으면 실패로 센다. 밤 배치 처리 능력(검토 세션 Q24 답 조건 ①): 그날 결과 `ok` 이고 행을 옮긴 보관 배치의 실측 처리량(옮긴 행 / 걸린 시간) × 창 길이(02:20~05:00)가 설계 하루 쓰기 2.5일 몫 이상(못 재면 실패). 설계 가정 값은 `python3 deploy/tools/design_load.py`(하루 쓰기, 문턱, 창 용량, 판정 `PASS_ARCHIVE_CAPACITY`)로 본다. 판정 이름 `PASS_Q3_24H`, `FAIL_Q3_24H`, `INCOMPLETE_Q3_24H`. `db-facts.sh` 의 점검 읽기는 세션에서 느린 문장 기준을 꺼 서버 로그에 남지 않는다.

**규모 축(피크 2배 30분).** 녹화가 없는 창에서.

```
sudo systemctl stop loadgen.service                                  # loadgen
k6 run --env TARGET_RPS=60 --env DURATION=30m --env ENTRY_URL=<진입> --env PRE_ALLOCATED_VUS=80 --env MAX_VUS=200 \
    --summary-export /tmp/k6-2x.json /opt/loadgen/civil-petition/script.js
# 같은 30분 동안: 라우터, was01, was02, web01, db01 에서 cpu-sample.sh <이름> 10 180, 66 에서 cpu-sample.sh hypervisor 10 180
python3 deploy/tools/scale_verdict.py --inventory $I --summary k6-2x.json --cpu router=router.jsonl --cpu was01=was01.jsonl \
    --cpu was02=was02.jsonl --cpu web01=web01.jsonl --cpu db01=db01.jsonl --cpu hypervisor=hv.jsonl
sudo systemctl start loadgen.service
```

기준: 비정상 1% 이하, 라우터 CPU 50% 이하와 softirq 20% 이하, WAS CPU 70% 이하, 66 CPU 70% 이하, VM steal 5% 이하, 달성 요청률이 60 의 95% 이상. CPU 는 10초 표본의 95 백분위. 판정 이름 `PASS_2X_60RPS_30M`, `FAIL_2X_60RPS_30M`. `--inventory` 를 주면 라우터가 없는 인벤토리(S)에서 라우터 표본을 요구하지 않는다(주지 않으면 늘 요구한다). 라우터가 넘으면 vCPU 를 4 로 올리고 다시 잰다(설계 §3-6).

**디스크.** db01 `df -B1 /pgdata` 를 부하 시작과 24시간 뒤에 재서 하루 증가를 구하고, 90일 뒤 사용률이 70% 이하인지 적는다. 주 표는 보관 배치의 건수 상한(민원 200만, 설계 §2-3)으로 크기가 묶이지만, 옮겨 간 행이 쌓이는 보관 표(`petition_archive`, `petition_history_archive`)는 하루 약 12만 민원과 그 처리 이력만큼 계속 자란다. 하루 증가는 대부분 이 보관 표 몫이다.

**보관 배치.** was02 의 `petition-archive.timer`(02:20 KST)가 앱의 보관 배치를 부른다. 설정 기본값은 WAR 의 `application.properties`(`petition.archive.keep-rows=2000000`, `chunk-rows=1000`, `pause-ms=1000`, `window=02:00-05:00`, `zone=Asia/Seoul`)이고 Tomcat 환경변수(`PETITION_ARCHIVE_KEEP_ROWS` 등)로 덮는다. 결과는 `batch_run` 표와 `/var/log/petition-batch.log` 줄의 `result=` 에 앱이 답한 값 그대로 남는다: `ok`(상한까지 옮김, 넘은 것이 없으면 0 건), `skipped`(창 밖 호출, 행 수도 세지 않음), `partial`(옮기는 중 창이 닫힘, 남은 몫은 다음 밤), `busy`(다른 보관 배치가 PostgreSQL advisory lock 을 쥐고 있어 아무것도 안 함). 앱이 답하지 못하면 `result=fail` 이고 유닛이 실패한다. 평시 24시간 판정은 `ok` 만 센다.

**보관 SQL 확인(수동, docker 필요).** Java 시험은 문장을 실행하지 않으므로 보관 문장의 뜻과 계획을 바꿨다면 저장소 뿌리에서 `flock ~/dev/testbed-ops/v4/locks/heavy systemd-run --user --scope -q -p MemoryMax=4G -- civil-petition/deploy/tools/archive-sql-check.sh [규모]` 를 돌린다(기본 200만, 시드 약 5분, 문법만 볼 때 20000). 일회 `postgres:16` 컨테이너에서 시드의 정상 상태 꼴(행 수, 열린 건 0.15%, 처리 중 비율, 미래 시각 없음, 이력 비, 규모 50만 이상이면 접수 시각 폭과 KST 시간 비), 행 수 추정치 `n_live_tup` 오차, 가장 오래된 순서, 처리 이력 이동, 답변과 첨부 cascade, 처리 이력 색인을 타는 계획, 묶음과 `count(*)` 시간, advisory lock 을 보고 `CHECK ...|t` 줄이 모두 t 이고 끝 줄이 `checks=16 failed=0`(규모 50만 미만은 14)이면 통과다. 끝에 컨테이너를 지운다.

끝에 `plan.py --phase snapshot` 으로 재해 복구용 스냅숏 하나(설계 §8, 녹화마다 되돌리지 않는다). 이름은 T 가 `t2-baseline`, S 가 `st2-baseline` 이다.

## 9. PostgreSQL 서버 로그 설정 (평시 속성, 정본 `deploy/templates/db/logging.conf`)

검토 세션 Q20-3 답(11-17 13:0x KST): 한 번 정하고 고정한다. 기본값에서 바꾸는 항목마다 출처를, 기본보다 자세히 남기는 항목은 그 이유를 적는다. 정한 뒤 시나리오가 안 보인다고 바꾸지 않는다. 출처 약칭: [CIS] CIS PostgreSQL 16 Benchmark v1.1.0 Level 1 의 3.1 로깅 항목(Tenable 감사 항목 목록 `tenable.com/audits/CIS_PostgreSQL_16_v1.1.0_L1_OS_Linux_PostgreSQLDB` 에서 본문 확인), [GitLab] GitLab 문서 "Monitoring and logging setup for external databases"(`docs.gitlab.com/administration/postgresql/external_metrics/`)의 권장 매개변수 목록, [pgBadger] pgBadger README 의 "POSTGRESQL CONFIGURATION" 절. 세 곳 모두 2026-11-17 KST 에 읽었다.

| 설정 | 값(PostgreSQL 16 기본) | 출처 | 기본보다 자세히 남기는 이유 |
|---|---|---|---|
| 로그 위치, 줄 머리, 회전 | Ubuntu 패키지 기본(`/var/log/postgresql/postgresql-16-main.log`, `'%m [%p] %q%u@%d '`, 주 단위 10개) | 배포판 기본(postgresql-common) | 바꾸지 않음 |
| `log_min_duration_statement` | 1000(-1) | [GitLab] "1000: log slow queries (slower than 1 second)" | 느린 질의 기록은 DB 운영 점검의 기본 근거다. 0(모든 문장, [pgBadger])은 운영 부하가 커서 쓰지 않는다 |
| `log_lock_waits` | on(off) | [GitLab] "a common cause of poor query performance", [pgBadger] | 잠금 대기는 느린 질의의 흔한 원인이고 1초 넘는 대기만 남아 평시 줄이 거의 없다 |
| `log_checkpoints` | on(on) | PostgreSQL 15 부터 기본 | 바꾸지 않음 |
| `log_connections`, `log_disconnections` | on(off) | [CIS] 3.1.20, 3.1.21, [pgBadger] | CIS 본문대로 PostgreSQL 은 접속 시도를 따로 기록하지 않아 감사에 이 로그가 필요하다. 연결 풀(유휴 60초 정리)이 부하 곡선을 따라 늘고 줄 때 줄이 생긴다(24시간 줄 수는 실측해 적는다) |
| `log_statement` | ddl(none) | [CIS] 3.1.25 "recommended this be set to ddl", [GitLab] | 스키마 변경의 감사 기록. mod, all 은 쓰지 않는다 |
| `log_temp_files`, `log_autovacuum_min_duration` | 기본(-1, 10분) | 바꾸지 않음([GitLab], [pgBadger] 는 0 을 권하지만 로그 양을 패키지 기본에서 멀게 하지 않는다) | |
| `lc_messages` | C(C.UTF-8 클러스터의 initdb 값과 같은 영어 메시지) | [pgBadger] 'C' | |

값은 이 파일 한 곳에만 있고 시나리오마다 바꾸지 않는다. 다시 고칠 일이 생기면(검토 세션 결정) 이 파일만 고치고 `--steps "db verify"` 로 다시 놓는다(PostgreSQL 재시작 한 번). 단계를 골라 돌려도 설치가 끝나면 VM 의 묶음 `secrets/` 는 지워진다. 설치 단계는 앱 계정 비밀번호 문장만 그 세션에서 `log_statement` 를 꺼 서버 로그에 남지 않게 한다.

## 10. 되돌리기 (사람 승인)

- VM: `plan.py --phase destroy` 출력을 사람이 읽고 66 에서 직접 실행한다. VMID 와 이름이 인벤토리와 맞을 때만 지운다.
- 66 망: §4 의 4(ifdown 을 파일 지우기 전에, 끝에 `--mode down` 확인).
- 되돌릴 수 없는 단계는 없다. 119 등록 해제와 SMS 에이전트 제거는 §11, §12-5 이고, 등록 해제가 과거 데이터를 지우는지 먼저 확인한다(설계 §9).

## 11. SMS 에이전트 설치 (T3)

T3 적용 창 안에서만 한다(순서는 §12-0). 에이전트가 처음 보고하는 순간 관제 서버에 등록 대기 server 대상이 생기므로(관제 서버 쓰기) T2 평시 판정 전에는 설치하지 않는다. 설치는 서버 묶음의 `sms-agent` 단계다(`deploy/steps/sms-agent.sh`, 웹, WAS, DB 역할만, 역할 설치 뒤 `verify` 앞).

| 서버 | `LUCIDA_HOST`(대상 이름이 됨) | 보고 주소 | 로그 감시 파일(서버 쪽 등록, §12 의 log-monitors 단계) |
|---|---|---|---|
| web01 | 192.168.124.11(업무 주소) | `http://10.250.0.1:18090` | `/var/log/apache2/access.log`, `error.log`, `/var/log/syslog`, `/var/log/auth.log` |
| was01, was02 | 192.168.125.11, .12 | 같음 | `/var/log/tomcat10/catalina.out`, `petition.log`, `localhost.[YYYY]-[MM]-[DD].log`(앱이 처리하지 못한 예외는 Tomcat JULI 기본으로 여기에만 간다), `localhost_access_log.[YYYY]-[MM]-[DD].txt`, `/var/log/syslog`, `/var/log/auth.log` |
| db01 | 192.168.126.11 | 같음 | `/var/log/postgresql/postgresql-16-main.log`, `/var/log/syslog`, `/var/log/auth.log` |
| rt-core01, loadgen | 설치하지 않음 | | |

S 는 websvr01 등 같은 자리, `LUCIDA_HOST` 는 S 업무 주소, 같은 바이너리 파일이다.

| 항목 | 값 | 근거 |
|---|---|---|
| 바이너리 출처 | 관제 서버 SMS 수집기 이미지 안 `/agent-dist/lucida-agent-linux-amd64`(Go 판). 11-18 조회: 이미지 `polestar/collector-sms:develop-ai-2026.11.09-01`, sha256 `b0ef5768...238c`. 배포 경로 `:18090/agent/dist/lucida-agent-linux-amd64` 는 404(설치 패키지가 비어 있다) | 기존 작업 노드도 같은 방식(이미지 안 바이너리)으로 깔았다(`runbook-testbed-move-109-to-66.md` 3단계). 그 노드들은 10-15 이미지의 판(`2026.08.23-01`)이라 판은 다르다 |
| 자리 | `/opt/lucida-agent/{bin/lucida-agent, agent.env(0600), logs/, tmp/}` | `agent.env` 는 ASCII 만(에이전트와 lucidactl 이 읽는 꼴) |
| 유닛 | `/etc/systemd/system/lucida-agent.service`, `Type=simple`, `Restart=always`, 표준 출력과 오류는 `logs/agent.log` 에 붙여 쓴다(journal 에 남지 않음). Go 판은 이 파일을 스스로 회전하지 않으므로(회전은 lucidactl 감싸개 몫) `/etc/logrotate.d/lucida-agent`(매일, 7개, 50M 넘으면, `copytruncate`)를 함께 놓는다 | 기존 작업 노드의 유닛 꼴 그대로(이름과 자리만 다름) |
| 사용자, 프로세스 이름 | root, `lucida-agent` | 로그 파일(`syslog:adm 0640`, `postgres:adm`, `tomcat:adm`)을 읽는다. 이름, 유닛, 자리에 테스트베드 낱말 없음(시험) |
| `agent.env` | `LUCIDA_SERVER`, `LUCIDA_HOST` 둘뿐. 나머지는 에이전트 기본값과 수집 정책 기본값 | 대상 주소(서버 ICMP 와 가용성이 핑하는 주소)는 `LUCIDA_HOST` 가 아니라 에이전트가 관제 서버로 나가는 출발 주소(업무 NIC, 기본 경로)에서 온다(lucida-next `agent/sms/goagent/inventory.go`) |
| 감시하지 않는 것 | `/var/log/opsjobs.log`(실행기 배관 줄, 설계 §6-2) | 에이전트는 서버가 내려 준 파일만 읽는다. journal 을 읽지 않는다(코드, §13 journal 행) |

바이너리 꺼내기(104 에서, 관제 서버는 읽기만):

```
A=~/dev/testbed-ops/v4/artifacts/lucida-agent-linux-amd64
mkdir -p "$(dirname "$A")"
S119="sshpass -f ~/.config/testbed/ssh-192.168.230.119 ssh root@192.168.230.119"
$S119 'k3s kubectl -n polestar exec deploy/collector-sms -c collector-sms -- sha256sum /agent-dist/lucida-agent-linux-amd64'
$S119 'k3s kubectl -n polestar exec deploy/collector-sms -c collector-sms -- cat /agent-dist/lucida-agent-linux-amd64' > $A
sha256sum $A          # 위 값과 같아야 한다. 결과 파일에 sha256 을 적고 아래 --sms-agent-sha256 에 준다(S 도 같은 값)
```

설치(서버 네 대, 관리망):

```
deploy/apply.sh --inventory $I --host web01 --host was01 --host was02 --host db01 \
    --steps "sms-agent verify" --sms-agent $A --sms-agent-sha256 <이미지 안 sha256> --war petition-web/target/petition.war
```

`--sms-agent-sha256` 을 주면 보내기 전에 파일을 그 값과 대조해 다르면 아무것도 보내지 않고 멈춘다(T 와 S 가 같은 파일인지 눈 대조에만 기대지 않게). `--war` 는 WAS 묶음이 늘 요구해서 준다(`was` 단계를 돌지 않으므로 WAR 는 놓이지 않는다). 모든 단계를 돌거나 `--steps` 에 `sms-agent` 가 있으면 `--sms-agent` 가 없을 때 `apply: <서버> 에 --sms-agent 필요` 로 멈춘다. 단계는 바이너리 체크섬(묶음 `SHA256SUMS`)을 본 뒤 자리를 만들고, 바이너리, `agent.env`, 유닛 중 하나라도 바뀌었거나 유닛이 돌지 않을 때만 다시 띄운다(다시 돌려도 평시에 없는 재시작을 남기지 않는다). 에이전트 로그의 새 시작 줄 `agent started (... host=<업무 주소>, server=<보고 주소>, ...)` 를 60초 안에 기다리고(settle), 설치본 체크섬을 `/var/lib/petition-deploy/lucida-agent.sha256` 에 적는다.

`verify` 는 서버마다 `sms-agent-active`(유닛), `sms-agent-binary`(도는 root 의 `lucida-agent` 하나가 설치본이고 설치본이 적힌 체크섬과 같음), `sms-agent-env`(`agent.env` 의 두 줄이 인벤토리 값)를 더 본다. 설치 기록(`/var/lib/petition-deploy/lucida-agent.sha256`)도 자리(`/opt/lucida-agent`)도 없는 서버(등록 창 전)는 세 항목 대신 `CHECK sms-agent NOT-INSTALLED` 한 줄만 찍는다. 하나라도 있으면 세 항목을 모두 본다. 등록 창 전(T2, S 는 ST2)에 서버를 처음부터 설치할 때는 `--skip-steps sms-agent` 를 준다(모든 단계를 돌면 에이전트가 깔려 관제 서버에 등록 대기 대상이 생긴다). 역할마다 단계 목록이 달라 `--steps` 로 손으로 적으면 단계를 빠뜨리거나 다른 역할의 단계를 돌리기 쉽다.

되돌리기(서버마다, 운영자 계정):

```
sudo systemctl disable --now lucida-agent && sudo rm -f /etc/systemd/system/lucida-agent.service && sudo systemctl daemon-reload
sudo rm -rf /opt/lucida-agent /var/lib/petition-deploy/lucida-agent.sha256
```

에이전트를 먼저 멈춘 뒤에 관제 서버의 대상을 지운다(§12-5). 순서가 거꾸로면 다음 보고에 등록 대기 대상이 다시 생긴다.

## 12. 관제 서버(119) 등록 (T3)

설계 §4 의 등록 대상만, 제품 화면이 부르는 것과 같은 API 로 한다. 도구는 `deploy/tools/t3_register.py` 이고 단계마다 `--yes` 없이 먼저 돌려(읽기와 로그인만, 쓸 호출은 찍기만) 본 뒤 `--yes` 로 쓴다. 계정은 러너 계정이다. 값은 러너 컨테이너 환경변수에서 셸 변수로만 옮기고 출력하지 않는다.

```
OPS="ssh -o BatchMode=yes -o UserKnownHostsFile=$HOME/.ssh/known_hosts_tb66 -J root@192.168.200.66 nkia@192.168.122.20"
export LUCIDA_LOGIN_USER=$($OPS docker exec scenario-runner printenv LUCIDA_LOGIN_USER)
export LUCIDA_LOGIN_PASSWORD=$($OPS docker exec scenario-runner printenv LUCIDA_LOGIN_PASSWORD)
RT="ssh -o BatchMode=yes -o UserKnownHostsFile=$HOME/.ssh/known_hosts_civil-petition -J root@192.168.200.66 sysop@192.168.127.2"
export LUCIDA_QUERY_URL=http://192.168.230.119:13080            # 러너와 같은 주소
R="python3 deploy/tools/t3_register.py --inventory $I"
```

도구는 모든 호출에 화면과 같은 `Origin` 머리(관제 주소의 scheme://host[:port], 119 는 `http://192.168.230.119:13080`)를 싣는다. query 는 쿠키가 있는 GET 아닌 요청의 Origin 이 허용 목록(119 query-env `LUCIDA_ALLOWED_ORIGINS` = `http://192.168.230.119:13080,https://192.168.230.119:13443`, 11-19 조회)과 글자로 같지 않으면 `403 forbidden origin` 으로 거절한다(11-19 14:48 KST 첫 `--yes` 가 이것으로 멈춤). 허용 목록이 관제 주소와 다른 사이트에서만 `export LUCIDA_WEB_ORIGIN=<허용 목록의 한 값>` 으로 덮어쓴다.

관제 서버에 쓰는 일은 이 절의 단계 안에서만 한다. 수집 정책은 건드리지 않는다(장비 개별 덮어쓰기 없음, 서버 ICMP 는 기본 켬 그대로, 설계 §4-1). DPM 은 등록하지 않는다.

### 12-0. 적용 순서 (시각 기준: 부하 시작 11-18 12:42:48 KST + 26시간 = 11-19 14:42:48 KST 이후)

| 순서 | 할 일 | 명령, 확인 |
|---|---|---|
| 0 | **T2 평시 24시간 판정을 먼저 끝낸다.** db-after, facts-after 를 뜨고 그 시각 E 로 `stability_check.py --end E`(§8). E 는 가장 이르면 11-19 14:42:48 KST | 판정 구간은 [E-24시간, E] 이고 대표 질의는 처음 구간(판정 구간 앞 2시간, [E-26시간, E-24시간])과 끝 구간(마지막 2시간)을 견준다. E 가 부하 시작 + 26시간 이상이어야 하는 까닭이 처음 구간이다. 아래 어느 것도 E 전에 하지 않는다(링크 내림의 부하 오류, 에이전트 설치가 판정 창에 들어가지 않게) |
| 1 | 사전 확인과 녹화 정지(지휘 세션). 119 디스크 80% 미만(`df -P /`, 11-18 13:1x 조회 55%), 터널 핸드셰이크, 러너 idle | 등록은 녹화 시작 차단(2시간 30분)을 한 번 받는다(설계 결정 7). 차단 시계는 관제 서버에 마지막으로 쓴 때(순서 8 의 끝, log-monitors 를 다시 돌렸으면 그 끝)부터 센다 |
| 2 | Q8 등록 전 사실(캡처 구간을 빼고 재는 것은 도구가 한다) | `python3 deploy/tools/t3_check.py --inventory $I --budget --start <지금-24시간> --end <지금> --out t3-budget-before.json` |
| 3 | trap 수신기, 라우터 NMS 장비 | `$R --phase trap`, `$R --phase nms`(각각 `--yes` 없이 본 뒤 `--yes`). 수신기가 있어야 관제 서버가 UDP 162 를 연다. 2분 뒤 `t3_check.py --since <지금>` 의 NMS 행 |
| 4 | **trap 확인(T3 의 첫 주입 단계).** 라우터 하위 인터페이스 하나(인벤토리 첫 하위, 웹 쪽 `ens19`)를 90초 내렸다 올린다(snmpd 링크 감시 주기 60초보다 길게). 웹망만 끊겨 부하기 요청이 그동안 실패하고 WAS, DB 연결은 그대로다 | 시각 T 를 적고 `$RT "sudo -n sh -c 'ip link set dev ens19 down; sleep 90; ip link set dev ens19 up' </dev/null >/dev/null 2>&1 &"`(관리망 세션이 끊겨도 올림이 돈다). 3분 뒤 `$RT ip -br link show ens19` 가 UP, `t3_check.py --since T --trap-since T` 의 trap 행(linkDown, linkUp 각 1 이상, 출발 192.168.123.254). 되돌리기: `sudo ip link set dev ens19 up` |
| 5 | SMS 에이전트 네 대 | §11 |
| 6 | 등록 대기 서버 승인. 승인 시각 R 을 적는다(이후 판정 창의 시작) | `$R --phase approve`. 등록 대기 대상의 이름이 업무 주소이고 주소도 업무 주소일 때만 승인한다(관리 주소면 ICMP 가 닿지 않아 멈춘다) |
| 7 | 관리 NIC 받아들임 확인(Q7d, 쓰기 없음) | 승인 뒤 첫 지표(약 1~2분)로 NIC 하위 대상이 생긴 다음 `$R --phase nic`. 하위 대상이 아직 없으면 멈추고 다시 돌리라고 알린다. «관리 안 함» 으로 두지 않는다(§12-3) |
| 8 | 로그 감시 | `$R --phase log-monitors`(역할별 `deploy/monitoring/log-monitors.json`, 같은 파일 감시가 있으면 건너뜀) |
| 9 | 대상 번호 표 | `$R --phase record --out deploy/inventory/t.targets.json`(쓰기 없음, 꼴 §12-4). 저장소 커밋은 지휘 세션 |
| 10 | 바로 확인 | `t3_check.py --inventory $I --since R --table deploy/inventory/t.targets.json`(§13). 밴드와 부담은 24시간 뒤 |
| 11 | 24시간 뒤. `--vm-reads` 는 서버 네 대에서 운영자 sudo(`ls /proc/<pid>/fd`, 감시 파일 `grep -c`)를 돌려 sudo 줄이 관제 서버 syslog 와 auth.log 감시(warn 패턴)에 남는다. 그래서 이 줄은 **녹화 정지와 잠금 아래에서** 돌리고, 끝난 때부터 2시간 30분 규칙을 새로 센다. `--vm-reads` 를 뺀 판정과 예산은 녹화 중에 돌려도 된다(관제 서버 읽기만) | `t3_check.py --since R --until R+24시간 --trap-since T --table ... --vm-reads --json t3-check.json`, `t3_check.py --budget --start R --end R+24시간 --out t3-budget-after.json`, `t3_check.py --budget-verdict --before t3-budget-before.json --after t3-budget-after.json` |
| 12 | 원칙 문서 §3 수집 특성 표에 이 도메인 행(더하기만) | 값은 11 의 출력(SMS 표본 간격, NMS 폴링 간격, ICMP 표본)과 §12-3 |

처음 설계(§10 T3 trap 행)는 trap 확인을 "T2 끝 부하 시작 전" 에 두었다. 부하가 11-18 12:42:48 KST 에 이미 켜졌으므로 11-18 지휘 세션 결정으로 평시 판정 뒤 T3 의 첫 주입 단계로 옮겼다. 수신기 등록(3)이 링크 내림(4)보다 먼저인 것은 수신기가 없으면 관제 서버가 UDP 162 를 듣지 않아 trap 이 버려지기 때문이다.

### 12-1. 단계가 부르는 API (lucida-next develop-ai d0186576d2 의 화면 코드와 같은 꼴)

| 단계 | 호출 | 되돌리기 |
|---|---|---|
| approve | `GET /api/v1/targets?type=server&registration_status=pending&search=<업무 주소>` → `POST /api/v1/targets/approve {"ids":[...]}`(그룹과 수집 모드는 보내지 않음 = 화면 기본) | 승인 취소 API 없음. 대상 삭제(§12-5) |
| nic | `GET /api/v1/targets/<서버>/subtree` 의 `resource_type=sms.network_interface`, `resource_key=<관리 NIC>` 가 있는지만 본다. 쓰기 없음(관리 NIC 수집 받아들임, §12-3) | 없음 |
| log-monitors | `GET /sm/api/custom-monitors?kind=log&parent=<서버>&owner=sms` → 없는 파일만 `POST /sm/api/custom-monitors`(kind log, enabled, 감시 꼴은 기존 세 도메인 감시와 같게 `unified_log_enabled` true 와 `log_type_tag`(syslog, auth.log 는 system, DB 서버 로그는 database, 앱 파일은 없음, 11-18 지휘 세션 결정. 두 칸은 collector-sms 에서 저장만 되고 적재 경로에 쓰이지 않는다), params 는 화면 기본 `matchingType Exact`, `scanType End`, `encodingType NOT_SPECIFIED`, `caseSensitive` true, 레벨별 패턴과 빈 제외 패턴). `/sm/` 은 웹 게이트웨이가 SMS 수집기로 넘기고 같은 세션 쿠키로 인가한다 | `DELETE /sm/api/custom-monitors/<id>` |
| nms | `POST /api/v1/targets {"type":"network","name":"<라우터 이름>","address":"<상향 주소>","discovery":"manual","meta":{"collector":"polestar-nms","group":"Polestar NMS","endpoint_port":"161","name_sync":false}}` → `POST /api/v1/targets/<id>/collectors {"kind":"polestar_nms","enabled":true,"config":{"port":161,"version":"2c"},"config_encrypted":{"community":<t4-snmp-community 파일 값>},"collection_policy_id":"00000000-0000-4000-8009-000000000001"}`. 수집기를 못 만들면 방금 만든 대상을 지운다(화면과 같음). 인터페이스 하위 대상(`network_resource`)은 폴링이 스스로 만든다. 장비 폴링이 매번 장비 주소를 핑한다(`nms.network.icmp_status`, `rtt`) | `DELETE /api/v1/targets/<id>` |
| trap | `POST /api/v1/targets {"type":"network","name":"trap-udp-162","discovery":"manual","meta":{"collector":"polestar-trap","group":"Polestar TRAP","endpoint_port":"162","endpoint_protocol":"udp"}}` → `POST .../collectors {"kind":"polestar_trap","enabled":true,"config":{"port":162,"protocol":"udp","v3_username":"","v3_auth_protocol":"","v3_priv_protocol":"","allow_unregistered":false}}`(커뮤니티 거르기 없음 = 화면 기본). 라이선스 `trap-receiver` 수량 10000(11-18 조회). trap 출발 주소를 등록된 network, server 대상 주소와 맞춘다. 수신기는 collector-trap(hostNetwork)이 관제 서버 모든 주소의 UDP 162 를 열게 하므로, 관제 서버 실주소로 trap 을 보내도록 설정된 기존 장비가 있으면 그 줄도 받기 시작한다(11-18 90초 관찰 0 패킷). 확인 도구가 라우터 아닌 출발 trap 수를 기록한다 | `DELETE /api/v1/targets/<id>` |

### 12-2. 등록하지 않는 것과 그대로 두는 것

- DPM(db01 PostgreSQL), loadgen, 66 호스트, APM, KCM, WPM.
- 서버 ICMP 와 RTT, 가용성 스위퍼 핑, 라우터 폴링 ICMP: 제품 기본(설계 §4-1).
- 에이전트 등록 때 제품이 스스로 다는 «기본 로그 모니터 (Linux)»(`/var/log/messages`, Ubuntu 에는 없는 파일): 제품 기본이라 그대로 둔다.
- syslog 수신기: P2 에서 이미 udp, tcp 514 로 등록됐다. VM 과 라우터의 줄은 지금도 들어온다(`registered=0`). 서버와 라우터를 등록하면 출발 주소가 대상 주소와 맞아 귀속된다.

### 12-3. 미리 확인한 제품 동작 (11-18 KST, lucida-next d0186576d2 코드와 119 읽기)

| 물음 | 답 | 근거 |
|---|---|---|
| SMS 서버는 손 등록이 필요한가 | 아니다. 에이전트 첫 보고에 `targets`(type server, 이름 = `LUCIDA_HOST`, `registration_status=pending`)가 생기고, 승인 전에는 지표를 저장하지 않는다. 자동 승인 설정은 없다 | `collector-sms/store/pg.go` `UpsertTargetForHost`, `registration_gate.go`. 119 `SM_BEARER_REQUIRED=false` |
| 관리 NIC 를 SMS 수집에서 뺄 수 있나(Q7d) | **오래 뺄 길이 없다. 그래서 받아들인다**(설계 §10 T3 «빼거나 받아들인다고 기록», 11-19 지휘 세션 결정). 에이전트 환경변수로는 못 뺀다(NIC 제외 변수 없음). 그 NIC 하위 대상을 관리 안 함으로 두면 11-19 실기(`agent-out/MNIC.md`)에서 에이전트가 1분 안에 그 NIC 를 보고에서 빼고, collector-sms 승격이 «사라진 NIC» 로 읽어 행을 지운 뒤(가용성 이력, 관리 상태 선언 함께) 약 5분 뒤 같은 번호의 managed 행으로 다시 만들었다(제품 결함 후보 Q34). 그래서 등록 도구는 «관리 안 함» PUT 을 하지 않고 대상 번호 표에 받아들임(`management_nic.decision = accepted`)만 적는다. 관리 NIC 계열(약 12개)은 평시부터 쌓이고 그 NIC 대상은 표에 들되 정답 대상이 아니다(설계 §7). S(ST3)도 같게 한다 | collector-sms `server_resources.go` `deleteStaleResources`, `agent_polling.go` 관리 안 함 목록, 에이전트 `metrics.c` `policy_nic_blocked`, `goagent/metrics.go` `nicBlocked`(d0186576d2) |
| 에이전트가 journal 을 읽나 | 읽지 않는다. 서버가 내려 준 파일만 tail 한다. 기존 작업 노드 에이전트의 열린 파일에도 journal 이 없다(tb-w1 조회: `agent.log`, cgroup `cpu.max`, 잠금 파일뿐) | `goagent` 에 journal, sd_journal 없음 |
| 프로세스 계열의 단위 | (호스트, 프로세스 이름, pid). 15초마다 CPU 상위 50개를 보낸다. 프로세스 하위 대상은 «프로세스» 하나이고 프로세스별 대상은 사용자 정의 감시로만 생긴다. `process_snapshot`(ClickHouse)은 60초마다 전체 목록(이름, 사용자, pid) | `goagent/main.go` `collectProcesses(cfg, 50)`, VM 라벨 `name`, `pid`, `host_target_id`. tb-w1 하루 고유 2,651 계열 |
| 가용성 판정 | 보고가 끊긴 지 180초(`SM_AVAIL_GRACE_SEC`) 뒤 스위퍼(30초 주기)가 핑해 실패면 DOWN, 성공이면 UNKNOWN. 약 3~3.5분 | `collector-sms/store/availability.go`, 119 환경변수 |
| 서버 ICMP 와 RTT 주기 | 수집 정책의 두 지표 주기(정책 행이 없으면 30초) | `rtt_prober.go` |
| 로그 감시 파일 이름의 날짜 | 에이전트가 `[YYYY] [MM] [DD]` 자리를 자기 시각(VM 은 UTC, Tomcat 파일 이름도 UTC 날짜)으로 채운다(`matchingType Exact`) | `goagent/custommon_file.go` |

### 12-4. 대상 번호 표 꼴 (`deploy/inventory/<테스트베드>.targets.json`)

`t3_register.py --phase record` 가 관제 서버를 읽어 만든다(설계 §10 T3 "대상 번호 표"). 사람이 고치지 않는다.

```
{"schema": "petition-portal-targets/1", "testbed": "t", "domain": "<도메인>",
 "servers": [{"name": "<게스트 이름>", "role": "web|was|db", "target_id": "<uuid>", "agent_host": "<업무 주소>",
              "children": {"<resource_type, 예 sms.network_interface>": {"<resource_key, 예 NIC 이름>": "<uuid>"}},
              "management_nic": {"ifname": "<관리 NIC 이름>", "target_id": "<그 하위 uuid>", "decision": "accepted"},
              "log_monitors": {"<감시 파일>": "<감시 uuid>"}}],
 "network_devices": [{"name": "<라우터 이름>", "target_id": "<uuid>", "address": "<상향 주소>",
                      "interfaces": {"<인터페이스 키>": "<uuid>"}}],
 "trap_receivers": [{"name": "trap-udp-162", "target_id": "<uuid>", "protocol": "udp", "port": 162}]}
```

DB 대상은 없다. 서버 하위의 NIC, 파일 시스템, 프로세스, CPU, 메모리 대상 번호가 `children` 에 든다.

### 12-5. 되돌리기

1. 서버 네 대 에이전트를 먼저 멈추고 지운다(§11 되돌리기).
2. `$R --phase rollback --record deploy/inventory/t.targets.json`(찍기만) 뒤 `--yes`: trap 수신기, NMS 장비, 로그 감시, 서버 대상 순으로 지운다(관리 NIC 는 관리 안 함으로 두지 않아 지울 경계가 없다. 11-19 이전 표의 `unmanaged` 목록은 읽지 않는다). 2차 인증을 켠 설치면 삭제가 `X-Function-Auth` 를 요구해 4xx 로 멈춘다. 그때는 화면에서 지운다.
3. 등록 해제가 과거 데이터를 지우는지는 확인하지 않았다(설계 §13-7). 되돌리기 전에 지휘 세션이 정한다.

## 13. T3 완료 조건 확인 (`deploy/tools/t3_check.py`, 읽기 전용)

설계 §10 T3 표의 행마다 항목 하나다. 관제 서버 ClickHouse(파드 안 `clickhouse-client --readonly=1 --max_threads=2 --max_execution_time=60`, 모든 질의에 시각 범위), PostgreSQL(파드 안 psql, read only, statement_timeout 20초, 큰 열 안 읽음), VictoriaMetrics(104 에서 평가용 LB `:18428`), 119 호스트(`df`, `sadf`, wg0 바이트, `kubectl get`)만 읽는다. `--vm-reads` 일 때만 서버 VM 을 관리망 운영자 계정으로 읽는다(에이전트의 열린 파일, 감시 파일 `grep -c`). 끝 코드 0 은 모든 항목 충족.

| 행 | 읽는 것 | 통과 |
|---|---|---|
| SMS | VM `sms.*` 이름(호스트 대상 `host_target_id` 또는 `target_id`) | CPU, 메모리, 디스크, 파일 시스템, NIC, 프로세스 이름군이 모두 있음. 활성 계열 수, `sms.cpu.utilization` 표본 간격은 기록 |
| 관리 NIC | 대상 번호 표(`--table`)의 `management_nic`, PG 하위 대상 관리 상태, VM 최근 10분 `sms.network_interface.*{device=<관리 NIC>}` | 받아들임: 서버마다 표에 `decision` accepted(관리 NIC 이름 맞음), 119 하위 대상이 있고 표 번호와 같음, managed, 최근 계열 1 이상 |
| journal | 코드 사실 + (`--vm-reads`) 에이전트 `/proc/<pid>/fd` | journal 파일 0 |
| 프로세스 계열 단위 | VM `sms.process.cpu_utilization` 라벨 | 계열이 있으면 라벨을 기록하고 충족(설계 행은 «기록»). 라벨이 `name`, `pid` 와 다르면 그 사실을 적는다 |
| ICMP | VM `sms.server.icmp_status`, `sms.server.rtt`, PG 대상 주소, `target_availability_latest`(server), `policy_device_overrides`(collection), 라우터 `nms.network.icmp_status`, `rtt` | 서버 넷 상태 1, RTT 계열, 주소 = 업무 주소, 가용성 UP, 덮어쓰기 0, 라우터 상태 1 과 RTT |
| NMS | PG 장비 하위 대상(`resource_kind` network_interface 의 `resource_key` = ifDescr, `meta.snmp_index`), VM 라우터 계열(인터페이스는 `target_id` 장비 또는 그 하위 대상과 `snmp_index` 라벨, CPU 는 `host_target_id` 장비. collector-nms 는 첫 폴링만 장비 대상으로 싣고 다음 폴링부터 하위 대상으로 싣는다, 11-19 119 실측 폴링 60초) | 인벤토리의 상향과 하위 인터페이스(T 는 ens18 ~ ens21) 하나하나에 상태, 옥텟, 오류, 버림 계열이 모두 있음(관리 NIC, lo 는 세지 않음), 장비 `nms.cpu.usage` 있음. 창은 잰 폴링 간격의 2배(최소 15분). 폴링 간격 기록 |
| trap | CH `snmp_traps_local`(`--trap-since` 부터, 출발 라우터 상향 주소) | linkDown, linkUp 각 1행 이상. 참고(판정 아님): 같은 구간 라우터 아닌 출발 trap 수와 주소 |
| DPM 없음 | VM `dpm.*`(이 도메인 대상), PG type database 이고 주소가 db01 업무 주소 | 둘 다 0 |
| DB 서버 관제 | VM 데이터 마운트 파일 시스템, 디스크 IO, CH `process_snapshot` 의 postgres 행, CH 서버 로그 감시 줄, (`--vm-reads`) 서버 로그의 패턴 맞는 줄 수 | 앞 셋이 있고, 서버 로그 감시 줄은 로그 감시 행과 같은 규칙(줄이 없을 때 파일에도 맞는 줄이 없으면 실패 아님, 따로 셈) |
| syslog | CH `syslog_local` 출발 주소별 10분 칸. 인벤토리 `features.syslog_forward` 가 false 면(S) 창 안 서버와 부하기 출발 행 수 | 서버 넷과 라우터의 칸마다 1행 이상, 부하기 출발 0. syslog 전달을 끈 인벤토리(S)는 서버, 부하기 출발 0행(S 문서 ST3 "범위 밖 0") |
| 로그 감시 | PG 감시 등록, CH `lucida_logs_local`(`event_source=log_monitor`, `file_path`), (`--vm-reads`) 파일의 패턴 맞는 줄 수 | 감시마다 줄이 있음. 줄이 없는데 파일에도 맞는 줄이 없으면 «줄 없음(파일에도 없음)» 으로 따로 센다(감시가 못 읽는 증거가 아님). 파일에 맞는 줄이 있는데 줄이 없거나, VM 을 읽지 않았으면 실패. 패턴에 맞을 줄을 일부러 만들지 않는다 |
| 탐지 밴드 | VM `sms.*.bands`, `nms.*.bands`(등록 24시간 뒤) | 대상마다 밴드 계열이 있고 24시간 최댓값 +Inf 0 |
| 부담(Q8) | `--budget` 사실 두 개(등록 전 24시간, 뒤 24시간): CH `system.asynchronous_metric_log` `MemoryResident`(1초 표본)를 녹화 캡처 구간 밖과 안으로 나눈 최댓값, p99, 캡처 순간 최댓값, 뺀 구간 목록, ClickHouse 상한(`max_server_memory_usage` 와 컨테이너 한도 중 낮은 것, 11-19 09:3x 조회 7.2GiB), `sadf -r` 노드 가용 메모리 최솟값, VM 상주 메모리 최댓값과 파드 한도, 디스크, `sadf -u` CPU 와 steal 평균, wg0 바이트 | 뒤 사실의 캡처 뺀 최댓값과 p99 가 3.6GiB 미만, 노드 가용 메모리 최솟값이 'ClickHouse 상한 - 캡처 뺀 p99' 이상, VM 한도 80% 미만, 디스크 80% 미만, steal 증가 3%p 이하, CPU 70% 이하. 따로(Q8 판정과 별개) **캡처 순간 여유**: 두 사실 가운데 큰 캡처 순간 최댓값 + T, S 추정 증가분(0.22GiB, 설계 §3-6)이 ClickHouse 상한의 85% 미만(넘으면 T3 는 진행하고 ST3 전에 검토 세션에 다시 묻는다). 참고(판정 아님): 캡처 포함 최댓값, 이 도메인 활성 계열, 구간 고유 계열, 원천 표 행, 터널 평균 |
| 범위 밖 0(라우터 없는 인벤토리, S 만) | VM `nms.*`, `dpm.*`, `apm.*`, `kcm.*`(서버와 하위 대상의 `target_id` 또는 `host_target_id`) | 네 이름군 모두 0 계열 |
| 변경 감지(S 만) | PG `ai_coverages`(`agent_id = 'change-detect'`, 켜짐), CH `lucida_events_local`(`detector = 'change-detect'`, 창, 서버 대상) | 서버마다 change-detect 감시 대상. 창 안 change-detect 이벤트 수는 적기만 한다(재시작 1회가 들어오는지 기록, 안 들어와도 실패 아님) |
| 대상 번호 표 | 표의 모든 번호가 PG `targets` 에 있음 | 없는 번호 0, 서버가 인벤토리 수만큼, 서버 하위에 NIC, 파일 시스템, 프로세스. 라우터가 있는 인벤토리면 장비 하나, 그 인터페이스 번호, trap 수신기 번호가 비지 않음 |

설계와 다르게 둔 것(판정 바꿈 기록): (1) 로그 감시 행과 DB 서버 관제 행의 서버 로그 감시 줄은 «줄이 없고 VM 파일에도 패턴에 맞는 줄이 없으면 실패가 아니라 따로 센다»(설계 문구 "감시 항목별 행이 생김" 보다 느슨, 11-18 지휘 세션 결정. 맞는 줄을 일부러 만들지 않는다). (2) Q8 의 VictoriaMetrics 는 설계 "파드 메모리" 대신 VictoriaMetrics 자기 지표 `process_resident_memory_bytes`(프로세스 상주 메모리)의 구간 최댓값을 파드 한도와 견준다(구간 최댓값을 다시 읽을 수 있는 기록이 이것뿐이다). (3) 관리 NIC 행은 관리 안 함 상태와 최근 계열 0 을 함께 본다(설계보다 엄격). (4) ClickHouse 예산은 하루 최댓값 하나가 아니라 녹화 캡처 구간을 뺀 최댓값과 p99, 노드 가용 메모리로 판정한다(검토 세션 Q31 답, 11-19). 녹화 캡처 구간의 정의는 `t3_check.py` 의 `capture_intervals` 한 곳이다: 출처는 119 ClickHouse `system.query_log` 의 lucida 표 `FORMAT Parquet` 내보내기(끝났거나 실패한 것, 시작 `query_start_time`, 끝 `event_time`)이고, 내보낸 시각 범위가 하루의 00:00~02:00 KST 인 평시 구간 덤프(`scripts/dump-normal-segment.sh`, 날마다 도는 평시 작업이라 남긴다)는 빼며, 600초 안의 내보내기는 한 구간으로 묶고 앞뒤 60초를 더한다. 뺀 구간 목록은 결과에 함께 찍힌다. 기준값(3.6GiB, 80%, 3%p, 70%, 85%, 증가분 0.22GiB, CPU 와 노드 가용 메모리 정의)은 `deploy/monitoring/t3-budget.json` 한 곳에 있다. 앱 로그 감시 패턴은 `deploy/monitoring/log-monitors.json` 이고 Q31 답으로 확정했다(시나리오가 안 잡혀도 고치지 않는다).

11-18 13:1x KST 조회(등록 전, 지난 24시간): ClickHouse `MemoryResident` 최댓값 **3.475GiB**(예산 3.6GiB 까지 0.125GiB), VictoriaMetrics 상주 최댓값 2.47GiB / 한도 8GiB, 디스크 55%, CPU 42.5%, steal 1.36%.

VM 을 읽는 `--vm-reads` 는 인벤토리 도메인의 known_hosts(`~/.ssh/known_hosts_<domain>`, apply.sh 와 같은 규칙: T `civil-petition`, S `civil-petition-sms`)로 호스트 키를 엄격히 본다.

### 13-1. S 등록(ST3) 때 다르게 도는 것

- `t3_register.py --phase record` 는 인벤토리에 라우터(trap 원천)가 있을 때만 trap 수신기를 표에 적는다. 119 의 udp 162 수신기는 T 가 만든 것 하나다. `--phase rollback` 은 표의 testbed, domain 이 인벤토리와 같을 때만 돌고, 인벤토리의 서버 이름, 라우터 이름, 그리고 라우터가 있을 때의 trap 수신기만 지운다. 그 밖의 줄은 지우지 않고 그 수를 알린다(옛 판으로 쓴 S 표에 T 의 trap 수신기가 들어 있어도 S 되돌리기가 지우지 않는다).
- `t3_check.py` 는 S 인벤토리에서 syslog 행을 "서버, 부하기 출발 0행" 으로 보고, 끝에 "범위 밖 0" 과 "변경 감지" 두 행을 더한다(위 표). T 인벤토리의 행과 판정은 그대로다(13행).

### 13-2. S 서버를 change-detect 감시 대상에 넣기 (손으로, 제품 경로)

S 문서 §6 등록 표의 "변경 감지" 행(11-11 사용자 결정). P3 의 stream-anomaly 배포와 같은 제품 경로로 손으로 한다(도구에 넣지 않음, PG 직접 INSERT 금지). T 와 S 의 쌍 조건(T 다섯은 지금 change-detect 에 없다)은 지휘 세션이 정한다(AST3 "감시 범위의 쌍 조건").

| 차례 | 하는 일 | 확인 | 되돌리기 |
|---|---|---|---|
| 1 | 러너 계정으로 로그인(§12 머리, 값은 셸 변수로만). change-detect 정책 번호와 지금 판, 지금 뿌리 대상을 읽는다(PG `ai_coverages` 의 change-detect 행 읽기, 또는 제품 화면의 정책 목록. 11-23 AST3 읽기: 정책 cae82888, version 2, 34 대상). 배포 경로는 P3 가 쓴 `POST /api/v1/ai/ai-detection-policies/<id>/deploy` 와 `/deploy/preview`(권한 execute, Origin) | 정책 하나, 판 번호를 적음 | 없음(읽기) |
| 2 | 미리보기: `POST /api/v1/ai/ai-detection-policies/<id>/deploy/preview`, 본문 add.include 에 지금 뿌리 대상 선택자 전부 + S 서버 넷(대상 번호 표 `s.targets.json` 의 `servers[].target_id`) | `root_targets` = 지금 뿌리 + 4, 늘어나는 쌍 수와 observer 메모리 몫을 P3 처럼 셈(한도 70% 이하) | 없음(쓰기 없음) |
| 3 | 배포: 같은 본문으로 `POST .../deploy`, `expected_version` = 차례 1 의 판. 시각(KST 초)을 적는다(119 변경) | 응답 200, 새 판 번호. PG `ai_coverages` 의 change-detect 행에 S 서버 넷. 30분 동안 ai-observer 재시작 0, 메모리 평탄 | 같은 API 의 remove.include 로 S 서버 넷을 걷어 낸다 |
| 4 | `t3_check.py --inventory inventory/s.json --since <등록 시각>` 의 "변경 감지" 행. 재시작 1회 이벤트를 보려면 그 창 안의 서비스 재시작(시나리오나 설치 단계) 시각을 함께 적는다 | 서버 넷 모두 "감시 대상 예". 이벤트 수는 기록만 | 없음(읽기) |

## 14. S 적용 (ST2)

S 는 같은 코드, 같은 WAR, 같은 단계를 인벤토리 `deploy/inventory/s.json` 으로 돈다. 아래는 **T 절차와 다른 것만** 적는다. 적지 않은 것(명령 꼴, 확인 방법, 멈춤과 되돌리기)은 같은 번호의 T 절을 따른다. 설계는 S 문서 §2-2(VM), §2-3(바꾸는 것과 빼는 것), §3(망), §11 ST2(완료 조건)다. 66 에 닿는 차례는 테스트베드 잠금과 녹화 정지 창 아래에서만 한다.

### 14-1. T 와 다른 점

| 항목 | T | S |
|---|---|---|
| 인벤토리, 도메인 값 | `t.json`, `civil-petition` | `s.json`, `civil-petition-sms` |
| VM | 201~206, 6대(라우터 포함), vCPU 14, 22GB, 256GB | 211~215, 5대, vCPU 12, 20GB, 240GB |
| 66 망 파일 | `t4-net`, `t4-net.rules`, `chrony/conf.d/t4-net.conf`, `modules-load.d/t4-net-qdisc.conf` | `s5-net`, `s5-net.rules`, `chrony/conf.d/s5-net.conf`(큐 모듈 파일 없음, 하이퍼바이저 실행기 없음) |
| 66 브리지 | vmbr7~11, 66 주소는 상향과 관리만 | vmbr12(업무 131), vmbr13(사용자 132), vmbr14(관리 133), 셋 다 66 주소 .1 |
| 66 NAT | MASQUERADE 4, SNAT 1 | MASQUERADE 2(131, 132), SNAT 1(러너 → 133.1) |
| 서버의 기본 경로 | 라우터(각 망 .1) | 66(192.168.131.1), 부하기는 66(192.168.132.1) |
| 119 가 서버에 닿는 길 | 66 → 라우터 상향 → 하위망 | 66 에서 바로 업무망(경로 줄 없음, 연결된 망). 터널 대역은 `add-net 192.168.131.0/24` |
| 빠지는 단계 | 없음 | `syslog-forward`, `lldpd`, 라우터 전부(`router` 단계, `rt-core01`) |
| 비밀값 파일 | `t4-executor.pub`, `t4-operator.pub`, `t4-petition-db`, `t4-snmp-community` | `s5-executor.pub`, `s5-operator.pub`, `s5-petition-db`(SNMP 없음) |
| 관리 접속 known_hosts | `~/.ssh/known_hosts_civil-petition` | `~/.ssh/known_hosts_civil-petition-sms` |
| 부하 요약 | `/tmp/k6-civil-petition-live.json`, `/var/lib/k6/k6-civil-petition-windows.jsonl` | `/tmp/k6-civil-petition-sms-live.json`, `/var/lib/k6/k6-civil-petition-sms-windows.jsonl` |
| 스냅숏 | `t2-baseline` | `st2-baseline` |
| 패키지 색인 | `t.json` 서버별 `apt_snapshot`(처음 설치 시각, 다시 깔 때 같은 색인, §6) | `s.json` 서버별 `apt_snapshot` = 짝 T 서버 값(14-3-1) |

T 적용(11-18 APT2)에서 고친 저장소 결함(NIC 이름, 브리지 IPv6, rsyslog 검사 사본과 AppArmor, 데이터 디스크 serial, psql 표준 입력, no-dpm-traces, 66 ICMP 좁힘, 관리 SSH notrack, settle 다시 읽기)은 모두 같은 코드라 S 에도 걸린다. 라우터, syslog 전달, lldpd 쪽 고침은 S 에 해당 없다.

### 14-2. 언제

선행: T2 끝(설치와 §7 점검), T0 터널. **S 는 T 평시 판정 끝 E(가장 이르면 2026-11-19 14:42:48 KST) 뒤에 짓는다**(11-18 지휘 세션 결정). 까닭: 계획 순서가 ST2 를 T 뒤에 두고, T 판정 창([E-26시간, E])에 S 의 VM 생성, DB 시드, 부하가 66 에 더해지지 않게 하기 위해서다. 차례는 §12-0 의 T3 적용(관제 서버 등록)과 같은 66 변경 창에 이어서 한다: T3 의 순서 1(녹화 정지, 잠금)~10 을 마친 뒤 같은 정지 창 안에서 아래 차례 0~6 을 하고, 부하 시작(차례 8) 뒤 창을 닫는다. 2시간 30분 녹화 시작 차단은 이 창 안 S 의 마지막 변경 끝부터 센다(차례 7 의 가드 시험과 차례 8 의 S 부하 시작 포함). S 부하 시작은 66 경합 수준을 바꾸므로 그 앞에서 세면 다음 녹화의 평소 구간(t0 앞 3시간)에 S 부하 시작 전후가 섞인다. 차례 8 확인 칸에 그 시각을 적는다. S 의 ST3(119 등록)는 S 평시 24시간 판정 뒤라 T3 창에는 들지 않는다(따로 창을 연다).

### 14-3. 차례

`I=deploy/inventory/s.json`, 저장소 뿌리는 `civil-petition/` 위.

| 차례 | 할 일 | 확인 | 되돌리기 |
|---|---|---|---|
| 0 | 사전(읽기). 66 `ip -br link \| grep -E 'vmbr1[234]'` 빈 출력, `qm status 211`~`215` 없음, `iptables-save \| grep -c S5-` 0, 자원(아래 14-5) | 빈 출력, 0 | 없음 |
| 1 | 비밀값 파일(§3 과 같은 명령, 이름만 `s5-`): tb-ops `ssh-keygen -q -t ed25519 -N '' -C opsjob -f /root/.ssh/s5-executor` 의 공개 키를 `~/.config/testbed/s5-executor.pub`, `install -m 0600 ~/.ssh/id_ed25519.pub ~/.config/testbed/s5-operator.pub`, `(umask 077; tr -dc A-Za-z0-9 </dev/urandom \| head -c 24 > ~/.config/testbed/s5-petition-db)`. SNMP 파일은 만들지 않는다 | `stat -c '%a %s %n' ~/.config/testbed/s5-*` 셋 모두 600 | 104 `rm ~/.config/testbed/s5-*`, tb-ops `rm /root/.ssh/s5-executor /root/.ssh/s5-executor.pub` |
| 2 | 66 망(§4). `render.py --inventory $I --hypervisor /tmp/s5-hv` 의 파일 셋을 66 같은 경로에. **기준은 T 망이 선 지금 뜬다**: `iptables-save > /root/s5-net.before`. `ifup vmbr12 vmbr13 vmbr14`, `systemctl restart chrony`(modprobe 없음) | `iptables-save > /root/s5-net.after`, `render.py --inventory $I --hypervisor-commands ipv6-state` 명령 출력을 `/root/s5-net.ipv6` 로, `hv_iptables_check.py --inventory .../s.json --mode up --before s5-net.before --after s5-net.after --ipv6-state s5-net.ipv6` 가 `PASS up`(늘어난 줄은 S5-FWD, S5-IN 과 그 훅 9, MASQUERADE 2, SNAT 1). **손 sysctl 없이** 판정한다(T2V6 의 "새로 만들 때 끔" 을 처음 보는 자리, §4). `ip -br link show vmbr12 vmbr13 vmbr14` 셋 다 UP. `iptables -t nat -S \| grep -c 192.168.122.0/24` 1, `iptables-save \| grep -c '^-A T4-'` 가 before 와 같음. `ip route` 에 131, 132, 133 은 연결된 망만(via 없음). 104 → `192.168.200.66:8091` 200, T 부하 요약(`/tmp/k6-civil-petition-live.json`)의 비정상 0 그대로 | §4 의 4 를 S 이름으로: `ifdown vmbr14 vmbr13 vmbr12`, `rm` 파일 셋, `systemctl restart chrony`, `--mode down --before s5-net.before` 가 `PASS down` |
| 3 | 터널 대역 더하기(터널 runbook §8): 104 에서 `./t0-apply.sh add-net 192.168.131.0/24`(잠금 아래). 119 설정 변경이라 2시간 30분 시계를 새로 센다 | 차례 4 뒤 `./t0-apply.sh verify --target 192.168.131.11`(포트 없이, S 서버는 10.250.0.1 의 ICMP 만 받는다) | 66, 119 각각 `tb-wg del-net 192.168.131.0/24`(잠금 아래) |
| 4 | VM 생성(§5). `plan.py --inventory $I --phase precheck` 를 66 에서, `scp ~/.config/testbed/s5-operator.pub root@192.168.200.66:/root/s5-operator.pub`, `plan.py --inventory $I --phase create --sshkeys /root/s5-operator.pub` | `qm list` 에 211~215 running, 크기는 S 문서 §2-2(저장소 시험 `SmsOnlyDesignTests` 가 같은 표를 대조한다). 각 VM `ssh -o UserKnownHostsFile=~/.ssh/known_hosts_civil-petition-sms -J root@192.168.200.66 sysop@192.168.133.x id -u` 가 1000. `ip -br link` 가 eth0, eth1 | §10(destroy 는 사람) |
| 5 | 서버 설치(§6). 적용 전 점검 `rsyslog-check.sh`(T, S 를 함께 본다). WAR 는 T 와 **같은 파일**(sha256 이 T 의 `/var/lib/petition-deploy/war.sha256` 과 같아야 한다), k6 도 같은 파일. **패키지 색인은 짝 T 서버가 apt 로 설치한 시각의 Ubuntu snapshot 색인**이다(`s.json` 서버별 `apt_snapshot`, `apply.sh` 가 넣는다, 아래 14-3-1 표). 차례 4 와 차례 5 의 `os-base` 를 VM 을 만든 다음의 06:00 UTC(15:00 KST) 전에 끝낸다(템플릿의 apt 자동 갱신 타이머가 그때 지금 색인으로 보안 갱신을 깔 수 있다. `os-base` 가 타이머를 끄고 unattended-upgrades 를 지운다). 판 고정도 함께 준다: 짝 T 서버의 지금 목록 `ssh ... sysop@<T 관리 주소> "dpkg-query -W -f '\${Package} \${Version}\n'" > t-pkgs/<T 이름>.txt`. 순서는 부하기 망 단계(§6-1, 관리 주소 192.168.133.10) → dbsvr01 → wassvr01, wassvr02 → websvr01 → 부하기. 라우터가 없으므로 서버의 바깥 길은 차례 2 로 이미 있다. 모든 서버를 `--skip-steps sms-agent` 로 돈다. 예: `deploy/apply.sh --inventory $I --host dbsvr01 --skip-steps sms-agent --package-versions t-pkgs/db01.txt` | `os-base` 전 각 VM `grep ^Start-Date /var/log/apt/history.log` 가 템플릿 항목(2026-09-26)뿐. 서버마다 os-base 출력에 `apt snapshot <ID>`, VM `/var/lib/petition-deploy/apt-snapshot` 가 그 ID. `verify` 의 CHECK 모두 PASS 와 `CHECK sms-agent NOT-INSTALLED`, `syslog-forward-matches-inventory` PASS(전달 파일 0). `plan.py --inventory $I --phase nics` 출력과 `nic ...` 줄의 MAC 대조. `--dry-run` 의 `steps:` 줄에 `sms-agent`, `syslog-forward`, `lldpd` 없음, `apt-snapshot:` 줄이 표의 ID(서버마다 다름) | §6 과 같다 |
| 6 | `plan.py --inventory $I --phase rename`(s5-*) | `qm list` 이름, 게스트 `hostname` 그대로 | `qm set <vmid> --name <게스트 이름>` |
| 7 | ST2 점검(14-4 의 `차례 7` 행) | 14-4 | |
| 8 | 부하 시작 `deploy/apply.sh --inventory $I --start-load`, 이어서 14-4 의 `차례 8 뒤` 행 | `/tmp/k6-civil-petition-sms-live.json` 생김, 비정상 0. T 부하 요약도 그대로. **부하 시작 시각(`systemctl show -p ActiveEnterTimestamp loadgen.service`)과 창 안 마지막 변경 끝 시각을 적는다(2시간 30분 시계의 시작, 14-2)** | 부하기 `sudo systemctl stop loadgen.service` |
| 9 | 평시 24시간, 규모 축(§8 을 S 이름으로), 스냅숏 `plan.py --inventory $I --phase snapshot`(`st2-baseline`) | 14-4 의 `차례 9` 행 | 스냅숏 지우기 `qm delsnapshot <vmid> st2-baseline` |

#### 14-3-1. 패키지 색인 시각 (쌍 조건 2)

`apt_install` 의 판 고정은 이름을 준 꼭대기 패키지만 묶고 의존 패키지는 그때 색인의 최신을 받는다. 그래서 S 는 짝 T 서버가 apt 로 설치한 시각의 Ubuntu snapshot 색인(`https://snapshot.ubuntu.com/ubuntu/<ID>/`, apt 2.8 의 `--snapshot`)으로 받고 설치한다. 시각은 T 서버의 `/var/log/apt/history.log` 첫 설치 명령의 `Start-Date`(VM 시각 UTC)이고 APT2 의 단계 시각과 맞는다.

| S 서버 | T 짝 | T apt 설치 시작(UTC) | KST, APT2 단계 | 인벤토리 `apt_snapshot`(두 인벤토리 같음) |
|---|---|---|---|---|
| websvr01 | web01 | 2026-11-18 02:20:12 | 11:20:12, §6-8(11:19:50 ~) | `20261118T022012Z` |
| wassvr01 | was01 | 2026-11-18 02:16:48 | 11:16:48, §6-7(11:16:02 ~) | `20261118T021648Z` |
| wassvr02 | was02 | 2026-11-18 02:18:27 | 11:18:27, §6-7 | `20261118T021827Z` |
| dbsvr01 | db01 | 2026-11-17 22:41:05 | 07:41:05, §6-3(07:40:18 ~) | `20261117T224105Z` |
| loadgen | loadgen | 2026-11-17 19:24:45 | 04:24:45, §4-1(04:24:04 ~) | `20261117T192445Z` |

미리 본 것(11-18 KST): T 서버에서 snapshot 저장소 `InRelease`(noble, updates, security)가 66 바깥 길로 200(loadgen, db01). 다섯 ID 의 색인에서 T 가 apt 로 깐 판(lldpd 단계 몫을 뺀 84 항목)이 모두 그 색인의 후보 판과 같다. 일회 `ubuntu:24.04` 컨테이너에서 이 판의 `apt_update`, `apt_install` 로 db01, web01 짝 묶음을 깔면 T 가 apt 로 깐 판과 같다(컨테이너에 없던 패키지 하나 빼고).

설치 단계는 스냅숏 색인을 못 받으면 멈춘다(apt 는 인증서나 길 문제로 못 받아도 경고만 내고 끝 코드 0 으로 옛 색인을 쓰고, 미래 시각에는 최신 색인을 준다). 그래서 `W:`, `E:` 줄, 미래 시각, 받은 색인 파일(`snapshot.ubuntu.com_ubuntu_<ID>_dists_<배포판>{,-updates,-security}_InRelease`)을 따로 본다. 멈추면 설치는 그 앞이라 VM 에 바뀐 패키지가 없다. 원인(인증서 `ca-certificates`, 66 바깥 길, snapshot 저장소 상태)을 보고 다시 돈다. 스냅숏 없이 깔지 않는다(쌍 조건 2 가 깨진다). 실제 apt 확인은 컨테이너였고 VM 에는 컨테이너에 없는 apt 훅(`20apt-esm-hook.conf`, `50command-not-found`, `99needrestart`)이 있다. 멈추면 `W:`, `E:` 줄 원문을 결과에 적고, 훅이 낸 줄이면 지휘 세션에 알린다(멈춤은 안전 쪽이라 그대로 둔다).

대조는 14-4 의 `pair_packages.py` 다. 짝마다 `dpkg-query -W` 전체 목록(의존 패키지와 템플릿 패키지 포함, 설치 상태 칸 포함)을 견준다. 넘기는 것은 T 에만 도는 `lldpd` 단계가 깐 넷과 올린 하나뿐이다.

### 14-4. ST2 점검 (S 문서 §11 ST2 행마다)

`차례 7` 행은 S 부하 전에, `차례 8 뒤` 행은 S 부하를 켠 뒤(T 와 S 부하 요약, 부하 중 119 읽기), `차례 9` 행은 S 부하 시작 + 26시간 뒤와 녹화 없는 창에서 한다.

| 조건 | 언제 | 명령(어디서) | 기대 |
|---|---|---|---|
| VM 5대 크기와 주소 | 차례 7 | 66 `qm list`, 각 VM `ip -br addr` | S 문서 §2-2. websvr01 131.11, wassvr01 131.21, wassvr02 131.22, dbsvr01 131.31, loadgen 132.10, 관리 133.x |
| 경로 | 차례 7 | 서버 `ip route`, 부하기 `ip route` | 서버 기본 경로 `via 192.168.131.1 dev ens18`, 부하기 `via 192.168.132.1 dev ens18`, 관리 NIC(ens19)에 기본 경로 없음 |
| 기존, T 영향 없음 | 차례 8 뒤 | 66 `iptables -t nat -S`(줄 수), 104 → 8091, 기존 VM 바깥 통신, T 부하 요약, websvr01 `nc -z -w 3 192.168.124.11 80`, `ping -c 2 192.168.122.20`, T web01 `nc -z -w 3 192.168.131.11 80`, 66 `iptables -nvxL S5-FWD`(앞뒤 읽기) | nat 줄은 기존 2, T 5 그대로에 S 3 만 늘어남. 200. 정상. 비정상 0. 연결 셋 모두 실패하고 S5-FWD 의 해당 DROP 패킷 수가 는다 |
| 관리망 격리 | 차례 7 | websvr01 `curl -m 3 --interface 192.168.131.11 http://192.168.133.21:22` 와 그 앞뒤로 websvr01 `ip route get 192.168.133.21 from 192.168.131.11`, wassvr01 `sudo nft list chain inet mgmtguard input`, 66 `iptables -nvxL S5-FWD`(읽기). 각 VM `nc -z -w 3 192.168.133.1 22`, `8006`. IPv6 는 66 에서 `render.py --inventory $I --hypervisor-commands ipv6-state` 명령 출력을 지금 떠서 `hv_iptables_check.py --inventory .../s.json --mode ipv6 --ipv6-state <그 출력>` 와 §7 (3) 의 멀티캐스트 덧확인. 각 VM `ping -I ens19 -c 2 192.168.230.119`, `10.250.0.1`, 119(읽기) `ping -c 2 192.168.133.11` | 모두 실패. 첫 줄은 66 을 지나지 않는다: websvr01 이 133/24 를 관리 NIC(ens19)에 직접 가져 `ip route get` 이 `dev ens19` 이고, 패킷은 vmbr14 안에서 L2 로 wassvr01 에 바로 닿아 wassvr01 `mgmtguard input` 의 `iifname "ens19" drop`(카운터 없음, 줄이 있는지만 본다)에서 버려진다. 그래서 66 `S5-FWD` 의 `-o vmbr14 -j DROP` 은 늘지 않는다(11-19 실기 0 → 0). 늘면 websvr01 경로가 바뀐 것이니 멈추고 알린다. IPv6 는 `PASS ipv6`(브리지 셋 `disable_ipv6=1`, 주소 0)이고 멀티캐스트 응답에 66 이 없다. 차례 2 의 `--mode up --before s5-net.before` 를 지금 다시 돌리지 않는다: 차례 3 add-net 이 그 뒤 66 mangle `TBWG-FWD` 에 줄 둘을 더해 늘 FAIL 이다(iptables 쪽 판정은 차례 2 의 `PASS up` 이 한다) |
| 66 관리면 보호 | 차례 7 | websvr01 `nc -z -w 3 192.168.131.1 22`, `8006`, loadgen `nc -z -w 3 192.168.132.1 22`, `8006`, websvr01 `ping -I ens18 -c 2 192.168.133.1`, `ping -c 2 192.168.131.1` | 연결과 133.1 핑은 실패(66 `S5-IN` 의 `-i vmbr12 -j DROP`, `-i vmbr13 -j DROP` 이 는다), 게이트웨이 핑(131.1)은 됨. IPv6 는 차례 2 의 `PASS up`(브리지 셋 `disable_ipv6=1`, 주소 0) |
| 서비스 기동 | 차례 7 | `systemctl is-active apache2 tomcat10 postgresql@16-main`, WAS `cd /var/lib/tomcat10/webapps && sha256sum -c /var/lib/petition-deploy/war.sha256` | active, `petition.war: OK` |
| 쌍 조건 1, 2 | 차례 7 | WAR: S 두 대와 T 두 대의 `/var/lib/petition-deploy/war.sha256` 이 같음. 설정: 저장소 시험 `SharedCodeTests`(정규화 체크섬과 설치 값). 커널: S 서버마다 `uname -r` 가 T 와 같음. 패키지: 짝마다 `dpkg-query -W -f '\${db:Status-Abbrev} \${Package} \${Version}\n'` 목록(설치 상태 칸 포함, 판 고정용 `t-pkgs/` 와 다른 꼴)을 `t-st/<T 이름>.txt`, `s-st/<S 이름>.txt` 로 떠서 `python3 deploy/tools/pair_packages.py --t-inventory deploy/inventory/t.json --s-inventory $I --t-dir t-st --s-dir s-st --allow-t-only lldpd --allow-t-only libsnmp40t64 --allow-t-only libsnmp-base --allow-t-only libevent-2.1-7t64 --allow-version libevent-core-2.1-7t64` | 같음, OK, 같음, `PASS`. 넘기는 다섯 이름은 T 에만 도는 `lldpd` 단계가 깐 것과 올린 것이다(11-18 T 서버 apt 기록, S 문서 §2-3 "빼는 것"). 그 밖의 차이가 나오면 쌍 조건 2 가 깨진 것이니 멈추고 알린다 |
| 시드 크기 | 차례 7 | dbsvr01 `sudo -u postgres psql -Atc 'select count(*) from petition' petition` | 2,000,000 ±5% |
| 평시 24시간 | 차례 9 | §8 의 명령을 S 이름으로(websvr01 apache2, wassvr01, wassvr02 tomcat10, dbsvr01 postgresql@16-main, 라우터 없음. 창 기록 `k6-civil-petition-sms-windows.jsonl`) | `PASS_Q3_24H`(부하 시작 + 26시간 뒤) |
| 규모 축 | 차례 9 | §8 의 명령. CPU 표본은 wassvr01, wassvr02, websvr01, dbsvr01, hypervisor, 판정은 `scale_verdict.py --inventory $I ...`(라우터 표본 없음). 녹화가 없는 창에서, T 부하는 그대로 둔다 | `PASS_2X_60RPS_30M`(66 CPU 70% 이하는 T 부하를 포함한 값) |
| 시간, 자동 갱신, APM 흔적, 커널 모듈 | 차례 7 | 설치의 `verify` | PASS(서버 4대 kernel-modules) |
| syslog 전달 없음 | 차례 8 뒤 | `verify` 의 `syslog-forward-matches-inventory`, 다섯 대 `ls /etc/rsyslog.d/remote/`, 119(읽기) 관제 서버 ClickHouse(§13 의 읽기 설정) `select count() from lucida.syslog_local where received_at >= '<차례 2 시각 UTC>' and (source_ip like '192.168.131.%' or source_ip like '192.168.132.%' or source_ip like '192.168.133.%')` | PASS, 빈 디렉터리, 0 |
| rsyslog 첫 규칙 | 차례 7 | §7 과 같게 실행기 계정(tb-ops `/root/.ssh/s5-executor`, 66 SNAT 133.1)으로 접속, `sudo -n bash -s` 로 가드 arm 하나, 연결을 닫고 1분 기다림 | VM `/var/log/syslog`, `/var/log/auth.log` 에서 `grep -E -c "$(python3 civil-petition/deploy/tools/pipeline_patterns.py --account opsjob:1450)"` 가 0(거르기와 같은 꼴 정의), `/var/log/opsjobs.log` 에 있음(119 로 가는 길이 없으니 119 는 보지 않는다) |
| 가드 단독 시험 | 차례 7 | §7 의 U8 시운전 절차 2번을 서버 1대(websvr01)에서 | 통과 |
| DPM 흔적 없음 | 차례 7 | `verify` 의 `no-dpm-traces` | PASS |

### 14-5. 66 자원 (2026-11-18 16:15 KST 읽기)

| 항목 | 지금 | S 를 더하면 |
|---|---|---|
| 실행 중 VM vCPU(48 스레드) | 46(기존 6대 24, dm-train 8, T 14) | 58(121%) |
| 실행 중 VM 메모리 할당(251.6GiB) | 102GB | 122GB |
| 66 사용 메모리 하루 최댓값 | 117.9GiB | 최대 약 138GiB(S 20GB 를 모두 쓴다고 보면) |
| 66 CPU(하루 1분 평균의 평균과 최댓값) | 9.4%, 22.7%(10초 순간값 12.6%) | S 2배 시험에서 70% 이하인지 잰다 |
| vmdata(thin, 6.68TiB) | 3.76% | S 할당 240GB 를 모두 써도 약 7.3% |

S 문서 §0-1 의 "할당 24 → 50 vCPU(104%)" 는 dm-train(8 vCPU, 32GB)이 생기기 전 값이다. 메모리와 디스크는 넉넉하다. vCPU 는 할당이 스레드보다 많지만 실측 사용이 낮아 판정은 S 문서 §11 ST2 규모 축(66 CPU 70% 이하, S VM steal 5% 이하)으로 한다.

### 14-6. S 되돌리기

차례 역순: 부하 정지 → VM(§10, 사람) → 66 망(차례 2 의 되돌리기, `--mode down` 기준 `s5-net.before`) → 터널 대역(차례 3) → 비밀값 파일(차례 1). T 를 함께 되돌릴 때는 S 를 먼저 되돌린다(S 기준은 T 가 선 상태에서 떴다).

## 15. 러너 연동 (T4)

설계 §6-1 ~ §6-7, §10 T4. 코드는 `scripts/scenarios/profiles/` 의 VM 실행기 12개(공통부 `vm_executor_common.py`), 66 도우미
`civil-petition/deploy/hypervisor/`, 시험 실행 도구 `scripts/scenarios/vm-executor-trial.py`, 흔적 표 질의 도구
`civil-petition/deploy/tools/trace_table.py` 다. 러너 쪽(늘 열린 ssh 연결, preflight, 5분 평시 점검 읽기)은 rca-scenario-runner 가
가진다. 실행기 계정(VM 의 `opsjob`)과 운영자 계정(`sysop`), 실행기 키(tb-ops `/root/.ssh/t4-executor`)는 T2 가 이미 두었다(§3, §6).
러너 컨테이너 안 경로는 러너 계약 2 대로 `/root/.ssh/vm-ops/`(키 `t4-executor`, `t4-hv`, `known_hosts_civil-petition`, tb-ops 같은
경로를 읽기 전용으로 붙임)다. 실행기와 러너가 같은 경로와 같은 ControlPath(`$CIVIL_PETITION_SSH_CONTROL_DIR/%r@%h:%p`)를 쓴다.

### 15-1. 66 실행기 계정, 키, sudoers, 도우미, rsyslog 거르기

66 에 닿는 변경이라 테스트베드 잠금과 녹화 정지(PAUSE) 창 아래에서 한다. 설치 줄(계정 추가, sudo 꾸러미 설치, rsyslog 재시작)이
66 syslog 를 거쳐 119 에 가므로 녹화 구간과 겹치면 안 되고, 끝난 시각이 `last_66_change` 가 되어 녹화 시작은 그 뒤 2시간 30분부터다.
**66 에는 지금 sudo 가 없다(2026-11-19 조회).** sudoers 방식(결정 2)을 쓰려면 꾸러미 `sudo` 를 하나 더 깐다. 이 꾸러미는 이 도우미
때문에만 있으므로 66 거르기가 sudo 줄을 모두 66 로컬 파일로 돌린다.

| 차례 | 하는 일 | 확인 | 되돌리기 |
|---|---|---|---|
| 1 | tb-ops: 러너 컨테이너에 읽기 전용으로 붙일 키 폴더(러너 계약 2)를 만든다: `install -d -m 0700 /root/.ssh/vm-ops`, T2 의 `/root/.ssh/t4-executor` 와 `/root/.ssh/known_hosts_civil-petition` 을 그 안으로 복사(키 0600). 66 키도 그 안에 만든다: `ssh-keygen -q -t ed25519 -N '' -C hvjob -f /root/.ssh/vm-ops/t4-hv`. 공개 키만 104 `~/.config/testbed/t4-hv.pub`(0600)로 가져온다(화면에 내지 않고 파일로) | `stat -c '%a %n' /root/.ssh/vm-ops/*`, 104 `stat -c '%a %s' ~/.config/testbed/t4-hv.pub` 600 | tb-ops `rm -r /root/.ssh/vm-ops`, 104 `rm ~/.config/testbed/t4-hv.pub` |
| 2 | 104: 도우미 폴더를 임시 폴더로 옮기고(`cp -r civil-petition/deploy/hypervisor <임시>/hv-stage`) 그 안에 root 도우미 설치본, rsyslog 거르기(`05-hvjobs.conf`), 계정 값(`hv.env`)을 만든다: `python3 civil-petition/deploy/hypervisor/build.py --inventory civil-petition/deploy/inventory/t.json --stage <임시>/hv-stage`. 거르기 꼴은 `tools/pipeline_patterns.py`, 계정 값은 `vm_executor_common` 한 곳에서 온다. 허용 표(VMID, NIC, tap)와 probe 주소, 터널 끝 주소는 인벤토리에서 채우고 가드 함수는 `executor_common.GUARD_FUNCTIONS` 다. 저장소에는 설치본이 없고 체크섬만 있다 | `build.py --check` 끝 코드 0, `sha256sum <임시>/hv-stage/t4-hv-exec*` 이 `civil-petition/deploy/hypervisor/t4-hv-exec.sha256.json`(러너 버전 표류 기대값)과 같음 | 임시 폴더 지움 |
| 3 | 104 → 66: `scp -r <임시>/hv-stage root@192.168.200.66:/root/hv-stage`, `scp ~/.config/testbed/t4-hv.pub root@192.168.200.66:/root/hv-stage/runner.pub` | 66 `ls /root/hv-stage` | 66 `rm -r /root/hv-stage` |
| 4 | 66: `bash /root/hv-stage/install-hv-helper.sh install --pubkey /root/hv-stage/runner.pub` | 출력 차례대로 `placed /etc/rsyslog.d/05-hvjobs.conf, rsyslog restarted`, `filter diverts account lines`, `masked user@1460.service`(hvjob 의 사용자 관리자를 띄우지 않음, T4F 확인 필요 1 지휘 세션 결정 (나)), `installed package sudo`, `added account hvjob`, `placed ...`, 이어 check 의 PASS 줄 10개(sudo, 계정 uid 1460, 도우미 둘, sudoers, authorized_keys 강제 명령, 거르기 순서, 거르기 실제 동작, `user@1460.service masked`, sch_netem). 차례 6 의 접속이 되면 mask 가 로그인을 막지 않는다는 확인이다 | `install-hv-helper.sh remove`(계정, sudoers, 도우미를 지우고 `systemctl unmask user@1460.service`, 끝으로 거르기와 logrotate 를 지우고 rsyslog 재시작. sudo 꾸러미는 남김, 지우려면 `apt-get remove sudo`) |
| 5 | tb-ops 호스트(컨테이너는 그 폴더를 읽기만 하므로 호스트에서): 66 호스트 키를 실행기 known_hosts 에 더한다(`ssh -F none -i /root/.ssh/vm-ops/t4-hv -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=/root/.ssh/vm-ops/known_hosts_civil-petition hvjob@192.168.122.1 </dev/null`, 요청이 없어 도우미가 "no request" 로 끝 코드 3) | known_hosts 에 192.168.122.1 한 줄 | 그 줄 지움 |
| 6 | 같은 옵션(StrictHostKeyChecking=yes)으로 `printf 'version\n'`, `printf 'guards\n'`, `printf 'tunnel\n'`, `printf 'link-check 202 net0\n'`, `printf 'qdisc-check tap202i0\n'` 를 stdin 으로 보낸다 | version JSON 이 `t4-hv-exec.sha256.json` 과 같음, guards `{"armed":0,...}`, tunnel 핸드셰이크 나이 150초 이하와 손실 0, link-check `up`, qdisc-check `default` | 없음(읽기) |
| 7 | 거절 확인: `printf 'link-down 201 net0\nexpire_after=60 guard_hold=60\n'`(라우터 상향), `printf 'qdisc-apply tap206i0 100 0 0 0\n...'`(부하기), `printf 'link-restore 202 net0\n'`, `ssh ... hvjob@192.168.122.1 id`(명령 문자열은 무시됨), `ssh -t ...`(pty 거절) | 앞 셋 끝 코드 3, 넷째 "no request" 끝 코드 3, 다섯째 pty 거절 | 없음 |
| 8 | 119 읽기: 차례 4 ~ 7 구간(마지막 hvjob 연결을 닫고 1분 뒤까지) `syslog_local` 에서 출발 192.168.200.66, 꼴은 거르기와 같은 정의 `python3 civil-petition/deploy/tools/pipeline_patterns.py --account hvjob:1460 --extra t4-hv-exec --format clickhouse` 의 출력을 `match(message, '<출력>')` 에 넣어 센 줄 수(분할 조건 `toYYYYMM(received_at)` 과 시각 범위). 손으로 쓴 꼴(낱말 몇 개)로 세지 않는다(11-20 APT4: 손으로 쓴 꼴이 거르기와 같은 틈으로 `user-runtime-dir@1460` 줄을 못 셌다) | 0. 같은 줄은 66 `/var/log/hvjobs.log` 에 있다 | 없음 |

설치는 거르기 파일을 맨 먼저 놓고 실제로 계정 줄을 돌리는지 본 뒤에야 계정을 만든다(리뷰 rv-t4s M1). 그래서 계정 추가 줄도
119 로 가지 않고 차례 8 의 기대 0 이 맞는다. remove 는 거르기를 맨 끝에 지운다. 실행기 계정의 sudo 는 sudoers 의 `!syslog`,
`!pam_session` 으로 줄을 남기지 않는다. 66 `/root/hv-stage` 는 `install-hv-helper.sh check` 가 저장소 판과 견주는 자리라 T4 시험
실행이 끝날 때까지 두고, 그 뒤 `rm -r /root/hv-stage` 로 지운다(공개 키만 들어 있다). 앞 도우미는 `HV_SUDO`, `HV_HELPER_DIR` 를
환경에서 읽는다(시험용). 66 sshd 가 기본값(`PermitUserEnvironment no`, `AcceptEnv LANG LC_*`)이라 밖에서 넣을 수 없다. 66 의
sshd 설정을 바꾸면 이 점을 다시 본다(리뷰 rv-t4s L2).

**VM 설치 기록(버전 표류 기대값, 러너 계약 (라)).** 묶음 전체를 도는 설치는 이제 끝에 `record` 단계로
`/var/lib/petition-deploy/expected.sha256`(그 묶음이 놓은 파일 가운데 비밀값을 채운 파일을 뺀 것의 sha256, 절대 경로, sha256sum 꼴, 0644)을 남긴다(`steps/record.sh`). 빼는 규칙은 렌더 산출물 `meta.json` 의 파일별 `secrets` 표시다(T 에서는 라우터 `/etc/snmp/snmpd.community.conf`, WAS 의 `/etc/tomcat10/Catalina/localhost/petition.xml`). 표시가 없거나 묶음 원본과 어긋나면 기록하지 않고 멈춘다.
이미 설치된 VM 6대에는 한 번 따로 돌린다: `apply.sh --inventory inventory/t.json --host <이름> ... --steps record`(나머지 인자는
§6 과 같다). 확인: VM 마다 `cd / && sha256sum -c --quiet /var/lib/petition-deploy/expected.sha256` 끝 코드 0. 되돌리기: 그 파일 지움
(러너 표류 게이트가 «missing» 으로 멈춘다). 설치 기록을 남긴 뒤 운영자가 설정을 바꾸면 표류로 잡히므로, 의도한 변경 뒤에는
같은 명령으로 기록을 다시 남긴다.

### 15-2. 러너가 할 일(rca-scenario-runner, 이 저장소 밖)

- VM 6대와 66 에 늘 열린 ssh 연결 하나씩. 옵션은 실행기와 같다(`-F none -i <키> -o IdentitiesOnly=yes -o BatchMode=yes
  -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/root/.ssh/vm-ops/known_hosts_civil-petition -o ConnectTimeout=10
  -o ControlPath=$CIVIL_PETITION_SSH_CONTROL_DIR/%r@%h:%p`, 기본 `/app/state/ssh-control`). 실행기의 run 은 그 연결이 없으면
  거절하고(새 연결은 녹화에 새 관리망 연결을 더한다), cleanup 과 recovery 는 새 연결로라도 간다.
- 5분 평시 점검 읽기는 실행기 계정의 `sudo -n bash -s` 꼴로(설계 §6-2), db01 `last.json` 가져오기 포함(§6-4).
- preflight 의 66 쪽 검사(터널, 가드 잔여, 도우미 체크섬)는 15-1 차례 6 의 읽기 동작을 쓴다.
- 평시 운영자 세션(설계 §6-2 운영자 경로): VM 목록은 `operator_session.py --list-nodes`(한 줄 JSON) 에서만 읽고(못 읽으면
  세션을 돌리지 않고 사유를 남김), 그 가운데 고르게 하나를 30 ~ 90분 고른 무작위 간격으로
  `python3 /opt/lucida/scenario-contracts/profiles/operator_session.py --node <VM> --check` 로 150초 제한(CLI 안 90초 + 60초)에 부른다.
  끝 코드 0 성공, 75 는 실행기 운영자 세션이 그 VM 을 쥐고 있음(5분 뒤 같은 VM, 세 번 이어지면 다른 VM), 124 는 CLI 가 제 제한에
  세션을 끝냄, 그 밖은 실패. 마지막 성공이 180분보다 오래되면 preflight 가 이 도메인 주입을 막는다.
- 미끼(U7): `operator_session.py --node <VM> --decoy-change war_redeploy|config_reapply`, 미끼 정책 `vm_hold_sec`(96 ~ 1878초, 녹화된 주입 길이 전체 범위) 안에서 뽑은 간격 뒤 `--decoy-revert <같은 종류>`(§15-4 차례 9). vm.service 실행기 그 자체를 무해한 값으로 돌리고, 각 호출 뒤 앱 health 를 was 단계와 같은 120초까지 기다린다. 미끼 호출만 따로 CLI 안 제한이 단계 170초, 전체 240초이고 러너는 300초로 부른다(평시 조회 90, 150초는 그대로). 옛 러너(07de13b)는 VM 대상과 `vm_hold_sec` 가 든 정책을 검증 오류로 거절해 다음 주기 시작 때 큐가 멈추므로 러너 판을 먼저 올린다. war 미끼의 반은 녹화가 끝난 뒤(식힘 끝) 되돌리고, 그때는 `--decoy-change --guard-sec <초>`(660 ~ 16000)로 가드를 녹화 너머로 걸며 러너가 그 미끼가 알린 파일(`@@ decoy-changed`)의 표류와 그 노드의 가드 하나만 봐준다. 식힘 끝 되돌리기가 실패하면 큐가 멈춘다. config 미끼는 장애 전 되돌림만 한다(D-A). war 미끼의 변형은 미끼마다 새 표지로 실행기가 만들고 되돌리기가 지운다(D-B).

### 15-3. 시험 실행(설계 §10 T4 "시험 실행", "자가 복구 실측", 녹화 아님)

실행기에는 시나리오 계약이 없다. 시험 실행은 러너 컨테이너 안에서 `vm-executor-trial.py` 로 한다. 계약 JSON 하나를 그 호출에만
묶고 catalog 와 registry 는 바꾸지 않는다. 먼저 `--live` 없이 돌려 argv 와 확인 문자열을 보고, 같은 계약으로 `--live --confirm <그 문자열>`.

| 차례 | 하는 일 | 확인 | 되돌리기 |
|---|---|---|---|
| 0 | 녹화 정지(PAUSE), 테스트베드 잠금, 다른 도메인 녹화 없음. 러너의 늘 열린 연결 7개 살아 있음. 한 VM 에서 실행기 연결로 `true` 를 한 번 친 뒤 그 VM `/var/log/syslog` 와 `/var/log/opsjobs.log` 에서 `pam_unix(sudo:session): session closed for user root` 가 어느 쪽에 남는지 본다(리뷰 rv-t4s M3) | 큐 상태, `ssh -O check` 7개. syslog 쪽에 남으면 그 줄은 119 로 가므로 VM sudoers 에 `Defaults:opsjob !pam_session` 을 둘지 T2 소유자와 지휘 세션이 정하고, 흔적 표 도구의 "VM sudo 세션 닫힘 줄" 판정(주입 창 ≤ 평시 창 최댓값)을 본다 | 없음(읽기) |
| 1 | 실행기 종류마다 한 건씩, 한 번에 하나: preflight → run → 피해 신호가 판정 기준을 넘는지 부하기 요약으로 봄(설계 §6-3) → cleanup → recovery. 시작, 끝 시각 기록 | run 끝 코드 0, cleanup 0, recovery 0, 15분 안에 부하기 비정상 비율과 진입 p95 평시 대역 | 같은 계약으로 cleanup. 안 되면 그 VM 의 `/var/lib/opsjobs/<작업>.undo` 를 root 로 돌림(가드의 되돌림 본문). vmhost.stress memprocs 는 되살릴 유닛이 정지에 걸려(deactivating) 있으면 cleanup 과 되돌림 본문이 60초 뒤 그 유닛에만 `systemctl kill -s SIGKILL` 을 하고 `reset-failed`, `start --no-block` 뒤 활성을 기다린다(합 180초 상한, 넘으면 실패로 끝나 DIRTY, v4 REVIVE). 그래도 남으면 손으로 같은 순서(`systemctl kill -s SIGKILL <유닛>`, `systemctl reset-failed <유닛>`, `systemctl start <유닛>`)를 한다. 66 은 `printf 'link-restore <vmid> <netN>\n' \| sudo /usr/local/sbin/t4-hv-exec-root`(root), tap 은 우리 핸들 1a7e 일 때만 `tc qdisc del dev <tap> root` |
| 1-1 | router.config 와 vm.service 시험 실행 구간을 119 에서 읽는다(설계 §6-2 운영자 경로) | `syslog_local` 에 그 VM 출발 운영자 경로 줄 넷: `Accepted publickey for sysop from <운영자 출발 주소>`, `session opened for user sysop(uid=1000)`, `sysop : TTY=pts/<N> ; PWD=/home/sysop ; USER=root ; COMMAND=...`, `session closed for user sysop` 가 각각 1건 이상(`trace_table.py` 둘째 줄의 운영자 경로 줄 수). 하나라도 0 이면 그 실행기를 녹화에 쓰지 않는다 | 없음(읽기) |
| 2 | 자가 복구 실측: 하이퍼바이저 쪽 1건(`vmlink.state`)과 라우터 쪽 1건(`router.qdisc`)은 cleanup 대신 가드를 앞당겨 발화시킨다(`--max-injection 1m` 으로 run, 기한 = 1분 + 600초, 기다림. 또는 U8 시운전 4번처럼 타이머를 손으로 앞당김) | 66 `link-state` 가 `up`, 라우터 root qdisc 가 기본값, 가드 잔여 0 | 발화가 안 되면 차례 1 의 되돌리기 |
| 3 | 실행기마다 흔적 표 한 줄: `trace_table.py`(흔적 표 문서 §1) | 표의 빈칸 0, Q7 판정 | 없음(읽기) |
| 4 | 격리 Q2: 시험 실행 중 tb-cp, tb-w1 ~ 3 의 CPU, 메모리가 평시 같은 시각 대비 ±5%p 안 | 119 읽기 | 넘으면 이 도메인 부하를 낮추고 다시 |
| 5 | 라우터 재시작 변형 구간의 `syslog_local` 에 `netem` 낱말 0(설계 §2-4 예외). 닿으면 거르기 보완 전에는 그 변형을 녹화에 쓰지 않는다 | 119 읽기 | 없음(읽기) |
| 6 | 끝: 가드 잔여 0(VM 6대와 66), DIRTY 0, PAUSE 풀기 | 러너 preflight | 잔여가 있으면 차례 1 의 되돌리기 |

### 15-4. 운영자 단말 (설계 §6-2 운영자 경로, Q35)

운영자 명령은 tb-ops 에 덧붙인 주소(인벤토리 `hypervisor.operator_addr`, T 는 192.168.122.21)에서 운영자 단말 키로 VM 에 실제
ssh 로그인해 친다. 66 이 그 연결을 관리 브리지 둘째 주소(관리망 `operator_host_addr`, T 는 192.168.127.5)로 SNAT 하므로 VM 은
실행기(192.168.127.1)와 다른 출발 주소로 본다. 15-1 과 같이 66 에 닿는 변경이라 테스트베드 잠금과 녹화 정지 창에서 하고, 끝난
시각이 `last_66_change` 다. VM 쪽 변경(키, 관리 보호 표)과 평시 운영자 세션도 같은 창에서 시작한다.

| 차례 | 하는 일 | 확인 | 되돌리기 |
|---|---|---|---|
| 0 | 읽기: 두 주소가 비어 있는지. tb-ops `ip -br addr`, 66 `ip -br addr show vmbr11` 과 `ip neigh show 192.168.122.21`, 66 의 122 대역 DHCP 범위(tb-nat 설정)에 192.168.122.21 이 들지 않는지, VM 6대 관리 주소(인벤토리)와 겹치지 않는지 | 둘 다 쓰는 곳 없음. 쓰이고 있으면 멈추고 인벤토리 값을 바꿀지 지휘 세션에 묻는다 | 없음 |
| 1 | tb-ops 호스트: 키 `ssh-keygen -q -t ed25519 -N '' -C sysop-terminal -f /root/.ssh/vm-ops/t4-operator`(실행기 키와 따로, 0600). 공개 키만 104 `~/.config/testbed/t4-operator-terminal.pub` 로 가져온다(인벤토리 `accounts.operator.terminal_pubkey_file`) | 키 파일 0600, 러너 컨테이너 안 `/root/.ssh/vm-ops/t4-operator` 가 읽힘(읽기 전용 마운트 그대로) | 두 파일 지움 |
| 2 | tb-ops 호스트: 먼저 읽기로 192.168.122.20 이 netplan 에 정적 주소로 적혀 있는지(cloud-init 이 만든 `/etc/netplan/50-cloud-init.yaml` 의 `ethernets.<ID>.addresses`, DHCP 면 멈추고 지휘 세션에 묻는다)와 그 NIC 의 netplan ID 를 본다. cloud-init 망 설정이 켜져 있으면 그 파일은 재부팅 때 다시 쓰일 수 있으므로 **그 파일은 고치지 않고**, cloud-init 이 쓰지 않는 따로 파일 `/etc/netplan/60-operator-terminal.yaml`(0600, root)을 둔다: `network: {version: 2, ethernets: {<같은 ID>: {addresses: [192.168.122.21/24]}}}`. netplan 은 같은 ID 의 `addresses` 목록을 파일 이름 순서로 이어 붙이므로 50 의 .20 이 앞(주 주소), 60 의 .21 이 뒤(같은 대역의 둘째 주소, 기본 출발 주소가 아님)다. cloud-init 망 설정을 끄는 길은 쓰지 않는다(tb-ops 의 다른 망 설정까지 손이 가므로). `netplan generate` 로 문법만 보고 `netplan get ethernets.<ID>.addresses` 가 [.20, .21] 순서인지 본 뒤, 지금 바로는 `ip addr add 192.168.122.21/24 dev <그 NIC>` 로 올린다(`netplan apply` 는 러너 연결을 흔들 수 있어 쓰지 않는다) | `ip -br addr` 에 두 주소가 .20, .21 순서. **`ip route get 192.168.127.2` 의 src 가 192.168.122.20 그대로**(바뀌면 실행기 연결이 .21 에서 나가 66 hvjob 키와 VM 실행기 키의 `from=` 에 막히므로 바로 되돌린다). 재부팅 뒤 확인 한 줄: `ip -4 -o addr show dev <NIC>` 의 첫 줄이 .20, 둘째 줄이 .21 이고 `ip route get 192.168.127.2` 의 src 가 .20(러너 preflight 의 늘 열린 연결이 서면 .20 쪽은 같은 뜻) | `ip addr del 192.168.122.21/24 dev <NIC>`, `rm /etc/netplan/60-operator-terminal.yaml`, `netplan generate` |
| 2-1 | 이미 차례 2 를 옛 판(cloud-init 파일에 .21 을 덧붙임)으로 한 tb-ops 에만: `50-cloud-init.yaml` 에서 덧붙인 .21 줄을 지워 그 파일을 차례 2 앞 모습으로 돌리고(백업이 있으면 그것으로), 위 따로 파일 `60-operator-terminal.yaml` 을 둔다. 지금 올라 있는 주소는 그대로 두므로 연결은 흔들리지 않는다 | `netplan generate` 성공, `netplan get ethernets.<ID>.addresses` 가 [.20, .21] 순서, `50-cloud-init.yaml` 에 .21 없음, `ip route get 192.168.127.2` 의 src .20 | `60-operator-terminal.yaml` 지우고 50 파일을 고치기 앞 모습으로 |
| 3 | 104: §4 와 같이 66 파일 넷을 다시 렌더한다. 바뀌는 것은 `t4-net`(관리 브리지 `address 192.168.127.5/24`, 운영자 SNAT post-up 과 pre-down)과 `t4-net.rules`(T4-FWD 에 운영자 ssh 허용 한 줄)뿐이다 | 지금 66 파일과의 차이가 그 줄들뿐(`diff`) | 이전 파일을 다시 놓음 |
| 4 | 66: `iptables-save > /root/t4o.before`. 파일 둘을 같은 경로에 놓고 `iptables-restore --noflush /etc/network/t4-net.rules`(두 전용 체인을 통째로 바꿈, 규칙 파일 머리 주석) 다음 `ifup vmbr11`(다시 돈 post-up 은 `-C` 확인으로 한 벌, 새 주소와 운영자 SNAT 이 더해진다). `ifdown` 과 `ifreload -a` 는 쓰지 않는다 | `ip -br addr show vmbr11` 에 127.1 과 127.5. `iptables-save > /root/t4o.after` 를 가져와 `hv_iptables_check.lines_of` 로 견준 차이가 늘어난 줄 둘(`-A POSTROUTING -s 192.168.122.21/32 -o vmbr11 ... SNAT --to-source 192.168.127.5`, `-A T4-FWD -s 192.168.122.21/32 -d 192.168.127.0/24 -o vmbr11 ... ACCEPT`)뿐이고 없어진 줄 0. 러너의 늘 열린 연결 7개가 `ssh -O check` 로 살아 있음 | `iptables -t nat -D POSTROUTING -s 192.168.122.21 -o vmbr11 -p tcp --dport 22 -j SNAT --to-source 192.168.127.5`, `ip addr del 192.168.127.5/24 dev vmbr11`, 이전 파일 둘을 놓고 `iptables-restore --noflush` |
| 4-1 | 104: 되돌리기 길이 살아 있는지 한 번 붙어 본다: `ssh -o BatchMode=yes -J root@192.168.200.66 sysop@192.168.127.21 true`(계정 `sysop`, 104 사용자 기본 키, 출발은 66 관리 브리지 주 주소 192.168.127.1, 아래 "104 설치 경로" 문단) | 끝 코드 0. 안 되면 차례 5 로 가지 않는다(키를 묶은 뒤 잘못되면 되돌릴 길이 없다) | 없음(읽기) |
| 5 | 104: VM 6대(loadgen 포함, 관리 보호 표가 같은 틀)에 `apply.sh --inventory inventory/t.json --host <이름> ... --steps "accounts firewall verify"`(나머지 인자는 §6 과 같다), 이어서 `--steps record`(설치 기록 다시) | verify 의 `mgmt-guard` 가 운영자 주소 받아들임 줄까지 확인. verify 의 `account-keys-from`: VM 의 `~opsjob/.ssh/authorized_keys` 키 줄이 모두 `from="192.168.127.1" ` 로 시작하고, `~sysop/.ssh/authorized_keys` 에 `from="192.168.127.5" ` 로 시작하는 줄 하나. `sha256sum -c --quiet` 끝 코드 0 | 이 판 앞 묶음(45dc361)으로 같은 단계. 104 의 설치 경로는 운영자 104 키라 실행기 키와 상관없이 된다 |
| 5-1 | 실행기 키 `from=` 확인(이미 붙은 늘 열린 연결은 키를 다시 보지 않으므로 다시 연 연결로 본다). VM 하나씩, 앞 VM 이 끝나면 다음: tb-ops 호스트에서 그 VM 의 마스터를 닫고(`ssh -F none ... -o ControlPath=<제어 폴더>/opsjob@<관리 주소>:22 -O exit opsjob@<관리 주소>`) 러너 감시가 다시 열 때까지 기다린다 | 다시 연 마스터가 `ssh -O check` 로 살아 있음(1분 안), 그 VM `/var/log/auth.log` 의 새 로그인 출발이 192.168.127.1. 6대 모두 끝나면 늘 열린 연결 7개(66 포함) 생존과 5분 평시 점검 읽기 한 바퀴 성공 | 다시 열리지 않으면 그 자리에서 멈추고 그 VM 만 이 판 앞 묶음으로 `--steps accounts`(104 경로라 실행기 키 없이 된다, 아래 문단). 나머지 VM 은 하지 않는다 |
| 6 | tb-ops 호스트: 운영자 세션 한 번(조회만): 러너 컨테이너 안에서 `python3 /opt/lucida/scenario-contracts/profiles/operator_session.py --node web01 --check` | 끝 코드 0. web01 `/var/log/auth.log` 에 `Accepted publickey for sysop from 192.168.127.5`, `session opened for user sysop`, `sudo: sysop : TTY=pts/`, `session closed for user sysop`. 같은 줄이 119 `syslog_local` 에도(1분 안). `opsjobs.log` 로 돌려진 운영자 줄 0 | 없음(읽기 세션) |
| 7 | 거절 확인: 운영자 단말 키로 출발 주소를 묶지 않고(`-b` 없이, 출발 192.168.127.1) `sysop@<web01 관리 주소>` 에 붙어 본다. 실행기 키로 `-b 192.168.122.21 -o ControlPath=none` 을 주어 `opsjob@` 에도 붙어 본다 | 둘 다 `from=` 이 맞지 않아 키 거절(끝 코드 255). 출발 주소 분리가 코드가 아니라 키로 강제된다 | 없음 |
| 8 | 러너: 평시 운영자 세션 일정을 켠다(러너 판 T4O, 15-2). **tb-ops 의 testbed-services 사본을 `--list-nodes` 가 있는 판으로 먼저(또는 같은 창에서 함께) 갱신한다.** 새 러너가 `--list-nodes` 없는 사본과 돌면 평시 세션을 돌리지 않고 180분 뒤 이 도메인 preflight 가 막힌다. (T4O 때의 조건이고 main 짝 07de13b, 87eb1c6 으로 이미 채워져 있다.) 사본이 차례 9 판(7b9f933 이후)이면 거꾸로 하지 않는다: 러너를 먼저, 차례 9 의 순서를 따른다. 첫 세션은 1 ~ 10분 안 | 러너 state 의 마지막 성공 시각, preflight `operator_routine_age_sec` | 러너 이전 판 |
| 9 | 미끼(U7, T4U): **러너 T4U 판을 먼저** 올리고(옛 러너는 VM 대상이 든 미끼 정책을 거절해 미끼 계획 단계에서 큐가 멈춘다), 그 다음 tb-ops 의 testbed-services 사본(`registry/decoy-deployments.json` 의 VM 대상 셋과 `operator_session.py --decoy-change`, `--decoy-revert`)을 갱신한다. war 미끼의 릴리스는 미끼마다 실행기가 그 자리에서 만들므로(D-B) WAS 에 미리 놓을 것은 없다(T4U-4 의 `--steps was` 한 번은 없앴다). 이어서 손 확인(아래 9-1, 9-2) | 아래 9-1, 9-2 | 정책 파일을 앞 판으로(러너는 VM 대상 없이 돈다), 놓은 릴리스 파일은 지워도 된다(미끼만 쓴다) |
| 9-1 | 무해 판정, 종류마다 한 번(war_redeploy 는 was01, was02 각 한 번, config_reapply 는 web01). 104 에서 먼저 `python3 civil-petition/deploy/tools/decoy_probe.py sample --inventory civil-petition/deploy/inventory/t.json --seconds 1500 --out <임시 폴더>/decoy-<VM>.jsonl` 을 띄운다(부하기 라이브 문서를 10초마다 남기는 한 세션, 부하기는 119 로 syslog 를 보내지 않는다). 그 다음 러너 컨테이너 안에서 `operator_session.py --node <VM> --decoy-change <종류>`, 10분 뒤 `--decoy-revert <종류>`. 시작, 끝 시각(KST 초)을 적는다 | 두 호출 끝 코드 0. `decoy_probe.py judge <파일> --from <바꾸기 시각> --to <되돌리기 끝 + 5분>` 이 `harmless`(끝 코드 0): 그 창의 모든 표본에서 `check_failed_rate` 1% 이하(404 포함 k6 검사 실패), `http_abnormal_rate` 1% 이하(5xx, 응답 없음), `http_p95_ms` 800ms 이하(모든 요청, 30초 창). 그 창의 새 알람 수는 적어만 둔다(판정에 쓰지 않는다. 계획된 재시작이 만드는 알람과 로그 줄은 현실의 배포 소음이라 미끼에서도 허용한다, 11-21 지휘 세션 결정 D2, PLAN C7). WAR 는 `cd /var/lib/tomcat10/webapps && sha256sum -c /var/lib/petition-deploy/war.sha256` 끝 코드 0, 사이트 설정은 `expected.sha256` 확인 끝 코드 0. 그 VM 의 운영자 로그인 둘과 sudo 줄이 주입과 같은 꼴(백업 `.bak`, war 는 `systemctl restart tomcat10`, config 는 `systemctl restart apache2`, 되돌리기는 복사, 재시작, 백업 지움 순서). `harmful`(사용자 영향 숫자: `check_failed_rate`, `http_abnormal_rate`, `http_p95_ms` 만)이면 그 종류의 `kind_weights` 를 0 으로 내린 정책을 올리고 지휘 세션에 알린다. `not enough to judge`(끝 코드 2)면 표본을 다시 뜬다 | 미끼가 걸리면 `--decoy-revert`, 안 되면 실행기 가드가 `vm_hold_sec` 최대 + 600초 뒤 되돌림 |
| 9-2 | 거듭 바꾸고 재시작(리뷰 R4, war 미끼와 주입은 바꾸기와 tomcat10 restart): was01 에 war_redeploy 를 `--decoy-change`, `--decoy-revert` 짝으로 5번 잇달아(짝 사이 2분). 처음 앞과 마지막 뒤에 `ps -o rss= -C java`(tomcat10 RSS, KiB)와 `grep -c 'memory leak' /var/log/tomcat10/catalina.out`(없으면 `journalctl -u tomcat10 --since <시작> | grep -c 'memory leak'`)를 104 설치 경로로 읽는다. 9-1 과 같이 `decoy_probe.py` 로 그 창을 남긴다 | 다섯 짝 모두 끝 코드 0, 판정 `harmless`. RSS 증가가 처음 값의 20% 이하이고 누수 경고가 늘지 않음. 넘으면 war_redeploy 무게를 0 으로 내리고 지휘 세션에 알린다(녹화 며칠 동안 쌓일 꼴) | 다섯 짝을 멈추고 마지막 짝의 `--decoy-revert` |

**192.168.122.21 이 사라지면.** 운영자 세션의 `ssh -b 192.168.122.21` 이 묶을 주소가 없어 실패한다. 그러면 평시 운영자 세션이 모두 실패해 마지막 성공 뒤 180분에 preflight 가 이 도메인 주입을 막고, router.config, vm.service 와 미끼는 운영자 세션이 실패해 run 이 실패하고 실행기가 root 로 되돌린다. 재부팅 뒤 확인 한 줄(차례 2)이 이것을 미리 본다. 고침은 차례 2 의 `ip addr add`(따로 파일이 있으면 다음 재부팅에도 남는다).

**104 설치 경로(잠김 없는 되돌리기).** `apply.sh` 는 104 에서 `ssh -o BatchMode=yes ... -J root@192.168.200.66 sysop@<VM 관리 주소>` 로 들어간다. 계정은 운영자 `sysop`, 키는 104 사용자 자신의 ssh 키(`-i` 없음, 그 공개 키가 인벤토리 `accounts.operator.pubkey_file`, T 는 `~/.config/testbed/t4-operator.pub`), 출발 주소는 66 이 관리 브리지로 여는 연결이라 66 관리 주소 192.168.127.1 이다. 이 키 줄은 `from=` 없이 그대로 놓이고(`install -m 0600 ... secrets/sysop.pub`, 운영자 단말 줄만 그 뒤에 `from=` 으로 덧붙음), verify `account-keys-from` 도 운영자 쪽은 단말 줄 하나만 본다. 그래서 실행기 키와 운영자 단말 키의 `from=` 이 무엇이든 104 에서 VM 으로 들어가 이전 묶음을 놓을 수 있다(시험 `test_the_install_path_from_104_is_not_bound`).

S 는 같은 tb-ops 주소와 같은 키를 쓰고 66 이 S 관리 브리지에서 192.168.133.5 로 SNAT 한다(인벤토리 s.json, 공개 키는
`~/.config/testbed/s5-operator-terminal.pub` 에 같은 키를 둔다). S 에 적용하는 차례는 §15-5 다.

되돌리기 순서: 러너 일정 끔(8) → VM 이전 묶음(5, 실행기 키의 `from=` 도 함께 빠진다) → 66(4) → tb-ops 주소(2) → 키(1). 66 hvjob 키는 처음부터 `from="<runner_addr>"`(192.168.122.20)로 묶여 있어 이 절과 상관없다. 되돌린 뒤에도 실행기 run 은 운영자 세션이
실패하므로 router.config, vm.service 는 실패로 끝나고 root 로 되돌린다(운영자 경로 없이 원인 흔적을 남기지 않는다).

### 15-5. S 연동 (ST4, S 문서 §7)

S(`civil-petition-sms`)는 T4 실행기 12개 가운데 서버, DB, 부하기 쪽 일곱(`vmhost.stress`, `vmhost.job`, `vmhost.firewall`,
`vm.service`, `vmdb.lock`, `vmdb.workload`, `vmload.north_south`)을 그대로 쓴다. 새 실행기 코드는 없다(S 문서 §7-1). S 의 표(VM,
관리 주소, 업무 주소, 업무 NIC, 보호 주소)는 `vm_executor_common.derive_testbed` 가 S 인벤토리에서 읽는다(러너 컨테이너 안에서는
`CIVIL_PETITION_DEPLOY_DIR/inventory/s.json`, 러너가 S VM 을 읽는 파일과 같다). registry 위치는 `petition-sms-<VM>`, 미끼 대상은
`civil-petition-sms-vm` 의 셋이다. 키는 실행기 `s5-executor`, 운영자 단말 `t4-operator`(T 와 같은 키, §15-4 끝 문단), 호스트 키
`known_hosts_civil-petition-sms` 이고 셋 다 러너의 키 폴더(`/root/.ssh/vm-ops/`)에 둔다. 66 도우미는 하나이고 probe 표에 S 서버
업무 주소 넷이 붙는다(`vmhost.firewall` 적용 직후 66 에서 그 서버를 핑, S 문서 §3-6 규칙 3). S 는 66 쪽 실행기(`vmlink.*`)와
라우터가 없다.

가 단계(코드와 시험)에서는 적용하지 않았다. 아래는 나 단계(66 변경 창) 순서다. 66, tb-ops, S VM 에 닿는 차례는 테스트베드 잠금과
녹화 정지(PAUSE) 창 아래에서 하고, 끝난 시각이 `last_66_change` 다. 순서에 걸린 것이 둘 있다. (1) 러너는 이 판의 짝(ST4 러너 판)을
먼저 올린다. 옛 러너는 미끼 정책의 `civil-petition-sms` 도메인을 몰라 검증 오류로 거절하고 다음 주기 시작 때 큐가 멈춘다(S 문서
§7-6 첫 행). (2) tb-ops 의 testbed-services 사본을 이 판으로 바꾸면 `t4-hv-exec.sha256.json`(러너가 66 도우미 표류를 보는 기대값)이
S probe 주소가 든 값으로 바뀐다. 66 도우미를 먼저 다시 깔지 않으면 T preflight 가 도우미 표류로 막힌다. 거꾸로 차례 2 에서
도우미가 새 판이 된 뒤 차례 6(사본 갱신) 전까지는 러너의 T 기대값이 옛 값이라, T 의 66 도우미 표류
(`hypervisor t4-hv-exec-root installed <새 sha> != repository <옛 sha>`)가 계속 나는 것이 정상이다(PAUSE 아래라 녹화 영향 없음,
되돌리기의 6 에서 2 사이도 같다). 그 사이의 표류 확인은 S 호스트만 본다(S 는 66 대상이 없다).

| 차례 | 하는 일 | 확인 | 되돌리기 |
|---|---|---|---|
| 0 | 읽기: 러너 `GET /api/live-queue` 와 실행 목록에서 도는 실행 0, PAUSE 있음. 104 `ssh-keygen -lf ~/.config/testbed/s5-operator-terminal.pub` 와 `ssh-keygen -lf ~/.config/testbed/t4-operator-terminal.pub` 의 지문이 같음(같은 단말 키, 지문만 본다. 다르면 차례 4 의 sysop `from=` 줄이 다른 키를 묶어 차례 7 이 실패한다). tb-ops `ls -l /root/.ssh/s5-executor /root/.ssh/vm-ops/`. 104 `ssh-keygen -F 192.168.133.11 -f ~/.ssh/known_hosts_civil-petition-sms`(S VM 만들 때 66 을 거쳐 받은 호스트 키, §14-3 차례 4) 를 다섯 관리 주소마다 | 도는 실행 0, `s5-executor` 0600, 다섯 주소 모두 찾음 | 없음 |
| 1 | tb-ops 호스트: `install -m 0600 /root/.ssh/s5-executor /root/.ssh/vm-ops/s5-executor`. 104 의 `~/.ssh/known_hosts_civil-petition-sms` 에서 다섯 관리 주소 줄만 뽑아(`ssh-keygen -F <주소> -f ...` 의 키 줄) tb-ops `/root/.ssh/vm-ops/known_hosts_civil-petition-sms`(0600)로 옮긴다. 처음 접속에서 받는 꼴(`accept-new`)은 쓰지 않는다 | `stat -c '%a %n' /root/.ssh/vm-ops/s5-executor /root/.ssh/vm-ops/known_hosts_civil-petition-sms` 600, 러너 컨테이너 안에서 두 파일이 읽힘(읽기 전용 마운트 그대로), `ssh-keygen -F` 다섯 주소 | 두 파일 지움 |
| 2 | 104 → 66: 66 도우미 다시 만들기와 깔기(§15-1 차례 2 ~ 4 그대로, `build.py --inventory civil-petition/deploy/inventory/t.json --stage <임시>/hv-stage`). 설치는 같은 파일이면 건너뛰므로 바뀌는 것은 root 도우미 하나다 | `build.py --check` 끝 코드 0, `install-hv-helper.sh check` PASS 전부, `printf 'version\n'` JSON 이 이 판의 `t4-hv-exec.sha256.json` 과 같음, `printf 'probe 192.168.131.11\n...'` 끝 코드 0(S 업무 주소), `printf 'probe 192.168.131.1\n...'` 끝 코드 3(표에 없음), 러너의 늘 열린 66 연결 생존 | 앞 판 사본으로 같은 `install`(그 판의 도우미를 다시 놓는다) |
| 3 | 104 → 66: S 망 파일 둘 다시 렌더(`render.py --inventory civil-petition/deploy/inventory/s.json --hypervisor <임시>/s5-hv`). ST2 때 놓인 판과 다른 것은 운영자 칸뿐이다: `s5-net` 의 관리 브리지 `address 192.168.133.5/24`, 운영자 SNAT post-up, pre-down 두 줄, `s5-net.rules` 의 S5-FWD 운영자 ssh 허용 한 줄. 66: `iptables-save > /root/s5o.before`, 파일 둘을 같은 경로에, `iptables-restore --noflush /etc/network/s5-net.rules` 다음 `ifup vmbr14`(`ifdown`, `ifreload -a` 는 쓰지 않는다) | 지금 66 파일과의 `diff` 가 위 줄들뿐. `ip -br addr show vmbr14` 에 133.1 과 133.5. `iptables-save > /root/s5o.after` 를 `hv_iptables_check.lines_of` 로 견준 차이가 늘어난 줄 둘(`-A POSTROUTING -s 192.168.122.21/32 -o vmbr14 ... SNAT --to-source 192.168.133.5`, `-A S5-FWD -s 192.168.122.21/32 -d 192.168.133.0/24 -o vmbr14 ... ACCEPT`)뿐이고 없어진 줄 0. T 의 늘 열린 연결 7개와 S 부하 비정상 0 | `iptables -t nat -D POSTROUTING -s 192.168.122.21 -o vmbr14 -p tcp --dport 22 -j SNAT --to-source 192.168.133.5`, 앞 판 `s5-net.rules` 로 `iptables-restore --noflush`, `ip addr del 192.168.133.5/24 dev vmbr14`, 앞 판 `s5-net` 을 다시 놓음 |
| 3-1 | 104: 되돌리기 길 확인 `ssh -o BatchMode=yes -o UserKnownHostsFile=~/.ssh/known_hosts_civil-petition-sms -J root@192.168.200.66 sysop@192.168.133.11 true`(§15-4 "104 설치 경로") | 끝 코드 0. 안 되면 차례 4 로 가지 않는다 | 없음(읽기) |
| 4 | 104: S VM 5대(부하기 포함)에 `apply.sh --inventory inventory/s.json --host <이름> ... --steps "accounts firewall verify"`, 이어서 `--steps record`(나머지 인자는 §14-3 차례 5 와 같다). 한 대씩 | verify 의 `mgmt-guard`(관리 보호 표의 133.5 받아들임 줄)와 `account-keys-from`(`~opsjob` 키 줄 모두 `from="192.168.133.1" `, `~sysop` 에 `from="192.168.133.5" ` 줄 하나)이 PASS, 나머지도 PASS. 지금 S 의 verify 가 이 두 항목만 FAIL 인 것(11-20)이 풀린다. `cd / && sha256sum -c --quiet /var/lib/petition-deploy/expected.sha256` 끝 코드 0 | 이 판 앞 묶음으로 같은 단계(104 경로라 실행기 키와 상관없이 된다) |
| 5 | 러너 ST4 판 배포(러너 저장소 쪽 절차, ST4-R). 먼저 S 스위치를 비운 채로 올리고, 컨테이너 안에서 S 인벤토리 읽기(`vm_ops.load_inventory_domain` 이 S 5대와 133.x 를 냄)와 배포 폴더의 `inventory/pair-expected.json` 을 본 뒤, 러너 환경에 `CIVIL_PETITION_SMS_OPS=1`, `PETITION_SMS_ARCHIVE_STATE_DIR=/app/state/vm-ops/civil-petition-sms/petition-archive` 를 넣고 다시 띄운다. 두 값이 비어 있으면 S 운영은 꺼진 채다(S 마스터가 서지 않는다). S VM 5대의 늘 열린 연결과 5분 평시 점검 읽기가 선다 | 러너 로그 오류 0, S 다섯 마스터가 `ssh -O check` 로 살아 있음, S 호스트의 평시 점검 읽기 한 바퀴 표류 `[]`(T 의 66 도우미 표류는 차례 6 전까지 정상, 절 머리), 미끼 정책 검증 오류 0 | 두 변수를 비우고 다시 띄움(S 마스터가 `-O exit` 로 닫히고 S 읽기와 세션이 멈춤, T 영향 없음). 그래도 안 되면 러너 앞 판 |
| 5-1 | 실행기 키 `from=` 확인: S VM 하나씩 러너 마스터를 닫고 다시 열리기를 기다린다(§15-4 차례 5-1 과 같은 꼴, 주소만 133.x) | 다시 연 마스터 생존(1분 안), 그 VM `/var/log/auth.log` 새 로그인 출발이 192.168.133.1 | 다시 열리지 않으면 멈추고 그 VM 만 앞 묶음으로 `--steps accounts` |
| 6 | tb-ops: testbed-services 사본을 이 판으로(§15-4 차례 9 와 같은 git archive, 표지, md5). 차례 2 와 차례 5 뒤에만 | 러너가 다음 주기 미끼 계획을 검증 오류 없이 세움(S 대상 셋 포함), T preflight 의 66 도우미 표류 0, `operator_session.py --list-nodes --domain civil-petition-sms` 가 `["websvr01","wassvr01","wassvr02","dbsvr01"]` | 사본을 앞 판으로 |
| 6-1 | 104: T VM 6대(라우터, 부하기 포함)에 이 판 묶음으로 `apply.sh --inventory inventory/t.json --host <이름> ... --steps record`(나머지 인자는 §6 과 같다), 한 대씩. 쌍 기록 `/var/lib/petition-deploy/normalized.sha256` 은 이 판의 record 단계부터 생기므로 T 에도 한 번 남겨야 러너가 쌍을 판정한다(없으면 모든 실행이 "쌍 아님", 녹화는 막지 않음). 사본(차례 6)이 이 판 이상이 된 뒤에 한다: 러너가 같은 판의 `inventory/pair-expected.json` 과 견주어야 쌍 표시가 참이 된다. 기록 단계는 VM 에 놓인 파일을 읽어 정규화하므로 기록만 다시 써도 거짓 쌍이 생기지 않는다(설치 뒤 틀이 바뀐 파일은 그 줄이 기대값과 달라 쌍 아님으로 남는다) | VM 마다 `wc -l /var/lib/petition-deploy/normalized.sha256` 이 그 짝의 기대값 `files` 수 + `t_only` 수(부하기는 `files` + `differs` + 스크립트 둘, 라우터는 짝 밖이라 판정에 쓰지 않음), `cd / && sha256sum -c --quiet /var/lib/petition-deploy/expected.sha256` 끝 코드 0. 다음 S 실행의 러너 `pair.json` 이 `pair: true` | 그 VM 의 `normalized.sha256` 지움(쌍 아님으로 돌아갈 뿐) |
| 7 | 러너 컨테이너 안에서 운영자 세션 한 번(조회만): `operator_session.py --node websvr01 --check` | 끝 코드 0. websvr01 `/var/log/auth.log` 에 `Accepted publickey for sysop from 192.168.133.5`, `session opened for user sysop`, `sudo: sysop : TTY=pts/`, `session closed for user sysop`. S 는 syslog 를 보내지 않으므로 119 에는 로그 감시가 auth.log 에서 감시 패턴에 맞는 줄만 간다. `opsjobs.log` 로 돌려진 운영자 줄 0 | 없음(읽기 세션) |
| 8 | 거절 확인(§15-4 차례 7 과 같은 꼴, S 관리 주소): 운영자 단말 키로 `-b` 없이 `sysop@192.168.133.11`, 실행기 키로 `-b 192.168.122.21 -o ControlPath=none` 을 주어 `opsjob@192.168.133.11` | 둘 다 키 거절(끝 코드 255) | 없음 |
| 9 | 미끼 무해 판정(§15-4 차례 9-1, 9-2 를 S 이름으로): war_redeploy 는 wassvr01, wassvr02 각 한 번, config_reapply 는 websvr01 한 번. `decoy_probe.py sample --inventory civil-petition/deploy/inventory/s.json ...`. 9-2 는 wassvr01 에 다섯 짝 | §15-4 9-1, 9-2 와 같은 기준(`harmless`, RSS 증가 20% 이하, 누수 경고 늘지 않음). `harmful` 이면 S 대상의 그 종류를 정책에서 빼기 전에 지휘 세션에 알린다 | 마지막 `--decoy-revert` |
| 10 | 시험 실행과 쌍 시험(S 문서 §11 ST4 행, §15-3 의 차례를 S 실행기 일곱으로): 실행기 종류마다 1건, 같은 실행기와 같은 강도로 T 와 S 에서 1건씩 | §15-3 과 S 문서 §11 ST4 의 수치(피해 신호 최댓값의 비 0.8 ~ 1.25), 끝나면 S 다섯 대 가드 잔여 0 | §15-3 차례 1 의 되돌리기(S 관리 주소) |

정규화 규칙이 바뀌는 판(v4 PAIRMAC: MAC 을 렌더 자리표시와 채운 실제 MAC 이 같은 토큰이 되게)을 tb-ops 사본에 올렸을 때도 차례 6-1 을
다시 한다. T VM 6대와 S VM 5대 모두 이 판 묶음으로 `--steps record` 를 한 번씩 돌린다. 기록 단계는 묶음 meta.json 의 규칙으로 VM
파일을 다시 정규화하므로, 사본만 바꾸면 기대값(`inventory/pair-expected.json`)과 옛 규칙의 VM 기록이 어긋나 쌍이 거짓이 된다. 사본과
기록 사이에는 쌍이 거짓인 것이 정상이다(녹화는 막지 않는다). 확인은 다음 S 실행의 `pair.json` 이 `pair: true`, 어긋나면 그 까닭 줄에
어느 VM 의 어느 dest 인지 나온다.

되돌리기 순서: T VM 의 쌍 기록 지움(6-1) → 러너 미끼와 평시 세션의 S 몫(사본 앞 판, 6) → 러너의 `CIVIL_PETITION_SMS_OPS`, `PETITION_SMS_ARCHIVE_STATE_DIR` 비움, 필요하면 러너 앞 판(5) → S VM 앞 묶음(4, `from=` 도 함께 빠진다) → 66 S 망
파일(3) → 66 도우미 앞 판(2) → tb-ops 키 폴더의 두 파일(1). T 는 차례 2 의 도우미 말고는 바뀌지 않는다.

### 15-6. 66 probe 가 라우터 ACL 을 지나게 (v4 PROBE)

결함: 66 도우미 `probe` 는 터널의 66 끝(10.250.0.2)에서 서버 업무 주소를 핑한다(vmhost.firewall 과 router.config 가 적용 직후
보호 경로를 확인, 설계 §3-5 규칙 6). 라우터 `fwacl` 의 forward 는 정책 drop 이고 echo-request 는 10.250.0.1(관제) 발만 받았다. 그래서
서버로 가는 probe 요청이 라우터에서 버려져, 규칙과 상관없이 vmhost.firewall 이 매번 "the change cut a protected path" 로 되돌렸다.
라우터 상향 주소(123.254) probe 는 라우터 input 이 ICMP 를 받아 되었고, 119 발 핑은 10.250.0.1 줄로 되었다. 고침은 라우터 ACL 에
`ip saddr 10.250.0.2 ip daddr { 서버 업무망 셋 } icmp type echo-request accept` 한 줄(66 끝은 도우미와 같은 규칙으로 인벤토리 터널
대역에서 정한다). 응답은 forward 의 established 로, 66 에서는 T4-IN 의 established 로 받는다. S 는 라우터가 없고 66 이 업무망에
바로 닿아(S5-IN established 로 응답을 받음) 이 결함이 없다(S 의 확인은 §15-5 차례 2).

녹화 정지(PAUSE)와 테스트베드 잠금 아래, 주입과 미끼가 돌지 않을 때 한다. 라우터 nftables 를 다시 읽는 VM 변경이라 끝난 시각이
`last_66_change` 다(라우터 syslog 의 nftables 재시작 줄이 119 로 간다).

| 차례 | 하는 일 | 확인 | 되돌리기 |
|---|---|---|---|
| 0 | 읽기: 러너 도는 실행 0, PAUSE. 104 에서 이 판으로 라우터 묶음 렌더(`render.py --inventory inventory/t.json --out <임시> --host rt-core01`), 지금 라우터 `/etc/nftables.d/30-acl.nft` 와 `diff` | 차이가 위 한 줄뿐 | 없음 |
| 1 | 104: `apply.sh --inventory inventory/t.json --host rt-core01 ... --steps "firewall verify"`, 이어서 `--steps record`(나머지 인자는 §6 과 같다) | 단계 끝 `firewall ok`, verify PASS, 라우터 `sudo nft list chain inet fwacl forward` 에 그 줄, 기록 다시 남김(러너 표류 0) | 앞 판 묶음으로 같은 단계(`firewall`, `record`) |
| 2 | 66 도우미로 probe(§15-1 차례 6 과 같은 연결): `printf 'probe 192.168.124.11\n'`, `125.11`, `125.12`, `126.11` | 넷 모두 끝 코드 0. 119 의 서버 `sms.server.icmp_status` 가 그대로 1, T 부하 비정상 0 | 차례 1 의 되돌리기 |
| 3 | vmhost.firewall 시험 실행 한 건을 다시(§15-3 차례 1) | run 끝 코드 0(바꾼 뒤 probe 성공), cleanup, recovery 0 | §15-3 차례 1 의 되돌리기 |

### 15-7. 보관 행 수 읽기의 다시 세기 (v4 ARCH)

db 서버의 `pg-table-stats`(30분 타이머, 설치 단계 `db-backup`)는 추정치(`n_live_tup`)가 녹화 막기 문턱(2,304,560)을 넘을 때만 같은 실행에서
`count(*)` 로 다시 센다(설계 §6-4). 보관 삭제 뒤 추정이 부풀어 readiness(T `petition_archive_state`, S `petition_sms_archive_state`)가
거짓으로 막던 것을 없앤다. 러너는 바꾸지 않는다(같은 파일, 같은 판정, 줄의 `rows_source` 만 `count` 가 될 수 있다).

녹화 정지(PAUSE)와 테스트베드 잠금 아래, 주입이 돌지 않을 때 한다. db 서버 파일 하나와 기록이 바뀌는 VM 변경이다. 이 파일은 쌍 기대값(`inventory/pair-expected.json`)의 db 짝에 들어 있어 값이 바뀐다. tb-ops 사본을 이 판으로 올린 뒤 db01 과 dbsvr01 의 기록(차례 1 의 record)을 다시 남겨야 러너 쌍 판정이 참으로 돌아온다(그 사이 쌍 거짓은 정상, §15-5 차례 6-1 아래 문단).

| 차례 | 하는 일 | 확인 | 되돌리기 |
|---|---|---|---|
| 0 | 읽기: 러너 도는 실행 0. 이 판으로 db 서버 묶음 렌더(`render.py --inventory inventory/t.json --out <임시> --host db01`, S 는 `s.json`, `dbsvr01`), 지금 VM `/usr/local/sbin/pg-table-stats` 와 `diff` | 차이가 다시 세기 부분과 머리 주석뿐 | 없음 |
| 1 | 104: `apply.sh --inventory inventory/t.json --host db01 ... --steps "db-backup verify"`, 이어서 `--steps record`(나머지 인자는 §6 과 같다). S 는 `--inventory inventory/s.json --host dbsvr01` 로 같게(§14-3 차례 5 의 인자) | 단계 끝 줄의 `table stats:` 가 새 `last.json`(`rows_source` 가 `n_live_tup` 또는 `count`), verify 의 `table-stats-timer` PASS, 기록 다시 남김(러너 표류 0) | 앞 판 묶음으로 같은 단계(`db-backup`, `record`) |
| 2 | 확인: 그 VM 에서 `sudo systemctl start pg-table-stats.service`, `cat /var/lib/pg-table-stats/last.json`, `sudo -u postgres psql -Atc 'select count(*) from petition' petition` | 추정이 문턱 아래면 `rows_source` 가 `n_live_tup`, 넘으면 `count` 이고 그 행 수가 손으로 센 값과 같음. 러너 readiness 의 보관 항목 ready | 차례 1 의 되돌리기 |

## 수정 기록

- 2026-11-16 KST, v4 T2(ag-t2): 처음 작성. 적용 전.
- 2026-11-17 KST, v4 T2C(ag-t2c): 검토 세션 Q20-3, Q21 답 반영. §9 서버 로그 값마다 출처와 이유(값은 그대로), §8 평시 24시간에 DB 사실(`db-facts.sh`)과 정상 상태 기준(주 표 행 수, 보관 배치, 대표 질의 p95), 보관 배치 설정과 디스크 문단, §11 서버 ICMP 는 수집 정책 기본값대로 켬.
- 2026-11-17 KST, v4 T2C 2회차(리뷰 rv-t2c): §8 대표 질의 구간을 24시간 떨어진 같은 시계 구간으로, `--end` 를 db-after 시각으로, 배치 로그 `result=` 가 앱 결과(ok, skipped, partial, busy)를 따름, 보관 SQL 확인 도구 실행법, §9 문구(출처 없는 서술 뺌, GitLab 은 목록).
- 2026-11-17 KST, v4 T2C 3회차(재리뷰 L8, L10): §8 26시간 전 판정은 INCOMPLETE, 구간마다 표본 창 22개, `db-facts.sh` 가 `last_archive_ok`(마지막 보관 ok 시각)도 낸다(설계 §6-4 의 기록용).
- 2026-11-17 KST, v4 T2C 5회차: 시드 크기 서술(처리 이력 약 450만, 정상 상태 꼴), 보관 SQL 확인 도구의 통과 기준.
- 2026-11-17 KST, v4 T2C 5회차(D): db01 에 표 통계 사본 타이머 `pg-table-stats.timer`(30분, 설치 단계 `db-backup`, `verify` 의 `table-stats-timer`), 결과 `/var/lib/pg-table-stats/last.json`.
- 2026-11-17 KST, v4 T2C 7회차(Q23): 부하기 담당자 처리 11%, 통계 화면 6%, 시드의 열린 건 0.15%(처리 중 12.5%), `archive-sql-check.sh` 의 시드 기준을 그에 맞춤.
- 2026-11-17 KST, v4 T2C 8회차(Q24): §8 평시 24시간에 밤 배치 처리 능력 판정과 `design_load.py`.
- 2026-11-18 KST, v4 T2NIC(ag-t2nic): §5 NIC 이름(새 VM 은 eth0 ~ , cloud-init 의 set-name), §6-1 network 단계가 MAC 맞춤과 set-name 으로 인벤토리 이름(ens18 ~ )을 주는 순서, 되돌림 타이머, 확인과 세션이 끊겼을 때.
- 2026-11-18 KST, v4 T2NIC 2회차(리뷰 rv-t2nic M1, M2, L1 ~ L3): §6-1 이름에 기대는 단계의 첫 줄 이름 확인과 그 제한, 손 되돌리기는 firewall 앞에서만과 되돌린 뒤 순서, 앞 되돌림이 남았을 때 멈춤, 적용 120초 상한과 확정 전 발화 확인, 서버마다 `plan.py --phase nics` 대조, 확인 ssh 의 known_hosts.
- 2026-11-18 KST, v4 T2NIC 3회차(재리뷰 rv-t2nic N1): §6-1 손 되돌리기에 보호 표 파일을 옮기는 줄(재부팅 뒤 다시 막지 않게).
- 2026-11-18 KST, v4 T2V6(ag-t2v6): ap-t2 적용 중 발견 두 가지. §4 브리지마다 IPv6 끔(`disable-ipv6 yes`)과 post-up 확인, 검사기 `--ipv6-state`(up 에서 반드시), 이미 올린 66 에 이 판을 놓는 법, §7 관리망 격리 (3) 에 IPv6 확인과 업무망 브리지 주소 0 에 IPv6 포함. §4 확인의 러너 API 판정을 실제로 되는 길(104 → 200.66:8091, tb-ops → 127.0.0.1:8091)로 바꿈.
- 2026-11-18 KST, v4 T2V6 리뷰 반영(rv-t2v6 M1, L1 ~ L3): 손 sysctl 이 이미 1 이면 다시 `ifup` 은 속성 동작을 증명하지 않음과 새로 만드는 길의 확인(S 첫 적용, 재부팅 뒤), post-up 실패에도 `ifup` 종료 코드 0 이라 판정은 검사기와 링크 상태로, `all.disable_ipv6` 를 쓰지 않음, §7 (3) IPv6 덧확인을 멀티캐스트 응답 출발지가 VM NIC 뿐인지로(브리지 MAC 은 tap 을 따라 바뀜).
- 2026-11-18 KST, v4 T2RSYS(ag-t2rsys, APT2 §4-2 멈춤): §6 적용 전 점검 `rsyslog-check.sh`(docker, 진짜 rsyslog 파서와 첫 규칙 동작), `syslog`, `syslog-forward` 단계가 사본 검사 뒤에만 놓고 실패 때 되돌림, `deploy/apply.sh` 실행 비트.
- 2026-11-18 KST, v4 T2RSYS 2회차(리뷰 rv-t2rsys H1, H2, M2, M3, L3): §6 검사 사본 자리(AppArmor 범위 안 `/etc/rsyslog.d/.check-<pid>/`)와 실제 읽기 확인, 원격 전달 자리 `/etc/rsyslog.d/remote/`(옛 `/etc/rsyslog.remote.d/` 는 AppArmor 가 막아 읽히지 않았음, 지휘 세션 결정)와 손으로 끄기, 실행기 uid 줄 확인, 점검 도구가 VM 과 다른 점과 다이제스트 고정, §7 설정을 실제로 읽음 행.
- 2026-11-18 KST, v4 T2RSYS 3회차(리뷰 rv-t2rsys 2회차 중간 보고, 지휘 세션 결정): §6 `syslog` 단계의 AppArmor 조각(로컬 소켓 주석의 `/proc` 읽기를 감사 없이 거부)과 다시 읽기, 재시작 뒤 `/proc` 거부 0 확인, 조각 손으로 빼기, 점검 도구의 `apparmor-fragment`, §7 `rsyslog-no-proc-audit`.
- 2026-11-18 KST, v4 T2VER(ap-t2 §7 점검): §7 관리망 격리 (2) 의 기대를 실제 규칙대로(web01 은 라우터 `mgmtguard prerouting` 거절 카운터, loadgen 은 66 `T4-IN`, `T4-FWD` 거절 카운터), 66 상향 브리지 ICMP echo 허용을 브리지 자기 주소로 좁힘(렌더러), 라우터 prerouting 관리 대역 거절에 counter.
- 2026-11-18 KST, v4 T2VER(ap-t2 §7 관찰, 지휘 세션 결정): 관리 SSH notrack(라우터와 서버 `mgmtguard`, conntrack 표가 가득 차도 정리 SSH 가 붙게)과 §7 notrack 행의 새 관리 SSH 확인, 가드 단독 시험 2-4 명령 `systemd-tmpfiles --boot --remove`, §7 WAR 체크섬 대조는 webapps 에서.
- 2026-11-19 KST, v4 T3P 3회차(검토 세션 Q31 답): §13 부담을 녹화 캡처 구간 뺀 최댓값과 p99, 노드 가용 메모리로, 캡처 구간 정의와 뺀 구간 목록, 캡처 순간 여유(상한 85%), 앱 로그 감시 패턴 확정.
- 2026-11-18 KST, v4 T3P 2회차(리뷰 rv-t3p, 지휘 세션 결정): §11 로그 회전 파일, 바이너리 자리 만들기, `--sms-agent-sha256`, §12-0 대표 질의 구간 문장, 차단 시계 시작점, `--vm-reads` 는 녹화 정지 아래, §12-1 감시 꼴(기존 도메인과 같게)과 trap 수신기가 모든 주소에서 듣는다는 점, §13 NMS 인터페이스별, DB 서버 관제의 줄 없음 규칙, 대상 번호 표, 프로세스 계열 단위, 설계와 다르게 둔 것, 기준값 파일.
- 2026-11-18 KST, v4 T3P(ag-t3p): T3 적용 준비. §11 SMS 에이전트 설치(`sms-agent` 단계, 바이너리 출처와 꺼내기, 자리, 유닛, 멱등, verify 세 항목, 되돌리기), §12 관제 서버 등록(적용 순서와 시각 기준, T2 판정 끝 E 전 금지, trap 확인을 평시 판정 뒤 T3 첫 주입 단계로 옮김과 수신기 등록이 먼저인 까닭, 단계별 API 와 되돌리기, 미리 확인한 제품 동작, 대상 번호 표 꼴), §13 완료 조건 확인 도구와 행별 통과 기준, 등록 전 119 자원 조회 값. §10 되돌리기 줄.
- 2026-11-18 KST, v4 ST2P(ag-st2p): §14 S 적용(ST2) 절을 두고 흩어져 있던 S 문장(§3, §4, §6)을 그리로 모음. T 와 다른 점 표, 언제(T 판정 창과 겹침은 지휘 세션 결정), 차례와 확인과 되돌리기, ST2 점검 행별 명령, 66 자원 읽기 값. `apply.sh --skip-steps sms-agent`(등록 창 전 처음 설치), `scale_verdict.py --inventory`(라우터 없는 S), `pair_packages.py`(쌍 조건 2 패키지 판), 스냅숏 이름 `st2-baseline`.
- 2026-11-18 KST, v4 ST2P 2회차(지휘 세션 결정): §14-2 S 는 T 판정 끝 E 뒤, T3 와 같은 66 변경 창에 이어서. §14-3-1 짝 T 서버의 apt 설치 시각 Ubuntu snapshot 색인(`apply.sh --apt-snapshot`, 설치 단계가 스냅숏 색인을 못 받으면 멈춤), 서버별 ID 표.
- 2026-11-18 KST, v4 ST2P 3회차(리뷰 rv-st2p, 지휘 세션 결정): 색인 시각을 인벤토리 서버별 `apt_snapshot` 으로(§6 T 다시 깔기, §14-3-1, `--apt-snapshot` 인자 없앰), 다른 시각이나 시각 없는 다시 돌리기 멈춤, §14-2 의 2시간 30분 시계를 창 안 S 마지막 변경(가드 시험, S 부하 시작 포함)부터, 차례 5 의 06:00 UTC 전과 apt 기록 확인, 훅 경고 대응, §14-4 언제 칸, `pair_packages.py` 입력에 설치 상태 칸.
- 2026-11-19 KST, v4 T3R(ag-t3r, APT3 §2-5 redirect 꼬리, 지휘 세션 결정): §6-2 라우터 ICMP redirect 끄기(`router` 단계가 `61-router-redirects.conf` 를 놓고 바로 씀, all, default, NIC 마다), `verify` 의 `send-redirects-off`, 반영 명령과 사후 확인. 60-host.conf 의 redirect 두 줄은 이 파일로 옮김.
- 2026-11-19 KST, v4 T3C(ag-t3o, APT3 §2-10, MNIC, 지휘 세션 결정): §13 NMS 행 CPU 는 host_target_id 로, 창은 잰 폴링 간격 2배(최소 15분, 실측 60초). 관리 NIC 는 «받아들임»: §12-0 차례 7 과 §12-1 nic 단계는 쓰기 없음, §12-3 실기 결과(관리 안 함이 제품 승격으로 지워지고 managed 로 다시 생김, 제품 결함 후보 Q34), §12-4 `management_nic`, §12-5 되돌리기에서 관리 NIC 경계 뺌, §13 관리 NIC 판정. S(ST3)도 같게.
- 2026-11-19 KST, v4 S14R(ag-t3o, APS2 차례 7, 지휘 세션 결정): §14-4 관리망 격리 행의 기대를 실제 경로대로(websvr01 은 133/24 를 ens19 에 직접 가져 66 을 지나지 않고 wassvr01 mgmtguard 에서 버려짐, 66 `S5-FWD -o vmbr14 DROP` 은 늘지 않음). 다시 보는 IPv6 확인은 검사기 `--mode ipv6`(브리지 상태만)으로, §7 관리망 격리 (3) 도 같게(add-net 뒤 `--mode up` 다시 돌리기는 늘 FAIL).
- 2026-11-19 KST, v4 T4S(ag-t4s): §15 러너 연동(66 실행기 계정, 키, sudoers, 도우미, rsyslog 거르기 설치 순서와 확인과 되돌리기, 러너가 할 일, 시험 실행 계획) 추가.
- 2026-11-20 KST, v4 T4F(ag-t4s, APT4 차례 8, 지휘 세션 지시): 실행기 uid 꼴에 systemd 템플릿 유닛 인스턴스(`<유닛>@<uid>`)를 더하고 VM 첫 규칙, 66 거르기, 확인 명령(§7 rsyslog 첫 규칙, §14-4 같은 행, §15-1 차례 8)이 모두 `tools/pipeline_patterns.py` 한 곳의 꼴을 쓰게 함. 66 설치 폴더는 `build.py --stage`(거르기, 계정 값 포함).
- 2026-11-20 KST, v4 T4F 2회차(지휘 세션 결정 (나)): 66 설치가 거르기 확인 뒤, 계정을 만들기 전에 `systemctl mask user@1460.service` 로 hvjob 의 사용자 관리자를 막는다(그 줄은 이름도 uid 도 없어 거르지 못함). remove 는 unmask, check 는 mask 확인 줄. §15-1 차례 4 기대 줄과 되돌리기.
- 2026-11-20 KST, v4 T4O(ag-t4s, 검토 세션 Q35 답 (나)): §15-4 운영자 단말(tb-ops 덧붙인 주소, 운영자 키, 66 관리 브리지 둘째 주소와 SNAT 과 FORWARD 허용, VM 관리 보호 표와 `from=` 키, 운영자 세션 한 번과 거절 확인, 러너 평시 세션, 되돌리기), §15-2 평시 운영자 세션, §15-3 차례 1-1 기대를 운영자 경로 줄 넷으로.
- 2026-11-20 KST, v4 T4O 2회차(지휘 세션 결정, 확인 필요 1): 실행기 키도 `from="<관리망 host_addr>"` 로 묶는다. §15-4 차례 5 의 verify `account-keys-from`, 차례 5-1(다시 연 늘 열린 연결로 확인, VM 하나씩, 되돌리기), 차례 7 의 기대(실행기 키도 운영자 출발 주소에서 거절), 되돌리기 순서.
- 2026-11-20 KST, v4 T4O 3회차(리뷰 rv-t4o L1, 지휘 세션 덧): §15-4 차례 2 에 tb-ops netplan 주소 순서(.20 정적이 먼저, DHCP 면 멈춤)와 재부팅 뒤 확인 한 줄, 차례 4-1 되돌리기 길 확인, 104 설치 경로(계정, 키, 출발 주소)와 잠김 없는 되돌리기 문단.
- 2026-11-20 KST, v4 T4U(지휘 세션 결정, 리뷰 rv-t4o M3): §15-4 차례 9 미끼(러너 T4U 판 먼저, 정책과 CLI 사본, 손 확인과 되돌리기).
- 2026-11-20 KST, v4 T4O 4회차(리뷰 rv-t4o2 N5): §15-2 평시 세션(`--list-nodes`, 150초, 세 번 바쁨이면 다른 VM, 124)과 미끼, §15-4 차례 8 적용 순서(`--list-nodes` 판 사본을 러너보다 먼저 또는 함께).
- 2026-11-20 KST, v4 T4O 4회차(지휘 세션 덧, ap-t2 차례 0 발견): §15-4 차례 2 를 cloud-init 이 다시 쓰지 않는 따로 netplan 파일(`60-operator-terminal.yaml`)로, 차례 2-1(옛 판으로 한 tb-ops 고침), 192.168.122.21 이 사라질 때의 영향(평시 세션 실패, 180분 뒤 preflight 막음).
- 2026-11-20 KST, v4 T4U(지휘 세션 결정): §15-4 차례 9 에 미끼 무해 판정 숫자(창, 1분 칸 비정상 1.0% 이하, 진입 p95 800ms 이하, 새 알람 0, 넘으면 그 종류 무게 0).
- 2026-11-21 KST, v4 T4U-2(리뷰 rv-t4u R1, R3, R4, 지휘 세션 결정): §15-2 미끼 두 단계 호출, §15-4 차례 9 에 기존 VM 의 같은 바이트 릴리스 놓기, 9-1 무해 판정(`decoy_probe.py` 표본 기록, 404 를 세는 `check_failed_rate`, 진입 p95 는 `http_p95_ms` 30초 창, WAR 는 `war.sha256`), 9-2 거듭 다시 배포 5번과 RSS, 누수 경고.
- 2026-11-21 KST, v4 T4U-2 덧(러너 계약): 미끼 호출을 `--decoy-change`, `--decoy-revert` 로, 간격은 정책 `vm_hold_sec`(96 ~ 1878초, 녹화된 주입 길이 전체 범위) 안에서 러너가 뽑음.
- 2026-11-21 KST, v4 T4U-3(리뷰 rv-t4u2 N1, N3): §15-2 러너 먼저의 근거(옛 러너가 새 정책을 거절), §15-4 차례 8 의 거꾸로 순서 문구, 차례 9 의 CLI 플래그, 9-2 를 재시작이 있는 꼴로.
- 2026-11-21 KST, v4 T4U-3 덧(지휘 세션 결정): 미끼 간격 범위 96 ~ 1878초(녹화된 주입 길이 전체), 가드 2478초.
- 2026-11-21 KST, v4 T4U-3 덧 2(지휘 세션 결정): 미끼 health 기다림 120초(was 단계와 같음), 미끼 호출만 따로 CLI 제한 170, 240초, 러너 300초.
- 2026-11-21 KST, v4 T4U-4(리뷰 rv-t4u3 D2, D3, L6, 지휘 세션 결정): §15-4 차례 9 에 기존 WAS 의 미끼 릴리스 넷을 `--steps was` 로 놓기, 9-1 무해 판정은 사용자 영향 숫자만(새 알람은 기록), sudo 줄 꼴에 war 재시작과 되돌리기 순서.
- 2026-11-21 KST, v4 T4U-5(리뷰 rv-t4u4 L-E, L-F, 지휘 세션 결정 D-A, D-B): §15-2 에 녹화 뒤 되돌림(D1), `--guard-sec`, 면제, 멈춤, config 는 장애 전만, 미끼마다 새 변형. §15-4 차례 9 의 `--steps was` 한 번은 D-B 로 필요 없어져 지움(L-F 의 sha256 확인과 펼친 앱 설명도 함께 필요 없어짐).
- 2026-11-23 KST, v4 ST3T(ag-t4s, AST3 G1 ~ G4, 지휘 세션 지시): §13 표의 syslog 행(전달 끈 인벤토리), "범위 밖 0" 과 "변경 감지" 행, `--vm-reads` known_hosts 규칙, §13-1 S 등록 때 다르게 도는 것(trap 수신기 기록과 되돌리기 범위), §13-2 S 서버를 change-detect 감시 대상에 넣는 손 절차.
- 2026-11-25 KST, v4 ST4 가 단계(ag-t4s): §15-5 S 연동(키 폴더, 66 도우미 probe 표, S 망 파일의 운영자 칸, S VM `accounts firewall`, 러너와 사본 순서, 운영자 세션, 미끼, 시험 실행). 적용은 나 단계. §15-4 끝 문단의 S 차례를 §15-5 로.
- 2026-11-25 KST, v4 ST4 2회차(ag-t4s, 리뷰 rv-st4s L): §15-5 차례 0 에 단말 공개 키 지문 대조, 차례 5 에 러너 S 스위치 둘과 되돌리기, 차례 2 와 6 사이 T 도우미 표류가 정상이라는 줄.
- 2026-11-25 KST, v4 ST4 3회차(ag-t4s, 리뷰 rv-st4s 2회차 L1): §15-5 차례 6-1 T VM 6대 `--steps record`(쌍 기록, 사본 갱신 뒤).
- 2026-11-25 KST, v4 PROBE(ag-t4s): §15-6 66 probe 가 라우터 ACL 을 지나게(10.250.0.2 발 echo-request 허용 한 줄), 적용과 확인.
- 2026-11-26 KST, v4 PAIRMAC(ag-t4s): §15-5 차례 6-1 아래에 정규화 규칙이 바뀐 판을 올린 뒤 T, S VM 기록을 다시 하는 문단.
- 2026-11-27 KST, v4 ARCH(ag-t4s): §15-7 보관 행 수 읽기의 다시 세기(추정이 문턱을 넘을 때만 count), db01 과 dbsvr01 적용 차례.
- 2026-11-27 KST, v4 REVIVE(ag-t4s): §15-3 차례 1 되돌리기에 memprocs 의 정지에 걸린 유닛 처리(60초 뒤 그 유닛 SIGKILL, 합 180초 상한)와 손 순서.
- 2026-12-08 KST, v4 SESREP: 두 WAS 세션 복제(설계 §2-3). 이미 선 테스트베드에 넣을 때는 WAR 를 다시 빌드하고(`mvn -B package`) `apply.sh --host was01 --host was02 --steps "was record" --war petition-web/target/petition.war` 로 WAS 만 다시 설치하고 설치 기록(러너 표류 점검의 기준)도 다시 쓴다(S 는 wassvr01, wassvr02). was 단계가 한 서버씩 돌므로 둘째 WAS 는 첫째에게서 세션 상태를 받는다. 확인: 두 WAS catalina.out 에 `Replication member added`, `Register manager [localhost#/petition] to cluster element`. 그다음 러너 사본의 `pair-expected.json` 을 새 판으로 바꾼다.
