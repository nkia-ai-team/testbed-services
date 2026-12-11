---
title: F95-R 설계 시트, 민원 포털 라우터에서 운영자가 WAS 쪽 인터페이스를 관리상 내림
status: Draft
owner: project
last_reviewed: 2026-12-09
tags:
  - scenario
  - design
  - operator-change
  - civil-petition
summary: 민원 포털(civil-petition) 라우터 rt-core01 에서 운영자 sysop 이 점검 작업 중 'sudo ip link set dev ens20 down' 으로 WAS 쪽 업무 인터페이스를 내려, 라우터가 WAS 망 경로를 잃고 웹 서버 web01 의 Apache 균형기가 두 WAS 에 닿지 못해 포털 요청 거의 모두가 5xx 로 실패하고 두 WAS 가 관제에서도 사라지는 시나리오(Meta 2021-10-04 재구성)의 설계 근거.
---

# F95-R 설계 시트

- id `F95-R`, slug `f95-r-petition-router-was-link-admin-down`, 도메인 `civil-petition`(SMS + NMS 테스트베드)
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드, 녹화 대기 큐에 추가
- 주입 수단: 기존 실행기 `router.config` 에 선택 키 `links`(라우터 하위 인터페이스 하나를 관리상 down)를 더하고 첫 계약을 둠. 키가 없는 기존 계약(F72-P, F85-R)의 인자와 동작은 그대로다(§12). 동반 부하 없음(상주 부하가 피해를 낸다)
- 반복 11(이번 실행 목표: VM 테스트베드 두 도메인 20개, 이번 반복 도메인 `civil-petition`)
- 새 사례군(F95). 같은 원본(Meta 2021-10-04)을 쓴 기존 시나리오는 없다. 같은 기전 가까이의 기존 시나리오: F72-H(같은 라우터 DB 쪽 링크가 명령 없이 끊김, 묶음 K, 정식), F80-H(운영자 명령이 의도와 다른 살아 있는 대상을 멈춤, 묶음 P+B, 정식)

## 1. 요약과 비유

민원 포털은 웹(web01), WAS 두 대(was01, was02), DB(db01)를 라우터(rt-core01)가 NIC 하나씩으로 잇는 전통 3계층이고 SMS, NMS, syslog 로만 관제된다. 라우터의 ens20(192.168.125.1)이 WAS 망의 유일한 출입구이자 두 WAS 의 기본 경로다. 서버 관제(SMS 에이전트, ICMP, syslog)도 라우터를 지나는 인밴드다.

운영자 sysop 이 점검 작업 중 라우터에서 `sudo ip link set dev ens20 down` 을 친다. 왜 그 인터페이스였는지(다른 인터페이스에 칠 명령, 아무것도 바꾸지 않을 생각이던 점검 명령)는 데이터 밖이다. 커널은 인터페이스를 내리며 WAS 망의 연결 경로를 지우고, 그 망으로 가는 패킷은 기본 경로로 하이퍼바이저에 가서 버려진다. web01 의 Apache 균형기는 두 WAS 에 연결하지 못해 둘 다 오류 상태로 두고 포털 요청에 바로 5xx 를 준다. 두 WAS 는 멀쩡히 돌지만 바깥과 끊겨 관제 화면에서 함께 사라진다. 약 10분 뒤 운영자가 다시 올리면 회복한다.

비유: 건물 관리인이 점검 중 배전반에서 한 층(사무실 층)의 차단기를 내렸다. 1층 안내 데스크는 멀쩡히 손님을 받지만 위층 사무실로 전화가 안 되니 "지금 처리할 수 없습니다" 만 되풀이하고, 경비실 모니터에서는 그 층 CCTV 가 모두 꺼진다. 사무실 사람들은 일하고 있다. 범인은 사무실도 안내 데스크도 아니고 배전반에서 내린 차단기다.

## 2. 원본 사례

