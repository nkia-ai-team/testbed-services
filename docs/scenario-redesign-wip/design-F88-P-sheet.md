---
title: F88-P 설계 시트, 민원 포털에서 운영자가 낡은 덤프의 시퀀스 줄로 민원 표 키 생성기를 되돌려 민원 신청만 기본 키 위반으로 실패
status: Draft
owner: project
last_reviewed: 2026-12-12
tags:
  - scenario
  - design
  - operator-change
  - data-migration
  - civil-petition
summary: 민원 포털(civil-petition, SMS + NMS 테스트베드) DB 서버 db01 에서 운영자 sysop 이 민원 표 재적재를 마무리하며 작업 시작 때 떠 둔 덤프의 시퀀스 맞춤 줄(SELECT pg_catalog.setval('public.petition_petition_id_seq', <가장 최근 키 - 100000>, true))을 sudo -u postgres psql 로 실행해, 민원 표 키 생성기가 가장 최근 키보다 약 10만 뒤에 서고 민원 신청만 기본 키 petition_pkey 위반으로 몇 ms 안에 503 이 되며 담당자 처리, 읽기, 로그인은 정상인 시나리오(RevenueCat 2022-11-23 재구성, F88-R 의 T 판)의 설계 근거.
---

# F88-P 설계 시트

- id `F88-P`, slug `f88-p-petition-id-sequence-rewound`, 도메인 `civil-petition`(SMS + NMS 테스트베드)
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드, 녹화 대기 큐에 추가(**hold**, §9-5)
- 주입 수단: 기존 실행기 `vmdb.lock` 의 기존 모드 `sequence-rewind` 에 둘째 계약 하나(모드의 코드는 그대로, F88-R 이 첫 계약). 동반 부하 없음(상주 부하가 피해를 낸다)
- 반복 15 의 두 번째 설계(첫 설계 F99-R 은 폐기). 이번 실행 목표: VM 테스트베드 두 도메인 20개, 이번 반복 도메인 `civil-petition`
- 번호: 같은 원본, 같은 기전의 F88-R(S, 처리 이력 표)의 다른 테스트베드, 다른 표 판이다. R 성격 변형이나 F88 의 R 칸이 차 있어 P 로 둔다(F38-P 가 F38 의 R 칸이 차서 P 로 둔 선례). F57 의 R, P 칸도 차 있다

## 1. 요약과 비유

민원 포털은 웹(web01), WAS 두 대(was01, was02), DB(db01) VM 이 라우터 rt-core01 로 이어진 전통 3계층이고 SMS 와 NMS 로만 관제된다(트레이스, APM, DPM 없음). 민원 신청(`PetitionRepository.create`)은 한 트랜잭션에서 민원 행을 넣고 이어 첫 처리 이력 행을 넣는다. 민원 행의 키 petition_id 는 앱이 주지 않고 표의 identity 생성기(시퀀스 `public.petition_petition_id_seq`)가 준다. 담당자 처리(`process`)는 있는 민원을 고치고 다른 생성기의 처리 이력 행을 넣으며, 읽기 경로와 로그인은 민원 생성기를 쓰지 않는다.

운영자 sysop 이 민원 표 재적재 작업을 마무리하며, 작업을 시작할 때 떠 둔 덤프의 시퀀스 맞춤 줄을 db01 에서 친다:

```
sudo -u postgres psql -X -d petition -c "SELECT pg_catalog.setval('public.petition_petition_id_seq', <가장 최근 petition_id - 100000>, true)"
```

sudo 는 이 명령을 auth.log 와 syslog 의 COMMAND 줄에 `COMMAND=/usr/bin/psql -X -d petition -c 'SELECT pg_catalog.setval(\'public.petition_petition_id_seq\', <숫자>, true)'` 로 적는다(문장을 작은따옴표로 감싸고 안쪽 작은따옴표마다 앞에 백슬래시, 2026-12-26 첫 녹화 실측).

그 순간부터 민원 생성기는 가장 최근 키보다 약 10만 뒤에 서서, 새 민원마다 이미 있는 키를 내준다. PostgreSQL 이 `duplicate key value violates unique constraint "petition_pkey"`(23505)로 INSERT 를 거절하고 트랜잭션이 되돌려져 앱이 'database access failed' ERROR 와 503 을 몇 ms 안에 낸다. 담당자 처리와 읽기는 같은 연결로 그대로 성공한다. 약 10분 뒤 운영자가 생성기를 원래 값(적어도 가장 최근 키)으로 다시 세우면 다음 신청부터 성공한다.

비유: 민원실 접수 번호표 기계를 어제 아침 숫자로 되돌려 놓았다. 새로 오는 민원인마다 이미 접수 대장에 있는 번호를 받아, 창구는 "이미 있는 번호" 라며 접수를 받지 못한다. 이미 접수된 민원을 처리하는 담당자 창구와 조회 창구는 번호표 기계를 쓰지 않아 멀쩡하다.

## 2. 원본 사례

