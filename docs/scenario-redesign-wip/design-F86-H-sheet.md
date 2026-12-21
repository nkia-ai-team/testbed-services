# F86-H 설계 시트: 민원 포털 DB 서버의 이관 대조 작업이 DB 연결 자리를 다 써 WAS 풀이 새 연결을 열지 못함

> 상태: 후보(ready, stage candidate, 녹화 대기). 반복 17 재시도(2026-12-21, 지휘 세션 지시 'civil-petition 쪽 2', 첫 후보 F72-Q 폐기 뒤).
> 정답지 `scripts/scenarios/registry/scenario-metadata.json` F86-H, 진행 대본 `registry/controllers.json` F86-H,
> 주입 계약 `scripts/scenarios/profiles/vmdb_workload_executor.py:21-33`(CONTRACTS["F86-H"]), 실행 몸체 `vmdb_executor_common.py:1395-1493`(SLOT_FILL_BODY).

## 1. 한 문단 요약과 비유

민원 포털(civil-petition, SMS + NMS 테스트베드)의 DB 서버(PostgreSQL 16, db01, 192.168.126.11)는 연결 200 개(max_connections, 그중 셋은 슈퍼유저 몫)를 받는다. 평시 두 WAS(Tomcat, was01 192.168.125.11, was02 192.168.125.12)는 풀마다 연결 약 다섯을 쥐고, 필요하면 풀 상한 40 까지 새 연결을 연다. 옛 민원 이관 자료의 중복 대조 작업(유닛 legacy-import-match)이 db01 에서 postgres 계정으로 작업자 200 을 띄우고, 작업자마다 psql 세션 하나로 민원 표 전체 제목 LIKE 세기를 1초 쉬고 되풀이한다. 작업은 몇 초 안에 풀이 쥐지 않은 연결 자리를 다 차지하고 서버가 가득 차도 물러서지 않는다. 그 뒤 WAS 는 이미 연 연결만 쓸 수 있고, 작업의 훑기가 db01 CPU 를 채워 그 연결 위의 무거운 읽기(구절 검색)가 몇 초로 느려진다. 빈 열린 연결이 없을 때 온 요청은 풀이 새 연결을 열려다 PostgreSQL 에 바로 거절되어 5xx 가 된다(트랜잭션 밖 경로는 503, 트랜잭션으로 도는 신청과 담당자 처리는 대개 500). 12분 뒤 작업을 멈추면 세션이 끝나고 풀이 다시 연결을 열어 회복한다.

비유: 구청 민원실 창구 200 개 가운데 직원 몇이 늘 쓰던 창구 다섯씩만 쥐고 일한다. 이관 업무 담당이 일꾼 200 명을 한꺼번에 보내 빈 창구를 모두 차지하고, 일꾼은 서류를 한 장씩 오래 뒤적인다. 직원은 쥐고 있던 창구만 쓸 수 있고, 손님이 몰리면 새 창구를 얻지 못해 손님을 돌려보낸다.

## 2. 원본 사례

- **GitHub, 2026-10-06**, 월간 가용성 보고(2026년 10월) 사고 "October 06 19:57 UTC (lasting 3 hours and 43 minutes)". 링크: https://github.blog/news-insights/company-news/github-availability-report-october-2026/ (2026-12-21 원문 읽음, 자료 문서 `docs/ref-real-world-incidents.md` M20 에 더함)
- 원문 사실(2026-12-21 review-19a 가 원문을 다시 받아 확인한 문장 포함): "These queries took much longer than usual and, together with normal traffic, used all of the database's available connections". "A surge in migration activity caused GitHub Enterprise Importer to send a burst of very large queries to a shared database." 그 질의가 "used all of the database's available connections, preventing other github.com features relying on the same database from completing their requests" "The importer did not reduce its load when the database became overloaded." 영향 "At the peak, about 1.3% of all requests failed or timed out, and about 6.4K organizations saw at least one failed or slow request." 회복 "The impact ended within minutes, once the importer finished its queued queries". 완화: 질의를 작은 묶음으로 나눠 돌리는 수정이 나갈 때까지 기업 이전을 멈춤. 후속: 질의를 작고 고정된 크기로, 가져오기 도구의 자동 물러남(backoff), DB 경보.
- 같은 원본을 쓴 기존 시나리오: 없음(장부, rejected 검색). 같은 기전을 쓴 시나리오: 없음(연결 자리 고갈은 처음이다. F86-R 은 같은 db01 작업 유닛이지만 행 잠금, F89-R 은 같은 새 연결 FATAL 이지만 계정 로그인 불가).

### 요소별 대응표

| 요소 | 원본(GitHub 2026-10-06) | 테스트베드 재구성(F86-H) |
|---|---|---|
| 촉발 계기 | 이전 활동이 몰려 가져오기 도구가 아주 큰 질의를 한꺼번에 보냄 | 이관 자료 중복 대조 작업이 작업자 200 을 한꺼번에 띄워 민원 표 전체 훑기를 되풀이 |
| 원인이 된 결함 | 가져오기 도구가 DB 과부하에도 부하를 줄이지 않음 | 작업이 병렬 수를 서버 연결 자리만큼 잡고 가득 차도 줄이지 않음(연결을 놓지 않음) |
| 전파 경로 | 공유 DB 의 연결을 다 써 같은 DB 를 쓰는 기능이 요청을 끝내지 못함 | db01 의 연결 자리를 다 써 WAS 풀이 새 연결을 열지 못함, 훑기가 CPU 를 채워 열린 연결이 오래 붙잡힘 |
| 사용자 증상 | 요청의 약 1.3% 가 실패하거나 시간 초과(로그인, 저장소, PR, API) | 포털 여러 경로의 요청 일부가 바로 5xx(조회, 검색, 목록, 통계, 로그인은 503, 신청과 담당자 처리는 다른 5xx 일 수 있음, 몫은 시각과 열린 연결 수에 따름) |
| 원본의 탐지 경로 | 자동 감시가 실패를 잡아 당직을 호출("Automated monitoring detected the failures and paged our on-call engineers."), 후속에 DB 경보를 더함 | (재구성) db01 syslog 의 작업 유닛 시작 줄, 프로세스 표본의 psql, postgres 급증, CPU 포화, PostgreSQL 로그 감시의 연결 거절 FATAL, 앱 ERROR, 접근 로그 5xx |
| 완화와 복구 | 밀린 질의가 끝나자 몇 분 안에 풀림, 이전을 멈추고 작은 묶음으로 고친 뒤 재개 | cleanup 이 12분 뒤 유닛을 멈추고 세션을 끝냄 |