- **Meta(Facebook), 2021-10-04**, 공식 엔지니어링 블로그 사후 보고 "More details about the October 4 outage"(Santosh Janardhan, 2021-10-05 게시) [https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/](https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/), 앞선 글 "Update about the October 4th outage" [https://engineering.fb.com/2021/10/04/networking-traffic/outage/](https://engineering.fb.com/2021/10/04/networking-traffic/outage/). 자료 문서 `ref-real-world-incidents.md` 에는 M16 에 "BGP 경로 철회" 한 줄만 있었고, 이번에 M22 에 출처가 말한 사실로 행을 더했다. 출처 사실(이번 실행 2026-12-09 웹으로 읽음):
  - 백본 유지보수(광케이블 수리, 용량 추가, 라우터 소프트웨어 갱신 같은 일상 작업) 가운데 하나에서 "a command was issued with the intention to assess the availability of global backbone capacity" 였는데, 그 명령이 "unintentionally took down all the connections in our backbone network" 로 데이터센터들을 끊었다.
  - 이런 명령을 감사해 실수를 막는 시스템이 있었으나 "a bug in that audit tool prevented it from properly stopping the command".
  - 백본이 빠지자 DNS 를 맡은 위치들이 스스로 건강하지 않다고 보고 BGP 광고를 거둬 DNS 서버가 살아 있는데도 닿을 수 없게 됐다. 앞선 글은 근본 원인을 "a faulty configuration change on our end"(데이터센터 사이 트래픽을 조율하는 백본 라우터의 설정 변경)로 적었다.
  - 복구: 평소 접근과 대역 밖 접근이 함께 끊겨 엔지니어를 데이터센터 현장에 보내 시스템을 디버그하고 재시작했고("we sent engineers onsite to the data centers to have them debug the issue and restart the systems"), 그 뒤 백본을 되살려 서비스를 단계적으로 돌렸다. 글에 시각과 지속 시간은 없다.

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | 백본 일상 유지보수 중 운영 명령(용량 점검 의도) | 라우터 점검 작업 중 운영자 명령 `sudo ip link set dev ens20 down`(의도는 데이터 밖) |
| 원인이 된 결함 | 명령이 운영 트래픽을 나르는 백본 연결을 모두 내림, 감사 도구 결함이 막지 못함 | 명령이 WAS 망을 나르는 라우터 인터페이스를 내림, 막는 장치 없음 |
| 전파 경로 | 데이터센터 사이 연결이 끊김 → DNS 위치가 BGP 광고를 거둠 → 바깥에서 서버를 찾지 못함 | 라우터가 WAS 망 경로를 잃음 → web01 이 WAS 에 연결하지 못해 균형기 구성원을 모두 오류 상태로 둠 → 포털 요청이 web01 에서 5xx |
| 사용자 증상 | Facebook, Instagram, WhatsApp 등 전면 중단 | 정적 첫 화면을 뺀 포털 요청 거의 모두 5xx |
| 원본의 탐지 경로 | 사후 보고에 별도 기재 없음(관리 접근도 끊겨 원격으로 확인 못 함) | 라우터 syslog 의 운영자 명령 줄, NMS 의 ens20 상태, WAS 두 대가 관제에서 사라짐, web01 오류 로그 |
| 완화와 복구 | 현장에서 디버그하고 재시작한 뒤 백본을 되살림 | 운영자가 다시 로그인해 `sudo ip link set dev ens20 up`(관리망이 따로라 원격으로 됨) |

원본과 재구성의 차이(카탈로그 §1, 원칙 1):
- (가) 원본은 백본 전체였고 재구성은 3계층 사이 라우터의 한 인터페이스다(규모를 테스트베드에 맞춤). 기전, 곧 "망 장비에서 친 유지보수 명령이 운영 트래픽을 나르는 연결을 내림" 은 같다.
- (나) 원본 명령의 의도는 점검(용량 확인)이었고 그 명령이 연결을 내린 것은 의도 밖이다. 재구성의 명령은 그 자체가 인터페이스를 내리는 명령이고 운영자가 왜 그것을 쳤는지는 데이터에 없다(beyond_data). 원본이 말하지 않은 원인 귀속(오타, 대상 착오)을 원본 고리로 적지 않았다.
- (다) 원본의 감사 도구 결함과 DNS, BGP 철회는 재구성에 없다(이 테스트베드에 명령 감사와 경로 광고가 없다). 재구성은 원본 고리의 앞부분(명령 → 연결 단절 → 그 연결 뒤의 서비스 중단)을 옮긴다.
- (라) 원본은 관리 접근까지 끊겨 현장 복구가 필요했고, 재구성은 관리망(ens22)이 따로라 원격 복구가 된다.
- 원본 사례의 증상 성격(전면 중단)과 재구성(포털 전면 5xx)은 같다.

## 3. 숫자 근거 (2026-12-09, `scenario-stats.py`, 정식 + 후보)

- 서비스: civil-petition(민원, T 와 S 합) 19 → 20, commerce 40, core-banking 39, food-delivery 39. 지휘 세션 요청이 민원 두 도메인이고 이번 반복은 `civil-petition`(SMS + NMS) 쪽이다. 민원 몫이 가장 적다.
- 묶음: **P(운영 작업의 대상 착오) 15(10%) → 16(11%)**, 보조 K(네트워크 단절). 20% 상한(합 138 의 약 27) 아래. 가장 큰 묶음은 J 21(15%), D 19, G 19. 민원 후보에서 P 는 F80-H(정식) 하나뿐이고 G 가 여덟(F72-P, F82-R 은 K+G, F84-R, F87-R, F39-P, F38-P, F55-P, F94-R)으로 몰려 있어 G 를 피했다.
- 정답 위치: **노드, 디스크 14(10%) → 15(10%)**(라우터 rt-core01, F72-P, F82-R 과 같은 자리). 20% 아래. 결제 경로 14(10%)와 무관.
- 부품: 라우터 하위 인터페이스를 운영자 명령으로 내리는 장애는 0(F72-H 는 하이퍼바이저 쪽 끊김).
- 단순 규칙 적중률(§3-1): 통과.
- 장부와 catalog 대조: 어긋난 id 없음(장부 맞출 것 없음).

이 후보를 고른 이유: 민원 몫이 가장 적고, 민원 안에서 이미 많은 G(설정값 오배포)와 DB 쪽 정답을 피해 P 와 라우터를 골랐으며, 실패가 "연결 실패 → 균형기 구성원 끔 → 즉시 5xx" 라 새 평시 피크에도 웹 작업자를 채우지 않는다(§9-2). 겉 증상(포털 전면 5xx)은 F39-P, F72-P, F80-H 와 같고, "인터페이스 하나가 내려감" 은 F72-H 와 같다(관계 H): 관제 AI 가 "어느 서버들이 함께 사라졌나, 라우터의 어느 포트가 내려갔나, 그 무렵 누가 무엇을 쳤나" 를 읽어야 맞힌다.

### 3-1. 단순 규칙 적중률

`python3 scenario-stats.py <WT> --candidate F95-R`(정답지와 장부 행을 쓴 뒤):

- 판정 **통과**. 세트 구성 변경 원인 18/33(54.5%) → 19/34(55.9%), 하한 30% 위.
- 규칙 1, 2, 6: 적중률 9.1% → 8.8%, 정밀 75.0% → 75.0%(미끼와 함께 60.0%). 규칙 5: 39.4% → 38.2%. 규칙 3, 4: 0.
- 조건이나 권고 없음.

### 3-2. 후보 목록과 버린 이유 (3단계 넓게 뽑기)

출발은 부품 지도와 기전(M1~M23)이다. T 부품은 라우터(인터페이스, 경로, ACL, 큐, 연결 추적), 웹(Apache 균형기), WAS(Tomcat, JVM, 풀, WAR), DB(PostgreSQL 설정, 계정, 표), 서버 자원과 링크다. 새 평시(합 15~90 rps)에서는 "응답 없이 매달리는" 꼴이 바쁜 시각에 웹 작업자 150 을 채워 필수 중단에 걸리므로(지휘 세션 메모 9), 바로 실패하는 꼴을 앞에 두었다.

| # | 후보(기전 × 부품) | 원본 | 결과 |
|---|---|---|---|
| 1 | 라우터 WAS 쪽 인터페이스 ens20 을 운영자가 관리상 내림 (P+K, 노드, 디스크) | Meta 2021-10-04 공식 | **선택** |
| 2 | 같은 명령으로 DB 쪽 ens21 을 내림 (P+K, 노드, 디스크) | Meta 2021-10-04 공식 | 버림 컨트롤러 필수 중단: WAS 에서 DB 로 가는 새 연결은 3초 뒤 실패하고, 검증 주기(validationInterval 30초) 안의 풀 연결로 보낸 질의는 읽기 상한이 없어 매달린다. 바쁜 시각 90 rps × 약 3초 이상이 웹 작업자 150 을 넘는다(F72-H 의 옛 평시 계산 '웹 동시 약 90' 이 새 평시에 약 3배) |
| 3 | DB 앱 계정 접속 수 한도(ALTER ROLE ... CONNECTION LIMIT) 하향 (G, DB 계정) | OpenAI 2023-03-15 공식 write-up(새 Redis 클러스터의 최대 연결 수 설정 오설정, 연결 문턱에 닿기 전에는 드러나지 않음, 되돌려 복구) | 버림 원칙 9: 119 연결 표본에서 db01 5432 연결이 하루 내내 10(WAS 마다 풀 minIdle 5), 피크 시각에도 최대 14~15(§13 조회 2)다. 한도는 새 연결에만 걸려 이미 열린 10개로 대부분의 요청이 돌고, 순간 동시성이 5를 넘는 요청만 실패해 피해가 작다. 원본의 계기(새 클러스터로 전환)와도 다르다 |
| 4 | 라우터 정적 경로 실수(WAS 망 일부에 unreachable, blackhole, 잘못된 next hop) (G+K, 노드, 디스크) | 공식 사후 보고 못 찾음(웹 검색 2회: 개인 블로그와 벤더 문서뿐). next hop 을 잘못된 호스트로 보내는 꼴은 GitHub 2026-03-05 와 맞으나 그 원본은 같은 포털 F39-P 와 F39-R, F39-H 가 이미 쓴다 | 버림 원칙 1(경로 실수 원본 없음), 원칙 2(같은 원본, 같은 기전, 같은 포털 F39-P 와 증상까지 겹침) |
| 5 | 라우터 연결 추적 표 가득 (A+K, 노드, 디스크) | 없음(웹 검색 1회: 벤더 문서와 개인 기록뿐) | 버림 원칙 1, 9: 공식 사후 보고 없음(rejected 2026-10-09 같은 벽), T4 흔적 표 r23-rrct 실측에서 열린 연결 재사용으로 피해 기준 못 넘음 |
| 6 | 앱 이름 해석(DNS) 실패 (M, 민원 포털 앱) | Intercom 2024-11-05 공식 | 버림 구조적 불가: 앱 JDBC 주소와 균형기 구성원이 IP 다(`civil-petition/deploy/render.py:450` jdbc_url, `:459-466` BalancerMember). 이름 해석 경로가 없다 |
| 7 | 깨진 WAR 산출물 롤아웃(앱이 배포되지 않아 404, 5xx) (J, 민원 포털 앱) | Pipefy 2024-05-22 공식(산출물이 저장소에 없는 롤아웃) | 순위 뒤로(사람 검토 필요): `vm.service` war 는 sha256 이 고정된 VM 위 릴리스 파일만 쓰고 그 파일을 놓는 단계가 `civil-petition/deploy` 밖이다. 원본 꼴(산출물이 없음)을 VM 으로 옮기면 앞 WAR 를 지우는 꼴로 기전이 바뀐다 |
| 8 | 앱 계정 표 권한 회수 정합화 (G, DB 계정) | Inngest 2026-07-16 공식 | 버림 구조적 불가: petition_app 이 DB 와 표의 소유자라(`civil-petition/deploy/steps/db.sh:43` CREATE DATABASE ... OWNER) 회수가 먹지 않는다(rejected 2026-10-12 의 commerce, banking 과 같은 벽) |
| 9 | 봇 몰림이 공개 구절 검색으로 DB CPU 포화 (E, DB 인스턴스) | 공식 사후 보고 확정 못 함 | 버림 원칙 1, 컨트롤러 필수 중단: 느려짐 꼴이라 피크에 요청이 몇 초씩 쥐어 웹 작업자 150 을 채운다(메모 9) |
| 10 | db01 업무 NIC 무작위 손실 (K, 노드, 디스크) | Magic Pages 2026-10-20 | 버림 원칙 4(F39-P 시트 후보 3 과 같음: T4 r18-vqloss 실측 계기 흔적 약함), 매달림 꼴 필수 중단 위험 |
| 11 | WAS JVM 힙, Metaspace 축소 배포 (G, 민원 포털 앱) | 없음 | 버림 원칙 1: 공식 사후 보고 없음(F39-P 시트 후보 9 와 같음) |

제외 확인: 이번 실행 막힌 후보 없음. 폐기 기록 F91-R(두 WAS tomcat10 함께 정지, AWS S3 2017-02-28)과 F93-R(읽기 전용 풀 기본값, Vapi, UiPath)과는 원본과 주입이 다르다. rejected 의 MTU, 경로 삭제(Datadog 2023-03-08, 쿠버네티스 flannel 경로) 행과도 원본(Meta)과 주입(운영자 ip link)이 다르다.

## 4. 인과 사슬 (코드와 인프라 위치)

1. 계약: `scripts/scenarios/profiles/router_config_executor.py:65-80`(CONTRACTS 사전의 F95-R 항목, links ens20=down, 규칙, 경로, sysctl 없음, 표 이름 port-check 는 가드 작업 이름일 뿐).
2. 검사: `router_config_executor.py:123-142`(check_links 와 그 위 설명 주석: 하위 인터페이스 ens19, ens20, ens21 하나, down 만, 상향 ens18 과 관리 ens22 거절, `vm_executor_common.py:349-356` interface_allowed).
3. 운영자 줄과 되돌리기: `router_config_executor.py:188-254`(links, link_admin_up, state, check, undo_body, remove, op_apply_script, op_remove_script): 운영자 세션이 `sudo ip link set dev ens20 down` 을 치고, cleanup 은 `sudo ip link set dev ens20 up`, 가드와 root 되돌리기는 `ip link set dev ens20 up`.
4. 내려간 인터페이스: `civil-petition/deploy/inventory/t.json:160-166`(ens20, 192.168.125.1, downlink). 두 WAS 의 기본 경로가 이 주소다.
5. 경로가 사라진 뒤: 라우터 ACL 은 인터페이스가 아니라 주소로 허용하고(`civil-petition/deploy/render.py:370-381` _acl_rules), 기본 경로는 상향 192.168.123.1(하이퍼바이저)이다. 하이퍼바이저 T4-FWD 체인은 테스트베드 망끼리의 흐름을 버린다(`render.py:814-818` _chain_rules). 그래서 web01 → WAS 패킷은 버려지고 응답이 없다.
6. 균형기: `render.py:459-466`(BalancerMember connectiontimeout=3 retry=30), `civil-petition/deploy/templates/web/petition-site.conf:11-17`(balancer://wascluster, ProxyPass timeout=30).
7. 링크를 스스로 올리지 않음: `civil-petition/deploy/templates/common/netplan.yaml:1-6`(renderer networkd, 기본 ActivationPolicy 는 관리상 내린 링크를 다시 올리지 않는다).
8. 흔적 통로: `civil-petition/deploy/monitoring/log-monitors.json:37-43`(apache-error `:error]` → ERROR), `:32-36`(apache-access 5xx), 라우터 syslog 전달(rsyslog → 119), NMS 폴링(`templates/router/snmpd.conf`).

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): 라우터 rt-core01 NMS 장비 대상 `65b4ab9c-d1b4-42f6-be5c-7efb5c34cb3c`, target_kind node(그 장비의 ens20 상태). F72-P, F82-R 과 같은 층위다.
- 계기(`trigger_target_id`): 비움(근본과 같은 곳, 운영자 명령이 곧 계기).
- 정답 인정(accept): `rt-core01 ens20`, ens20 대상 `8dd90421-b8fa-435d-b3fd-5fd5be103296`, `rt-core01`, 장비 대상 번호.
- 부분(partial): was01, was02(관제에서 사라진 피해자), web01(5xx 를 낸 곳).
- 원칙 6: 사용자 요청은 정당했고 웹 서버와 WAS 는 스스로 고장 나지 않았다. 고쳐야 재발이 막히는 곳은 라우터에서 친 명령(과 그 운영 절차)이다. 원본이 지목한 층위("백본 라우터에서의 잘못된 운영 명령, 설정 변경")와 같다.
- 원칙 5: 관제 데이터만으로 낼 수 있다. 라우터 syslog 의 명령 줄이 무엇을 했는지 그대로 말하고, NMS 가 그 포트가 내려간 것을 보이며, 함께 사라진 서버가 정확히 그 포트 뒤의 두 대다. 왜 그 명령을 쳤는지는 beyond_data.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 기대 |
|---|---|---|
| 감지 | web01 Apache 오류 로그 ERROR 급증(평시 0), 접근 로그 5xx 급증, was01, was02 ICMP 0 과 가용성 DOWN, NMS ens20 상태 down 과 nms.interfaces.up 감소, 두 WAS 지표 끊김 | 이벤트, 군집, 인시던트는 기대로만 적는다(합격 조건 아님) |
| 피해 판정 | 러너: 상주 부하 접수번호 조회 비정상 비율(설계 1.0, 문턱 0.5) | 평시 창 최대 약 0.055(F80-H 모의) |
| RCA | 라우터 syslog 운영자 ip link 줄, NMS ens20, 함께 사라진 서버가 ens20 뒤 두 대, web01 오류 줄이 정상 WAS 주소를 가리킴, 다른 곳의 변경 없음 | §7 |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

평시 값은 2026-12-10 04:4x ~ 05:0x KST(2026-12-09 19:4x ~ 20:0x UTC) 119 조회(읽기 전용, q119-ch.sh 와 q119-vm.sh, 날짜 분할과 시각 범위를 건 질의). 조회와 결과 파일은 §13.

| 단계 | 읽는 곳(표, 칸, 대상) | 평시 | 장애 때(설계 예상, 첫 실행에서 확인) |
|---|---|---|---|
| 1. 사용자 피해 | `lucida_logs_local`, `event_source=log_monitor`, web01 접근 로그 감시 `d510390b-d2d3-4da4-9f1b-64af8cd16bdd`(ERROR = 5xx 줄) | 7일 5xx 는 12-08 하루 14,708줄(WAS 재시작 작업과 F80-H 실행)뿐, 12-09 0 | /petition/ 요청의 5xx 가 cleanup 까지 이어짐 |
| 2. 어디서 실패하나 | 같은 표, web01 Apache 오류 로그 감시 `66b554a1-5bdd-4452-bbbf-ed2a24877701` | 7일 :error] 62줄 모두 12-08(같은 때) | 192.168.125.11:8080, 192.168.125.12:8080 연결 실패(이유 문구 (70007) The timeout specified has expired, (110) 시간 초과, (113) 경로 없음 가운데 하나), 구성원 오류 상태(끔) 줄(첫 녹화 관측: 이유 문구는 (70007) 하나, 모든 구성원 오류 상태 AH01170 줄은 0줄). 같은 ens20 을 66 에서 반송파로 180초 끊은 T4 시험 r21-vlrt(11-26 02:14 ~ 02:23 KST, 흔적 표 `ref-civil-petition-injection-traces.md` 2절)에서 web01 error.log proxy_http:error 6,728줄, access.log 1,589줄, was01, was02 ICMP 0 과 가용성 DOWN → UP, rt-core01 ens20 if_oper_status 2 와 가용성 DOWN → UP, networkd 'Lost carrier', 'Gained carrier', linkDown trap 1행, 부하기 p95 6초가 실측됐다 |
| 3. 아래 계층은 어떤가 | VM `sms.server.icmp_status`(was01 `bda0dfa8-...`, was02 `ebdf15e2-...`, web01 `c5f7161d-...`, db01 `73343434-...`), `sms.cpu.utilization` 표본 수 | ICMP 24시간 최솟값 was01 1, was02 0(표본 하나), web01 1, db01 1. CPU 표본 1시간 60개씩(네 서버) | was01, was02 만 ICMP 0 이 이어지고 표본이 끊김. web01, db01 은 그대로. 오류 줄이 가리키는 바로 그 두 서버가 관제에서도 사라졌다 → 둘을 잇는 길을 본다 |
| 4. 길은 어떤가 | VM `nms.interface.if_oper_status`(rt-core01 ens20 `8dd90421-...`), `nms.interface.if_out_octets`, `nms.interfaces.up`(장비 `65b4ab9c-...`) | ens20 if_oper_status 7일 최솟값 1, nms.interfaces.up 7일 최솟값 5, ens20 if_out_octets 24시간 약 7.7만 ~ 168만 | ens20 이 up 이 아님(down 2 로 기대), 옥텟 멈춤, interfaces.up 4. ens19, ens21 은 up |
| 5. 누가 무엇을 했나 | `syslog_local` hostname rt-core01(app sudo, sshd, systemd-networkd) | sudo COMMAND 줄 7일 'nft list ruleset' 38, 'tail -n 20 /var/log/syslog' 38 뿐(ip link, ip route, nft -f, tc 0). syslog 는 11-30 부터 | 운영자 sysop 의 ssh 로그인, sudo 'ip link set dev ens20 down'(앞선 F72-H 녹화 때처럼 networkd 의 'ens20: Link DOWN', 'Lost carrier' 줄도 기대), cleanup 의 'ip link set dev ens20 up' |
| 6. 다른 원인 배제 | web01 auth.log 감시 `84be1294-...`, syslog(web01), 프로세스 표본(web01 apache2, 두 WAS java), db01 PostgreSQL 로그 감시 `17a5d386-...` | web01 sudo 줄은 날마다 status, tail 몇 쌍. apache2 주 pid 1개 | web01 설정 쓰기나 재시작 없음, apache2 pid 그대로, 회복 뒤 java pid 그대로, db01 FATAL 없음 |

