---
title: F88-R 설계 시트, SMS 전용 민원 포털에서 운영자가 처리 이력 표의 키 생성기를 낡은 덤프 값으로 되돌림
status: Draft
owner: project
last_reviewed: 2026-12-09
tags:
  - scenario
  - design
  - operator-change
  - civil-petition-sms
summary: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자 sysop 이 처리 이력 표 재적재를 마무리하며 작업 시작 때 떠 둔 덤프의 시퀀스 맞춤 줄(SELECT pg_catalog.setval)을 실행해 petition_history.history_id 의 identity 생성기가 가장 최근 키보다 약 10만 뒤로 가자, 민원 신청과 담당자 처리가 넣는 처리 이력 행마다 이미 있는 키를 받아 기본 키 위반으로 503 이 되고 읽기는 정상인 시나리오(RevenueCat 2022-11-23 재구성)의 설계 근거.
---

# F88-R 설계 시트

- id `F88-R`, slug `f88-r-petition-sms-history-sequence-rewound`, 도메인 `civil-petition-sms`(SMS 테스트베드)
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드, 녹화 대기 큐에 추가
- 주입 수단: 기존 실행기 `vmdb.lock` 에 새 모드 `sequence-rewind` 와 첫 계약(기존 모드 lock, drop-index, export 와 그 파라미터는 그대로). 동반 부하 없음(상주 부하가 피해를 낸다)
- 반복 4(이번 실행 목표: VM 테스트베드 두 도메인 20개, 이번 반복 도메인 `civil-petition-sms`)

## 0. 새 평시 정정 (2026-12-09): 확인만, 강도와 문턱 변경 없음

- 바뀐 평시(testbed-services 77bb1be, 정본 `vm-testbeds.md` "피해 계산"): 상주 부하에 로그인 없는 조회 시나리오 browse(저점 10 ~ 피크 60 rps)가 더해졌다. baseline(옛 여정, 5 ~ 30 rps)과 쓰기, 로그인은 그대로다.
- 평시 재조회(2026-12-09 14:40 ~ 16:15 KST, 77bb1be 뒤, 5분 평균, scratchpad `fix02/baseline-summary.md`): dbsvr01 CPU 중앙 28.6%(user 27.5%), 1분 부하 약 1.2, postgres 표본당 약 16개(cpu_pct 평균 6.7, 최대 26.7), 5432 연결 WAS 주소별 표본당 약 5.2, ESTABLISHED 19 ~ 20, 로그 감시 5xx, Pool empty, 느린 요청 0. 밤 저점 DB CPU 는 미실측(설계 목표 4 ~ 8%).
- 이 시나리오에 미치는 것: 피해 경로는 쓰기(신청, 담당자 처리의 처리 이력 INSERT)뿐이고 browse 는 쓰기가 없다. 그래서 피해 계산(§9-1 의 분당 쓰기, 키 소비, 신청 비정상 비율 모의), preflight 문턱(분당 처리 이력 쓰기 60, 범위 95%), 성공과 회복 문턱, 녹화 시각 조건은 모두 예전 그대로 맞는다. 기본 키 위반은 즉시 거절이라 DB CPU 가 낮에 약 29% 로 오른 것과 무관하고 entry_status 0 위험도 그대로 없다.
- 바뀐 서술: 요청 가운데 쓰기 몫이 baseline 요청의 약 17% 에서 전체 요청의 약 6% 로(browse 가 요청을 약 3배로 늘림), §7 단계 6 의 평시 DB CPU 값, §8 대조의 'DB 한가'. 정답지 근거 칸은 이미 방향과 문턱 문장('CPU 와 부하 평균이 포화되지 않는다')이라 고치지 않았다. design_notes 에 정정 기록 한 줄.

## 1. 요약과 비유

SMS 전용 민원 포털은 웹(websvr01), WAS 두 대(wassvr01, wassvr02), DB(dbsvr01) VM 이 한 업무망(192.168.131.0/24)에 있는 전통 3계층이고 SMS 에이전트로만 관제된다(syslog 전달, 라우터, NMS, DPM 없음). 민원 신청(여정 8%)은 한 트랜잭션에서 민원 행과 첫 처리 이력 행을, 담당자 처리(여정 11%)는 한 트랜잭션에서 상태 변경과 처리 이력 행 하나를 넣는다. 처리 이력 행의 키 `history_id` 는 앱이 주지 않고 표의 identity 생성기(시퀀스 `public.petition_history_history_id_seq`)가 준다.

운영자 sysop 이 dbsvr01 에서 처리 이력 표 재적재 작업을 마무리하며, 작업을 시작할 때 떠 둔 덤프의 시퀀스 맞춤 줄을 그대로 실행한다: `sudo -u postgres psql -X -d petition -c "SELECT pg_catalog.setval('public.petition_history_history_id_seq', N, true)"`. N 은 덤프 시점 값이라 지금 가장 최근 키보다 약 10만(포털 처리 이력 쓰기 약 9시간치) 뒤다(재구성: 행 옮기기는 하지 않고 시퀀스가 덤프 시점 값에 서는 결과만 만든다. 왜 그 덤프인지는 데이터 밖). 다음 쓰기부터 생성기가 이미 표에 있는 키를 내주고 PostgreSQL 이 기본 키 `petition_history_pkey` 위반(23505)으로 거절해, 신청과 처리가 몇 ms 안에 503 이 된다. 조회, 목록, 검색, 함, 통계, 로그인은 생성기를 쓰지 않아 평시와 같다. 약 10분 뒤 운영자가 생성기를 원래 값으로 다시 세우면 다음 요청부터 정상이다.

비유: 번호표 기계를 고치고 나서 어제 아침 사진에 찍힌 번호로 되돌려 놓은 은행 창구. 손님마다 이미 처리된 번호를 받아 전산이 "이미 있는 번호" 로 접수를 거절하고, 번호가 필요 없는 조회 창구는 멀쩡하다. 기계를 되돌린 기록과 거절 기록이 둘 다 남는다.