### 원본과 재구성의 차이(숨기지 않음)

1. 원본의 가져오기 도구는 공유 DB 를 쓰는 별도 서비스다. 재구성의 작업은 DB 서버 위에서 postgres 계정으로 돈다(작은 기관에서 운영자가 DB 서버에서 일회성 작업을 돌리는 꼴). 관측은 작업이 DB 서버의 프로세스 표본과 syslog 에 남는 쪽이 된다.
2. 원본은 질의가 읽기인지 쓰기인지 밝히지 않는다. 재구성은 읽기(제목 LIKE 세기)를 골랐다. 문장 목록은 실행기 고정 목록(`vmdb_executor_common.py` STATEMENTS)에서만 고른다.
3. 원본은 작업이 슈퍼유저 예약 자리까지 썼는지 말하지 않는다. 재구성은 postgres 계정이라 예약 자리까지 차지한다(앱 계정 거절 문구는 둘 중 하나가 된다).
4. 원본의 회복은 도구가 밀린 질의를 끝낸 것이다. 재구성은 12분에 cleanup 이 작업을 멈춘다.
5. 원본은 공유 DB 하나라 전체 요청의 1.3% 였다. 재구성은 포털 전체가 db01 하나에 기대 실패 몫이 더 크다.
6. 원본은 평소보다 훨씬 오래 걸린 큰 질의가 연결을 쥐었다(질의가 끝나면 연결이 풀림). 재구성은 작업자마다 연결 하나를 계속 쥔 채(질의 사이 1초 쉬는 동안에도) 무거운 읽기를 되풀이한다. 연결이 다 쓰여 같은 DB 를 쓰는 요청이 끝나지 못하는 고리는 같다.

## 3. 숫자 근거 (원칙 2)

`python3 ~/.claude/skills/testbed-scenario-create/scripts/scenario-stats.py <WT>`(2026-12-21 20:2x KST, 후보 넣기 전, 정식 + 후보 143):

- 서비스: civil-petition 25, commerce 40, core-banking 39, food-delivery 39 → 민원이 가장 적다(지휘 세션 지시도 민원).
- 묶음: A 13, B 7, C 6, D 19, E 4, F 5, G 21(14%), H 2, I 2, J 21, K 6, L 10, M 1, N 0, O 4, P 18, Q 4. 20% 상한(28.6)에 닿은 묶음 없음. 이 후보 주 묶음 **E 4 → 5(3%)**, 보조 A.
- 정답 위치: **내부 배치 작업 4 → 5(3%)**. 결제 경로 14(9%) 무관.
- 민원 T 안에서 정답 자리: 라우터 4, db01 8(DB 인스턴스, 표, 계정, 노드, 내부 배치 작업 F86-R), web01 1, WAS 1. 이 후보도 db01 이지만 정답 위치는 DB 인스턴스나 표가 아니라 작업이다(장부 §2-1 '내부 배치 작업' 정의: 일회성 작업이 공유 DB 를 감당할 수 없는 양으로 불러 풀을 묶은 꼴).
- 단순 규칙 적중률(`--candidate F86-H`): **통과**. 변경 원인 몫 61.5% → 60.0%(하한 30%), 규칙 정밀 모두 띠(75%) 안.
- 왜 이 후보인가: E(처리 용량 초과) 묶음이 적고(4), 연결 자리 고갈은 VM 도메인에 없던 기전이며, F86-R 과 겉 증상(db01 작업 유닛 뒤 포털 5xx)이 같아 관제 AI 가 "작업이면 잠금" 으로 찍지 못하고 거절 문구와 자원 모양으로 갈라야 한다(H 의 가치).

### 3-1. 후보 목록(3단계, 버린 까닭 포함)

| # | 후보(실제 기전 × 부품) | 원본 | 결과 |
|---|---|---|---|
| 1 | db01 이관 작업이 연결 자리를 다 씀(E, 내부 배치 작업) | GitHub 2026-10-06 | **채택(F86-H)** |
| 2 | WAS 풀 크기를 키운 설정 롤아웃이 DB max_connections 를 넘김(G, 민원 포털 앱) | 공식 사후 보고 못 찾음(웹 검색 2회: Fly.io 연결 고갈은 연도 없음, Buttondown 0024 는 계기 없음) | 원칙 1 로 버림 |
| 3 | web01 Apache 균형기 능동 건강 검사(mod_proxy_hcheck)를 없는 경로로 켜 두 WAS 를 뺌(G, 민원 웹 서버) | Spreedly 2023-01-25(헬스 엔드포인트를 앱 배포가 지움) | 원본은 앱 쪽 변경이라 기전 고리가 다르고(원칙 1), F94-R(같은 웹 서버 균형기가 멀쩡한 WAS 를 뺌)과 같은 자리, 같은 증상이라 버림 |
| 4 | WAS 한 대가 연결은 받고 답하지 않음(SIGSTOP 꼴 회색 장애) | Google SRE 22장 | 웹 서버 작업자 150 이 읽기 상한 300초로 차 필수 중단(entry_status 0)에 걸림(운영 메모 4) |
| 5 | web01 WAF 꼴 정규식 규칙이 CPU 를 다 씀(G, 민원 웹 서버) | Cloudflare 2019-07-02 | 앞단 CPU 포화는 작업자 대기로 필수 중단에 걸림, mod_security 없음 |
| 6 | DB statement_timeout 을 인스턴스 전체에 낮게 씀(G, DB 인스턴스) | 공식 사후 보고 못 찾음 | 원칙 1 로 버림, F38-P(같은 ALTER SYSTEM 수단, 같은 db01 인스턴스)와 너무 가까움 |
| 7 | was01 업무 NIC 부분 손실(K, 노드) | Magic Pages 2026-10-20 | F72-Q(같은 원본, 같은 66 tap netem 꼴) 폐기 직후라 같은 원본 재사용을 피함 |
| 8 | WAS JVM 힙을 줄인 설정 롤아웃(G, 민원 포털 앱) | 공식 사후 보고 못 찾음 | 원칙 1, 그리고 F99-R(같은 /etc/default/tomcat10) 폐기 |
| 9 | DB 비밀번호 회전에서 한 WAS 만 새 값(O, DB 계정) | Cloudflare R2 2025-03-21 | F89-R 과 같은 정답 자리, 같은 계정, 열린 연결이 남아 피해 계산이 서지 않음 |