조회 예(평시 rt-core01 sudo 줄 7일, 결과 `rt_sudo_7d.tsv`):
```
SELECT extract(message, 'COMMAND=(.*)$') cmd, count() c, min(received_at), max(received_at)
FROM lucida.syslog_local WHERE received_at > now() - INTERVAL 7 DAY AND hostname='rt-core01'
  AND app_name='sudo' AND message LIKE '%COMMAND=%' GROUP BY cmd ORDER BY c DESC
→ /usr/sbin/nft list ruleset 38 / /usr/bin/tail -n 20 /var/log/syslog 38 (2026-12-03 00:24 ~ 12-09 15:36 UTC)
```
조회 예(평시 ens20 상태): `min_over_time(nms.interface.if_oper_status{target_id="8dd90421-b8fa-435d-b3fd-5fd5be103296"}[7d])` → 1.

핵심 증거가 표본 데이터가 아니다: syslog 와 로그 감시는 패턴에 맞는 줄 전수, NMS 는 60초 폴링 전수, ICMP 는 매분 전수다. 트레이스, APM, DPM 은 이 도메인에 없다.

## 8. 감별

### 8-1. 같은 증상의 다른 원인과 가르기

| 비교 | 공통 | 가르는 관측 |
|---|---|---|
| F72-H(정식, 같은 라우터의 DB 쪽 ens21 이 하이퍼바이저에서 끊김) | 라우터 인터페이스 하나가 내려가고 그 뒤 서버가 관제에서 사라짐, 포털 전면 5xx | F72-H 는 라우터에 누구의 명령도 없고 db01 이 사라지며 WAS 앱 로그에 DB 연결 시간 초과가 쌓인다. F95-R 은 운영자 'ip link set dev ens20 down' 줄이 있고 WAS 두 대가 사라지며 WAS 는 요청을 받지 않아 오류 줄이 없다 |
| F39-P(후보, web01 프록시 대상을 서버 없는 주소로) | web01 Apache 의 연결 실패와 대상 끔, 즉시 5xx | F39-P 는 운영자 줄이 web01 에 있고 오류 줄이 서버 없는 주소(192.168.125.10)를 가리키며 WAS 는 ICMP 와 보고를 이어 간다. F95-R 은 오류 줄이 정상 WAS 주소이고 그 WAS 가 관제에서도 사라지며 변경이 라우터에 있다 |
| F72-P(후보, 같은 라우터 ACL 이 WAS → DB 재설정) | 라우터 운영자 변경, 포털 전면 5xx | F72-P 는 nft -f 줄과 커널 '[DB ACL]' 줄, WAS 앱 로그의 DB 연결 거부, WAS 와 DB 는 관제에 남음. F95-R 은 ip link 줄, NMS 포트 down, WAS 망 전체 단절 |
| F82-R(후보, 같은 ens20 에 속도 제한) | 같은 인터페이스, 운영자 명령 | F82-R 은 tc 줄, 포트 up 에 송신 버림 증가, WAS 핑 지연뿐. F95-R 은 포트가 내려가고 WAS 가 끊김 |
| F80-H(정식, 운영자가 db01 PostgreSQL 멈춤) | 운영자 명령 대상 착오(P), 포털 전면 5xx | F80-H 는 db01 에 systemctl stop 줄과 PostgreSQL FATAL, WAS 의 DB 연결 거부. F95-R 은 DB 쪽 흔적이 없다 |
| WAS 두 대 동시 다운(가상) | 두 WAS 가 함께 사라짐 | 서버가 죽으면 라우터 포트는 올라가 있다. F95-R 은 라우터가 ens20 을 내려갔다고 보고하고, 회복 뒤 java pid 가 그대로다 |