## 2. 원본 사례

- **RevenueCat, 2022-11-23**, 공식 엔지니어링 블로그 사후 보고 "Postmortem for Aurora Postgres Migration November 23 2022". 자료 문서 `ref-real-world-incidents.md` M21 에 이미 있다(F57-R 설계 때 더함). 이번에 자료 문서에 더한 것은 없다. 자료 문서가 옮긴 출처 사실:
  - Aurora Postgres 10.x 에서 14.x 로 올리려고 2:51 UTC 스냅숏에서 새 클러스터를 만들고 논리 복제로 따라잡은 뒤(8:51), 9:34 옛 클러스터를 읽기 전용으로 두고 트래픽을 넘김.
  - 연쇄 장애 가운데 하나로 기본 키 중복: "We did not realize that the state of sequences would not be copied to the databases." PostgreSQL 논리 복제는 표 값은 복사하지만 시퀀스 상태는 복사하지 않아 "For a handful of large tables, we ended up with primary key sequences running into" 기존 값.
  - 주 원인은 새 클러스터에 ANALYZE 가 돌지 않아 비효율적이던 질의 계획이었다(이 재구성은 그 고리를 쓰지 않는다).
- **F57-R, F57-P 와 같은 원본, 같은 기전이다.** F57-R(정식, 은행 Oracle BANKING.TRANSFERS 이전에서 identity 생성기 상태를 옮기지 않아 새 이체 ORA-00001)과 F57-P(정식, 쇼핑몰 PostgreSQL inventory_movements 이전 전환 뒤 시퀀스가 스냅숏 시점 값에서 다시 시작해 23505)가 묶음 Q 의 둘 다다. F57 의 R, P 칸이 차 있어 새 사례군 번호 F88 을 썼다(F87-R 이 F71 의 R 칸이 차서 새 번호를 쓴 선례). F57 과 다른 점: (가) 관측이 SMS 데이터뿐이다(트레이스, APM, DPM, KCM 없음). 변경은 운영자 sudo 줄로, DB 쪽 거절은 PostgreSQL 로그 감시 줄로만 닿는다. (나) 전환과 읽기 전용 구간, 세션 끊기 없이 운영자 명령 한 줄로 시퀀스가 뒤로 간다. (다) 피해가 쓰기 두 경로(신청, 처리)에만 있고 읽기가 정상이라, 같은 포털의 다른 쓰기 실패(F85-R 디스크, F86-R 잠금)와 오류 꼴로 갈라야 한다.

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | DB 이전(스냅숏 + 논리 복제) 뒤 새 클러스터로 쓰기를 넘김 | 운영자가 처리 이력 표 재적재를 마무리하며 작업 시작 때 떠 둔 덤프의 시퀀스 맞춤 줄을 실행 |
| 원인이 된 결함 | 시퀀스 상태가 복제되지 않아 큰 표의 기본 키 시퀀스가 스냅숏 시점 값에 머묾 | petition_history 의 identity 시퀀스가 덤프 시점 값(가장 최근 키보다 약 10만 뒤)에 섬 |
| 전파 경로 | 새 INSERT 가 이미 있는 키를 받아 기본 키 충돌 | 신청과 처리의 처리 이력 INSERT 마다 23505, 트랜잭션 되돌림 |
| 사용자 증상 | 해당 표에 쓰는 요청 실패 | 민원 신청과 담당자 처리가 모두 503, 읽기 정상 |
| 탐지된 경로 | 오류 증가(사후 보고) | 재구성에서는 바로: PostgreSQL 로그 감시 ERROR, 두 WAS 앱 ERROR, 접근 로그 503 |
| 완화와 복구 | 시퀀스를 표의 최대 키 위로 맞춤 | 운영자가 생성기를 저장해 둔 값(적어도 가장 최근 키)으로 다시 세움 |

원본과 다른 점(재구성이 고른 것):

1. 원본은 DB 클러스터 이전이고 재구성은 한 DB 안 한 표의 재적재 마무리다. 둘 다 "표 데이터는 현재인데 시퀀스는 스냅숏(덤프) 시점 값" 이고, 그 뒤 새 쓰기가 기존 키와 부딪힌다는 고리가 같다. 이 SMS 테스트베드에는 DB 서버가 한 대라 클러스터 이전을 재현하지 않는다(장부 Q 정의가 "이전, 복원, 복제 전환" 을 함께 센다).
2. 원본은 시퀀스를 "안 옮긴" 결과이고 재구성은 덤프의 시퀀스 줄을 "다시 적용한" 결과다. pg_dump 의 데이터 출력은 시퀀스마다 `SELECT pg_catalog.setval(...)` 줄을 담고, 그 줄을 나중에 적용하면 같은 결과(스냅숏 시점 값)가 된다.
3. 원본에서 실패한 표의 수와 규모는 "a handful of large tables" 이고 재구성은 한 표다.

## 3. 숫자 근거 (2026-12-08, `scenario-stats.py`, 정식 + 후보)

- 서비스: civil-petition(민원, T 와 S 합) 12, commerce 40, core-banking 39, food-delivery 39(합 130). 지휘 세션 요청이 민원 두 도메인 20개이고 이번 반복은 `civil-petition-sms`. S 의 기존 후보는 F80-P(DB 메모리 OOM, A+B, 노드), F81-R(DB 색인 삭제, F, DB 테이블(민원)), F84-R(WAS 앱 설정, G, 민원 포털 앱), F87-R(DB 접속 허용 규칙, G, DB 인스턴스) 넷이다.
- 묶음: Q(데이터 이전 뒤 부속 상태 어긋남) 2(1.5%) → 3. 가장 적은 축의 하나다(N 0, M 1, H 2, I 2, Q 2). 20% 상한(약 26) 아래. 가장 큰 묶음은 J 21(16%), D 18(14%), G 16(12%).
- 정답 위치: DB 테이블(민원 이력) 0 → 1(§2-1 의 "DB 테이블(<무엇>)" 꼴, 새 줄 필요 없음). 결제 경로 합계 14(10%)와 무관.
- 단순 규칙 적중률(§3-1): 통과.
- 장부와 catalog 대조: 어긋난 id 없음(장부 맞출 것 없음).