## 4. 인과 사슬: 코드와 인프라 위치

1. 작업: `vmdb_workload_executor.py:21-33` 계약, `vmdb_executor_common.py:1395-1493` SLOT_FILL_BODY(apply 가 유닛 안에서 `printf "%s\n" "<문장> \watch 1" | psql` 을 작업자 수만큼 띄움, 각자 연결 하나), 문장 `vmdb_executor_common.py:28-33` petition-title-scan.
2. 한도: `civil-petition/deploy/templates/db/tuning.conf:2` max_connections 200, superuser_reserved_connections 3(기본).
3. 풀: `civil-petition/deploy/templates/was/petition-context.xml:9-17`(initialSize 5, minIdle 5, maxActive 40, maxWait 3초, connectTimeout 3). Tomcat JDBC 풀은 빈 연결이 없고 크기가 maxActive 아래면 새 연결을 바로 열고, 실패하면 그 예외를 바로 던진다(기다리지 않음).
4. 느려지는 읽기: `PetitionRepository.java:63-70` searchPublic(제목 LIKE 와 기간). 부하기 `civil-petition/loadgen/script.js` phraseSearch(browse 15%, 로컬 실측 1일 45ms, 3일 68ms).
5. 앱 오류: `ApiExceptionHandler.java:23-27` DataAccessException → ERROR 'database access failed: <원인>' 와 503. 신청과 담당자 처리는 `PetitionRepository.java:29`, `:79` 의 @Transactional 이라 트랜잭션 시작에서 연결을 못 얻으면 CannotCreateTransactionException(DataAccessException 아님)이 나 이 처리기를 지나지 않는다: 대개 500 이고 'database access failed' 줄이 남지 않을 수 있다(review-19a 지적, 근거 칸은 5xx 로 씀). 앱 로그 줄 꼴(logback `%d %-5level [%thread] %logger - %msg`)에는 요청 경로가 없어, 여러 경로는 접근 로그 5xx 로만 본다.
6. 관측: `civil-petition/deploy/monitoring/log-monitors.json:73-80` PostgreSQL 감시(ERROR, FATAL 패턴), syslog 전달(유닛 줄).

### 4-1. 로컬 docker 시험(2026-12-21 20:28~20:33 KST, 104, postgres:16-alpine 16.15, `--cpus 4 --memory 3g`, max_connections 200, shared_buffers 512MB)

스크립트와 출력: `/home/sjbang/tmp/claude-1008/s/308439890501/scratchpad/f86h/trial.sh`, `trial.out`, `trial2.sh`, `trial2.out`. 표: 민원 꼴 petition 100만 행(405 MB, created_at 색인, receipt_no 유일), 앱 계정 app(슈퍼유저 아님).

| 확인 | 결과 |
|---|---|
| 작업 200 세션(postgres, `\watch 1`)이 자리를 차지하는가 | 약 30초 안에 작업 199 + 앱 1 = 클라이언트 200. 작업 세션은 끝날 때까지 연결을 쥠 |
| 앱 계정 새 연결의 거절 문구 | 'remaining connection slots are reserved for roles with the SUPERUSER attribute', 다 찼을 때 'sorry, too many clients already'. 둘 다 바로(FATAL) |
| 작업 전에 연 앱 연결의 질의 시간 | 구절 꼴(3일, 제목 LIKE) 58~68ms → 1.2~4.3초, 기본 키 조회 0.5ms → 0.5ms 안팎(가끔 0.1초) |
| 메모리 | 컨테이너 약 981 MiB(공유 버퍼 포함) |
| 작업 psql 만 멈춘 뒤 | 약 9초에 슈퍼유저 접속 가능, 끝내기 없이 세션이 다 사라지기까지 약 53초(하던 훑기를 마치고 'connection to client lost' FATAL) |

주의: 첫 시험(trial.out)에서 `pkill -f` 가 서버 프로세스 하나를 맞혀 postmaster 가 전체를 재시작했다(시험 도구의 실수). 실행기는 서버 프로세스에 신호를 보내지 않는다: 유닛 멈춤은 유닛의 cgroup(psql 클라이언트)만 끝내고, 세션은 pg_terminate_backend 로 끝낸다(`vmdb_executor_common.py` SLOT_FILL_BODY 머리 주석).

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): db01 서버 대상 `73343434-0302-468f-b738-643aec7ab84b`(그 위의 작업 유닛 legacy-import-match). 고쳐야 재발이 막히는 곳은 작업의 병렬 수와 물러남이다(원본 후속과 같은 층위).
- 계기(`trigger_target_id`): 근본과 같아 비운다.
- 부분 점수(`scoring.partial`): was01, was02, web01(오류가 크게 나는 곳).
- accept: db01, 서버 대상, 프로세스 대상 `57c91d56-…`(psql, postgres 급증), syslog 감시 `66d5e86a-…`(유닛 줄), cpu 대상 `60579e7c-…`(사용률과 부하 평균 상승), PostgreSQL 로그 감시 `17a5d386-…`(연결 거절).
- `beyond_data`: 작업이 무엇을 대조하는지, 왜 200 을 띄웠는지, 어느 세션이 자리를 쥐는지, 포털 문장이 CPU 를 얼마나 기다렸는지. 119 에 세션, 문장 데이터가 없다.
- 관제 AI 가 낼 수 있는 결론: "db01 에서 시작된 데이터 작업이 DB 연결 자리를 다 써(프로세스 수 급증, 연결 거절 FATAL) 앱이 새 연결을 못 열었다, 작업을 멈추자 회복". 코드 설계 결함 추론이 필요하지 않다. 작업이 왜 물러서지 않았는지는 데이터 밖이다.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 기대 |
|---|---|---|
| 감지 | web01 접근 로그 5xx(평시 0), 두 WAS 앱 로그 ERROR(평시 0), PostgreSQL 로그 감시 FATAL(평시 0), db01 CPU 와 프로세스 수 | 이벤트, 군집, 인시던트는 기대로만 적는다(합격 조건 아님) |
| 피해 판정(러너) | 상주 부하 접수번호 조회 비정상 비율 ≥ 0.2 이 3틱 | §9-3 모의 |
| RCA 증거 | db01 syslog 유닛 시작과 멈춤 줄, 프로세스 표본 psql 과 postgres 급증, CPU 와 부하 평균 상승, 연결 거절 FATAL(앱 계정), 앱 ERROR 의 같은 원인, WAS → db01 연결이 풀 상한 쪽으로 늘지 않음 | §7 |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

