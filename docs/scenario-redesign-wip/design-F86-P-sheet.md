# F86-P 설계 시트: SMS 전용 민원 포털 DB 서버의 이관 대조 작업이 DB 연결 자리를 다 써 WAS 풀이 새 연결을 열지 못함

> 상태: 후보(ready, stage candidate, 녹화 대기). 반복 18(2026-12-21 재개 실행, 지휘 세션 지시 'civil-petition-sms 쪽 2' 의 첫째).
> 2026-12-26: 첫 녹화 `F86-P-run-9ae69ef0`(20:11 KST, 성공, 녹화 가능)의 실측으로 근거 칸의 WAS 연결 수 문장을 고쳤다(§11). 강도, 성공 문턱, 시작 창은 그대로. 첫 설계 때의 연결 수 기대가 남은 절(§8-2 한 줄, §9-3, §9-4)은 "(옛 판)" 으로 표시하고 남긴다.
> 정답지 `scripts/scenarios/registry/scenario-metadata.json` F86-P, 진행 대본 `registry/controllers.json` F86-P,
> 주입 계약 `scripts/scenarios/profiles/vmdb_workload_executor.py:60-75`(CONTRACTS["F86-P"]), 실행 몸체 `vmdb_executor_common.py:1395-1493`(SLOT_FILL_BODY).
> 같은 작업의 T 판 [F86-H 설계 시트](design-F86-H-sheet.md)의 docker 시험(§4-1)과 피해 모의(§9-3)를 그대로 쓴다. 이 시트는 S 에서 달라지는 것과 S 의 119 실측을 적는다.

## 1. 한 문단 요약과 비유

SMS 전용 민원 포털(civil-petition-sms)의 DB 서버(PostgreSQL 16, dbsvr01, 192.168.131.31)는 연결 200 개(max_connections, 그중 셋은 슈퍼유저 몫)를 받는다. 평시 두 WAS(Tomcat, wassvr01 192.168.131.21, wassvr02 192.168.131.22)는 풀마다 연결 약 다섯을 쥐고, 필요하면 풀 상한 40 까지 새 연결을 연다. 옛 민원 이관 자료의 중복 대조 작업(유닛 legacy-import-match)이 dbsvr01 에서 postgres 계정으로 작업자 200 을 띄우고, 연결을 얻은 작업자가 psql 세션 하나로 민원 표 전체 제목 LIKE 세기를 1초 쉬고 되풀이한다(빈 자리를 얻지 못한 작업자는 끝난다, 2026-12-26 녹화에서 161 이 자리를 얻음). 작업은 몇 초 안에 풀이 쥐지 않은 연결 자리를 다 차지하고 서버가 가득 차도 물러서지 않는다. WAS 는 자리가 차기 전에 연 연결만 쓰고(2026-12-26 녹화에서 자리가 차는 몇 초 동안 두 풀도 연결을 더 열었다, §11), 그 연결이 바쁠 때 온 요청은 새 연결이 PostgreSQL 에 바로 거절돼 5xx 가 된다. SMS + NMS 테스트베드의 F86-H 와 같은 작업, 같은 강도다(시작 시각 창은 설계 때 같았으나 2026-12-26 F86-H 만 13:45~20:14 로 고쳤다). 다른 것은 관제 범위다: S 는 syslog 를 보내지 않아 작업 유닛 줄이 119 에 가지 않고, 작업은 프로세스 표본으로만 보인다.

비유: F86-H 와 같다(구청 창구 200 개를 이관 일꾼 200 명이 차지). 다만 이 구청에는 출입 기록부(syslog)가 없어, 누가 들어왔는지는 창구에 앉은 사람 수(프로세스 표본)로만 안다.

## 2. 원본 사례

- **GitHub, 2026-10-06**, 월간 가용성 보고(2026년 10월). 링크: https://github.blog/news-insights/company-news/github-availability-report-october-2026/ . 자료 문서 `docs/ref-real-world-incidents.md` M20 에 이미 있다(F86-H 가 2026-12-21 더함). 원문 사실은 F86-H 시트 §2 에 원문 문장 그대로 있다: "A surge in migration activity caused GitHub Enterprise Importer to send a burst of very large queries to a shared database.", 그 질의가 "used all of the database's available connections, preventing other github.com features relying on the same database from completing their requests", "The importer did not reduce its load when the database became overloaded."
- 같은 원본을 쓴 기존 시나리오: F86-H(T, 같은 날, 같은 실행기와 강도). 이 후보는 그 S 판이다. S 문서 `docs/spec-testbed-sms-only.md` §2-4 가 정한 "관제 범위만 다른 쌍"의 후보이고, 두 녹화가 쌍 조건을 다 지키면 장부 §3 에 1건으로 센다.

### 요소별 대응표

| 요소 | 원본(GitHub 2026-10-06) | 테스트베드 재구성(F86-P) |
|---|---|---|
| 촉발 계기 | 이전 활동이 몰려 가져오기 도구가 아주 큰 질의를 한꺼번에 보냄 | 이관 자료 중복 대조 작업이 작업자 200 을 한꺼번에 띄워 민원 표 전체 훑기를 되풀이 |
| 원인이 된 결함 | 가져오기 도구가 DB 과부하에도 부하를 줄이지 않음 | 작업이 병렬 수를 서버 연결 자리만큼 잡고 가득 차도 줄이지 않음(연결을 놓지 않음) |
| 전파 경로 | 공유 DB 의 연결을 다 써 같은 DB 를 쓰는 기능이 요청을 끝내지 못함 | dbsvr01 의 연결 자리를 다 써 WAS 풀이 새 연결을 열지 못함, 훑기가 CPU 를 채워 열린 연결이 오래 붙잡힘 |
| 사용자 증상 | 요청의 약 1.3% 가 실패하거나 시간 초과 | 포털 여러 경로의 요청 일부가 바로 5xx(트랜잭션 밖 경로는 503, 신청과 담당자 처리는 다른 5xx 일 수 있음) |
| 원본의 탐지 경로 | 자동 감시가 실패를 잡아 당직 호출 | (재구성, S) dbsvr01 프로세스 표본의 psql, postgres 급증, CPU 상승, PostgreSQL 로그 감시의 연결 거절 FATAL, 앱 ERROR, 접근 로그 5xx. 작업 유닛 줄은 119 에 없다 |
| 완화와 복구 | 밀린 질의가 끝나자 몇 분 안에 풀림, 이전을 멈춤 | cleanup 이 12분 뒤 유닛을 멈추고 세션을 끝냄 |

### 원본과 재구성의 차이(숨기지 않음)

F86-H 시트 §2 의 차이 여섯(작업이 DB 서버 위에서 돈다, 읽기 문장을 골랐다, postgres 계정이라 예약 자리까지 쓴다, cleanup 이 멈춘다, 실패 몫이 더 크다, 작업자가 연결을 계속 쥔다)이 그대로 있다. 더해서:

7. 원본은 탐지 쪽 데이터가 풍부한 서비스다. S 는 SMS 만이라 작업의 이름과 시작 시각 줄이 관제 데이터에 없다. 작업은 프로세스 표본의 이름(psql), 사용자(postgres), 수로만 드러난다(관제 범위가 좁은 고객사 꼴, 이 테스트베드의 목적).

## 3. 숫자 근거 (원칙 2)

`python3 ~/.claude/skills/testbed-scenario-create/scripts/scenario-stats.py <WT>`(2026-12-21 23:0x KST, worktree origin/main 5281752, 후보 넣기 전 정식 + 후보 144):

- 서비스: civil-petition 26(민원 T 와 S 한 몫), commerce 40, core-banking 39, food-delivery 39 → 민원이 가장 적다(지휘 세션 지시도 민원 S).
- 묶음: A 13, B 7, C 6, D 19, E 5, F 5, G 21(14%), H 2, I 2, J 21, K 6, L 10, M 1, O 4, P 18, Q 4. 20% 상한에 닿은 묶음 없음. 이 후보 주 묶음 **E 5 → 6(4%)**, 보조 A.
- 정답 위치: **내부 배치 작업 5 → 6(4%)**. 결제 경로 14(9%) 무관.
- S 안의 정답 자리(이 후보 전): DB 표 5(F81-R, F88-R, F90-R, F92-R, F96-R), DB 인스턴스 2(F87-R, F98-R), DB 계정 1(F96-H), 노드 1(F80-P), 앱 1(F84-R), 웹 1(F94-R). S 에 E 묶음과 '내부 배치 작업' 정답은 처음이다.
- 단순 규칙 적중률(`--candidate F86-P`): **통과**. 변경 원인 몫 60.0% → 58.5%(하한 30%), 규칙 1, 2, 6 정밀 25.0% 그대로(미끼와 함께 23.1%), 규칙 5 47.5% → 48.8%, 모두 띠(75%) 안.
- 왜 이 후보인가: S 의 정답이 DB 표와 DB 인스턴스에 몰려 있고(11 가운데 7), S 에 E 묶음이 없다. 연결 자리 고갈은 서버 쪽 원인이라 S 문서 §2-4 쌍 조건 6(원인이 서버에 있음)을 만족한다. 쌍은 "같은 장애를 관제 범위가 다를 때 어떻게 찾는가"를 견주는 S 테스트베드의 목적 그대로다.

### 3-1. 후보 목록(3단계, 버린 까닭 포함, S 기준)

| # | 후보(실제 기전 × 부품) | 원본 | 결과 |
|---|---|---|---|
| 1 | dbsvr01 이관 작업이 연결 자리를 다 씀(E, 내부 배치 작업) | GitHub 2026-10-06 | **채택(F86-P)**: S 에 없던 묶음과 정답 위치, 쌍 조건 만족, 실행기와 시험이 이미 있음 |
| 2 | dbsvr01 호스트 방화벽을 좁히며 wassvr02 주소를 빠뜨림(K+G, 노드) | Harness 2024-09-01(지속 연결은 다시 맺을 때까지 무사) | 원본처럼 열린 풀 연결(평시 WAS 마다 약 5, minIdle 5 는 퇴출 안 됨)이 살아 있어 피해가 풀이 늘 때만 나 원칙 9 계산이 서지 않음. vmhost.firewall 은 root 실행기 경로라 S 에서 변경 흔적(auth.log sudo 줄)이 남지 않아 원칙 4. F87-R(S, pg_hba 로 wassvr02 거부)과 같은 노드, 같은 증상 |
| 3 | dbsvr01 업무 NIC 부분 손실(K, 노드) | Magic Pages 2026-10-20 | F72-Q(같은 원본, 같은 66 tap netem 꼴) 오늘 폐기 직후, 같은 후보를 다시 내지 않는다 |
| 4 | WAS 데이터소스 풀 상한을 줄인 설정 롤아웃(E+G, 민원 포털 앱) | GitLab.com 2021-07-27 production#5238(리팩터 배포가 풀 크기를 기본 5 로 되돌림) | 원본 계기는 코드 배포(J)라 설정 배포로는 기전 고리가 다름(원칙 1). 같은 파일, 같은 자리인 F84-R(S, 낡은 데이터소스)과 너무 가까움 |
| 5 | DB statement_timeout 을 낮게 씀(G, DB 인스턴스) | 공식 사후 보고 못 찾음(웹 검색: GitLab production#300 은 PostgreSQL 버그가 근본이고 시간 제한은 악화 요인, 3291 은 변경 기록) | 원칙 1 로 버림. S 정답이 이미 DB 인스턴스에 둘 |
| 6 | websvr01 Apache 균형기 능동 건강 검사를 없는 경로로 켬(G, 민원 웹 서버) | Spreedly 2023-01-25 | 원본은 앱 배포가 헬스 엔드포인트를 지운 것이라 기전 고리가 다르고(원칙 1), F94-R(S, 같은 균형기가 멀쩡한 WAS 를 뺌)과 같은 자리, 같은 증상 |
| 7 | WAS 서버 메모리 작업이 Tomcat 을 OOM 으로 죽임(A, 노드) | GitHub 2026-09-20 | WAS 한 대는 균형기가 다른 WAS 로 넘겨 피해가 흡수됨(vm-testbeds 피해 계산), 두 대 동시는 작업 둘이라 원본 꼴이 아님(원칙 9, 1). F80-P(S, 같은 기전 dbsvr01) |
| 8 | WAS 디스크(/var/log) 가득 참(A, 노드) | Adafruit 2016(로그 폭주) | 앱이 파일을 쓰지 않아 로그 쓰기 실패만 나고 요청은 성공(원칙 9) |
| 9 | websvr01 WAF 꼴 정규식 규칙(G, 민원 웹 서버) | Cloudflare 2019-07-02 | 앞단 CPU 포화는 작업자 150 대기로 필수 중단(entry_status 0)에 걸리고 피해 흔적이 119 로그에 남지 않음(5xx 없음), vm.service config 가 한 줄 바꾸기라 규칙 블록을 넣지 못함 |
| 10 | WAS JVM 힙을 줄인 설정 롤아웃(G, 민원 포털 앱) | 공식 사후 보고 못 찾음 | 원칙 1, F99-R(같은 /etc/default/tomcat10) 폐기 |

## 4. 인과 사슬: 코드와 인프라 위치

1. 작업: `vmdb_workload_executor.py:60-75` 계약 F86-P(F86-H 의 21-33 과 자리만 다름. F86-H 의 코드 위치 줄이 움직이지 않게 check_slot_fill 뒤에 덧붙였다), `:36-57` check_slot_fill, `vmdb_executor_common.py:1395-1493` SLOT_FILL_BODY, 문장 `vmdb_executor_common.py:28-33` petition-title-scan.
2. 한도: `civil-petition/deploy/templates/db/tuning.conf:2` max_connections 200(T 와 S 같은 템플릿, S 문서 §2-4 조건 1, 2).
3. 풀: `civil-petition/deploy/templates/was/petition-context.xml:9-17`.
4. 느려지는 읽기: `PetitionRepository.java:63-70` searchPublic.
5. 앱 오류: `ApiExceptionHandler.java:23-27`(트랜잭션 경로는 이 처리기를 지나지 않을 수 있다, F86-H 시트 §4 의 5).
6. 관측: `civil-petition/deploy/monitoring/log-monitors.json:73-80` PostgreSQL 감시. `:15-20` syslog 감시는 S 에서 파일 감시뿐이고 유닛 시작 줄('Started legacy-import-match.service - Legacy petition import duplicate check.')은 error, failed, warn 낱말이 없어 패턴에 맞지 않는다.
7. 자리: `registry/locations.json` petition-sms-dbsvr01(192.168.133.31, opsjob), profiles.json vmdb.workload allowed_locations 에 이미 있음.

docker 시험은 F86-H 시트 §4-1 을 그대로 쓴다(같은 PostgreSQL 16, 같은 설정, 같은 문장). VM 안 조회는 하지 않았다(119 와 저장소만).

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): dbsvr01 서버 대상 `ef2e9ef9-936c-4a8e-afc8-b4e1a19b715d`(그 위의 작업 유닛 legacy-import-match).
- 계기(`trigger_target_id`): 근본과 같아 비운다.
- 부분 점수(`scoring.partial`): wassvr01 `ad2f807f-…`, wassvr02 `ae050ba5-…`, websvr01 `dc676773-…`(오류가 크게 나는 곳).
- accept: dbsvr01, 서버 대상, 프로세스 대상 `a1bd301a-…`(psql, postgres 급증), cpu 대상 `1b3e4ab0-…`, PostgreSQL 로그 감시 `0fb375aa-…`(연결 거절). syslog 감시는 넣지 않는다(S 에서 이 장애의 줄이 없다).
- `beyond_data`: 작업의 이름과 문장, 왜 200 을 띄웠는지, 어느 세션이 자리를 쥐는지, CPU 대기. S 는 유닛 줄도 데이터 밖이다.
- 관제 AI 가 낼 수 있는 결론: "dbsvr01 에서 postgres 계정 psql 이 갑자기 수백 개 떠 DB 연결 자리를 다 써(프로세스 수 급증, 연결 거절 FATAL) 앱이 새 연결을 못 열었다, 그 psql 이 사라지자 회복". 작업 이름을 몰라도 정답 노드와 원인 꼴(DB 서버 위 일회성 작업이 연결 자리를 다 씀)이 선다.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 기대 |
|---|---|---|
| 감지 | websvr01 접근 로그 5xx(평시 0 근처), 두 WAS 앱 로그 ERROR(평시 0 근처), PostgreSQL 로그 감시 FATAL(평시 연결 자리 문구 0), dbsvr01 CPU 와 프로세스 수 | 이벤트, 군집, 인시던트는 기대로만 적는다 |
| 피해 판정(러너) | 상주 부하 접수번호 조회 비정상 비율 ≥ 0.2 이 3틱 | F86-H 시트 §9-3 모의 |
| RCA 증거 | 프로세스 표본 postgres 계정 psql 과 postgres 급증, CPU 와 부하 평균 상승, 연결 거절 FATAL(앱 계정), 앱 ERROR 의 같은 원인, postgres 프로세스 수가 두 WAS → dbsvr01 연결 합보다 훨씬 많아 연결 한도 근처 | §7, §11 |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