이 후보를 고른 이유: 묶음 Q 가 2건뿐이고 둘 다 쿠버네티스 도메인 정식이라, SMS 데이터만 있는 VM 포털에서 같은 기전을 다른 증거 길(운영자 sudo 줄 + 서버 로그 감시 줄)로 내는 것은 관제 AI 에 새 추론 길을 준다. S 의 기존 후보 넷이 DB 자원, 질의 계획, 앱 설정, 접속 규칙이고 "DB 데이터와 부속 상태의 어긋남" 은 없다. 겉 증상(쓰기만 실패, 읽기 정상)은 F85-R(디스크 가득), F86-R(표 잠금)과 겹치고 정답이 달라 관계 H 성격의 감별 가치가 있다(§8). 정답 위치 DB 테이블(민원 이력)은 0 이다.

### 3-1. 단순 규칙 적중률

`python3 scenario-stats.py <WT> --candidate F88-R`(정답지와 장부 행을 쓴 뒤):

- 판정 **통과**. 세트 구성 변경 원인 11/23(47.8%) → 12/24(50.0%), 하한 30% 위.
- 규칙 1, 2, 6: 적중률 13.0% → 12.5%, 정밀 100% → 100%(미끼와 함께 75.0%). 규칙 5: 34.8% → 37.5%. 규칙 3, 4: 0.
- 상한(정밀 75%)을 넘는 규칙 1, 2, 6 은 이 후보가 들어오기 전부터 넘어 있고 이 후보가 더 밀지 않는다(적중률은 내려간다). 조건이나 권고 없음.

### 3-2. 후보 목록과 버린 이유 (3단계 넓게 뽑기)

출발은 부품 지도와 기전(M1~M23)이고 S 부품은 웹(Apache), WAS(Tomcat, JVM, 풀, 시계, systemd 유닛), DB(PostgreSQL 설정, 계정, 스키마, 시퀀스, NIC), 서버 자원(디스크), 망이다. 이번 실행의 반복 1~3 이 버린 후보(MaxRequestWorkers, JVM 힙, shared_buffers, 읽기 전용 기본값, max_connections, 비밀번호 회전, 호스트 방화벽, statement_timeout, VACUUM FULL, 균형기 구성원)는 같은 사유라 다시 적지 않는다.

| # | 후보(기전 × 부품) | 원본 | 결과 |
|---|---|---|---|
| 1 | 운영자가 낡은 덤프의 시퀀스 줄로 처리 이력 표 키 생성기를 되돌림 (Q, DB 테이블(민원 이력)) | RevenueCat 2022-11-23 공식 | **선택**. F57-R, F57-P 와 같은 원본, 같은 기전의 SMS 판, 차이는 §2 |
| 2 | 다음 릴리스의 스키마 변경(앱이 쓰는 열 이름 바꿈)을 WAR 배포보다 먼저 dbsvr01 에 적용 (L, DB 테이블) | Onfido 2024-10-18 공식 | 순위 뒤: L 9(6.9%)로 Q 2 보다 많고, 피해 꼴(쓰기나 읽기 일부가 DB ERROR 로 즉시 503)이 1 과 같아 이번 반복에는 하나만 낸다. 다음 반복 후보로 남는다 |
| 3 | dbsvr01 업무 NIC 에 운영자가 tc tbf 를 단위 착오로 검(K, 노드) | F82-R(T 라우터)과 같은 꼴 | 순위 뒤: K 6, 정답 위치 노드, 디스크 14(10.8%)로 많고, 서버 NIC 에 운영자 경로 tc 를 거는 실행기 새 모드가 필요하다 |
| 4 | 운영자가 대상을 착각해 dbsvr01 PostgreSQL 유닛을 멈춤 (P+B, DB 인스턴스) | GitLab.com 2024-09-03 공식 | 순위 뒤: F80-H(T)와 같은 원본, 같은 주입(vm.service stop)이라 S 판은 주입 수단 차이가 없고 P 15(11.5%)로 많다 |
| 5 | WAS 로그 폭주로 / 가득 (A, 노드) | Spotify 2013-04(Huang 표 1, 과도한 로깅이 장애를 유지) | 버림 원칙 1, 9: 원본은 로깅이 장애를 "유지" 시킨 것이지 원인이 아니고, 평시 로그 속도로는 30GB 를 녹화 창 안에 채우지 못해 채우기 도구를 써야 해 기전이 바뀐다 |
| 6 | Tomcat 유닛 TasksMax 하향 배포로 스레드 생성 실패 (G/A, 민원 포털 앱) | AWS Kinesis 2020-11-25 공식(용량 증설 뒤 스레드 수가 OS 한도를 넘음) | 버림 원칙 1, 9: 원본은 증설로 스레드 수가 늘어 한도를 넘은 것인데 이 포털은 동시성이 1 미만이라 새 스레드가 필요 없어 한도에 닿지 않고, 한도를 기동 스레드 수 아래로 내리면 재시작 실패(B)로 기전이 바뀐다 |
| 7 | WAS 시계를 앞당기는 시간 동기 설정 (시계, 노드) | SchemeServe 2025-03-30 공식(JWT 시각 시간대 어긋남) | 버림 원칙 1, 9: 앱에 시각을 검증하는 토큰이 없고 세션 만료만 영향을 받아 재로그인으로 흡수된다(피해 미미), 기전이 다르다 |
| 8 | 운영자가 websvr01 에 DB 주소를 별칭으로 붙여 IP 충돌 (K/P, 노드) | 없음 | 버림 원칙 1: 자료 문서에 공식 사례가 없고 이번 반복에서 웹 검색을 하지 않았다 |

