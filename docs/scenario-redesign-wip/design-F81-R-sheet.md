---
title: F81-R 설계 시트, SMS 전용 민원 포털 DB 서버에서 운영자가 접수번호 유일 제약을 지워 조회가 표 전체를 읽고 DB CPU 100%
status: Draft
owner: project
last_reviewed: 2026-12-31
tags:
  - scenario
  - design
  - cpu
  - civil-petition-sms
summary: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자가 sudo -u postgres psql 로 민원 표의 접수번호 유일 제약(그 색인이 접수번호 조회의 유일한 길)을 지워, 조회마다 약 200만 행을 읽고 코어 4개가 차며 두 WAS 풀이 표 읽기로 차 포털이 503, 500 을 내는 시나리오(Chargebee 2018-03-02 재구성)의 설계 근거. 사용자와 정한 카드 C9.
---

# F81-R 설계 시트

- id `F81-R`, slug `f81-r-petition-receipt-key-drop-db-cpu`, 도메인 `civil-petition-sms`(SMS 테스트베드)
- 사용자와 정한 카드: C9 "운영자가 인덱스를 잘못 지워 앱 질의가 표 전체를 읽고 DB CPU 100%"(`~/dev/testbed-ops/v4/scenario-design/cards.md`)
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드, 녹화 대기 큐에 추가(note: 새 테스트베드 첫 시나리오, 흔적 표 실측과 119 보강 뒤, 3초 설정 적용 뒤. 2026-12-09 새 평시 정정 뒤: 장애 구간이 KST 05:40~07:00 안, §0)
- 주입 수단: 기존 실행기 `vmdb.lock` 에 새 모드 `drop-index`(운영자 경로의 DDL, preflight 부하 검사, 되돌리기는 카탈로그에서 읽은 같은 정의로 다시 만들기)와 첫 계약. 동반 부하 없음(상주 부하가 피해를 낸다)

## 0. 새 평시 정정 (2026-12-09, 이 절이 §7 평시 값과 §9 의 옛 계산을 대체한다)

배경: testbed-services 77bb1be(T 14:36, S 14:38 KST 적용)가 상주 부하에 로그인 없는 조회 시나리오 browse(저점 10 ~ 피크 60 rps: 접수번호 조회 45, 공개 검색 35, 구절 검색 15, 통계 5)를 더했다. baseline(옛 여정, 5 ~ 30 rps)은 그대로다. 그래서 접수번호 조회는 초당 0.30R + 0.45B 로 시각마다 약 4배가 됐다(피크 16시 9.0 → 36.0, 저점 4시 1.5 → 6.0, 정본 `vm-testbeds.md` "피해 계산").

### 0-1. 새 평시 실측 (119, 2026-12-09 14:40 ~ 16:15 KST, 5분 평균)

| 자리 | 값 | 조회 |
|---|---|---|
| dbsvr01 CPU `sms.cpu.utilization` | 중앙 28.6%(28 ~ 32.7, 첫 창 2.2 는 부하기 재시작 직후), user 27.5% | VM `avg_over_time({__name__="sms.cpu.utilization",host_name="192.168.131.31"}[5m])` step 300 |
| dbsvr01 1분 부하 | 중앙 1.15, 최대 1.47 | 같은 꼴 `sms.cpu.load_average_1m` |
| dbsvr01 iowait, ESTABLISHED | 0.09%, 19 ~ 20 | `sms.cpu.wait_utilization`, `sms.netstat.established_count` |
| postgres 프로세스 표본 | 표본당 16.4개, cpu_pct 평균 6.7(한 코어 기준), p99 22.8, 최대 26.7 | CH `SELECT host_name, name, count() c, uniqExact(ts) t, round(c/t,1), round(max(cpu_pct),1), round(avg(cpu_pct),2), round(quantile(0.99)(cpu_pct),1) FROM lucida.process_snapshot WHERE ts > toDateTime('2026-12-09 05:40:00') AND host_name='192.168.131.31' GROUP BY 1,2` |
| dbsvr01 이 받은 5432 연결(WAS 주소별, 표본당) | wassvr01 5.2, wassvr02 5.2 | CH `SELECT host_name, remote_addr, state, count()/uniqExact(timestamp) FROM lucida.host_connections WHERE timestamp > toDateTime('2026-12-09 05:40:00') AND host_name='192.168.131.31' AND direction='in' AND local_port=5432 GROUP BY 1,2,3` |
| 로그 감시 5xx, 'Pool empty', 느린 요청 WARN | 0, 0, 0(ERROR 는 fwupd, update-notifier 잡음 몇 줄) | CH `lucida_logs_local`, `event_source='log_monitor'`, `host_name LIKE '192.168.131.%'`, 12-09 05:40 UTC 뒤 |
| websvr01, WAS CPU | 3.7%, 4.1% | `sms.cpu.utilization` |

- 밤 저점(KST 4시) DB CPU 는 아직 실측이 없다(설계 목표 4 ~ 8%). 원자료 scratchpad `fix02/baseline-summary.md`, `baseline-vm.txt`, `proc.txt`, `conn.txt`, `logs.txt`, `hours.txt`.
- 옛 평시(11-27 조회, §7 표)와 견주면: DB CPU 약 0.7% → 약 29%, 1분 부하 0.4 이하 → 약 1.2, postgres cpu_pct 평균 0.2 → 6.7. 풀 연결(WAS 당 5)과 로그 감시 잡음은 그대로다. 그래서 정답지 근거 칸의 "평시 약 1% 에서 약 100%", "0.4 이하에서 수십", "평시 16개, 최대 1.88%", "5 에서 약 40", "10초 이상", "7일 N줄" 은 모두 "녹화 앞 구간 같은 시각대보다 크게 올라 포화 쪽으로", "논리 코어 수를 넘어", "풀 상한 쪽으로" 같은 방향과 문턱 문장으로 바꿨다(2026-12-09 사용자 결정의 근거 칸 규칙).

### 0-2. 새 피해 계산과 모의

- 모의: scratchpad `fix02/sim-F81-R/sim2.py`(옛 `sim.py` 를 고침: k6 시나리오 둘을 각자 maxVUs 150 으로, browse 비중 그대로, 구절 검색은 평시에도 DB CPU 0.12초를 쓰는 질의로 넣어 피크 평시 DB 약 1.1 코어 = 실측 약 28% 에 맞춤), `sweep2.py`, 결과 `sweep2.out`. 시각 12개(R, B) x C(0.55, 0.77, 1.0, 1.3, 1.8) x 씨앗 둘, 주입 60초, 900초, 30초 창.
- 결과 요약(주입 120초 뒤 창):

| KST 시(R, B, 합계) | 조회/초 | 조회 비정상 최소 | 30초 창 5xx | 30초 창 0(10초 초과) | 신청 0 합계 | 신청 최대 |
|---|---|---|---|---|---|---|
| 4시(5, 10, 15) | 6.0 | C 0.55 는 0.00, C ≥ 0.77 은 1.00 | 79 ~ 293 | 66 ~ 150 | 0 | 3.0초 |
| 3, 5시(6, 11, 17) | 6.8 | C 0.55 는 0.00, C ≥ 0.77 은 1.00 | 135 ~ 350 | 66 ~ 150 | 0 | 3.0초 |
| 2, 6시(7, 14, 21) | 8.4 | 모든 C 1.00 | 117 ~ 466 | 66 ~ 206 | 0 | 3.0초 |
| 1, 7시(9, 18, 27) | 10.8 | 1.00 | 12 ~ 383 | 186 ~ 703 | C 0.77 이하 0 ~ 1, C ≥ 1.0 44 ~ 565 | 10초 |
| 0, 8시 이후(11 ~ 30, 23 ~ 60) | 13.6 ~ 36 | 1.00 | 거의 0 | 약 770 ~ 900(전부) | 창마다 거의 전부 | 10초 |

- 새로 생긴 갈림: 풀이 찬 뒤 다른 요청은 WAS 에서 풀을 3초 기다린다. 그동안 웹 서버 작업자(event MPM 기본 150, 낡음: 2026-12-31 부터 400, §0-4)를 쥔다. 작업자 수요 ≈ 합계 rps x 3초 + 표 읽기를 쥔 연결 약 80 이다. 합계 21 rps 면 약 143 으로 150 안이고, 27 rps 면 약 161 로 넘는다. 넘으면 새 요청이 웹 서버 접수 줄에서 기다리고(부하기가 포기한 요청도 Apache 는 나중에 받아 처리해 작업자를 쓴다) 줄이 끝없이 늘어 모든 요청, 곧 러너가 보는 신청까지 10초 시간 초과(0)가 된다. 러너 필수 중단(entry_status 0, 2틱)에 걸려 장애 녹화가 안 된다. 옛 평시에서는 피크 30 rps 에서도 약 170 이라 신청 최대 7초였다(§9-4).
- 기전은 그대로 선다: 제약을 지우면 조회가 표 전체를 읽고, 조회 초당 약 6건 이상이면 코어 4개를 넘어 CPU 가 차고 풀이 찬다. 바뀐 것은 피해가 너무 커서 필수 중단에 걸리는 시각대가 생긴 것이다(KST 07 ~ 23시, 합계 27 rps 이상).

### 0-3. 강도와 시각 조건 (새 값)