### 8-2. 정답지 감별(must_support, must_rule_out, contrast_with)

정답지 `scenario-metadata.json` F95-R 에 적었다. must_support 여섯(라우터 운영자 줄, NMS ens20, 두 WAS 함께 사라짐, web01 오류 줄의 정상 WAS 주소, 접근 로그 5xx, cleanup 뒤 회복), must_rule_out 여섯(WAS 장애나 배포, 웹 서버 설정 변경, 케이블이나 하이퍼바이저 끊김, DB 장애, 라우터 전체 장애나 다른 라우터 설정, 부하 몰림이나 Apache 한도). contrast_with: F72-H, F39-P, F72-P, F82-R, F80-H.

근거 칸 쓰기(2026-12-09 사용자 결정, 스킬 `references/files-and-checks.md` "정답지 근거 항목 쓰기"): 상태코드는 5xx, 순서는 인과가 있는 것만('cleanup 의 up 줄 뒤 링크가 돌아온다' 는 그 명령 없이 링크가 올라가지 않는 까닭이 있다), 시각은 '장애 시작 무렵', '장애 동안', 주입이 덜어 내는 것(두 WAS 의 보고, CPU)은 '평시와 같다' 로 쓰지 않고 '끊긴다, 늦게 보낸 표본은 회복 뒤에 들어온다' 로, 평시 잡음(WAS ICMP 의 한 표본 0, WAS 재시작 작업 때의 web01 오류 몇 줄)은 '내려간 채로 있지 않다', '없거나 드물다' 로 썼다. 부하기 원천(요청률, 단계 결과)은 근거에 쓰지 않았다. trap 표는 12-10 조회에서 0행이라 근거에 쓰지 않았다. 설계 수치(3초, 30초, 300초, 503, 502, Apache 오류 코드)는 이 시트와 story_ko.design_notes 에만 있다.