## 4. 인과 사슬 (코드와 인프라 위치)

1. 계약: `scripts/scenarios/profiles/vmdb_lock_executor.py:67-75`(CONTRACTS F88-R, mode sequence-rewind, 표 petition_history, 열 history_id, rewind_rows 100000, min_writes_per_min 60).
2. 노드 본체: `scripts/scenarios/profiles/vmdb_executor_common.py` SEQUENCE_BODY(check: 시퀀스 있음, 지금 앞서 있음, 되돌릴 범위 키 95% 이상 차 있음, 15초 n_tup_ins 로 분당 쓰기; prepare: 현재 값 저장, 목표 = 가장 최근 키 - 100000; undo_body: greatest(저장 값, 가장 최근 키, 현재 값) 로 앞으로만; op_apply_script `:405-408`: 운영자가 치는 setval 한 줄; op_remove_script: 저장 값과 가장 최근 키 가운데 큰 값).
3. 키 생성기: `civil-petition/db/schema.sql:52-53`(history_id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY).
4. 쓰기 경로: `PetitionRepository.java:29-46`(create, @Transactional, 민원 INSERT 뒤 처리 이력 INSERT, history_id 없음), `:79-101`(process, @Transactional, UPDATE 뒤 처리 이력 INSERT).
5. 앱 응답: `ApiExceptionHandler.java:23-26`(DataAccessException → ERROR 'database access failed: <가장 깊은 원인>' 와 503 'database unavailable'). DuplicateKeyException 도 DataAccessException 이다.
6. 균형기: 앱이 응답한 503 은 다른 WAS 로 넘기지 않는다(두 WAS 모두 같은 DB 라 넘겨도 같다).
7. 흔적 통로: `civil-petition/deploy/monitoring/log-monitors.json:73-80`(PostgreSQL 로그 감시 errorPattern '.*ERROR.*'), `:23-26`(auth.log sudo COMMAND WARN), 앱 로그 ' ERROR '와 'Exception', 접근 로그 5xx. 서버 로그 설정 `templates/db/logging.conf:39-43`(log_statement 'ddl': setval 은 SELECT 라 문장 줄이 없다), lc_messages C(영어 문구).

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): dbsvr01 서버 대상 `ef2e9ef9-936c-4a8e-afc8-b4e1a19b715d`, target_kind node(그 서버의 PostgreSQL 처리 이력 표 키 생성기). S 에는 DB 대상이 없어 서버 대상으로 적는다(F81-R 과 같음).
- 계기(`trigger_target_id`): 비움(근본과 같은 곳, 운영자 변경이 곧 계기).
- 정답 인정(accept): dbsvr01 이름과 대상 번호, PostgreSQL 로그 감시 대상(`0fb375aa-...`, 기본 키 위반 ERROR 가 나온 곳), auth.log 감시 대상(`fb2b26aa-...`, 운영자 변경 줄이 나온 곳).
- 부분(partial): wassvr01, wassvr02(오류를 낸 WAS)와 그 앱 로그 감시, websvr01(503 을 돌려준 곳).
- 원칙 6: 요청은 정당했고 앱은 키를 주지 않고 생성기를 믿었을 뿐이며 PostgreSQL 은 제약대로 거절했다. 잘못된 것은 표 데이터와 어긋나게 생성기를 되돌린 운영자의 시퀀스 변경이다(원본 RevenueCat 의 "시퀀스 상태가 데이터와 함께 오지 않음" 과 같은 층위).
- 원칙 5: 관제 데이터만으로 낼 수 있다. dbsvr01 auth.log 감시 줄이 setval, 시퀀스 이름, 숫자를 그대로 보이고, PostgreSQL ERROR 가 위반한 제약 이름(petition_history_pkey)을 직접 말한다. 생성기를 몇 키 뒤로 세웠는지와 왜 그 덤프인지는 beyond_data.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 기대 |
|---|---|---|
| 감지 | dbsvr01 PostgreSQL 로그 감시 ERROR 급증(녹화 앞 구간에 이런 줄 없음), 두 WAS 앱 로그 ERROR 급증, websvr01 과 두 Tomcat 접근 로그 5xx | 이벤트, 군집, 인시던트는 기대로만 적는다(합격 조건 아님) |
| 피해 판정 | 러너: 상주 부하 민원 신청 비정상 비율(설계 약 0.95 이상, 문턱 0.5) | 평시 약 0 |
| RCA | dbsvr01 auth.log 운영자 setval 줄과 같은 분부터의 petition_history_pkey 위반 ERROR, 실패가 대부분 쓰기 두 경로이고(미끼 WAS 재시작 순간의 몇 줄 제외) DB 자원은 평시 | §7 |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

평시 값은 2026-12-08 KST 119 조회(읽기 전용, 날짜 분할과 시각 범위를 건 질의, 119 자료는 11-30 부터).