평시 값은 2026-12-21 22:5x~23:1x KST 119 조회다(S 의 마지막 시나리오 실행은 12-21 21:47 KST F88-R 이 20초 만에 실패한 것, 그 앞은 12-12). 장애 때 모양은 흔적 표에 vmdb.workload slot-fill 의 S 실측이 없어 **첫 실행에서 확인**한다(첫 녹화 9ae69ef0 의 실측은 §11-1, 아래 표의 장애 때 기대 칸에 함께 적었다).

| 단계 | 읽는 곳(표, 칸, 대상 번호) | 평시 | 장애 때 기대 |
|---|---|---|---|
| 1. 피해 | `lucida_logs_local` websvr01 접근 로그 감시 `d4394f56-…`, 두 Tomcat 접근 로그 `86fc8dcd-…`, `0c4c7c2b-…` 의 5xx | 0 근처 | /petition/api 여러 경로 5xx |
| 2. 어디서 실패하나 | 두 WAS 앱 로그 감시 `d2063720-…`(wassvr01), `c97d51e4-…`(wassvr02) | ERROR 0 근처 | 'database access failed: org.postgresql.util.PSQLException: FATAL: …' 의 연결 자리 부족 문구 |
| 3. DB 는 무엇이라 하나 | PostgreSQL 로그 감시 `0fb375aa-…` | 12-01 뒤 'too many clients', 'remaining connection slots' 0줄. FATAL 은 시나리오 실행 날(12-11 F87-R 과 F88-R, 12-12 F98-R)에만 | petition_app@petition 연결 자리 거절 FATAL 이 장애 내내 |
| 4. DB 서버는 어떤 상태인가 | dbsvr01 `sms.cpu.utilization`, `sms.cpu.load_average_1m`(cpu 대상 `1b3e4ab0-…`) | CPU 24시간 5분 평균 최대 30.9%, 22~23시 1시간 평균 21.7%, 1분 부하 5분 평균 최대 1.49 | 녹화 앞 구간보다 크게 오름(9ae69ef0 실측: CPU 5분 평균 최대 100, 1분 부하 5분 평균 최대 약 207), 메모리 바닥 아님 |
| 5. 무엇이 DB 를 쓰나 | `process_snapshot` host_name 192.168.131.31(프로세스 대상 `a1bd301a-…`) | postgres 프로세스 표본당 16~20(하루, 시각별 최소 16 최대 20), postgres 계정 psql 7일 2표본(각 1개), pg_dump 7표본(야간 백업), postmaster pid 509259(ppid 1) 하루 그대로 | postgres 계정 psql 이 수백, postgres 프로세스가 연결 한도 근처(9ae69ef0 실측 psql 161, postgres 206, 옛 기대: 각각 200 근처), postmaster pid 그대로 |
| 6. 그때 dbsvr01 에서 누가 무엇을 바꿨나 | auth.log 감시 `fb2b26aa-…`, syslog 감시 `4127c038-…` | auth.log: CRON 세션, sysop 의 systemctl status, tail 읽기 점검 sudo 줄(7일 각 56), 드문 읽기 psql. syslog: fwupd, update-notifier 줄만(7일) | 설정, 스키마, 계정을 바꾸는 sudo 줄 없음. 작업 유닛 줄은 오지 않는다(S 는 syslog 전달 없음, 감시 패턴 불일치) |
| 7. 연결은 | `host_connections` host_name 192.168.131.31, local_port 5432, ESTABLISHED, remote_addr 별 | WAS 마다 표본당 평균 5.1, 최대 8(24시간) | 자리가 차는 동안 늘고 풀 상한까지 오르내릴 수 있다(9ae69ef0 실측 WAS 마다 표본 평균 36.1, 32.3, 대부분 40. 옛 기대: 풀 상한 쪽으로 늘지 않음). 연결 수만으로는 기전을 가르지 못하고 5 의 postgres 수와 견준다. 작업은 유닉스 소켓이라 이 표에 안 나온다 |