### 8-3. 미끼와 "운영자 변경 줄 = 정답" 지름길

러너 미끼(U7)는 웹 서버 설정 재적용과 WAS WAR 재배포다. 정답지에 이름이 나온 대상(rt-core01, web01, was01, was02)은 같은 도메인 VM 미끼에서 빠진다. 라우터에는 평시 운영자 조회 줄(nft list ruleset, tail)이 하루 몇 번 있지만 녹화 앞 구간에 들지 않을 수 있다. 첫 녹화(case-f95-r-v4-fbc038ce)의 평시에는 rt-core01 sudo 줄이 0이었고(운영자 일과 조회는 web01, was02 로 갔고 라우터 마지막 조회는 녹화 밖) 녹화본 안 라우터 운영자 로그인은 주입 때뿐이었다. 그래서 "라우터 운영자 로그인 = 범인" 지름길을 녹화가 늘 막지는 못하며, 근거는 로그인 자체가 아니라 명령 내용(ip link ... down)과 NMS ens20 상태로 읽어야 한다. 같은 라우터 운영자 줄이 F72-P(nft -f), F82-R(tc), F85-R(미끼, sysctl 상한 올림)에도 있어, 어떤 명령이 증상과 이어지는지 갈라야 한다.

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유: 길이 막힌다

- 평시 부하(2026-12-09 부터, 77bb1be): baseline 저점 5 ~ 피크 30 rps, browse 저점 10 ~ 피크 60 rps, 합 15 ~ 90 rps. 정적 첫 화면을 뺀 모든 요청이 `/petition/` 이고 모두 WAS 를 거친다.
- `ip link set dev ens20 down` 은 ens20 의 관리 상태를 내리고, 커널은 그 장치의 경로(192.168.125.0/24 연결 경로)를 지운다. web01 → 192.168.125.11, .12 패킷은 기본 경로(ens18 → 192.168.123.1, 하이퍼바이저)로 나가고, 하이퍼바이저 T4-FWD 의 망 사이 DROP(render.py:814-818)에 버려진다. WAS 쪽은 기본 경로(192.168.125.1 경유)가 그대로지만 다음 홉인 라우터 NIC 가 내려가 ARP 에 답하지 않으므로 나가는 것이 없다. 돌아오는 응답도 재설정도 없다.
- (설계 가정) web01 의 새 연결은 `connectiontimeout=3` 안에 실패하고, Apache 는 그 구성원을 `retry=30` 동안 오류 상태로 둔다. 두 구성원이 모두 오류 상태면 /petition/ 요청은 바로 503(쓸 구성원 없음)이다. 30초가 지나면 다음 요청들이 다시 시도해 3초 안에 실패하고 다시 30초 꺼진다. 구성원 하나만 빠졌다면 균형기가 다른 쪽으로 넘겨 흡수했겠지만(F87-R 시트 후보 2 의 벽), 여기서는 둘 다 같은 길 뒤에 있다.
- (첫 녹화 case-f95-r-v4-fbc038ce 관측, 2026-12-12) 구성원 끄기 줄(AH00959 'disabling worker ... for 30s' 구성원마다 1,197, AH00940 21)은 났지만 거의 모든 요청이 두 구성원에 차례로 연결을 시도했다(AH00957 18,038 으로 503 9,047 의 2배). 그래서 대부분 약 6초 뒤 503 이었고 web01 :80 ESTABLISHED 가 90 에서 약 178, apache2 스레드가 82 에서 163 으로 늘었다. 모든 구성원 오류 상태(AH01170) 줄은 0이었다. 균형기 forcerecovery 기본값 On 탓으로 보인다(추정, web01 설정 미확인). entry_status 0 틱은 없었다. 정답지의 설명 칸과 근거 칸을 이 관측대로 고쳤다(장부 §6).
- 가장 가까운 실측은 같은 ens20 을 66 에서 반송파로 끊은 T4 시험 r21-vlrt 다(§7 단계 2 칸). 수단 차이로 달라질 것: 반송파 끊김은 연결 경로가 남아 이웃 찾기(ARP)가 실패하고, 관리상 내림은 연결 경로가 사라져 패킷이 기본 경로로 66 에 가서 버려진다. 그래서 연결 실패 이유 문구가 다를 수 있고((113) 경로 없음 대신 (70007), (110) 시간 초과), networkd 줄은 'Lost carrier' 와 함께 'Link DOWN' 이 기대된다(T3 에서 라우터 안 ip link 로 내렸을 때는 linkDown, linkUp trap 이 둘 다 왔다). 두 수단 모두 연결 상한 3초 안 실패라 다시 시도 창 길이(약 6초)와 피해 꼴은 같다.
- "별도 작업이 CPU 를 쓴다" 꼴이 아니라 "길이 막힌다" 꼴이라 테스트베드가 한가해도 피해가 난다. 요청이 WAS 에 닿지 않아 WAS 풀, DB 와 무관하다.

### 9-2. 러너 필수 중단 조건(entry_status 0)에 걸리지 않는 이유