- **RevenueCat, 2022-11-23**, 공식 엔지니어링 블로그 사후 보고 "Postmortem for Aurora Postgres Migration November 23 2022"(https://www.revenuecat.com/blog/engineering/postmortem-aurora-postgres-migration/). 자료 문서 `ref-real-world-incidents.md` M21 에 이미 있다(F57-R 설계 때 더함). 이번에 자료 문서에 더한 것은 없다. 자료 문서가 옮긴 출처 사실:
  - Aurora Postgres 10.x 에서 14.x 로 올리려고 2:51 UTC 스냅숏에서 새 클러스터를 만들고 논리 복제로 따라잡은 뒤(8:51), 9:34 옛 클러스터를 읽기 전용으로 두고 트래픽을 넘김.
  - 연쇄 장애 가운데 하나로 기본 키 중복: "We did not realize that the state of sequences would not be copied to the databases." PostgreSQL 논리 복제는 표 값은 복사하지만 시퀀스 상태는 복사하지 않아 "For a handful of large tables, we ended up with primary key sequences running into" 기존 값.
  - 주 원인은 새 클러스터에 ANALYZE 가 돌지 않아 비효율적이던 질의 계획이었다(이 재구성은 그 고리를 쓰지 않는다).
- **같은 원본의 기존 시나리오**: F57-R(정식, 은행 Oracle 이체 표 identity, ORA-00001), F57-P(정식, 쇼핑몰 PostgreSQL inventory_movements 시퀀스, 23505), F88-R(후보, S 테스트베드 dbsvr01 처리 이력 표, 같은 실행기 모드의 첫 계약). F88-P 가 F88-R 과 다른 점: (가) 테스트베드가 SMS + NMS 라 운영자 sudo 줄이 auth.log 감시와 함께 syslog 로도 119 에 간다. (나) 되돌리는 것이 민원 표의 키 생성기라 민원 신청만 실패하고 담당자 처리는 된다(F88-R 은 처리 이력 생성기라 신청과 처리가 모두 실패). (다) 위반 제약이 petition_pkey 다.

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | DB 이전(스냅숏 + 논리 복제) 뒤 새 클러스터로 쓰기를 넘김 | 운영자가 민원 표 재적재를 마무리하며 작업 시작 때 떠 둔 덤프의 시퀀스 맞춤 줄을 실행 |
| 원인이 된 결함 | 시퀀스 상태가 복제되지 않아 큰 표의 기본 키 시퀀스가 스냅숏 시점 값에 머묾 | petition 의 identity 시퀀스가 덤프 시점 값(가장 최근 키보다 약 10만 뒤)에 섬 |
| 전파 경로 | 새 INSERT 가 이미 있는 키를 받아 기본 키 충돌 | 신청의 민원 INSERT 마다 23505, 트랜잭션 되돌림 |
| 사용자 증상 | 해당 표에 쓰는 요청 실패 | 민원 신청이 모두 503, 담당자 처리와 읽기는 정상 |
| 탐지된 경로 | 오류 증가(사후 보고) | 재구성에서는: PostgreSQL 로그 감시 ERROR, 두 WAS 앱 ERROR, 접근 로그 신청 경로 5xx, db01 운영자 sudo 줄 |
| 완화와 복구 | 시퀀스를 표의 최대 키 위로 맞춤 | 운영자가 생성기를 저장해 둔 값(적어도 가장 최근 키)으로 다시 세움 |

원본과 다른 점(재구성이 고른 것, F88-R 과 같다):

1. 원본은 DB 클러스터 이전이고 재구성은 한 DB 안 한 표의 재적재 마무리다. 둘 다 "표 데이터는 현재인데 시퀀스는 스냅숏(덤프) 시점 값" 이고, 그 뒤 새 쓰기가 기존 키와 부딪힌다는 고리가 같다. DB 서버가 한 대라 클러스터 이전을 재현하지 않는다(장부 Q 정의가 "이전, 복원, 복제 전환" 을 함께 센다).
2. 원본은 시퀀스를 "안 옮긴" 결과이고 재구성은 덤프의 시퀀스 줄을 "다시 적용한" 결과다. pg_dump 의 데이터 출력은 시퀀스마다 `SELECT pg_catalog.setval(...)` 줄을 담고, 그 줄을 나중에 적용하면 같은 결과(스냅숏 시점 값)가 된다. 행 옮기기는 하지 않는다. 왜 그 덤프를 썼는지는 데이터 밖(beyond_data)이다.
3. 원본에서 실패한 표의 수와 규모는 "a handful of large tables" 이고 재구성은 한 표다.

## 3. 숫자 근거 (2026-12-12 KST 04시, `scenario-stats.py`, 정식 + 후보)

- 서비스: civil-petition(민원, T 와 S 합) 23, commerce 40, core-banking 39, food-delivery 39(합 141). 민원이 가장 적다(넣은 뒤 24). 지휘 세션 요청이 민원 두 도메인 20개이고 이번 반복은 `civil-petition`. T 의 기존 정식, 후보는 F72-P, F72-H, F80-H, F84-R, F86-R, F39-P, F95-R(정식, F95-R 은 12-12 승격), F82-R, F83-R, F85-R, F89-R, F38-P, F55-P, F97-R(후보) 열넷이다.
- 묶음: Q(데이터 이전 뒤 부속 상태 어긋남) 3(2%) → 4(3%). 20% 상한(142 의 20% = 28.4) 아래. 가장 큰 묶음은 J 21(14%), G 20(14%). T 에는 Q 가 없다(Q 는 F57-R, F57-P, F88-R).
- 정답 위치: DB 테이블(민원) 3(F81-R, F90-R, F92-R, 모두 S) → 4(3%). T 에 DB 테이블(민원)이 정답인 후보는 없다(같은 db01 민원 표의 F86-R 은 장부에서 정답 위치가 내부 배치 작업이다). 결제 경로 합계 14(9%)와 무관.
- 단순 규칙 적중률(§3-1): 통과.
- 장부와 catalog 대조: 어긋난 id 없음(장부 맞출 것 없음).

이 후보를 고른 이유: T 에 데이터 이전 계열(Q)이 하나도 없고 장부 전체로도 Q 는 셋뿐이다. 또 같은 db01 에서 겉 증상이 비슷한 후보(F38-P 인스턴스 읽기 전용, F97-R 처리 이력 표 이름 옮김)는 신청과 담당자 처리가 함께 실패하는데, 이 후보는 신청만 실패하고 처리는 된다. 관제 AI 가 "db01 운영자 psql 줄 + 쓰기 실패 = 읽기 전용" 을 외워 찍지 못하고, 어느 쓰기가 실패하는지, 오류 문구, 운영자 줄의 내용을 읽어야만 맞힌다. 즉시 실패 꼴이라 새 평시의 바쁜 시각에도 필수 중단(entry_status 0) 위험이 없다(§9-2).

### 3-1. 단순 규칙 적중률

`scenario-stats.py . --candidate F88-P`: **통과**. 세트 구성 변경 원인 22/37(59.5%) → 23/38(60.5%), 하한 30% 위. 규칙 1, 2, 6 정밀 33.3% → 33.3%(미끼와 함께 30.0%), 적중률 8.1% → 7.9%. 규칙 5 적중률 43.2% → 44.7%. 판정이 차단이 아니므로 큐 note 에 조건을 적지 않는다.

### 3-2. 후보 목록과 버린 이유 (3단계 넓게 뽑기)

부품 지도와 인프라 층, `ref-real-world-incidents.md` 기전(M1 ~ M23)에서 "실제 기전 × 부품" 으로 먼저 적었다. T 의 부품은 rt-core01(연결 추적, 재시작, CPU, 경로), web01(Apache), was01/02(JVM, Tomcat, 세션 클러스터, 배치), db01(인스턴스 설정, 표, 링크)이다. 아직 계약이 없는 수단(router.resource, vmlink.qdisc, vmhost.firewall, vmdb.workload, vmload.north_south)도 함께 봤다. 이 테스트베드는 바쁜 시각에 웹 작업자 150 과 응답 읽기 상한 300초 때문에 "느려지는" 장애가 필수 중단에 걸리기 쉬워(지휘 세션 메모 9) 즉시 실패하는 꼴을 앞에 둔다. F97-R 시트 §3-2 가 이미 버린 후보(라우터 연결 추적, 라우터 재시작, db01 링크 손실, WAF 정규식, JVM 옵션, max_connections, statement_timeout, CHECK 제약, 라우터 보조 주소)는 같은 사유로 다시 버렸다.

| 순 | 후보 | 부품 | 묶음, 정답 위치 | 원본 사례 | 판정 |
|---|---|---|---|---|---|
| 1 | 운영자가 낡은 덤프의 시퀀스 줄로 민원 표 키 생성기를 되돌려 신청만 기본 키 위반 | db01 표 | Q(3), DB 테이블(민원)(3) | RevenueCat 2022-11-23 | **채택** |
| 2 | 운영자가 PostgreSQL max_connections 를 올리려 재시작했다가 huge_pages 로 기동 실패 | db01 인스턴스 | G, DB 인스턴스(7) | Gadget 2024-12-13(공식, max_connections 상향 재시작 뒤 메모리 단편화로 huge pages 를 못 잡아 기동 실패) | 버림(원칙 1, 2). 원본의 실패 원인은 장시간 운영의 메모리 단편화라 재현할 수 없고 huge pages 예약 누락으로 바꾸면 기전이 바뀐다. 증상(재시작 뒤 DB 기동 실패)과 위치가 F98-R 과 같다 |
| 3 | 라우터 conntrack 표 채우기(실행기 conntrack 모드) | rt-core01 | A/K, 노드(15) | 공식 사후 보고 없음 | 버림(원칙 1, 4). 실행기가 넣는 가짜 항목은 현실의 계기 흔적이 없고, F97-R 시트의 T4 시험처럼 연결 재사용으로 피해가 약하다 |
| 4 | 라우터 자동 갱신의 systemd-networkd 재시작이 관리 밖 경로를 지움(Netlify, Datadog 꼴) | rt-core01 | K, 노드 | Netlify 2021-03-25, Datadog 2023-03-08 | 버림(원칙 1, 9). 라우터 업무 경로는 모두 netplan 관리(연결된 경로)라 networkd 재시작이 지울 외부 경로가 없다 |
| 5 | vmdb.workload 로 db01 에서 무거운 읽기 세션 여럿 | db01 | A, 내부 배치 작업(4) | Slack 2025-11-01(공식, 한 줄 요약뿐) | 버림(원칙 1, 9). 원본 서술이 한 줄이라 대응표를 채울 수 없고, 느려지는 꼴이라 3초 넘는 요청이 생길 만큼이면 웹 작업자가 차 필수 중단 위험이 크다 |
| 6 | db01 업무 NIC 부분 손실(66 쪽 netem) | db01 링크 | K, 노드 | 공식 사후 보고 없음(웹 검색 2회), Magic Pages 는 F72-H 가 씀 | 버림(원칙 1, 9) |
| 7 | WAS 두 대 Tomcat 이 루프백에만 듣도록 설정 배포 | was01, was02 | G, 민원 포털 앱(2) | 공식 사후 보고 없음(웹 검색 1회) | 버림(원칙 1). 평가 15c 권고(민원 포털 앱 다음 후보는 다른 주입 경로에서)와도 겹친다 |
| 8 | 운영자가 앱 계정 권한(REVOKE)을 정리하며 표 하나의 권한을 뺌 | db01 표 | G/O, DB 계정 | 공식 사후 보고 없음(웹 검색 2회, Cloudflare 2025-11-18 은 권한 변경이 질의 결과를 바꾼 다른 고리) | 버림(원칙 1) |
| 9 | 운영자가 인스턴스 idle_session_timeout 을 단위 실수로 아주 짧게 넣어 풀 연결이 끊김 | db01 인스턴스 | G, DB 인스턴스 | 공식 사후 보고 없음 | 버림(원칙 1, 9). 피해가 풀의 검증 주기와 연결 순서에 따라 무작위다 |

이번 실행에서 막힌 후보(지휘 세션 전달): 없음. rejected 목록, 장부 §4-1, §5 에 같은 주입(같은 수단과 같은 파라미터)이 없다. F88-R 은 같은 원본, 같은 모드이지만 테스트베드, 표, 열, 실패하는 경로가 다르다(§2, §8, contrast_with). 폐기된 F91-R, F93-R, F99-R 과 원본, 기전이 다르다.

## 4. 인과 사슬 (코드와 인프라 위치)

1. 계약: `scripts/scenarios/profiles/vmdb_lock_executor.py:134-142`(CONTRACTS F88-P, mode sequence-rewind, 표 petition, 열 petition_id, rewind_rows 100000, min_writes_per_min 12). 계약 사전 끝(F97-R 뒤)에 덧붙여 다른 시나리오 code_anchor 의 줄 범위(43-133)는 그대로다.
2. 노드 본체(기존 코드 그대로): `scripts/scenarios/profiles/vmdb_executor_common.py:313`(SEQUENCE_KEYS 에 petition 의 petition_id 가 처음부터 있다), SEQUENCE_BODY(check: 시퀀스 있음, 지금 앞서 있음, 되돌릴 범위 키 95% 이상 차 있음, 15초 n_tup_ins 로 분당 쓰기; prepare: 현재 값 저장, 목표 = 가장 최근 키 - 100000; undo_body: greatest(저장 값, 가장 최근 키, 현재 값) 로 앞으로만; `:405-408` op_apply_script: 운영자가 치는 setval 한 줄; op_remove_script: 저장 값과 가장 최근 키 가운데 큰 값).
3. 키 생성기: `civil-petition/db/schema.sql:25-26`(petition_id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY). 접수번호는 따로 `petition_receipt_seq`(schema.sql:23)라 되돌리지 않는다.
4. 쓰기 경로: `PetitionRepository.java:29-46`(create, @Transactional, 민원 INSERT 에 petition_id 없음, 이어 처리 이력 INSERT). 담당자 처리 `:79-101`(process)은 있는 민원을 UPDATE 하고 처리 이력 행만 넣어 민원 생성기를 쓰지 않는다. 읽기(`findByReceipt`, `listMine`, `searchPublic`, `inbox`, `departmentStats`)와 로그인(`findUser`)도 쓰지 않는다.
5. 앱 응답: `ApiExceptionHandler.java:23-26`(DataAccessException → ERROR 'database access failed: <가장 깊은 원인>' 와 503 'database unavailable'). DuplicateKeyException 도 DataAccessException 이다. 균형기는 앱이 응답한 503 을 다른 WAS 로 넘기지 않고 구성원을 오류 상태로 두지도 않는다(지휘 세션 메모 9).
6. 흔적 통로: `civil-petition/deploy/monitoring/log-monitors.json:73-80`(PostgreSQL 로그 감시 errorPattern '.*ERROR.*'), `:23-26`(auth.log sudo COMMAND WARN), T 는 rsyslog 전달로 syslog_local 에도 간다. 서버 로그 설정 `templates/db/logging.conf:39-43`(log_statement 'ddl': setval 은 SELECT 라 문장 줄이 없다), lc_messages C(영어 문구). PostgreSQL 은 위반 줄 뒤에 DETAIL, STATEMENT 줄을 쓰지만 'ERROR' 낱말이 없어 감시 패턴 밖이다.
7. 잠금: setval 은 시퀀스 한 행을 바꾸는 짧은 SELECT 라 표 잠금이 없고 다른 세션의 nextval 을 막지 않는다. lock_timeout 위험이 없다.

## 5. 원인 규정 (원칙 5, 6)

- 근본(target_id): db01 SMS 서버 대상 `73343434-0302-468f-b738-643aec7ab84b`. 결함을 가진 곳은 db01 PostgreSQL 의 민원 표 키 생성기 상태이고(정답 위치 DB 테이블(민원)), 이 도메인은 관제 대상이 서버 단위라 F38-P, F89-R, F97-R 과 같은 층위로 서버 대상과 입도 node 로 둔다. 원인 줄이 남는 PostgreSQL 로그 감시 대상(`17a5d386-…`)과 auth.log 감시 대상(`0f14cf70-…`)도 accept 에 둔다.
- 계기(trigger_target_id): 근본과 같은 곳(db01 의 운영 작업)이라 비운다.
- 부분 점수(partial): 증상을 낸 was01, was02, web01(서버 대상 번호 포함).
- 원칙 6: INSERT 를 거절한 PostgreSQL 은 제약을 지켰을 뿐이고 오류를 낸 WAS 와 웹은 피해자다. 앱 코드, 설정, 부하는 평시 그대로다. 고쳐야 재발이 막히는 곳은 표 데이터와 어긋난 생성기 상태를 만든 운영자의 시퀀스 되돌림이다. 원본 사후 보고가 지목한 층위("the state of sequences would not be copied")와 같다.
- 원칙 5: 정답은 관제 데이터로 나온다(ERROR 문구가 '민원 표 기본 키 중복' 을 말하고, 같은 때 운영자 sudo 줄이 그 표의 시퀀스에 setval 을 담는다). 가장 최근 키 자체와 왜 그 덤프를 썼는지는 데이터 밖이라 beyond_data 에 둔다(생성기가 대략 몇 키 뒤에 섰는지는 주입과 cleanup 의 두 sudo 줄이 담은 setval 값으로 읽힌다, 2026-12-26 첫 녹화).

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 설계 예상 |
|---|---|---|
| 감지 | 접근 로그 5xx 급증(신청 경로), 두 WAS 앱 ERROR 급증, PostgreSQL 로그 감시 ERROR 급증(평시 0 근처) | 이벤트, 클러스터, 인시던트는 기대로만 적는다(합격 조건 아님) |
| 피해 판정(러너) | 상주 부하의 민원 신청 비정상 비율(loadgen.write_step_status_rate) | 평시 약 0, 장애 중 약 1.0 |
| RCA | db01 auth.log 감시와 syslog 의 운영자 sudo psql setval 줄, PostgreSQL 로그 감시의 petition_pkey 기본 키 중복 ERROR, 그대로인 연결, postgres 프로세스, db01 자원, 담당자 처리 성공 | §7 |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

평시 값은 119 실조회(2026-12-12 KST 04:10 ~ 04:20, `q119-ch.sh`, 모든 질의에 timestamp_date 나 시각 범위). 질의와 결과: `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/f88p/`(q-logs.tsv, q-pglog.tsv, q-auth.tsv, q-syslog.tsv, q-syslog-psql.tsv, q-conn.tsv). 12-10, 12-11 은 다른 시나리오 녹화(F80-H 재녹화, F72-P, F39-P, F55-P 시험)가 섞인 날이라 5xx, ERROR 줄 수는 평시 값이 아니라 "감시 경로가 줄을 보낸다" 의 증거로만 쓴다.

| 단계 | 보는 곳(표, 칸, 대상 번호) | 평시와 전달 실측 | 장애 때(설계 예상) |
|---|---|---|---|
| 1. 사용자 피해 | `lucida_logs_local`, target_id web01 접근 로그 감시 `d510390b-…`(ERROR = 5xx 줄), was01, was02 Tomcat 접근 로그 `69ebf84f-…`, `63de5bcc-…` | 녹화가 없던 12-09 와 12-12 0 ~ 4시 web01 5xx 0 ~ 1줄. 같은 감시가 12-10 5만 4천여, 12-11 8만 9천여 줄을 보냈다(다른 시나리오 녹화), Tomcat 접근 로그 감시도 12-10, 12-11 각 2만 7천 ~ 3만 줄 | POST /petition/api/petitions 의 5xx 가 신청을 따라 이어진다(설계 예상 초당 저점 약 0.4 ~ 피크 약 2.4, §9-1). 담당자 처리 POST 와 GET 경로에는 이어지지 않는다 |
| 2. 어느 층이 실패하나 | was01, was02 앱 로그 감시 `5aad9fbb-…`, `e466fa3e-…`(ERROR) | 녹화가 없던 12-09 ERROR 0줄, WARN 은 was02 의 밤 배치 느린 요청 하루 2줄 안팎. 두 감시 모두 12-10, 12-11 에 ERROR 1만 5천 ~ 3만 9천 줄을 보냈다(전달 확인) | 'database access failed: org.postgresql.util.PSQLException: ERROR: duplicate key value violates unique constraint "petition_pkey"' 가 두 서버에서(예외 줄도 'Exception' 으로 함께 걸림) |
| 3. DB 가 왜 거절하나 | db01 PostgreSQL 로그 감시 `17a5d386-…`(ERROR) | 12-09, 12-12 0줄. 12-08 ERROR 2(운영자 조회 오타), 12-10 FATAL 16(DB 멈춤 녹화의 'terminating connection due to administrator command', 'the database system is shutting down'), 12-11 FATAL 1('connection to client lost'): 이 감시의 119 전달이 12-10, 12-11 에도 확인된다 | 'petition_app@petition ERROR:  duplicate key value violates unique constraint "petition_pkey"' 가 신청을 따라(DETAIL 'Key (petition_id)=(N) already exists.' 와 STATEMENT 줄은 패턴 밖) |
| 4. DB 가 죽거나 끊었나 | 같은 감시의 FATAL, `syslog_local` hostname db01(systemd 줄), `process_snapshot`, `host_connections` target db01 local_port 5432 | 녹화 없는 시각 FATAL 0. WAS 주소마다 ESTABLISHED 표본당 5 ~ 7.7(12-11 08시 ~ 12-12 04시 KST 시간별 평균, 최대 12) | 그대로(FATAL 없음, 연결 그대로, 풀 상한 40 쪽으로 늘지 않음). F89-R(연결 끊김, FATAL), F80-H(프로세스 사라짐)와 가르는 핵심 |
| 5. 누가 무엇을 바꿨나 | db01 auth.log 감시 `0f14cf70-…`(WARN, sudo COMMAND), `syslog_local` hostname db01 app_name sudo | auth.log 감시 하루 187 ~ 263줄(12-08 ~ 12-11 KST), 그 가운데 psql 이 보이는 줄 0 ~ 26. syslog db01 sudo COMMAND 줄 하루 10 ~ 58, psql 줄 0 ~ 25, setval 을 담은 줄 0(12-08 ~ 12-11). 운영자 평시 꼴은 systemctl status, PostgreSQL 로그 tail, 행 수 세기 조회("COMMAND=/usr/bin/psql -d petition -XAtc 'SET log_min_duration_statement=-1; SELECT count(*) ...'", 12-09). 날마다 흔들려 정답지는 녹화 앞 구간 대비로 쓴다 | "sysop : TTY=pts/N ; PWD=/home/sysop ; USER=postgres ; COMMAND=/usr/bin/psql -X -d petition -c 'SELECT pg_catalog.setval(\'public.petition_petition_id_seq\', <숫자>, true)'"(빈칸 든 인자를 작은따옴표로 감싸고 안쪽 작은따옴표마다 앞에 백슬래시를 붙이는 꼴, 2026-12-26 첫 녹화 실측), 앞에 운영자 ssh 로그인 |
| 6. 무엇이 되고 무엇이 안 되나 | 1 과 같은 접근 로그 감시의 경로별 5xx | 0 근처 | 신청만 5xx, 담당자 처리 POST 와 읽기는 이어지지 않음. 이것이 같은 db01 의 F38-P, F97-R(신청과 처리 모두 실패)과 가르는 근거다 |

평시 잡음과 겹치는 말을 피한다: db01 에는 평시에도 운영자 로그인과 sudo psql 줄이 있다(점검 조회). 그래서 정답지는 "운영자 줄이 없다" 가 아니라 "setval 을 담은 줄" 로, "ERROR 가 없다" 가 아니라 "pre_window 에 없던 꼴" 로 쓴다. web01 5xx 도 평시에 한 줄씩 날 수 있어(WAS 재시작 순간 502) "신청 경로에 몰린다", "다른 경로에 이어지지 않는다" 로 쓴다. 러너 미끼(T 의 웹 설정 재적용이나 WAS WAR 재배포, 다른 도메인 재배포)가 녹화 중 다른 서버에 운영자 줄과 재시작 줄을 남길 수 있어, 정답지의 WAS 배제 문장은 "두 WAS 가 모두 신청만 실패하고 오류가 DB 쪽 기본 키 위반, DB 쪽 되돌림 줄 뒤 회복" 으로 쓴다. 라우터의 평시 짧은 거짓 DOWN 이 있어 망 배제는 "ens21 이 내려간 채로 있지 않음" 과 "같은 경로의 처리와 읽기 성공" 으로 쓴다. cleanup 은 운영자 세션이 되면 운영자 sudo setval 줄을 하나 더 남기고(세션이 실패했거나 가드가 되돌렸으면 sudo 줄이 없다, 정답지 must_support 7 이 조건으로 씀) ERROR, FATAL 은 남기지 않는다(root 가 되돌리는 길은 setpriv 라 sudo 줄도 남기지 않는다).

## 8. 감별

### 8-1. 같은 증상의 다른 원인과 가르기

| 다른 원인 | 같은 점 | 가르는 관측 |
|---|---|---|
| F38-P 인스턴스 읽기 전용(같은 db01) | 쓰기만 즉시 503, 읽기 정상, 같은 운영자 sudo psql 줄, FATAL 없음, 연결 그대로 | F38-P 는 담당자 처리도 실패하고 문구가 'read-only transaction', 운영자 줄이 ALTER SYSTEM 이다. F88-P 는 처리가 되고 문구가 petition_pkey 중복, 운영자 줄이 setval 이다 |
| F97-R 처리 이력 표 이름 옮김(같은 db01) | 쓰기만 즉시 503, 같은 운영자 psql 경로 | F97-R 은 신청과 처리 모두 없는 relation 으로 실패하고 운영자 줄이 ALTER TABLE ... RENAME 이다 |
| F88-R 처리 이력 키 생성기 되돌림(S, 같은 모드) | 기본 키 중복, 운영자 setval 줄 | F88-R 은 petition_history_pkey 와 처리 이력 시퀀스이고 신청과 처리가 모두 실패한다(테스트베드도 S) |
| F86-R 감사 내보내기 행 공유 잠금(같은 db01) | 쓰기 계열 실패 | F86-R 은 쓰기가 잠금 뒤에 줄을 서 풀이 차고 문구가 연결 얻기 실패다. F88-P 는 기다림 없이 신청만 즉시 ERROR 다 |
| F89-R 앱 계정 로그인 불가(같은 db01) | 같은 운영자 sudo psql 줄, DB 쪽 거절 | F89-R 은 FATAL 과 연결 끊김으로 모든 요청이 실패한다 |
| F80-H, F85-R DB 멈춤, 디스크 가득(같은 db01) | DB 쪽 원인으로 쓰기 실패 | systemd 줄, 'shutting down' FATAL, 'No space left on device' 가 없고 /pgdata, postgres 프로세스가 그대로이며 처리와 읽기가 정상이다 |
| F72-P, F72-H 라우터 접근 규칙, 링크 끊김 | WAS → DB 실패 | 같은 경로의 처리와 읽기가 성공하고, ens21 linkDown trap 과 라우터 설정 명령 줄이 없다 |
| 앱이 중복 키를 넣는 결함(가설) | 기본 키 중복 | 민원 INSERT 는 키를 주지 않는다(PetitionRepository.java:32-36). 위반 제약이 생성기가 주는 열의 petition_pkey 이고 그 직전 운영자 줄이 그 생성기를 바꿨다 |

### 8-2. 정답지 감별(must_support, must_rule_out, contrast_with)

정답지 `must_support` 7개(운영자 setval 줄, 기본 키 중복 ERROR, 두 WAS 앱 ERROR, 신청 경로에 몰린 5xx 와 처리, 읽기 경로 무사, FATAL 없음과 연결 그대로, PostgreSQL 과 db01 그대로, cleanup 뒤 그침), `must_rule_out` 9개(읽기 전용과 표 사라짐, 처리 이력 생성기, 앱 중복 키, 잠금, 계정과 접속 허용, 멈춤과 디스크, 망과 라우터, WAS 변경, 부하 급증), `contrast_with` 5개(F88-R, F57-P, F38-P, F97-R, F86-R).

근거 칸은 처음부터 스킬 `references/files-and-checks.md` 의 "정답지 근거 항목 쓰기"(2026-12-09 사용자 결정)대로 방향과 문턱으로 썼다: 상태코드는 5xx 로, 줄 수는 '신청 시도를 따라 이어진다(줄 수는 신청 속도를 따른다)' 로, 순서는 인과에 필요한 것만(운영자 setval 줄 뒤 ERROR, cleanup 줄 뒤 그침, 같은 원인에서 갈라지는 결과의 앞뒤는 정하지 않음), 주입이 덜어 내는 자원은 없으나 '포화되지 않는다, 바닥나지 않는다, 가득 참 근처로 가지 않는다(평시처럼 조금 늘 수 있다)' 로, ICMP 는 '내려간 채로 있지 않다(평시처럼 한 표본씩 0 이 날 수 있다)' 로, 느린 요청 WARN 은 '신청 경로에 몰리지 않는다' 로 썼다. 부하기 원천(초당 실패 건수, 실패 비율)은 119 에 없어 근거에 쓰지 않았다. db01, WAS CPU 절대값도 근거에 쓰지 않았다. 감시의 전달은 "12-10, 12-11 에 줄을 보냈다" 는 실측을 근거로 두고, PostgreSQL 로그 감시의 ERROR 줄 전달은 첫 실행에서 다시 확인하며 전달이 없을 때의 대체 길(WAS 앱 로그의 같은 문구, 운영자 줄)을 같은 항목에 적었다. 서로 다른 서버 감시 사이의 순서와 간격, 119 받은 시각의 앞뒤는 쓰지 않았다(지휘 세션 메모 1, 12).

### 8-3. 미끼와 "운영자 변경 줄 = 정답" 지름길

이 후보는 운영자 변경이 원인이고 그 줄이 정답 서버에 있다. 그러나 같은 db01 에서 운영자 sudo psql 줄로 시작하는 후보가 이미 셋(F89-R 계정, F38-P 인스턴스 설정, F97-R 처리 이력 표)이고 S 의 dbsvr01 에도 넷(F88-R, F90-R, F92-R, F96-R)이며 정답 위치가 각각 다르다. "db01 에 운영자 줄이 있다" 만으로는 인스턴스, 계정, 표를 가를 수 없고, 줄의 내용(어느 시퀀스의 setval)과 ERROR 문구, 어느 쓰기가 실패하는지를 함께 읽어야 정답 위치가 선다. 단순 규칙 판정은 통과다(§3-1).

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유와 크기 (HTTP 요청 단위)

- 민원 INSERT 는 신청 경로에만 있고 앱은 키를 주지 않는다. 생성기가 가장 최근 키보다 뒤에 서면 신청마다 다음 키를 받아 이미 있는 행과 부딪힌다. 실패는 질의 한 번 왕복(수 ms)이라 연결과 Tomcat 스레드를 붙잡지 않고, 풀 고갈로 번지지 않는다.
- preflight 가 되돌릴 범위(가장 최근 키 아래 10만 키)의 95% 이상이 차 있음을 확인한다. 민원 표에서 행이 빠지는 길은 보관 배치(가장 오래된 민원부터, 약 16일 넘은 것)와 평시에 드문 실패한 신청의 되돌림뿐이라 최근 10만 키는 거의 모두 차 있다. 그래서 신청의 95% 이상이 실패한다. 빈 키를 받아 성공한 신청은 cleanup 뒤에도 남는다(관제 데이터에 보이지 않음, beyond_data).
- 실패한 호출도 생성기를 한 칸씩 올린다. 피크 baseline 30 rps 의 신청 약 2.4/s 로 10분이면 약 1,440 키, max_injection_duration 20분이어도 약 2,880 키(되돌린 범위의 3%)라 장애 중에 가장 최근 키를 넘지 않는다. 같은 실패가 접수번호 시퀀스(petition_receipt_seq, 따로 둠)도 한 칸씩 써서 회복 뒤 접수번호에 몇천 개의 빈 번호가 남는다. 다음 k6 반복부터 접수번호 조회가 그 빈 번호에 떨어지면 404(정상 결과로 센다, 비정상 비율에는 들어감)지만 최근 거리 평균 20만(`loadgen/script.js:79-82`) 가운데 1% 안팎이라 회복 조건 문턱(0.1)과 멀다. F88-R 도 같은 꼴이다.
- 부하 몫: 상주 부하 baseline 은 여정(iteration) 단위 도착률 R 이고 신청 여정 8% 가 신청 POST 하나를 낸다. 담당자 처리 여정(11%)만 함 조회 GET 뒤 처리 POST 1개를 더 낸다(q, 함이 비지 않을 때). baseline 요청 가운데 실패 몫 = 0.08 / (1 + 0.11q), q = 1 이면 7.2%. 2026-12-09 부터 더한 browse(저점 10 ~ 피크 60 rps, 모두 GET)까지 세면 전체 HTTP 요청의 0.08R / ((1 + 0.11q)R + B), q = 1 이면 피크(R 30, B 60), 저점(R 5, B 10) 모두 약 2.6%. 몫은 작지만 포털의 핵심 기능인 민원 신청이 전부 막히는 꼴이다(원본도 '해당 표에 쓰는 요청' 실패).
- 신청은 로그인한 시민만 보낸다. 생성기 되돌림은 로그인(app_user SELECT)을 막지 않고 503 은 가상 사용자의 로그인 상태를 바꾸지 않아(401 만 바꿈, `script.js:181`) 신청이 장애 내내 실린다.
- 담당자 처리는 장애 중에도 된다. 신청이 막혀 열린 민원이 늘지 않으므로 피크 10분에 처리가 약 2,000번(초당 약 3.3) 나가 열린 민원(12-09 저녁 T 약 3,900, 모의 정상 상태 약 2,400 ~ 2,700)이 줄어든다. 함이 비는 부서는 처리 여정이 함 GET 하나로 끝날 뿐 오류가 없다.
- db01 쪽 부담: 실패한 신청마다 ERROR 한 줄(초당 많아야 몇 줄), WAS 앱 로그는 실패마다 ERROR 와 예외 줄 몇 줄로 감시 하나의 분당 전달 상한(약 1,450줄)과 멀다. 주입 자체의 부담은 setval 한 번이다.

### 9-2. 러너 필수 중단 조건(entry_status 0)과 웹 작업자 계산

entry_status 는 부하기의 마지막 신청 상태이고(`scripts/scenarios/profiles/loadgen_monitor.py:122-125`, 신청 단계 http_reqs 의 status, 숫자가 아니면 0) 0 은 10초 안에 응답이 없을 때다. 이 장애는 기다림 없이 몇 ms 안에 503 으로 답하므로 0 이 나지 않는다. 웹 작업자(mpm_event MaxRequestWorkers 150)와 WAS 응답 읽기 상한(Timeout 300초)도 닿지 않는다: 실패 요청이 작업자를 쥐는 시간이 ms 단위라 피크 합계 90 rps 에서도 동시 작업자는 평시(약 90 × 0.1초 ≈ 9) 근처다. WAS 구성원은 503 응답으로 Err 가 되지 않으므로(지휘 세션 메모 9) 균형기가 구성원을 빼지 않는다. 응답이 WAS 가 낸 503 이라 web01 오류 로그 감시(66b554a1)에 요청마다 줄이 생기지 않아 운영 하네스의 '오류 로그 꼬리' 강제 단계(지휘 세션 메모 12)에 걸리지 않는다. 운영자의 setval 은 짧은 SELECT 하나라 잠금이나 재시작이 없다. 즉시 실패 꼴이라 부하 크기와 시각에 무관하다.

### 9-3. 판정과 강도

- 강도: 계약 하나(`host 192.168.127.41, node db01, mode sequence-rewind, table petition, column petition_id, rewind_rows 100000, min_writes_per_min 12`), 10분 유지(min_hold 10m, settle 60s, timeout 15m, max_injection_duration 20m). 강도 찾기 사다리 없음. rewind_rows 100000 은 하루 신청 약 12만 2천(vm-testbeds.md 피해 계산 절)의 약 20시간치로 F88-R 과 같은 값이다.
- preflight 의 민원 표 쓰기 문턱 분당 12 는 부하기가 신청을 실제로 보내는지만 본다(피해는 비율이라 양이 아니라 있는지가 중요). 모의(`/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/f88p/sim_preflight.py`, 결과 `sim_preflight.out`, 신청 도착 포아송, 15초 탐침 × 4 ≥ 12): 시작 시각 창 안 가장 한가한 KST 5시(R 6, 15초 기대 신청 7.2)에 한 번 통과 0.975, preflight 와 arm 두 번 모두 통과 0.950, 6시 0.980, 7시 0.997, 8시부터 1.000. k6 는 시간 값을 반복 시작(약 xx:37)에 읽어 05:00 ~ 05:37 은 4시 값(R 5)이라 두 번 통과 0.880 이다. 통계 수집기가 백엔드마다 1 ~ 10초 늦게 반영하므로 실제 통과율은 모의보다 조금 낮을 수 있다. 통과하지 못하면 주입 전에 거절되어 아무것도 바뀌지 않는다.
- 2026-12-21 정정(위상 실측): ld-01(a99fc84) OOM 고침 뒤 부하기 저널 'starting 1h k6 run' 실측: T(civil-petition) 12-21 15:41:18, 16:41:18, 17:41:19 KST, S(civil-petition-sms) 15:41:16, 16:41:16, 17:41:17 KST. 반복마다 0~1초씩 늦어진다. 고정값으로 둔다(tb-master). F88-P 는 T 라 4시 값은 약 05:00 ~ 05:41 에 돈다(위 05:37 대신).
- 성공: submit_nonok_rate(loadgen.write_step_status_rate, 단계 submit) ≥ 0.5 를 3틱(15초 간격). F38-P 와 같은 신청 여정 모의(`/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/f38p/sim.py`, 결과 `sim-result.txt`, 2만 창): 30초 창 신청 수가 저점 5 rps 평균 12.0 최소 1(0건 창 없음), 10 rps 평균 24 최소 8, 27 rps 평균 64.8 최소 38. 장애 중 창 값 최소 1.00(F88-P 는 95% 이상 실패라 같은 판정). 평시 신청 비정상은 약 0.
- 미끼: T 의 WAS WAR 재배포(흔적 표 'WAR 교체' check 실패 최대 12.3%, S 18.5%)를 60초 동안 신청 20% 실패로 넉넉히 넣은 모의에서 0.5 이상 3틱 연속이 저점 5 rps 5천 번 중 3번, 10 rps 와 27 rps 0번(F38-P 모의).
- 회복: submit_nonok_rate < 0.1, lookup_nonok_rate < 0.1, entry_status 200, target_health 200 을 2틱, timeout 10m(F97-R 과 같음).
- 배제: achieved_rps < 2.0(부하가 실제로 끊겼을 때만), 중단: entry_status = 0(2틱).
- 녹화 시각: 장애 구간(주입 ~ cleanup 약 15분)이 KST 01:00 ~ 05:00 에 걸치지 않게 한다. controller 시작 시각 창 start_not_before_kst 05:00, start_not_after_kst 23:39 가 실행기에서 강제한다(F97-R, F98-R 과 같은 창. 23:39 + max_injection_duration 20분 + 원격 탐침 여유 1분 = 24:00, 등록부 검사 `tests/test_timing_contracts.py` 의 기대값 표에 F88-P 를 더함). 까닭: 02:20 ~ 05:00 야간 보관 배치가 민원 표의 오래된 행을 옮기고(되돌린 범위와 겹치지는 않지만 원인 흔적이 섞임), 03:30 백업, 밤에는 신청이 적고 vm-testbeds.md 가 02 ~ 05시 녹화를 피하라고 한다. k6 반복 시작(약 xx:37)의 setup 은 공개 검색을 읽으므로 이 장애에 걸리지 않아 그 시각을 피할 필요가 없다(지휘 세션 메모 12 의 lookups-recovered 위험 없음). 새벽 창(F81-R, F86-R, F92-R 이 쓰는 05 ~ 07시)을 쓰지 않아도 된다.

### 9-4. 첫 실행 확인 항목 (아직 실측 없음)

1. db01 auth.log 감시와 syslog 의 운영자 sudo setval 줄 꼴(시퀀스 이름과 숫자가 보이는지, 안쪽 작은따옴표를 sudo 가 어떻게 적는지)과 cleanup 의 setval 줄.
2. PostgreSQL 로그 감시(17a5d386)의 'duplicate key value violates unique constraint "petition_pkey"' ERROR 전달과 줄 수(이 감시는 12-10, 12-11 FATAL 줄을 보냈고 ERROR 줄은 12-08 이 마지막이라 ERROR 전달을 다시 확인, DETAIL, STATEMENT 줄은 패턴 밖). 전달이 확인되지 않으면 정답지 accept 의 17a5d386 과 must_support 2번을 사람이 다시 본다. 그때도 원인 흔적은 auth.log 감시와 syslog 의 sudo 줄, 앱 로그와 접근 로그의 실패 꼴로 선다.
3. 두 WAS 앱 로그 감시(5aad9fbb, e466fa3e)의 ERROR 문구와 여러 줄 예외의 감시 줄 수, 분당 전달 상한으로 밀리는지.
4. 접근 로그 5xx 가 신청 경로에 몰리고 담당자 처리 POST 와 읽기 경로 5xx 가 평시 수준인지, 신청 비정상 비율이 1.0 근처인지.
5. 연결 표본(WAS → 5432)과 postgres 프로세스가 그대로인지, PostgreSQL 로그 감시에 FATAL 이 없는지.
6. cleanup 뒤 생성기가 가장 최근 키 앞에 서고 다음 신청부터 200 인지.

첫 녹화 결과(2026-12-26, F88-P-run-28051f9b, 검증 `~/dev/testbed-ops/verifications/2026-12-26-1012-F88-P-run-28051f9b.md`, 정식 승격 때 기록): 여섯 항목과 운영자 세션 바로 끝남이 모두 설계대로 닫혔다. 1번 운영자 sudo 줄은 `COMMAND=/usr/bin/psql -X -d petition -c 'SELECT pg_catalog.setval(\'public.petition_petition_id_seq\', <숫자>, true)'`(USER=postgres, TTY 있음, 주입과 cleanup 두 줄 같은 꼴, 숫자 차 100,001)로 와서 §1, §7 과 정답지 must_support 1, 7, distinguishing_evidence, root_cause.mechanism(영문과 _ko)을 그 꼴로 맞췄다. 2번 PG 로그 감시 ERROR 전달 확인(505줄, DETAIL, STATEMENT 줄 없음)이라 accept 의 17a5d386 과 must_support 2 는 그대로다. 3번 실패 1건에 감시 줄 3줄, 분당 최대 114줄로 밀림 없음. 4번 5xx 는 신청 경로뿐(다른 경로 0), 5번 신청 비정상 비율 장애 중 1.0, 6번 cleanup 값이 주입 값 + 100,001 이고 cleanup 뒤 본문 시각 오류 줄 0. 운영자 세션은 sudo 줄 뒤 0.05 ~ 0.06초에 닫혔다(pager 수정 7af1c69). 두 sudo 줄의 숫자로 되돌린 키 수가 대략 읽혀 beyond_data 를 다듬었다. 강도 단 적용 기록 t1 은 preflight 15초 표본 때문에 setval 줄보다 약 17초 이르다.

### 9-5. 녹화 대기 큐를 hold 로 넣은 까닭

F88-R 의 첫 실행(F88-R-run-f2dde7cc, 12-11)에서 운영자 세션(ssh -tt -n, 원격 pty 크기 0 0)의 `sudo -u postgres psql -c "SELECT pg_catalog.setval(...)"` 이 결과 표를 pager(less)로 넘겨 끝나지 않았다(setval 은 들어가고 duplicate key 도 났지만 psql 이 300초 세션 상한까지 머물러 DIRTY). F88-P 는 같은 실행기 줄(`vmdb_executor_common.py:405-408`)을 쓰므로 같은 결함에 걸린다. 공용 운영자 경로의 pager 끄기 수정은 다른 작업자(fix-05)가 진행 중이라 이 시나리오에서 고치지 않는다(공용 코드, 다른 시나리오의 줄). 그래서 큐 항목을 hold 로 넣고 hold_reason 에 "수정이 main 에 들어오고 F88-R 이 waiting 으로 돌아갈 때 함께 waiting 으로" 를 적었다. 수정이 들어와도 code_anchor `vmdb_executor_common.py:405-408` 의 줄은 밀리지 않음(평가자가 fix05b 와 3way 병합으로 확인함).

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(RevenueCat 2022-11-23, 링크)와 요소별 대응표가 있고 기전이 같다(표 데이터는 현재인데 시퀀스 상태가 이전, 복원 시점 값이라 새 쓰기가 기존 키와 부딪힘, 시퀀스를 최대 키 위로 맞추면 회복). 다른 점 셋을 §2 에 적었다 (원칙 1)
- [x] 분류 장부를 갱신했다(§4-1 행, §6 기록). 묶음 Q 3 → 4(3%), 정답 위치 DB 테이블(민원) 3 → 4(3%), 결제 경로 14(9%) 무관, 서비스 민원 23(가장 적음). 어느 축도 20% 에 닿지 않고 단순 규칙 적중률 판정 통과 (원칙 2)
- [x] 근본 원인 위치: db01 PostgreSQL 의 petition.petition_id 생성기(`civil-petition/db/schema.sql:25-26`), 주입 `vmdb_lock_executor.py:134-142`, `vmdb_executor_common.py:405-408` (G1)
- [x] 근본 원인의 흔적: `lucida_logs_local` 의 db01 PostgreSQL 로그 감시(ERROR)와 auth.log 감시(WARN), `syslog_local` hostname db01. 같은 감시 경로가 12-10, 12-11 에 db01 FATAL 줄을, 12-08 ~ 12-11 운영자 sudo psql 줄을 119 에 보낸 것을 조회했다(§7) (원칙 3)
- [x] 핵심 증거가 표본 데이터에 있지 않다(로그 감시는 패턴에 맞는 줄 전수, 트레이스, APM 없음) (원칙 3)
- [x] 계기의 흔적: 운영자 ssh 로그인과 sudo psql setval 줄. 인공 지연 없음 (원칙 4)
- [x] 정답이 관제 데이터로 낼 수 있는 결론이다(ERROR 문구가 민원 표 기본 키 중복을 말하고 sudo 줄이 그 표 생성기의 setval 을 담음). 되돌린 키 수와 덤프의 내력은 beyond_data (원칙 5)
- [x] 정답지 세 칸: target_id db01 서버 대상, trigger_target_id 비움, partial 은 was01, was02, web01 (원칙 6)
- [x] 감지, 피해 판정, RCA 증거를 §6 에 나눠 적었다 (원칙 7)
- [x] 주입 도구가 데이터에 시나리오 id 를 남기지 않는다: 운영자가 치는 문장은 실제 시퀀스 이름과 숫자뿐, 가드 작업 이름은 seq-petition, 실행기 시험이 stdin 에 'F88', 'f88' 이 없음을 확인 (원칙 8)
- [x] 피해 계산(§9-1, HTTP 요청 단위)과 중단 조건 회피(§9-2, 웹 작업자 150 과 읽기 상한 300초 포함), preflight 통과율과 판정 모의(§9-3) (원칙 9)

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

- DB 인스턴스와 표 단위의 관제 대상이 없다(DPM 없음). 시퀀스 변경이 구성 변경 이벤트로 서지 않고 운영자 sudo 줄로만 닿는다.
- PostgreSQL 의 DETAIL 줄('Key (petition_id)=(N) already exists.')은 어느 키가 부딪혔는지를 말하지만 'ERROR' 낱말이 없어 감시 패턴에 걸리지 않는다.

## 12. 이번에 바꾼 공용 부분

- `vmdb_lock_executor.py`: 계약 F88-P 를 CONTRACTS 끝(F97-R 뒤, 134-142 줄)에 덧붙임. 모드, 키 목록, 검사 함수, 모듈 설명문은 바꾸지 않았다. 기존 code_anchor 범위(43-133 의 계약들)는 그대로다.
- `vmdb_executor_common.py`: 바꾸지 않았다(SEQUENCE_KEYS 에 petition 이 처음부터 있다).
- `tests/vm_sandbox.py`: 가짜 psql 이 pg_get_serial_sequence('petition', 'petition_id') 에 public.petition_petition_id_seq 를, 민원 표의 가장 최근 키와 되돌릴 범위 키 수 질의에 seq-newest 와 FAKE_SEQ_TAKEN 을 답하게 두 줄을 덧붙였다. 처리 이력 표의 기존 답은 그대로다.
- `tests/test_ready_profile_executors.py`: test_s_sequence_rewind_on_the_petition_key_of_db01 하나를 더함(계약 인자, 첫 계약 인자 불변, preflight 의 한가한 시각과 빈 키 범위 거절, 운영자 setval 줄, cleanup 네 경우: 운영자, 운영자 없이 root, 가드 발동, 재부팅으로 상태 파일이 지워진 뒤 cleanup, stdin 에 id 없음).
- `registry/controllers.json` F88-P 블록(F97-R 블록 꼴, 시작 시각 창 05:00 ~ 23:39), `tests/test_timing_contracts.py` 의 EXPECTED_START_CAPS, EXPECTED_START_FLOORS 에 F88-P 를 덧붙임(기존 값은 그대로).

## 13. VM 접속 기록

설계 조사에서 VM 에 접속하지 않았다(66 쪽 ssh 없음). 평시 값은 119 조회만으로 쟀다(§7). 기전은 F88-R 과 같은 모드, 같은 PostgreSQL 동작이라 따로 로컬 시험을 하지 않았다(23505 와 setval 의 꼴은 F88-R 녹화 시도 F88-R-run-f2dde7cc 에서 dbsvr01 PostgreSQL 로그 1,484줄로 실제로 났다, 큐 hold_reason).

## 14. 검사 기록

2026-12-12 KST 04:20 ~ 04:50(전용 워크트리, 커밋 전, origin/main 67fbaae 위). 그동안 러너 live-queue 가 녹화 창(F95-R cycle_normal)이라 지휘 세션 메모 10 대로 unittest discover 전체와 러너 pytest 전체는 돌리지 않고, 같은 시험을 파일, 클래스 단위로 하나씩 heavy.sh 로 돌렸다(2코어, 4G 상한).

- unittest: `scripts/scenarios/tests/` 의 시험 파일 전부를 파일 하나씩(test_ready_profile_executors.py 는 클래스 일곱 개로 나눠) 돌려 모두 통과, 합 1,128건(SmsVmExecutorTests 40건, 나머지 1,088건). 새 시험 test_s_sequence_rewind_on_the_petition_key_of_db01 은 F88-R 의 sequence-rewind 시험 셋과 함께 통과. 로그: `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/f88p/`(ut1.log, ut2.log, runall.log, runall.sh).
- test-scenarios.sh 통과(ts2.log), generate-manifests --check 167 통과, compile-plan `f88-p-petition-id-sequence-rewound` 통과(live_allowed true, 시작 시각 창 05:00 ~ 23:39 가 계획에 실림, plan.json).
- 러너(origin/main 8483b86): testbed-services 를 읽는 시험 파일 13개(test_external_live_manifests, test_catalog, test_recording_status, test_decoys, test_live_catalog, test_live_queue, test_preflight, test_live_queue_cycle, test_vm_ops, test_db_host_live_probes, test_live_probes, test_preflight_probe, test_production_integration)를 heavy.sh 로 돌려 630건 모두 통과(건너뜀 없음, pytest-part.log). 러너 pytest 전체는 녹화 창이 끝난 뒤 한 번 더 돌린다(커밋 전 마지막 확인).
- 기존 시험과 핀은 지우거나 완화하지 않았고 개수 핀(카탈로그 167, ready 142, fixed 161, 후보 20)과 고정 목록(live 끝 5개와 6개, ready 집합 세 곳, governed ready 집합, 시작 시각 창 기대값)에 F88-P 만 덧붙였다. scenario-metadata.json 의 다른 시나리오 code_anchor 1,237개의 줄 범위 글이 origin/main 과 같은지 비교해 바뀐 것 0개를 확인했다.

평가 16a PASS 뒤(2026-12-12 KST 06:3x ~ 07:10, origin/main dc4e1c4(F95-R 정식 승격) 위로 rebase. 장부 §6 과 test_recording_queue 의 후보 수 핀이 충돌해 양쪽을 모두 남기고 후보 수를 19 로 다시 셈): 평가 권고 셋(auth.log 감시 하루 줄 수 187 ~ 263, user_impact 의 'no lasting 5xx', §9-5 code_anchor 는 밀리지 않음)을 글로만 반영. 다른 시나리오 code_anchor 1,237개 줄 범위 글이 origin/main 과 같음. 녹화 창 밖(completed)에서 unittest discover 1,128 통과(1,028초), test-scenarios.sh 통과, generate-manifests --check 167 통과, compile-plan 통과, scenario-stats --candidate 통과. 러너 pytest 전체 853 통과(러너 origin/main 8483b86, 건너뜀 없음. 잠금 대기 뒤 07:06 에 다음 녹화 창이 열려 heavy.sh 상한 2코어로 돌았다). 로그: disc.log, pytest-full.log, ts3.log.