평시 값은 2026-12-21 20:2x~20:4x KST 119 조회다(T 녹화 밖: 그때 녹화는 S 의 F88-R). 장애 때 모양은 흔적 표(`ref-civil-petition-injection-traces.md`)에 vmdb.workload slot-fill 실측이 없어 **첫 실행에서 확인**한다.

| 단계 | 읽는 곳(표, 칸, 대상 번호) | 평시 | 장애 때 기대 |
|---|---|---|---|
| 1. 피해 | `lucida_logs_local` web01 접근 로그 감시 `d510390b-…`, 두 Tomcat 접근 로그 `69ebf84f-…`, `63de5bcc-…` 의 5xx | 0줄 | /petition/api 여러 경로 5xx(조회, 검색, 목록, 통계, 로그인은 503, 신청과 담당자 처리는 대개 500) |
| 2. 어디서 실패하나 | 두 WAS 앱 로그 감시 `5aad9fbb-…`(was01), `e466fa3e-…`(was02) | ERROR 0줄 | 'database access failed: org.postgresql.util.PSQLException: FATAL: …' 의 연결 자리 부족 문구(줄에 경로는 없다. 트랜잭션 경로의 실패는 이 줄 없이 Tomcat localhost 로그로 갈 수 있다) |
| 3. DB 는 무엇이라 하나 | PostgreSQL 로그 감시 `17a5d386-…` | 12-01 뒤 'too many clients', 'remaining connection slots' 0줄(질의 아래) | petition_app@petition FATAL 연결 거절이 장애 내내. 작업 시작 때 postgres@petition 같은 줄 몇 개, 멈출 때 세션 끝냄 줄 |
| 4. DB 서버는 어떤 상태인가 | db01 `sms.cpu.utilization`, `sms.cpu.load_average_1m`(cpu 대상 `60579e7c-…`), `sms.memory.*` | CPU 6시간 5분 평균 최대 약 30%, 1시간 평균 24.7~26.8%(12-21 19:30~21:25 KST, review-19a 재조회 포함), 1분 부하 최대 약 1.4 | CPU 사용률과 부하 평균이 녹화 앞 구간보다 크게 오름(설계 기대는 포화 근처: 작업 세션 약 190 이 표 훑기를 되풀이, 첫 실행에서 확인), 메모리 바닥 아님 |
| 5. 무엇이 DB 를 쓰나 | `process_snapshot` host_name 192.168.126.11(프로세스 대상 `57c91d56-…`) | postgres 프로세스 표본당 16~20(하루), postgres 계정 psql 7일(표본 보존 기간 전부) 0표본(pg_dump 8표본, 야간 백업) | postgres 계정 psql 과 postgres 프로세스가 각각 200 근처 |
| 6. 그때 db01 에서 무엇이 시작됐나 | `syslog_local` source_ip 192.168.126.11(syslog 감시 `66d5e86a-…`) | 유닛 줄은 sysstat-collect(10분마다), pg-table-stats(xx:05, xx:35), fwupd(하루 한 번 꼴) | 'Started legacy-import-match.service - Legacy petition import duplicate check.' 가 장애 시작 무렵, 멈출 때 Stopping, Stopped. 시각이 걸치면 pg-table-stats 가 연결을 못 얻어 실패 줄이 날 수 있다 |
| 7. 연결은 | `host_connections` host_name 192.168.126.11, local_port 5432, ESTABLISHED, remote_addr 별 | WAS 마다 표본당 평균 5.2, 최대 8~9(6시간) | 작업이 도는 동안 풀 상한(40) 쪽으로 늘지 않는다(풀이 더 열지 못함. 자리가 차는 몇 초 동안 녹화 앞 구간보다 몇 개 더 열 수는 있다, 12-21 시각별 최대 5~9, 09시 11, 7일 날별 최대 6~11). 작업은 유닉스 소켓이라 이 표에 안 나온다 |

이 길은 표본 데이터(트레이스, APM)에 기대지 않는다(이 도메인에는 없다). 5, 6 이 원인(작업)과 시각을, 3, 7 이 기전(연결 자리 고갈)을, 4 가 같은 작업의 부수 영향을 가리킨다.

119 조회 원문(2026-12-21, `q119-ch.sh`, `q119-vm.sh`):