5 가 원인(작업)과 시각을, 3 의 FATAL 과 5 의 postgres 수가 기전(연결 자리 고갈)을(7 의 WAS 연결 수만으로는 못 가른다), 4 가 같은 작업의 부수 영향을 가리킨다. 6 이 운영자 변경 꼴(F81-R, F87-R, F96-H 등)을 지운다. 표본 데이터(트레이스, APM)는 이 도메인에 없다.

119 조회 원문(2026-12-21, `q119-ch.sh`, `q119-vm.sh`):

```
SELECT toHour(ts + INTERVAL 9 HOUR) kst, uniqExact(ts) n, min(c) mn, max(c) mx FROM (SELECT ts, count() c FROM lucida.process_snapshot WHERE ts >= now() - INTERVAL 1 DAY AND host_name='192.168.131.31' AND name='postgres' GROUP BY ts) GROUP BY kst ORDER BY kst   -- 시각별 16~20
SELECT name, user, count() c, uniqExact(ts) t, min(ts) a, max(ts) b FROM lucida.process_snapshot WHERE ts >= now() - INTERVAL 10 DAY AND host_name='192.168.131.31' AND name IN ('psql','pg_dump','python3') GROUP BY 1,2   -- pg_dump 7, psql 2(12-20 19:35Z, 12-21 13:29Z), 표본 보존 12-14 부터
SELECT pid, ppid, user, count() FROM lucida.process_snapshot WHERE ts >= now() - INTERVAL 1 DAY AND host_name='192.168.131.31' AND name='postgres' AND ppid=1 GROUP BY 1,2,3   -- 509259 하나
SELECT toDate(timestamp + INTERVAL 9 HOUR) d, severity_text, count() c, countIf(body LIKE '%too many clients%') tm, countIf(body LIKE '%remaining connection slots%') rs FROM lucida.lucida_logs_local WHERE timestamp_date >= '2026-12-01' AND target_id='0fb375aa-e758-4101-a680-6cfb43b719a1' GROUP BY 1,2   -- 두 문구 0, 12-11 ERROR 1484 와 FATAL 21212, 12-12 FATAL 11
SELECT remote_addr, round(count()/uniqExact(timestamp),1) per, max(cc) mx FROM (SELECT timestamp, remote_addr, count() OVER (PARTITION BY timestamp, remote_addr) cc FROM lucida.host_connections WHERE timestamp >= now() - INTERVAL 24 HOUR AND host_name='192.168.131.31' AND local_port=5432 AND state='ESTABLISHED') GROUP BY remote_addr   -- .21 5.1/8, .22 5.1/8
SELECT severity_text, substring(replaceRegexpAll(body,'[0-9]+','N'),1,140) m, count() c FROM lucida.lucida_logs_local WHERE timestamp_date >= today() - 7 AND target_id IN ('4127c038-fb5f-424d-8749-43b15cf6125c' | 'fb2b26aa-3056-4c45-a0c9-eea0d766271e') GROUP BY 1,2 ORDER BY c DESC   -- syslog: fwupd 358, update-notifier 8+8 / auth.log: CRON 1300, sudo 세션 113, status 56, tail 56, 읽기 psql 1, ls 1, bash -s 1
max_over_time(avg_over_time({__name__="sms.cpu.utilization",host_name="192.168.131.31"}[5m])[24h:5m])   -- 30.86
max_over_time(avg_over_time({__name__="sms.cpu.load_average_1m",host_name="192.168.131.31"}[5m])[24h:5m])   -- 1.492
avg_over_time({__name__="sms.cpu.utilization",host_name="192.168.131.31"}[1h])   -- 21.68(22~23시 KST)
```

첫 녹화 결과(2026-12-26, F86-P-run-9ae69ef0, 검증 `~/dev/testbed-ops/verifications/2026-12-26-2109-F86-P-run-9ae69ef0.md`, 정식 승격 때 기록): 1 ~ 6번은 설계대로 섰다(프로세스 표본 psql 덤프 평시 0 → 장애 161, postgres 평균 16.3 → 206, CPU 5분 평균 100%, 1분 부하 약 206, 앱 계정 too many clients 19,246줄, 두 WAS 'database access failed', 접근 로그 여러 경로 5xx, 운영자 sudo 줄 없음). 7번은 어긋났다: WAS 별 dbsvr01:5432 ESTABLISHED 가 장애 중 평균 36.1, 32.3, 대부분 40(평시 5.1). postgres 206 에서 psql 161 과 보조 프로세스를 빼면 앱 계정 백엔드는 두 WAS 합 약 39 라, 표본이 쥔 연결에 거절 중인 새 연결 시도까지 잡은 것으로 보인다(추정). 범인과 인과 방향은 그대로라 정답지 근거 칸을 "postgres 프로세스 수가 WAS 연결 수보다 훨씬 많다" 로 고쳤다(같은 날 §11-3 에서 비교 대상을 "두 WAS 연결 합" 으로 밝혔다). wassvr01 앱 로그 감시는 64 MiB 뒤처짐 상한으로 본문 약 11:13:51 ~ 11:21:17 UTC 를 건너뛰었다. websvr01 이 11:13:06 에 MaxRequestWorkers 에 한 번 닿았으나 entry_status 0 은 없었다(§9-4).

### 7-1. 119 보강 후보(고치지 않는다)

- S 는 syslog 를 보내지 않고 syslog 파일 감시가 error, warn 낱말 줄만 싣는다. systemd 의 일시 유닛 시작과 멈춤 줄('Started …', 'Stopped …')은 관제 데이터에 남지 않는다. 고객사가 "Started" 를 감시 패턴에 넣지 않는 한 이 꼴의 작업은 프로세스 표본으로만 보인다.
- 연결 자리 사용률(pg_stat_activity 수 / max_connections)은 DPM 이 없어 119 에 없다. 프로세스 표본의 postgres 수가 대신한다. 유닉스 소켓 연결은 `host_connections` 에 안 나온다.

## 8. 감별

### 8-1. 증상이 겹치는 S 시나리오와 가르기