- 실행기 preflight 에 상한을 더했다: `max_reads_per_min` 560(약 초당 9.3, 조회 몫 0.4 로 합계 약 23 rps, 작업자 수요가 150 에 닿는 점. 2026-12-31 작업자 400 뒤에도 값은 그대로, 까닭은 §0-4). 하한 `load_pct` 120 은 그대로. 그래서 통과 띠는 "조회 x 한 번 읽기 ≥ 4.8 코어, 조회 ≤ 분당 560" 이다. stderr 에 'reads N a minute, at most 560' 한 줄을 더 남긴다(`vmdb_executor_common.py` DDL_BODY check, `vmdb_lock_executor.py` CONTRACTS, profiles.json, controllers.json, metadata injected_fault 세 곳 일치).
- 시각별: 4시(조회 6.0/초) 하한 통과에 C ≥ 0.8, 5시(6.8) C ≥ 0.71, 6시(8.4) C ≥ 0.57 이 필요하다(dbsvr01 C 추정 0.9 ~ 1.3, §4-2). 상한은 6시 504/분으로 통과, 7시 648/분으로 거절. 6초 창의 흔들림(약 ±15 ~ 20%)으로 6시에 가끔 거절될 수 있고(안전한 쪽), 7시에 드물게 통과할 수 있다(그때 C ≤ 0.77 이면 모의상 신청 0 은 창 25개에 0 ~ 1건).
- 녹화 대기 큐 note: 장애 구간(주입 ~ cleanup, 약 12 ~ 20분)이 KST 05:40 ~ 07:00 안에 들게 집어 간다(1차 정정의 05:15 를 2차 평가 권고로 05:40 으로 옮김, 아래 k6 위상). 앞 경계는 야간 보관 배치(02:20 ~ 05:00)와 03:30 백업이 끝난 뒤, 뒤 경계는 부하기의 시각 표가 합계 27 rps 로 바뀌는 07시다(부하기는 1시간 k6 실행을 이어 돌려 경계가 정각에서 밀릴 수 있으나 07시 전 시작분은 6시 값이라 늦어지는 쪽이 안전). 녹화의 평시 앞 구간 2시간은 야간 배치와 겹치나 그것은 평시 그대로의 모습이다.
- k6 위상(2026-12-09 2차 평가 권고): entrypoint.sh 는 KST 시를 k6 1시간 반복을 시작할 때 읽는다. 77bb1be 를 14:36~14:38 KST 에 적용해 반복은 약 xx:37 에 시작한다(부하기 재시작마다 바뀐다). 그래서 05:15 ~ 약 05:37 에는 4시 값(baseline 5, browse 10, 조회 초당 6.0)이 돈다. 이때 preflight 수요는 6.0 x 약 0.8초 = 약 4.8 코어로 코어 4개의 120% 에 딱 걸려, 6초 표본(조회 평균 약 36건, 포아송 표준편차 약 6)으로 약 절반이 거절된다. 운영 하네스는 같은 사유로 두 번 실패하면 hold 로 두므로 시각 조건을 05:40 으로 옮겼다. 05:37 ~ 06:37 반복은 5시 값(조회 초당 6.8, 분당 408), 06:37 ~ 07:37 반복은 6시 값(분당 504)이다. 평가자 다시 돌림(시드 11 ~ 13)에서 R6 B11, R7 B14 는 C 0.8 ~ 1.3 모두 조회 비정상 최소 1.00, 신청 0 이 0건, 신청 최대 3.0초, R9 B18(7시 값, 분당 648)은 C 1.0 에서 신청 0 이 48 ~ 94건이라 상한이 7시 값을 가른다. 그날 loadgen 기록의 반복 시작 시각을 보고 주입한다.
- 2026-12-21 정정(위상 실측): ld-01(a99fc84) OOM 고침 뒤 부하기 저널 'starting 1h k6 run' 실측: T(civil-petition) 12-21 15:41:18, 16:41:18, 17:41:19 KST, S(civil-petition-sms) 15:41:16, 16:41:16, 17:41:17 KST. 반복마다 0~1초씩 늦어진다. 고정값으로 둔다(tb-master). F81-R 은 S 라 반복 시작은 xx:41:16 이고, 4시 값은 약 05:41:16 까지 돈다. 하한 05:40 은 그보다 약 1분 16초 이르다(시작 창 값은 바꾸지 않았다).
- 하루 창이 좁다(약 1시간 20분). preflight 가 범위 밖이면 변경 없이 거절하므로 깨진 녹화는 없다.
- 상한 560 은 절벽 바로 아래다(2026-12-09 1차 평가 다시 돌림, 시드 3 ~ 5): 조회 분당 549(R8 B15)까지 신청 최대 3.0초, 분당 576(R8 B16)에서는 C 1.3 일 때 신청 최대 5.8 ~ 9.2초로 10초 문턱 바로 아래다. 상한은 절벽(약 576)보다 약 3% 아래이고, 6초 probe 의 조회 수는 6시 평균 약 50건에 표준편차 약 5.4(약 ±11%)라 상한만으로는 절벽을 가르지 못한다. 6시(실제 분당 504, 절벽보다 약 13% 아래)에도 probe 흔들림으로 거절이 난다(안전한 쪽). 탐침은 두 번 돈다(2026-12-09 3차 평가 권고): 실행기 preflight 때 한 번, 주입 직전 arm 이 check 를 다시 돌 때 한 번(vm_executor_common.py OPERATOR_DISPATCH 의 run 이 node_call arm 을 부르고 NODE_DISPATCH 의 arm 이 check 를 다시 부른다). 둘 다 통과해야 주입된다. 평가자 몬테카를로(도착 일정 간격, 조회 30%, 45% 이항, 통계 반영 흔들림 0 ~ ±1초) 기준 두 번 통과율: 6시 값(분당 504) 0.63 ~ 0.76(한 번 0.79 ~ 0.87), 5시 값(분당 408)은 상한에 거의 안 걸리고 하한이 C 에 달려 C 0.8 이면 0.57 ~ 0.71, C 0.9 이상이면 0.84 ~ 0.99. 그래서 시도마다 약 1/4 ~ 1/3 이 주입 전에 멈출 수 있고(같은 사유 두 번이면 hold), 5시 값이 도는 약 05:40 ~ 06:25 에 주입하면 상한에 덜 걸린다. 6시 뒤 늦은 시작을 막는 실제 방어는 상한이 아니라 큐 note 의 시각 조건(장애 구간 07:00 전 끝)이다. 오르는 시각대라 k6 1시간 반복이 약 xx:37 에 시작해도 실제 부하는 시계 시각 값 이하다(안전한 쪽).
- 성공 조건 그대로: 조회 비정상 비율 ≥ 0.5, 3틱. 6시 모의에서 첫 30초 창 0.58 ~ 1.00, 다음 창부터 1.00. 30초 창 조회 최소 약 160 ~ 236 건이라 비율이 흔들리지 않는다. 회복 문턱 0.1: 평시 창별 값은 없는 번호 1% 로 옛 평시보다 작다(조회가 많아 표본이 큼).
- 필수 중단: 05 ~ 07시 모의에서 신청 0 이 0건, 신청 최대 3.0초.
- must_rule_out(achieved_rps < 2.0): 05 ~ 07시 달성 17 ~ 21 rps, 부하기 반복 버림 없음.
- 첫 실행 확인에 더함: preflight stderr 의 'reads N a minute' 값(시각별 실측), 웹 서버 작업자가 정말 150 인지(Ubuntu 기본 `mpm_event.conf`, 템플릿에 MPM 설정 없음. 낡음: 2026-12-31 부터 틀 `civil-petition/deploy/templates/web/mpm_event.conf` 의 400, §0-4), 신청 응답 최대 시간.

### 0-4. 웹 서버 작업자 400 (2026-12-31, 이 절이 §0-2, §0-3 의 작업자 150 계산을 대체한다)

배경: 사용자 결정으로 websvr01(과 T 의 web01)의 Apache `MaxRequestWorkers` 가 150 에서 400(ServerLimit 16 x ThreadsPerChild 25)으로 올랐다(testbed-services ccff579, 틀 `civil-petition/deploy/templates/web/mpm_event.conf:11-13`, 12-31 13:10 KST 두 대 반영, 경위 `~/dev/testbed-ops/create-runs/handoff/f82r-redesign.md`). 까닭은 F82-R 이다(부하기 가상 사용자 상한 합 300 이 작업자 150 보다 많았다).

피해 경로 셈(바뀐 것은 작업자 상한뿐):
- 부하기: 시나리오 둘(baseline, browse) 각 `maxVUs` 150(`civil-petition/deploy/templates/loadgen/loadgen.service:20`, `civil-petition/loadgen/script.js:29-49`), 요청 시간 제한 10초(`script.js:72`). 05:41 ~ 06:41 반복은 5시 값 baseline 6 + browse 11 = 17 rps(조회 초당 6.75), 다음 반복은 6시 값 7 + 14 = 21 rps(조회 8.4)(`entrypoint.sh:24-44`).
- 풀: WAS 마다 maxActive 40, maxWait 3초(`civil-petition/deploy/templates/was/petition-context.xml:14`, `inventory/s.json:44` db_wait_s 3). 두 풀 합 80 이 DB 안 동시 질의의 상한이라 표 읽기 하나 시간(약 80 x 0.8초 / 4 코어 = 약 16초, 10~20초)은 작업자 수와 무관하다.
- Tomcat: WAS 마다 maxThreads 200(`deploy/templates/was/server.xml:21`). 05~07시 장애 중 WAS 하나에 표 읽기 40 + 풀 기다림 (21 - 5.3) / 2 x 3초 = 약 24, 합 약 64 라 남는다.
- 프록시: ProxyPass timeout=30(`deploy/templates/web/petition-site.conf:16`), BalancerMember connectiontimeout=3 retry=30(`deploy/render.py:463-464`). 표 읽기 10~20초는 30초 아래라 Apache 는 WAS 응답을 그대로 넘긴다. mod_proxy 연결은 작업자마다 하나라 따로 막히는 상한이 없다(review-f82rd-a §2).
- 웹 작업자 수요(§0-2 식, 합계 rps x 3초 + 표 읽기를 쥔 연결 약 80): 5시 값 약 131, 6시 값 약 143. 150 일 때는 상한 바로 아래였고 400 에서는 약 33~36% 다. 어느 시각이든 상한은 부하기 가상 사용자 300 + 부하기가 포기한 뒤에도 Apache 가 쥐는 표 읽기 최대 80 = 380 이라 400 을 넘지 않는다(풀을 기다리는 요청은 3초에 끝나 부하기 10초 전에 돌아온다).
- 남는 길: event MPM 은 쉬던 keep-alive 연결을 서버 전체가 아니라 자식 프로세스(작업자 25) 단위로 닫는다(review-f82rd-a 권고 1, httpd 2.4.58 event.c). 그래서 신청 POST 가 드물게 EOF(entry_status 0)로 끝날 수 있다. 150 일 때 05~07시 수요가 상한 바로 아래였으니 400 에서는 그보다 드물다. 2틱 잇따름은 드물 것으로 보나 재지 않았다. 장애 중 로그인이 503 이면 신청이 드물어져 EOF 하나가 두 틱에 걸칠 수 있으니 첫 실행에서 entry_status 0 틱 수를 본다(§9-7).

판정: 그대로. 5xx 를 내는 곳은 전과 같이 WAS 앱이다(풀 기다림 3초 뒤 ApiExceptionHandler 의 503, 신청과 처리의 500). websvr01 은 그것을 넘겨 접근 로그에 5xx 로 남긴다. Apache 자신의 5xx(프록시 30초 초과의 502, 504)는 C 가 1.8 을 넘을 때의 길로 §9-4 그대로다. 범인 dbsvr01 의 운영자 DDL, 인과 방향(색인 지움 → 표 전체 읽기 → DB CPU 포화 → 두 풀 고갈 → 앱 503, 500 → websvr01 5xx), 정답지 채점 칸(root_cause, must_support, must_rule_out, scoring)은 그대로다. 150 일 때도 05~07시는 상한 바로 아래라 모의에서 신청 0 이 나지 않았다(§0-2 표).

바뀐 것은 작업자 수를 단정하던 문장뿐이다: 정답지 description(event MPM, 150 workers → 400 workers)과 _ko, injection_summary 의 상한 까닭("hold every web server worker" → 피해와 필수 중단을 따져 본 이른 아침 띠)과 _ko, story_ko design_notes 피해 꼴 줄, 진행 대본 entry_status 와 success `_note`, 큐 note 한 문장, 실행기 `vmdb_executor_common.py` 주석 두 곳과 시험 주석 한 곳(줄 수 그대로). 상한 `max_reads_per_min` 560 과 하한 `load_pct` 120, 시작 창 05:40 ~ 06:40 은 그대로 둔다: 400 에서 바쁜 시간(합계 27 ~ 90 rps)의 필수 중단을 다시 따지지 않았다(수요가 약 160 ~ 350 으로 자식 수가 ServerLimit 16 에 가까워져 자식 단위 닫힘이 잦을 수 있다). 해시 대상 6칸 가운데 description, injection_summary 가 바뀌어 scenario_metadata_sha256 이 바뀐다(녹화본 없음). 보고 `~/dev/testbed-ops/create-runs/handoff/f81r-wording.md`.

## 1. 요약과 비유

SMS 전용 민원 포털은 웹(websvr01), WAS 두 대(wassvr01, wassvr02), DB(dbsvr01, 4 vCPU) VM 네 대가 한 업무망에 있고 SMS 로만 관제된다. 접수번호 조회(여정 30%, 로그인 없는 공개 경로)는 `petition.receipt_no` 로 한 건을 찾는데, 그 열의 색인은 UNIQUE 제약 `petition_receipt_no_key` 가 만든 B-tree 하나뿐이다.
운영자가 dbsvr01 에 로그인해 postgres 계정으로 그 제약을 지운다. 다음 요청부터 조회마다 민원 표 약 200만 행(약 1.5GB)을 처음부터 끝까지 읽는다. 한 번에 코어 하나로 약 0.8초다. 바쁜 시간(상주 부하 21 rps 이상, 조회 초당 약 6건 이상)에는 조회가 요구하는 CPU 가 코어 4개를 넘어, 표 읽기가 쌓이고 하나에 10~20초가 걸린다. 두 WAS 의 풀(각 40)이 표 읽기를 쥔 연결로 차면 나머지 요청은 연결을 3초 기다리다 실패한다(503, 신청과 처리는 500). 같은 정의로 제약을 다시 만들 때까지 이어진다.