```
SELECT toHour(ts + INTERVAL 9 HOUR) kst, uniqExact(ts) n, min(c) mn, max(c) mx FROM (SELECT ts, count() c FROM lucida.process_snapshot WHERE ts >= now() - INTERVAL 1 DAY AND host_name='192.168.126.11' AND name='postgres' GROUP BY ts) GROUP BY kst ORDER BY kst   -- 시각별 16~20
SELECT name, user, count() c, uniqExact(ts) t FROM lucida.process_snapshot WHERE ts >= now() - INTERVAL 10 DAY AND host_name='192.168.126.11' AND name IN ('psql','pg_dump') GROUP BY 1,2   -- pg_dump 8, psql 0
SELECT toDate(timestamp + INTERVAL 9 HOUR) d, severity_text, count(), countIf(body LIKE '%too many clients%'), countIf(body LIKE '%remaining connection slots%') FROM lucida.lucida_logs_local WHERE timestamp_date >= '2026-12-01' AND target_id='17a5d386-4f83-42c2-9e05-e7eecbafeb74' GROUP BY 1,2   -- 두 문구 0, 12-08/10 terminating, 12-12 No space(F85-R)
SELECT remote_addr, round(count()/uniqExact(timestamp),1) per, max(cc) mx FROM (SELECT timestamp, remote_addr, count() OVER (PARTITION BY timestamp, remote_addr) cc FROM lucida.host_connections WHERE timestamp >= now() - INTERVAL 6 HOUR AND host_name='192.168.126.11' AND local_port=5432 AND state='ESTABLISHED') GROUP BY remote_addr   -- 5.2/9, 5.2/8
SELECT app_name, substring(replaceRegexpAll(message,'[0-9]+','N'),1,100) m, count() FROM lucida.syslog_local WHERE received_at >= now() - INTERVAL 1 DAY AND source_ip='192.168.126.11' GROUP BY 1,2 ORDER BY 3 DESC   -- 평시 유닛 줄
SELECT received_at, app_name, message FROM lucida.syslog_local WHERE received_at >= toDateTime('2026-12-10 00:00:00') AND source_ip='192.168.126.11' AND message LIKE '%records-audit-export%'   -- 일시 유닛 Started/Stopping/Stopped 줄이 119 에 온다(F86-R 시험 실행)
max_over_time(avg_over_time({__name__="sms.cpu.utilization",host_name="192.168.126.11"}[5m])[6h:5m])   -- 30.06
max_over_time(avg_over_time({__name__="sms.cpu.load_average_1m",host_name="192.168.126.11"}[5m])[6h:5m])   -- 1.384
avg_over_time({__name__="sms.memory.free_size"|"cached"|"used",host_name="192.168.126.11"}[1h])   -- free 0.2 GB, cached 7.2 GB(공유 버퍼 2GB 포함)
```

### 7-1. 119 보강 후보(고치지 않는다)

- 연결 자리 사용률(PostgreSQL 의 pg_stat_activity 수 / max_connections)은 DPM 이 없어 119 에 없다. 프로세스 표본의 postgres 수가 대신한다.
- 유닉스 소켓 연결은 `host_connections` 에 안 나와, 작업의 연결 수는 프로세스 표본으로만 본다.

## 8. 감별

### 8-1. 증상이 겹치는 민원 시나리오와 가르기

| 시나리오 | 겹치는 증상 | 가르는 관측 |
|---|---|---|
| F86-R(db01 감사 내보내기 작업이 행 잠금) | db01 작업 유닛 시작 뒤 포털 5xx | F86-H 는 PostgreSQL 연결 거절 FATAL, CPU 크게 상승, postgres 프로세스 급증, WAS 연결이 풀 상한 쪽으로 늘지 않음. F86-R 은 FATAL 없음, CPU 는 xz 한 코어만큼 오르고 postgres 계정 psql 과 xz 는 하나씩(백엔드는 풀 연결만큼 는다), WAS 연결이 풀 상한 쪽으로 늘고 'Pool empty' 3초 실패, 가장 이른 5xx 가 담당자 처리 POST |
| F89-R(앱 계정 로그인 불가와 세션 끊기) | 앱 계정 새 연결 FATAL, 포털 5xx | F89-R 문구는 'is not permitted to log in', 운영자 sudo psql 줄, db01 자원 평시, 작업 유닛 없음 |
| F81-R(S, 유일 제약 삭제로 DB CPU 100%) | DB CPU 포화, 풀 고갈 | F81-R 은 운영자 sudo 줄, CPU 를 쓰는 것이 앱 연결, 연결 거절 FATAL 없음 |
| F83-R(db01 작업이 메모리 바닥) | db01 작업 유닛 뒤 포털 멈춤 | F83-R 은 메모리 바닥, SMS 보고 끊김, 재부팅. F86-H 는 보고가 이어지고 작업을 멈추자 회복 |
| F80-H(운영자 PostgreSQL 정지), F80-P(OOM) | 포털 전면 5xx, PostgreSQL FATAL | F86-H 는 postmaster 그대로, 'shutting down' 과 OOM 없음, 오류가 연결 거부가 아니라 자리 부족 FATAL, 열린 연결 위의 요청은 성공 |
| F72-H, F72-P, F82-R(라우터) | WAS 가 DB 를 못 씀 | 라우터 포트, trap, 설정 명령 줄 그대로, WAS 오류가 PostgreSQL 이 답한 FATAL |
| U7 미끼(web01 설정 재적용, WAS WAR 재배포) | 운영 변경 흔적 | 미끼는 운영자 sudo 줄과 서비스 재시작이고, 장애 시작과 회복 시각에 맞는 것은 db01 작업 유닛의 시작과 멈춤이다 |

### 8-2. 정답지 감별

- `must_support` 5개: 유닛 시작 줄과 psql 급증 / postgres 프로세스 급증, CPU 사용률과 부하 평균 상승 / 앱 계정 연결 거절 FATAL(pre_window 없음) / 두 WAS 앱 로그의 같은 거절 ERROR 와 여러 경로 5xx(줄 본문 시각) / 유닛 멈춤 뒤 FATAL 과 5xx 가 그치고 프로세스 수와 CPU 가 내려감.
- `must_rule_out` 7개: PostgreSQL 멈춤, 계정과 권한 변경, 메모리 고갈, 운영자 스키마와 설정 변경, 표 잠금 작업(F86-R), 망 경로, 웹 서버와 WAS 설정, 배포.
- 근거 칸은 방향과 문턱으로만 썼다(2026-12-09 규칙): 수치(16~20, 5.2, 30%)는 이 시트와 story_ko.design_notes 에만 둔다. 거절 문구는 둘 중 하나로 쓰고, 상태코드는 '5xx' 로 쓴다(앱 코드 `ApiExceptionHandler` 는 503 이지만 근거 칸에는 5xx).
- `contrast_with`: F86-R, F89-R, F81-R, F83-R, F80-H, F59-R/F59-P.

## 9. 러너 판정 조건과 강도, 부하 계산

### 9-1. 진행 대본