| 시나리오 | 겹치는 증상 | 가르는 관측 |
|---|---|---|
| F86-H(T 판) | 같은 장애 | 관제 범위만 다름: T 는 syslog_local 에 유닛 줄이 있고, S 는 프로세스 표본으로만 |
| F92-R(S, 기록 내보내기 뒤 열 추가 잠금 대기열) | dbsvr01 데이터 작업 뒤 포털 5xx | F92-R 은 연결 자리 FATAL 없음, postgres 계정 psql 한둘(내보내기와 기다리는 열 추가), WAS 연결이 풀 상한 쪽으로 늘고 'Pool empty' 3초 실패, 운영자 sudo ALTER 줄. F86-P 는 FATAL, psql 수백, postgres 프로세스가 두 WAS 연결 합보다 훨씬 많고 DB CPU 포화(F92-R 은 postgres 88 이 두 WAS 합 80 과 비슷), 운영자 줄 없음(WAS 연결은 두 시나리오 모두 늘 수 있어 연결 수로는 못 가른다, §11) |
| F87-R(S, pg_hba 를 좁혀 wassvr02 거부) | 앱 계정 새 연결 FATAL, 포털 5xx | F87-R 문구는 'no pg_hba.conf entry', wassvr02 만, 운영자 sudo 줄, dbsvr01 자원 평시 |
| F81-R(S, 유일 제약 삭제로 DB CPU 100%) | DB CPU 포화, 풀 고갈 | F81-R 은 운영자 sudo 줄, CPU 를 쓰는 것이 앱 연결(연결 증가), 연결 거절 FATAL 없음 |
| F80-P(S, python3 작업 메모리로 PostgreSQL OOM) | dbsvr01 작업 프로세스 급증 뒤 포털 5xx | F80-P 는 python3, 메모리 바닥, OOM 줄, postmaster 사라짐, 연결 거부. F86-P 는 psql, 메모리 남음, postmaster 그대로, 자리 부족 FATAL |
| F96-H(S, 권한 정합화), F98-R(S, 인증서 교체 뒤 기동 실패), F84-R(S, 낡은 데이터소스가 없는 포트 5433 을 가리킴) | 여러 경로 5xx | 각각 'permission denied' 와 운영자 줄, PostgreSQL 멈춤과 연결 거부, WAS 쪽 연결 거부(Connection refused)와 운영자 설정 배포, tomcat10 재시작. F86-P 는 PostgreSQL 이 답한 자리 부족 FATAL, 운영자 줄 없음 |
| F94-R(S, 웹 균형기 차단 조건), U7 미끼 | 웹 쪽 5xx, 운영 변경 흔적 | 미끼는 운영자 sudo 줄과 서비스 재시작이고, 장애의 시작과 회복에 맞는 것은 dbsvr01 의 psql 수백 개가 나타나고 사라지는 것 |

### 8-2. 정답지 감별

- `must_support` 5개: psql 과 postgres 급증 / CPU 와 부하 평균 상승 / 앱 계정 연결 자리 FATAL(pre_window 없음) / 두 WAS ERROR 와 여러 경로 5xx(줄 본문 시각) / psql 이 표본에서 사라진 무렵부터 FATAL 이 그치고 5xx 가 pre_window 수준으로, 프로세스 수와 CPU 가 내려감.
- `must_rule_out` 6개: PostgreSQL 멈춤(F80-P, F98-R), 계정, 권한, 접속 규칙(F96-H, F87-R), 메모리(F80-P), 운영자 스키마, 설정(F81-R, F90-R, F96-R), 잠금 대기열(F92-R), 웹, WAS 설정과 배포와 망(F84-R, F94-R, 미끼).
- 근거 칸은 F86-H 의 평가 지적(트랜잭션 경로 상태코드 단정, CPU 절대 수준, "연결 표본 그대로", 평시 읽기 명령과 헷갈리는 명령 꼴)을 처음부터 피했다: 상태코드는 5xx(트랜잭션 밖만 503), CPU 는 방향, 연결은 "풀 상한 쪽으로 늘지 않는다(몇 개 늘 수 있다)"(옛 판, 2026-12-26 §11-3 에서 "postgres 프로세스 수가 두 WAS 연결 합보다 훨씬 많다, WAS 연결 표본은 풀 상한까지 오르내릴 수 있다" 로 고침), 운영자 줄은 "바꾸는 sudo 줄(ALTER ROLE, GRANT, REVOKE, pg_hba.conf 편집, ALTER, DROP, ALTER SYSTEM 꼴)" 로 좁혔다(평시 auth.log 에 systemctl status, tail, 읽기 psql 줄이 있다).
- S 에 맞춘 것: 유닛 줄을 근거 칸에서 뺐다(S 에 안 남는다). 회복 순서는 "psql 이 표본에서 사라진 무렵부터 몇 분 안에" 로 썼다: 작업 세션이 자리를 쥔 동안 앱 계정 거절이 그칠 수 없고(인과), 표본이 60초라 앞뒤 1분은 흔들린다.
- `contrast_with`: F86-H, F92-R, F87-R, F81-R, F80-P, F96-H.

## 9. 러너 판정 조건과 강도, 부하 계산

### 9-1. 진행 대본

F86-H 와 같다(설계 강도 approved-fixed-f86-p, min_hold 12m, settle 60s, timeout 16m, max_injection_duration 20m, 성공 lookup_nonok_rate ≥ 0.2 3틱, 배제 achieved_rps < 2.0 2틱, 중단 entry_status = 0 2틱, 회복 target 200, entry 200, lookups < 0.1, 2틱, 10m, `loadgen_restart_sensitive_recovery` ["lookups-recovered"]). 다른 것: 관측 domain civil-petition-sms, preflight vm-sms-entry-health, `receive_tail_log_monitors` 는 S 의 여섯 감시(PostgreSQL `0fb375aa-…`, websvr01 접근 `d4394f56-…`, 두 WAS 앱 `d2063720-…`, `c97d51e4-…`, 두 Tomcat 접근 `86fc8dcd-…`, `0c4c7c2b-…`).

### 9-2. 시각 조건

- S 부하기 k6 1시간 반복은 xx:41:16 KST 에 시작한다(운영 메모 5, 12-21 실측). 하루 모양은 T 와 같다(S 문서 §2-4 조건 3).
- `start_not_before_kst` 12:45(12:41:16 반복 뒤), `start_not_after_kst` 21:14: 부하기 재실행 게이트 구간(주입 − 2분부터 약 26분 45초)이 21:41:16 반복을 품지 않는 마지막 시작은 약 21:14:31 이라 21:14 는 S 에도 맞는다. 야간 배치(01:10, 02:20~05:00, 03:30)와 새벽 녹화 창(05:10~07:20)을 피한다. 설계 때는 같은 KST 창이라 쌍 조건 3 도 맞았다(2026-12-26 F86-H 만 13:45~20:14 로 고쳐 지금은 다르다, master 결정 12-26 쌍 비교 목적 폐기).
- preflight 가 접수번호 조회 분당 1,500 미만이면 거절한다(F86-H 시트 §9-2 계산, 같은 부하).

### 9-3. 피해 모의

(옛 판, 2026-12-26 §11: 녹화에서 WAS 가 쥔 연결은 아래 N=5~10 가정보다 많았고(두 WAS 합 약 39, 추정) 러너 조회 틱은 약 0.28~0.385 였다. 아래는 설계 때 계산이다.)