비유: 도서관 대출 창구가 책 번호 색인 카드함 하나로 책을 찾아 주는데, 정리하던 직원이 그 카드함을 치웠다. 사서가 책 한 권 찾을 때마다 서가 전체를 훑느라 창구 줄이 끝없이 늘고, 다른 업무(반납, 회원 가입) 손님도 같은 창구 줄에 막힌다.

## 2. 원본 사례

- **Chargebee, 2018-03-02**, 상태 페이지 사후 보고 "Resolved" 사고, [공식](https://status.chargebee.com/incidents/pffpjnwyr92p). 자료 문서 `ref-real-world-incidents.md` 에 이미 있다(237 줄 근처 표, 이 시나리오에서 바꾸지 않음). 2026-11-27 원문을 다시 읽어 확인한 사실만 적는다.
  - 배포 중 할 일 하나가 "remove a unique constraint in a table whose column we are deprecating" 였고, 그 제약이 그 표의 색인 구실도 했다.
  - "the database CPU hit 100% causing the requests to pile up and timeout". 첫 오류 05:07 UTC, 05:17~05:26 UTC 앱 전체 9분 다운, 첫 오류부터 정상까지 19분.
  - 되돌리기: 색인을 되살리려면 메타 잠금이 필요했으나 질의가 도는 동안 얻지 못해, 백엔드 작업을 멈춰도 안 되자 서비스를 내리고 색인을 다시 더함.
  - 원인: "we failed to measure the impact of the queries on this table". DB 엔진, 실행 주체(사람인지 마이그레이션 도구인지), 탐지 경로는 적혀 있지 않다.
- 보조 근거(같은 '사람 손 DDL' 꼴, 원본으로 쓰지 않음): Vapi 2024-10-02(자료 문서에 있음, F33-P 원본) "Human error on our end led us to being index-less on our biggest table", DB CPU 100%, API 시간 초과.

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | 배포 작업으로 폐기 예정 열의 유일 제약을 지움(누가 어떤 도구로 쳤는지 불명) | 운영자 sysop 이 dbsvr01 에 로그인해 `sudo -u postgres psql -c 'ALTER TABLE petition DROP CONSTRAINT petition_receipt_no_key'` |
| 원인이 된 결함 | 그 유일 제약이 그 표의 색인 구실을 하고 있었음(질의 영향을 재지 않음) | 같음. 접수번호 열의 색인은 그 제약의 것 하나뿐 |
| 전파 경로 | 질의가 색인을 잃음 → DB CPU 100% → 요청이 쌓여 시간 초과 | 조회가 표 전체 읽기 → DB CPU 100% → 표 읽기가 쌓여 두 WAS 풀 고갈 → 나머지 요청 3초 대기 실패 |
| 사용자 증상 | 앱 전체 다운 9분, 오류 19분 | 접수번호 조회 거의 전부 실패(10초 시간 초과나 503), 그 밖 기능 대부분 503, 500 |
| 원인 쪽 상태 | DB 는 살아 있고 CPU 100% | 같음. dbsvr01 은 보고와 핑을 이어 가고 CPU 를 postgres 백엔드가 씀 |
| 탐지된 경로 | 적혀 있지 않음 | 웹, WAS 접근 로그 5xx, WAS 풀 고갈 ERROR 와 조회 경로 느린 요청 WARN, dbsvr01 CPU 와 부하 평균, 연결 수, auth.log 의 운영자 psql 줄 |
| 완화와 복구 | 색인을 다시 더함(잠금을 못 얻어 서비스를 내림) | 운영자가 같은 정의로 제약을 다시 만듦. ACCESS EXCLUSIVE 를 얻기까지 진행 중 표 읽기를 기다려 수 초~십수 초 더 막힘(104 docker 포화 중 6초) |

기전 확인: "색인 구실을 하던 유일 제약을 지움 → 고빈도 질의가 표 전체를 읽음 → DB CPU 100% → 요청이 쌓여 시간 초과" 고리가 같다. 다른 점은 둘이고 기전을 바꾸지 않는다. ① 계기의 주체: 원본은 '배포 중 할 일' 로만 적혀 사람 손인지 도구인지 모른다. 카드는 운영자 손 변경을 요구하고, 사람 손 DDL 은 보조 근거(Vapi)가 있다. 재구성은 운영자 경로(설계 §6-2 Q35)로 쳐서 auth.log 에 원인 흔적을 남긴다. ② 열이 폐기 예정이라는 사정: 재구성의 접수번호 열은 폐기 예정이 아니다. 왜 지웠는지는 원본에도 관제 데이터에도 없는 의도라 정답에 요구하지 않는다(beyond_data).

## 3. 숫자 근거 (2026-11-27, `scenario-stats.py`, 정식 + 후보)

- 이번 실행에서 다른 점(공통 지시): 후보는 사용자와 정한 카드라 넓게 뽑기를 하지 않는다. 숫자는 상한 확인용이다.
- 서비스: 설계 GT0 결정 3 (다)와 S 결정 4(T 와 S 한 몫, v4 시작 뒤 생성분만 세어 1:1:1:1). 민원 3(F72-P, F80-P, F72-H) → 4. `scenario-stats.py` 는 civil-petition 2, civil-petition-sms 1 → 2 로 따로 센다(결정 4 의 한 몫과 'v4 시작 뒤' 구간은 모른다). 사용자가 이 두 테스트베드 카드 10장을 정했으므로 서비스 균형으로 막지 않는다.
- 묶음(합계 121 → 122, 20% = 24.4): **F 4 → 5(4%)**. 가장 많은 J 21(17%), D 17(14%). 주 묶음 F(느린 쿼리), 보조 없음. 계기는 스키마 변경(DDL)이지만 설정값 배포가 아니라 G 가 아니고(F33-R, F33-P 와 같은 판정), CPU 가 찬 것은 같은 질의의 읽는 행 수가 늘어서라 A 가 아니며, 잠금 대기가 아니라 D 가 아니고, 의도한 DB 의 의도한 제약을 지웠으니 P 가 아니다.
- 정답 위치: **DB 테이블(민원) 0 → 1**(§2-1 'DB 테이블(<무엇>)' 꼴). 가장 많은 노드, 디스크 11(9%), 은행 이체 서비스 11(9%). 결제 경로 14/122(11.5%, 이 후보는 무관).
- 단순 규칙 적중률(`--candidate F81-R`): 판정 **보류**(v4 세트 9건 < 20건, 통과로 본다). 변경 원인 몫 3/8 → 3/9(33.3%, 하한 30% 위, F 는 장부 '변경 계기' 아니오라 몫이 준다). 규칙 1, 2, 6 적중률 37.5% → 33.3%, 정밀 100% 그대로(미끼와 함께 75%). 규칙 5 적중률 37.5% → 44.4%.
- ID: 기전은 F33-R(food MySQL dispatches 색인을 마이그레이션이 지움)의 재발형(R)이지만 F33 의 R, P, H 가 다 쓰였다. 그래서 새 사례군 F81 의 첫 R 로 둔다(F80-P 는 F80 에 P 가 비어 있어 그 변형으로 둔 선례). F33-R 과 다른 축: DB 엔진(VM 위 PostgreSQL), 계기(운영자 손 DDL, 유일 제약), 관측(SMS 데이터뿐, 질의는 안 보임). 병렬로 설계 중인 다른 카드가 같은 F81 을 고르면 지휘 세션이 하나를 다음 번호로 옮긴다(사람이 정할 것).
- 왜 이 후보인가: 사용자와 정한 카드. 앞서 막힌 "DB 서버의 별도 작업이 CPU 를 다 씀" 은 리눅스가 CPU 를 고르게 나눠 앱 질의가 몇 ms 만 느려졌다. 여기서는 **앱 자신의 질의가 CPU 를 쓰므로** 공정 분배가 피해를 막지 않는다(§9-1). 겉 증상(포털 전면 5xx, DB 서버가 원인)이 F80-P 와 같아 관제 AI 가 CPU 와 메모리, 오류 꼴(풀 대기 대 연결 거부), 운영자 줄을 읽어야 가른다.

## 4. 인과 사슬 (코드와 인프라 위치)

### 4-1. 사슬

1. 계기(dbsvr01): 실행기(opsjob, 상시 관리 연결 192.168.133.31)가 preflight 부하 검사(§9-2)를 통과시키고 제약 정의를 카탈로그에서 읽어 가드를 먼저 건다. 이어 러너가 운영자 단말(192.168.122.21, S 관리망에서 192.168.133.5)에서 sysop 으로 새 ssh 로그인(pty)을 열고 `sudo -u postgres psql -X -d petition -c 'ALTER TABLE petition DROP CONSTRAINT petition_receipt_no_key'` 를 친다(`scripts/scenarios/profiles/vmdb_lock_executor.py:43-52` CONTRACTS["F81-R"], `vmdb_executor_common.py` DDL_BODY).
2. 스키마: `civil-petition/db/schema.sql:27` `receipt_no varchar(20) NOT NULL UNIQUE` 가 유일 제약 `petition_receipt_no_key` 와 그 색인을 만든다. 같은 열의 다른 색인은 없다(보관 표의 `petition_archive_receipt_idx` 는 다른 표).
3. 질의: `PetitionRepository.java:48-53` findByReceipt `... FROM petition p JOIN department d ON d.dept_id = p.dept_id WHERE p.receipt_no = ?`. 경로 `PortalController.java:74-81` GET /api/petitions/{receiptNo}(로그인 없음). 부하기 `loadgen/script.js:186-192` lookup(시간 제한 10초), 여정 30%(`script.js:273-282`).
4. 계획 바뀜(104 docker 실측, §4-2): 색인 조회 0.6ms → 병렬 순차 읽기(작업자 2) 344~364ms, 직렬 802ms, 버퍼 188,903 쪽(표 전체).
5. CPU: 조회 수요 = 초당 조회 × 한 번의 CPU. 상주 부하(`loadgen/entrypoint.sh:24-39` KST 시각별 rps: 0시 11, 4시 5, 10시 18, 11시 21, 12시 24, 14시 28, 15~17시 30, 21시 21, 22시 18)의 30%. 21 rps 이상이면 초당 약 6.3건 × 약 0.77~1.3 CPU초 = 4.9~8.2 코어 > 4(§9-1).
6. 풀: `civil-petition/deploy/templates/was/petition-context.xml:9-15` minIdle 5, maxActive 40, maxWait 3초, PgJDBC connectTimeout, loginTimeout 3초, socketTimeout 없음. 표 읽기가 쌓이면 연결을 10~20초 쥐고(부하기가 10초에 포기해도 질의는 끝까지 돈다) 풀이 찬다. 나머지 요청은 3초 뒤 'Timeout: Pool empty. Unable to fetch a connection in 3 seconds' → `ApiExceptionHandler.java:23-26` 503(신청과 처리는 @Transactional 이 연결을 못 열어 500).
7. 느린 요청 줄: `SlowRequestFilter.java:17-30` 3초 넘은 요청은 끝날 때 WARN `slow request method=GET uri=/petition/api/petitions/CP... status=200 took_ms=...`. 풀 대기 실패는 약 3초라 경계에 걸쳐 WARN 이 될 수도 있다(11-26 S 풀 고갈 때 실제로 WARN 1,033 줄).
8. 웹: websvr01 Apache(event MPM, Ubuntu 기본 작업자 150(낡음: 2026-12-31 부터 400, §0-4), 프록시 시간 제한 30초)가 WAS 응답을 그대로 돌려준다. 접근 로그 감시 패턴 `" 5[0-9][0-9] ` 이 5xx 를 잡는다.
9. 영향받지 않는 것: dbsvr01 자체(보고, 핑), 메모리 사용량, PostgreSQL 프로세스(죽지 않음). 표 heap(약 1,476MB)이 shared_buffers 2GB 의 1/4 보다 커서 순차 읽기는 링 버퍼(256KB)를 쓰고 페이지는 대부분 OS 페이지 캐시(dbsvr01 cached 약 7GB)에서 온다. 그래서 읽기마다 커널 복사 비용이 더해져 한 번 비용이 공유 버퍼 적중보다 크다(피해가 커지는 쪽). 디스크 읽기는 거의 없을 것으로 보고 첫 실행에서 디스크 IO 계열로 본다.

### 4-2. 로컬 측정 (2026-11-27, 104 docker, 원칙 3 의 실측이 아니라 비용 계산 근거)

`postgres:16`(16.14) 컨테이너 `--cpus=4 --memory=8g`, 설정은 `civil-petition/deploy/templates/db/tuning.conf` 와 같은 값, 저장소 `schema.sql` 과 `seed.sql`(200만) 그대로, VACUUM ANALYZE, pg_prewarm. 기록 `/home/sjbang/tmp/claude-1008/-home-sjbang-dev-lucida-next/ee261603-595a-4ca8-a253-3a4bd5d2bb18/scratchpad/c9/`(bench-restore.log, lookup.sql). 측정 때 104 는 1분 부하 평균 47(64 스레드)로 바빴다.

| 측정 | 값 |
|---|---|
| 표 크기 | petition heap 1,476 MB(188,903 쪽, 2,000,155 행), petition_receipt_no_key 108 MB |
| 조회(색인 있음) | 0.612 ms |
| `ALTER TABLE petition DROP CONSTRAINT petition_receipt_no_key` | 0.18초 |
| 조회(색인 없음) 병렬(작업자 2) | 344~364 ms, 버퍼 188,903 쪽 |
| 조회(색인 없음) 직렬 | 802 ms |
| pgbench 16 연결 포화 처리량 | 초당 5.24건(평균 지연 3,055 ms) → 한 번 약 0.76 CPU초 |
| 포화(40 연결) 중 `ALTER TABLE ... ADD CONSTRAINT ... UNIQUE (receipt_no)` | 6.0초, 그동안 처리량 초당 3~8건, 끝난 뒤 초당 14,600건 |
| 야간 통계 배치 SQL(BatchService.refreshStats, 표 전체를 읽는 같은 꼴) | 로컬 3.18~3.34초 대 dbsvr01 3.85, 5.43초(119 WAS 느린 요청 WARN 의 took_ms, 11-25, 11-26 01:10 KST), T db01 3.6~4.9초 |

dbsvr01 의 한 번 비용 추정: 통계 배치의 비(1.15~1.65)를 곱해 약 0.9~1.3 CPU초(로컬 0.77 보다 크다). 배치 시각에 디스크 읽기가 섞였다면 비가 부풀었을 수 있어 아래 모의는 0.55~1.8 을 모두 돌렸다. 실기 값은 실행기 preflight 가 실행마다 잰다(§9-2).

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): dbsvr01 SMS 서버 대상 번호 `ef2e9ef9-936c-4a8e-afc8-b4e1a19b715d`(target_kind `node`, `civil-petition/deploy/inventory/s.targets.json`). 결함은 PostgreSQL 민원 표의 사라진 유일 제약(색인)이고, S 에는 DB 대상이 없어 그 표를 품은 서버가 대상이다. 장부 정답 위치는 DB 테이블(민원).
- 계기(`trigger_target_id`): 비움. 계기(운영자 DDL)와 결함이 같은 곳(dbsvr01 의 DB)이다.
- 원칙 6: CPU 를 쓴 PostgreSQL 백엔드, 오류를 낸 WAS 와 웹은 피해자다. 앱 질의와 부하는 평시 그대로이고 바뀐 것은 질의가 기대던 색인이다(C 를 낸 B 가 아니라 B 를 바꾼 A). 원본도 질의가 아니라 제약 제거를 원인으로 적었다(같은 층위).
- 채점: 입도 `node`, accept `dbsvr01`, 서버 대상 번호, dbsvr01 CPU 대상 `1b3e4ab0-cf06-4ec6-838d-6a874d37764f`, auth.log 감시 `fb2b26aa-3056-4c45-a0c9-eea0d766271e`(원인 흔적 자리), PostgreSQL 로그 감시 `0fb375aa-e758-4101-a680-6cfb43b719a1`(DB 를 짚은 답). partial: wassvr01, wassvr02, websvr01 의 이름과 대상 번호(증상 서버만 본 답).
- 채점 판별력 한계: F80-P 와 같이 정답과 CPU 가 찬 곳이 같은 서버라, "DB 서버 과부하" 로만 짚은 답도 node 입도에서 만점이다. 원인 설명(운영자 DDL, 색인 상실)까지 가르려면 근거 설명을 보는 채점이 필요하다.
- 원칙 5: 정답 "dbsvr01 에서 운영자가 DB 스키마(유일 제약)를 바꾼 뒤 DB CPU 가 차 포털이 실패" 는 관제 데이터(auth.log 감시의 psql 줄, CPU, 부하, postgres 프로세스, 연결 수, 조회 경로만 느린 요청 줄)로 낼 수 있다. 어느 질의가 왜 표 전체를 읽는지(SQL, 계획)는 DPM 이 없고 PostgreSQL 의 DDL, 느린 문장 줄이 LOG 수준이라 119 에 없어 `beyond_data` 로 옮겼다.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 기대(합격 조건 아님) |
|---|---|---|
| 감지(lucida-next) | 지금 이 도메인에서 이벤트가 되는 것은 지표 이상(stream-anomaly)뿐이다(공통 지시의 119 사실). 후보: dbsvr01 `sms.cpu.utilization`(평시 0.3~1.3% → 약 100%), `sms.cpu.load_average_1m`(0.0x → 수십), `sms.netstat.established_count`(16~20 → 약 95). 셋 다 dbsvr01 에 `.bands` 계열이 있다(11-27 조회). 켜진 알람 정책 'CPU 사용률' 의 문턱을 넘는지는 정책 값에 달림 | 이벤트, 이벤트 클러스터, 인시던트는 기대로만 적는다. 로그 감시 줄(auth.log WARN, 앱 ERROR, WARN)과 프로세스별 CPU 는 이벤트가 되지 않는다(§11) |
| 피해 판정(러너) | 상주 부하(loadgen VM, domain civil-petition-sms) 요약의 접수번호 조회 비정상 비율 ≥ 0.5, 3틱(§9-3) | 평시 조회 약 0.01(없는 번호 1% 고정, 30초 창 최대 약 0.055). 장애 중 모의 1.00 |
| RCA(합격 기준) | §7 의 SRE 길: 사용자 피해 줄 → WAS 의 조회 경로 느린 요청과 풀 고갈 → dbsvr01 CPU 100% 와 부하 → postgres 백엔드와 연결 수 → auth.log 의 운영자 psql DDL 줄 | 각 단계 평시 데이터가 119 에 있음을 조회로 확인(§7) |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