- 평가 모드, 설계 강도 하나(approved-fixed-f86-h), min_hold 12m, settle 60s, timeout 16m, max_injection_duration 20m.
- 성공: lookup_nonok_rate ≥ 0.2, 3틱. 배제: achieved_rps < 2.0, 2틱. 중단: entry_status = 0, 2틱. 회복: target 200, entry 200, lookups < 0.1, 2틱, 10m.
- `loadgen_restart_sensitive_recovery`: ["lookups-recovered"](민원 24개와 같은 값).
- `receive_tail_log_monitors`: PostgreSQL 감시, web01 접근, 두 WAS 앱, 두 Tomcat 접근(§9-5).

### 9-2. 시각 조건

- 부하 하루 모양(entrypoint.sh diurnal_pct)은 k6 1시간 반복 시작(T xx:41:18 KST)의 시각 값으로 한 시간 간다. 11:41 반복부터 21:41 반복까지 63% 이상(B 21~30, R 42~60 rps).
- `start_not_before_kst` 12:45, `start_not_after_kst` 21:14: 12:41 반복부터 20:41 반복까지(하루 모양 75% 이상)만 주입한다. 상한은 부하기 재실행 게이트(loadgen-rerun-gate.py 가 잡는 구간, 주입 − 2분부터 주입 + settle 60초 + 3틱 45초 + min_hold 12분 + 1분 + 회복 timeout 10분 + 2분, 약 26분 45초)가 21:41:18 반복을 품지 않는 마지막 시각이다(review-19a: 옛 상한 22:20 은 게이트 기준 실제 마지막 시작이 약 22:14 였다). 야간 배치(01:10, 02:20~05:00, 03:30)와 새벽 녹화 창(05:10~07:20 의 F81-R, F86-R, F92-R, F72-H)을 피한다.
- preflight 가 접수번호 조회 분당 1,500 미만이면 거절한다(75% 값 1,728). 계산: 분당 조회 = 60 × (0.3 × B + 0.45 × R). 37% 값(B 14, R 29)에서 1,035(F86-R 설계 때 12-10 00:10 KST 실측 1,023 과 맞음), 50% 값 1,269, 63% 값 1,512.

### 9-3. 피해 모의(손실 모형)

스크립트와 결과: `/home/sjbang/tmp/claude-1008/s/308439890501/scratchpad/f86h/sim.py`, `sim.out`, `sim2.py`, `sim2.out`. 모형: WAS 하나에 열린 연결 N 개(새 연결 불가), HTTP 요청 단위 포아송 도착(k6 여정 비중 그대로, 두 WAS 에 반씩), 빈 연결이 있으면 서비스 시간만큼 쥐고 없으면 바로 실패, 조회의 1% 는 없는 번호 404. 구절 검색 서비스 시간은 docker 시험 범위(1.2~4.3초)와 그 절반(0.6~2.0초), 나머지는 수 ms~0.6초. 30초 창, 15초 틱, 100회.

| 시각 값 | N=5 | N=6 | N=8 |
|---|---|---|---|
| 10시(50%) | 도달 100/100, 창 중앙값 0.46~0.61 | 100/100, 0.38~0.54 | 0.6~2.0초에서 0/100(0.22), 1.2~4.3초에서 100/100(0.41) |
| 12시(75%) | 100/100, 0.58~0.71 | — | 100/100, 0.36~0.54 |
| 16시(100%) | 100/100, 0.66~0.76 | — | 100/100, 0.46~0.62 |
| 21시(63%) | 100/100, 0.53~0.67 | 100/100, 0.45~0.60 | 97/100, 0.30~0.48 |

- 평시 열린 연결은 WAS 마다 표본당 평균 5.2, 최대 8~9(09시 11)라 N=5~10 을 본다. N=10 은 자리가 차는 몇 초 동안 풀이 더 연 경우다(review-19a 권고).
- N=10 추가 모의(`/home/sjbang/tmp/claude-1008/s/308439890501/scratchpad/f86h/sim3.out`, `sim4.out`): 12시(75%) 1.2~4.3초 100/100(0.43), 0.6~2.0초 문턱 0.3 에서 2/100(0.24), 16시(100%) 100/100(0.35~0.53), 21시(63%) 0.6~2.0초 0/100(0.18). 문턱 비교(12시 75%, 0.6~2.0초): N=8 은 0.2, 0.25, 0.3 모두 100/100, N=10 은 0.2 에서 100/100, 0.25 에서 93/100, 0.3 에서 2/100.
- 그래서 시작 창을 75% 이상 반복(12:45~21:14)으로 좁히고 문턱을 0.2 로 내렸다. 평시 30초 창 최대 약 0.055 라 0.2 는 평시와 떨어져 있다.
- 성공 도달 중앙값은 모두 약 60초(첫 30초 창이 차고 3틱).
- 모의가 평시의 튐(1분짜리 몰림)을 빼고 고정 흐름만 넣었으므로 실제 비율은 더 흔들릴 수 있다. (옛 판 기록) 문턱 0.3 은 가장 약한 경우(21시 값, N=8, 0.6~2.0초 창 중앙값 0.30)에 맞췄다.

### 9-4. 필수 중단(entry_status 0) 계산

- 0 은 신청이 10초 안에 답을 못 받을 때다. 새 연결이 필요한 신청은 PostgreSQL 이 바로 거절해 기다리지 않고 5xx(트랜잭션이라 대개 500)다(docker: FATAL 즉시).
- 열린 연결 위의 신청은 기본 키, 색인 문장이라 작업 중에도 1초 안팎이다(docker: 기본 키 0.5ms 그대로, 가끔 0.1초).
- 웹 서버 작업자 150: 오래 걸리는 요청 수는 두 WAS 풀의 열린 연결 수(합 10~18)를 넘지 못하고, 나머지는 몇 ms 안에 끝난다. 바쁜 시각 90 rps × 평균 수십 ms 로 작업자는 수십 개를 넘지 않는다.
- 그래서 필수 중단 확률은 작다. 단 첫 실행에서 entry_status 를 확인한다(큐 note).

### 9-5. 로그 감시 밀림