| 단계 | 읽는 곳(표, 칸, 대상) | 평시 | 장애 때(설계 예상, 첫 실행에서 확인) |
|---|---|---|---|
| 1. 사용자 피해 | `lucida_logs_local`, `event_source=log_monitor`, websvr01 접근 로그 감시 `d4394f56-...`(ERROR = 5xx 줄) | 7일 12줄(12-08 12:37 ~ 12:49 KST 한 묶음) | 503 줄이 cleanup 까지 이어지고 대부분의 경로가 POST /petition/api/petitions, POST /petition/api/staff/petitions/<번호>/process(미끼 WAS 재시작 순간의 몇 줄 제외) |
| 2. 어느 WAS 인가 | 같은 표, 두 WAS 의 Tomcat 접근 로그 감시 `86fc8dcd-...`, `0c4c7c2b-...`, 앱 로그 감시 `d2063720-...`, `c97d51e4-...` | 앱 로그 ERROR 0(wassvr02 WARN 9 은 야간 배치 느린 요청), Tomcat 접근 로그 5xx 0 | 두 WAS 모두 같은 때 'database access failed' ERROR 와 쓰기 경로 503 |
| 3. 왜 실패하나 | 두 WAS 앱 ERROR 줄 본문 | 없음 | 원인 문구가 'duplicate key value violates unique constraint "petition_history_pkey"': 연결 문제가 아니라 DB 가 쓰기 문장을 제약 위반으로 거절 |
| 4. DB 쪽에서 무엇이 보이나 | dbsvr01 PostgreSQL 로그 감시 `0fb375aa-...`(ERROR) | 7일 0줄 | 같은 분부터 petition_app@petition ERROR 기본 키 중복 줄이 쓰기 속도(초당 몇 건)로 |
| 5. 누가 무엇을 바꿨나 | dbsvr01 auth.log 감시 `fb2b26aa-...`(WARN, 'COMMAND=') | sudo COMMAND 줄(KST 날짜별 12-01~12-07: 16, 12, 10, 14, 10, 10, 16, 12-08: 22, 2026-12-09 01:37 KST 조회). 꼴은 systemctl status, PostgreSQL 로그 tail 과 grep, 12-08 의 psql 다섯 줄(둘은 -c 로 읽기 전용 조회 문장이 보이고, 셋은 `psql -d petition -XAt` 로 문장이 표준 입력이라 내용이 119 에 없다). 날마다 흔들리므로 정답지는 녹화 앞 구간 대비로 적었다: 녹화 앞 구간에 setval 을 담은 줄이 없다 | 운영자 sysop(TTY 있음, USER=postgres)의 psql -c "SELECT pg_catalog.setval('public.petition_history_history_id_seq', <숫자>, true)" 한 줄이 첫 ERROR 직전 |
| 6. DB 가 멀쩡한가 | `process_snapshot`(dbsvr01, name postgres), `host_connections`(dbsvr01, local_port 5432, remote_addr), VM `sms.cpu.utilization`(대상 `1b3e4ab0-...`), `/pgdata` 사용률 | postgres 16개, CPU 최대 1.01%(1시간), 5432 연결 192.168.131.21 과 .22 에서 표본마다 5(1시간 119 표본), CPU 24시간 중앙 1.3~2.9%(12-08 저녁부터 12-09 새벽 KST 세 번 조회, 흔들림, 옛 평시). 새 평시(12-09 14:40~16:15 KST) CPU 중앙 약 29%, postgres 표본당 약 16개(cpu_pct 평균 6.7), 5432 연결 WAS 별 약 5(§0) | 그대로: 녹화 앞 구간 대역 안: pid 같음, 연결 수 같음, CPU 평시 대역, /pgdata 평시. FATAL 없음 |
| 7. 다른 원인 배제 | 두 WAS 와 websvr01 auth.log 감시, `sms.server.icmp_status` | 평시 | WAS, 웹 쪽 운영자 줄은 미끼(설정 재적용, WAR 재배포)일 수 있으나 오류 문구가 DB 제약 위반이고 두 WAS 가 같은 때 실패한다 |

조회 예(평시 dbsvr01 쪽 5432 연결):
```
SELECT remote_addr, direction, state, count() rows, uniqExact(timestamp) snaps
FROM lucida.host_connections WHERE timestamp > now() - INTERVAL 1 HOUR
  AND target_id='ef2e9ef9-936c-4a8e-afc8-b4e1a19b715d' AND local_port=5432 GROUP BY 1,2,3
→ 192.168.131.21 in ESTABLISHED 595 119 / 192.168.131.22 in ESTABLISHED 595 119
```
조회 예(dbsvr01 auth.log 감시 30일, COMMAND 꼴별): systemctl status postgresql@16-main 51, tail -n N PostgreSQL 로그 51, psql 5(12-08, 둘은 -c 읽기 전용 문장, 셋은 문장이 표준 입력이라 119 에 내용 없음), 그 밖 grep, awk 로그 읽기. CRON 세션 열림 1,443, sudo 세션 열림 109.

핵심 증거가 표본 데이터가 아니다: 로그 감시는 패턴에 맞는 줄 전수, 연결과 프로세스는 30초, 60초 전체 표본이다. 트레이스, APM, DPM 은 이 도메인에 없다.

## 8. 감별

### 8-1. 같은 증상의 다른 원인과 가르기

| 비교 | 공통 | 가르는 관측 |
|---|---|---|
| F57-R, F57-P(같은 원본, 같은 기전, 정식) | 시퀀스 상태가 데이터보다 뒤에 서서 새 INSERT 가 기본 키 위반 | F57 은 쿠버네티스 도메인의 DB 이전 전환(읽기 전용 몇 초, 세션 끊기)과 함께 오고 DPM, 트레이스로 보인다. F88-R 은 전환 없이 운영자 한 줄, SMS 로그 감시 줄로만 보인다 |
| F85-R(T 포털, /pgdata 가득) | 쓰기만 503, 읽기 정상 | F85-R 은 /pgdata 100%, 오류가 'No space left on device', 검사점 PANIC 재시작. F88-R 은 디스크 평시, 오류가 기본 키 중복, 재시작 없음 |
| F86-R(T 포털, 감사 내보내기 SHARE 잠금) | 쓰기가 막힘 | F86-R 은 쓰기가 연결을 쥔 채 기다려 풀이 차고 모든 경로가 3초 뒤 실패('Pool empty'). F88-R 은 기다림 없이 쓰기 두 경로만 즉시 실패 |
| F81-R(같은 S 포털, 운영자 psql 색인 삭제) | dbsvr01 운영자 psql 줄 | F81-R 은 DB CPU 포화, 풀 고갈, 느린 요청. F88-R 은 DB 자원이 평시 대역(포화 없음), 쓰기 문장만 ERROR |
| F87-R(같은 S 포털, 운영자 pg_hba 축소) | dbsvr01 운영자 변경, DB 쪽 거절이 서버 로그에 | F87-R 은 wassvr02 연결만 인증 단계 FATAL, 요청 절반쯤. F88-R 은 두 WAS 모두 연결되고 쓰기 문장만 ERROR |
| F84-R(같은 S 포털, WAS 앱 설정 5433) | 포털 5xx, 운영자 줄 | F84-R 은 운영자 줄이 두 WAS 에, 오류가 TCP 거부, 모든 DB 경로 실패. F88-R 은 운영자 줄이 dbsvr01 에, 쓰기만 |