F86-H 시트 §9-3 의 모의(`/home/sjbang/tmp/claude-1008/s/308439890501/scratchpad/f86h/sim.py` ~ `sim4.out`)를 그대로 쓴다. 입력(앱, 풀 설정, DB 설정, 부하 여정 비중과 하루 모양, 열린 연결 수)이 S 와 같기 때문이다. S 실측 확인: WAS 마다 dbsvr01:5432 연결 표본당 평균 5.1, 최대 8(24시간)이라 모의의 N=5~10 범위 안이다. 결과: 허용 시각(하루 모양 75% 이상)에서 N=5~8 은 문턱 0.3 에서도 100회 중 100회, 가장 약한 경우(N=10, 구절 검색 0.6~2.0초)가 문턱 0.2 에서 100회 중 100회. 모의가 평시의 튐을 빼고 고정 흐름만 넣었으므로 실제 비율은 더 흔들릴 수 있다.

### 9-4. 필수 중단(entry_status 0) 계산

(옛 판, 2026-12-26 §11: 오래 걸리는 요청의 상한은 열린 연결 수가 아니라 두 풀 크기(합 80)이고, 9ae69ef0 에서 websvr01 이 MaxRequestWorkers 에 한 번 닿았으며 entry_status 0 은 없었다. 아래는 설계 때 계산이다.)

F86-H 시트 §9-4 와 같다. 새 연결이 필요한 신청은 바로 거절돼 기다리지 않고, 열린 연결 위의 신청은 기본 키, 색인 문장이라 1초 안팎이며, 웹 서버 작업자 150 은 열린 풀 연결 수(합 십여 개)를 넘는 요청에 오래 쥐이지 않는다. S 는 라우터가 없어 망 쪽 중단 경로가 더 적다. 첫 실행에서 entry_status 를 확인한다(큐 note).

### 9-5. 로그 감시 밀림

F86-H 시트 §9-5 와 같다(바쁜 시각 감시마다 분당 1,500~3,600 줄로 전달 상한을 넘을 수 있음). 그래서 S 의 여섯 감시를 `receive_tail_log_monitors` 에 둔다. 근거 칸은 줄 본문 시각으로 읽게 썼다. 9ae69ef0 에서 wassvr01 앱 로그 감시가 밀린 줄 64 MiB 상한을 넘겨 한 번 건너뛰었다(§11-1). must_support 4 괄호에 그 가능성을 적었다(줄 수는 근거로 삼지 않는다).

### 9-6. cleanup 네 경우(시험)

- 몸체는 F86-H 와 같은 바이트다(SLOT_FILL_BODY). 네 경우(정상, 재부팅 뒤, 가드 발동, 낡은 상태 파일)는 `test_ready_profile_executors.py` CivilPetitionVmExecutorTests 의 두 slot-fill 시험이 본다.
- S 자리 시험(새로 더함): SmsVmExecutorTests `test_s_slot_fill_job_takes_the_slots_and_is_taken_back`. F86-P 계약이 F86-H 와 자리만 다르고 db01 자리로는 거절, 같은 인자 목록, VM 에 id 없음, 조용한 포털 거절, dbsvr01 관리 연결로만 run, 작업자 200, 연결 거절 중 cleanup 되풀이, recovery, 두 번째 cleanup 무해.

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(GitHub 2026-10-06, 링크)와 요소별 대응표, 기전이 같다: §2
- [x] 분류 장부 갱신(§4-1 행, §6 기록), 묶음 E 6(4%), 정답 위치 내부 배치 작업 6(4%), 결제 경로 14(9%), 서비스 민원 27, 단순 규칙 적중률 통과: §3
- [x] 근본 원인 위치: 실행기 계약과 몸체 `file:line`, tuning.conf, 풀 설정, 위치 등록: §4
- [x] 근본 원인 흔적의 119 실조회: 프로세스 표본 postgres, psql 평시 값과 postmaster pid, PostgreSQL 감시 FATAL 전달(12-11, 12-12 실행 날), CPU: §7
- [x] 핵심 증거가 표본 데이터(트레이스, APM)에만 있지 않다: 이 도메인에 없고 근거는 SMS 지표, 프로세스 표본, 로그 감시다
- [x] 계기의 흔적: 프로세스 표본의 postgres 계정 psql 급증(평시 7일 2표본). 유닛 줄은 S 에 안 남는 것을 숨기지 않았다(§7-1). 인공 지연 없음
- [x] 정답이 관제 데이터로 낼 수 있는 결론이다: §5
- [x] 정답지 세 칸(근본 dbsvr01 작업, 계기 비움, 부분 점수 WAS 둘과 웹)
- [x] 감지, 피해 판정, RCA 증거가 각각 적혀 있다: §6
- [x] 주입 도구가 시나리오 id 를 남기지 않는다: 유닛 이름, 설명, application_name 이 중립 말, S 시험이 stdin 에 F86-P 가 없음을 확인
- [x] 피해가 실제로 날 계산(F86-H 모의를 같은 입력으로 쓰고 S 연결 수 확인, 시각 창, preflight 하한)과 필수 중단 계산: §9. 첫 녹화 실측과 근거 칸 고침: §11

## 11. 첫 녹화의 실측과 고침 (2026-12-26)

설계 강도(approved-fixed-f86-p, workers 200, runtime 1200)로 한 번 돌았다: `F86-P-run-9ae69ef0`(t1 11:11:23 UTC = 20:11 KST, 19:4x 반복 하루 모양 85% 이상, 러너 succeeded, 성공 연속 23틱, 검증 "녹화 가능", 보고서 `testbed-ops/verifications/2026-12-26-2109-F86-P-run-9ae69ef0.md`). 범인(dbsvr01 작업 유닛)과 인과 방향은 설계대로였다. 어긋난 것은 근거 칸의 "WAS 연결이 풀 상한(40) 쪽으로 늘지 않는다" 와 이야기의 "열린 연결 몇 개만" 이다. F86-H 설계 시트 §14 와 같은 꼴이다.

### 11-1. 실측 (119 조회, 2026-12-26 21시대 KST 다시 잼)

| 항목 | 덤프 평시(09:00:34 ~ 11:11:23 UTC) | 장애(11:11:23 ~ 11:24:24 UTC) | 설계 기대 |
|---|---|---|---|
| 작업 psql(프로세스 표본, postgres 계정) | 0 | 161(11:12 ~ 11:22 매 표본) | 200 근처 |
| postgres 프로세스 | 16 | 206(11:12 ~ 11:23), 11:24 86, 11:25 51, 11:26 16 | 200 근처 |
| WAS → dbsvr01:5432 ESTABLISHED, 30초 표본(wassvr01 / wassvr02) | 평균 5 / 5, 최대 6 / 8 | 평균 36.1 / 32.3, 작업 중 범위 18~41 / 23~40, 11:12:08 첫 표본부터 40 / 40, 대부분 표본 40 | 풀 상한 쪽으로 늘지 않음(5~10) |
| dbsvr01 CPU 사용률 5분 평균 최대 | 약 30(녹화 앞 2시간) | 100 | 포화 근처 |
| dbsvr01 1분 부하 5분 평균 최대 | 약 1.6(녹화 앞 2시간) | 약 207 | (없음) |
| PostgreSQL 감시 연결 자리 거절 | 0 | petition_app 'too many clients' 19,246, 'remaining connection slots' 37, postgres 계정 'too many clients' 62 | 앱 계정 FATAL |
| 'Pool empty' | 0 | wassvr01 감시 66줄(ERROR 와 원인 줄, 줄 본문 cleanup 무렵), wassvr02 0 | 없음 |
| 느린 요청 줄(200 응답, SlowRequestFilter took_ms) | 0 | wassvr01 725줄 중앙 약 7.8초, wassvr02 2,230줄 중앙 약 6.5초, 최대 약 13.7초 | 1.2~4.3초(docker) |
| websvr01 MaxRequestWorkers 도달 줄 | 0 | 1 | 차지 않음 |
| 러너 조회 비정상 비율 틱 | 평시 없는 번호 약 0.01 | 약 0.28~0.385(검증 보고서) | 0.24~0.76(모의) |