알람과 AI 설정과 상관없이 119 에 쌓인 데이터만으로 간다. 장애 때 모양은 모두 "시험 실행에서 확인"(흔적 표 실측 전)이다. 평시 값은 2026-11-27 KST 조회(옛 평시. 2026-12-09 새 평시 값은 §0-1, 장애 때 모양의 CPU, 부하 평균 기대는 그대로). 로그 감시 7일은 S 시험 구간 둘(11-26 09:00~12:30 KST 풀 고갈, 11-27 20:55 KST 이후 F80-P 실행)을 뺀 값이다.

| 단계 | 질문 | 어느 표, 칸, 대상 번호 | 평시 값(119 실조회) | 장애 때 모양 |
|---|---|---|---|---|
| 1 | 사용자가 실패하나 | CH `lucida.lucida_logs_local`(`event_source='log_monitor'`), websvr01 접근 로그 감시 `d4394f56-01ae-48fe-a0e5-25d6c308db36`(패턴 `" 5[0-9][0-9] `), Tomcat 접근 로그 `86fc8dcd-5b23-4ece-8c0c-8bfcada414e0`, `0c4c7c2b-506a-4c1a-9368-23dc40e18120` | 7일 websvr01 5xx 6줄, Tomcat 5xx 0줄 | 시험 실행에서 확인. 기대(모의): 30초에 503, 500 약 100~400줄 |
| 2 | 어디서, 어떻게 실패하나 | wassvr01 앱 로그 `d2063720-6a36-4452-b3d5-64a2d2167207`, wassvr02 앱 로그 `c97d51e4-d004-407c-bc55-31b3aaf45c92`(ERROR ` ERROR |Exception`, WARN ` WARN `) | 7일 두 서버 ERROR 0줄, 'Pool empty' 0줄, 느린 요청 WARN 5줄(모두 야간 배치 `/petition/admin/batch/stats`, `/archive`, 01:10, 02:22 KST) | 시험 실행에서 확인. 기대: 'Timeout: Pool empty. Unable to fetch a connection in 3 seconds' ERROR(로그인, 목록, 검색 등), 'Could not open JDBC Connection for transaction'(신청, 처리), 그리고 `uri=/petition/api/petitions/CP...` 만 `status=200 took_ms=10000` 이상인 느린 요청 WARN(조회 경로만 오래 걸려 끝남). 11-26 09:29~11:51 KST S 풀 고갈(원인 미확인, 10초 설정)에서 같은 꼴 줄이 실제로 왔다(ERROR 2,889 / WARN 1,033, 1시간) |
| 3 | DB 서버가 죽었나, 바쁜가 | VM `sms.cpu.utilization`, `sms.cpu.user_utilization`, `sms.cpu.load_average_1m`(dbsvr01 CPU 대상 `1b3e4ab0-cf06-4ec6-838d-6a874d37764f`), `sms.server.icmp_status`(서버 `ef2e9ef9-...`), `sms.cpu.steal_utilization` | 24시간(11-26 20:30 ~ 11-27 20:30 KST): CPU 0.31~1.32%(중앙 0.71), user 0.18~0.95%, 1분 부하 0.00~0.36, steal 최대 0.02%, 논리 코어 4, ICMP 1 | 시험 실행에서 확인. 기대: CPU 약 100%(user 가 대부분), 부하 평균 수십, ICMP 1 과 보고 이어짐 |
| 4 | 무엇이 CPU 를 쓰나, 누가 DB 에 붙나 | CH `lucida.process_snapshot`(host_name 192.168.131.31, name, user, cpu_pct, state), VM `sms.process.cpu_utilization`; CH `lucida.host_connections`(local_port 5432, remote_port 5432), VM `sms.netstat.established_count`(`cde238a9-e0dd-46c0-970e-4cac780eba04`) | 1시간(11-27 19:30~20:30 KST, 약 25 rps): postgres 16개(60 표본 960행), cpu_pct 최대 1.88, 평균 0.20, 그 밖 최대 lucida-agent 0.48. 연결: dbsvr01 쪽 direction='in' postgres 5432 ESTABLISHED 행을 remote_addr(WAS)별로 세면 표본마다 5(WAS 쪽 java 행은 표본당 1행으로만 보여 연결 수를 세는 자리로 쓰지 않는다). ESTABLISHED 16~20 | 시험 실행에서 확인. 기대: postgres 행이 WAS 연결만큼 늘고(최대 약 16 + 80) 다수가 state R, cpu_pct 큼. 그 밖 프로세스 CPU 평시 그대로. dbsvr01 쪽 in 행의 WAS 주소별 수 5 → 약 40 |
| 5 | 무엇이 바뀌었나 | dbsvr01 auth.log 감시 `fb2b26aa-3056-4c45-a0c9-eea0d766271e`(파일 /var/log/auth.log, WARN 패턴 `sudo:.*COMMAND`) | 7일 WARN 674줄(CRON root 세션 약 600, 운영자 세션 sudo: `systemctl status postgresql@16-main`, `tail -n 20 .../postgresql-16-main.log` 각 12 등). 30일 psql sudo 줄은 11-27 09:23~13:26 KST 유지보수의 줄(읽기 전용 count, `ANALYZE petition;` 등)이고, DDL(ALTER, DROP, CREATE) 줄은 0 | 시험 실행에서 확인. 기대: 장애 시작 수십 초 앞에 운영자 sysop 이 postgres 계정으로 친 ALTER TABLE petition DROP CONSTRAINT petition_receipt_no_key 를 담은 sudo COMMAND 줄(WARN). 실제 sudo 는 공백 든 인자를 따옴표로 감싸 적을 수 있고 TTY 칸도 달라질 수 있어 줄의 정확한 꼴은 첫 실행에서 확인한다. 운영자 세션 열림 줄은 `USER=postgres` 라 'session opened for user root' 패턴에 안 걸린다 |
| (닿지 않음) | DB 안에서 무엇이 느린가 | PostgreSQL 로그 감시 `0fb375aa-e758-4101-a680-6cfb43b719a1`(ERROR, FATAL|PANIC, WARNING) | 시험 구간 밖 7일 0줄 | `log_statement='ddl'` 의 'LOG: statement: ALTER TABLE ...' 와 `log_min_duration_statement=1000` 의 'LOG: duration: ... statement: SELECT ... receipt_no ...' 는 LOG 수준이라 감시 패턴에 안 맞아 119 에 안 간다(§11 보강 후보). 잠금 대기 줄도 LOG 다 |