### 8-2. 정답지 감별(must_support, must_rule_out, contrast_with)

정답지 `scenario-metadata.json` F88-R 에 적었다. must_rule_out 여섯: 디스크 가득 아님, 표 잠금 대기 아님, DB 다운이나 연결, 인증 거부 아님, WAS 배포나 앱 설정 변경(미끼 포함) 아님, 앱이 키를 중복해 넣은 것 아님(키는 생성기가 줌), 부하 급증 아님.

**근거 칸 정정(2026-12-09, 사용자 결정, 스킬 `references/files-and-checks.md` 의 "정답지 근거 항목 쓰기")**: 정답지의 근거 칸(must_support, must_rule_out, distinguishing_evidence, user_impact, 원인의 관측 도달 경로)에서 숫자, 상태코드 글자, 정확한 순서와 시각을 녹화마다 확인할 수 있는 방향과 문턱으로 바꿨다. 상태코드는 5xx 로, '직전', '같은 초', '같은 분', '같은 때' 는 빼거나 '장애 시작 무렵', '장애 동안' 으로, 주입이 덜어 내거나 더하는 자원의 '평시와 같다' 는 '포화되지 않는다, 바닥나지 않는다, 오르지 않는다(내려갈 수 있다)' 로, 부하기 원천(초당 실패 건수, 실패 비율)은 119 에 없어 근거에서 뺐다. db01, dbsvr01, WAS CPU 절대값은 평시 부하를 올리는 작업이 진행 중이라 근거에 쓰지 않는다. 뺀 설계 수치는 이 시트의 다른 절과 정답지 story_ko.design_notes 마지막 항목에 기록으로 남는다. 이 시나리오에서 뺀 것: 503, 실패 '몇 ms', 'DB 자원 녹화 앞 구간 대역 안'. 119 에 줄을 보낸 실측이 없는 감시(아래 §9-4 6번)의 '없다' 근거(PostgreSQL 로그 FATAL 없음, 두 WAS 앱 로그 'Pool empty' 없음)는 뺐다. 2차 평가 반영: /pgdata 는 '가득 참 근처로 가지 않는다' 로, 같은 도메인 미끼 후보가 0개라 '미끼 WAS 재시작 순간 제외' 문구를 뺐다. 3차 정정: 사용자 피해는 '거의 모든 시도' 로(보관 배치가 빈 키를 만들 수 있다) 적었다. 같은 감시의 '녹화 앞 구간에는 이 꼴이 없다' 는 '생긴다' 와 묶어 '전달이 확인되면' 조건으로만 정답지에 남겼다(2차 평가 반영).

### 8-3. 미끼와 "운영자 변경 줄 = 정답" 지름길

러너 미끼(U7)는 웹 서버 설정 재적용과 WAS WAR 재배포라 WAS, 웹 쪽 운영자 줄과 재배포가 섞일 수 있다. 정답은 그 줄이 아니라 dbsvr01 의 setval 줄이고, 가르는 근거는 오류 문구가 PostgreSQL 의 처리 이력 기본 키 위반이고 그 ERROR 가 dbsvr01 서버 로그에서 setval 줄 뒤에만 나오며, 두 WAS 가 같은 때 같은 꼴로 실패한다는 것이다. 정답지에 미끼 이름을 적지 않고 "앞선 운영자 줄의 자리와 오류 문구" 로 가르게 썼다.

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유: 쓰기마다 이미 있는 키를 받는다

- 처리 이력 INSERT 는 신청과 처리 두 쓰기 경로 모두에 있고(같은 트랜잭션), 앱은 키를 주지 않는다. 생성기가 가장 최근 키보다 뒤에 서면 쓰기마다 다음 키를 받아 이미 있는 행과 부딪힌다.
- preflight 가 되돌릴 범위(가장 최근 키 아래 10만 키)의 95% 이상이 차 있음을 확인한다. 그래서 신청과 처리의 95% 이상이 실패한다(되돌린 범위의 빈 키에 걸린 몇 건만 된다). 보관 배치는 가장 오래된 민원(약 16일 넘은 것)과 그 이력을 옮기므로 최근 범위에서 빠지는 키는 드물다(되돌려진 트랜잭션이 쓴 키, 오래 열려 있다 최근 처리된 민원의 이력). 실제로 얼마나 차 있는지는 preflight 가 그때 잰다.
- 장애 중 되돌린 범위의 빈 키(보관 배치가 옮긴 행 자리 등)를 받아 성공한 INSERT 는 cleanup 뒤에도 남는다(최대 되돌린 범위의 5%, preflight 문턱). 그 키는 `petition_history_archive` 의 옛 행과 같을 수 있지만 보관 표는 `(LIKE petition_history)` 라 기본 키가 없어 오류는 나지 않는다(`civil-petition/db/schema.sql:86`). 관제 데이터에는 보이지 않는다(beyond_data).
- 실패한 호출도 생성기를 한 칸씩 올린다. 피크 30 rps 에서 10분 동안 쓰는 키는 약 3,200, 20분 상한이어도 약 6,400(되돌린 범위의 6.4%)이라 장애 중에 가장 최근 키를 넘지 않는다(모의 `f88r/sim_success.out`).
- "별도 작업이 CPU 를 쓴다" 꼴이 아니라 "쓰기가 즉시 거절된다" 꼴이라 테스트베드가 한가해도 피해가 난다. 다만 쓰기가 거의 없는 한밤에는 피해의 양이 작아 preflight 가 분당 처리 이력 쓰기 60 미만이면 거절한다(약 5.6~6.4 rps 미만, 모의).
- 피해 몫: 여정의 19%(신청 8, 처리 11), baseline 요청의 약 17%(2026-12-09 부터 browse 가 더해져 전체 요청으로는 약 6%, 판정은 신청 단계 비율이라 영향 없음). 503 은 로그인 상태를 바꾸지 않아(부하기는 401 에만 로그인을 다시 한다) 가상 사용자가 신청과 처리를 계속 보낸다.