- entry_status 는 부하기의 마지막 민원 신청 상태다(`scripts/scenarios/profiles/loadgen_monitor.py:122-125`). 0(10초 시간 초과)이 2틱(30초) 이어져야 중단이다.
- (설계 가정. 첫 녹화에서는 거의 모든 요청이 약 6초 차례 시도 뒤 503 이었고 entry_status 0 틱은 없었다, §9-1) 거의 모든 요청은 바로 503 이다. 다시 시도 창의 요청은 한 구성원 연결에 3초, 실패하면 균형기가 다른 구성원으로 넘겨 다시 3초를 써 약 6초 안에 503 이다(같은 ens20 을 66 에서 끊은 T4 시험 r21-vlrt 의 부하기 p95 6초와 맞는다). 10초를 넘는 것은 둘뿐이다. (가) 쓸 구성원이 없을 때 토막마다 처음 온 요청 하나가 균형기 timeout=30 까지 기다렸다 다시 시도(약 33초, 지휘 세션 메모 9, scratchpad `f94r-waiter.ot5L` 실측). (나) 끊기는 순간 web01 이 WAS 와 열어 둔 연결에 실린 요청이 Ubuntu 기본 Timeout 300초까지 매달림. 그 수는 WAS 쪽 연결 표본(web01 출발 8080 ESTABLISHED)으로 새 평시(12-09 14시 KST 뒤) WAS 마다 시각 평균 약 3.8 ~ 7.1, 최대 8 ~ 11 이다(§13 조회 3). web01 쪽 표본은 원격 끝마다 하나만 실어 WAS 마다 1개로 보이므로 근거로 쓰지 않는다(1차 평가 지적으로 정정).
- 새 평시 바쁜 시각에는 다시 시도하는 약 6초 동안 들어온 요청이 모두 그 창 끝까지 쥐어 웹 작업자 150 이 잠깐 찰 수 있다(90 × 6 = 540). 줄에 선 요청은 앞선 시도가 실패해 구성원이 다시 꺼진 뒤 작업자를 얻어 바로 503 이다(F39-P 모의와 같은 꼴).
- 모의 1판(`/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/f95/sim/sim.py`, 결과 `sim.out`, 시각마다 600초 50회, 연결 표본을 잘못 읽어 K 가 작고 다시 시도 창이 3초): F39-P 새 평시 모의 틀에 구성원 둘(같은 때 다시 시도, 보수적), 토막마다 기다리는 요청 하나(약 33초), 끊기는 순간 매달리는 연결 K=4(평시 표본 2 의 두 배, 보수적, 300초), 웹 작업자 150(FIFO), 15초 틱의 마지막 신청 상태를 넣었다. 결과: 4시(5+10), 7시(9+18), 10시(18+35), 13시(26+53), 16시(30+60) 모두 2틱 연속 0 이 0/50. 3초 넘게 기다린 요청 몫 0.08~0.26%, 줄에 선 요청 최대 0, 0, 14, 92, 115. 신청 10초 초과는 신청 1,000건에 약 0.4~3건이다.
- 모의 2판(1차 평가 반영, `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/f95/sim/sim2.py`, 결과 `sim2.out`, 시각마다 600초 50회): 다시 시도 창을 구성원 둘의 차례 시도(창 약 6초, 창 안 요청은 창 끝까지 쥠)로, 매달리는 연결 K 를 WAS 쪽 표본 근거로 4시 10, 7시 10, 10시 12, 13시 16, 16시 22, 22시 16 으로 넣었다. 결과: 여섯 시각 모두 2틱 연속 0 이 0/50, 3초 넘게 기다린 요청 몫 약 8%(모두 다시 시도 창의 6초 안 요청), 줄에 선 요청은 k6 가상 사용자 상한(시나리오마다 150)에 닿을 만큼 차지만 창 끝에 바로 503 이다. 신청 10초 초과는 신청 1,000건에 약 0.7~2.2건이다.
- 평가자 재모의(`/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/f95r-review.iCwY/sim3.py`, 결과 `sim3.out`, 시각마다 300회, 유지 720초): 가상 사용자별 로그인 풀림(신청 중단), WAS 쪽 실측 기반 K 8 ~ 22, 유지 중 k6 한 시간 재시작을 넣어 2틱 연속 0 중단이 합쳐 9/3600(약 0.25%), 가장 나쁜 칸 1%, 요청 10초 초과 몫 0.07~0.15% 였다. 2차 평가자가 같은 모형을 다른 시드로 다시 돌려(`/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/f95r2-sim.eyH0/sim3.py`, 결과 `sim3.seed91357.out`, 칸마다 200회) 9/2400(약 0.38%), 가장 나쁜 칸 1.5% 를 얻었다. 두 재모의 합은 약 0.3%(18/6000), 칸별 최대 1% 안팎이다. 이 시나리오의 필수 중단 위험은 이 크기로 본다.
- 로그인이 풀린 가상 사용자는 신청을 보내지 않으므로(재로그인 여정이 실패하면 citizenLoggedIn 이 false, `civil-petition/loadgen/script.js:152-170, 262-270`) 장애 몇 분 뒤 신청이 끊기고 entry_status 는 마지막 신청 값에 머문다. 그 마지막이 10초 초과일 확률은 위 몫과 같은 크기다. 모의 1, 2판은 로그인 풀림을 넣지 않았고 평가자 재모의 두 번이 넣었다(합 약 0.3%, 칸별 최대 1% 안팎). 평시의 1분짜리 몰림은 어느 모의에도 없어 중단 확률은 "모의보다 클 수 있음" 이지만, 매달리는 요청이 구조적으로 토막마다 하나와 열린 연결 몇 개뿐이라 그 크기에 머문다.
- F72-P, F39-P 와 같은 관측, 같은 중단 조건이다.

### 9-3. 판정과 강도

- 강도: 계약 하나(ens20 down), 10분 유지(min_hold 10m, settle 60s, timeout 15m, max_injection_duration 20m). 강도 찾기 사다리 없음.
- 성공: `lookup_nonok_rate`(loadgen.read_step_status_rate, 접수번호 조회 단계, 쿠키 없는 공개 경로) ≥ 0.5, 3틱. 설계 예상 1.0.
- 배제: achieved_rps < 2.0(2틱), 중단: entry_status = 0(2틱), 회복: target_health 200, entry_status 200, lookup_nonok_rate < 0.1(2틱). F72-P, F39-P 와 같은 관측과 문턱.
- 새 평시 저점(KST 4시)에도 접수번호 조회가 초당 약 6(0.30 × baseline + 0.45 × browse), 30초 창 약 180건이라 비율이 늘 실린다. 평시 창 최댓값 약 0.055(F80-H 모의, 없는 번호 1%)라 문턱 0.5 와 겹치지 않는다.
- 녹화 시각: KST 01:00 ~ 05:00 을 피한다(01:10 was02 통계 배치 `templates/was/petition-stats.timer`, 02:20 보관 배치, 03:30 백업). 고립된 was02 에서 배치가 돌면 DB 에 닿지 못해 다른 오류가 섞인다. 피해가 비율이라 그 밖의 시각은 어디든 선다(k6 시각 위상 약 37분은 강도에 영향이 없다).

### 9-4. 첫 실행 확인 항목 (첫 녹화 case-f95-r-v4-fbc038ce 에서 확인, 2026-12-12)

큐 note 에 같은 목록을 적었다.