조회 근거(모두 분할 칸과 시각 범위를 건 읽기 전용, 104 의 readonly=2 사본 `q.sh` 과 VictoriaMetrics query_range):

```
-- 단계 1, 2, 5: S 로그 감시 줄 수(7일, 시험 구간 둘 뺌)
SELECT target_id, severity_text, count() c, countIf(body LIKE '%slow request%') slow, countIf(body LIKE '%Pool empty%') pool
FROM lucida.lucida_logs_local WHERE timestamp_date >= today()-7 AND timestamp > now() - INTERVAL 7 DAY AND event_source='log_monitor'
  AND host_name LIKE '192.168.131.%'
  AND NOT (timestamp + INTERVAL 9 HOUR BETWEEN toDateTime('2026-11-26 09:00:00') AND toDateTime('2026-11-26 12:30:00'))
  AND NOT (timestamp + INTERVAL 9 HOUR >= toDateTime('2026-11-27 20:55:00')) GROUP BY 1,2
-- 단계 2: 느린 요청 WARN 의 경로와 시간(10일)
SELECT host_name, timestamp + INTERVAL 9 HOUR kst, extract(body,'uri=([^ ]+)') u, extract(body,'took_ms=([0-9]+)') ms FROM lucida.lucida_logs_local
WHERE timestamp_date >= today()-10 AND timestamp > now() - INTERVAL 10 DAY AND event_source='log_monitor' AND body LIKE '%slow request%admin/batch%'
-- 단계 5: auth.log 감시 줄의 꼴(7일), psql sudo 줄(30일)
SELECT severity_text, replaceRegexpAll(substring(body,17,200),'[0-9]+','N') b, count() c FROM lucida.lucida_logs_local
WHERE timestamp_date >= today()-7 AND timestamp > now() - INTERVAL 7 DAY AND event_source='log_monitor' AND target_id='fb2b26aa-3056-4c45-a0c9-eea0d766271e' GROUP BY 1,2
SELECT host_name, timestamp + INTERVAL 9 HOUR kst, substring(body, position(body,'COMMAND='), 140) FROM lucida.lucida_logs_local
WHERE timestamp_date >= today()-30 AND timestamp > now() - INTERVAL 30 DAY AND event_source='log_monitor' AND body LIKE '%COMMAND=%psql%'
-- 단계 4: 프로세스 표본, 연결 표본(1시간, 11-27 10:30~11:30 UTC)
SELECT name, user, count(), uniqExact(ts), max(cpu_pct), avg(cpu_pct) FROM lucida.process_snapshot
WHERE ts > toDateTime('2026-11-27 10:30:00') AND ts < toDateTime('2026-11-27 11:30:00') AND host_name='192.168.131.31' GROUP BY 1,2
SELECT host_name, direction, process, state, remote_addr, count(), uniqExact(timestamp) FROM lucida.host_connections
WHERE timestamp > toDateTime('2026-11-27 10:30:00') AND timestamp < toDateTime('2026-11-27 11:30:00') AND host_name LIKE '192.168.131.%'
  AND (local_port=5432 OR remote_port=5432) GROUP BY 1,2,3,4,5
-- 단계 3, 4: VictoriaMetrics query_range {host_name="192.168.131.31"} sms.cpu.utilization, sms.cpu.user_utilization, sms.cpu.load_average_1m,
--   sms.cpu.steal_utilization, sms.cpu.logical_core, sms.netstat.established_count, 끝 2026-11-27T11:30Z, 24시간, step 300
```

표본 데이터 여부: 1~5 단계는 전수 원천(로그 감시 줄, 60초 프로세스 표본의 전체 목록, 30초 연결 표본, SMS 지표)이다. 트레이스, APM, DPM, NMS, syslog 전달은 S 에 없다.

## 8. 관측 근거 요약과 감별

- must_support(정답지 6개): auth.log 감시의 운영자 psql DDL 줄, CPU 약 100% 와 부하 평균, postgres 백엔드 CPU 와 dbsvr01 이 받은 5432 연결(WAS 주소별) 증가, 조회 경로만 status 200 으로 오래 걸린 느린 요청 WARN, 풀 고갈 ERROR, 접근 로그 5xx.
- must_rule_out(정답지 5개): DB 서버의 다른 작업이 CPU 를 씀(앞서 막힌 카드의 꼴, 프로세스 표본에 다른 프로세스 없음), 부하 급증(조회 경로만 느림, 웹 NIC 와 WAS CPU 평시 대역), DB 다운이나 망 단절(ICMP 1, 오류가 풀 대기 시간 초과), 잠금 대기(CPU 가 차 있음), WAS 배포나 설정 변경(java pid 그대로, 운영자 줄은 dbsvr01 psql).
- contrast_with: F33-R(같은 기전, MySQL, 마이그레이션, 질의가 보임), F33-P(색인 교체 실수, commerce PostgreSQL), F80-P(같은 서버가 원인, 메모리, 즉시 연결 거부), F72-P(같은 포털 전면 5xx 와 운영자 sudo 줄, 라우터, 즉시 거부).
- F80-P 와 가르는 관측: F80-P 는 메모리 급등과 python3 작업 프로세스, 커널 OOM 줄, postgres 사라짐, 오류가 몇 ms 안의 연결 거부다. F81-R 은 메모리 평시 그대로, CPU 100%, postgres 가 늘어 일하고, 오류가 3초 풀 대기와 10초 넘는 조회다.
- 러너 배제 조건: 상주 부하가 끊김(achieved_rps < 2.0).
- 미끼와의 관계: S 에도 U7 미끼(운영자 경로의 WAR 재배포, 웹 설정 재적용)와 평시 운영자 세션(30~90분마다, db 는 `systemctl status`, `tail` 로그)이 섞인다. 미끼와 평시 세션은 dbsvr01 에서 psql 을 치지 않으므로 "운영자 로그인 = 원인" 지름길은 막히고, 원인은 줄 내용(psql DDL)으로만 선다.
- 단순 규칙 쪽 메모: 이 시나리오는 장부상 변경 원인 묶음이 아니다(F, 변경 계기 아니오). 실제 계기는 운영자 변경이라 "장애 앞 운영자 줄 = 원인" 규칙에는 맞는다(F72-P 와 같은 쪽).

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유: 서비스 자신이 CPU 를 쓴다

(아래 표와 모의는 옛 평시(12-09 이전, baseline 만) 기준이다. 기전 설명은 그대로 맞고, 시각별 수치와 모의는 §0-2 가 대체한다.)

- 앞서 막힌 카드("DB 서버의 별도 작업이 CPU 를 다 씀")는 별도 프로세스 몇 개가 CPU 를 먹어도 CFS 가 앱 백엔드에 공정한 몫을 주어 몇 ms ~ 수십 ms 만 느려졌다. 여기서는 CPU 를 쓰는 것이 앱의 조회 질의 그 자체다. 조회가 요구하는 총 CPU(초당 조회 λ × 한 번 C)가 코어 4개를 넘으면 처리량은 초당 4/C 건에 묶이고 남는 조회가 쌓인다. 공정 분배는 쌓인 조회를 고르게 느리게 할 뿐 줄여 주지 않는다.
- 한도가 찬다: 쌓인 조회가 연결을 쥐어 두 풀(각 40)이 찬다. 읽기 상한(socketTimeout)이 없어 부하기가 10초에 포기해도 질의는 끝까지 돈다. 풀이 찬 뒤 다른 요청은 maxWait 3초 뒤 실패한다.
- 계산(λ = 0.3 × R, 처리 가능 4/C):

| KST 시각 | 상주 rps R | 초당 조회 λ | C=0.77 수요(코어) | C=1.0 | C=1.3 |
|---|---|---|---|---|---|
| 4시 | 5 | 1.5 | 1.2 | 1.5 | 2.0 |
| 9시, 23시 | 14 | 4.2 | 3.2 | 4.2 | 5.5 |
| 10시, 22시 | 18 | 5.4 | 4.2 | 5.4 | 7.0 |
| 11시, 21시 | 21 | 6.3 | 4.9 | 6.3 | 8.2 |
| 13시, 19시 | 26 | 7.8 | 6.0 | 7.8 | 10.1 |
| 15~17시 | 30 | 9.0 | 6.9 | 9.0 | 11.7 |

- 모의(`/home/sjbang/tmp/claude-1008/-home-sjbang-dev-lucida-next/ee261603-595a-4ca8-a253-3a4bd5d2bb18/scratchpad/c9sim/sim.py`, `sweep.py`): 10ms 간격, DB 4코어 처리기 공유, WAS 두 대 풀 각 40(FIFO, maxWait 3초), 웹 서버 작업자 150(WAS 응답까지 쥠, 부하기가 포기해도 쥠), 부하기 constant-arrival(시간 제한 10초, maxVUs 150, 넘치면 반복을 버림), 여정 비중 그대로, 주입 60초부터 900초까지, 씨앗 둘. 결과(주입 120초 뒤부터 30초 창):

| R | C | 조회 비정상 비율 최소 | 30초 창 5xx 평균 | 30초 창 10초 시간 초과(0) 평균 | 30초 창 3초 이상 요청 평균 | 신청 0 | 신청 최대 시간 |
|---|---|---|---|---|---|---|---|
| 14 | 0.77 | 0.00 | 0 | 0 | 1~2 | 0 | - |
| 14 | 1.0 | 0.94~1.00 | 17~34 | 119~120 | 20~37 | 0 | 3.0초 |
| 18 | 0.77 | 0.00~1.00(씨앗에 따라) | 20~35 | 143~155 | 34~42 | 0 | 3.0초 |
| 18 | 1.0 | 1.00 | 142~153 | 119~120 | 157~171 | 0 | 3.0초 |
| 21 | 0.55 | 0.00 | 0 | 0 | 2~4 | 0 | - |
| 21 | 0.77 | 1.00 | 110~124 | 154~155 | 126~143 | 0 | 3.0초 |
| 21 | 1.3 | 1.00 | 327~330 | 91~92 | 348~352 | 0 | 3.0초 |
| 24 | 0.77 | 1.00 | 201~208 | 155 | 237~242 | 0 | 3.2초 |
| 30 | 0.55 | 1.00 | 149~160 | 216 | 348~372 | 0 | 4.4초 |
| 30 | 0.77 | 1.00 | 287~294 | 155 | 613~618 | 0 | 5.3초 |
| 30 | 1.8 | 1.00 | 509~518 | 67 | 664~666 | 0 | 7.0초 |

  - 문턱은 날카롭다: λC 가 코어 4개의 약 1.05배면 씨앗에 따라 갈리고(R 18, C 0.77), 1.2배 이상이면 모든 씨앗에서 조회 비정상 비율이 1.00 이다. 그래서 실행기 preflight 문턱을 120% 로 둔다(§9-2).
  - 30 rps 에서 부하기 반복 버림이 30초 창에 약 30~170 생긴다(VU 150 이 시간 초과 요청으로 참). 그래도 30초 창 요청이 약 770~820(약 26 rps)이라 배제 조건(< 2.0)에 닿지 않는다.