실패마다 PostgreSQL FATAL 한 줄, 앱 로그 ERROR 와 원인 줄(스택의 'Caused by: …PSQLException' 줄도 패턴에 맞음), 접근 로그 5xx 한 줄이다. 바쁜 시각(16시 값 90 rps, 실패 몫 0.6~0.75)에는 감시마다 분당 1,500~3,600 줄로 감시 하나의 전달 상한(약 1,000~1,450 줄, 운영 메모 7)을 넘어 12분 동안 쌓인 줄이 cleanup 뒤 30분을 넘겨 들어올 수 있다. 그래서 여섯 감시를 `receive_tail_log_monitors` 에 둔다. 정답지 근거 칸은 시각을 줄 본문 시각으로 읽게 썼다.

### 9-6. cleanup 네 경우(시험)

`test_ready_profile_executors.py` CivilPetitionVmExecutorTests `test_slot_fill_job_takes_the_slots_and_is_taken_back`(정상: preflight 거절 다섯, run, 두 번째 run 거절, 처음 3번 연결 거절에도 cleanup 성공, recovery), `test_slot_fill_is_taken_back_after_a_reboot_the_guard_and_leftovers`(재부팅 뒤, 유닛 없이 남은 세션(낡은 상태), 남은 가드 파일, 가드 발동과 연결 거절 중 되풀이). 샌드박스 psql 에 `\watch 1` 세션, max_connections, 연결 거절 흉내를 더했다(`vm_sandbox.py`).

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(GitHub 2026-10-06, 링크)와 요소별 대응표, 기전이 같다(작업이 DB 연결을 다 써 같은 DB 를 쓰는 기능이 요청을 끝내지 못하고, 작업은 물러서지 않음): §2
- [x] 분류 장부 갱신(§4-1 행, §6 기록), 묶음 E 5(3%), 정답 위치 내부 배치 작업 5(3%), 결제 경로 14(9%), 서비스 민원 26, 단순 규칙 적중률 통과: §3
- [x] 근본 원인 위치: 실행기 계약과 몸체 `file:line`, db01 tuning.conf, 풀 설정: §4
- [x] 근본 원인 흔적의 119 실조회: syslog 일시 유닛 줄 도착(F86-R 실행 12-10), 프로세스 표본 postgres, psql 평시 값, PostgreSQL 감시 FATAL 전달(12-08, 12-10, 12-12): §7
- [x] 핵심 증거가 표본 데이터(트레이스, APM)에만 있지 않다: 이 도메인에 없고 근거는 SMS, syslog, 로그 감시다
- [x] 계기의 흔적: 작업 유닛 시작 줄과 프로세스 표본(평시 postgres 계정 psql 0). 인공 지연 없음(느려짐은 작업의 실제 훑기가 CPU 를 쓰는 결과)
- [x] 정답이 관제 데이터로 낼 수 있는 결론이다: §5
- [x] 정답지 세 칸(근본 db01 작업, 계기 비움, 부분 점수 WAS 둘과 웹)
- [x] 감지, 피해 판정, RCA 증거가 각각 적혀 있다: §6
- [x] 주입 도구가 시나리오 id 를 남기지 않는다: 유닛 이름, 설명, application_name 이 중립 말(실행기 neutral_name, description 검사, 시험 `test_slot_fill_parameters` 가 stdin 에 id 가 없음을 확인)
- [x] 피해가 실제로 날 계산(풀 손실 모형, 시각 창, preflight 하한)과 필수 중단 계산: §9

## 13. 정답지 근거 칸 자체 점검 (2026-12-21, review-19b 뒤)

점검 대상: must_support 5, must_rule_out 7, distinguishing_evidence(영문, _ko), user_impact(영문, _ko), root_cause.mechanism 의 관측 도달 경로, related_scenarios.contrast_with 6. 각 문장에서 "그대로, 같다, 없다, 늘지 않는다, 정확한 값, 상태코드 글자, 순서" 꼴을 골라 평시 잡음(§7 평시 값, vm-testbeds.md "119 의 실제 꼴", 운영 메모 2-1 평시 타이머)과 이 장애 자신의 기전(§4, §9)에 부딪히는지 보았다. VM 직접 조회는 하지 않았다(119 와 저장소만).