첫 녹화 결과(검증 보고서 `~/dev/testbed-ops/verifications/2026-12-12-0558-F95-R-run-fbc038ce.md` 3절): 1 운영자 sudo down, up 줄(COMMAND 경로 /usr/sbin/ip)과 networkd 'Link DOWN', 'Lost carrier', 'Link UP', 'Gained carrier' 모두 옴. 2 ens20 if_oper_status 2 로 10번 폴링, interfaces.up 5 에서 4, 옥텟 0, ens19, ens21 up, 가용성 ens20 은 DOWN 뒤 DISABLED. 3 networkd 가 스스로 올리지 않음(실행기 상태 'ours' 기록은 남지 않아 값 자체는 미확인). 4 두 WAS ICMP 0, SMS 지표 표본 660초 공백이고 회복 뒤 재전송 없음(로그 감시 줄만 늦게 옴, syslog UDP 는 장애 중 줄을 잃음). 5 이유 문구는 (70007) 하나, AH00959 와 AH00940 은 있고 AH01170 은 0줄, 분당 상한에 묶이지 않음, 열린 연결 11개는 약 300초 뒤 502 와 AH01102. 6 5xx 9,058줄(분마다 요청 전수), entry_status 0 틱 0. 7 apache2, java, postgres 주 pid 그대로, db01 보고 끊김 없음. 8 되돌림 뒤 약 30초 안에 조회 비정상 0.075(retry 30초를 기다리지 않은 것으로 보임). 9 linkDown, linkUp trap 둘 다 옴. 10 대부분 약 6초 뒤 503, apache2 스레드 82 에서 163, MaxRequestWorkers 줄 0. 11 접근 로그 감시는 분당 900줄로 상한에 닿지 않음. 녹화 평시에 라우터 운영자 조회 줄이 없었다(§8-3).
1. rt-core01 syslog 의 운영자 sudo 줄('ip link set dev ens20 down', cleanup 의 'up')과 COMMAND 경로, systemd-networkd 의 'ens20: Link DOWN', 'Lost carrier' 줄이 오는지.
2. NMS 의 ens20 if_oper_status 가 down(2)으로 폴링되는지, nms.interfaces.up 이 5 에서 4 로, ens20 옥텟이 멈추는지, 라우터 폴링과 ens19, ens21 이 그대로인지.
3. networkd 가 관리상 내린 링크를 스스로 올리지 않는지(실행기 상태가 성공 3틱 동안 ours).
4. was01, was02 의 ICMP 0, SMS 표본 끊김, 회복 뒤 에이전트가 밀린 표본을 다시 보내는지(보내면 그 수집 시각 칸).
5. web01 Apache 오류 로그 감시의 연결 실패 이유 문구((70007) The timeout specified has expired, (110) 시간 초과, (113) 경로 없음 가운데 무엇인가), 구성원 오류 상태(AH00959 꼴), 모든 구성원 오류 상태(AH01170 꼴) 줄과 분당 전달 상한(약 1,450줄) 때문에 밀리는지, 열린 연결에 실린 요청의 약 300초 뒤 502 와 (70007), AH01102 줄.
6. 접근 로그 감시의 5xx 양과 지연, 조회 비정상 비율의 오르내림과 성공 판정 시각, entry_status 0 틱(기대 0).
7. web01 apache2 주 pid 그대로, 회복 뒤 두 WAS java pid 그대로, db01 보고와 PostgreSQL 로그 감시 FATAL 없음.
8. cleanup 뒤 retry 30초 안에 조회 비정상 0.1 아래.
9. trap 표(snmp_traps_local)가 12-10 조회에서 0행이었으니 linkDown trap 이 오는지(정답 근거에는 쓰지 않았다).
10. 다시 시도 창 요청의 지속 시간(설계 약 6초, 구성원 둘 차례 시도)과 그 창의 웹 작업자 점유(web01 apache2 자식 프로세스와 스레드 수 표본, MaxRequestWorkers 도달 줄).
11. 접근 로그 감시 줄이 분당 약 1,450줄로 묶이는지(12-08 F80-H 때 실측, 장애가 끝나자 남은 줄을 보내지 않았다).

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(Meta 2021-10-04, 공식 엔지니어링 블로그)와 요소별 대응표, 기전 동일(망 장비에서 친 유지보수 명령이 운영 트래픽을 나르는 연결을 내려 그 뒤의 서비스가 끊김), 차이 목록 (§2)
- [x] 장부 갱신(§4-1 행, §6 기록), 묶음 P 15→16(11%), 정답 위치 노드, 디스크 14→15(10%), 결제 경로 14(10%) 무관, 서비스 민원 19→20, 고른 이유, 20% 상한 아래, 단순 규칙 판정 통과 (§3)
- [x] 근본 원인 위치: 라우터 ens20(inventory t.json:160-166), 계약 router_config_executor.py:65-80, 경로가 사라진 뒤의 길(render.py:370-381, 814-818) (§4)
- [x] 근본 원인의 흔적이 119 에서 조회됨: rt-core01 syslog 운영자 sudo 줄 평시 꼴(조회만), NMS ens20 if_oper_status 평시 1, nms.interfaces.up 평시 5, WAS ICMP 와 표본 평시 (§7)
- [x] 핵심 증거가 표본 데이터(트레이스, APM)에만 있지 않다: 이 도메인은 트레이스, APM 이 없고 증거는 syslog, 로그 감시, NMS 폴링, ICMP 전수 (§7)
- [x] 계기 흔적: 라우터 syslog 의 운영자 로그인과 'ip link set dev ens20 down', NMS 포트 상태. 인공 지연 없음(연결 실패는 경로가 없는 실제 결과) (§7)
- [x] 정답이 관제 데이터로 낼 수 있는 결론(명령 줄이 한 일을, NMS 가 포트를, 사라진 서버가 그 포트 뒤를 말함), 코드 설계 결함 추론 불필요 (§5)
- [x] 정답지 세 칸이 원칙 6대로(근본 rt-core01 ens20 상태, 계기 비움, 부분 was01, was02, web01) (§5)
- [x] 감지, 피해 판정, RCA 증거 각각 (§6)
- [x] 주입 도구가 데이터에 시나리오 id 를 남기지 않음: 운영자 줄은 'ip link set dev ens20 down' 뿐, 가드 작업 이름 cfg-port-check 와 실행기 배관 줄은 첫 rsyslog 규칙이 거른다. 노드 프로그램에 id 낱말이 없음을 시험이 확인(§12)
- [x] 피해 계산(§9-1)과 필수 중단 조건 회피(§9-2), 모의 (§9-2)

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

- NMS 는 if_oper_status 만 모으고 if_admin_status 를 모으지 않는다(12-10 VM 계열 이름 조회). 관리상 내림과 케이블 끊김이 NMS 지표로는 같아 보이고, 가르는 것은 라우터 syslog 의 명령 줄뿐이다. ifAdminStatus 를 모으면 "누가 내렸나" 가 지표로도 선다.
- trap 표 `snmp_traps_local` 이 12-10 조회에서 0행이다(min, max 도 빔). F72-H 설계 때(11-27)는 linkDown trap 이 있었으니 119 재구성(11-30) 뒤 trap 수집이 비었는지 확인할 거리다.
- 서버 관제가 인밴드라 라우터 포트가 내려가면 그 뒤 서버의 SMS 보고가 끊긴다. 에이전트가 밀린 표본을 다시 보내는지에 따라 장애 동안 그 서버의 데이터가 늦게 생기거나 비어 있다(첫 실행에서 확인).

## 12. 이번에 바꾼 공용 부분