### 9-2. 강도 조건: 한가한 시간에는 주입하지 않는다

- 저점(4시 5 rps)에는 수요가 코어 1.2~2.0개라 표 읽기가 쌓이지 않고 조회가 0.35~0.8초 걸릴 뿐이다(5xx 0, 3초 WARN 0). 그대로 녹화하면 피해가 없다(원칙 9 위반).
- 동반 부하로 rps 를 올리는 길은 쓰지 않았다: 진입 트래픽이 평시의 두 배가 되면 "부하 급증" 이 두 번째 원인 후보가 되고(웹 NIC, WAS CPU 에 보임), 원본(평소 트래픽에서 CPU 100%)과도 다르다.
- 대신 실행기 preflight 가 실행마다 dbsvr01 에서 잰다: ① 그 색인을 탄 조회 수(`pg_stat_user_indexes.idx_scan`)의 약 6초 증가분 → 초당 조회 ② 직렬 표 전체 읽기 한 번(`max_parallel_workers_per_gather=0`, 색인 계획 끔, 색인 첫 열 비교)의 시간 → C ③ 둘의 곱이 `nproc × load_pct(120)%` 이상일 때만 통과. 결과는 stderr 한 줄('reads N in M ms, one scan S ms, demand D of E milli-cores')로 러너 기록에 남는다. 104 docker 로 실제 PostgreSQL 에 돌려 확인: 초당 약 5건에서 3,851 대 4,800 으로 거절, 초당 약 15건에서 12,094 대 4,800 으로 통과.
- 이 검사가 남기는 것: 실행기 psql 한 번(postgres 계정, 0.8~1.3초 CPU 한 코어)과 6초 대기. 실행기 호출을 10초 안에 끝내는 규칙(설계 §6-2 표본 줄)을 지킨다. 느린 문장 줄(LOG)이 dbsvr01 로컬 서버 로그에 남을 수 있으나 119 에 가지 않는다.
- (옛 평시 계산, 2026-12-09 부터는 §0-3 이 대체) 결과적으로 preflight 가 통과시키는 시각은 상주 부하 약 21 rps 이상, KST 약 11~21시다(C 가 1.3 이면 9시부터). 다만 측정 창 6초와 PostgreSQL 통계 반영 지연(유휴 백엔드는 최대 약 10초 뒤 반영)으로 측정값이 약 ±20% 흔들리고, 120% 문턱이 모의의 갈림 경계(약 1.05배)에 가깝다. 그래서 문턱은 그대로 두고 녹화 대기 큐 note 의 집어 갈 시각을 KST 13~19시(26 rps 이상, 수요 1.5배 이상)로 좁혔다. 피크 30 rps 에서도 신청 최대 7초라 필수 중단에 닿지 않는다(§9-4).

### 9-3. 판정과 강도

- 강도: 하나로 고정(`approved-fixed-f81-r`): mode drop-index, table petition, index petition_receipt_no_key, load_pct 120. 사다리가 없다: 제약을 지우거나 안 지우거나다. 세기는 시각(상주 부하)이 정하고 preflight 가 문턱을 지킨다.
- success: 상주 부하(domain civil-petition-sms) 접수번호 조회 비정상 비율 ≥ 0.5, 3틱(45초). min_hold 10m, settle 60s, level timeout 15m, max_injection_duration 20m.
- 신청 단계와 전체 비율을 쓰지 않는 이유: F72-P 시트 §9-4 와 같다. 조회(30%)는 쿠키 단지 없이 부르는 공개 경로라 장애 중 로그인이 503 으로 풀려도 사라지지 않는다. 모의에서 30초 창 조회 수 최소 109(R 14)~255, 저점이면 preflight 가 막아 해당 없음.
- must_rule_out: achieved_rps < 2.0.
- abort: entry_status = 0, 2틱(§9-4).
- recovery: target_health 200(전역), entry_status 200, 조회 비정상 비율 < 0.1, 2틱, 10분. VM 도메인 회복 규칙(F72-P 가 compile-plan 에 더한 규칙)을 따른다.
- preflight: coordinator-clean, clean-window, baseline-traffic, target-health, vm-sms-entry-health(F80-P 와 같음). 실행기 preflight: psql 연결, 색인이 표에 있음, 운영자 홈, 부하 검사(§9-2).
- 시각(예상): t0 운영자 로그인과 DROP(0.2초) → t0 + 수 초 조회가 표 전체 읽기 → 수십 초 안에 CPU 포화와 풀 고갈(모의: 주입 뒤 첫 30초 창 비정상 비율 0.66~0.89, 다음 창부터 1.00) → 3틱 뒤 success → t0 + 10분 cleanup(운영자가 같은 정의로 ADD CONSTRAINT, 진행 중 표 읽기를 기다리며 수 초~십수 초 막힘) → 색인이 생기면 다음 요청부터 회복. 풀 연결은 유휴 60초 뒤 5 로 줄어든다.
- 안전: 실행기 가드(U8)가 변경보다 먼저 걸리고, 기한(max_injection_duration + 600초 = 30분)이 되면 root 가 같은 정의로 만든다(104 docker 실제 PostgreSQL 로 가드 되돌리기를 돌려 확인). 정의는 변경 직전 카탈로그에서 읽어 `/var/lib/opsjobs/ddl-petition_receipt_no_key.sql` 에 두고 다음 부팅에 지운다.

### 9-4. 러너 필수 중단 조건(entry_status 0)에 걸리지 않는 이유

(옛 평시 기준. 새 평시에서는 합계 27 rps 이상이면 웹 서버 작업자가 차 신청이 0 이 되므로 §0-2, §0-3 의 상한과 시각 조건이 이 절을 대체한다. 2026-12-31 부터 작업자 400 은 §0-4.)

- entry_status 는 상주 부하의 마지막 신청 응답 상태다. 0 은 10초 안에 응답이 없을 때다.
- 신청은 지운 색인과 무관한 INSERT 다(nextval, petition 과 history 쓰기). 풀에서 연결을 얻으면 CPU 가 찬 서버에서도 짧게 끝나고(1ms 남짓의 CPU 가 수십 개 백엔드와 공정 분배로 수십~수백 ms), 3초 안에 못 얻으면 500 이다. 웹 서버 작업자 150 이 차 접수 줄에서 기다리는 시간을 더해도 모의 최대 7.0초(R 30, C 1.8)다. 모든 격자에서 신청 0 은 0건이다(§9-1 표).
- 3초 설정이 전제다: 옛 10초(maxWait 10000)로 같은 모의를 돌리면 신청이 10초를 넘겨 30초 창 25개 가운데 16~17개에서 마지막 신청이 0 이다(R 21, 30, C 0.77, `old10.py`). 3초 설정이 S 의 wassvr01, wassvr02 에 적용됐는지 첫 실행 전에 본다(11-26 S 풀 고갈 줄은 'in 10 seconds' 였다).
- 장애 중 로그인이 실패해 신청 요청이 사라져도 모니터는 마지막 값(200 이나 500)을 싣는다.
- 남는 위험: 웹 서버 작업자가 150 보다 적게 설정돼 있거나(Ubuntu 기본 150 가정, 저장소 템플릿에 MPM 설정 없음. 낡음: 2026-12-31 부터 틀이 400 을 둔다, §0-4) dbsvr01 이 모의보다 훨씬 느리면 신청이 웹 접수 줄에서 더 기다린다. 첫 실행 확인 항목에 둔다.
- C 가 1.8 을 넘으면 조회 하나가 DB 에서 30초(웹 프록시 시간 제한)를 넘길 수 있다. 그러면 Apache 가 502, 504 와 오류 로그 줄을 더 낸다(피해 흔적이 느는 쪽). 첫 실행에서 본다.

### 9-5. 되돌리기 시간이 녹화 창에 주는 영향

- cleanup 의 `ALTER TABLE ... ADD CONSTRAINT` 는 ACCESS EXCLUSIVE 잠금을 기다리는 동안 새 질의를 그 뒤에 세운다. 진행 중 표 읽기(최대 80개)는 새 표 읽기가 더 시작되지 않아 CPU 를 나눠 빨리 끝나고(남은 CPU 합 / 4 코어, 약 수 초~10초), 그 뒤 색인 만들기 약 3초(104 docker 포화 중 전체 6.0초). 그동안 포털은 계속 실패한다(장애 끝이 수 초~십수 초 늦어짐). 원본의 "메타 잠금을 못 얻어 서비스를 내림" 과 같은 꼴의 작은 판이다.
- 녹화 창(평시 2시간 + 장애 + 식힘 30분)에 비하면 짧아 창을 늘릴 필요가 없다. 되돌리기가 실패하면(잠금 대기 중 세션 끊김 등) 실행기 root 가 다시 하고, 가드가 마지막으로 한다. 되돌리기 줄(운영자 sudo psql ADD CONSTRAINT)도 auth.log 감시에 남는다(복구 흔적).

### 9-6. 장애 중 로그인 상태 소실과 판정 신호

F72-P 시트 §9-4 와 같다. 이 시나리오는 조회 자체가 피해 경로라 조회 비정상 비율이 피해를 그대로 잰다. 평시 창별 최대 비정상 비율(없는 번호 1%)은 5, 10, 19, 30 rps 에서 0.055, 0.044, 0.031, 0.023(F80-P 시트 §9-4 모의)이라 문턱 0.5 와 회복 문턱 0.1 이 넉넉히 가른다.

- 119 부담: 실패 요청마다 감시 패턴에 걸리는 줄이 약 6줄(웹 접근 1, Tomcat 접근 1, 앱 ERROR 1, 스택의 Exception 줄 약 3)과 느린 요청 WARN 이라, 10분에 약 1.3만~6만 줄(모의 5xx 30초에 110~520). F72-P, F80-P 와 같은 자릿수다.

### 9-7. 첫 실행 확인 항목 (아직 실측 없음)