| 칸 | 단정 꼴 | 평시 잡음과 부딪히나 | 자기 기전과 부딪히나 | 결론 |
|---|---|---|---|---|
| must_support 0 | 유닛 시작 줄, psql 이 pre_window 보다 훨씬 많음 | 평시 postgres 계정 psql 7일(표본 보존 기간 전부) 0표본(pg-table-stats 는 runuser 로 짧게 돌아 표본에 안 남음) | 작업자 200 이 장애 내내 psql 로 떠 있음 | 유지 |
| must_support 1 | postgres 프로세스 수 pre_window 최대보다 뚜렷이 많음, CPU 와 부하 평균이 pre_window 보다 크게 오름(방향) | 평시 16~20(한 번 28), CPU 1시간 평균 24~27%, 부하 최대 약 1.4 | 세션 약 190 이 훑기를 되풀이. 절대 수준(포화)은 근거 칸에 없음(review-19a) | 유지 |
| must_support 2 | 앱 계정 연결 자리 거절 FATAL, pre_window 에 이 문구 없음 | 12-01 뒤 두 문구 0줄, 감시 FATAL 은 시나리오 실행 때만 | 풀이 늘려 할 때마다 거절. 문구는 둘 중 하나로 씀 | 유지 |
| must_support 3 | 두 WAS 앱 로그 'database access failed' ERROR, 접근 로그 여러 경로 5xx(줄 본문 시각) | 평시 0줄 | 트랜잭션 경로는 ERROR 줄 없이 다른 5xx 일 수 있으나 트랜잭션 밖 경로(조회, 검색, 목록, 통계, 로그인)가 두 WAS 모두에서 ERROR 를 남김. 경로는 앱 줄이 아니라 접근 로그로 봄(review-19a) | 유지 |
| must_support 4 | 멈춘 뒤 앱 계정 거절 FATAL 이 그치고, 5xx 가 몇 분 안에 pre_window 수준으로, 프로세스 수와 CPU 가 내려가는 쪽 | 평시 5xx 0 근처. 미끼(설정 재적용, WAR 재배포)가 드문 5xx 를 낼 수 있어 "그친다" 를 5xx 에는 쓰지 않고 "pre_window 수준으로" 로 씀 | 멈춘 뒤 작업 세션이 훑기를 마치거나 끝내져 자리가 빔(docker 9초에 슈퍼유저 접속). 작업 쪽 FATAL(postgres 계정)은 멈출 때 날 수 있어 "앱 계정" 으로 좁힘 | 고침(5xx 를 '그친다' 에서 'pre_window 수준으로 줄어든다' 로) |
| must_rule_out 0 | postmaster pid 그대로, 'shutting down'과 OOM 줄 없음, 오류 원인 문구가 Connection refused 아님 | 평시 재시작 없음 | 작업은 서버 프로세스에 신호를 보내지 않음(SLOT_FILL_BODY), 메모리 docker 약 1 GiB | 유지 |
| must_rule_out 1 | 거절 문구가 로그인 불가, 비밀번호, 권한 문구 아님, 계정, 권한 sudo psql 줄 없음, 성공 요청이 남음 | 평시 db01 auth.log sudo 는 systemctl status, tail 뿐 | 열린 연결은 DB 가 끊지 않음. "풀의 열린 연결은 끊기지 않는다" 는 풀의 idle 퇴출(minEvictableIdle 60초)과 부딪힐 수 있어 "DB 가 앱 세션을 끊지 않는다" 로 고침 | 고침 |
| must_rule_out 2 | SMS 보고 이어감, OOM 줄과 재부팅 없음 | 평시 없음 | 메모리 바닥 기전 없음(preflight 가용 2 GiB) | 유지 |
| must_rule_out 3 | 설정, 스키마 sudo 줄 없음, CPU 증가가 앱 연결 증가 탓 아님 | 평시 sudo 꼴 위와 같음 | "(연결 표본 그대로)" 는 자리가 차는 몇 초 동안 풀이 몇 개 더 열 수 있고(§7 7행, §9-3 N=10) idle 퇴출로 줄 수도 있어 깨질 수 있었다 → "(연결 표본의 WAS → db01:5432 연결이 풀 상한(40) 쪽으로 늘지 않는다)" 로 고침(review-19b 차단) | 고침 |
| must_rule_out 4 | 연결이 풀 상한 쪽으로 늘지 않음(몇 개 늘 수 있음), 'Pool empty' 아님 | 평시 WAS 마다 표본 최대 5~9(09시 11) | 풀 크기가 40 에 닿을 수 없어 'Pool empty' 가 나지 않음. "같은 자릿수" 는 10 을 넘으면 글자대로 깨져 뺌(review-19b) | 고침 |
| must_rule_out 5 | 라우터 설정 변경 명령 줄 없음, 인터페이스가 내려간 채 아님, 오류 원인에 연결 자리 부족 FATAL | 라우터는 평시에도 운영 명령 줄과 짧은 거짓 DOWN 이 있음 | 바쁜 DB 에서 로그인 시간 초과(loginTimeout 3초) 문구가 섞일 수 있음 | 고침("설정 명령 줄" 을 "설정을 바꾸는 명령 줄(nft, tc, ip link 꼴)" 로, 짧은 거짓 DOWN 허용, "시간 초과가 아니라" 를 "FATAL 이 있다(시간 초과 문구가 섞일 수 있다)" 로) |
| must_rule_out 6 | 두 WAS 모두 DB 거절로 실패, 회복이 작업 멈춘 뒤 | 미끼 WAR 재배포가 한 WAS 를 재시작할 수 있음 | 회복 시각은 유닛 멈춤 줄과 맞음 | 유지 |
| distinguishing_evidence | 유닛 줄, 프로세스 수, CPU 와 부하 평균 상승(방향), OOM 없음, postmaster 그대로, pre_window 에 연결 자리 거절 없음, ERROR, 5xx, 연결이 풀 상한 쪽으로 늘지 않음, DB 를 바꾸는 sudo 없음, 5xx 몰림의 시작이 유닛 시작 뒤 | "small, steady number" 는 평시 한 번 28 이 있어 "far fewer" 로, "no FATAL lines in the pre-window" 는 "no connection-slot refusals" 로 좁힘. "5xx begin after the start line" 은 미끼의 드문 5xx 와 부딪힐 수 있어 "여러 경로 5xx 가 몰리기 시작하는 것" 으로 | 순서는 인과(거절은 작업이 자리를 채운 뒤에만 남)에 필요한 것만 둠 | 고침 |
| user_impact | 큰 몫이 5xx, 대부분 연결을 기다리지 않음, 트랜잭션 밖 503, 트랜잭션 경로 다른 5xx 가능, 무거운 검색이 작업 전보다 오래 걸림, 거절된 신청은 저장 안 됨, 열린 연결 신청은 보통 저장 | 해당 없음 | "몇 초" 는 docker 근거뿐이라 방향으로(review-19b). 로그인 시간 초과 가능성 때문에 "모두 바로" 를 "대부분" 으로. 거절된 신청은 트랜잭션 시작에서 실패해 INSERT 전이라 저장되지 않음 | 고침 |
| mechanism 관측 도달 경로 | 유닛 줄, psql 과 postgres 급증, CPU 와 부하 평균 상승, FATAL, ERROR, 여러 경로 5xx | 평시와 겹치는 단정 없음 | 5xx 를 "트랜잭션 밖 503, 트랜잭션 다른 5xx" 로 | 유지(1차에서 고침) |
| contrast_with | F86-R 은 CPU 가 xz 한 코어만큼 오르고 WAS 연결과 백엔드가 풀 상한 쪽으로 늘며 postgres 계정 psql 과 xz 는 하나씩(F86-R 정답지 description, must_support 와 맞춤), F89-R 은 작업 유닛과 postgres 급증 없음, F80-H 대조의 "열린 연결 위 요청은 성공한다" 를 "성공하는 요청이 남는다" 로 | 해당 없음 | 남의 시나리오 서술은 그 정답지 글에 맞춤 | 고침 |

남는 위험(근거 칸 밖, 큐 note 와 §9 에 적음): 자리가 차는 동안 풀이 더 열어 WAS 마다 열린 연결이 10 을 넘으면 문턱 0.2 근처까지 피해가 줄 수 있다(N=10, 덜 느려지는 경우 창 중앙값 0.24). 첫 녹화에서 연결 수를 확인하고 10 을 넘으면 문턱과 강도를 다시 본다.
