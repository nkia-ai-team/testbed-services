---
title: F82-R 설계 시트, 민원 포털 라우터에서 운영자가 WAS 쪽 포트에 속도 제한을 너무 낮게 걸어 큐가 넘침
status: Draft
owner: project
last_reviewed: 2026-11-27
tags:
  - scenario
  - design
  - network
  - civil-petition
summary: 민원 포털(SMS, NMS 전용 전통 3계층 테스트베드) 라우터 rt-core01 에서 운영자가 WAS 쪽 포트 ens20 송신에 1100 kbit/s, latency 100ms(2026-12-24 고침. 그 전 1000 kbit/s 와 400ms, 2026-12-09 상주 부하 올림 전 400) 속도 제한(tbf)을 거는데, 바쁜 시간 그 포트 트래픽(2026-12 하순 60초 값 중앙 약 1,140~1,160 kbit/s)이 그보다 조금 많아 짧은 큐가 넘치고 패킷이 버려져, 웹의 요청과 DB 응답이 was01, was02 에 늦게 닿고 두 연결 풀이 상한까지 늘어 포털 요청 다수가 3초 넘게 걸리며 일부는 실패할 수 있는 시나리오(Google Compute Engine 2015-03-07 재구성)의 설계 근거. 사용자와 정한 카드 C3.
---

# F82-R 설계 시트

- id `F82-R`, slug `f82-r-petition-router-was-rate-limit-queue-overflow`, 도메인 `civil-petition`(SMS + NMS 테스트베드)
- 사용자와 정한 카드: C3 "운영자가 라우터 WAS 망 포트에 속도 제한을 너무 낮게 걸어 큐 넘침"(`~/dev/testbed-ops/v4/scenario-design/cards.md`)
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드, 녹화 대기 큐에 추가(note: 새 테스트베드 첫 시나리오, 흔적 표 실측과 119 보강 뒤 녹화, 3초 설정 적용과 러너 새 관측 배포 확인, KST 16~18시)
- 주입 수단: 기존 실행기 `router.qdisc` 에 새 모드 `operator-rate`(운영자 경로, 부하 창 preflight)와 첫 계약. 기존 모드(rate, netem)의 동작과 파라미터는 그대로. 동반 부하 없음(상주 부하가 피해를 낸다)
- ID: 같은 라우터의 F72 사례군(F72-R, F72-P, F72-H)은 "WAS 에서 DB 로 가는 길이 막힘"이고 R, P, H 가 다 찼다. 이 카드는 원본(Google 2015-03-07)과 기전(큐 넘침)이 새로워 새 사례군 F82 의 R 로 둔다. 이 실행의 다른 설계 세션과 번호가 겹칠 수 있다(지휘 세션이 rebase 때 확인).
- 러너 변경: 새 관측 `loadgen.http_p95_ms`(러너 `LOADGEN_FIELDS` 한 줄, `observation_queries.json` 한 항목, 커밋 안 함, 러너 재빌드 필요, §12)
- 재설계(2026-12-31, 사용자 결정): 중단 원인은 웹 서버 작업자 상한 150 이 부하기 가상 사용자 상한 합 300 보다 작아 생긴 keep-alive 닫힘 EOF 였다. web01, websvr01 작업자 상한 400, controller 시작 창 16:00~18:20. 강도와 범인, 방향 그대로. 정본 §9-000.
- 강도 고침(2026-12-24, tb-master 승인 안 1): rate 1000 → 1100 kbit/s, latency 400 → 100ms. 12-24 실행이 입구 끊김으로 중단되고 평시가 올라 제한 1000 이 창 위로 거절돼서다. 로그인을 실제 꼴로 고친 모의와 판단은 §9-00 이 정본이고 아래 12-09 정정과 §9-0 은 기록이다. 근거 칸은 tc 명령 줄, 단위 실수 이야기, 피해 꼴만 고쳤다(범인, 묶음, 정답 위치, accept 그대로).
- 새 평시 정정(2026-12-09, 상주 부하 올림 77bb1be 뒤): ens20 바쁜 시간 송신이 약 424 에서 약 1,050 kbit/s 로 늘어 제한값을 400 → 1000 kbit/s 로 옮겼다(바쁜 시간 비 약 1.05, preflight 창 102~112% 그대로). 새 부하 꼴(baseline + browse, 시나리오마다 가상 사용자 150)로 실제 커널 모의를 다시 돌린 결과와 판단은 §9-0 이 정본이고, §1, §4, §9-1 ~ §9-4 의 400 과 424 는 옛 평시 기록이다. 정답지 근거 칸은 같은 날 사용자 결정 규칙(방향과 문턱)대로 고쳤다.

## 1. 요약과 비유

민원 포털은 웹(web01), WAS 두 대(was01, was02), DB(db01) 가 라우터(rt-core01) 하나로 이어진 전통 3계층이다. 라우터의 WAS 쪽 포트 ens20 은 라우터가 WAS 망으로 보내는 것 전부, 곧 웹 서버가 넘기는 요청과 DB 서버가 돌려주는 질의 응답을 나른다. 바쁜 시간(KST 16~18시) 이 포트는 60초 평균 약 424 kbit/s 를 보낸다.
운영자가 라우터에 로그인해 이 포트 송신에 토큰 버킷 속도 제한을 건다: `sudo tc qdisc add dev ens20 root handle 1: tbf rate 400kbit burst 32kb latency 400ms`. 400 Mbit 상한을 뜻했다면 단위 한 글자(m 대신 k)를 잘못 친 꼴이고, 그 값이 하필 바쁜 시간 트래픽보다 조금 작다.
큐가 넘쳐 패킷이 버려지고 나머지는 큐에서 기다린다. 요청과 DB 응답이 WAS 에 늦게 닿아 요청마다 DB 연결을 몇 초씩 쥐고, 두 연결 풀(각 40)이 차서 나머지 요청은 3초 기다린 뒤 실패한다. 포털은 느려지고(요청 대부분 3~10초) 일부는 503, 500 이다. DB 서버와 웹 서버는 한가하고 핑도 빠르다. WAS 두 대의 핑만 약 1초로 늦다.

비유: 건물 안쪽 사무실(WAS)로 들어가는 복도에 "한 번에 몇 사람만" 이라는 통제선을 쳤는데, 숫자를 잘못 적어 점심시간 인파보다 조금 적다. 복도 앞에 줄이 늘고 몇은 돌아가며, 안에서는 서류(DB 응답)를 기다리는 직원이 창구를 붙잡고 있어 창구도 꽉 찬다. 금고실(DB)과 정문(웹)은 한가하다.

## 2. 원본 사례

### 2-1. 고른 사례: Google Compute Engine, 2015-03-07