- 앱 DB 기다림 3초 설정 적용 여부('Pool empty ... in 3 seconds' 줄).
- 실행기 preflight 가 적는 dbsvr01 실측(초당 조회, 한 번 읽기 ms, 수요): C 가 §4-2 추정(0.9~1.3초) 안인지. 병렬 작업자가 붙는 낮은 동시 구간의 CPU 몫.
- 조회 비정상 비율이 3틱 안에 0.5 를 넘는지, 포화까지 걸린 시간, 달성 rps, 부하기 반복 버림.
- 신청 응답 최대 시간과 entry_status 0 틱(웹 서버 작업자 수 포함).
- (2026-12-31 더함) entry_status 0 틱 수: 작업자 400 뒤에도 event MPM 자식 단위 닫힘으로 신청 POST EOF 가 드물게 날 수 있다(§0-4, 크기는 재지 않았다). 장애 중 로그인이 503 이면 신청이 드물어져 EOF 하나가 두 틱에 걸칠 수 있다(`civil-petition/loadgen/script.js` 로그인 실패 뒤 신청 안 보냄, entry_status 는 마지막 신청 값).
- (2026-12-31 더함, tb-master 결정) 주입 앞 2시간(평시 구간, 녹화 앞 10분 포함) 안에 다른 S 실행의 DDL 이 없는지. 119 로그 감시 fb2b26aa 의 COMMAND=...psql 줄을 그 구간으로 좁혀 본다(시트 §7 단계 5). -f 파일 실행 줄과 권한 변경 줄도 본다. 'CREATE' 같은 글자만으로 가르지 않는다. 근거 칸(must_support 1, distinguishing_evidence)은 '녹화 앞 구간에 DDL 없음' 으로 묶여 있고, 12-31 기준 30일에는 12-23~12-25 다른 S 실행의 DDL 줄(RENAME COLUMN, DROP TABLE, ADD COLUMN 등)이 있다(review-f81rw-a §5). infra_anchor 의 'DDL 줄은 없다' 는 '11-27 조회(30일 창, 설계 시트 §7 단계 5)에서' 로 묶었다(119 는 보존 기한 때문에 11-30 앞 자료를 다시 잴 수 없다).
- 느린 요청 WARN 이 조회 경로에 status 200 으로 오는지, 풀 대기 실패가 WARN 경계(3초)에 몇 줄 걸리는지.
- auth.log 감시에 운영자 psql 줄이 WARN 으로 오는지(`USER=postgres` 줄 꼴, psql 의 'could not change directory to "/home/sysop"' 경고는 운영자 터미널에만 남는다).
- dbsvr01 CPU, 부하 평균, ESTABLISHED, 프로세스 표본의 postgres 행 수와 state, cpu_pct.
- cleanup 의 ADD CONSTRAINT 걸린 시간과 그동안의 실패, 회복 시각.
- dbsvr01 의 다른 평시 일(30분 `pg-table-stats` 타이머의 count, lock_timeout 200ms)이 DROP, ADD 순간과 겹쳐 실패 줄을 남기는지(ARCH 수정 뒤로 조용히 끝나야 함).
- 웹 프록시 시간 제한(30초)을 넘는 조회가 있는지(502, 504, Apache 오류 로그).
- CPU 가 찬 동안 30분 주기 `pg-table-stats` 첫 읽기(statement_timeout 1초)가 실패해 dbsvr01 syslog 감시에 'Failed' 줄(서비스 실패)이 남아 주입과 짝을 이룰 수 있는지. 남으면 배관 흔적에 가까운 원인 쪽 줄이 되므로 흔적 표에 적고 지휘 세션이 판단한다.
- auth.log 감시에 들어온 운영자 sudo 줄의 정확한 꼴(인자 따옴표, TTY 칸).

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(Chargebee 2018-03-02, 링크, 11-27 원문 재확인)와 요소별 대응표가 있고 기전이 같다. 계기 주체와 열 사정의 차이를 적었다(§2) (원칙 1)
- [x] 분류 장부를 갱신했다(§4-1 행, §6 기록). 묶음 F 4 → 5(4%), 정답 위치 DB 테이블(민원) 0 → 1, 결제 경로 14/122(11.5%, 무관), 민원 3 → 4. 어느 축도 20% 에 닿지 않고 단순 규칙 판정은 보류(통과)다(§3) (원칙 2)
- [x] 근본 원인 위치가 코드(schema.sql:27, PetitionRepository.java:48-53)와 인프라 지점(dbsvr01 PostgreSQL 제약)으로 확인됐다(§4) (G1)
- [x] 근본 원인의 흔적 자리가 119 실데이터에 있다: dbsvr01 auth.log 감시(평시 WARN 674줄/7일 수집, sudo COMMAND 패턴), CPU 계열, 프로세스와 연결 표본. 장애 때 줄은 시험 실행에서 확인(§7) (원칙 3)
- [x] 핵심 증거가 표본 데이터에만 있지 않다: 로그 감시, SMS 지표, 60초 전체 프로세스 목록, 30초 연결 표본(§7) (원칙 3)
- [x] 계기의 흔적이 있다: 운영자 로그인과 sudo psql DDL 줄(평시 DDL 0 은 11-27 조회(30일 창, §7 단계 5)에서. 12-31 기준 30일에는 12-23~12-25 다른 S 실행의 DDL 줄이 있어 주입 앞 2시간(평시 구간, 녹화 앞 10분 포함) 안 DDL 없음을 첫 실행에서 본다, §9-7). 인공 지연 없음, 질의는 앱 그대로 (원칙 4)
- [x] 정답이 관제 데이터로 낼 수 있는 결론이다. 질의 수준 사실은 beyond_data(§5) (원칙 5)
- [x] 정답지 세 칸이 원칙 6대로 채워졌다(§5)
- [x] 감지, 피해 판정, RCA 증거가 각각 적혀 있다(§6) (원칙 7)
- [x] 주입 도구가 데이터에 시나리오 id 를 남기지 않는다: 운영자 명령은 실제 객체 이름(petition, petition_receipt_no_key), 가드 작업 이름 ddl-petition_receipt_no_key 와 정의 파일은 /var/lib/opsjobs(119 로 안 감), 실행기 계정 줄은 rsyslog 첫 규칙이 거른다. build_invocation 출력에 F81, drop-index 낱말 없음을 확인 (원칙 8)
- [x] 부하 상한과 타임아웃 사슬(풀 3초, 부하기 10초, 웹 작업자 150(낡음: 2026-12-31 부터 400, §0-4), 프록시 30초)을 넣은 피해 계산과 모의, 강도 조건(preflight)이 있다(§9) (원칙 9)

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

공통 지시의 119 사실(11-25): 이 도메인에서 이벤트는 지표 이상(stream-anomaly)만 생기고, 로그 감시 줄은 이벤트가 되지 않으며, 한 서버 안 여러 시리즈 지표(프로세스별)는 이상 판정하지 않는다.

| 근거 | 지금 | 보강하면 |
|---|---|---|
| PostgreSQL 서버 로그의 DDL 줄 'LOG: statement: ALTER TABLE ...'(log_statement ddl) | LOG 수준이라 감시 패턴(ERROR, FATAL|PANIC, WARNING)에 안 맞아 119 에 안 감 | DB 안 스키마 변경이 DB 서버 로그로 직접 선다. 감시 패턴은 시나리오별로 고치지 않는 평시 속성이라(설계 §2-3, log-monitors.json 머리) 고객의 흔한 감시 패턴으로 'statement:' 나 DDL 낱말을 넣을지는 테스트베드 평시 속성 결정 |
| 느린 문장 줄 'LOG: duration: N ms statement: SELECT ... WHERE p.receipt_no = ...'(log_min_duration_statement 1000) | 같은 이유로 안 감 | 어느 질의가 느린지가 관제 데이터에 남아 beyond_data 의 일부가 정답 칸으로 온다 |
| auth.log 감시 WARN(운영자 sudo psql DDL) | 이벤트 안 됨 | 운영자 변경이 이벤트가 되면 원인 시각과 서버가 이벤트로 선다(F72-P 시트 §11 과 같은 거리) |
| 두 WAS 앱 로그 ERROR 급증(풀 고갈), 느린 요청 WARN 급증, 접근 로그 5xx 급증 | 이벤트 안 됨 | F72-P, F80-P 시트 §11 과 같음 |
| dbsvr01 CPU 사용률, 1분 부하 평균, ESTABLISHED 수(롤업) | 판정 대상. dbsvr01 에 `sms.cpu.utilization.bands`, `sms.cpu.load_average_1m.bands`, `sms.netstat.established_count.bands` 계열이 있다(11-27 조회) | 이 시나리오에서 이벤트가 생길 길. 켜진 'CPU 사용률' 알람 정책 문턱도 넘을 수 있다 |
| postgres 프로세스별 CPU | 프로세스별 지표는 이상 판정 안 함 | 프로세스 모니터에 postgres 를 등록하면 그 프로세스 묶음 CPU 가 선다(고객 설정, 평시 속성) |

## 12. 이번에 바꾼 공용 부분 (지휘 세션 검토)

1. `vmdb_lock_executor.py`: 새 모드 `drop-index`(자기 키 집합 host, node, mode, table, index, load_pct. 기존 잠금 모드의 키와 인자는 그대로, 시험이 같은 인자를 단언). 운영자 경로 디스패치(`vm.operator_dispatch()`)를 쓴다. 첫 계약 F81-R.
2. `vmdb_executor_common.py`: `DDL_BODY`(present, definition, owned_by_constraint, state, 부하 검사 check, prepare 가 정의를 파일에, undo_body 는 같은 정의를 root 로, remove, op_apply_script 는 `sudo -u postgres psql -X -d petition -c 'ALTER TABLE ... DROP CONSTRAINT ...'`(제약이 아니면 DROP INDEX), op_remove_script 는 같은 정의). 이름 검사 `index_name`(소문자 식별자, 금지 낱말). 코어 수는 `nproc`, 시험용 덮어쓰기 `DB_CORES`.
3. 시험(`tests/test_ready_profile_executors.py`): `test_s_index_drop_goes_the_operator_way_and_is_built_again`(한가할 때 preflight 거절과 로그인 없음, 바쁠 때 통과와 수요 줄, 운영자 로그인 출발 주소, auth.log 꼴 sudo 줄 `USER=postgres ; COMMAND=psql -X -d petition -c ALTER TABLE ... DROP CONSTRAINT ...`, 가드 되돌리기에 정의가 있고 운영자 이름이 없음, 멱등, cleanup 의 운영자 ADD CONSTRAINT 줄, 운영자 없이 root 되돌리기, 연결이 끊긴 뒤 가드 되돌리기), `test_s_index_drop_parameters`(인자, 기존 잠금 모드 인자 그대로, 거절 여섯). 가드 되돌리기에서 정의를 뺀 변이로 첫 시험이 실패함을 확인. `tests/vm_sandbox.py`: 가짜 psql 에 색인 있음, 정의, 첫 열, 읽기 수, 표 읽기, DROP 과 ADD 응답, 가짜 sudo 에 `-u <계정>`(USER=<계정> 으로 기록). 노드 실행기 목록 시험의 사용 중 집합에 vmdb.lock.
4. 104 docker 의 실제 PostgreSQL 16 에 노드 프로그램을 돌려 확인(가짜 아님): preflight 거절과 통과, arm 의 운영자 명령, 운영자 DROP 뒤 state ours, hold 의 ADD CONSTRAINT, finish 뒤 default, 가드 되돌리기 파일을 직접 돌려 제약이 다시 생김.
5. `registry/profiles.json` vmdb.lock 을 live_supported true, 같은 계약으로. `generate-manifests.py` 에 vmdb.lock preflight 꼬리표(db-inverse-ddl-ready).
6. 러너 저장소: 바꾸지 않음.

## 13. 배포 전 확인 (사람이 할 일)

- S 의 wassvr01, wassvr02 에 앱 DB 기다림 3초 설정이 적용되고 재기준선이 끝났는지(§9-4).
- 운영 러너(tb-ops)의 `CIVIL_PETITION_SMS_OPS` 가 켜져 있는지(F80-P 시트 §13 과 같음).
- 한가한 시간에 집히면 흐름은 이렇다: 주입 전 실행기 preflight 가 실패하고(변경 없음, 운영자 로그인 없음), 운영 하네스가 resume 한 번이나 재실행 세 번 뒤 그 항목을 hold 로 둔다. 무한 대기나 깨진 녹화는 아니다. **사람이 정할 것**: 지휘 세션이 큐 순서를 시각(2026-12-09 정정 뒤 KST 05:40~07:00, §0-3)에 맞출지, 운영 하네스가 큐 note 의 시각 조건을 읽게 할지.
- 운영자 sysop 이 dbsvr01 에서 `sudo -u postgres psql` 을 비밀번호 없이 칠 수 있는지(11-27 유지보수 줄에 `USER=postgres ; COMMAND=/usr/bin/psql` 이 있어 될 것으로 봄).

## 14. 잠금 대기 cleanup 결함 수정 (2026-12-10, 사용자 결정, 실행기 동작 변경)

