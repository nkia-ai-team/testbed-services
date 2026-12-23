---
title: F38-P 설계 시트, 민원 포털에서 운영자의 SQL 세션이 DB 인스턴스 전체를 읽기 전용으로 만듦
status: Draft
owner: project
last_reviewed: 2026-12-09
tags:
  - scenario
  - design
  - operator-change
  - config
  - civil-petition
summary: 민원 포털(civil-petition, SMS + NMS 테스트베드) DB 서버 db01 에서 운영자 sysop 의 SQL 세션이 sudo -u postgres psql 로 인스턴스 설정 default_transaction_read_only 를 on 으로 써 넣고(ALTER SYSTEM SET) 다시 읽혀(SELECT pg_reload_conf()) 모든 세션의 트랜잭션이 읽기 전용이 되어, 민원 신청과 담당자 처리만 'cannot execute ... in a read-only transaction' 으로 몇 ms 안에 503 이 되고 조회, 목록, 검색, 로그인은 정상인 시나리오(Vapi 2025-01-21 재구성, F38-R 의 PostgreSQL 판)의 설계 근거.
---

# F38-P 설계 시트

- id `F38-P`, slug `f38-p-petition-db-instance-default-read-only`, 도메인 `civil-petition`(SMS + NMS 테스트베드)
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드, 녹화 대기 큐에 추가
- 주입 수단: 기존 실행기 `vmdb.lock` 에 새 모드 `read-only-default` 와 첫 계약(기존 모드 lock, drop-index, export, sequence-rewind, login-disable, column-rename 과 그 파라미터는 그대로). 동반 부하 없음(상주 부하가 피해를 낸다)
- 반복 7(이번 실행 목표: VM 테스트베드 두 도메인 20개, 이번 반복 도메인 `civil-petition`)

## 1. 요약과 비유

민원 포털은 웹(web01), WAS 두 대(was01, was02), DB(db01) VM 이 라우터 rt-core01 로 이어진 전통 3계층이고 SMS 와 NMS 로만 관제된다(트레이스, APM, DPM 없음). 두 WAS 의 Tomcat JDBC 풀은 연결을 며칠씩 쥐고(12-08 20:57 KST DB 재시작 뒤 WAS 마다 2 였고, 12-09 14:40 ~ 16:15 KST 실측은 WAS 마다 약 5 로 다시 찼다), 읽기 전용 여부를 스스로 정하지 않는다(`petition-context.xml` 에 defaultReadOnly 없음, Spring 은 readOnly 트랜잭션에서만 setReadOnly 를 부른다). 그래서 트랜잭션이 읽기 전용인지는 PostgreSQL 의 기본값 `default_transaction_read_only`(설치 기본 off)가 정한다.

운영자 sysop 의 SQL 세션이 db01 에서 이 기본값을 인스턴스 전체에 켠다:

```
sudo -u postgres psql -X -d petition -c "ALTER SYSTEM SET default_transaction_read_only = on"
sudo -u postgres psql -X -d petition -c "SELECT pg_reload_conf()"
```

ALTER SYSTEM 은 데이터 디렉터리의 `postgresql.auto.conf` 에 줄을 쓰고, 다시 읽기(SIGHUP)는 모든 백엔드가 다음 명령 전에 받아들인다. 그때부터 열린 풀 연결을 포함한 모든 세션의 새 트랜잭션이 읽기 전용이다. 민원 신청(INSERT)은 `ERROR: cannot execute INSERT in a read-only transaction`, 담당자 처리(SELECT ... FOR UPDATE)는 `ERROR: cannot execute SELECT FOR UPDATE in a read-only transaction` 으로 바로 거절되고 앱이 'database access failed' ERROR 와 503 을 낸다. 조회, 목록, 검색, 담당자 함, 통계, 로그인은 같은 연결로 그대로 성공하고 연결도 끊기지 않는다. 약 10분 뒤 운영자가 `ALTER SYSTEM RESET default_transaction_read_only` 와 다시 읽기로 되돌리면 다음 쓰기부터 성공한다.

비유: 도서관 사서가 자기 열람용 출입증만 '열람 전용' 으로 바꾸려다 건물 전체 출입 규칙을 '열람 전용' 으로 바꿨다. 사람들은 여전히 들어와 책을 볼 수 있지만 반납과 대출 창구만 모두 "열람 전용 시간입니다" 라고 거절한다. 건물(db01)도 창구 직원(PostgreSQL)도 멀쩡하고, 규칙을 바꾼 기록과 거절 기록이 둘 다 남는다.

## 2. 원본 사례