- 상태 페이지 사고 "Google Compute Engine Incident #15046"(GCE connection issue, 상세 보고 2015-03-08 게시), [공식](https://status.cloud.google.com/incident/compute/15046). 자료 문서 `ref-real-world-incidents.md` M19(레이트 리밋 오설정)에 이번에 더함(출처가 말한 사실만).
  - 09:55 ~ 10:38 PST(43분) VM 의 바깥으로 나가는 패킷이 간헐적으로 버려짐. 인터넷과 다른 Google 서비스로 가는 송신이 영향, "VM execution and VM-to-VM network traffic was unaffected during this interval."
  - 원인 문장: "The root cause of the packet loss was a configuration change introduced to the network stack designed to provide greater isolation between VMs and projects by capping the traffic volume allowed by an individual VM." 시험은 통과했으나 운영에서 "it affected some VMs in an unexpected manner".
  - 사용자 영향은 VM, 영역, 사용자 망에 따라 눈에 띄는 영향 없음부터 응답이 느려지거나 시간 초과까지. 탐지: 자동 망 감시가 18분 뒤 알림. 완화: 설정 변경 되돌리기(10:35 시작, 10:38 회복). 재발 방지: 운영과 같게 시험하고 망 변경은 작은 몫부터.

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | VM 마다 트래픽 양을 묶는(cap) 망 스택 설정 변경 | 운영자가 라우터 rt-core01 WAS 쪽 포트 ens20 송신에 tbf 속도 제한을 넣음(운영자 ssh 로그인, `sudo tc qdisc add ... tbf rate 400kbit ...`) |
| 원인이 된 결함 | 상한이 일부 VM 의 실제 트래픽에 예상과 다르게 걸림 | 상한 400 kbit/s 가 그 포트의 바쁜 시간 트래픽(약 424 kbit/s)보다 조금 작음(단위 실수로 보이는 값, 의도는 데이터 밖) |
| 전파 경로 | 상한을 넘는 송신 패킷이 버려짐 | 상한을 넘는 패킷이 큐에서 기다리다 넘치면 버려짐 → TCP 재전송과 느려짐 → 요청과 DB 응답이 WAS 에 늦게 닿음 → 풀 연결이 오래 묶여 두 풀이 참 |
| 사용자 증상 | 영향 없음부터 응답 지연, 시간 초과까지 | 요청 대부분 3~10초, 부하 창 안 모의에서 약 1.3~7.5% 실패(풀 기다림 3초 뒤 503, 500, 또는 사용자 10초 시간 초과). 한가한 시간이면 영향 없음(실행기 preflight 가 그 시각을 거절) |
| 원인 쪽 상태 | VM 실행과 VM 사이 트래픽은 정상 | 라우터, 포트(up), DB 서버, 웹 서버, WAS CPU 정상. 버림은 그 포트에만 |
| 탐지된 경로 | 자동 망 감시(패킷 손실) | 라우터 NMS ens20 송신 버림(ifOutDiscards)과 송신량이 제한에 붙음, WAS 핑 지연, 앱 느린 요청 WARN 과 풀 고갈 ERROR, 접근 로그 5xx, 라우터 syslog 의 운영자 tc 명령 |
| 완화와 복구 | 설정 변경을 되돌림 | 운영자가 큐 규칙을 지움(`sudo tc qdisc del dev ens20 root`), 밀린 것이 몇 초 안에 빠짐 |

기전 확인: 원인(트래픽 양을 묶는 망 설정 변경이 실제 트래픽보다 작게 걸림)에서 증상(송신 패킷이 버려져 응답이 느려지거나 시간 초과, 장비와 서버는 멀쩡)까지의 고리가 원본과 같다. 원본은 자동화된 설정 배포(VM 전체)이고 여기서는 운영자 한 명이 장비 하나에 친 명령이다(규모와 경로가 다르고 기전은 같다). 원본의 "VM, 영역, 사용자 망에 따라 영향이 달랐다"는 여기서 "부하가 상한보다 많을 때만 피해"로 재현된다.

### 2-2. 찾았지만 쓰지 않은 것

- Kolab Now 2026-11-06 "Incident report: Misconfigured traffic shaping"([블로그](https://blogs.kolabnow.com/2026/11/06/incident-report-misconfigured-traffic-shaping)): 회선 증설 뒤 트래픽 제어 정책을 고치다 실수, 약 29분 장애. 보고서가 값, 단위, 증상(손실, 지연)과 원인 확정을 적지 않고("remains to be determined"), 어긋남이 남용자를 막지 못한 쪽이라 이 카드(정상 트래픽을 너무 조임)와 맞음새가 약하다.
- Palo Alto 지식 문서(10G 포트의 QoS 송신 최대값이 100Mbps 로 걸려 장애)는 제품 안내라 공신력 있는 사후 보고로 쓰지 않았다.

## 3. 숫자 근거 (2026-11-27, `scenario-stats.py`, 정식 + 후보)

- 이번 실행에서 다른 점(공통 지시): 후보는 사용자와 정한 카드 10장이라 후보 넓게 뽑기를 하지 않는다. 숫자는 상한 확인용이다.
- 서비스: 설계 GT0 결정 3 (다)와 S 결정 4(T 와 S 한 몫, v4 시작 뒤 생성분만). 민원 4(F72-P, F80-P, F72-H, F81-R) → 5. `scenario-stats.py` 는 civil-petition 과 civil-petition-sms 를 따로 세고 v4 구간을 모르므로 손으로 셌다. 사용자가 두 테스트베드 카드 10장을 정해 서비스 균형으로 막지 않는다.
- 묶음(합계 122 → 123, 20% = 24.6): A 11, B 7, C 6, D 17, E 4, F 5, G 13, H 2, I 2, J 21, **K 5 → 6(5%)**, L 9, M 1, O 3, P 14, Q 2. 주 묶음 K(피해가 망 큐의 버림과 지연에서 난다), 계기가 운영자의 라우터 설정 변경이라 K+G(F44-R, F44-P, F72-R, F72-P 다음 다섯째). 현실 비중(네트워크 15%)에 비해 K 가 적다.
- 정답 위치: **노드, 디스크 11 → 12(9.8%)**(§2-1 '네트워크 등 인프라'). 결제 경로 14/123(11.4%, 무관).
- 같은 노드 쏠림(브리프 요구): rt-core01 이 정답인 것이 F72-P(K+G, 운영자 접근 규칙, 거부), F72-H(K, 링크 끊김, 변경 없음), F82-R(K+G, 운영자 큐 규칙, 버림과 지연)로 셋. 정답 위치 '노드, 디스크' 12 안에서 라우터 셋은 25%, 전체 123 의 2.4%. 기전 셋이 서로 다르고(거부, 끊김, 큐 넘침) 흔적도 다르다(§8). 단 라우터 운영자 변경이 원인인 것이 둘이고 라우터에는 U7 미끼가 없어 "라우터 운영자 변경 줄 = 정답" 지름길 위험이 있다(§13 사람이 정할 것).
- 단순 규칙 적중률(`--candidate F82-R`): 판정 보류(통과로 본다), 변경 원인 몫 33.3% → 30.0%(하한에 닿음, §10-1).
- 왜 이 후보인가: 사용자와 정한 카드. 결정 4(큐 넘침 버림만 라우터 ifOutDiscards 에 남김)를 처음 쓰는 시나리오이고, 같은 라우터의 F72-P(거부)와 F72-H(끊김)와 겉 증상이 겹치면서 "느림이 먼저, 실패는 일부"라 관제 AI 가 NMS 버림 카운터, 송신량 모양, 서버별 핑 지연을 읽어야 맞힌다.

## 4. 인과 사슬 (코드와 인프라 위치)

1. 계기(라우터): 운영자 sysop 이 운영자 단말 주소 192.168.127.5 에서 rt-core01(관리 192.168.127.2)에 ssh 로그인(키, pty)해 `sudo tc qdisc add dev ens20 root handle 1: tbf rate 1100kbit burst 32kb latency 100ms` 를 친다(2026-12-24 값, 그 전 1000kbit 과 400ms, 처음 400kbit. `scripts/scenarios/profiles/router_qdisc_executor.py:51-68` CONTRACTS["F82-R"], `:208-210` op_apply_script). 평시 하위 NIC 의 root qdisc 는 기본값(noqueue, 설계 결정 9)이다.
2. 큐: tbf 는 ens20 송신을 400 kbit/s(초당 50 KB)로 내보내고, 그보다 많이 들어오면 큐에 담는다. 큐 크기는 rate x latency + burst 다. 커널 값으로 rate 50,000 B/s, burst 32,768 B 라 상한 약 52,768 B 이고, 가득 찬 큐의 대기는 약 1.06초다(latency 400ms 만이 아니라 burst 분량이 더해진다). 그래서 글에서는 "최대 약 1초"로 적는다. 들어오는 양이 계속 많으면 큐가 차고 넘친 패킷을 버린다. 라우터 snmpd 의 ifOutDiscards 도우미(`civil-petition/deploy/router/ifdiscards.py:62` qdisc_shares, 대상 NIC 는 `civil-petition/deploy/render.py:492` 의 하위 NIC)가 이 버림을 ens20 의 송신 버림 카운터에 더한다(설계 결정 4).
3. 무엇이 ens20 을 지나나: 라우터가 WAS 망(192.168.125.0/24)으로 보내는 것 전부. 웹의 프록시 요청(web01 → was01, was02 :8080), DB 응답(db01:5432 → WAS), WAS 로 가는 ACK, 관제 쪽 응답과 핑(10.250.0.1 → WAS). 바쁜 시간 60초 평균 약 424 kbit/s, 밤 약 100 kbit/s(§7 단계 4).
4. 앱 쪽: 풀 `civil-petition/deploy/templates/was/petition-context.xml:9-15`(minIdle 5, maxActive 40, maxWait 3초, connectTimeout, loginTimeout 3초, socketTimeout 없음). 요청 하나는 ens20 을 몇 번 지난다(요청 도착, 질의 응답마다). 늦게 닿는 만큼 요청이 풀 연결을 오래 쥐고, 두 풀이 차면 빌리기가 3초 뒤 실패한다: 읽기 경로는 `ApiExceptionHandler.java:23-26`(DataAccessException → ERROR 'database access failed: ... Unable to fetch a connection in 3 seconds ...' 와 503), 신청과 처리는 트랜잭션 시작 실패라 Spring Boot 오류 페이지로 500. 3초 넘은 요청마다 `SlowRequestFilter.java:17-30` 이 'slow request method= uri= status= took_ms=' WARN 을 남긴다(풀 3초 실패도 took_ms 3000 넘어 WARN).
5. 웹: `civil-petition/deploy/templates/web/petition-site.conf:16`(ProxyPass timeout 30), 균형기 멤버 `civil-petition/deploy/render.py:463-464`(connectiontimeout 3, retry 30). 웹 → WAS 새 연결의 SYN 도 ens20 큐를 지나 버려질 수 있어, 드물게 연결 3초 실패(AH00957, AH01114)와 503 이 난다(모의 18만 요청 가운데 2번, §9-3).
6. 부하기: `civil-petition/loadgen/script.js:72` TIMEOUT 10초, 가상 사용자 최대 150(constant-arrival-rate). 10초 넘은 요청은 응답 없음(0)으로 끝난다.
7. 영향받지 않는 것: db01, web01 으로 가는 길(ens21, ens19)과 그쪽 핑. 라우터 자기 CPU. 관리 NIC(ens22)라 운영자, 러너 ssh 와 cleanup 은 막히지 않는다.

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): 라우터 rt-core01 의 NMS 대상 번호 `65b4ab9c-d1b4-42f6-be5c-7efb5c34cb3c`(target_kind `node`). 결함은 라우터 ens20 의 큐 설정값이고 고쳐야 재발이 막히는 곳이다.
- 계기(`trigger_target_id`): 비움(같은 곳의 설정 변경).
- 원칙 6: 앱의 요청, DB 응답, 웹의 프록시는 늘 하던 그대로 정당하다. 잘못된 것은 그 길을 너무 좁게 묶은 설정값이다. 원본도 "트래픽 양을 묶는 설정 변경"을 원인으로 적었다(같은 층위).
- 채점: 입도 `node`, accept `rt-core01 ens20` 과 그 인터페이스 대상 번호 `8dd90421-b8fa-435d-b3fd-5fd5be103296`, `rt-core01` 과 라우터 대상 번호. 결함이 그 포트의 송신 큐 설정이라 포트와 장비 둘 다 정답이다(F72-H 가 원인 인터페이스 ens21 을 accept 에 둔 것과 같은 꼴, 1회차 평가 차단 1). partial: was01, was02(증상과 핑 지연이 보이는 서버), db01(풀 고갈을 DB 탓으로 읽은 답), web01(5xx 를 낸 앞단).
- 원칙 5: 정답은 "rt-core01 의 큐 규칙(속도 제한)이 WAS 쪽 포트를 바쁜 시간 트래픽 아래로 묶어 패킷이 버려지고 늦어졌다" 이고 관제 데이터(운영자 tc 명령 줄, ens20 버림과 평평한 송신량, WAS 쪽만 핑 지연, 앱 느린 요청과 풀 고갈 줄)로 낼 수 있다. 값을 왜 그렇게 넣었는지(단위 실수)와 큐 통계는 119 에 없어 `beyond_data` 로 옮겼다.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 기대(합격 조건 아님) |
|---|---|---|
| 감지(lucida-next) | 이 도메인에서 이벤트가 되는 것은 지표 이상(stream-anomaly)뿐(공통 지시의 119 사실). 후보: 라우터 롤업 `nms.interfaces.if_out_discards`(평시 7일 0, 밴드가 있다), 인터페이스 ens20 `if_out_discards`, 송신량 모양, `sms.server.rtt`(was01, was02) | 이벤트, 클러스터, 인시던트는 기대로만. 로그 감시 WARN, ERROR 줄과 syslog 는 이벤트가 되지 않는다(§11) |
| 피해 판정(러너) | 상주 부하 모든 요청의 30초 창 p95 ≥ 3000ms, 3틱(새 관측 `loadgen.http_p95_ms`) | 평시 p95 약 8~10ms. 모의 장애 중 창별 2.9~10초 |
| RCA(합격 기준) | §7 의 SRE 길 | 각 단계 평시 데이터가 119 에 있음을 조회로 확인 |

첫 녹화 판정(2026-12-31, tb-master, 웹 서버 작업자 400 뒤, 판정 3은 같은 날 정정): abort 없음, 부하기 journal 의 POST EOF 가 몰리지 않음(드문 몇에서 수십 건은 event MPM 자식 단위 꼴이라 고침 실패가 아니다), 웹 서버 작업자 상한에 닿지 않음(119 `process_snapshot` 의 web01 apache2 분별 프로세스 수가 녹화 동안 모든 표본에서 17 미만). 근거와 AH00484, k6 vus max 를 쓰는 조건은 §9-000. 같은 판정을 controller success `_note` 와 abort `_note`(`scripts/scenarios/registry/controllers.json`, 같은 글이 매니페스트 `scripts/scenarios/manifests/f82-r-petition-router-was-rate-limit-queue-overflow.yaml` 에 생성된다)에도 두었다. 녹화 대기 큐 note 는 tb-master 결정(2026-12-31)으로 옛 글('web01 error.log 에 AH00484 없음')을 그대로 두고 끝에 정정 표시만 붙였다.

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

알람과 AI 설정과 상관없이 119 에 쌓인 데이터만으로 간다. 이 표의 평시 값과 장애 때 모양(약 400k, 약 1초 같은 값)은 2026-11-27 옛 평시와 제한 400 의 기록이고, 지금 강도의 예상 값은 §8 표와 §9-00 이 정본이다. 장애 때 모양은 모두 "시험 실행에서 확인"(흔적 표의 router.qdisc 큐 계열 줄 r14 는 ens19 512kbit 가 넘치지 않아 버림, 지연이 안 남은 실측뿐). 평시 값은 2026-11-27 KST 조회(11-25 ~ 11-26 은 T4 시험 구간이라 평시에서 뺀다).

| 단계 | 질문 | 어느 표, 칸, 대상 번호 | 평시 값(119 실조회) | 장애 때 모양 |
|---|---|---|---|---|
| 1 | 사용자가 느리거나 실패하나 | CH `lucida.lucida_logs_local`(`event_source='log_monitor'`): was01 앱 로그 `5aad9fbb-ec04-44b0-ba02-f81ced10af73`, was02 앱 로그 `e466fa3e-c26a-41a6-9c04-90e840b6df21`(WARN, ERROR 패턴), web01 접근 로그 `d510390b-d2d3-4da4-9f1b-64af8cd16bdd`(`" 5[0-9][0-9] `), Tomcat 접근 로그 `69ebf84f-81c2-42f0-b45d-a49f93804e1f`, `63de5bcc-f7cf-478b-ba1e-d9f044a70730` | 11-21 ~ 11-24, 11-27: WAS 앱 로그 WARN 은 was02 야간 배치 느린 요청 하루 2줄뿐, ERROR 0줄. 접근 로그 5xx 0줄(11-23 웹 오류 로그 6줄은 미끼 재배포). 11-25 ~ 26 의 많은 줄은 T4 시험 | 시험 실행에서 확인. 기대(모의 비율): 두 WAS 에서 'slow request ... took_ms=' WARN 이 요청의 약 55~90%(초당 15~25줄), 'database access failed ... Unable to fetch a connection in 3 seconds' ERROR(요청의 약 1~6%), 접근 로그 503, 500 |
| 2 | 어디가 느린가: 서버인가 길인가 | VM `sms.cpu.utilization`(db01 `60579e7c-ac4f-41a0-a479-3cf25654fa28`, was01 `1d8696cc-896e-4c6f-90a0-c1aac1cfd4ef`, was02 `874c55e3-9b0a-4c5d-b1ac-9470b6012a4a`), `sms.server.rtt`(was01 `bda0dfa8-d90c-455f-b4ae-d20fcb0ae7bd`, was02 `ebdf15e2-477d-4c8f-9afc-f4c4b1baf69b`, web01 `c5f7161d-74ea-431d-90a7-09a9d534098f`, db01 `73343434-0302-468f-b738-643aec7ab84b`) | CPU 7일 중앙: db01 0.71%, was01 1.15%, was02 1.15%. RTT 7일 중앙: was01 4.62ms(p95 9.92), was02 4.59ms(p95 9.88), 24시간: web01 4.55ms, db01 5.0ms(옛 평시). **새 평시**(12-09 14:40~16:30 KST, 77bb1be 뒤): CPU 5분 평균 중앙 db01 27.7%, was01 4.25%, was02 4.15%, web01 3.5%. RTT 중앙 was01 4.64ms(p95 11.4), was02 4.70ms(p95 10.9), web01 4.62ms, db01 5.03ms | 시험 실행에서 확인. 기대: CPU 셋 모두 평시 근처. was01, was02 RTT 만 약 1초(모의 평균 0.77~1.0초), web01, db01 RTT 평시. ICMP 상태는 1 유지가 기대(모의 핑 손실 수 %). 지연이 WAS 망으로 들어가는 길에 있다 |
| 3 | 라우터에서 무슨 일이 있나 | VM `nms.interface.if_out_discards`, `if_out_octets`, `if_oper_status`(rt-core01 ens20 `8dd90421-b8fa-435d-b3fd-5fd5be103296`, 비교 ens19 `917e4af7-5879-4bb5-97a0-1b935894d75b`, ens21 `79a3ac72-fde1-400a-89ca-bcbf414a4b92`), 롤업 `nms.interfaces.if_out_discards`(라우터 `65b4ab9c-d1b4-42f6-be5c-7efb5c34cb3c`), `nms.cpus.avg_usage`, CH `snmp_traps_local` | ens19, ens20, ens21 if_out_discards 와 라우터 롤업 7일 내내 0. ens20 if_out_octets 48시간 중앙 약 264k, p95 약 427k, KST 시간대 중앙 15시 401k, 16~18시 약 424k(72시간). if_oper_status 24시간 1. 라우터 CPU 7일 중앙 1%(옛 평시). **새 평시**: 버림 0, ens20 송신 60초 값 중앙 k6 14시 반복(합계 85 rps) 1,016k, 15시 반복(89 rps) 1,056k, 16시 1,053k(12-08 같은 시각 약 364k), ens20 송신 유니캐스트 중앙 367(옛 138), 라우터 CPU 1% | 시험 실행에서 확인. 기대: ens20 if_out_discards 0 → 초당 약 10~15(모의 송신 패킷의 약 8%), if_out_octets 가 부하를 따르지 않고 약 400k 근처에 평평하게 붙음, if_oper_status 1 그대로, trap 없음, ens19, ens21 버림 0, 라우터 CPU 평시 |
| 4 | 누가 무엇을 바꿨나 | CH `lucida.syslog_local`(source_ip 192.168.123.254, hostname rt-core01), app_name sshd, sudo | 라우터 sudo 명령(11-21 ~ 11-24, 11-27): 평시 운영자 세션의 `nft list ruleset`, `tail -n 20` 하루 4~8번씩. tc 명령 0. (11-25 nft -f 와 nft delete 는 T4 시험, 11-26 설치 작업 줄은 배포) | 시험 실행에서 확인. 기대: 느려지기 시작하기 직전 'Accepted publickey for sysop from 192.168.127.5', 'COMMAND=/usr/sbin/tc qdisc add dev ens20 root handle 1: tbf rate 400kbit burst 32kb latency 400ms', cleanup 의 'COMMAND=/usr/sbin/tc qdisc del dev ens20 root' |
| 5 | DB 와 WAS 는 멀쩡한가 | CH `lucida.process_snapshot`(192.168.126.11 postgres, 192.168.125.11/12 java), PostgreSQL 로그 감시 `17a5d386-4f83-42c2-9e05-e7eecbafeb74`, CH `host_connections`(5432) | postgres 16개, java 각 1개 pid 그대로(1시간 60표본, F72-H 시트 조회), PostgreSQL 로그 감시 줄 11-27 0 | 시험 실행에서 확인. 기대: pid 그대로, PostgreSQL 로그 줄 없음. db01 쪽 WAS 출발 5432 연결이 WAS 마다 5 → 최대 40 으로 늚(풀이 참, 연결 표본) |

조회 근거(모두 분할 칸과 시각 범위를 건 읽기 전용, 104 의 readonly=2 사본과 VictoriaMetrics LB):

```
-- 단계 1: 날짜별 피해 줄 수
SELECT toDate(timestamp,'Asia/Seoul') d, host_name, target_id, severity_text, count() FROM lucida.lucida_logs_local
WHERE timestamp_date >= today()-7 AND timestamp > now() - INTERVAL 7 DAY AND event_source='log_monitor'
  AND target_id IN ('d510390b-...','66b554a1-...','5aad9fbb-...','e466fa3e-...','69ebf84f-...','63de5bcc-...') GROUP BY 1,2,3,4
-- 단계 2: VictoriaMetrics query_range sms.server.rtt{host_name=~"192.168.125.1[12]"} 168h step 300, sms.cpu.utilization{host_name=~"..."}
-- 단계 3: max_over_time(nms.interface.if_out_discards{target_id="8dd90421-..."}[1h]) 168h step 3600 (ens19, ens21 같음),
--         nms.interfaces.if_out_discards{target_id="65b4ab9c-..."}, nms.interface.if_out_octets{target_id="8dd90421-..."} 72h step 60
--         (KST 시간대별 중앙), nms.cpus.avg_usage{target_id="65b4ab9c-..."}
-- 단계 4: 라우터 sudo 명령 꼴
SELECT toDate(received_at,'Asia/Seoul'), extract(message, 'COMMAND=(\S+ ?\S* ?\S*)'), count() FROM lucida.syslog_local
WHERE toYYYYMM(received_at) >= 202611 AND received_at > now() - INTERVAL 7 DAY AND source_ip='192.168.123.254' AND app_name='sudo'
  AND message LIKE '%COMMAND=%' GROUP BY 1,2
```

표본 데이터 여부: 1, 4 단계는 전수 원천(로그 감시 줄, syslog), 2 단계는 1분 SMS 표본, 3 단계는 60초 NMS 폴링, 5 단계는 60초 프로세스 표본과 30초 연결 표본의 전체 목록이다. 트레이스, APM 은 이 도메인에 없다.

## 8. 관측 근거 요약과 감별

- must_support(정답지 6개, 2026-12-24 값): 라우터 운영자 로그인과 `sudo tc qdisc add ... tbf rate 1100kbit burst 32kb latency 100ms`, ens20 송신 버림(평시 0 에서 오름), ens20 송신량이 제한 근처에 평평하게 붙고 포트는 up(trap 없음), WAS 두 대만 핑 지연, 두 WAS 느린 요청 WARN(섞일 수 있는 DB 기다림 ERROR), db01 쪽 WAS 연결 증가와 섞일 수 있는 접근 로그 5xx.
- must_rule_out(정답지 6개): 링크 장애(F72-H 꼴: 포트 up, 송신이 0 이 아님, 핑 응답), 접근 규칙 거부(F72-P 꼴: 명령이 tc, 차단 줄과 'Connection refused' 없음, 대부분 느리게 성공), DB 과부하나 느린 질의(db01 CPU, 핑 평시), WAS 자체 문제(CPU, java pid, 두 대 동시, 두 대 핑만), 웹 서버 문제, 라우터 자원 고갈(CPU 평시, 버림이 ens20 에만).
- 같은 라우터 세 카드 가르기:

| 근거 | F72-P(접근 규칙) | F72-H(링크 끊김) | F82-R(큐 넘침) |
|---|---|---|---|
| 운영자 줄 | `sudo nft -f /home/sysop/db-acl.nft` | 설정 변경 명령 없음 | `sudo tc qdisc add dev ens20 ... tbf rate 1100kbit ... latency 100ms` |
| 포트 상태 | ens21 up | ens21 down, linkDown trap | ens20 up, trap 없음 |
| 버림 카운터(ifOutDiscards) | 0(거부는 nftables, 큐가 아님) | 0 | ens20 평시 0 에서 오름(고친 모의 송신의 약 9~12%) |
| 송신량 | ens21 거의 0 | ens21 멈춤 | ens20 약 1100k 에 평평 |
| 핑 | db01 정상 | db01 0(사라짐) | was01, was02 만 크게 늦음(고친 모의 약 0.3초, 일부 빠짐) |
| 앱 오류 꼴 | 즉시 'Connection refused', 거의 전부 5xx | 3초 뒤 연결 시간 초과, 거의 전부 5xx | 다수가 3초 넘게 성공(WARN), 일부 DB 기다림 5xx 나 10초 응답 없음이 섞일 수 있음 |
| 라우터 kernel 줄 | '[DB ACL] ... DPT=5432' | 'Lost carrier' | 없음(tbf 는 줄을 남기지 않는다) |

- contrast_with: F72-P, F72-H(위 표), F44-R, F44-P, F72-R(운영자 방화벽 K+G).
- 러너 배제 조건: 상주 부하가 끊김(achieved_rps < 2.0).
- 미끼와의 관계와 지름길 위험: U7 미끼(운영자 경로의 WAR 재배포, 웹 설정 재적용)는 WAS 와 웹에서만 나고 라우터의 평시 운영자 세션은 조회뿐이다. 그래서 라우터 운영자 변경 줄은 F72-P 와 F82-R 에만 있고, 둘 다 정답이 rt-core01 이다. 장애 근처 라우터 운영자 변경을 정답으로 찍는 규칙이 이 도메인에서 정밀 100% 가 될 수 있다(F72-H 는 변경이 없어 그 규칙에서 빗나간다). 라우터에 무해한 설정 변경 미끼(예: 평시에도 같은 꼴의 `tc qdisc` 나 `nft -f` 를 넣었다 빼는 일)를 둘지는 사람이 정할 것(§13).

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-000. 2026-12-31 재설계: 웹 서버 작업자 상한 150 → 400, 시작 창 16:00~18:20

이 절이 중단 위험의 정본이다. 강도와 성공 조건은 §9-00 그대로다. 사용자 결정(2026-12-31, tb-master 전달), 조사와 셈의 전문은 `~/dev/testbed-ops/create-runs/handoff/f82r-redesign.md`, 원인 자료는 `~/dev/testbed-ops/operator/f82r-abort-cause-20261230.md`.

- 무엇이 일어났나: 12-24(`F82-R-run-5c0bc5bf`)와 12-30(`F82-R-run-6d48c3f9`, 주입 앞 ens20 약 107%) 중단의 entry_status 0 은 10초 시간 초과보다 신청 POST 의 EOF 가 대부분이었다(12-24 는 POST EOF 188, 시간 초과 13)(12-30 신청 14건 모두 EOF, 첫 EOF 주입 6초 뒤, 시간 초과는 GET 에만).
- 까닭: 부하기 반복에는 쉬는 시간이 없어(`civil-petition/loadgen/script.js`, 여정 하나가 요청 하나, 담당자 처리만 둘) 바쁜 가상 사용자 수가 곧 웹 서버의 동시 요청 수다(2026-12-31 정정: 이 등식은 시간 초과가 없을 때만 맞다. k6 는 10초에 요청을 버리지만(`civil-petition/loadgen/script.js:72` TIMEOUT 10s) Apache 는 WAS 를 30초까지 기다리므로(`civil-petition/deploy/templates/web/petition-site.conf:16` ProxyPass timeout=30) 버려진 요청이 작업자를 계속 쥐고, 그만큼 웹 서버 동시 요청이 바쁜 가상 사용자 수보다 많아질 수 있다). 가상 사용자 상한은 시나리오 둘이 각 150(`deploy/templates/loadgen/loadgen.service` MAX_VUS, `script.js:29-49`), 합 300 이고, web01 Apache 는 Ubuntu 기본 mpm_event `MaxRequestWorkers 150` 이었다(2026-12-31 실측). 12-30 은 주입 19초 뒤 browse 하나만으로 가상 사용자 150 에 닿았다(k6 'Insufficient VUs'). 작업자가 다 차면 mpm_event 는 쉬던 keep-alive 연결을 닫고, k6(Go HTTP)는 멱등이 아닌 POST 를 새 연결로 다시 보내지 않아 상태 0 이 된다.
- 강도나 시각으로는 못 고친다: 링크가 수요보다 좁으면(비 > 1) 동시 요청은 가상 사용자 상한에서야 멈춘다. 바쁜 시간 평형 평균 시간은 L = 2.5 x s x r / (1 - (1 - s) x r) 초(r 수요 / 제한, s ens20 바이트 중 browse 몫 0.5 ~ 0.8, r 1.02 ~ 1.12 에서 약 2.6 ~ 3.2초), 동시 요청 150 + 30 x L 약 228 ~ 245 로 작업자 150 을 넘는다. 한가한 시각도 비 > 1 이면 몇 분 안에 넘고, 요청률이 아주 낮으면 10초 시간 초과가 먼저 온다. 비 < 1 이면 p95 3초가 서지 않는다.
- 고친 것(사용자 결정): web01, websvr01 의 `MaxRequestWorkers 400`(httpd event 기본값 ServerLimit 16 x ThreadsPerChild 25, `civil-petition/deploy/templates/web/mpm_event.conf`, 짝 체크섬 갱신, T 와 S 같은 값). 평형 동시 요청 약 228 ~ 245, 위 끝 300 이 서버 전체 작업자 400 아래이고 WAS 스레드(두 대 각 200) 아래다(이 셈에는 시간 초과로 버려진 요청이 작업자를 더 쥐는 몫이 없다, 첫 녹화 실측은 아래 첫 녹화 결과). 다만 event MPM 은 keep-alive 연결을 자식 프로세스(작업자 25) 단위로 다뤄, 연결이 붙은 자식 하나가 차면 그 위 POST 가 드물게 EOF 가 될 수 있다(평가 review-f82rd-a 대략 모의 `mpm_sim2.py`: 작업자 150 에서 신청 EOF 53 ~ 71%, 400 에서 0.7 ~ 1.8%, 추정). 그래서 남는 0 의 길은 그 자식 단위 EOF 와 패킷이 거듭 버려져 10초를 넘긴 신청(§9-00 모의 10분에 신청 0 ~ 3 / 약 1,450, 틱 0 비율 0.07 ~ 0.18%) 둘이고, 둘 다 드물어 마지막 신청이 두 틱 잇따라 0 일 확률은 작다(평가 추정 한 실행 약 1% 수준). 평형은 시간이 가도 커지지 않아 min_hold 10분을 버틴다.
- 시작 창: controller `start_not_before_kst` 16:00, `start_not_after_kst` 18:20(러너 `live_queue.py` 101-151, 1876-1879, 2172, 2263, 2660-2664 와 실행기 `executor_common.py` 482-551 이 이미 읽는다, 러너 고침 없음). 탐침에 거절되면 다음 예상 주입이 창 안일 때만 한 번 더 돌고, 창을 넘으면 큐가 멈춘다(하루 최대 두 번, 19시 넘어 헛도는 시도 없음). 18:20 은 주입, settle, min_hold 10분이 17시 값 k6 반복(T 부하기 12-30 실측 매시 약 xx:42:5x 시작)이 18시 값으로 바뀌기 전에 들고, 탐침 통과율이 18:30 에 0.41 ~ 0.48 로 떨어지는 것(§9-00)을 피하는 값이다.
- 그대로 둔 것: 범인 rt-core01 ens20 의 운영자 속도 제한, 인과 방향, 강도(1100 kbit/s, burst 32kb, latency 100ms, 창 102~112%), 필수 중단(entry_status 0 이 2틱), 성공 조건, must_rule_out, recovery, 묶음, 정답 위치, accept, 정답지 해시 대상 여섯 칸. 정답지는 story_ko design_notes 한 줄만 더했다.
- 첫 녹화 판정: abort 없음, EOF 가 몰리지 않음(드문 POST EOF 몇에서 수십 건은 자식 단위 꼴이라 고침 실패가 아니다), 웹 서버 작업자 상한에 닿지 않음. 판정 3(2026-12-31 tb-master 결정): 119 `process_snapshot`(host_name 192.168.124.11, name apache2)에서 web01 apache2 의 분별 프로세스 수가 녹화 동안(검증 보고서 1절 구간, 평시 시작부터 장애 끝까지) 모든 표본에서 17 미만이어야 한다(graceful 로 끝나 가는 자식도 ServerLimit 자리를 차지하므로 함께 센다). 17 은 부모 1 + 자식 16(ServerLimit 16 x ThreadsPerChild 25 = 작업자 400)이다. 한계: 분 단위 표본이라 그 사이의 짧은 꼭짓점은 못 볼 수 있다. k6 vus max 는 참고로만 남기고 판정에 쓰지 않는다. 까닭: 가상 사용자 상한이 150 + 150 = 300 이라 늘 400 아래이고, k6 는 10초에 요청을 버리지만(`civil-petition/loadgen/script.js:72`) Apache 는 WAS 를 30초까지 기다려(`civil-petition/deploy/templates/web/petition-site.conf:16`) 버려진 요청이 작업자를 계속 쥐기 때문이다. AH00484 는 지금 web01 Apache 부모 프로세스가 뜬 뒤 녹화 시작 앞까지 이 경고가 한 번도 없었을 때만 증거가 된다(httpd 2.4.58 event MPM 은 부모 하나당 한 번만 찍는다, `server/mpm/event/event.c` 2973~2979 행 `retained->maxclients_reported`). 확인처는 셋이다: 부모가 뜬 시각과 pid 는 119 `process_snapshot`(apache2, ppid 1), 앞선 경고는 119 web01 오류 로그 감시 `66b554a1` 과 web01 error.log(돌린 판 포함). 작업자 상한 근접 경고 AH10159 도 같은 방식(같은 파일 2982~2988 행 `retained->near_maxclients_reported`)이라 부모 하나당 한 번만 찍히므로, 근거로 쓸 때 같은 조건이 붙는다. 확인 항목(§9-5 에 더함): 녹화 뒤 부하기 journal 의 POST EOF 수와 몰림 여부, 'Insufficient VUs' 시각, `/var/lib/k6/k6-civil-petition-windows.jsonl` 의 `http_no_response`, `http_timeout`, 러너 ticks 의 entry_status 0 틱 수와 연속 최대, web01 apache2 분별 프로세스 수(판정 3), 위 조건을 만족할 때만 error.log 의 AH00484 유무, 참고로 그 녹화 시간의 k6 vus max, 119 `sms.netstat.*` web01 연결 수.
- AH00484 정정(2026-12-31, tb-master 알림): 이 절의 첫 판은 "작업자 상한을 바꾸며 apache2 를 다시 띄워 '한 번만 찍는' 표시가 풀렸으므로 이번에는 없다는 것이 증거가 된다" 고 적었으나 틀렸다. 12-31 적용은 graceful restart 뿐이었고 graceful restart 는 부모 프로세스를 바꾸지 않는다(web01 부모 pid 612475 는 12-27 부터 그대로). httpd 2.4.58 은 AH00484 를 부모 프로세스 하나당 한 번만 찍으므로 그 표시가 남아 있고, web01 에는 12-27 16:25 KST(07:25Z)에 이미 한 번 찍혔다. 그래서 부모 pid 612475 가 그대로인 동안의 녹화(첫 녹화 `F82-R-run-f7fd15c2` 포함)에서 이 경고가 없다는 것은 아무것도 말해 주지 않는다.
- 첫 녹화 결과(`F82-R-run-f7fd15c2`, 2026-12-31, 검증 보고서 `~/dev/testbed-ops/verifications/2026-12-31-1816-F82-R-run-f7fd15c2.md`): 러너 결과 succeeded, `[END] status=clean`, 연속 표시 abort 0, success 20. 덤프 `case-f82-r-v4-f7fd15c2` completed, 검증 판정 녹화 가능. 1 abort 없음: entry_status 0 틱은 3번(17:15:28, 17:17:15, 17:18:00 KST) 모두 하나씩 따로였고 연속 최대 1 이라 필수 중단 2틱에 닿지 않았다(검증 보고서 2절). 2 POST EOF 가 몰리지 않음: 10분에 81건이 고르게 흩어졌고 그중 신청 EOF 37건은 신청의 약 2.6%다(분모는 §9-00 의 10분 신청 수 약 1,450, 추정, 검증 보고서). 3 작업자 상한: 주입 동안(표본 17:08:47 ~ 17:17:48 KST, 10개) 119 `process_snapshot` web01 apache2 프로세스 14~15, 스레드 328~357 로 17 미만 통과, 여유 자식 둘. 자식 13~14 는 끝나 가는 자식(스레드 3~5)을 함께 센 수다: 17:12:47 ~ 17:14:48 과 17:16:48 ~ 17:17:48 KST 표본에 그런 자식이 하나 끼어 있고, 일하는 자식(스레드 27)은 12~13 이다. 녹화 구간 전체(15:08:05 ~ 17:48:18 KST, 표본 160개)의 최대도 15(17:12:47 ~ 17:14:48 KST)다. 측정은 평가 review-f82rs-a 조회를 review-f82rs-b 와 이 정정이 119 에서 다시 잰 값이고, 기준은 tb-master 결정이다. 참고 값: 그 한 시간 k6 vus max 274(처음에는 이 값과 400 의 비교로 판정했으나 위 까닭으로 판정에서 뺐다). 부모 pid 612475 그대로라 AH00484 는 증거가 되지 못했다.

### 9-00. 2026-12-24 강도 고침(안 1): rate 1000 → 1100 kbit/s, latency 400 → 100ms

이 절이 강도와 판정의 정본이다. §9-0 은 2026-12-09 ~ 24 의 기록이다. tb-master 가 12-09 규칙(범인과 인과 방향이 그대로인 고침) 안에서 승인했다. 조사 전문은 `~/dev/testbed-ops/create-runs/handoff/f82r-intensity.md`, 이 고침의 보고는 `~/dev/testbed-ops/create-runs/handoff/f82r-fix.md`.

- 2026-12-28 사용자 결정(tb-master 전달): preflight 탐침 6초 → 60초(`router_qdisc_executor.py` PROBE_SECONDS). 제한 1100 kbit/s, latency 100ms, burst 32kb, 창 102~112% 는 그대로. 근거(tb-master 실측): 119 ens20 if_out_octets 60초 값이 12-22~27 16:00~18:30 KST 중앙 1,148~1,164 kbit/s(오르는 중), 1100 기준 창 안 비율 86~94%. 12-25 17:06 탐침은 1,102 kbit/s(제한의 100%, 창 아래)로 거절했지만 그때 SNMP 60초 값은 1,110~1,224 로 대부분 창 안이었다. 거절 원인은 6초 tx_bytes 차이 한 번의 잡음이다. 창을 60초 값으로 정했으니 탐침도 같은 잣대로 맞춘다. 범인, 인과 방향, 정답 위치는 그대로. 탐침은 preflight 와 run(arm 앞 check) 두 번 돌고, run 의 applied_at 은 탐침 앞에 찍혀 실제 tc 가 들어가는 시각보다 약 60초 이르다(전 약 6초)(낡음: 2026-12-29 부터 arm 은 재지 않는다, 아래 12-29 줄). 정답지 injection_summary(영문, 해시 대상)와 _ko, story_ko 의 '6초' 를 '60초' 로 고쳤다(장부 §6). 보고 `~/dev/testbed-ops/create-runs/handoff/f82r-probe.md`.
- (낡음, 2026-12-29 줄이 대신한다) 2026-12-28 t0: 녹화 t0(applied_at)는 run 호출 앞에 찍히고 실제 tc 는 run 안 탐침 뒤에 들어가므로, t0 뒤 약 60초는 탐침 시간이라 평시다(전 약 6초). applied_at 을 옮기는 실행기 변경은 하지 않는다(사용자, tb-master 결정). 검증의 주입 시작은 §9-5 대로 syslog 의 tc COMMAND 줄 시각으로 잡는다.
- 2026-12-28 §6-2 예외: `docs/spec-testbed-vm-3tier.md` §6-2 프로세스 표본 행의 '원격 호출 하나를 10초 안에' 를 F82-R 60초 탐침만 이번에 예외로 인정한다(사용자 결정 12-28 11:3x KST). 근거 셋: (a) rt-core01 은 nms/snmp(인터페이스, CPU, 메모리, 망)만 수집하고 프로세스 수집은 0 이다(평가 review-f82rp-a 확인: process_snapshot 7일 라우터 행 0건, sms.process 호스트에 라우터 없음). (b) sudo syslog 줄 수는 6초 때와 같다(탐침 길이는 stdin 의 set -- 줄로만 간다). (c) 선례: vmdb 탐침 15초(F92-R 등), 30초(F86-R PIN_PROBE_SECONDS). §6-2 문서는 고치지 않는다. 짧은 호출 두 번(읽기, 러너 쪽 대기, 다시 읽기) 꼴은 범위 밖이다. 라우터에 프로세스 수집을 붙이면 이 예외를 다시 본다.
- 2026-12-29 arm 탐침 제거(사용자 결정, tb-master 전달, 조사와 고침 보고 `~/dev/testbed-ops/create-runs/handoff/f82r-lease.md`): run(arm) 은 ens20 송신량을 다시 재지 않는다. 탐침은 preflight 에서만 60초 한 번 돈다. arm 의 check 는 tc, ens20, sch_tbf, root 상태, 운영자 홈 확인을 그대로 한다(`router_qdisc_executor.py` 191행 맨 앞 `act == arm` 이면 탐침 앞에서 돌아감, 줄 수 그대로, code_anchor 불변). 까닭: profile-control 은 preflight 동안 러너 코디네이터 잠금을 풀지만 run 동안은 쥔다(`profile-control.py` 299-319). run 이 60초 넘게 걸리면 heartbeat 가 lease(30초)를 늘리지 못하고, 잠금이 풀린 뒤 쓰는 만료 시각도 기다리기 전 시각 기준이라 이미 지나 있다. 2026-12-28 19:00 KST 실행 `F82-R-run-48c2c1cf` 는 preflight 60초 탐침을 통과한 뒤 arm 의 두 번째 60초 탐침이 1,103 kbit/s(100%)로 거절했고, 0.37초 뒤 cleanup 이 `runner lease is expired` 로 거절되어 DIRTY 가 됐다(주입은 없었고 수동 cleanup 으로 풀림). 같은 규칙(run 은 짧게, 기다림과 측정은 preflight)을 `k8s_resource_executor.py`, `k8s_env_executor.py`, `db_ddl_executor.py` 가 이미 따른다. 판정 잣대도 사용자 결정대로 '60초 값 하나가 창 안' 으로 돌아간다(두 번 재면 잇단 60초 값 둘이 모두 창 안이어야 했다). 정답지(injection_summary 의 'Preflight ... 60 seconds', 'Run arms the guard first')와 manifest 문장은 이 동작 그대로라 바꾸지 않는다. §6-2 예외는 12-28 사용자 결정('이번만 예외')을 그대로 쓴다(preflight 의 원격 호출 하나는 여전히 약 60초).
- 2026-12-29 t0 간격(12-28 t0 줄을 대신한다): t0(applied_at, `profile-control.py` 313 의 effect_started)는 preflight 뒤, run 앞에 찍힌다. 사이에 있는 호출: preflight 탐침 끝 → 노드 check 끝(`router_qdisc_executor.py` 191-198) → 실행기 반환(`profile-control.py` 300) → 잠금 다시 잡기, plan 재컴파일, 실행기 해시, lease 확인(305-311) → t0(313) → 실행기 run(316): need_master, node_call arm(탐침 없는 check, 가드 걸기, 운영자 명령 출력, `vm_executor_common.py` 624-628, 864) → op_session 운영자 ssh 로그인과 `sudo tc qdisc add`(865) → LANDED(870, 884). 실측 대조(러너 runs 폴더): 6초 탐침 시절 성공 실행 `F82-R-run-5c0bc5bf`(12-24) 는 apply 요청 10:15:37.185Z, t0 10:15:43.689Z, apply 끝 10:15:51.069Z 라 preflight 의 탐침 밖 몫이 0.50초 이하, run 의 탐침 밖 몫(arm, 운영자 세션, tc, LANDED)이 1.38초다. `F82-R-run-48c2c1cf` 는 apply 요청부터 실패까지 120.84초 = 탐침 60초 두 번 + 0.84초라, preflight 탐침 끝에서 arm 탐침 시작까지가 0.84초 이하다. 그래서 지금은 preflight 탐침 끝에서 t0 까지 약 0.5초 이하, t0 에서 tc 까지 약 1.4초 이하, 합쳐 약 2초 이하다(6초 시절 t0→tc 는 약 7초). 검증의 주입 시작은 여전히 syslog 의 tc COMMAND 줄 시각으로 잡는다(§9-5).

- 무엇이 일어났나(12-24 19:15 KST 실행 `F82-R-run-5c0bc5bf`, 주입 직전 ens20 약 1,080~1,104 kbit/s, 제한 1000 의 108~110%): entry_status(마지막 신청 한 건의 상태, `loadgen_monitor.py` 122-125)가 9틱 중 3틱 0 이었고 2틱 연속에서 중단됐다. 큐 버림은 거의 없었고(60초 한 점 2/s) 피해는 큐 대기에서 났다: WAS 가 DB 새 연결을 맺을 때 DB 쪽 패킷(SYN-ACK, SCRAM 세 번, pgjdbc 초기 SET: WAS 판 확인 전)이 ens20 큐(가득 차면 약 0.66초)를 여러 번 지나 pgjdbc loginTimeout 3초를 넘겼다('Connection attempt timed out' 을 담은 줄이 119 로그 감시에 10:14~10:25Z was01 2,053줄, was02 1,504줄(스택 줄 포함), 'database access failed' ERROR 는 was01 1,004줄, was02 730줄). 503 이 쏟아지고 WAS 처리 시간이 늘어 web01 Apache 작업자 150 이 찼고(AH00484), 처리량 85 → 55 rps, p95 8.6~9.7초로 부하기 10초 상한 밑에 붙었다. §9-0 모의는 로그인을 연결 3초와 로그인 2왕복 3초로 따로 두어 이 사슬을 그리지 못했다.
- 평시도 올랐다: ens20 16~18시 60초 값 중앙 약 1,136~1,163 kbit/s(12-21 ~ 24 나흘, 12-14 뒤 하루 약 0.5%). 제한 1000 이면 비 1.14~1.16 으로 preflight 상한 112% 위라 17:05 시도가 거절됐다.
- 바꾼 것: `rate_kbit 1100`, `latency_ms 100`. `burst_kb 32`, `min_load_pct 102`, `max_load_pct 112`, 시작 창 KST 16:00~18:30, abort, success, must_rule_out, recovery 는 그대로. 운영자 명령은 `sudo tc qdisc add dev ens20 root handle 1: tbf rate 1100kbit burst 32kb latency 100ms`.
- 큐: 상한 = rate x latency + burst = 137,500 x 0.1 + 32,768 ≈ 46.5 KB, 가득 찬 큐 대기 약 0.34초(전 약 0.66초). DB 새 연결 로그인은 DB 쪽 패킷 4번(SYN-ACK, AuthenticationSASL, SASLContinue, SASLFinal 부터 ReadyForQuery 까지)이고 pgjdbc 42.x 가 assumeMinServerVersion 없이 `SET extra_float_digits`, `SET application_name` 두 왕복을 더해 6번이다(42.7.5 바이트코드 `ConnectionFactoryImpl.runInitialQueries` 에서 확인, WAS 의 Ubuntu `libpostgresql-jdbc-java` 판은 창 밖 확인). 6 x 0.34 ≈ 2.0초 < 3초라 패킷이 버려져 재전송될 때만 로그인이 3초를 넘는다.
- 정답지 이야기: "1 Gbps 를 단위 잘못 쳐 1000kbit" 는 1100 에 맞지 않아 beyond_data 의 예시를 "예전에 잰 바쁜 시간 송신량에 여유를 조금 얹어 상한을 정했는데 그 뒤 트래픽이 늘었음" 으로 바꿨다(의도는 데이터 밖이고 채점하지 않는다).

#### 고친 모의

경로 `/home/sjbang/tmp/claude-1008/s/308439890501/scratchpad/sim-F82-R-login/`(`emu.py`, `run2.sh`, `grid.sh`, `judge.py`, 결과 `out/*.judge`, 실행 기록 `grid.log`). §9-0 의 작업자 150 모의(`fix02/sim-F82-R-w150/`)를 옮겨 아래만 고쳤다.

- 로그인: `Pool.create` 가 TCP 연결과 로그인 전체(Startup, SASLInitialResponse, 클라이언트 PBKDF2 10ms, SASLResponse, `EMU_LOGIN_SETS` 만큼의 SET 왕복)를 `asyncio.wait_for(..., 3)` 하나 안에 끝내야 한다(pgjdbc `Driver.connect` 의 `ConnectThread.getResult(loginTimeout)`, connectTimeout 3 은 그 안의 소켓 연결만). 실패는 풀 빌리기 시간 초과와 따로 센다(`login_fail`).
- 주입 꼴: 제한 없이 60초 돌린 뒤(평시, 풀은 minIdle 5) tbf 를 넣고 10분(min_hold, 비 1.02, 1.06, 1.10 은 5분) 잰다. §9-0 은 처음부터 tbf 를 건 채 시작했다.
- 판정 흉내(`judge.py`): request_p95_ms 는 끝난 시각 기준 30초 창의 모든 요청 p95(시간 초과는 10초로 들어감), 15초 틱, success 는 3틱 연속 3000ms 이상. entry_status 는 틱 시각까지 끝난 마지막 신청 한 건의 상태, abort 는 0 이 2틱 연속. 틱 위상을 0.1초씩 150번 밀어 주입부터 hold 안에 abort 가 한 번이라도 나는 위상 수를 센다.
- 수요: 바이트 배율로 맞췄다(배율 0.78 에서 1,036 kbit/s, 0.90 에서 1,171 kbit/s 를 재 직선으로 풂). 표의 비는 주입 앞 60초의 실측 송신량 / 제한이다. 두 k6 시나리오 baseline 30, browse 60, 가상 사용자 상한 각 150, Apache 작업자 150, Tomcat 풀 40, maxWait 3초는 §9-0 그대로.

| 점 | 주입 앞 송신(kbit/s), 비 | 측정 | 30초 창 p95(주입 1분 뒤부터, 최소 ~ 최대) | 첫 success | 5xx | 응답 없음(10초) | 신청 응답 없음 / 신청 | 틱 0 비율 | 10분 abort(위상) | 로그인 실패 / 성공 | 큐 버림 | 웹 → WAS 핑 평균, 빠짐 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1100, 100ms, SET 없음(로그인 4번) | 1,124, 1.02 | 5분 | 4.14 ~ 4.44초 | 75초 | 4 | 177(0.7%) | 0 / 736 | 0 | 0 / 150 | 4 / 71 | 8.7% | 312ms, 3.0% |
| 1100, 100ms | 1,170, 1.06 | 5분 | 4.35 ~ 4.69초 | 60초 | 1 | 212(0.8%) | 0 / 693 | 0 | 0 / 150 | 1 / 70 | 9.4% | 315ms, 2.7% |
| 1100, 100ms | 1,205, 1.10 | 5분 | 4.68 ~ 4.88초 | 60초 | 3 | 188(0.8%) | 0 / 686 | 0 | 0 / 150 | 3 / 70 | 10.0% | 318ms, 2.5% |
| 1100, 100ms(preflight 상한) | 1,230, 1.12 | 10분 | 4.78 ~ 5.22초 | 60초 | 5 | 390(0.8%) | 1 / 1,448 | 0.07% | 0 / 150 | 4 / 70 | 10.3% | 318ms, 2.2% |
| 1100, 100ms(창 밖, 여유 확인) | 1,314, 1.20 | 10분 | 5.06 ~ 5.82초 | 45초 | 11 | 393(0.9%) | 3 / 1,428 | 0.18% | 0 / 150 | 4 / 70 | 11.6% | 318ms, 2.6% |
| 옛 1000, 400ms(실제 재현 확인) | 1,089, 1.09 | 5분 | 4.93 ~ 5.06초 | 60초 | 1,700 | 0 | 0 / 632(신청 5xx 51) | 0 | 0 / 150 | 1,716 / 58 | 0.64% | 587ms, 0% |

- 읽는 법(표의 TLS 없는 점): 새 강도에서는 DB 새 연결 로그인 실패가 10분에 4건 안팎이고(옛 강도 5분에 1,716건), 풀은 상한 40 까지 늘어 빌리기 실패가 거의 없다. 피해는 링크 처리 능력과 부하기 가상 사용자 상한이 정하는 평형 지연으로 나고(p95 4~5초), 큐가 짧아 버림이 송신의 약 9~12% 로 늘며, 같은 흐름에서 거듭 버려진 요청 약 1% 가 재전송 대기로 10초를 넘긴다.
- 판정 (a) success: 선다. 모든 점에서 첫 1분 안에 서고(45 ~ 75초), 주입 1분 뒤 모든 틱이 3000ms 위다(창 아래 끝 1.02 에서도 최소 4.14초). 평가자 재현(`/home/sjbang/tmp/claude-1008/s/308439890501/scratchpad/sim-rev-f82r-MKL1/`)도 같고, 모의는 실제 피해를 작게 그리는 쪽이라 실제에서 더 확실하다.
- 판정 (b) abort: 모의로 정할 수 없다. 모든 점에서 틱 위상 150개 중 abort 0 이지만, 같은 모의가 옛 강도(1000, 400ms, 비 1.09)에서도 abort 0 을 냈고 실제 실행은 이 조건으로 중단됐다(거짓 음성). 평가자가 요청 바이트를 옛 실행 실측만큼(1.41배) 올린 스트레스 점에서도 옛 강도와 새 강도가 거의 같았다(p95 약 7.0~7.3초 대 7.3~7.9초, 틱 0 비율 0.47% 대 1.1%, 둘 다 abort 0/150). 그래서 abort 위험은 첫 녹화가 직접 잰다. tb-master 가 이 위험을 알고 녹화를 정한다(2026-12-24 결정).
- 이 모의는 녹화 창 안에 104 에서 `heavy.sh`(CPU 2코어, nice 19)로 하나씩 돌았다. 104 부하 평균 약 40 이었고, 지연이 부풀었다면 나쁜 쪽이다.
- preflight 통과율(조사 `f82r-intensity.md` 안 1, 119 ens20 60초 값이 새 창 1,122 ~ 1,232 kbit/s 안에 든 비율, 12-21 ~ 24 나흘 30분별, 한 번 잰 값): 16:00 0.80~0.90, 16:30 0.83~1.00, 17:00 0.73~1.00, 17:30 0.76~0.93, 18:00 0.83~1.00, 18:30 0.41~0.48. 탐침이 preflight 와 arm 에서 두 번 돌아 실제는 대략 제곱(16:00 ~ 18:30 약 0.53~1.00)이다. 17:05 에 거절된 1,176 kbit/s 는 새 제한의 107% 로 창 안이다. 평시가 하루 약 0.5% 씩 오르면 16~18시 비(지금 약 1.04~1.06)가 상한 1.12 에 닿기까지 약 12일이다(그 뒤 다시 본다).
- 첫 실행 확인 항목(§9-5 와 함께 본다): WAS 의 pgjdbc 판(초기 SET 두 왕복 여부)과 db01 의 ssl 값, 'Connection attempt timed out' 줄 수(모의 10분에 TLS 없이 약 4, TLS 로그인이면 약 130~190), ens20 ifOutDiscards 가 송신의 약 10% 꼴로 오르는지, 부하기 창 기록의 시간 초과 수(모의 약 1%), WAS 핑 빠짐. abort 위험은 모의로 정하지 못했으므로 이 실행의 entry_status 틱 기록과 부하기 창 기록이 그 답이다.

#### 처리량 결손 조사(평가 1회차 차단 4 의 (가), 45분 한도)

옛 실행은 링크 약 1,000 kbit/s 에 약 55 iteration/s 로, 요청당 바이트가 주입 앞보다 약 1.45배였다(결손 약 28%). 원인 후보 하나를 찾았고, 처리량은 맞췄지만 abort 꼬리는 맞추지 못했다.

- 119 라우터 카운터(`nms.interface.if_in_octets`, `if_out_octets`, rt-core01, 60초, 12-24 19:05 ~ 19:28 KST, 조회 스크립트 `/home/sjbang/tmp/claude-1008/s/308439890501/scratchpad/nmsrun.py`): 주입 앞 ens20 송신 약 1,095, ens19 수신(웹 → 라우터) 약 1,540, ens21 수신(DB → 라우터) 약 720, ens21 송신(라우터 → DB) 약 235 kbit/s. 주입 중(19:17, 19:18) ens20 송신 999, 990 으로 제한에 붙었고, ens19 수신은 처리량을 따라 1,027, 1,100 으로 줄었는데 ens21 수신은 716, 705 로 그대로였고 ens21 송신은 380, 377 로 약 145 kbit/s 늘었다. 곧 요청이 약 36% 줄 때 DB → WAS 바이트는 줄지 않았고 WAS → DB 바이트는 늘었다. 결손은 웹 요청 쪽이 아니라 DB 쪽 바이트에 있다. 새 연결 시도(로그인)가 두 방향 바이트를 다 늘리는 꼴과 맞는다.
- 로그인이 그만큼 무거운 까닭(근거 있는 추정): 같은 설치 코드(`civil-petition/deploy/steps/db.sh:28` pg_createcluster)로 만든 S 테스트베드 dbsvr01 에서 `ssl = on` 과 snakeoil 인증서를 확인했고(설계 시트 F98-R §11, 2026-12-11 읽기 접속), F87-R 녹화 PostgreSQL 로그에 'SSL encryption' 과 'no encryption' 두 꼴이 남아 PgJDBC 기본 sslmode=prefer 가 TLS 를 먼저 쓴다. T 테스트베드 db01 의 `ssl` 값은 녹화 창이라 읽지 못했다(창 밖 확인). TLS 면 새 연결 하나에 SSLRequest 와 TLS 1.3 핸드셰이크(인증서 포함 서버 비행 약 1.8 KB, 세션 티켓)가 더해져 DB 쪽 패킷이 큐를 약 8번 지나고 DB → WAS 바이트가 약 3 KB 가 된다(TLS 없이 약 1.5 KB).
- 모의에 TLS 로그인을 넣어(`EMU_LOGIN_TLS=1`: SSLRequest → 'S', ClientHello 320 B → 서버 비행 1,800 B, 첫 SASL 응답에 티켓 520 B, `grid_tls.sh`, `out/tls_*.judge`) 다시 돌렸다.

| 점(TLS 로그인, SET 두 왕복) | 주입 앞 kbit/s, 비 | 측정 | p95(1분 뒤 최소 ~ 최대) | 처리량(요청/초) | 비정상 | 응답 없음 | 신청 0 / 신청 | 틱 0 비율 | abort 위상 | 로그인 실패 / 성공 | 버림 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 옛 1000, 400ms | 1,089, 1.09 | 5분 | 6.95 ~ 7.13초 | 51.9 | 36% | 0 | 0 / 508(신청 5xx 182) | 0 | 0 / 150 | 5,192 / 40 | 0.62% |
| 새 1100, 100ms | 1,229, 1.12 | 10분 | 4.78 ~ 5.30초 | 78.4 | 1.0% | 353 | 2 / 1,456 | 0.10% | 0 / 150 | 132 / 70 | 10.2% |
| 새 1100, 100ms | 1,169, 1.06 | 10분 | 4.19 ~ 4.74초 | 82.8 | 0.9% | 278 | 1 / 1,395 | 0.15% | 0 / 150 | 188 / 70 | 8.7% |

- 읽기: TLS 로그인을 넣으면 옛 강도에서 처리량(51.9, 실제 약 55)과 요청당 바이트(약 19 kbit, 실제 약 18), 비정상 비율(36%, 실제 조회 비정상 0.21~0.29)이 실제 꼴에 가까워진다. 처리량 결손의 원인이 로그인 폭주 바이트라는 설명과 맞는다. 같은 모의에서 새 강도는 로그인 실패가 10분에 132~188건(옛 강도 5분에 5,192건)으로 폭주하지 않고 처리량이 남는다.
- 그래도 (가)는 서지 않았다: TLS 를 넣은 옛 강도 점도 신청 응답 없음 0, abort 0/150 으로 실제(9틱 중 3틱 0, 중단)를 그리지 못했다(p95 약 7초, 실제 8.6~9.7초). 모의의 꼬리 부족은 처리량 결손 말고 다른 데(웹 작업자 줄의 실제 꼴, 부하기 쪽 연결 처리 같은 모의 밖 몫)에도 있다. 그래서 abort 위험은 여전히 모의로 정할 수 없다.
- 풀리지 않은 질문: (1) T 테스트베드 db01 의 `ssl` 값과 WAS 의 pgjdbc 판(창 밖 읽기 확인, 아래 명령). (2) 옛 실행에서 신청 한 건이 10초를 넘긴 꼬리가 어디서 났는지(부하기 창 기록의 시간 초과와 web01 작업자 줄). (3) 처리량 결손 약 28% 중 로그인 바이트로 설명되지 않는 몫이 있는지.
- 창 밖 확인 명령(모두 읽기, `bash ~/.claude/skills/testbed-scenario-create/scripts/when-outside-recording.sh` 로 감싼다, 66 경유): db01 `grep -n -E '^[[:space:]]*#?[[:space:]]*ssl' /etc/postgresql/16/main/postgresql.conf`, was01 `dpkg -s libpostgresql-jdbc-java | grep Version`, 부하기 VM `sudo grep -n "2026-12-24T10:1[5-9]" /var/lib/k6/k6-civil-petition-windows.jsonl`, web01 `grep -r MaxRequestWorkers /etc/apache2/`.

### 9-0. 새 평시(2026-12-09, 상주 부하 올림 77bb1be 뒤) 다시 계산: 제한 400 → 1000 kbit/s (기록, 2026-12-24 부터 §9-00 이 정본)

아래 §9-1 ~ §9-4 는 옛 평시(baseline 만, 피크 30 rps, ens20 바쁜 시간 약 424 kbit/s)로 계산한 기록이다. 이 절은 2026-12-09 ~ 24 의 정본이었고, 2026-12-24 부터 강도와 판정은 §9-00 이 정본이다(이 절의 모의는 DB 로그인을 실제와 다르게 두어 신청 응답 없음 0 을 예측했으나 실제 실행은 중단됐다).

- 무엇이 바뀌었나: 상주 부하에 로그인 없는 조회 k6 시나리오 browse(접수번호 조회 45, 공개 검색 35, 구절 검색 15, 통계 5, 저점 10 ~ 피크 60 rps)가 더해졌다(합계 15 ~ 90 rps). 조회 응답과 그 DB 응답이 ens20 을 지나므로 ens20 송신이 약 2.9배가 됐다. 119 실측(12-09 14:40~16:40 KST, `nms.interface.if_out_octets` 60초 값, 조회 스크립트 `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/fix02/nms.py`, 결과 `router-nms.txt`): k6 14시 반복(baseline 28 + browse 57 = 85 rps) 중앙 1,016k, 15시 반복(30 + 59) 1,056k, 16시 반복(30 + 60) 1,053k. 12-08 같은 시각 중앙 364k. 60초 값에는 폴링 간격 흔들림으로 보이는 약 1.2배 튐(앞 분이 빈 뒤의 값)이 10% 남짓 섞인다.
- 옛 제한 400 이면 바쁜 시간 비가 약 2.6 이라 preflight(102~112%)가 바쁜 시간 내내 거절하고, 대신 수요가 400 근처인 한가한 시각(밤과 아침, 합계 약 30 rps 안팎)에 통과해 버린다. 그 시각은 부하가 작아 평형 지연이 크고 원래 설계한 "바쁜 시간 트래픽보다 조금 작은 제한"이 아니다. 그래서 제한을 옮긴다.
- 새 제한 1000 kbit/s: 가장 바쁜 시간(89~90 rps) 비 약 1.05 로 preflight 창(1020~1120 kbit/s) 한가운데, 85 rps 시각은 약 1.02 로 창 아래 끝이라 대개 거절(안전 쪽). 운영자 명령은 `tbf rate 1000kbit burst 32kb latency 400ms` 로 "1 Gbps 링크 상한(1000mbit)을 단위 하나 잘못 쳐 1000kbit" 꼴이 된다(옛 400 의 "메가 대신 킬로" 이야기와 같은 꼴). burst 32kb 와 latency 400ms 는 그대로라 큐 상한은 rate x latency + burst = 125,000 x 0.4 + 32,768 ≈ 82.8 KB, 가득 찬 큐의 대기는 약 0.66초(옛 약 1.06초)다.
- 시간대별 preflight 통과율(12-09 119 60초 값이 1020~1120 안에 드는 비율, `fix02/passrate.py 1000`, 결과 `passrate-1000.txt`): 15:00~15:30 25%, 15:30~16:00 45%, 16:00~16:30 92%, 16:30~17:00 84%(첫 집계). 3차 평가 재측정(같은 12-09 60초 값, 1020~1120k 안 비율, 30분별): 16:00 0.93, 16:30 0.69, 17:00 0.89, 17:30 1.00, 18:00 0.93, 18:30 0.27, 19:00 0.15. 18:37 에 k6 반복이 18시 값(합계 85 rps)으로 바뀌어 ens20 이 약 1,000~1,020k 로 내려간다(18:36 1,050k, 18:37 1,019k, 18:38 1,000k). 탐침은 preflight 와 주입 직전 arm 에서 두 번 돈다(router_qdisc_executor.py 의 operator_dispatch, 둘 다 창 안이어야 주입)라 실제 통과율은 이 한 번 기준 값보다 낮을 수 있다. 다른 날 값은 아직 없다(녹화 전 그날 값을 본다). 녹화 시각 KST 16:00~18:30 은 그대로 둔다.
- 모의(옛 실제 커널 모의 `emu.py` 를 고쳐 다시 돌림, `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/fix02/sim-F82-R/`: `emu.py`, `run.sh`, `grid.sh`, `grid2.sh`, `summ.py`, `abort.py`, `winp95.py`, 결과 `out/*.summ`). 고친 점: 상주 부하를 두 k6 시나리오로(baseline 은 옛 여정, browse 는 위 비중), **시나리오마다 가상 사용자 상한 150**(script.js 의 MAX_VUS 를 두 시나리오가 따로 씀), 구절 검색은 맞는 행이 없는 작은 응답과 DB 일 70ms(새 평시 browse p95 125~155ms 근처). 바이트 배율 0.78 은 그대로이고 제한 없는 수요가 1,049 kbit/s(30 + 60 rps)로 119 실측과 2% 안이다(옛 baseline 만 30 rps 는 429 kbit/s 로 옛 보정 그대로). 측정 워밍업 60초 뒤 180초.

| baseline, browse rps, 제한(kbit) | 수요/제한 | 비정상(5xx + 0) | 5xx | 응답 없음(0) | 3초 넘는 요청 | 30초 창 p95 | baseline p95 | 신청 0 | 2틱 연속 0(10분 추정) | browse 반복 건너뜀(워밍업 포함 240초 도착 대비) | 큐 버림 | WAS 핑 평균 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 30, 60, 제한 없음 | - | 0 | 0 | 0 | 0 | 0.07초 | 0.007초 | 0 | 0 | 0 | 0 | 0.06ms |
| 28, 57, 1000 | 약 1.0 | 0.05% | 0 | 8 | 5% | 0.1 → 4.1초(몇 분에 걸쳐 오름) | 3.7초 | 0 | 0 | 0.1% | 1.6% | 0.35초 |
| 30, 60, 1030 | 1.02 | 0.1% | 0 | 16 | 24% | 4.2~4.6초 | 4.9초 | 0 | 0 | 4.9% | 4.3% | 0.55초 |
| 30, 60, 1000 | 1.05 | 0.14% | 0 | 22 | 31% | 4.6~4.8초 | 5.2초 | 0 | 0 | 9.6% | 5.0% | 0.60초 |
| 30, 60, 960 | 1.09 | 0.6% | 68 | 26 | 46% | 4.9~5.5초 | 5.8초 | 0 | 0 | 15% | 5.1% | 0.62초 |
| 30, 60, 940 | 1.12 | 1.4% | 154 | 48 | 56% | 5.2~5.6초 | 6.2초 | 0 | 0 | 19% | 6.1% | 0.64초 |
| 30, 60, 900 | 1.17 | 0.4% | 2 | 52 | 72% | 5.4~5.9초 | 6.0초 | 0 | 0 | 26% | 6.3% | 0.65초 |
| 30, 60, 880 | 1.19 | 1.0% | 85 | 56 | 70% | 5.5~6.1초 | 6.3초 | 0 | 0 | 28% | 6.5% | 0.66초 |

- 읽는 법: 옛 모의(baseline 만)와 달리 넘침이 커져도 응답 없음이 거의 늘지 않는다. browse 가 자기 가상 사용자 상한(150)에 먼저 닿아(도착 60/초에서 평균 지연 2.5초면 150 이 찬다) 반복을 건너뛰므로, 수요가 스스로 제한 근처로 내려와 평형 지연이 약 2.5~3초에 머문다. baseline(30/초, 150)은 상한에 닿지 않아 신청은 모두 답을 받는다. 그래서 피해 꼴이 "다수가 느리게 성공, 5xx 는 적거나 없음"으로 바뀌었다(옛 모의: 비정상 1.3~7.5%, 신청 0 약 1~2%).
- 판정(success: 전체 30초 창 p95 ≥ 3000, 3틱): 비 1.02 이상 모든 점에서 첫 창부터 4.2초 이상이라 선다. 비 약 1.0(preflight 가 대개 거절하는 85 rps 시각)에서는 몇 분에 걸쳐 3초 근처로 올라 늦게 서거나 못 설 수 있다(안전 쪽). 새 평시 p95(약 105~140ms)는 문턱과 회복 문턱(1000ms) 모두에서 멀다.
- 필수 중단(entry_status 0 이 2틱): 모든 점에서 신청 응답 없음 0건이라 0. 옛 모의의 "창 위쪽 끝 약 2~7%" 위험은 새 평시에서 보이지 않는다. 다만 모의는 관제 흐름을 30 kbit/s 하나로만 넣었고 fwupd 몰림(§9-3-1)은 넣지 않았다. 제한 1000 에서 2 MB 몰림은 약 16초 분량(옛 400 에서 약 40초)이다.
- 근거 칸 영향: 비 1.05 에서 5xx 와 풀 빌리기 실패 ERROR 가 0 이라, 정답지는 풀 고갈 ERROR 와 접근 로그 5xx 를 "섞일 수 있다"로 낮추고, 모든 점에서 서는 "db01 쪽 WAS 출발 5432 연결이 녹화 앞 구간보다 늚"(모의에서 풀 40/40, 평시 WAS 마다 5)을 근거로 더했다. 사용자 피해의 흔적은 느린 요청 WARN(모의 180초에 약 1,500~7,400줄, 두 WAS)이다(vm-testbeds.md 합격 기준의 "감시 패턴에 걸리는 느린 요청 줄").
- must_rule_out(achieved_rps < 2.0): browse 반복 건너뜀이 있어도 달성 rps 는 76~89 로 멀다.
- 한계: 옛 모의와 같다(JVM, 실제 PostgreSQL 바이트 분포, virtio 와 66 브리지 지연 없음). 모의 한 점은 180초 한 번이다.
- 웹 서버 작업자 150 을 넣은 다시 확인(2026-12-09 평가 권고): 모의 사본 `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/fix02/sim-F82-R-w150/`(emu.py 에 `EMU_WEB_WORKERS`, Apache 작업자 하나가 WAS 응답이나 프록시 시간 제한까지 쥐고, 부하기가 작업자를 잡기 전에 포기한 요청은 버림). 결과(baseline 30, browse 60, 180초, `out/w150_*.summ`):

| 제한 kbit/s(비) | 작업자 동시 최대 | p95 | 신청 응답 없음 | 2틱 연속 0 | 5xx | 느린 요청 WARN | 풀 |
|---|---|---|---|---|---|---|---|
| 1000(약 1.05) | 150(찼음) | 4.47초 | 0 | 0 | 0 | 693 | 40/40 |
| 960(약 1.09) | 150(찼음) | 4.78초 | 0 | 0 | 0 | 808 | 40/40 |
| 940(약 1.12, preflight 창 위쪽 끝), 측정 8분 | 150(찼음) | 5.08초(30초 창 4.9 ~ 5.3, 오르지 않음) | 0(1,103건 중) | 0 | 0 | 2,045 | 40/40 |

  비 1.12 점은 2차 평가 권고로 더 돌렸다(측정 8분, 예열 1분, `out/w150_30_60_940_480s.summ`). 30초 창 p95 가 8분 내내 4.9 ~ 5.3초로 평평해 장애 유지(min_hold 10분) 동안 계속 나빠지는 꼴은 보이지 않았다. 이 점은 104 가 바쁠 때(1분 부하 평균 약 50, 다른 작업자의 unittest 와 겹침) 돌아 지연이 조금 부풀었을 수 있다(나쁜 쪽). 한계: 모의 창은 최대 8분이고 실제 장애 유지 10분 전체는 아니다.
  작업자가 차도 처리량(약 83~86 rps)은 링크 제한이 정하고, 늦어지는 몫이 웹 접수 줄로 옮겨 갈 뿐이라 신청 응답 없음과 2틱 연속 0 이 생기지 않았다(작업자 없는 모의와 같은 결론). 남는 확인은 첫 실행 확인 목록(웹 서버 작업자 한도 줄 AH00484 가 오는지, 실제 MaxRequestWorkers)으로 둔다.

### 9-1. 피해가 나는 이유: 길의 한도가 찬다 (옛 평시 계산, 12-09 이전)

- 이 테스트베드는 한가하다(평시 약 28 rps 이하, p95 약 8ms, 서버 CPU 1~2%). 그래서 CPU 를 다투는 카드는 피해가 안 났다(사전 막힘). 이 카드의 피해는 "서버 자원"이 아니라 "길의 한도"에서 난다: ens20 이 보내야 하는 양이 제한보다 많으면 넘는 몫은 기다리거나 버려질 수밖에 없다.
- 수요(119 실측, 60초 평균): ens20 송신 ≈ 30.6k + 12.9k x 반복률(bit/s, 시간대 중앙 회귀, 72시간). 상주 부하는 시각별 목표 반복률로 돈다(`civil-petition/loadgen/entrypoint.sh`, 피크 16시 30, 저점 4시 5). 시간대 중앙: 13시 346k, 14시 373k, 15시 401k, 16~18시 약 424k, 19시 394k, 20시 367k, 밤 약 100k. 값의 단위는 bit/s 다(119 traffic_tx_usage 가 1 Gbps 대비 같은 수의 % 이고, 흔적 표 r14 가 ens19 512 kbit 제한에서 14 rps 일 때 넘치지 않은 것과 맞는다).
- 제한 400 kbit/s 와의 비(수요/제한): 13시 0.87, 14시 0.93, 15시 1.00, 16~18시 1.06, 19시 0.99, 20시 0.92. 비가 1 아래면 큐가 거의 비고 피해가 없다(모의 0.95, 0.96 에서 p95 7ms 그대로). 1 을 넘으면 넘는 몫이 쌓인다.
- 왜 "조금"이 크게 번지나: 부하기는 도착률이 정해진(constant-arrival-rate) 열린 부하라 길이 느려져도 요청이 줄지 않는다. 넘는 몫이 큐와 TCP 송신 버퍼에 쌓여 요청 하나가 끝나는 데 걸리는 시간이 길어지고, 동시에 떠 있는 요청이 부하기 가상 사용자 상한(150)에 닿는다. 그 뒤로는 "150 / 길이 처리하는 반복률" 만큼 요청이 걸리는 평형이 된다(제한 400 kbit 에서 처리 가능한 반복률은 약 (400 - 31) / 12.9 ≈ 29 반복/초, 요청 하나 평균 약 5초). 그사이 풀 연결은 늦은 DB 응답을 기다리며 오래 묶여 두 풀(80)이 차고, 연결을 못 얻은 요청이 3초 뒤 503, 500 으로 빠진다. 이것이 "느리게 성공하는 다수 + 3초 뒤 실패하는 일부 + 10초를 넘는 몇"의 모양이다.

### 9-2. 3초 설정에서 요청 하나가 어떻게 끝나나

| 경우 | 끝 | 흔적 |
|---|---|---|
| 풀 연결을 얻고 질의 응답이 늦게 닿음(대부분) | 3~10초 뒤 200 | 'slow request ... status=200 took_ms=' WARN |
| 두 풀(각 40)이 차서 3초 안에 못 빌림 | 3초 남짓 뒤 읽기 503, 신청과 처리 500 | ERROR 'database access failed: ... Unable to fetch a connection in 3 seconds ...'(읽기), 오류 페이지 ERROR(신청, 처리), WARN status=503/500 took_ms 약 3000, 접근 로그 5xx |
| 요청 도착이나 응답이 10초 넘게 걸림 | 부하기 응답 없음(0). Apache 는 30초까지 기다리고 앱은 끝까지 처리 | 앱 WARN(took_ms 10000 넘음) |
| 웹 → WAS 새 연결 SYN 이 두 번 버려짐 | Apache connectiontimeout 3초 뒤 503(그 멤버 30초 오류 상태, 다른 멤버로 넘김) | 웹 오류 로그 AH00957, AH01114(드묾) |

열린 풀 연결의 읽기 상한이 없어도 이 카드에서는 문제가 되지 않는다: 길이 끊긴 것이 아니라 늦을 뿐이라 묶인 연결도 결국 응답을 받고 풀로 돌아온다.

### 9-3. 모의: 실제 커널 TCP 와 tbf 위에서 잰 강도별 결과 (옛 평시, 제한 400 기준. 새 평시는 §9-0)

방법(`/home/sjbang/tmp/claude-1008/-home-sjbang-dev-lucida-next/ee261603-595a-4ca8-a253-3a4bd5d2bb18/scratchpad/c3/emu.py`, `run.sh`): 104 에서 사용자 이름공간 넷(web, rt, was, db)을 veth 로 잇고 rt 의 WAS 쪽 veth 송신에 같은 tbf(burst 32kb, latency 400ms)를 건다. was 에 Tomcat 풀 흉내(WAS 둘, 풀 각 40, minIdle 5, maxWait 3초, connect, login 3초, 검증 30초, 읽기 상한 없음, 스레드 200, keepalive 20초와 100요청), db 에 질의마다 정한 바이트를 돌려주는 서버, web 에 Apache 흉내(byrequests, 연결 재사용, connectiontimeout 3, 오류 상태 30초, 다른 멤버 한 번, timeout 30)와 부하기 흉내(constant-arrival-rate, 가상 사용자 150, 10초, 같은 여정 비중표)를 둔다. 여정별 요청, 질의, 응답 바이트는 앱 SQL 을 읽고 정한 뒤 평시 수요가 119 실측과 맞게 0.78 배로 맞췄다(모의 무제한 19 반복/초 ≈ 285k, 30 ≈ 430k, 119 회귀 276k, 418k). 관제 흐름은 30 kbit/s 하나로 넣었다. 측정 구간은 워밍업 뒤 90 ~ 180초. 10분 2틱 연속 0 확률은 틱 위상을 0.1초씩 150번 밀어 센 연속 쌍 비율 p 로 1 - (1 - p)^39 를 낸 것이고, 짧은 측정이라 1.10~1.13 에서 2~7% 로 흔들린다.

| 반복/초, 제한(kbit) | 수요/제한 | 비정상(5xx+0) | 3초 넘는 요청 | 30초 창 p95 | 신청 0 비율 | 15초 틱에 마지막 신청 0 | 10분 2틱 연속 0 확률(추정식 P: 틱 위상 150개에서 센 연속 쌍 비율 p 로 1-(1-p)^39, T: 틱 0 비율의 제곱 x 39. 괄호는 측정 구간의 신청 0 건수/신청 수와 측정 초. 표본이 적어 크기 순서만 본다) | 큐 버림(송신 패킷 대비) | WAS 핑 평균 |
|---|---|---|---|---|---|---|---|---|---|
| 30, 500 / 30, 450 | 0.86 / 0.96 | 0 | 0 | 0.008초 | 0 | 0 | 0 | 0 | 0.06ms |
| 19, 300 | 0.95 | 0 | 0 | 0.008초 | 0 | 0 | 0 | 0 | 0.06ms |
| 30, 420 | 1.02 | 1.3%(모두 응답 없음, 5xx 0) | 40% | 2.9 → 7.7초(밀린 것이 쌓이며 오름) | 0.7% | 0.5% | P 0(3/405, 180초) | 5.1% | 0.74초 |
| 30, 400 | 1.08 | 3.5% | 56% | 5.7~10초 | 2.0% | 0.4% | P 0(4/201, 90초) | 6.2% | 0.77초 |
| 28, 365 | 1.10 | 5.5% | 79% | 8.4~10초 | 4.5% | 3.6% | P 약 6.8%(17/376, 180초) | 7.6% | 1.0초 |
| 30, 380 | 1.13 | 7.5% | 76% | 8.8~10초 | 1.6% | 1.6% | P 약 2.3%(6/380, 180초) | 8.5% | 0.99초 |
| 30, 360 | 1.19 | 9.8% | 91% | 8.3~10초 | 3.7% | 5.2% | T 약 10%(13/348, 180초. P 는 0 이었으나 표본이 적어 T 로 적음) | 7.8% | 1.0초 |
| 30, 340 | 1.26 | 9.6% | 92% | 9.2~10초 | 6.3% | 5.5% | P 약 11%(22/347, 180초) | 9.3% | 1.08초 |
| 30, 300 | 1.43 | 14% | 97% | 10초 | 13% | 14% | P 약 49%(22/166, 90초) | 9.5% | 1.17초 |
| 19, 256 | 1.11 | 21% | 97% | 10초 | 18% | 17% | P 약 10%(24/135, 90초) | 8.6% | 1.18초 |

읽는 법: 수요가 제한 아래면 아무 일도 없고(급경사), 넘으면 넘는 정도와 상관없이 요청 대부분이 수 초가 된다. 응답 없음(0)은 넘는 정도가 클수록, 그리고 같은 비라도 낮은 반복률(처리 가능한 반복률이 작아 평형 지연이 큼)일수록 는다(19, 256 이 30, 380 보다 나쁨). 그래서 강도는 "바쁜 시간에, 수요가 제한을 조금만 넘을 때"로 고른다.

- 단계별 비정상(30, 380): 접수번호 조회 4.3%, 내 민원 10%, 검색 9.8%, 통계 13%, 신청 6.1%, 처리 9.7%, 로그인 4.6%. 느린 요청 WARN 3,694건(그중 status 503 204, 500 51), 풀 기다림 실패 237건.
- 한계: Apache MPM 작업자, JVM, 실제 PostgreSQL 프로토콜과 바이트 분포, virtio 와 66 브리지 지연은 흉내 내지 않았다. 피해가 "나는가"와 응답 없음 비율의 크기 순서를 보는 도구이고 실측(첫 실행)을 대신하지 않는다.

### 9-3-1. 모의에 없는 몰림: WAS 의 fwupd 메타데이터 내려받기 (1회차 평가 권고 4)

- 119 의 16~18시 ens20 송신(60초 값)에 1분짜리 튐이 있다: 11-27 16:40 약 700k, 17:01 약 705k, 11-26 16:40 579k, 17:00 633k, 11-24 15:22 691k. 같은 분에 라우터 상향 포트 ens18 수신이 평소 약 150k 에서 약 425k 로 오르고 db01, web01 쪽 포트(ens21 송신, ens19 송신)는 평평하다. 곧 바깥(상향)에서 WAS 망으로 들어온 몫이다.
- 출처(119 조회): 같은 분 SMS `sms.network_interface.rx_traffic`(device ens18)가 was02(11-27 16:38 236k, 11-26 16:38 241k, 평소 약 27k) 하나에서만 튀고, 같은 시각 was02 syslog 에 `fwupd-refresh.service` 시작, `fwupdmgr: Updating lvfs`, `Successfully downloaded new metadata` 가 있다. 17:00 튐은 was01 의 같은 줄(11-27 17:00:26 ~ 28)이다. Ubuntu 기본 `fwupd-refresh.timer` 가 펌웨어 메타데이터(1분 평균으로 약 2 MB)를 인터넷에서 받는 것이다.
- 빈도와 시각(7일 syslog): WAS 마다 하루 1~5번, 최근 며칠은 하루 한 번이고, 11-24 ~ 26 사이에는 늦어지다가 최근 이틀은 16:37~17:01 에 머문다(11-26 과 11-27 차이 1분)(was02: 11-24 15:21, 11-25 15:52, 11-26 16:37, 11-27 16:38. was01: 11-24 15:27, 11-25 16:25, 11-26 16:59, 11-27 17:00). 녹화 시각 16:00~18:30 과 겹칠 수 있다. 내려받기 두 번(16:38 무렵, 17:00 무렵) 각각 약 1분이라, 녹화 창 안에서 고르게 고른 시각에 10분 유지를 시작하면 겹칠 확률은 약 15%(겹치는 시작 구간 약 11분 x 2 / 150분, 15분 유지면 약 20%)다. 그래서 큐 note 에 "그날 119 syslog 에서 was01, was02 의 fwupd 내려받기 줄을 확인한 뒤 시작(최근 모양이면 17:05~18:30)"을 시작 조건으로 더했다.
- 제한 중 영향: 약 2 MB 가 400 kbit/s 큐에 더해지면 약 40초 동안 수요가 제한을 크게 넘어(1분 평균 비 약 1.75) 그동안 응답 없음이 늘고 2틱 연속 0 위험이 오른다. 모의는 이 몰림을 넣지 않았으므로 중단 위험 "0~수 %, 2~7%" 는 몰림을 뺀 값이다. 또한 비 1.02 모의는 측정 창 안에서 p95 가 계속 오르는 중이라 정상 상태가 아니었다(긴 유지에서 더 나빠질 수 있다).
- 현실성: 운영 중 서버의 정기 내려받기가 막힌 길에 겹치는 것은 실제 장애에서도 흔하다(원본도 송신 트래픽 양이 영향을 갈랐다). 몰림을 없애지 않고 첫 실행 확인 항목에 둔다(§9-5). 실행 중 몰림이 있었는지는 was01, was02 syslog 의 fwupd 줄과 ens18 수신으로 사후에 가를 수 있다.

### 9-4. 강도와 판정 (옛 평시 기록. 강도는 §9-0 의 제한 1000 이 정본)

- 강도: 하나로 고정(`approved-fixed-f82-r`): rate 400 kbit(2026-12-09 부터 1000 kbit, §9-0), burst 32 kb, latency 400 ms, ens20. 부하 창은 실행기 preflight 가 지킨다: 주입 직전 ens20 송신을 6초 재어 제한의 102~112% 일 때만 넣는다(`min_load_pct` 102, `max_load_pct` 112). 아래(한가한 시간)면 피해가 없고, 위면 응답 없음이 빠르게 늘어 필수 중단 위험이 커진다(§9-3 1.19 이상). 119 시간대 중앙으로는 KST 16~18시(비 약 1.06)가 들고, 6초 측정의 흔들림과 날마다의 차이로 15시나 19시(비 약 1.0)에 드는 날도 있다(그러면 피해가 늦게 서거나 약해 success 를 못 채우고 끝난다, 안전 쪽). 제한값을 400 으로 둔 까닭: 가장 바쁜 시간의 비를 모의에서 피해는 확실하고 응답 없음은 거의 없는 1.02~1.08 한가운데에 두려고. 384 로 두면 15~19시가 들지만 16~18시 비가 1.10 으로 창 위쪽 끝(중단 위험 약 2~7%)에 붙는다.
- 시간대별 통과율(평가 권고, 2회차 갱신): 119 ens20 60초 값이 창(408~448 kbit/s) 안에 드는 비율, 깨끗한 6일(11-20 ~ 24, 11-27. 11-25 ~ 26 은 T4 시험이라 뺌)의 날별 최소 ~ 최대. 15:00~15:30 0~13%, 15:30~16:00 34~48%, 16:00~16:30 72~97%, 16:30~17:00 83~93%, 17:00~17:30 69~100%, 17:30~18:00 90~100%, 18:00~18:30 77~93%, 18:30~19:00 43~57%, 19:00~19:30 0~7%. 곧 창 16:00~18:30 안은 69~100% 다. 상주 부하 목표(entrypoint.sh, PEAK 30, TROUGH 5, 정수 산술 5 + (25 x pct + 50) / 100)는 14시 28, 15시 30, 16시 30, 17시 30, 18시 28, 19시 26 이고, k6 1시간 반복이 시작 시각을 매시 :48 무렵으로 밀려 바뀌므로 30 rps 구간은 약 15:48~18:48 이다(그 시각에 시작한 반복이 그 시각의 목표를 1시간 쓴다). 녹화 시각은 KST 16:00~18:30(큐 note). preflight 는 6초 값이라 60초 값보다 더 흔들린다.
- 동반 부하 없음: 동반 부하를 더하면 수요가 시각과 무관하게 정해지지만, 이 테스트베드의 동반 부하 실행기는 별도 k6 라 상주 부하 관측(판정, 중단)과 분리되고 열린 부하를 더 얹어 평형 지연을 키운다. 바쁜 시간 상주 부하만으로 강도가 맞으므로 쓰지 않는다.
- success: `request_p95_ms`(새 관측 `loadgen.http_p95_ms`, 상주 부하 civil-petition, 모든 요청의 30초 창 p95) ≥ 3000, 3틱. 로그인 상태와 무관하게 모든 여정이 들어가 장애 내내 값이 실린다(F72-P 평가 지적의 일반 규칙). 비정상 비율(창 안 모의 1.3~7.5%)과 접수번호 조회 비율(1~10%)은 문턱으로 약해 쓰지 않는다.
- must_rule_out: achieved_rps < 2.0(부하가 끊겼을 때만). 장애 중 가상 사용자 상한으로 반복 일부(창 안 모의 0~7%)가 버려져도 목표의 90% 넘게 남는다.
- abort: entry_status = 0, 2틱(필수). 위험은 §9-3 의 마지막 열: 제한 400 에서 16~18시 비 약 1.06 이면 모의 30, 420(1.02) 과 30, 400(1.08) 사이로 10분에 0~수 %(두 실행 모두 연속 쌍 0 이지만 신청 0 표본이 3, 4건뿐이라 0 이라고 단정하지 않는다). 창 위쪽 끝 1.10~1.13 은 모의 28, 365 와 30, 380 으로 약 2~7%(짧은 측정이라 흔들림 큼). preflight 상한 112% 가 1.19 이상(약 10%)을 막는다. 단 이 수치는 관제 흐름을 30 kbit/s 고정 하나로만 넣은 모의 값이라, 아래 §9-3-1 의 1분짜리 몰림이 주입과 겹치면 중단 위험이 모의보다 클 수 있다.
- recovery: target_health 200, entry_status 200, request_p95_ms < 1000, 조회 비정상 비율 < 0.1, 2틱, 10분.
- min_hold 10m, settle 60s, level timeout 15m, max_injection_duration 20m.
- 시각(예상, §9 계산): t0 운영자 로그인과 tc(몇 초) → 몇십 초 안에 큐 넘침과 풀 참 → 3틱 뒤 success → t0 + 10분 cleanup 운영자 로그인과 `tc qdisc del` → 몇 초 안에 밀린 것이 빠지고 p95 회복.
- 안전: 바꾸는 것은 ens20 root qdisc 하나(실행기가 하위 NIC 만 허용, 상향 ens18 과 관리 ens22 거절). 관리 NIC 로 하는 cleanup 은 막히지 않는다. 라우터 자기 되돌림 가드(U8)가 운영자 명령보다 먼저 걸린다(되돌림은 ens20 의 handle 1: tbf root 만 지움, 남의 root 는 안 건드림).

### 9-5. 첫 실행 확인 항목 (2026-11-27 기록, 지금 강도와 탐침은 §9-00)

- (2026-12-28 검증 메모, 2026-12-29 고침) 주입 시작 = 라우터 syslog 의 sudo tc COMMAND 줄 시각. must_support 3(주입 동안 if_out_octets 평평) 등은 그 줄 시각부터 읽는다. t0(applied_at) 뒤 tc 까지는 2026-12-29 부터 약 1.4초 이하다(§9-00 12-29 줄, 12-28 의 '약 60초 탐침 시간' 은 낡음).
- (2026-12-29) 첫 실행 기록에서 preflight 가 약 60초, run 이 몇 초(30초 lease 안)에 끝났는지 본다(mutations.json 의 apply intent_at, state.json level_changes 의 applied_at, apply complete_at).
- (새 평시, §9-0) preflight 가 적는 ens20 kbit/s 와 % 가 제한 1000 의 창 안인지, 그때 p95 가 모의대로 4~5초인지. 5xx 와 풀 빌리기 실패 ERROR 가 실제로 나는지(모의는 비 1.05 에서 0), db01 쪽 WAS 출발 5432 연결이 늘어나는지(연결 표본), browse 반복 건너뜀과 달성 rps.

- 3초 설정이 두 WAS 에 적용됐는지(옛 10초면 풀 기다림이 부하기 시간 제한과 같아져 응답 없음이 늘고 중단 위험).
- 러너에 새 관측 `loadgen.http_p95_ms` 가 배포됐는지(없으면 success 가 unusable).
- preflight 측정값(ens20 kbit/s, %)과 실제 피해의 관계: 16~18시 비 약 1.06 에서 모의대로 p95 가 3초를 넘는지. 6초 측정이 60초 평균과 얼마나 다른지.
- ens20 ifOutDiscards 가 119 에 오르는지(도우미 pass_persist, 60초 폴링), if_out_octets 가 400k 근처에 평평한지.
- WAS fwupd 내려받기(§9-3-1)가 주입 10분과 겹쳤는지, 겹쳤다면 그 동안 응답 없음과 entry_status 가 어땠는지.
- was01, was02 의 SMS 보고: 관제 응답이 ens20 을 지나 늦어져 SMS 보고나 표본이 비는지(가용성 UNKNOWN 이 생기면 흔적이 바뀐다). ICMP 상태가 1 로 남는지.
- 두 WAS 앱 로그 WARN, ERROR 줄 수와 로그 감시 수집 지연(초당 15~25줄 WARN, 10분에 약 1만~1.5만 줄).
- 라우터 운영자 sudo tc 줄이 UDP syslog 로 119 에 닿는지.
- 응답 없음 비율과 entry_status 0 의 실제 빈도(모의 신청 0 1~2%).
- (새 평시) 웹 서버 작업자가 차는지: web01 Apache 오류 로그의 작업자 한도 줄(AH00484)과 그때 신청 응답 시간. 모의(§9-0 작업자 150 다시 확인)는 비 1.05, 1.09(3분 창), 1.12(8분 창)에서 작업자가 150 까지 차도 신청 응답 없음 0 이었다(10분 전체 창은 모의 밖). 실제 MaxRequestWorkers 는 Ubuntu 기본 150 으로 가정했다(저장소에 MPM 설정 없음). (2026-12-31: 작업자 400 뒤의 판정과 AH00484 를 증거로 쓰는 조건은 §9-000.)

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(Google Compute Engine 2015-03-07, 링크)와 요소별 대응표가 있고 기전이 같다(§2) (원칙 1)
- [x] 분류 장부를 갱신했다(§4-1 행, §6 기록). 묶음 K 5 → 6(5%), 정답 위치 노드, 디스크 11 → 12(9.8%), 결제 경로 14/123(11.4%, 무관), 민원 4 → 5. 단순 규칙 적중률 판정은 보류(v4 세트 20건 미만, 통과로 본다), 아래 숫자 (원칙 2)
- [x] 근본 원인 위치가 인프라 지점(rt-core01 ens20 root qdisc, 결정 4 의 ifOutDiscards 도우미)과 코드 위치로 확인됐다(§4) (G1)
- [x] 근본 원인의 흔적 자리가 119 실데이터에 있다: 라우터 syslog 운영자 sudo 줄(평시 세션 줄 수집), NMS ens20 if_out_discards 와 if_out_octets(평시 계열 수집, 7일 0), WAS 핑(SMS rtt). 장애 때 모양은 시험 실행에서 확인(§7) (원칙 3)
- [x] 핵심 증거가 표본 데이터에만 있지 않다: syslog, 로그 감시, NMS 폴링, SMS 지표(§7) (원칙 3)
- [x] 계기의 흔적이 있다: 운영자 로그인과 `sudo tc qdisc add ... tbf rate 400kbit`(평시 라우터에 없는 명령), 그 결과의 송신 버림 카운터. 인공 지연이 아니라 현실 운영자 명령이 만든 큐 넘침이다 (원칙 4)
- [x] 정답이 관제 데이터로 낼 수 있는 결론이다(§5) (원칙 5)
- [x] 정답지 세 칸이 원칙 6대로 채워졌다(§5)
- [x] 감지, 피해 판정, RCA 증거가 각각 적혀 있다(§6) (원칙 7)
- [x] 주입 도구가 데이터에 시나리오 id 를 남기지 않는다: 운영자 명령에 이름이 없고(tc 와 장치, 값뿐), 가드 작업 이름 queue-ens20, 실행기 계정 줄은 라우터 rsyslog 첫 규칙이 거른다 (원칙 8)
- [x] 부하 상한과 타임아웃 사슬(풀 3초, 부하기 10초, 웹 30초, 가상 사용자 150)을 넣은 피해 계산과 실제 커널 모의가 있다(§9) (원칙 9)

단순 규칙 적중률(`scenario-stats.py --candidate F82-R`): 아래 §10-1.

### 10-1. 단순 규칙 적중률

판정 **보류**(v4 세트 10건 < 20건, 통과로 본다). 세트 구성 변경 원인 3/9(33.3%) → 3/10(30.0%): 장부의 주 묶음 K 는 변경 계기 칸이 "아니오" 라 K+G 인 이 후보가 변경 원인으로 세지지 않는다(F72-P 와 같음). 하한 30% 에 딱 닿았다(아래로 내려가지 않음). 다음 카드는 변경 원인 몫을 올리는 쪽이어야 한다(권고). 규칙 1, 2, 6 적중률 33.3% → 30.0%, 정밀 100% 그대로(미끼와 함께 75%), 규칙 5 적중률과 정밀 44.4% → 50.0%(2회차 다시 잼).

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

| 근거 | 지금 | 보강하면 |
|---|---|---|
| 라우터 syslog 의 운영자 설정 변경(`sudo ... tc qdisc add`, `nft -f`) | 이벤트 안 됨 | 장비 설정 변경 이벤트가 서면 "변경 = 원인" 후보가 시각과 함께 선다 |
| ens20 if_out_discards, 라우터 롤업 if_out_discards | 밴드가 있다(평시 0, 밴드 폭 약 1e-12). 인터페이스 단위가 이상 판정되는지, 롤업만 되는지는 모름 | 이 시나리오에서 이벤트가 생길 가장 유력한 길. 시험 실행에서 이벤트 여부를 본다 |
| was01, was02 sms.server.rtt 급등 | 밴드 여부 모름 | RTT 지표 이상 이벤트가 서면 "WAS 쪽 길" 위치가 이벤트에 남는다 |
| 두 WAS 앱 로그 WARN(느린 요청) 급증과 ERROR | 로그 감시 줄은 이벤트 안 됨 | 로그 감시 원천의 급증 이벤트가 서면 사용자 피해가 인시던트 재료가 된다 |
| 웹, Tomcat 접근 로그 5xx | 같음 | 같음 |

## 12. 이번에 바꾼 부분 (지휘 세션 검토)

1. `router_qdisc_executor.py`: 새 모드 `operator-rate`(파라미터 host, node, mode, device, rate_kbit, burst_kb, latency_ms, min_load_pct, max_load_pct). 운영자 경로(`vm.operator_dispatch`, OPERATOR_FUNCTIONS), preflight 의 송신량 창 검사(`/proc/net/dev` tx 바이트 6초(2026-12-28 부터 60초, 2026-12-29 부터 preflight 에서만 재고 run 의 arm 은 다시 재지 않음, §9-00)), 가드 되돌림은 handle 1: tbf root 만, cleanup 은 운영자 `tc qdisc del` 뒤 root 가 남은 것. 기존 모드(rate, netem)는 그대로(기존 시험 통과). 첫 계약 F82-R. `registry/profiles.json` router.qdisc 를 live_supported true, 같은 계약으로.
2. 시험(`tests/test_ready_profile_executors.py`): `test_router_rate_limit_goes_the_operator_way_inside_its_load_window`(실제 커널 이름공간의 veth 와 UDP 흐름으로 창 아래, 위 거절과 통과, 운영자 로그인과 sudo 줄, 멱등, 운영자 cleanup, 운영자 없는 cleanup, 가드 되돌림, 남의 root 보존, 2026-12-29 부터 preflight 는 탐침 시간 이상 걸리고 run 은 탐침 60초에서도 30초 안에 끝나며 송신량 줄을 내지 않음, 운영자 홈이 없으면 run 은 가드를 걸기 전에 거절), `test_router_rate_limit_parameters`. NodeGuardTests 의 router.qdisc 견본을 USED_NODE_SAMPLES 로 옮김, 시험 도구 시험의 "계약 없음" 단정을 "계약은 F82-R 뿐"으로. 라이브 프로파일 목록, 개수 핀, 끝 순서 고정 목록.
3. `generate-manifests.py`: router.qdisc 의 preflight 를 network-oob-recovery 로.
4. 새 관측 `loadgen.http_p95_ms`: testbed-services `registry/queries.json` 와 러너 `backend/app/observation_queries.json`(selector `http.p95.ms`), 러너 `backend/app/live_probes.py` LOADGEN_FIELDS 에 `http_p95_ms`. 부하 모니터는 이미 civil-petition 에서 `--http-summary` 로 `http_p95_ms` 를 싣는다(`civil-petition/deploy/templates/loadgen/loadgen.service`). 러너 저장소는 커밋하지 않았고 러너 재빌드가 필요하다.

## 13. 사람이 정할 것

- 러너 새 관측과 재빌드(§12-4)를 받아들일지. 받아들이지 않으면 success 를 기존 관측으로 둘 수 없다(조회 비정상 비율은 모의 1~10% 라 문턱으로 약하다).
- 녹화 시각: 큐 note 의 KST 16:00~18:30(§9-4 시간대별 통과율). 운영 하네스가 이 시각을 강제할지(시각 조건을 읽게 할지, 큐 순서로 맞출지), F81-R 과 같은 결정 거리.
- 라우터 운영자 변경 미끼: F72-P 와 F82-R 둘 다 라우터 운영자 변경이 원인이라 "라우터 운영자 변경 = 정답" 지름길이 생길 수 있다(§8). 라우터에 U7 같은 무해한 변경 미끼를 둘지.
- v4 세트 변경 원인 몫: 이 후보로 33.3% → 30.0%, 하한 30% 에 닿았다(§10-1). 다음 카드를 변경 원인 쪽으로 할지.
- accept 의 rt-core01 이 F72-P, F72-H 와 같다(같은 장비 셋, 포트는 F72-H ens21, F82-R ens20 으로 다름). 위치 채점만으로는 세 카드가 같은 점수다. 기전 서술 채점(must_support)이 가른다.