- 결함(감사 `audit-lockwait` 2026-12-10, 평가 13a 첫 차단 항목): 운영자 줄 `sudo -u postgres psql -X -d petition -c "ALTER TABLE petition DROP CONSTRAINT petition_receipt_no_key"` 에는 lock_timeout 이 없다. 앞선 트랜잭션이 표를 쥐고 있으면 이 문장이 ACCESS EXCLUSIVE 를 기다린다. 그동안 run 이 끝나면(운영자 세션 300초 제한, abort, 클라이언트 끊김) 서버 쪽 백엔드는 계속 기다린다(client_connection_check_interval 0). 옛 state 는 카탈로그(pg_index)와 정의 파일만 보아 "아직 안 바뀜" 으로 읽었다. 그래서 cleanup 이 아무것도 되돌리지 않고 가드를 풀었다(정의 파일도 지웠다). 앞 트랜잭션이 끝나면 기다리던 문장이 커밋돼 가드도 실행 기록도 없는 장애가 남았다.
- 고친 동작(실행기 동작 변경, F92-R 과 F86-R 의 방식): `vmdb_executor_common.py` 끝의 공용 도우미 `OP_DDL_WAIT_FUNCTIONS` 를 이 모드 본체 앞에 붙이고 본체가 운영자 문장을 `op_ddls` 에 적는다(`ALTER TABLE petition DROP CONSTRAINT petition_receipt_no_key`, 제약이 아닌 색인의 `DROP INDEX petition_receipt_no_key`).
  - state: pg_stat_activity 에 그 문장을 그대로 실행 중이거나 잠금을 기다리는 다른 클라이언트 백엔드(state active)가 있으면 ours 로 답한다(못 읽어도 ours). 그래서 그동안 preflight 와 run 은 거절하고, cleanup 은 가드를 풀지 않고, recovery 는 기다린다.
  - 되돌리기: cleanup 의 root 되돌리기(remove, 재부팅 뒤 정리도 같은 길)와 가드 되돌리기 파일이 모두 먼저 그 백엔드를 pg_terminate_backend 로 끝내고, 0.5초 간격으로 최대 10초 동안 없어진 것을 본 뒤에 카탈로그를 읽고 고친다. 끝난 대기는 되감겨 아무것도 커밋되지 않는다. 10초 뒤에도 남으면 되돌리기가 실패하고(가드 되돌리기도 멈춘다) 가드는 걸린 채로 남는다.
  - 정의 파일은 대기 백엔드가 없고 색인이 돌아온 것을 본 뒤에만 지운다. 그리고 정의 파일을 부팅 때 지우는 파일(boot_files)에서 뺐다: 제약이 지워진 뒤 재부팅되면 옛 판은 부팅 규칙이 정의 파일을 지워 state missing 이 되고 다시 만들 재료가 없었다(감사 덧붙임 2). 이제 재부팅 뒤에도 cleanup 이 같은 정의로 다시 만든다. 색인이 그대로인 채 남은 낡은 정의 파일은 default 로 읽고 다음 run 이 새로 쓴다(sequence-rewind 가 저장 값을 남기는 것과 같은 원리).
  - 운영자 되돌리기 줄(hold): 대기 중에는 카탈로그가 설치 그대로라 운영자가 칠 줄이 없다. 운영자 로그인 없이 root 가 끝낸다. 그래서 대기로 끝난 run 의 cleanup 에는 새 운영자 흔적이 없다.
  - preflight 의 긴 트랜잭션 검사: 클라이언트 백엔드만 센다(backend_type = 'client backend', 반 랩어라운드 autovacuum 은 §15 에서 다시 셈). autovacuum 은 ACCESS EXCLUSIVE 요청이 오면 스스로 물러나므로(반 랩어라운드 제외) 막을 대상이 아니고, 로컬에서 98초 autovacuum 이 F90-R 을 헛거절했다(감사 덧붙임 1). 검사 위치는 탐침 뒤 맨 끝으로 옮겨 검사와 운영자 줄 사이 틈을 줄였다(탐침 6초 만큼). 이 모드에는 긴 트랜잭션 검사가 없었다. 다른 두 모드와 같은 30초 문턱(`LONG_XACT_SECONDS`, 인자 7번째)으로 더했다. 계약 칸은 바꾸지 않았다(실행기 인자만 늘었다).
- lock_timeout 판단: 두지 않는다. (1) 원본 사례의 운영자는 lock_timeout 없이 문장을 쳤고 설치 기본도 0 이다(원칙 1). (2) 두면 운영자 sudo 줄(auth.log COMMAND=, 원인 흔적, 원칙 4)이 `-c SET lock_timeout ... -c ALTER TABLE petition DROP CONSTRAINT petition_receipt_no_key` 로 바뀌어 정답지 근거 칸, story_ko, 시트 §7 의 운영자 줄 서술을 모두 다시 써야 하고, 기다림이 문턱을 넘으면 "canceling statement due to lock timeout" ERROR 라는 다른 흔적이 생긴다. (3) 남는 빈틈(대기가 세션보다 오래감)은 위 state 와 되돌리기가 막는다. 대신 대기가 300초보다 짧게 끝나면 그동안의 줄 선 멈춤이 장애 앞에 붙어 녹화되는 것은 그대로다(녹화 시각 조건과 검사 위치로 줄인다, 큐 note). 정답지와 운영자 줄을 바꾸지 않으므로 정답지 근거 칸은 고치지 않았다.
- 시험: 저장소 `tests/test_ready_profile_executors.py` `SmsVmExecutorTests.test_s_index_drop_waiting_for_its_lock_is_ended_by_every_take_back`(DDL 대기 중 다섯 경우: 운영자 세션 시간 제한으로 run 실패와 자기 cleanup, abort 뒤 러너 cleanup, 가드 발동, pg_terminate_backend 뒤에도 남는 백엔드로 cleanup 실패와 가드 유지, 대기 중 재부팅), `test_long_transaction_preflights_leave_autovacuum_out`, `test_operator_ddl_take_back_lines_and_names`, `test_s_index_drop_survives_a_reboot_and_preflight_refuses_a_long_transaction`(지운 뒤 재부팅에도 다시 만듦, 낡은 정의 파일, 긴 트랜잭션 거절과 autovacuum 제외). `tests/vm_sandbox.py` 의 가짜 psql 이 ddl-blocker 가 있으면 운영자 문장을 클라이언트보다 오래 사는 따로 세션의 백엔드로 기다리게 한다. 기존 정상, 재부팅 뒤, 가드 발동, 낡은 상태 파일 시험은 그대로 통과.
- 재현(실제 PostgreSQL 16.14 docker, 민원 10만 행 시드, 감사 하네스 순서): 고친 실행기 노드 프로그램으로 "arm, 표를 쥔 트랜잭션 40초, 운영자 줄, 운영자 psql SIGHUP" 뒤 cleanup 과 가드 되돌리기를 각각 돌렸다. 두 경우 모두 state ours, 되돌리기가 대기 백엔드를 끝냄, 앞 트랜잭션이 끝난 뒤에도 유효한 색인 1개와 제약 petition_receipt_no_key, 대기 백엔드 없음. 같은 하네스로 정상 경로(운영자 줄, hold 의 운영자 되돌리기, finish 뒤 default), 30초 넘게 열린 클라이언트 트랜잭션의 preflight 거절, 42초째 트랜잭션을 연 autovacuum 이 있는 채로 arm 통과도 확인했다(결과 파일은 리뷰 자료의 임시 경로에 있고 저장소에는 넣지 않는다).
- hold 는 이 수정에서 풀지 않는다(리뷰와 배포 뒤 지휘 세션).

## 15. 리뷰 fix05 권고 반영 (2026-12-11, tb-master 지시, 실행기 동작 변경)

- 대기 문장 판정 범위: `op_ddl_where` 에 `datname = current_database()` 를 더했다. 다른 DB 에서 같은 글자의 문장이 돌아도 세거나 끝내지 않는다.
- preflight 순서: 본체 check 가 `SELECT 1` 바로 뒤에 `op_ddl_refuse_waiting` 을 부른다. 이 변경의 문장이 아직 잠금을 기다리면 "the change is ours: N statements of it still wait for their lock" 로 곧바로 거절한다. 전에는 그 뒤의 읽기(탐침의 표 전체 읽기)가 대기 중인 ACCESS EXCLUSIVE 요청 뒤에 줄을 서 실행기 호출 상한까지 멈출 수 있었다(리뷰 fix05 실 DB 재현). pg_stat_activity 를 못 읽으면 "cannot read pg_stat_activity" 로 거절한다.
- 긴 트랜잭션 검사 강화(탐침 뒤 맨 끝, 그대로): (1) 반 랩어라운드 autovacuum 은 다시 센다. 보통 autovacuum 과 달리 ACCESS EXCLUSIVE 요청에도 물러나지 않기 때문이다. (2) 30초가 안 됐어도 5초 넘게 열린 트랜잭션이 이 변경이 잠글 표(petition)의 잠금을 쥐고 있으면 거절한다("N sessions have held a lock on the change's tables for more than 5 s", 문턱은 `OP_DDL_HOLD_SECONDS`, 기본 5). PostgreSQL 16 은 잠금을 얻은 시각을 주지 않아 트랜잭션이 열린 시간으로 잰다(거절이 늘어나는 쪽이라 안전하다). 평시에 걸리지 않는다는 근거는 설계치다: 앱의 트랜잭션은 1초 안에 끝난다(가장 긴 온라인 문장인 구절 검색이 p95 약 0.15초). 119 로는 실측할 수 없다(PostgreSQL 로그 감시는 ERROR, FATAL 만 보내고 DPM 지표는 커머스 DB 것뿐, 리뷰 fix05b). 헛거절이 나도 주입 전 거절이라 장애는 생기지 않는다. 이 개수를 psql 이 못 읽으면 1 로 세어 거절한다(fail closed, 리뷰 fix05b). 검사와 운영자 줄 사이에 운영자 문장이 기다리게 될 가능성을 줄이는 코드 몫이다(운영자 줄은 그대로).
- `op_ddl_end`: 기다림이 끝난 뒤 한 번 더 본다. `OP_DDL_END_SECONDS` 0 이면 기다리지 않고 terminate 뒤 바로 확인한다(대기 문장이 없으면 성공).
- 시작 시각: 이미 controller 에 05:40 ~ 06:40 이 있다(바꾸지 않음).
- 남는 위험(운영자 줄을 바꾸지 않고는 코드로 더 줄이지 못함, 첫 실행에서 본다):
  - 대기 중 앱 요청 지연: 운영자 문장이 잠금을 기다리는 동안 그 표의 다른 문장이 모두 뒤에 줄을 선다(리뷰 재현: 대기 5 ~ 15초 동안 앱 꼴 조회가 4초 제한에 2 ~ 3건 걸림). 위 검사로 기다릴 일을 줄였고, 대기가 길어 운영자 세션이 끝나면 cleanup 이 문장을 끝내고 아무것도 남기지 않는다. 그 실행은 실패(ABORTED)로 끝나 녹화로 쓰이지 않는다.
- 정답지 근거 칸은 바꾸지 않았다(운영자 줄, 장애 꼴, 관측 길이 그대로).
- 시험(`SmsVmExecutorTests`): `test_operator_ddl_with_an_unreadable_activity_view_stays_the_change`(못 읽으면 state ours, preflight 거절, cleanup 실패와 가드 유지, 읽히면 회복), `test_operator_ddl_that_lands_between_hold_and_finish_is_taken_back`(hold 뒤 커밋되면 finish 가 root 로 되돌림), `test_s_index_drop_of_a_plain_index_waiting_for_its_lock_is_ended`(제약 아닌 색인의 DROP INDEX 대기와 정상 경로), `test_op_ddl_end_with_no_wait_seconds`, `test_long_transaction_preflights_leave_autovacuum_out`(반 랩어라운드, 5초 잠금 보유 거절 추가), DDL 대기 다섯 경우 시험의 preflight 가 아무 표도 읽지 않고 거절함.
- 실 PostgreSQL 16 재현(2026-12-11 KST, 104 docker, 시드 민원 10만): arm 뒤 표를 쥔 트랜잭션 40초 뒤에서 운영자 문장이 기다리고 클라이언트가 끊긴 상태에서, preflight check 가 읽기 전에 약 0.35초 만에 'the change is ours: 1 statements of it still wait for their lock' 으로 거절했고(전에는 읽기가 대기 뒤에 줄을 섰다), cleanup 이 대기 문장을 끝내 앞 트랜잭션이 끝난 뒤에도 유효 색인 1개와 제약이 그대로였다. 6초째 petition 을 쥔 트랜잭션(30초 미만)이 있으면 check 가 탐침 뒤 '1 sessions have held a lock on the change's tables for more than 5 s' 로 거절했고, 없으면 통과했다.