- 셈: postgres 프로세스 206 = 연결 한도 200 + 보조 약 6(평시 16 에서 앱 연결 약 10 을 뺀 값). 그중 작업이 161 이라 두 WAS 앱 백엔드는 합 약 39 다(작업자 39 는 자리를 못 얻고 끝남, 작업 계정 거절 62줄). 연결 표본의 WAS 마다 40 은 이 39 보다 훨씬 많아, 쥔 연결에 거절되는 중인 새 연결 시도까지 잡힌 값으로 추정한다(표본이 쥔 연결과 거절 중인 연결을 가르지 못해 확인하지 못했다). cleanup 뒤 회복 중에는 표본이 프로세스 수와 맞았다(11:24 표본 40 + 40, postgres 86 − 보조 6 = 80. 11:25 40 + 5, postgres 51 − 6 = 45).
- 그래서 근거 칸은 연결 표본 수가 아니라 "postgres 프로세스 수가 연결 표본 두 WAS 연결 합보다 훨씬 많아 연결 한도 근처" 로 쓴다(206 대 작업 중 표본 두 WAS 합 45~80). 비교 대상은 두 WAS 합이다: WAS 하나(40)와 견주면 F92-R(postgres 88, 두 WAS 합 80)도 "훨씬 많다" 가 되어 가르지 못한다(평가 review-f86p-a 권고). WAS 연결 표본은 "자리가 차는 동안 늘고 풀 상한까지 오르내릴 수 있다" 고만 쓴다.
- 'Pool empty' 는 F92-R 의 표지이지만 이 녹화에도 cleanup 무렵 wassvr01 에 조금 왔다(감시 줄 "[size:40; busy:16; idle:0; lastwait:3000]"). 오류 대부분은 FATAL 이라 F92-R 과 갈리지만, must_rule_out 5 에 "'Pool empty' 줄이 조금 섞일 수 있다" 를 더했다.
- wassvr01 앱 로그 감시 `d2063720-…` 가 11:21:17 UTC 에 "71389932 bytes of this log were skipped ... fell more than 67108864 bytes behind" 를 남기고 본문 약 11:13:51 ~ 11:21:17 줄을 건너뛰었다. must_support 4 는 앞뒤 줄과 wassvr02 줄로 섰다.
- 조회(모두 `q119-ch.sh`, `q119-vm.sh`):

```
SELECT timestamp, sumIf(c, remote_addr='192.168.131.21') w1, sumIf(c, remote_addr='192.168.131.22') w2 FROM (SELECT timestamp, remote_addr, count() c FROM lucida.host_connections WHERE timestamp BETWEEN '2026-12-26 11:10:00' AND '2026-12-26 11:27:00' AND host_name='192.168.131.31' AND local_port=5432 AND state='ESTABLISHED' AND remote_addr IN ('192.168.131.21','192.168.131.22') GROUP BY timestamp, remote_addr) GROUP BY timestamp ORDER BY timestamp
SELECT remote_addr, round(avg(c),1), min(c), max(c) FROM (... 같은 안쪽 질의, timestamp BETWEEN '2026-12-26 11:11:23' AND '2026-12-26 11:24:24' ...) GROUP BY remote_addr   -- 36.1 / 32.3
SELECT toStartOfMinute(ts) m, countIf(name='psql' AND user='postgres') psql, countIf(name='postgres') pg FROM lucida.process_snapshot WHERE ts BETWEEN '2026-12-26 11:10:00' AND '2026-12-26 11:28:00' AND host_name='192.168.131.31' GROUP BY m ORDER BY m
SELECT countIf(body LIKE '%petition_app%too many clients%'), countIf(body LIKE '%petition_app%remaining connection slots%'), countIf(body LIKE '%postgres@%too many clients%') FROM lucida.lucida_logs_local WHERE timestamp_date='2026-12-26' AND timestamp BETWEEN '2026-12-26 11:00:00' AND '2026-12-26 11:55:00' AND target_id='0fb375aa-e758-4101-a680-6cfb43b719a1'
SELECT host_ip, count() FROM lucida.lucida_logs_local WHERE timestamp_date='2026-12-26' AND timestamp BETWEEN '2026-12-26 11:00:00' AND '2026-12-26 11:55:00' AND host_ip LIKE '192.168.131.%' AND body LIKE '%Pool empty%' GROUP BY host_ip   -- .21 66
SELECT host_ip, count(), quantile(0.5)(toUInt32OrZero(extract(body,'took[_ms= ]*([0-9]+)'))), max(...) FROM lucida.lucida_logs_local WHERE timestamp_date='2026-12-26' AND timestamp BETWEEN '2026-12-26 11:11:23' AND '2026-12-26 11:54:24' AND host_ip IN ('192.168.131.21','192.168.131.22') AND body LIKE '%slow request%' AND body LIKE '%status=200%' GROUP BY host_ip
max_over_time(avg_over_time({__name__="sms.cpu.utilization"|"sms.cpu.load_average_1m",host_name="192.168.131.31"}[5m])[16m:1m])  at 11:24Z   -- 100, 206.6 / [2h:1m] at 11:11Z -- 29.98, 1.55
```

### 11-2. 고친 것과 그대로 둔 것

