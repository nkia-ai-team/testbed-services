---
title: F89-R 설계 시트, 민원 포털에서 운영자가 회전 작업 중 포털이 아직 쓰는 DB 계정을 로그인 불가로 만듦
status: Draft
owner: project
last_reviewed: 2026-12-08
tags:
  - scenario
  - design
  - operator-change
  - credential
  - civil-petition
summary: 민원 포털(civil-petition, SMS + NMS 테스트베드) DB 서버 db01 에서 운영자 sysop 이 DB 자격 증명 회전 작업의 '옛 계정 퇴역' 단계를 포털이 새 계정으로 옮기기 전에 실행해(ALTER ROLE petition_app NOLOGIN, 그 계정 세션 끊기) 두 WAS 풀이 다시 여는 연결마다 'role "petition_app" is not permitted to log in' 으로 거절되고 포털 요청이 거의 모두 몇 ms 안에 503, 500 이 되는 시나리오(Harness 2026-01-08 재구성)의 설계 근거.
---

# F89-R 설계 시트

- id `F89-R`, slug `f89-r-petition-db-app-role-login-disabled`, 도메인 `civil-petition`(SMS + NMS 테스트베드)
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드, 녹화 대기 큐에 추가
- 주입 수단: 기존 실행기 `vmdb.lock` 에 새 모드 `login-disable` 과 첫 계약(기존 모드 lock, drop-index, export, sequence-rewind 와 그 파라미터는 그대로). 동반 부하 없음(상주 부하가 피해를 낸다)
- 반복 5(이번 실행 목표: VM 테스트베드 두 도메인 20개, 이번 반복 도메인 `civil-petition`)

## 1. 요약과 비유

민원 포털은 웹(web01), WAS 두 대(was01, was02), DB(db01) VM 이 라우터 rt-core01 로 이어진 전통 3계층이고 SMS 와 NMS 로만 관제된다(트레이스, APM, DPM 없음). 두 WAS 의 Tomcat JDBC 풀은 PostgreSQL 앱 계정 하나 `petition_app` 으로 로그인하고, 연결을 최대 수명 없이 며칠씩 쥔다(WAS 마다 약 5, DB 재시작 직후 약 2). 그래서 계정의 로그인 허용은 풀이 연결을 새로 열 때만 읽힌다.

운영자 sysop 이 db01 에서 DB 자격 증명 회전 작업의 한 단계인 '옛 계정 퇴역' 을 친다. 재구성은 포털이 아직 그 계정으로 접속하는 동안(앱 데이터소스가 그대로 petition_app 을 적고 있는 동안) 그 단계가 실행된다고 둔다:

```
sudo -u postgres psql -X -d petition -c "ALTER ROLE petition_app NOLOGIN"
sudo -u postgres psql -X -d petition -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = 'petition_app'"
```

두 WAS 의 풀 연결이 같은 초에 `FATAL: terminating connection due to administrator command` 로 끝나고, 풀이 다시 여는 연결마다 PostgreSQL 이 비밀번호 인증 뒤 `FATAL: role "petition_app" is not permitted to log in` 으로 거절한다. DB 가 필요한 포털 요청이 모두 몇 ms 안에 실패한다(읽기, 로그인 503, 신청, 처리 500). PostgreSQL, db01 자원, 망, WAS 는 평시 그대로다. 약 10분 뒤 운영자가 `ALTER ROLE petition_app LOGIN` 으로 되돌리면 다음 요청부터 회복한다.

비유: 건물 관리인이 출입증을 바꾸는 날, 새 출입증을 직원들에게 나눠 주기 전에 옛 출입증을 막고 안에 있던 사람들을 모두 내보냈다. 직원들이 다시 들어오려 할 때마다 문이 "이 출입증은 들어올 수 없다" 고 말한다. 문(PostgreSQL)도 건물(db01)도 멀쩡하고, 막은 기록과 거절 기록이 둘 다 남는다.

## 2. 원본 사례