- `router_config_executor.py`: 선택 키 `links`(`OPTIONAL_KEYS`, `LINK_STATES`, `check_links`)와 노드 쪽 links 처리(state, check, undo_body, remove, op_apply_script, op_remove_script 를 공용 몸체를 감싸 늘림), 계약 `CONTRACTS["F95-R"]`. 키가 없는 계약은 인자 넷(table, text, routes, sysctls)과 동작이 그대로다(시험이 F72-P, F85-R 인자 수를 확인). `vmhost.firewall` 과 공용 `FIREWALL_BODY` 는 바꾸지 않았다.
- 실행기 시험 `test_ready_profile_executors.py` `CivilPetitionVmExecutorTests.test_f95r_operator_takes_the_was_downlink_down_and_it_comes_back_every_way`(실제 커널 이름공간의 dummy ens20): 계약 그대로 preflight, run(운영자 sudo 줄 하나, 링크 down, 연결 경로 사라짐, 66 핑), 중복 preflight, run 거절, cleanup(운영자 up 줄 하나, 링크와 경로 돌아옴), 두 번째 cleanup 은 아무것도 치지 않음(재부팅 뒤와 같은 꼴), 운영자 세션 실패 때 root 되돌리기, 운영자 없는 cleanup 의 root 되돌리기, 가드 되돌리기 파일(운영자 없이 up), 남의 내려간 링크(낡은 상태)는 preflight, run 거절이고 아무것도 걸거나 치지 않음, 상향, 관리 NIC, 없는 이름, up, 둘, 빈 목록 거절, 노드 프로그램에 id 낱말 없음. 같은 파일 F85-R 시험의 `allowed_scenarios` 고정 목록에 F95-R 을 덧붙임.
- 개수 핀과 고정 목록: `test-scenarios.sh`(전체 162→163, ready 137→138, fixed 156→157), `test_registry_contracts.py`(카탈로그 수, live 목록 셋, 끝 5개), `test_data_network_executor_foundations.py`(끝 6개), `test_recording_queue.py`(후보 20→21), `test_ready_profile_executors.py`(live 목록).
- 장부 §4-1 행, §6 기록. 자료 문서 M22 에 Meta 2021-10-04 행. 러너 코드 변경 없음(기존 관측 쿼리 재사용).

## 13. VM 접속 기록과 검사 기록

VM 접속: 없다. 설계 조사는 119 조회(ClickHouse 읽기 전용, VictoriaMetrics HTTP)와 저장소 읽기만 했다. 66 쪽 ssh, 러너 run, cleanup 호출 없음.

119 조회(2026-12-09 19:4x ~ 20:0x UTC, 결과 파일은 `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/f95/`):
1. rt-core01 sudo 줄 7일(§7 조회 예) → `rt_sudo_7d.tsv`. rt-core01 syslog 수집 시작 2026-11-30 07:45 UTC.
2. db01 5432 연결 수 시각별(24시간): `SELECT toHour(toTimeZone(ts,'Asia/Seoul')) h, min(n), avg(n), max(n) FROM (SELECT timestamp ts, count() n FROM lucida.host_connections WHERE timestamp > now() - INTERVAL 24 HOUR AND host_name='192.168.126.11' AND local_port=5432 AND state='ESTABLISHED' GROUP BY ts) GROUP BY h` → 대부분 10, 14 ~ 21시 최대 12 ~ 15(후보 3 근거).
3. web01 ↔ WAS 8080 연결 수 시각별(24시간). web01 쪽(target_id web01, remote_port 8080) → 0 ~ 23시 모두 2(WAS 마다 1, `web_was_conns_24h.tsv`)인데, 이 표본은 원격 끝마다 하나만 싣는 꼴이라 1차 평가 지적대로 WAS 쪽으로 다시 쟀다(2026-12-09 20:5x UTC): `SELECT host_name, toHour(toTimeZone(ts,'Asia/Seoul')) h, avg(n), max(n) FROM (SELECT host_name, timestamp ts, count() n FROM lucida.host_connections WHERE timestamp > now() - INTERVAL 24 HOUR AND host_name IN ('192.168.125.11','192.168.125.12') AND local_port=8080 AND remote_addr='192.168.124.11' AND state='ESTABLISHED' GROUP BY host_name, ts) GROUP BY host_name, h` → 새 평시(14시 KST 뒤) WAS 마다 평균 3.8 ~ 7.1, 최대 8 ~ 11, 7 ~ 13시는 2(옛 평시), 0 ~ 6시 평균 3.7 ~ 5.1(`was_side_conns_24h.tsv`).
4. web01 접근, 오류 로그 감시 7일 날짜별 → `web01_monitors_7d.tsv`(12-08 14,708줄, 62줄뿐).
5. VM: ens20 if_oper_status 7일 최솟값 1, if_out_octets 24시간 최솟값 76,686.7, 최댓값 1,685,122.9, nms.interfaces.up 7일 최솟값 5, sms.server.icmp_status 24시간 최솟값(was01 1, was02 0, web01 1, db01 1), was02 0 표본 1개(`was_icmp0_24h.txt`), sms.cpu.utilization 1시간 표본 60개씩(`sms_cpu_samples_1h.txt`).
6. trap: `SELECT min(received_at), max(received_at), trap_oid, count() FROM lucida.snmp_traps_local GROUP BY trap_oid` → 0행. syslog 의 networkd 줄 30일: tb-w1~3, tb-cp 의 veth 줄만(rt-core01 은 11-30 뒤 링크 시험이 없어 0).
7. NMS 계열 이름(VM label `__name__`): nms.interface.if_oper_status 는 있고 if_admin_status 는 없다.

검사 5개(전용 워크트리 origin/main 5f1efe8 위, 2026-12-09 20:1x ~ 20:5x UTC, 다른 세션의 unittest 가 끝난 뒤 하나씩):

- `python3 -m unittest discover -s scripts/scenarios/tests -q`: 1089 통과(`unittest.log`). 그 전에 개수 핀과 고정 목록(§12)을 새 id 로 맞췄다. 정답지 코드 위치 문구를 고친 뒤 `test_answer_keys`, `test_registry_contracts` 88 통과.
- `bash scripts/scenarios/test-scenarios.sh`: PASS(첫 실행은 전체 개수 핀 162 에서 멈춤, 핀 세 개를 맞춘 뒤 통과).
- `python3 scripts/scenarios/generate-manifests.py --check`: PASS 163.
- `python3 scripts/scenarios/compile-plan.py --scenario f95-r-petition-router-was-link-admin-down`: 통과(live 계획, side_effects false).
- `(cd ~/dev/testbed-create/rca-scenario-runner/backend && uv run pytest tests -q)`(러너 origin/main 7725c30): 838 통과(`pytest.log`).
- 1차 평가 반영 뒤 다시 돌림(2026-12-09 21:xx UTC, 다른 검사가 없을 때 하나씩): unittest 1089 통과(`unittest2.log`), test-scenarios.sh PASS, generate-manifests --check PASS 163, compile-plan 통과, 러너 pytest 838 통과(`pytest2.log`). 실행기 파일 1~64행이 HEAD 와 같음을 diff 로 확인(F72-P `:42-52`, F85-R `:56-64` 범위 글 그대로).
- 2차 평가 권고(글) 반영과 origin/main 39938dc 위 rebase 뒤(장부 §6 기록 충돌은 양쪽 줄을 다 남김, 개수 핀 변동 없음): unittest 1092 통과(`unittest3.log`), test-scenarios.sh PASS, generate-manifests --check PASS 163, compile-plan 통과, 러너 pytest 838 통과(`pytest3.log`).
- 실행기 시험 셋을 따로 먼저 돌림: `test_f95r_...`, `test_router_change_goes_the_operator_way_and_is_undone`, `test_f85r_...` 통과(첫 시도에서 노드 프로그램 주석의 id 낱말을 시험이 잡아 지웠다).