- 그대로: 범인(dbsvr01 서버 대상 `ef2e9ef9-…`, 작업 유닛 legacy-import-match), 인과 방향, 강도(workers 200, runtime 1200, min_reads_per_min 1500, min_available_mib 2048), min_hold 12m, timeout 16m, 성공 문턱 0.2(3틱), 시작 창 12:45~21:14, 회복 조건, scoring.accept, scoring.partial, root_cause 의 대상(target_kind, target_id, trigger_target_id), injected_fault, user_impact. "큰 몫" 은 러너 틱 약 0.28~0.385 와 맞아 두었다(F86-H 는 0.14~0.23 이라 "일부" 로 고쳤다).
- 평가 review-f86p-a 권고로 "작업자마다 연결 하나" 를 실측(psql 161)과 실행기 SLOT_FILL_BODY 주석("a worker that cannot get a connection ends")에 맞춰 "연결을 얻은 작업자가 연결을 쥐고, 빈 자리를 얻지 못한 작업자는 끝난다" 로 맞췄다: title, description, cause, injection_summary(영문과 _ko), root_cause.mechanism, code_anchor SLOT_FILL_BODY 줄, design_notes 주입 줄, 실행 표 행, 장부 §4-1 행, 이 시트 §1. 범인과 인과는 같다.
- 해시 대상 6칸 가운데 다섯 칸(title, description, cause, injection_summary, distinguishing_evidence, 영문)이 바뀌어 scenario_metadata_sha256 이 바뀐다. 적재 중인 9ae69ef0 녹화본의 문장은 적재 처리에서 따로 다룬다(이 고침은 녹화본을 건드리지 않는다).
- 권고(바꾸지 않음): 이 녹화는 19:4x 반복(하루 모양 85% 이상) 한 번뿐이다. 75~85% 반복(12:4x, 20:4x)의 S 녹화는 없다. T 판 F86-H 는 85% 시각에 조회 틱 중앙 0.14 로 문턱 0.2 를 못 채웠는데 S 는 85% 이상 시각에 0.28~0.385 였다. 다음 S 녹화가 12:45~13:45 나 20:41 반복 뒤(20:4x ~ 21:14)에 걸려 evaluation_level_timeout 이 나면 F86-H 처럼 문턱 0.1 이나 창 13:45~20:14 를 검토한다.
- 권고(바꾸지 않음): 진행 대본 메모의 "웹 서버 작업자 150 이 차지 않는다" 와 달리 websvr01 이 11:13:06 UTC 에 MaxRequestWorkers 에 한 번 닿았다(entry_status 0 은 없음, 틱 49개 모두 200 또는 500). 메모는 "오래 차지 않는다" 로 고쳤고 abort 조건은 그대로다.

### 11-3. 바꾼 근거 칸 문장 (장부 §6 2026-12-26)

(이 절의 칸 번호는 1 부터 센다. must_rule_out 4 는 JSON 의 must_rule_out[3], 5 는 [4], must_support 4 는 must_support[3])

| 칸 | 옛 문장 | 새 문장 | 까닭 |
|---|---|---|---|
| distinguishing_evidence(영문, _ko) | 연결 표본의 WAS → dbsvr01:5432 연결은 풀 상한(40) 쪽으로 늘지 않는다(자리가 차는 동안 몇 개 늘 수는 있다) | dbsvr01 의 postgres 프로세스 수는 연결 표본의 두 WAS 연결 합보다 훨씬 많아 연결 한도 근처에 머문다(WAS 연결 표본은 자리가 차는 동안 늘고 풀 상한까지 오르내릴 수 있다) | 실측 WAS 마다 대부분 40 |
| must_rule_out 4 | CPU 증가가 앱 연결 수가 늘어서가 아니라(WAS 연결이 풀 상한(40) 쪽으로 늘지 않는다) | 앱 연결만 늘어서가 아니라 psql 작업과 함께 는 postgres 프로세스(postgres 프로세스 수가 두 WAS 연결 합보다 훨씬 많다, WAS 연결 표본은 풀 상한까지 오르내릴 수 있다) | 같은 까닭 |
| must_rule_out 5 | WAS 연결이 풀 상한(40) 쪽으로 늘지 않고(몇 개 늘 수는 있다), 오류가 'Pool empty' 가 아니라 FATAL | postgres 프로세스가 두 WAS 연결 합보다 훨씬 많아 연결 한도 근처, CPU 가 크게 오름(F92-R 은 postgres 프로세스가 WAS 연결과 함께 늘고 CPU 가 포화되지 않음), 오류의 대부분이 FATAL('Pool empty' 줄이 조금 섞일 수 있다) | 같은 까닭과 cleanup 무렵 'Pool empty'. F92-R 정답지도 "WAS 연결이 풀 상한 쪽으로 는다" 라 연결 수로는 못 가른다 |
| must_support 4 | 로그 감시가 늦게 보낼 수 있다 | 늦게 보내거나 상한을 넘으면 중간 줄을 건너뛰고 건너뜀 줄을 남길 수 있다, 줄 수는 근거로 삼지 않는다 | wassvr01 앱 로그 감시 건너뜀 |
| contrast_with F92-R | F86-P 는 WAS 연결이 풀 상한 쪽으로 늘지 않는다 | postgres 프로세스가 두 WAS 연결 합보다 훨씬 많아 연결 한도 근처(WAS 연결은 두 시나리오 모두 늘 수 있다) | 같은 까닭 |
| story_ko | 개요 '세션 200 개로 DB 연결 자리를 다 차지', 주입 '각자 연결 하나를 쥔 채', 첫 단계 '작업 세션이 DB 연결 자리를 다 차지', 단계 이름 '풀이 못 늘어남', 'WAS 마다 이미 열린 연결 몇 개만 남고' | 개요 '세션 200 개를 띄워 WAS 풀이 쥐지 않은 DB 연결 자리를 다 차지', 주입 '자리를 얻은 psql 이 각자 연결 하나를 쥔 채(자리를 얻지 못한 psql 은 끝난다)', 첫 단계 '작업 세션과 그사이 늘어난 WAS 풀 연결이 DB 연결 자리를 다 채우고', 단계 이름 '새 연결이 막힘', 둘째 단계 글은 화면에서 볼 현상으로 'DB 서버 연결 표본의 WAS 연결은 평시보다 늘지만 새 연결은 거절되고, 구절 검색은 몇 초씩 걸린다(느린 요청 줄)' | 실측(psql 161, 앱 백엔드 합 약 39 추정), 풀 기전은 design_notes '풀:' 줄로 |
| story_ko.design_notes | 쌍 '같은 시작 시각 창', 판정 '모의 … 열린 연결 10', 대조 'F92-R 은 … 3초 실패와 연결 증가' | 쌍은 창이 달라진 것을 적음, 판정은 옛 모의 표시와 녹화 결과, 로그 감시 건너뜀, 새 '녹화 실측' 줄과 '풀:' 줄, 대조 'F92-R 은 … 3초 실패(Pool empty)이고 psql 한둘, postgres 프로세스가 WAS 연결과 함께 늘고 CPU 포화 없음(WAS 연결은 두 시나리오 모두 늘 수 있어 가르지 못함)' | 같은 까닭 |

진행 대본 메모(근거 칸 아님)도 같은 뜻으로 맞췄다: entry_status 메모(자리가 차기 전에 연 연결, 풀 크기 합 80, MaxRequestWorkers 한 번), 조회 비율 메모(옛 모의 표시와 녹화 틱), 성공 메모(작업 세션과 늘어난 풀 연결이 자리를 채움, 옛 모의 표시, 녹화 결과, 문턱 그대로), 배제(load-not-delivered) 메모의 '열린 연결 수보다 많은 요청이' → '두 WAS 풀 크기(합 80)보다 많은 요청은 거절되거나 3초 안에 끝나', abort 메모('합 십여 개' → '합 80', 녹화 결과). 실행 표 행과 장부 §4-1 행도 같은 뜻으로 고쳤다. 큐 note 는 이 사실을 담지 않아 그대로 두었다.