### 9-2. 러너 필수 중단 조건(entry_status 0)에 걸리지 않는 이유

- entry_status 는 부하기의 마지막 민원 신청 상태다. 생성기가 뒤에 선 동안 신청은 몇 ms 안에 503 이다. 0(응답 없음, 10초 시간 초과)이 되려면 요청이 10초 넘게 붙잡혀야 하는데 거절이 즉시이고 풀, 연결, DB 자원이 평시라 생기지 않는다.
- 운영자의 setval 은 짧은 SELECT 하나라 잠금이나 재시작이 없다(시퀀스 갱신은 다른 세션의 nextval 을 막지 않는다).

### 9-3. 판정과 강도

- 강도: 계약 하나(rewind_rows 100000, 되돌릴 범위 키 95% 이상 차 있음, 분당 처리 이력 쓰기 60 이상), 10분 유지(min_hold 10m, settle 60s, timeout 15m, max_injection_duration 20m). 강도 찾기 사다리 없음.
- 성공: `submit_nonok_rate`(loadgen.write_step_status_rate, 단계 submit) ≥ 0.5, 3틱. 설계 예상 약 0.95 이상.
- 배제: achieved_rps < 2.0(2틱), 중단: entry_status = 0(2틱), 회복: target_health 200, entry_status 200, submit_nonok_rate < 0.1, lookup_nonok_rate < 0.1(2틱).
- 모의(scratchpad `f88r/sim_success.py`, 결과 `sim_success.out`, 신청 하나의 실패 확률 0.95, 30초 창 신청 수 포아송): 저점 5rps 에서 창당 평균 12건, 0건 창 확률 6.1e-6, 문턱 아래 창 0, 3틱 연속 성공 1.000. 그 위 rps 는 모두 1.000. 평시(장애 없음) 신청 비정상은 약 0 이라 문턱 0.5 와 멀다.
- 녹화 시각: KST 02~05시(야간 보관 배치, 백업, 쓰기 적음)를 피한다. preflight 의 분당 쓰기 60 이 그 시간 대부분을 거절한다.

### 9-4. 첫 실행 확인 항목 (아직 실측 없음)

1. dbsvr01 auth.log 감시의 운영자 줄 꼴(sudo 가 따옴표와 괄호를 어떻게 적는지, 숫자가 그대로 보이는지).
2. dbsvr01 PostgreSQL 로그 감시에 'duplicate key value violates unique constraint "petition_history_pkey"' ERROR 가 쓰기마다 한 줄 오는가(DETAIL, STATEMENT 줄은 ERROR 낱말이 없어 감시에 안 맞는다).
3. 두 WAS 앱 ERROR 줄의 문구와 여러 줄 예외(스택 추적의 'Exception' 줄)가 감시 줄을 몇 줄씩 만드는가.
4. 접근 로그 503 이 대부분 쓰기 두 경로인가, 미끼 WAS 재시작(war_redeploy) 순간의 GET 5xx 가 있는가, 신청 비정상 비율이 1.0 근처인가.
5. cleanup 뒤 다음 신청부터 200 인가.
6. 119 전달 확인: dbsvr01 PostgreSQL 로그 감시(`0fb375aa-e758-4101-a680-6cfb43b719a1`), 두 WAS Tomcat 접근 로그 감시(`86fc8dcd-5b23-4ece-8c0c-8bfcada414e0`, `0c4c7c2b-506a-4c1a-9368-23dc40e18120`), wassvr01 앱 로그 감시(`d2063720-6a36-4452-b3d5-64a2d2167207`)는 11-30 뒤 119 에 0줄이다(2026-12-09 재조회, `lucida_logs_local` 의 `event_source='log_monitor'` 를 서버 대상 번호와 파일 경로로 셈)(wassvr02 앱 로그 감시는 WARN 이 온다). 정답지 must_support 2, 3, 4번이 이 감시가 줄을 '남긴다' 를 근거로 쓰므로 **첫 실행에서 전달을 확인한다**. 안 오면 그 근거를 사람이 다시 본다(원인 추적 길은 auth.log 감시의 운영자 줄, wassvr02 앱 로그 ERROR, websvr01 접근 로그 5xx 로도 이어진다). 이 감시들의 '없다'(FATAL 없음, 'Pool empty' 없음)는 근거에서 뺐다. 같은 감시의 '녹화 앞 구간에는 이 꼴이 없다' 는 '생긴다' 와 묶어 '전달이 확인되면' 조건으로만 정답지에 남겼다(2차 평가 반영).

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(RevenueCat 2022-11-23, 공식 엔지니어링 블로그 사후 보고)와 요소별 대응표, 기전 동일(시퀀스 상태가 표 데이터와 함께 오지 않아 스냅숏 시점 값에 서고 새 쓰기가 기존 키와 충돌) (§2)
- [x] 장부 갱신(§4-1 행, §6 기록), 묶음 Q 2→3(1.5%), 정답 위치 DB 테이블(민원 이력) 0→1, 결제 경로 14(10%) 무관, 서비스 민원 12, 고른 이유, 20% 상한 아래, 단순 규칙 판정 통과 (§3)
- [x] 근본 원인 위치: `civil-petition/db/schema.sql:52-53`(identity 키), 시퀀스 `public.petition_history_history_id_seq`, 계약 `vmdb_lock_executor.py:67-75` (§4)
- [x] 근본 원인의 흔적이 119 에서 조회됨: auth.log 감시의 운영자 sudo 줄 평시 꼴(KST 날짜별 10~22줄, -c 로 보이는 문장에 setval 없음, 정답지는 녹화 앞 구간 대비), PostgreSQL 로그 감시(평시 0줄, ERROR 패턴), 앱 로그 감시(ERROR 평시 0) (§7)
- [x] 핵심 증거가 표본 데이터(트레이스, APM)에만 있지 않다: 이 도메인은 트레이스, APM 이 없고 증거는 로그 감시 전수 (§7)
- [x] 계기 흔적: auth.log 감시의 운영자 setval 줄(시퀀스 이름과 숫자). 인공 지연 없음 (§7)
- [x] 정답이 관제 데이터로 낼 수 있는 결론(위반 제약 이름과 변경 줄이 직접 말함), 코드 설계 결함 추론 불필요 (§5)
- [x] 정답지 세 칸이 원칙 6대로(근본 dbsvr01 처리 이력 키 생성기, 계기 비움, 부분 두 WAS 와 websvr01) (§5)
- [x] 감지, 피해 판정, RCA 증거 각각 (§6)
- [x] 주입 도구가 데이터에 시나리오 id 를 남기지 않음: 운영자 줄은 시퀀스 이름과 숫자뿐이고, 실행기 배관 줄은 첫 rsyslog 규칙이 거른다(S 흔적 표 §4-1). 실행기 상태 파일 이름 `seq-petition_history` 는 중립이고 119 로 가지 않는다. run 입력에 F88 낱말이 없음을 시험이 본다
- [x] 피해 계산(§9-1)과 필수 중단 조건 회피(§9-2), 모의(§9-3)

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