- **Harness, 2026-01-08**, 공식 상태 페이지 사고 보고(https://status.harness.io/incidents/5650h9byz6l5). 자료 문서 `ref-real-world-incidents.md` M7 에 이미 있다(F35-R 설계 때 더함). 이번에 자료 문서에 더한 것은 없다. 자료 문서가 옮긴 출처 사실:
  - 10:25~10:47 UTC. 예정된 비밀(secret) 회전 중 DB 사용자 자격 증명 하나가 회전 과정에서 잘못되어("one database user credential errored out during rotation") Template Service 가 DB 인증을 잃고 인증 실패를 냄.
  - 고객이 Harness UI 에서 템플릿을 불러오지 못함, 실행 중인 파이프라인은 무영향.
  - 옛 DB 사용자를 다시 활성화해("Re-enabled the old database user") 인증과 기능을 복구, 탐지 뒤 2분 안에 완전 복구.
  - 재발 방지: 옛 사용자를 비활성화하기 전에 새 사용자가 GCP Secret Manager 에서 활성인지 확인하는 단계를 더하고 회전 절차의 자격 증명 갱신 틈을 막음.
- **F35-R 과 같은 원본, 같은 묶음 O, 같은 정답 위치 DB 계정의 다른 도메인 R 변형이다(같은 기전).** F35-R(정식, 은행 Oracle 앱 계정 BANKING 을 회전 단계가 잠가 Hikari 풀이 10분 수명에 따라 ORA-28000 으로 하나씩 실패)이 묶음 O 다. F35 의 R, H, P 칸이 차 있어 새 사례군 번호 F89 를 썼다(F88-R 이 F57 의 R, P 칸이 차서 새 번호를 쓴 선례). F35-R 과 다른 점: (가) 관측이 SMS, NMS 데이터뿐이다(트레이스, APM, DPM, KCM 없음). (나) 엔진이 PostgreSQL 이고 계정 비활성화가 잠금(ACCOUNT LOCK)이 아니라 로그인 속성(NOLOGIN)이다. (다) 풀에 최대 수명이 없어 연결이 저절로 바뀌지 않으므로 퇴역 단계가 남은 세션을 끊고, 두 WAS 가 같은 초에 함께 실패한다(F35-R 은 10분에 걸쳐 하나씩). (라) 원인 흔적이 운영자 sudo 줄과 서버 로그 감시 줄이다.

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | 예정된 비밀 회전 | 운영자가 DB 자격 증명 회전 작업의 '옛 계정 퇴역' 단계를 실행 |
| 원인이 된 결함 | 새 사용자가 활성인지 확인하지 않고 쓰던 옛 사용자를 비활성화(재발 방지 항목이 그 확인 단계) | 포털이 아직 petition_app 으로 접속하는데 그 계정을 로그인 불가로 바꾸고 남은 세션을 끊음 |
| 전파 경로 | Template Service 가 DB 인증을 잃음 | 두 WAS 풀 연결이 끊기고, 다시 여는 연결마다 인증 뒤 'not permitted to log in' 으로 거절 |
| 사용자 증상 | 사고 제목 "Intermittent error while loading template service page": 템플릿 화면을 불러올 때 간헐 오류, 다른 기능(파이프라인)은 정상 | DB 가 필요한 포털 기능 전부 즉시 503, 500(간헐이 아니라 전면). 정적 첫 화면만 뜸 |
| 원본의 탐지 경로 | 사후 보고에 적혀 있지 않음 | 재구성에서는: PostgreSQL 로그 감시 FATAL, 두 WAS 앱 ERROR, 접근 로그 5xx, db01 운영자 sudo 줄 |
| 완화와 복구 | 옛 DB 사용자를 다시 활성화 | 운영자가 `ALTER ROLE petition_app LOGIN`, 풀이 다음 요청에서 다시 로그인 |

원본과 다른 점(재구성이 고른 것):

1. 원본은 무엇이 잘못됐는지를 "회전 과정에서 잘못됨" 으로만 말하고, 재발 방지 항목에서 옛 사용자를 비활성화하기 전 새 사용자 활성 확인이 빠졌음을 알 수 있다. 재구성은 그 꼴을 "포털이 옮기기 전에 옛 계정 퇴역 단계가 실행됨" 으로 둔다. 새 계정을 실제로 만들지는 않는다(데이터 밖).
2. 원본 증상은 간헐 오류(사고 제목 "Intermittent error while loading template service page")이고 재구성은 세션 끊기 단계 때문에 즉시 전면 장애가 된다. 원본은 세션을 어떻게 다뤘는지 말하지 않는다. PostgreSQL 의 NOLOGIN 은 이미 열린 세션을 두므로, 이 포털처럼 연결을 며칠씩 쥐는 풀에서는 거의 피해가 없다(12-07 하루 WAS 마다 연결 5 ~ 7, 새 연결이 드물다). 원본의 "인증을 잃음" 이 일어나려면 연결이 다시 맺어져야 해서, 퇴역 단계가 그 계정의 남은 세션을 끊는 것으로 재구성했다(계정을 막는 작업에서 흔한 마무리).
3. 원본은 한 서비스(Template Service)만 영향이고 다른 기능은 정상이다. 이 포털은 기능 전부가 계정 하나를 쓰므로 거의 전면 장애다.

## 3. 숫자 근거 (2026-12-08, `scenario-stats.py`, 정식 + 후보)

- 서비스: civil-petition(민원, T 와 S 합) 13, commerce 40, core-banking 39, food-delivery 39(합 131). 민원이 가장 적다. 지휘 세션 요청이 민원 두 도메인 20개이고 이번 반복은 `civil-petition`. T 의 기존 정식, 후보는 F72-P(라우터 ACL, K+G), F72-H(링크 끊김, K), F82-R(라우터 속도 제한, K+G), F83-R(DB 메모리 바닥, A), F80-H(DB 서비스 멈춤, P+B), F85-R(디스크 가득, A), F86-R(표 잠금, D), F39-P(웹 프록시 대상, G) 여덟이다. 자격 증명은 없다.
- 묶음: O(자격 증명 만료, 회전 실수) 3(2%) → 4. 0인 N 다음으로 적은 축의 하나다(N 0, M 1, H 2, I 2, O 3, Q 3). 20% 상한(약 26) 아래. 가장 큰 묶음은 J 21(16%), D 18(13%), G 16(12%).
- 정답 위치: DB 계정 4(3%) → 5. 결제 경로 합계 14(10%)와 무관.
- 단순 규칙 적중률(§3-1): 통과.
- 장부와 catalog 대조: 어긋난 id 없음(장부 맞출 것 없음).

이 후보를 고른 이유: 묶음 O 가 셋뿐이고 모두 쿠버네티스 도메인(F35-R 은행 Oracle, F71-R 쇼핑몰 PostgreSQL 기한 만료, F65-P 쇼핑몰 롤아웃)이라, SMS, NMS 데이터만 있는 VM 포털에서 "자격 증명 쪽이 바뀌어 인증이 막힌다" 를 운영자 sudo 줄과 서버 로그 감시 줄이라는 다른 증거 길로 낸다. F35-R(은행)과 같은 원본, 같은 묶음 O, 같은 정답 위치 DB 계정의 다른 도메인 R 변형이다. 겉 증상(같은 db01 의 'terminating connection due to administrator command' 로 시작하는 포털 전면 5xx)은 F80-H(운영자가 PostgreSQL 을 멈춤)와 같고 정답이 달라(DB 인스턴스 대 DB 계정) 관계 H 성격의 감별 가치가 있다(§8). 정답 위치가 서버 자원(노드, 디스크)에 몰린 T 의 기존 후보(여덟 가운데 다섯)와도 다르다.

### 3-1. 단순 규칙 적중률

`scenario-stats.py . --candidate F89-R`: **통과**. 세트 구성 변경 원인 12/24(50.0%) → 13/25(52.0%), 하한 30% 위. 규칙 1, 2, 6 정밀은 넣기 전과 같은 100%(미끼와 함께 75%, 이미 상한 초과 표시가 있던 줄이고 이 후보가 바꾸지 않음), 규칙 5 적중률 37.5% → 40.0%. 판정이 차단이 아니므로 큐 note 에 조건을 적지 않는다. 규칙 1, 2, 6 의 기존 상한 초과는 권고로 보고에 옮긴다.

### 3-2. 후보 목록과 버린 이유 (3단계 넓게 뽑기)

부품 지도와 인프라 층, `ref-real-world-incidents.md` 기전에서 "실제 기전 × 부품" 으로 먼저 적었다. 부품은 db01(계정, 인스턴스, 색인, 연결 한도), rt-core01, was01/02, web01, 부하기 다섯이다. 숫자(0인 묶음, 적은 정답 위치, 적은 서비스 순)로 줄 세웠다.

| 순 | 후보 | 부품 | 묶음, 정답 위치 | 원본 사례 | 판정 |
|---|---|---|---|---|---|
| 1 | 회전 단계가 앱이 아직 쓰는 DB 계정을 로그인 불가로 만들고 세션을 끊음 | db01 PostgreSQL 계정 | O(3), DB 계정(4) | Harness 2026-01-08 | **채택** |
| 2 | 운영자 SQL 세션이 ALTER SYSTEM default_transaction_read_only 를 다시 읽혀 인스턴스 전체가 읽기 전용, 신청, 처리만 실패 | db01 PostgreSQL 인스턴스 | G(16), DB 인스턴스(5) | Vapi 2025-01-21 | 다음 순위(묶음 G 가 O 보다 크다. F38-R 과 같은 원본) |
| 3 | 마이그레이션이 공개 검색, 내 민원 목록이 타는 created_at 색인을 지워 표 전체 읽기 | db01 색인 | F(5), DB 테이블(민원) | Buildkite 2025-11-10 | 다음 순위(F81-R 이 S 에서 같은 기전) |
| 4 | DB 연결 한도(max_connections)를 실제 사용량 아래로 줄이고 재시작 | db01 PostgreSQL 인스턴스 | G+A(16), DB 인스턴스 | Google 2020-12-14(한도가 사용량 아래로) | 다음 순위. 재시작 뒤 풀이 WAS 마다 약 2 로 다시 열려 한도가 몰림 때만 걸려, 피해 크기 계산이 불확실(원칙 9) |
| 5 | 라우터 연결 추적 표가 가득 차 새 흐름을 버림 | rt-core01 conntrack | A/K, 노드 | 자료 문서에 공식 사후 보고 없음 | 버림(원칙 1). 또 풀, 프록시, 부하기 연결이 오래 살아 새 흐름이 드물어 피해가 작다(원칙 9) |
| 6 | 운영자가 다른 장비를 재부팅하려다 라우터를 재부팅 | rt-core01 | P(15), 노드 | AWS S3 2017-02-28 | 버림(원칙 9). 라우터 재기동 약 1분이라 피해가 짧고, 같은 '대상 착오' 는 F80-H 가 같은 테스트베드에서 이미 냄 |
| 7 | WAS 실행 설정(JAVA_OPTS)의 힙을 너무 낮게 내보내 GC 와 OOM | was01, was02 | G+A, 민원 포털 앱 | PostHog 2025-10(limit 오설정) | 버림(원칙 3, 9). APM, JMX 가 없어 앱 힙 사용량이 119 에 없고 GC 로그는 감시하지 않아, 강도 계산과 원인 흔적을 세울 수 없다 |
| 8 | 이름 해석기 변경이 DB, WAS 이름 해석을 깨뜨림 | web01, was01/02 | M(1), DNS | Intercom 2024-11-05 | 버림(원칙 1 기전 불가). JDBC 주소와 균형기 구성원이 모두 IP(render.py:450, petition-site.conf 의 balancer 구성원)라 이름 해석에 기대지 않는다 |
| 9 | 클라이언트 재시도 폭주가 장애를 키움 | 부하기, web01 | N(0) | AWS 2021-12-07 | 버림(사람 검토 필요). 경로 안에 재시도하는 쪽이 없다(Apache 균형기는 앱 503 을 넘기지 않고 앱은 재시도하지 않음). 앱 코드 변경이 필요하다 |
| 10 | 제휴 연동이 통계 화면 폴링 빈도를 올려 DB CPU 포화 | 부하기, db01 | E(4) | Fly.io 2026-04-23 | 버림(원칙 9). 통계 질의는 작은 요약 표(stats_dept_monthly)를 읽어 부하 상한 180 에서도 DB 가 버틴다. 폴링 쪽이 평시 부하기와 데이터로 갈리지 않는다 |
| 11 | WAS 시계가 틀어져 토큰 만료 판단이 어긋남 | was01/02 | (시계) | SchemeServe 2025-03-30 | 버림(원칙 1 기전 불가). 포털은 서버 세션을 쓰고 시각이 든 토큰이 없다 |

이번 실행에서 막힌 후보(지휘 세션 전달): 없음. rejected 목록, 장부 §4-1, §5 에 같은 원본과 같은 주입이 없다(F35-R 은 같은 원본의 다른 도메인 정식이며 관계를 §8 과 contrast_with 에 밝힘).

## 4. 인과 사슬 (코드와 인프라 위치)

1. 설치가 앱 계정을 LOGIN 으로 만든다: `civil-petition/deploy/steps/db.sh:41`(`CREATE ROLE %I LOGIN`), 계정 이름 `civil-petition/deploy/render.py:430`(db_user, 인벤토리의 petition_app). 이 계정이 DB petition 을 소유하고, 앱이 쓰는 유일한 계정이다.
2. 풀이 그 계정 하나로 로그인하고 연결을 쥔다: `civil-petition/deploy/templates/was/petition-context.xml:13-15`(username, initialSize 5, minIdle 5, maxActive 40, testOnBorrow, validationInterval 30000, 최대 수명 칸 없음).
3. 주입: `scripts/scenarios/profiles/vmdb_lock_executor.py:76-82`(CONTRACTS F89-R), `scripts/scenarios/profiles/vmdb_executor_common.py:482-485`(op_apply_script, 운영자가 치는 두 줄), `:486-488`(op_remove_script, cleanup 의 LOGIN), `:472-477`(undo_body, 가드).
4. PostgreSQL 은 NOLOGIN 계정의 새 세션을 인증 뒤 FATAL 로 거절하고, pg_terminate_backend 는 대상 백엔드를 'terminating connection due to administrator command' FATAL 로 끝낸다. 두 줄 모두 서버 로그 파일(`civil-petition/deploy/templates/db/logging.conf:7-8` stderr 를 /var/log/postgresql/postgresql-16-main.log 로, `:37-38` 접속 줄은 LOG)에 남고, 감시 패턴 `civil-petition/deploy/monitoring/log-monitors.json:74-78`(fatalPattern 'PANIC|FATAL')로 119 에 간다. ALTER ROLE 문장 줄은 `logging.conf:43`(log_statement ddl)의 LOG 수준이라 로컬에만 남는다.
5. 앱: `civil-petition/petition-web/src/main/java/com/civilpetition/web/ApiExceptionHandler.java:23-26`(DataAccessException → 'database access failed' ERROR 와 503), `PetitionRepository.java:29`(@Transactional, 트랜잭션을 열 때 연결을 못 얻으면 500).
6. 운영자 sudo 줄: `log-monitors.json:23-26`(auth-log warnPattern 'sudo:.*COMMAND'), T 는 rsyslog 전달로 syslog_local 에도 간다.

## 5. 원인 규정 (원칙 5, 6)

- 근본(target_id): db01 SMS 서버 대상 `73343434-0302-468f-b738-643aec7ab84b`. 결함을 가진 곳은 db01 PostgreSQL 의 앱 계정 petition_app 이고(정답 위치 DB 계정), 이 도메인은 관제 대상이 서버 단위라 F80-H, F86-R 과 같은 층위로 서버 대상과 입도 node 로 둔다. 원인 줄이 남는 PostgreSQL 로그 감시 대상(`17a5d386-…`)과 auth.log 감시 대상(`0f14cf70-…`)도 accept 에 둔다.
- 계기(trigger_target_id): 근본과 같은 곳(db01 의 계정 변경)이라 비운다.
- 부분 점수(partial): 증상을 크게 낸 was01, was02, web01(서버 대상 번호 포함).
- 원칙 6: 거절을 내보낸 PostgreSQL 은 계정 속성을 따랐을 뿐이고, 오류를 낸 WAS 와 웹은 피해자다. 고쳐야 재발이 막히는 곳은 앱이 쓰는 계정을 로그인 불가로 만든 회전 단계다. 원본 사후 보고가 지목한 층위("DB 사용자 자격 증명이 회전에서 잘못됨", 복구는 옛 사용자 재활성화)와 같다.
- 원칙 5: 정답은 관제 데이터로 나온다(FATAL 문구가 계정 이름과 '로그인할 수 없음' 을 그대로 말하고, 같은 초에 운영자 sudo 줄이 ALTER ROLE 을 담는다). 새 계정이 있었는지, 왜 순서가 어긋났는지는 데이터 밖이라 beyond_data 에 둔다.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 설계 예상 |
|---|---|---|
| 감지 | 접근 로그 5xx 급증, 두 WAS 앱 ERROR 급증, PostgreSQL 로그 감시 FATAL 급증(평시 0 근처) | 이벤트, 클러스터, 인시던트는 기대로만 적는다(합격 조건 아님) |
| 피해 판정(러너) | 상주 부하의 접수번호 조회 비정상 비율(loadgen.read_step_status_rate) | 평시 약 0.01, 장애 중 1.0 |
| RCA | db01 auth.log 감시와 syslog 의 운영자 sudo 두 줄, PostgreSQL 로그 감시의 끊김 FATAL 과 로그인 거절 FATAL, 그대로인 postgres 프로세스, listen, db01 자원 | §7 |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

평시 값은 119 실조회(2026-12-08 ~ 12-09 KST, `q119-ch.sh`, 모든 질의에 timestamp_date 와 시각 범위).

| 단계 | 보는 곳(표, 칸, 대상 번호) | 평시 | 장애 때 |
|---|---|---|---|
| 1. 사용자 피해 | `lucida_logs_local`, target_id web01 접근 로그 감시 `d510390b-…`(ERROR = 5xx 줄), was01, was02 Tomcat 접근 로그 `69ebf84f-…`, `63de5bcc-…` | 12-01 ~ 12-07 web01 5xx 0줄 | /petition/api 5xx 가 초당 수십 줄(F80-H 녹화 날 12-08 같은 꼴의 전면 장애에서 web01 1만 4천여 줄) |
| 2. 어느 층이 실패하나 | was01, was02 앱 로그 감시 `5aad9fbb-…`, `e466fa3e-…`(ERROR) | 12-01 ~ 12-07 ERROR 0줄 | 'database access failed' 와 'FATAL: role "petition_app" is not permitted to log in'(처음 몇 초에는 'terminating connection due to administrator command'), 두 서버 같은 때 |
| 3. DB 가 왜 거절하나 | db01 PostgreSQL 로그 감시 `17a5d386-…`(FATAL) | 12-01 ~ 12-07 0줄(12-08 은 다른 시험의 DB 멈춤 FATAL 14줄과 조회 오타 ERROR 2줄) | 같은 초 'petition_app@petition FATAL: terminating connection due to administrator command' 풀 연결 수만큼, 이어 연결 시도마다 'petition_app@petition FATAL: role "petition_app" is not permitted to log in'(첫 실행에서 확인) |
| 4. DB 가 죽거나 멈췄나 | `syslog_local` hostname db01(systemd 줄), `process_snapshot`, `sms.netstat.listen_count`, db01 CPU, 메모리, ICMP | postgres 프로세스, listen 수 평시 꼴. 새 평시(12-09 14:40 ~ 16:15 KST, 5분 평균) db01 CPU 20 ~ 30%(중앙 27.7, 대부분 browse 의 구절 검색), 1분 부하 약 1.1, postgres 표본당 약 16 | postmaster pid, listen 수 그대로(PostgreSQL 은 멈추지 않는다). CPU 는 앱 질의가 끊겨 평시보다 내려간다(포화되지 않는다). F80-H 와 가르는 핵심 |
| 5. 누가 무엇을 바꿨나 | db01 auth.log 감시 `0f14cf70-…`(WARN, sudo COMMAND), `syslog_local` hostname db01 app_name sudo, sshd | 12-02 ~ 12-07 KST 온전한 날 하루 179 ~ 197줄(운영자 점검 systemctl status, tail, 읽기 psql, ALTER ROLE 없음). 날마다 흔들려 정답지는 녹화 앞 구간 대비로 쓴다 | 'sysop : TTY=pts/N ; … ; USER=postgres ; COMMAND=/usr/bin/psql -X -d petition -c ALTER ROLE petition_app NOLOGIN' 과 pg_terminate_backend … usename = 'petition_app' 줄(정확한 따옴표 표기는 첫 실행에서 확인), 앞에 운영자 ssh 로그인 |
| 6. 연결 모양 | `host_connections` target db01, local_port 5432 | WAS 마다 ESTABLISHED 5(12-07 시간별 최소 5, 최대 7), 12-08 20:57 KST DB 재시작 뒤 12-09 09시 KST 까지 2, 새 평시(12-09 14:40 ~ 16:30 KST, 표본 213) WAS 마다 5 ~ 8(중앙 5) | WAS → 5432 ESTABLISHED 가 빠지거나 거의 없음(거절되는 시도가 짧게 잡힐 수 있음) |

같은 꼴의 실측: 12-08 20:47 KST 같은 db01 의 운영자 `systemctl stop postgresql@16-main`(다른 시험)에서 PostgreSQL 로그 감시 FATAL 줄이 약 50초 뒤 119 에 닿았고, 'terminating connection due to administrator command' 가 풀 연결마다 한 줄씩 왔으며, 운영자 sudo 줄이 auth.log 감시 WARN 과 syslog 양쪽에 같은 초로 남았다. 두 WAS 앱 로그 ERROR 는 'PSQLException: FATAL: terminating connection due to administrator command' 를 담았다. 이 시나리오의 로그인 거절 줄은 같은 감시 경로를 타지만 아직 실측이 없다(첫 실행 확인 항목).

평시 잡음과 겹치는 말을 피한다: db01 에는 평시에도 운영자 로그인과 sudo psql 줄이 있다(읽기 점검). 그래서 정답지는 "운영자 줄이 없다" 가 아니라 "ALTER ROLE 줄" 로, "FATAL 이 없다" 가 아니라 "pre_window 에 없던 꼴" 로 쓴다. 러너 미끼(다른 도메인 재배포, S 의 WAS WAR 재배포, web01 설정 재적용은 정답지가 웹 서버를 언급해 빠짐)가 녹화 중 다른 서버에 운영자 줄과 재시작 줄을 남길 수 있어, 정답지의 WAS 배제 문장은 "WAS 변경이 있더라도 시각과 실패 시작이 맞지 않고 DB 쪽 ALTER ROLE 줄과 함께 회복" 으로 쓴다. cleanup 은 운영자의 ALTER ROLE … LOGIN sudo 줄 하나를 더 남기고 FATAL 은 남기지 않는다.

## 8. 감별

### 8-1. 같은 증상의 다른 원인과 가르기

| 다른 원인 | 같은 점 | 가르는 관측 |
|---|---|---|
| F80-H 운영자가 PostgreSQL 서비스를 멈춤 | 같은 db01, 같은 첫 FATAL 'terminating connection due to administrator command', 포털 전면 5xx | F89-R 은 systemd Stopping, Stopped 줄과 'shutting down' FATAL 이 없고 postgres 프로세스와 listen 수가 그대로다. 이어지는 FATAL 이 계정 로그인 거절이고 앱 오류가 'Connection refused' 가 아니다. 운영자 줄이 systemctl 이 아니라 psql ALTER ROLE 이다 |
| F87-R 접속 허용 규칙(pg_hba.conf)을 좁힘(S) | 앱 계정 새 연결이 DB 에서 FATAL 로 거절 | F89-R 은 두 WAS 모두 같은 계정 문구('not permitted to log in')로 거절되고 'no pg_hba.conf entry' 가 없으며 재시작, 파일 복사 줄이 없다 |
| F72-P 라우터 접근 규칙 | WAS 가 DB 에 못 붙어 전면 5xx, 운영자 sudo 줄 | F89-R 은 운영자 줄이 db01 에 있고 db01 이 FATAL 로 직접 답한다(연결 재설정이 아님), 라우터에 설정 명령이 없고 DB 쪽 포트 ens21 의 linkDown trap 이 없다(라우터의 평시 짧은 거짓 DOWN 과 구별) |
| F71-R, F35-R 계정 기한 만료, 잠금 | 계정 쪽 원인 | 다른 도메인. F89-R 은 변경 줄이 있고 거절 문구가 'not permitted to log in' 이며 두 WAS 가 같은 초에 실패한다 |
| F83-R, F85-R, F86-R 같은 db01 의 자원, 디스크, 잠금 | 포털 5xx | F89-R 은 db01 CPU, 메모리, /pgdata 가 평시이고 오류가 기다림 끝의 시간 초과가 아니라 즉시 거절이다 |

### 8-2. 정답지 감별(must_support, must_rule_out, contrast_with)

정답지 `must_support` 7개(운영자 sudo 두 줄, 끊김 FATAL, 로그인 거절 FATAL, 두 WAS 앱 ERROR, 접근 로그 5xx, 연결 표본, PostgreSQL 이 그대로), `must_rule_out` 6개(서비스 멈춤, pg_hba 와 재시작, 망과 라우터, DB 자원, WAS 변경, 과부하와 잠금), `contrast_with` 5개(F35-R, F71-R, F80-H, F87-R, F72-P).

**근거 칸 정정(2026-12-09, 사용자 결정, 스킬 `references/files-and-checks.md` 의 "정답지 근거 항목 쓰기")**: 정답지의 근거 칸(must_support, must_rule_out, distinguishing_evidence, user_impact, 원인의 관측 도달 경로)에서 숫자, 상태코드 글자, 정확한 순서와 시각을 녹화마다 확인할 수 있는 방향과 문턱으로 바꿨다. 상태코드는 5xx 로, '직전', '같은 초', '같은 분', '같은 때' 는 빼거나 '장애 시작 무렵', '장애 동안' 으로, 주입이 덜어 내거나 더하는 자원의 '평시와 같다' 는 '포화되지 않는다, 바닥나지 않는다, 오르지 않는다(내려갈 수 있다)' 로, 부하기 원천(초당 실패 건수, 실패 비율)은 119 에 없어 근거에서 뺐다. db01, dbsvr01, WAS CPU 절대값은 평시 부하를 올리는 작업이 진행 중이라 근거에 쓰지 않는다. 뺀 설계 수치는 이 시트의 다른 절과 정답지 story_ko.design_notes 마지막 항목에 기록으로 남는다. 이 시나리오에서 뺀 것: 끊김 FATAL 'WAS 마다 약 2 ~ 5', 로그인 거절 '초당 수 ~ 수십 줄', 503 과 500, 실패 '몇 ms', 실패 요청 초당 약 28건, ICMP 1, 운영자 sudo 줄 COMMAND 글자의 따옴표 없는 단정(12-08 같은 감시의 COPY 줄은 빈칸 든 인자를 작은따옴표로 감쌌다). 2차 평가 반영: 끊김 FATAL 은 '장애 시작 무렵 한 줄 이상(열린 앱 계정 세션마다)' 로(끊는 순간의 풀 연결 수는 119 에 없다), /pgdata 는 '가득 참 근처로 가지 않는다' 로 적었다. 3차 정정: ICMP 는 '내려간 채로 있지 않다(평시처럼 한 표본씩 0 이 날 수 있다)' 로, 로그인 거절 FATAL 은 '포털 요청을 따라 이어진다' 로 적었다.

### 8-3. 미끼와 "운영자 변경 줄 = 정답" 지름길

이 후보는 운영자 변경이 원인이고 그 줄이 정답 서버에 있다. 그러나 db01 에는 평시에도 운영자 sudo psql 줄이 있고(읽기 점검), 같은 db01 의 F80-H 는 운영자 줄이 다른 명령(systemctl stop)이며 정답 위치도 다르다(DB 인스턴스). "db01 에 운영자 줄이 있다" 만으로는 계정, 인스턴스, 표를 가를 수 없고, 줄의 내용(ALTER ROLE)과 FATAL 문구를 함께 읽어야 정답 위치가 선다. 러너 미끼는 정답지가 언급한 WAS, 웹 서버를 빼고 다른 도메인이나 S 쪽에 들어간다.

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유: 연결을 다시 맺을 수 없다

- 계정을 로그인 불가로만 바꾸면 피해가 거의 없다: 풀은 연결을 최대 수명 없이 쥐고, 평시 새 연결이 드물다(12-07 하루 WAS 마다 5 ~ 7). 그래서 퇴역 단계가 그 계정의 남은 세션을 끊는다(§2 다른 점 2).
- 끊긴 뒤: 검증 간격(30초) 안에 빌린 연결은 검증을 건너뛰어 닫힌 연결로 질의하다 바로 오류가 나고, 그 뒤에는 검증이 실패해 풀이 새 연결을 열며 PostgreSQL 이 인증 뒤 거절한다. 어느 쪽이든 기다림 없이 몇 ms 안에 실패한다(인증은 scram-sha-256 한 번, 거절 FATAL 은 바로).
- 앱: JdbcTemplate 경로(읽기, 로그인)는 DataAccessException 으로 503, @Transactional 경로(신청, 처리)는 트랜잭션을 열지 못해 500(F80-H 녹화 날 같은 처리기 꼴 실측). 그래서 DB 가 필요한 요청 전부가 실패한다(옛 평시(12-09 이전) 평균 초당 약 28, 하루 5 ~ 30. 새 평시(12-09 77bb1be 뒤) baseline 과 browse 를 합쳐 하루 평균 초당 약 53, 저점 15 ~ 피크 90, §9-5).
- db01 쪽 부담: 실패한 요청마다 인증 한 번과 FATAL 한 줄, 초당 수 ~ 수십 번(새 평시 약 15 ~ 90)이라 CPU 가 작다(WAS 마다 풀 40 을 넘지 않음). 새 평시에는 db01 CPU 의 대부분이 browse 의 구절 검색이라(§9-5) 장애 동안 앱 질의가 끊겨 db01 CPU 는 평시보다 내려간다. 그래서 정답지는 db01 CPU 를 '포화되지 않는다' 로만 쓴다(같다고 쓰지 않는다).

### 9-2. 러너 필수 중단 조건(entry_status 0)에 걸리지 않는 이유

entry_status 는 부하기의 마지막 신청 상태이고 0 은 10초 안에 응답이 없을 때다. 이 장애는 기다림 없이 몇 ms 안에 500, 503 으로 답하므로 0 이 나지 않는다. 0 은 웹 서버나 라우터 상향이 죽었을 때만 난다(F80-H 와 같은 꼴).

### 9-3. 판정과 강도

- 성공: lookup_nonok_rate ≥ 0.5 를 3틱(15초 간격). 접수번호 조회는 로그인 없는 공개 경로라 장애 중 로그인이 실패해 가상 사용자의 로그인 상태가 풀려도 사라지지 않는다(신청, 내 민원, 처리는 사라진다, F80-H 와 같은 이유).
- 옛 평시(12-09 이전) 모의(scratchpad `f89r/sim.py`, 결과 `f89r/sim-result.txt`, 2만 창, 조회 여정 30%, 평시 없는 번호 1% 가 404): 30초 창 조회 수는 저점 5rps 평균 45건, 최소 21건, 10rps 최소 53건. 평시 비정상 비율은 5rps 에서 99.99% 분위 0.095, 최대 0.121, 10rps 이상에서 최대 0.085 아래. 장애 중 최소 1.0. 그래서 성공 문턱 0.5 는 평시와 멀고, 회복 문턱 0.1 을 2틱 연속으로 둔다. 모의는 평시의 1분짜리 몰림을 넣지 않았지만 중단 조건이 부하와 무관해(즉시 응답) 영향이 없다. 새 평시 모의는 §9-5(조회가 약 4 배라 창이 더 촘촘해져 문턱과 더 멀다).
- 강도: 하나로 고정. 계약 `host 192.168.127.41, node db01, mode login-disable, role petition_app, min_sessions 2`. preflight 가 계정이 로그인할 수 있고 세션이 2 이상일 때만 주입한다(평시 WAS 마다 5, DB 재시작 직후 2. 새 평시 12-09 14:40 ~ 16:30 KST 는 WAS 마다 5 ~ 8, §9-5). min_hold 10m, timeout 15m, cleanup 10m. 원본은 영향 22분, 탐지 뒤 2분 안 복구.
- 배제: achieved_rps < 2.0(부하가 실제로 끊겼을 때만).
- 녹화 시각: KST 02 ~ 05시(야간 보관 배치, 백업)를 피한다. 바뀐 계정으로 야간 배치도 실패해 원인 흔적이 섞인다.

### 9-4. 첫 실행 확인 항목 (아직 실측 없음)

1. db01 auth.log 감시와 syslog 의 운영자 sudo 두 줄 꼴(psql 경로, 따옴표 표기, USER=postgres).
2. PostgreSQL 로그 감시의 끊김 FATAL 줄 수(풀 연결 수)와 이어지는 로그인 거절 FATAL 의 속도, 감시 줄 수(초당 수 ~ 수십, 새 평시는 피크 약 90 까지).
3. 두 WAS 앱 로그 ERROR 문구(처음 30초 안 끊긴 연결 오류와 그 뒤 로그인 거절)와 여러 줄 예외의 감시 줄 수.
4. 접근 로그 5xx, 접수번호 조회 비정상 비율이 1.0 근처인지.
5. postgres 프로세스(postmaster pid), listen 수가 그대로이고 db01 자원이 포화나 바닥 없이 이어지는지(F80-H 와 가르는 핵심). 새 평시에서 db01 CPU 가 녹화 앞 구간보다 얼마나 내려가는지 기록.
6. cleanup 뒤 다음 요청부터 바로 회복하는지.
7. 새 평시에서 앱 로그 감시가 밀려 건너뛰는 일('bytes of this log were skipped')이 있는지, 장애 동안 db01 CPU 가 얼마나 내려가는지.

### 9-5. 새 평시(2026-12-09, testbed-services 77bb1be) 다시 계산

평시 부하가 올라갔다: baseline(옛 여정) 저점 5 ~ 피크 30 rps 에 로그인 없는 조회 browse 저점 10 ~ 피크 60 rps 가 더해져 합계 15 ~ 90 rps(하루 평균 약 53). 접수번호 조회는 초당 0.30 x baseline + 0.45 x browse 로 저점 6.0, 9시 17.2, 피크 36.0(옛 평시 1.5 ~ 9.0). 실측은 scratchpad `fix02/baseline-summary.md`(119, 12-09 14:40 ~ 16:15 KST): db01 CPU 중앙 27.7%(20.4 ~ 29.9), 1분 부하 약 1.1, postgres 표본당 16.4(cpu_pct 평균 6.7), 5432 연결 WAS 마다 5 ~ 8(중앙 5, 아래 조회), 로그 감시 5xx, 'Pool empty', 느린 요청 0줄.

```
SELECT host_name, remote_addr, min(c), quantile(0.5)(c), max(c), count() FROM (SELECT host_name, timestamp, remote_addr, count() c
FROM lucida.host_connections WHERE timestamp > toDateTime('2026-12-09 05:40:00') AND host_name='192.168.126.11' AND direction='in'
  AND local_port=5432 AND state='ESTABLISHED' AND remote_addr LIKE '192.168.125.%' GROUP BY 1,2,3) GROUP BY 1,2
→ 192.168.125.11 5 5 8 213 / 192.168.125.12 5 5 7 213
```

- 기전: 그대로 선다. 실패가 기다림 없는 로그인 거절이라 부하 크기와 상관없이 DB 가 필요한 요청이 모두 실패한다. 강도(계약 min_sessions 2), 성공 문턱 0.5, 회복 문턱 0.1, 배제 achieved_rps < 2.0(합계 저점 15 의 약 13%, 부하가 끊겼을 때만), 녹화 시각 조건(02 ~ 05시 피하기)은 바꿀 까닭이 없다. preflight 의 세션 수 문턱 2 는 새 평시 WAS 마다 5 ~ 8 에서 넉넉히 통과하고, 밤 저점(미실측)에도 minIdle 5 가 받친다(12-08 밤처럼 DB 재시작 직후 2 여도 통과).
- 판정 모의(scratchpad `fix02/sim-F89-R/sim_new.py`, 결과 `sim_new.out`, 옛 모의와 같은 꼴, 조회 초당만 새 값, 큰 평균의 포아송은 조각 합으로 뽑음): 30초 창 조회 수 저점 평균 180(최소 131), 9시 516(최소 436), 피크 1,080(최소 964). 평시 비정상 비율 최대 저점 0.063, 9시 0.029, 피크 0.025. 장애 중 최소 1.0. 문턱 0.5 와 회복 0.1 이 옛 평시보다 더 넉넉히 가른다.
- 끊김 FATAL 줄 수는 끊는 순간의 풀 연결 수(새 평시 WAS 마다 5 ~ 8, 합계 약 10 ~ 16)만큼이고, 이어지는 로그인 거절 FATAL 과 실패 요청은 초당 약 15 ~ 90(옛 평시 5 ~ 30)이다. 119 부담은 실패 요청마다 감시 줄 약 6 줄(웹 접근 1, Tomcat 접근 1, 앱 ERROR 와 Exception 줄 약 3, PostgreSQL FATAL 1)이라 10분에 약 5만 ~ 32만 줄로 옛 평시의 약 3 배다. 앱 로그 감시가 밀려 일부를 건너뛸 수 있다(F80-P 11-27 'bytes of this log were skipped' 꼴). 정답지 근거는 줄 수가 아니라 줄이 '들어온다, 이어진다' 로 적혀 있어 바꾸지 않는다. 첫 실행 확인 항목에 건너뛰기 여부를 더한다.
- 대조 문장: 장애 동안 db01 CPU 는 평시(약 28%)보다 내려간다(앱 질의, 특히 구절 검색이 끊김). 정답지 근거 칸은 이미 'CPU 가 포화되지 않는다', '메모리가 바닥나지 않는다(세션이 끝나 내려갈 수 있다)' 로 적혀 있어 옛 평시를 전제로 한 문장이 없다. 근거 칸은 바꾸지 않았고, design_notes 의 '실패 요청 평균 초당 약 28건(하루 중 5~30)' 만 새 평시 값으로 고쳤다. infra_anchor 의 평시 값에 새 평시 실측을 더했다.

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(Harness 2026-01-08, 링크)와 요소별 대응표가 있고 기전이 같다(회전 단계가 앱이 쓰는 DB 계정을 비활성화해 인증을 잃음, 옛 계정 재활성화로 복구). 다른 점 셋을 §2 에 적었다 (원칙 1)
- [x] 분류 장부를 갱신했다(§4-1 행, §6 기록). 묶음 O 3 → 4(3%), 정답 위치 DB 계정 4 → 5(4%), 결제 경로 14(10%) 무관, 서비스 민원 13(가장 적음). 어느 축도 20% 에 닿지 않고 단순 규칙 적중률 판정 통과 (원칙 2)
- [x] 근본 원인 위치: db01 PostgreSQL 앱 계정 petition_app(`deploy/steps/db.sh:41`, `render.py:430`, 주입 `vmdb_executor_common.py:482-485`) (G1)
- [x] 근본 원인의 흔적: `lucida_logs_local` 의 db01 PostgreSQL 로그 감시(FATAL)와 auth.log 감시(WARN), `syslog_local` hostname db01. 같은 감시 경로의 FATAL 과 sudo 줄이 12-08 같은 db01 에서 119 에 닿은 것을 조회했다(§7) (원칙 3)
- [x] 핵심 증거가 표본 데이터에 있지 않다(로그 감시는 패턴에 맞는 줄 전수, 트레이스, APM 없음) (원칙 3)
- [x] 계기의 흔적: 운영자 ssh 로그인과 sudo psql 두 줄(ALTER ROLE, pg_terminate_backend). 인공 지연 없음 (원칙 4)
- [x] 정답이 관제 데이터로 낼 수 있는 결론이다(FATAL 문구가 계정과 '로그인할 수 없음' 을 말함). 회전 절차와 의도는 beyond_data (원칙 5)
- [x] 정답지 세 칸: target_id db01 서버 대상, trigger_target_id 비움, partial 은 was01, was02, web01 (원칙 6)
- [x] 감지, 피해 판정, RCA 증거를 §6 에 나눠 적었다 (원칙 7)
- [x] 주입 도구가 데이터에 시나리오 id 를 남기지 않는다: 운영자가 치는 문장은 실제 계정 이름과 일반 SQL 뿐, 가드 작업 이름은 role-petition_app, 실행기 시험이 stdin 에 'F89' 가 없음을 확인 (원칙 8)
- [x] 피해 계산(§9-1)과 중단 조건 회피(§9-2), 판정 모의(§9-3) (원칙 9)

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

- DB 계정 단위의 관제 대상이 없다(DPM 없음). 계정 로그인 거절이 계정 대상 이벤트로 서지 않고 서버 로그 감시 줄로만 닿는다.
- ALTER ROLE 같은 DDL 은 log_statement ddl 로 서버 로그에 LOG 수준으로 남지만 감시 패턴(ERROR, FATAL, PANIC, WARNING)에 걸리지 않아 119 에 오지 않는다. 변경의 흔적은 운영자 sudo 줄뿐이다.

## 12. 이번에 바꾼 공용 부분

- `vmdb_executor_common.py`: `APP_ROLES`, `ROLE_BODY`(모드 login-disable 의 노드 몸체)를 덧붙임. 기존 몸체(NODE_BODY, DDL_BODY, EXPORT_BODY, SEQUENCE_BODY)는 그대로.
- `vmdb_lock_executor.py`: 계약 F89-R, `ROLE_KEYS`, `MODES` 에 login-disable, `check_login_disable`, 호출 분기. 기존 모드의 파라미터와 인자는 그대로(시험이 확인).
- `tests/vm_sandbox.py`: 가짜 psql 이 계정 로그인 속성(role-login), 세션 수, 끊기 호출 수에 답함. 기존 꼴은 그대로.
- 상태 파일을 두지 않는다: 상태, cleanup, 가드가 카탈로그의 rolcanlogin 을 읽는다. 시험이 확인한 경우: 정상 cleanup, 운영자 없이 root cleanup, 가드 발동, db01 재부팅 뒤(가드 파일 지워짐) cleanup, 운영자가 먼저 되돌린 뒤 가드 발동(ALTER ROLE 안 침), 낡은 가드 파일이 남은 채 preflight 와 run, 카탈로그를 못 읽을 때 cleanup 실패와 가드 유지.

## 13. 검사 기록

2026-12-09 KST(전용 워크트리, 커밋 전): 전체 unittest 1069 통과, test-scenarios.sh 통과, generate-manifests --check 157 통과, compile-plan `f89-r-petition-db-app-role-login-disabled` 통과, 러너 pytest 838 통과(옆 폴더 testbed-services 를 읽는 교차 검사 포함).
- 평가 권고 반영(2026-12-09): 원본 증상이 간헐 오류임을 대응표와 다른 점 2 에, F35-R 의 다른 도메인 R 변형임을 §2, §3 에, auth.log 하루 줄 수를 실측(179 ~ 197)과 녹화 앞 구간 대비로, 정답지 must_rule_out 의 trap 문장을 ens21 linkDown 으로 좁힘.
- 러너 미끼 검사(test_decoys 의 경로, 변경 없음 판정)가 처음에 정답지의 'inventory'(설치 인벤토리 경로)와 'order'(영어 설명의 '순서') 낱말을 쇼핑몰 재고, 주문 서비스로 읽어 걸렸다. 코드 위치를 render.py:430 으로 바꾸고 영어 문장을 고쳐 통과했다(정답 내용은 그대로).