- **Vapi, 2025-01-21**, 공식 상태 페이지 사고 "Updates to DB are failing"(https://status.vapi.ai/incident/499408). 자료 문서 `ref-real-world-incidents.md` M1 에 이미 있다(F38-R 설계 때 더함). 이번에 자료 문서에 더한 것은 없다. 자료 문서가 옮긴 출처 사실:
  - 05:03:04 운영 데이터베이스에 커넥션 풀러를 거쳐 붙은 SQL 클라이언트가 의도치 않게 데이터베이스를 읽기 전용으로 만듦. 근본 원인: 읽기 전용 모드로 설정된 직접 SQL 클라이언트 연결이 풀러를 통해 그 설정을 모든 세션에 퍼뜨려 갱신, 삽입, 삭제가 막힘("A configuration error caused the production database to switch to read-only mode").
  - 05:05 쓰기 실패 시작, 05:18 오류가 쌓여 API 중단, 약 05:23 DB 재시작 시작, 05:33 완전 복구. 쓰기 30분 차단, API 15분 중단.
  - 재발 방지: 원인으로 의심되는 복제 작업 중지, DDL 과 역할 작업의 상세 감사 로그, 운영 DB 직접 접속 제거. DB 종류, 풀러 제품, 읽기 전용이 설정된 정확한 방식은 적혀 있지 않음.
- **F38-R 과 같은 원본, 같은 묶음 G, 같은 정답 위치 DB 인스턴스의 다른 도메인 변형이다(같은 기전).** F38-R(정식, food MySQL 에 운영자 root 세션이 `SET GLOBAL read_only = ON`)이 R 칸을 쓰고 H, P 칸이 비어 있어 P 를 썼다(같은 원인 다른 대상이라 R 의 성격이지만 R 칸이 차 있고, 엔진, 퍼지는 길, 관측이 달라 '일부만 비슷' 으로 둔다). F38-R 과 다른 점: (가) 관측이 SMS, NMS 데이터뿐이다(트레이스, APM, DPM, KCM 없음). (나) 엔진이 PostgreSQL 이고 읽기 전용이 인스턴스 전역 스위치(MySQL read_only)가 아니라 세션 기본값(default_transaction_read_only)이며, 파일(postgresql.auto.conf)에 남아 다시 읽기로 열린 세션까지 퍼지고 재부팅 뒤에도 남는다. (다) 원인 흔적이 운영자 sudo 줄(설정 문장이 그대로 보임)과 서버 로그 감시의 ERROR 줄이다. (라) 피해가 전면 주문 실패가 아니라 포털 요청의 약 17% 인 쓰기 경로에 한정된다.

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | 운영 DB 에 붙은 SQL 클라이언트의 읽기 전용 설정 | 운영자 sysop 의 SQL 세션(sudo -u postgres psql)이 ALTER SYSTEM SET default_transaction_read_only = on 과 pg_reload_conf() |
| 원인이 된 결함 | 한 클라이언트의 읽기 전용 설정이 풀러를 거쳐 모든 세션에 퍼짐('configuration error') | 읽기 전용 기본값이 인스턴스 설정으로 쓰이고 다시 읽혀 모든 세션(열린 풀 연결 포함)에 퍼짐 |
| 전파 경로 | 갱신, 삽입, 삭제가 막히고 오류가 쌓여 API 중단 | 두 WAS 풀 연결의 INSERT, SELECT FOR UPDATE 가 SQLSTATE 25006 으로 거절, 앱 503 |
| 사용자 증상 | 쓰기 실패 30분, API 15분 중단 | 민원 신청과 담당자 처리가 몇 ms 안에 503(옛 평시 포털 요청의 약 17%, 2026-12-09 새 평시는 로그인 없는 조회가 더해져 약 5~6%), 읽기와 로그인은 정상 |
| 원본의 탐지 경로 | 상태 페이지에 적혀 있지 않음(05:05 쓰기 실패 시작을 인지) | 재구성에서는: PostgreSQL 로그 감시의 읽기 전용 ERROR, 두 WAS 앱 ERROR, 접근 로그 쓰기 경로 503, db01 운영자 sudo 줄 |
| 완화와 복구 | DB 재시작 | 운영자가 ALTER SYSTEM RESET 과 다시 읽기(재시작 없이). 재시작만 하면 파일 줄이 남아 다시 읽기 전용으로 뜬다 |

원본과 다른 점(재구성이 고른 것):

1. 원본은 읽기 전용이 "풀러를 거친 세션 설정이 퍼짐" 으로 번졌다. 이 포털에는 풀러가 없고 Tomcat JDBC 풀이 연결마다 세션을 따로 쥐어, 한 세션의 SET 은 다른 세션에 퍼지지 않는다. 그래서 "한 클라이언트의 설정이 모든 세션의 기본값이 됨" 을 인스턴스 설정(ALTER SYSTEM)과 다시 읽기로 냈다(F38-R 이 MySQL 전역 설정으로 낸 것과 같은 선택).
2. 운영자가 왜 인스턴스 전체에 걸었는지(자기 세션만 읽기 전용으로 하려 했는지 등)는 원본도 재구성도 말하지 않는다. beyond_data 에 둔다.
3. 원본 복구는 DB 재시작이다. PostgreSQL 은 ALTER SYSTEM 이 파일에 남아 재시작으로 풀리지 않으므로 재구성의 복구는 RESET 과 다시 읽기다.
4. 원본 증상은 쓰기 실패 뒤 오류가 쌓여 API 전체가 멈췄다(05:18). 이 포털은 쓰기 실패가 몇 ms 안에 끝나 연결과 스레드가 쌓이지 않으므로 읽기 경로는 끝까지 정상이다(전면 중단으로 번지지 않음).

## 3. 숫자 근거 (2026-12-09 KST, `scenario-stats.py`, 정식 + 후보)

- 서비스: civil-petition(민원, T 와 S 합) 15, commerce 40, core-banking 39, food-delivery 39(합 133). 민원이 가장 적다. 지휘 세션 요청이 민원 두 도메인 20개이고 이번 반복은 `civil-petition`. T 의 기존 정식, 후보는 F72-P(라우터 ACL, K+G), F72-H(링크 끊김, K), F82-R(라우터 속도 제한, K+G), F83-R(DB 메모리 바닥, A), F80-H(DB 서비스 멈춤, P+B), F85-R(디스크 가득, A), F86-R(표 잠금, D), F39-P(웹 프록시 대상, G), F89-R(DB 계정, O) 아홉이다. DB 인스턴스 설정은 없다.
- 묶음: G(설정 오배포) 16(12%) → 17(13%). 20% 상한(약 27) 아래. 현실에서 가장 흔한 계기(설정 배포 31%, Google) 쪽이다. 가장 큰 묶음은 J 21(16%), D 18(13%).
- 정답 위치: DB 인스턴스 5(4%) → 6(4%). 결제 경로 합계 14(10%)와 무관.
- 단순 규칙 적중률(§3-1): 통과.
- 장부와 catalog 대조: 어긋난 id 없음(장부 맞출 것 없음).

이 후보를 고른 이유: T 의 아홉 후보 가운데 DB 쪽 원인은 자원(F83-R, F85-R), 멈춤(F80-H), 잠금(F86-R), 계정(F89-R)이고 인스턴스 설정은 없다. 또 T 의 아홉은 F86-R 을 빼면 모두 포털 전면 장애라, "쓰기만 즉시 실패하고 읽기는 정상" 인 부분 장애가 적다. 겉 증상(신청과 처리만 503, 읽기 정상)이 F86-R(같은 db01, SHARE 잠금으로 쓰기 대기)과 F88-R(S, 키 생성기 되돌림으로 기본 키 중복)과 같고 정답(DB 인스턴스 설정 대 표 잠금 대 표의 키 생성기)이 달라, 관제 AI 가 오류 문구와 기다림 유무를 읽어야만 맞힌다(관계 H 성격, §8). F89-R 의 후보 목록에서 2순위였다(묶음 G 가 O 보다 커서 뒤로 밀렸다).

### 3-1. 단순 규칙 적중률

`scenario-stats.py . --candidate F38-P`: **통과**. 세트 구성 변경 원인 14/26(53.8%) → 15/27(55.6%), 하한 30% 위. 규칙 1, 2, 6 정밀은 넣기 전과 같은 100%(미끼와 함께 75.0%, 이미 상한 초과 표시가 있던 줄이고 이 후보는 그 규칙들의 적중에 더하지 않는다: 적중률 11.5% → 11.1%), 규칙 5 적중률 42.3% → 44.4%. 판정이 차단이 아니므로 큐 note 에 조건을 적지 않는다. 규칙 1, 2, 6 의 기존 상한 초과는 권고로 보고에 옮긴다.

### 3-2. 후보 목록과 버린 이유 (3단계 넓게 뽑기)

부품 지도와 인프라 층, `ref-real-world-incidents.md` 기전에서 "실제 기전 × 부품" 으로 먼저 적었다. 부품은 db01(인스턴스 설정, 망 링크, 표), rt-core01(연결 추적, CPU), was01/02(호스트 방화벽, JVM 설정), web01(Apache 균형기), 부하기 다섯이다. 피해 판정은 `ref-civil-petition-injection-traces.md` T4 실측(같은 수단의 시험 실행)을 먼저 봤다. 숫자(0인 묶음, 적은 정답 위치, 적은 서비스 순)로 줄 세웠다.

| 순 | 후보 | 부품 | 묶음, 정답 위치 | 원본 사례 | 판정 |
|---|---|---|---|---|---|
| 1 | 운영자 SQL 세션이 ALTER SYSTEM default_transaction_read_only 와 다시 읽기로 인스턴스 전체를 읽기 전용으로, 신청, 처리만 실패 | db01 PostgreSQL 인스턴스 | G(16), DB 인스턴스(5) | Vapi 2025-01-21 | **채택** |
| 2 | 보안 정비가 db01 호스트 방화벽에 5432 허용 목록을 넣으며 was02 를 빠뜨림, 포털 절반 실패 | db01 호스트 방화벽 | K+G, 노드(14) | Harness 2024-09-01 | 다음 순위. T4 시험(r12b-fw)에서 피해(비정상 최대 53%)와 커널 [PG DENY] 줄이 섰다. 그러나 '규칙이 클라이언트 하나를 빠뜨림' 기전이 이미 넷(F71-H, F72-R, F72-P, F87-R)이고, 실행기가 운영자 경로가 아니라 root 로 적용해 변경 주체 흔적이 없다 |
| 3 | db01 업무 NIC 의 가상 링크가 지연(회색 장애), 로그인 시간 초과로 풀이 못 늘어 503 | db01 링크(66 tap) | K(6), 노드 | GitHub 2018-10-21(장애 조치 뒤 대륙 간 지연) | 버림(원칙 1). 원본의 지연 계기는 장애 조치(토폴로지 변경)라 링크 품질 저하와 기전이 다르다. 비변경 링크 지연의 공신력 있는 사례를 자료 문서에서 찾지 못했다. 또 T4 시험(300ms)의 흔적이 ICMP rtt 하나뿐이다 |
| 4 | db01 가상 링크 무작위 손실 | db01 링크 | K, 노드 | Magic Pages 2026-10-20 | 버림(원칙 3, 4). T4 시험(r18-vqloss, 20%)에서 ICMP 상태와 RTT 가 평시 안이고 카운터, 로그 감시 흔적이 없어 원인 흔적이 서지 않는다 |
| 5 | 라우터 연결 추적 표가 가득 차 새 흐름을 버림 | rt-core01 conntrack | A/K, 노드 | 자료 문서에 공식 사후 보고 없음 | 버림(원칙 1, 9). T4 시험(r23-rrct)에서 풀, 프록시, 부하기 연결이 다시 쓰여 새 흐름이 거의 없어 피해 기준 못 넘음(p95 10.9ms) |
| 6 | 라우터 CPU 고갈 | rt-core01 | A, 노드 | 자료 문서에 공식 사례 없음 | 버림(원칙 9). T4 시험에서 nms.cpu 100 인데 p95 9.6ms 그대로(전달은 softirq 가 먼저) |
| 7 | 분석 작업이 운영 DB 에 무거운 읽기를 되풀이해 DB CPU 포화 | db01 | F/E, 내부 배치 작업(4) | Slack 2025-11-01, Atlassian Bitbucket 2025-05-08 | 버림(원칙 9). T4 시험(r07-dbwork, 8세션 600초)에서 db01 CPU 99.9% 인데 비정상 0, p95 13ms. 포털 질의가 색인과 캐시로 짧아 CPU 몫 나누기로는 피해가 안 난다 |
| 8 | 동반 부하(마감일 몰림) | 부하기, web01 | E(4) | Google SRE 22장 | 버림(원칙 9). T4 시험(120 rps 10분)에서 비정상 0, p95 그대로 |
| 9 | WAS 실행 설정의 힙을 너무 낮게 내보냄 | was01, was02 | G+A, 민원 포털 앱 | 자료 문서에 공식 사례 없음 | 버림(원칙 1, 3). 공신력 있는 사례가 없고, APM, JMX 가 없어 힙 사용량이 119 에 없어 강도 계산이 서지 않는다 |
| 10 | Apache 균형기에 잘못된 헬스체크 주소를 넣어 두 WAS 를 모두 빼냄 | web01 | G(16), 민원 웹 서버(1) | 자료 문서 M11(헬스체크 오설정) | 다음 순위. mod_proxy_hcheck 를 켜는 새 실행기 동작이 필요하고, 같은 web01 의 G 인 F39-P 가 바로 앞 반복에 같은 겉 증상(웹 503, WAS 무요청)으로 들어왔다 |

이번 실행에서 막힌 후보(지휘 세션 전달): 없음. rejected 목록, 장부 §4-1, §5 에 같은 원본과 같은 주입이 없다(F38-R 은 같은 원본의 다른 도메인 정식이며 관계를 §2, §8, contrast_with 에 밝힘).

## 4. 인과 사슬 (코드와 인프라 위치)

1. 설치 기본: `civil-petition/deploy/templates/db/tuning.conf`, `listen.conf`, `logging.conf` 어디에도 default_transaction_read_only 가 없다(PostgreSQL 기본 off). postgresql.auto.conf 에 줄이 없다(실행기 preflight 가 확인).
2. 풀이 읽기 전용을 정하지 않는다: `civil-petition/deploy/templates/was/petition-context.xml:13-17`(defaultReadOnly 없음, 연결 최대 수명 없음). 앱의 쓰기는 `@Transactional`(readOnly 아님) 두 곳: `civil-petition/petition-web/src/main/java/com/civilpetition/web/PetitionRepository.java:28-36`(create, INSERT INTO petition ... RETURNING), `:78-83`(process, SELECT ... FOR UPDATE).
3. 주입: `scripts/scenarios/profiles/vmdb_lock_executor.py:93-100`(CONTRACTS F38-P), `scripts/scenarios/profiles/vmdb_executor_common.py:669-672`(op_apply_script, 운영자가 치는 두 줄), `:673-678`(op_remove_script, cleanup 의 RESET 과 다시 읽기), `:647-656`(undo_body, 가드), `:660-667`(remove, root 가 남은 것을 되돌리고 설정이 off 로 돌아올 때까지 기다림).
4. PostgreSQL: ExecutorStart 의 읽기 전용 검사가 INSERT 를 'cannot execute INSERT in a read-only transaction', 행 잠금이 있는 SELECT 를 'cannot execute SELECT FOR UPDATE in a read-only transaction' 으로 거절한다(SQLSTATE 25006, ERROR). 이 줄은 서버 로그 파일(`logging.conf:7-8` stderr 를 /var/log/postgresql/postgresql-16-main.log 로, `lc_messages 'C'` 영어 문구)에 남고 감시 패턴 `civil-petition/deploy/monitoring/log-monitors.json:74-79`(errorPattern '.*ERROR.*')로 119 에 간다. 다시 읽기의 'received SIGHUP', 'parameter ... changed' 와 ALTER SYSTEM 문장 줄(`logging.conf:43` log_statement ddl)은 LOG 수준이라 로컬에만 남는다.
5. 앱: `ApiExceptionHandler.java:23-26`(DataAccessException → 'database access failed: org.postgresql.util.PSQLException: ERROR: ...' ERROR 와 503). Spring 은 SQLSTATE 25006 을 분류하지 않아 UncategorizedSQLException(DataAccessException)이 된다. 읽기 경로는 JdbcTemplate SELECT 라 그대로 성공한다. 로그인(`PortalController.java:37-43`)은 SELECT 하나와 Tomcat 세션뿐이라 영향이 없다.
6. 운영자 sudo 줄: `log-monitors.json:23-27`(auth-log warnPattern 'sudo:.*COMMAND'), T 는 rsyslog 전달로 syslog_local 에도 간다.
7. 잠금: ALTER SYSTEM 은 표 잠금을 잡지 않고(설정 파일 쓰기용 내부 잠금뿐), pg_reload_conf() 는 신호만 보낸다. 그래서 lock_timeout 이 없어도 다른 세션을 줄 세우지 않는다(F90-R 의 RENAME 과 다름). 실행기 preflight 는 긴 트랜잭션을 볼 필요가 없다.

## 5. 원인 규정 (원칙 5, 6)

- 근본(target_id): db01 SMS 서버 대상 `73343434-0302-468f-b738-643aec7ab84b`. 결함을 가진 곳은 db01 PostgreSQL 인스턴스의 설정값 default_transaction_read_only 이고(정답 위치 DB 인스턴스), 이 도메인은 관제 대상이 서버 단위라 F80-H, F89-R 과 같은 층위로 서버 대상과 입도 node 로 둔다. 원인 줄이 남는 PostgreSQL 로그 감시 대상(`17a5d386-…`)과 auth.log 감시 대상(`0f14cf70-…`)도 accept 에 둔다.
- 계기(trigger_target_id): 근본과 같은 곳(db01 의 설정 변경)이라 비운다.
- 부분 점수(partial): 증상을 낸 was01, was02, web01(서버 대상 번호 포함).
- 원칙 6: 쓰기를 거절한 PostgreSQL 은 설정을 따랐을 뿐이고, 오류를 낸 WAS 와 웹은 피해자다. 고쳐야 재발이 막히는 곳은 인스턴스 전체를 읽기 전용으로 만든 설정 변경이다. 원본 사후 보고가 지목한 층위("A configuration error caused the production database to switch to read-only mode")와 같다.
- 원칙 5: 정답은 관제 데이터로 나온다(ERROR 문구가 '읽기 전용 트랜잭션' 을 말하고, 같은 때 운영자 sudo 줄이 ALTER SYSTEM SET default_transaction_read_only = on 을 담는다). 운영자의 의도는 데이터 밖이라 beyond_data 에 둔다.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 설계 예상 |
|---|---|---|
| 감지 | 접근 로그 5xx 급증(쓰기 경로), 두 WAS 앱 ERROR 급증, PostgreSQL 로그 감시 ERROR 급증(평시 0 근처) | 이벤트, 클러스터, 인시던트는 기대로만 적는다(합격 조건 아님) |
| 피해 판정(러너) | 상주 부하의 민원 신청 비정상 비율(loadgen.write_step_status_rate) | 평시 약 0, 장애 중 1.0 |
| RCA | db01 auth.log 감시와 syslog 의 운영자 sudo 두 줄, PostgreSQL 로그 감시의 읽기 전용 ERROR, 그대로인 연결, postgres 프로세스, db01 자원 | §7 |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

평시 값은 119 실조회(2026-12-09 KST, `q119-ch.sh`, 모든 질의에 timestamp_date 와 시각 범위). 12-08 은 다른 시험(F80-H 의 DB 멈춤, 설계 조사)이 섞인 날이라 평시 범위에서 뺐다.

| 단계 | 보는 곳(표, 칸, 대상 번호) | 평시 | 장애 때 |
|---|---|---|---|
| 1. 사용자 피해 | `lucida_logs_local`, target_id web01 접근 로그 감시 `d510390b-…`(ERROR = 5xx 줄), was01, was02 Tomcat 접근 로그 `69ebf84f-…`, `63de5bcc-…` | 12-01 ~ 12-07 web01 5xx 0줄, Tomcat 접근 5xx 0줄 | POST /petition/api/petitions 와 /petition/api/staff/petitions/<번호>/process 503 이 초당 약 2 ~ 5줄(옛 평시 상주 부하 27 rps 에서 HTTP 요청의 약 17%. 2026-12-09 새 평시도 쓰기는 baseline 흐름만이라 초당 수는 같고, 로그인 없는 조회가 더해진 전체 HTTP 요청으로는 약 5~6%, §9-1). 같은 감시 경로가 12-08 F80-H 시험에서 web01 1만 4천여 줄을 실제로 보냈다 |
| 2. 어느 층이 실패하나 | was01, was02 앱 로그 감시 `5aad9fbb-…`, `e466fa3e-…`(ERROR) | 12-01 ~ 12-07 ERROR 0줄(WARN 느린 요청 하루 1 ~ 130줄) | 'database access failed: org.postgresql.util.PSQLException: ERROR: cannot execute INSERT in a read-only transaction' 과 SELECT FOR UPDATE 꼴, 두 서버 같은 때. 같은 감시 경로가 12-08 에 WAS 마다 2만 9천여 ERROR 줄을 보냈다(실패 하나에 메시지 줄과 예외 줄 약 2줄) |
| 3. DB 가 왜 거절하나 | db01 PostgreSQL 로그 감시 `17a5d386-…`(ERROR) | 12-01 ~ 12-07 0줄(12-08 은 운영자 조회 오타 ERROR 2줄과 DB 멈춤 FATAL 14줄. 이 감시가 지금 119 로 줄을 보내는 것이 확인된 셈이고 도착 지연은 약 50초) | 'petition_app@petition ERROR:  cannot execute INSERT in a read-only transaction' 과 'petition_app@petition ERROR:  cannot execute SELECT FOR UPDATE in a read-only transaction' 이 쓰기마다 한 줄(STATEMENT 줄은 패턴 밖). 이 문구는 아직 실측이 없다(첫 실행 확인) |
| 4. DB 가 죽거나 끊었나 | 같은 감시의 FATAL, `syslog_local` hostname db01(systemd 줄), `process_snapshot`, `host_connections` target db01 local_port 5432 | FATAL 0, WAS 마다 ESTABLISHED 2(12-08 21시 ~ 12-09 05시 KST 시간별 최소, 최대 모두 2, 12-08 DB 재시작 뒤. 재시작 전에는 5 ~ 7). 12-09 14:40 ~ 16:15 KST 새 평시 실측은 host_connections 표본당 WAS 주소마다 5.1 ~ 5.2, db01 ESTABLISHED 19 ~ 20 | 그대로(FATAL 없음, 연결 그대로). F89-R(연결 끊김, FATAL), F80-H(프로세스 사라짐)와 가르는 핵심 |
| 5. 누가 무엇을 바꿨나 | db01 auth.log 감시 `0f14cf70-…`(WARN, sudo COMMAND), `syslog_local` hostname db01 app_name sudo | auth.log 감시 하루 179 ~ 197줄(12-01 ~ 12-07), 그 대부분이 CRON 세션 줄(12-05: 171)이고 운영자 sudo 는 systemctl status 와 PostgreSQL 로그 tail 하루 몇 줄(12-05 각 6). syslog sudo 줄 하루 12 ~ 36(psql 0). 날마다 흔들려 정답지는 녹화 앞 구간 대비로 쓴다 | "sysop : TTY=pts/N ; PWD=/home/sysop ; USER=postgres ; COMMAND=/usr/bin/psql -X -d petition -c 'ALTER SYSTEM SET default_transaction_read_only = on'" 과 "... -c 'SELECT pg_reload_conf()'" 줄(빈칸 든 인자를 작은따옴표로 감싸는 꼴, 12-08 08:47 ~ 08:49 UTC 같은 감시의 "COMMAND=/usr/bin/psql -X -q -d petition -c 'COPY petition TO STDOUT'" 실측과 같음), 앞에 운영자 ssh 로그인 |
| 6. 읽기는 되는가 | 1 과 같은 접근 로그 감시의 GET 경로 5xx, 앱 로그의 GET 요청 오류 | 0 | 0 그대로(읽기 경로가 같은 연결로 성공하는 것이 표 잠금, 망, 계정 원인과 가르는 근거) |

평시 잡음과 겹치는 말을 피한다: db01 에는 평시에도 운영자 로그인과 sudo 줄이 있다(점검). 그래서 정답지는 "운영자 줄이 없다" 가 아니라 "ALTER SYSTEM 줄" 로, "ERROR 가 없다" 가 아니라 "pre_window 에 없던 꼴" 로 쓴다. 러너 미끼(다른 도메인 재배포, S 의 WAS WAR 재배포, T 의 웹 설정 재적용이나 WAS WAR 재배포)가 녹화 중 다른 서버에 운영자 줄과 재시작 줄을 남길 수 있어, 정답지의 WAS 배제 문장은 "WAS 변경이 있더라도 시각과 실패 시작이 맞지 않고 DB 쪽 ALTER SYSTEM RESET 줄과 함께 회복" 으로 쓴다. 라우터의 평시 짧은 거짓 DOWN 이 있어 망 배제는 "ens21 linkDown trap 없음" 과 "같은 경로의 읽기 성공" 으로 쓴다. cleanup 은 운영자 sudo 두 줄(RESET, 다시 읽기)을 더 남기고 ERROR, FATAL 은 남기지 않는다(root 가 되돌리는 길은 setpriv 라 sudo 줄도 남기지 않는다).

## 8. 감별

### 8-1. 같은 증상의 다른 원인과 가르기

| 다른 원인 | 같은 점 | 가르는 관측 |
|---|---|---|
| F86-R 감사 내보내기의 SHARE 표 잠금(같은 db01) | 신청과 처리만 막히고 읽기는 지나감 | F38-P 는 쓰기가 기다리지 않고 몇 ms 안에 ERROR 로 끝나 풀이 차지 않고 읽기가 끝까지 정상이다. F86-R 은 쓰기가 잠금 뒤에 줄을 서 풀 40 이 차고 나머지 요청도 3초 기다림 끝에 실패하며 오류 문구가 연결 얻기 실패다 |
| F88-R 처리 이력 키 생성기 되돌림(S) | 신청과 처리만 503, 읽기 정상, 운영자 sudo psql 줄 | 오류 문구가 기본 키 중복('duplicate key value violates unique constraint')이 아니라 'read-only transaction' 이고, 키를 쓰지 않는 처리의 SELECT FOR UPDATE 도 실패한다 |
| F90-R 열 이름 먼저 바꾸기(S) | 일부 경로만 즉시 503, 운영자 sudo psql 줄 | F90-R 은 조회와 신청이 '없는 열' 로 실패하고 처리가 정상이다. F38-P 는 조회가 정상이고 모든 쓰기가 같은 읽기 전용 문구로 실패한다 |
| F89-R 앱 계정 로그인 불가(같은 db01) | 같은 운영자 sudo psql 줄, DB 쪽 거절 | F89-R 은 FATAL 과 연결 끊김으로 모든 요청이 실패한다. F38-P 는 FATAL 이 없고 연결이 그대로이며 쓰기만 실패한다 |
| F80-H, F85-R DB 멈춤, 디스크 가득(같은 db01) | DB 쪽 원인으로 포털 쓰기 실패 | systemd 줄, 'shutting down' FATAL, 'No space left on device' 가 없고 /pgdata, postgres 프로세스가 그대로이며 읽기가 정상이다 |
| F72-P, F72-H 라우터 접근 규칙, 링크 끊김 | WAS → DB 실패 | 같은 경로의 읽기가 성공하고, ens21 linkDown trap 과 라우터 설정 명령 줄이 없다 |
| F38-R food MySQL read_only | 같은 원본, 같은 꼴(쓰기만 거절) | 다른 도메인. F38-P 는 PostgreSQL 의 세션 기본값이라 오류 문구가 'read-only transaction' 이고 원인 흔적이 sudo 줄과 서버 로그 감시다 |

### 8-2. 정답지 감별(must_support, must_rule_out, contrast_with)

정답지 `must_support` 7개(운영자 sudo 두 줄, 읽기 전용 ERROR, 두 WAS 앱 ERROR, 쓰기 경로에 몰린 503, FATAL 없음과 연결 그대로, PostgreSQL 과 db01 그대로, cleanup 뒤 그침), `must_rule_out` 6개(잠금, 계정과 접속 허용, 스키마와 키, 멈춤과 디스크, 망과 라우터, WAS 변경), `contrast_with` 5개(F38-R, F86-R, F89-R, F88-R, F90-R).

**근거 칸 정정(2026-12-09, 사용자 결정, 스킬 `references/files-and-checks.md` 의 "정답지 근거 항목 쓰기")**: 정답지의 근거 칸(must_support, must_rule_out, distinguishing_evidence, user_impact, 원인의 관측 도달 경로)에서 숫자, 상태코드 글자, 정확한 순서와 시각을 녹화마다 확인할 수 있는 방향과 문턱으로 바꿨다. 상태코드는 5xx 로, '직전', '같은 초', '같은 분', '같은 때' 는 빼거나 '장애 시작 무렵', '장애 동안' 으로, 주입이 덜어 내거나 더하는 자원의 '평시와 같다' 는 '포화되지 않는다, 바닥나지 않는다, 오르지 않는다(내려갈 수 있다)' 로, 부하기 원천(초당 실패 건수, 실패 비율)은 119 에 없어 근거에서 뺐다. db01, dbsvr01, WAS CPU 절대값은 평시 부하를 올리는 작업이 진행 중이라 근거에 쓰지 않는다. 뺀 설계 수치는 이 시트의 다른 절과 정답지 story_ko.design_notes 마지막 항목에 기록으로 남는다. 이 시나리오에서 뺀 것: 503 과 읽기 200, 쓰기 실패 약 17%, 초당 약 2 ~ 5줄, 평시 연결 'WAS 마다 약 2', '몇 초 안에', '몇 ms', ICMP 1. 2차 평가 반영: '쓰기 시도마다 한 줄씩' 을 '쓰기 시도를 따라 이어진다' 로, /pgdata 는 '가득 참 근처로 가지 않는다' 로 적었다. 3차 정정: 느린 요청 WARN 은 평시에도 담당자 함 조회가 문턱을 조금 넘어 시간당 수십 줄 날 수 있어(119 12-04 15~21시 KST, was01 최대 63, was02 최대 88) '쓰기 경로(POST)에 몰리지 않는다' 로, ICMP 는 '내려간 채로 있지 않다' 로 적었다.

### 8-3. 미끼와 "운영자 변경 줄 = 정답" 지름길

이 후보는 운영자 변경이 원인이고 그 줄이 정답 서버에 있다. 그러나 같은 db01 에서 운영자 sudo psql 줄로 시작하는 후보가 이미 셋(F89-R 계정, 그리고 S 의 F88-R, F90-R 은 dbsvr01)이고 정답 위치가 각각 다르다(DB 계정, DB 테이블(민원 이력), DB 테이블(민원)). "db01 에 운영자 줄이 있다" 만으로는 인스턴스, 계정, 표를 가를 수 없고, 줄의 내용(ALTER SYSTEM)과 ERROR 문구를 함께 읽어야 정답 위치가 선다. 단순 규칙 1, 2, 6 의 적중에는 더하지 않는다(§3-1).

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유와 크기 (HTTP 요청 단위)

- 읽기 전용은 세션의 다음 트랜잭션부터 적용된다. 풀 연결은 끊기지 않고, 다시 읽기 신호를 받은 뒤의 쓰기가 모두 실패한다. 실패는 질의 한 번 왕복(수 ms)이라 연결과 Tomcat 스레드를 붙잡지 않는다. 그래서 피해는 쓰기 요청의 비율로 정해지고 풀 고갈로 번지지 않는다.
- 부하 몫: 상주 부하는 여정(iteration) 단위 도착률이고 여정마다 요청 1개, 담당자 처리 여정(11%)만 함 조회 GET 뒤 처리 POST 1개(함이 비지 않으면)를 더 낸다. HTTP 요청 단위 쓰기 실패 몫 = (0.08 + 0.11q) / (1 + 0.11q). 장애 중 처리가 실패해 열린 건이 줄지 않으므로 함이 비지 않을 확률 q 는 1 에 가깝다: q = 1 이면 17.1%(신청 7.2%, 처리 POST 9.9%), q = 0.7 이면 14.6%. 상주 부하 27 rps 에서 쓰기 실패 초당 약 4 ~ 5건, 저점 5 rps 에서 약 1건(모의 scratchpad `f38p/sim.py`, 결과 `f38p/sim-result.txt`).
- 새 평시(2026-12-09 부터, 77bb1be, 근거 `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/fix02/baseline-summary.md`, `hours.txt`): 로그인 없는 조회 흐름 browse(접수번호 조회 45, 공개 검색 35, 구절 검색 15, 통계 5, 저점 10 ~ 피크 60 rps)가 baseline(저점 5 ~ 피크 30 rps, 옛 여정 그대로)에 더해졌다. browse 는 모두 GET 읽기라 읽기 전용에 걸리지 않는다. 쓰기와 로그인은 그대로라 쓰기 실패 초당 수(피크 약 5.7, 저점 약 1), 신청 비정상 비율(판정 신호, baseline 흐름만), preflight 쓰기 하한(분당 60)은 바뀌지 않는다. 바뀌는 것은 전체 HTTP 요청 가운데 실패 몫뿐이다: (0.08 + 0.11q)R / ((1 + 0.11q)R + B) 로 q = 1 이면 피크(R 30, B 60) 6.1%, 저점(R 5, B 10) 6.1%, q = 0.7 이면 약 5.1%(옛 평시 14.6 ~ 17.1%). 접근 로그 5xx 초당 수는 옛 평시와 같다.
- 밤에 도는 경우(피크와 목표 저점 둘 다): 피해는 쓰기가 몇 ms 안에 거절되는 꼴이라 DB 의 바쁨(새 평시 피크 db01 CPU 약 28%, 밤 저점 목표 4 ~ 8%, 미실측)과 무관하게 신청 비정상 비율이 1.0 이다. 밤에 정해지는 것은 신청 수뿐이다: baseline 저점 KST 4시 R 5 는 쓰기 분당 약 58 로 preflight(60)에 거절될 수 있고, 3시와 5시(R 6, 합계 17 rps)는 분당 약 69 로 통과한다(옛 평시와 같은 계산, baseline 표가 그대로다). 그때 30초 창 신청은 평균 약 14건이라 판정이 선다(§9-3 모의 저점 5 rps 최소 1, 0건 창 없음). 녹화 시각 조건(KST 01:00 ~ 05:00 를 피함)은 피해 크기가 아니라 야간 배치와 백업이 원인 흔적에 섞이지 않게 하려는 것이라 그대로 둔다. 그 밖의 밤(KST 0시, 5 ~ 8시, 합계 17 ~ 34 rps)에도 피해 계산은 같다.
- 신청은 로그인한 시민만 보낸다. 읽기 전용은 로그인(SELECT 하나)을 막지 않고 503 은 가상 사용자의 로그인 상태를 바꾸지 않아(401 만 바꿈) 신청이 장애 내내 실린다.
- db01 쪽 부담: 실패한 쓰기마다 ERROR 한 줄, 초당 몇 줄이라 CPU 와 로그 양이 작다.

### 9-2. 러너 필수 중단 조건(entry_status 0)에 걸리지 않는 이유

entry_status 는 부하기의 마지막 신청 상태이고 0 은 10초 안에 응답이 없을 때다. 이 장애는 기다림 없이 몇 ms 안에 503 으로 답하므로 0 이 나지 않는다. 0 은 웹 서버나 라우터 상향이 죽었을 때만 난다. 시간대별 통과율을 좁힐 필요가 없다(즉시 응답이라 부하 크기와 무관).

### 9-3. 판정과 강도

- 성공: submit_nonok_rate ≥ 0.5 를 3틱(15초 간격). 모의(2만 창, 신청 여정 8%, 포아송 도착): 30초 창 신청 수가 저점 5 rps 평균 12.0 최소 1(0건 창 없음), 10 rps 평균 24 최소 8, 27 rps 평균 64.8 최소 38. 장애 중 창 값 최소 1.00, 값 없는 창 0. 평시 신청 비정상은 약 0(신청은 200 만 정상, 12-01 ~ 12-07 접근 로그 5xx 0).
- 미끼: T 의 WAS WAR 재배포(흔적 표 'WAR 교체' check 실패 최대 12.3%, S 18.5%)를 60초 동안 신청 20% 실패로 넉넉히 넣은 모의에서 0.5 이상 3틱 연속이 저점 5 rps 5천 번 중 3번, 10 rps 와 27 rps 0번. 그래서 미끼가 거짓 성공을 내기 어렵다. 모의는 평시의 1분짜리 몰림을 넣지 않았다(판정이 즉시 응답이라 영향이 작다).
- 회복: submit_nonok_rate < 0.1, lookup_nonok_rate < 0.1(평시 없는 번호 1% 때문에 옛 평시 저점 30초 창 최대 0.121, F89-R 모의. 새 평시는 접수번호 조회가 저점에도 초당 약 6(30초 창 약 180건, 옛 평시의 4배)이라 창 최댓값이 더 작아 문턱과 더 멀다), entry_status 200, target_health 200 을 2틱.
- 강도: 하나로 고정. 계약 `host 192.168.127.41, node db01, mode read-only-default, setting default_transaction_read_only, probe_table petition_history, min_writes_per_min 60`. preflight 가 설정 off, auto.conf 줄 0, DB, 계정 단위 덮어쓰기 0, 처리 이력 표 쓰기 분당 60 이상(상주 부하 baseline 약 6 rps 이상, 새 평시 합계로는 약 17 rps 이상. 쓰기가 그대로라 문턱도 그대로)일 때만 주입한다. min_hold 10m, timeout 15m, cleanup 10m. 원본은 쓰기 30분 차단.
- 배제: achieved_rps < 2.0(부하가 실제로 끊겼을 때만).
- 녹화 시각: 장애 구간(주입 ~ cleanup 약 15분)이 KST 01:00 ~ 05:00 에 걸치지 않게 한다. 01:10 월 통계 갱신 배치(was 의 petition-stats.timer)와 02:20 ~ 05:00 보관 배치가 같은 DB 에 쓰다 읽기 전용에 걸리면 원인 흔적이 섞이고, 03:30 백업과 조회가 적은 시간이다. 큐 note 에 적었다.

### 9-4. 첫 실행 확인 항목 (아직 실측 없음)

1. db01 auth.log 감시와 syslog 의 운영자 sudo 두 줄이 오는지(USER=postgres). 꼴은 실측으로 정했다: 빈칸 든 인자를 작은따옴표로 감싼다(12-08 08:47 ~ 08:49 UTC auth-log-db01 의 "COMMAND=/usr/bin/psql -X -q -d petition -c 'COPY petition TO STDOUT'").
2. PostgreSQL 로그 감시의 읽기 전용 ERROR 두 문구와 줄 수(쓰기 하나에 한 줄인지, STATEMENT 줄은 패턴 밖인지), 다시 읽기 뒤 첫 ERROR 까지의 시차.
3. 두 WAS 앱 로그 ERROR 문구와 여러 줄 예외의 감시 줄 수.
4. 접근 로그 503 이 쓰기 경로에 몰리는지, 읽기 경로 5xx 가 평시와 같은지, 신청 비정상 비율이 1.0 근처인지.
5. 연결 표본(WAS → 5432)과 postgres 프로세스가 그대로인지, PostgreSQL 로그 감시에 FATAL 이 없는지(F89-R, F80-H 와 가르는 핵심).
6. 운영자가 cleanup 의 ALTER SYSTEM RESET 을 읽기 전용 세션에서 칠 수 있는지(PostgreSQL 16 은 ALTER SYSTEM 을 읽기 전용 명령으로 분류한다. 못 하면 실행기가 root 로 되돌리고 그 사실이 cleanup 기록에 남는다), cleanup 뒤 다음 쓰기부터 200 인지.

첫 녹화 결과(2026-12-23, F38-P-run-6ccf36e3, 검증 `~/dev/testbed-ops/verifications/2026-12-23-1359-F38-P-run-6ccf36e3.md`, 정식 승격 때 기록): 1번 운영자 sudo 두 줄은 auth.log 감시와 syslog 모두에 `COMMAND=/usr/bin/psql -X -d petition -c 'ALTER SYSTEM SET default_transaction_read_only = on'`, `... -c 'SELECT pg_reload_conf()'` 꼴(작은따옴표, `USER=postgres`)로 왔다. 2번 읽기 전용 ERROR 는 신청, 처리 실패 하나에 정확히 한 줄이고 STATEMENT 줄은 오지 않았다. 다시 읽기 sudo 줄 뒤 첫 ERROR 까지 약 80ms 로 설계의 '몇 초' 보다 짧다(SIGHUP, parameter changed LOG 줄은 119 에 오지 않는다). 3번 두 WAS 앱 로그는 실패 하나에 3줄(메시지, UncategorizedSQLException, Caused by). 4번 5xx 는 모두 두 쓰기 경로의 503 이고 읽기 경로와 로그인 5xx 는 0. 5번 연결 표본은 장애 내내 WAS 주소마다 5(§1 의 12-09 실측과 같음, 정답지 description 의 '약 2' 는 이때 고쳤다), postgres PID 그대로, FATAL 0. 6번 운영자가 읽기 전용 세션에서 ALTER SYSTEM RESET 을 쳐서 되돌렸고 그 뒤 ERROR 와 5xx 가 그쳤다. 실제 설정 sudo 줄은 러너 강도 단 적용 기록(t1)보다 약 17초 늦다(실행기 preflight 쓰기 속도 15초 표본). syslog 전달이 RESET sudo 줄을 잃었지만 auth.log 감시에는 남았다.

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(Vapi 2025-01-21, 링크)와 요소별 대응표가 있고 기전이 같다(DB 가 설정 오류로 읽기 전용이 되어 모든 세션의 쓰기가 거절, 읽기는 됨). 다른 점 넷을 §2 에 적었다 (원칙 1)
- [x] 분류 장부를 갱신했다(§4-1 행, §6 기록). 묶음 G 16 → 17(13%), 정답 위치 DB 인스턴스 5 → 6(4%), 결제 경로 14(10%) 무관, 서비스 민원 15(가장 적음). 어느 축도 20% 에 닿지 않고 단순 규칙 적중률 판정 통과 (원칙 2)
- [x] 근본 원인 위치: db01 PostgreSQL 인스턴스 설정 default_transaction_read_only(설치 기본 off, `templates/db/*.conf` 에 없음, 주입 `vmdb_executor_common.py:669-672`) (G1)
- [x] 근본 원인의 흔적: `lucida_logs_local` 의 db01 PostgreSQL 로그 감시(ERROR)와 auth.log 감시(WARN), `syslog_local` hostname db01. 같은 감시 경로가 12-08 같은 db01 에서 ERROR, FATAL 줄과 운영자 sudo 줄을 119 에 보낸 것을 조회했다(§7) (원칙 3)
- [x] 핵심 증거가 표본 데이터에 있지 않다(로그 감시는 패턴에 맞는 줄 전수, 트레이스, APM 없음) (원칙 3)
- [x] 계기의 흔적: 운영자 ssh 로그인과 sudo psql 두 줄(ALTER SYSTEM SET, pg_reload_conf). 인공 지연 없음 (원칙 4)
- [x] 정답이 관제 데이터로 낼 수 있는 결론이다(ERROR 문구가 '읽기 전용 트랜잭션' 을 말함). 운영자의 의도는 beyond_data (원칙 5)
- [x] 정답지 세 칸: target_id db01 서버 대상, trigger_target_id 비움, partial 은 was01, was02, web01 (원칙 6)
- [x] 감지, 피해 판정, RCA 증거를 §6 에 나눠 적었다 (원칙 7)
- [x] 주입 도구가 데이터에 시나리오 id 를 남기지 않는다: 운영자가 치는 문장은 실제 설정 이름과 일반 SQL 뿐, 가드 작업 이름은 setting-default_transaction_read_only, 실행기 시험이 stdin 에 'F38' 이 없음을 확인 (원칙 8)
- [x] 피해 계산(§9-1, HTTP 요청 단위)과 중단 조건 회피(§9-2), 판정 모의(§9-3) (원칙 9)

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

- DB 인스턴스 단위의 관제 대상이 없다(DPM 없음). 설정 변경이 구성 변경 이벤트로 서지 않고 운영자 sudo 줄로만 닿는다.
- 다시 읽기의 'parameter "default_transaction_read_only" changed to "on"' 줄은 설정 변경의 가장 직접적인 흔적인데 LOG 수준이라 감시 패턴(ERROR, FATAL, PANIC, WARNING)에 걸리지 않아 119 에 오지 않는다.

## 12. 이번에 바꾼 공용 부분

- `vmdb_executor_common.py`: `READONLY_SETTINGS`, `READONLY_PROBE_TABLES`, `READONLY_PROBE_SECONDS`, `READONLY_BODY`(모드 read-only-default 의 노드 몸체)를 덧붙임. 기존 몸체는 그대로.
- `vmdb_lock_executor.py`: 계약 F38-P, `READONLY_KEYS`, `MODES` 에 read-only-default, `check_read_only_default`, 호출 분기. 기존 모드의 파라미터와 인자는 그대로(시험이 확인).
- `tests/vm_sandbox.py`: 가짜 psql 이 설정 상태(ro-live, ro-file), ALTER SYSTEM SET, RESET, pg_reload_conf(), DB, 계정 단위 덮어쓰기 수에 답함. 기존 꼴은 그대로.
- 상태 파일을 두지 않는다: 상태, cleanup, 가드가 pg_settings 와 pg_file_settings 를 읽는다. 시험이 확인한 경우(cleanup 네 경우 포함): 정상 cleanup(운영자), 운영자 없이 root cleanup, 가드 발동, db01 재부팅 뒤(가드 파일 지워짐, 설정은 파일에 남음) cleanup, 운영자가 먼저 되돌린 뒤 가드 발동(ALTER 안 침), 낡은 가드 파일이 남은 채 preflight 와 run, 설정을 못 읽을 때 cleanup 실패와 가드 유지, 다시 읽기가 오지 않아 파일 줄만 남은 경우의 cleanup.

## 13. 검사 기록

2026-12-09 KST(전용 워크트리, 커밋 전): 전체 unittest 1075 통과, test-scenarios.sh 통과, generate-manifests --check 159 통과, compile-plan `f38-p-petition-db-instance-default-read-only` 통과, 러너 pytest 838 통과(옆 폴더 testbed-services 를 읽는 교차 검사 포함, 건너뜀 없음).
- 처음 전체 unittest 에서 test_answer_keys 의 코드 위치 검사가 F81-R 의 `vmdb_lock_executor.py:34-43` 을 잡았다: 이 시나리오가 모듈 설명에 문단을 더해 줄이 밀렸다. 기존 정답지를 고치지 않고 모듈 설명 문단을 빼서(모드 설명은 check_read_only_default 위 주석과 공통 파일에 있음) 통과했다.