- S 는 DB 안의 객체 상태(시퀀스 값, 표 최대 키)를 수집하지 않는다(DPM 없음). 생성기가 데이터보다 뒤에 섰다는 사실은 운영자 줄의 숫자와 거절 문구로만 추론된다.
- change-detect 는 DB 안 변경을 원천으로 갖지 않는다. setval 은 change-detect 이벤트로 서지 않고 auth.log 감시 줄로만 선다.
- 기본 키 위반 ERROR 가 "데이터 쓰기 거절" 범주로 이벤트화되는지는 제품 쪽 관찰이다.

## 12. 이번에 바꾼 공용 부분

- `vmdb_lock_executor.py`: 계약 `CONTRACTS["F88-R"]`, 새 모드 `sequence-rewind`(파라미터 검사 `check_sequence_rewind`, 운영자 경로 호출), 기존 모드와 파라미터는 그대로.
- 2차 평가 권고 반영: preflight(check)는 생성기가 뒤일 때만 일찍 돌아가고(그러면 not_default 가 거절), 앞서 있으면 남은 저장 파일이 있어도 운영자 홈, 범위 95%, 분당 쓰기 측정을 모두 한다(prepare 가 저장 값과 목표를 새로 씀). 되돌림 문장(가드와 root)은 `... WHERE <다음 키> <= <가장 최근 키>` 한 문장이라 운영자가 이미 앞으로 세운 생성기에는 setval 을 치지 않는다.
- `vmdb_executor_common.py`: `SEQUENCE_KEYS`, `SEQUENCE_PROBE_SECONDS`, `SEQUENCE_TAKEN_PCT`, `SEQUENCE_BODY` 를 끝에 더함(기존 본체는 그대로). 저장 값과 목표 파일은 재부팅에도 남기고(boot_files 아님), cleanup(root 되돌림)은 저장 값이 없어도 생성기가 가장 최근 키보다 뒤면 greatest(가장 최근 키, 현재 값)으로 앞으로 세운다(장애 중 재부팅으로 상태 디렉터리가 지워져도 DB 안의 되돌림을 남기지 않게, 1차 평가 권고).
- 시험 `tests/vm_sandbox.py`: 가짜 psql 이 시퀀스 질의에 답하게 함(greatest 의 세 값 가운데 큰 값으로 세움, 기존 답은 그대로). `test_ready_profile_executors.py` `SmsVmExecutorTests` 에 시험 넷(가드가 이미 앞선 생성기를 건드리지 않음과 남은 저장 파일이 preflight 측정을 건너뛰게 하지 않음, 재부팅으로 상태 파일과 가드가 지워진 뒤 cleanup, 저장 뒤 끼어든 행이 있을 때 운영자와 가드가 가장 최근 키를 씀, 저장 값이 가장 최근 키보다 클 때 가드가 저장 값을 지킴, 거절 세 가지, 운영자 경로 run 과 cleanup, root 되돌림, 가드 되돌림, 파라미터 거절, run 입력에 시나리오 id 없음).
- 러너 코드 변경 없음(기존 관측 쿼리 재사용).

## 13. 검사 기록

`files-and-checks.md` 의 검사 5개(전용 워크트리, 2026-12-08):

- `python3 -m unittest discover -s scripts/scenarios/tests -q`: 1066 통과(3차, 2차 평가 권고 1, 2 반영 뒤. 2차 1065, 1차 1064 는 첫 실행에서 정답지 코드 위치 하나가 'path:line (Symbol …)' 꼴이 아니어서 `vmdb_lock_executor.py:57-65` 로 고친 뒤)
- `bash scripts/scenarios/test-scenarios.sh`: 통과
- `python3 scripts/scenarios/generate-manifests.py --check`: 156 통과
- `python3 scripts/scenarios/compile-plan.py --scenario f88-r-petition-sms-history-sequence-rewound`: 통과(live_allowed)
- 러너 `uv run pytest tests -q`(옆 폴더 testbed-services 교차 검사 포함): 838 통과, 건너뜀 0
