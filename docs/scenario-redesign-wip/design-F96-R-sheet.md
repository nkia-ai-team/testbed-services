---
title: F96-R 설계 시트, SMS 전용 민원 포털에서 운영자가 다른 DB 에 돌리려던 마이그레이션 단계로 운영 DB 의 부서 표를 지움
status: Draft
owner: project
last_reviewed: 2026-12-10
tags:
  - scenario
  - design
  - operator-change
  - civil-petition-sms
summary: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자 sysop 이 다른 DB 에 돌리려던 부서 개편 마이그레이션의 첫 단계(DROP TABLE department CASCADE)를 운영 포털 DB 에 실행해, 부서 이름을 붙이는 접수번호 조회와 부서별 통계가 없는 relation 오류로 5xx 가 되고 나머지 경로는 정상인 시나리오(Resend 2024-02-21 재구성)의 설계 근거.
---

# F96-R 설계 시트

- id `F96-R`, slug `f96-r-petition-sms-department-table-dropped-on-live-db`, 도메인 `civil-petition-sms`(SMS 테스트베드)
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드, 녹화 대기 큐에 추가
- 주입 수단: 기존 실행기 `vmdb.lock` 에 새 모드 `table-drop` 과 첫 계약(기존 모드 lock, drop-index, export, sequence-rewind, login-disable, column-rename, read-only-default, migration-queue, export-pin 과 그 파라미터는 그대로). 동반 부하 없음(상주 부하가 피해를 낸다)
- 반복 12(이번 실행 목표: 민원 두 도메인, 이번 반복 도메인 `civil-petition-sms`)
- 평시 기준: 2026-12-09 새 평시(testbed-services 77bb1be, baseline 저점 5 ~ 피크 30 rps + browse 저점 10 ~ 피크 60 rps)

## 1. 요약과 비유

SMS 전용 민원 포털은 웹(websvr01), WAS 두 대(wassvr01, wassvr02), DB(dbsvr01) VM 이 한 업무망(192.168.131.0/24)에 있는 전통 3계층이고 SMS 에이전트로만 관제된다(syslog 전달, 라우터, NMS, DPM 없음). 부서 표 `department`(300행, 부서 이름)는 앱이 쓰지 않고 읽기만 하며, 그것을 가리키는 외래 키가 셋 있다(`petition.dept_id`, `app_user.dept_id`, `stats_dept_monthly.dept_id`). 지금 WAR 가 이 표를 부르는 문장은 둘이다: 접수번호 조회(`findByReceipt`, 부서 이름을 `JOIN department d`)와 부서별 통계(`departmentStats`, `JOIN department d`).

운영자 sysop 이 dbsvr01 에서 다른 DB 에 돌리려던 부서 개편 마이그레이션의 첫 단계를 운영 포털 DB 에 친다(재구성, 어느 DB 를 뜻했는지는 데이터 밖): `sudo -u postgres psql -X -d petition -c 'DROP TABLE department CASCADE'`. 표와 외래 키 셋이 한 번에 사라진다. 그 뒤 조회와 통계 문장마다 PostgreSQL 이 'relation "department" does not exist' 로 거절하고 앱이 몇 ms 안에 503 을 낸다. 민원 신청은 부서 번호만 넣고 그것을 확인하던 외래 키가 함께 사라져 계속 들어가고, 내 목록, 검색, 담당자 처리, 로그인은 그 표를 부르지 않는다. 약 10분 뒤 운영자가 변경 전에 떠 둔 사본으로 표를 되살리면 다음 요청부터 정상이다.

비유: 민원실 서류함을 정리하는 직원이 연습용 사무실에서 하려던 "부서 명단 서랍 비우기" 를 실제 민원실 서랍에 해 버렸다. 접수번호로 민원을 찾으면 담당 부서 이름을 명단에서 찾아 붙여야 하는데 명단이 없어 창구가 답을 못 하고, 명단이 필요 없는 접수와 목록 업무는 그대로 된다.

## 2. 원본 사례

- **Resend, 2024-02-21**, 공식 블로그 사고 보고 "Incident report for February 21, 2024"(https://resend.com/blog/incident-report-for-february-21-2024). 자료 문서 `ref-real-world-incidents.md` M22 에 이미 있다(F35-H 설계 때 더함). 이번에 자료 문서에 더한 것은 없다. 자료 문서가 옮긴 출처 사실:
  - 기능을 만들던 엔지니어가 로컬 환경에서 데이터베이스 마이그레이션을 돌렸는데 그 명령이 운영 환경을 가리켜 운영의 모든 표를 지웠다("incorrectly pointed to the production environment instead, which dropped all tables in production").
  - 04:56 마이그레이션 시작, 04:57 운영에서 표가 지워지는 것을 알아챔, 05:01 백업 복원 시작, 17:05 해결. 약 12시간 동안 메일 발송, API, 대시보드를 쓰지 못함.
  - 재발 방지: 운영 쓰기 권한 제한, 로컬 개발 개선, DB 장애 중 발송 지속을 위한 중복, 재해 복구 시험 주기 강화.
- **같은 원본(Resend 2024-02-21)을 쓰는 정식이 여섯이다(1차 평가 권고 2): F23-P, F32-P, F35-H, F35-P, F53-R, F53-P.** 모두 쿠버네티스 도메인에서 개발자 PC 의 마이그레이션 연결이 운영 DB 를 가리켜 표 하나를 지운 꼴(수단 `db.ddl`)이고 묶음은 모두 P+L 이다. 정답 위치(지운 표)는 여섯 모두 다르고 부서 표는 없어 장부 정의상 "비슷하다" 에 들지 않는다. F96-R 은 이 원본의 일곱째 재사용이고 첫 VM(SMS 전용) 판이다. 아래는 가장 가까운 F35-H 와 견준다. F35-H(정식, 은행 개발자 PC 의 마이그레이션 연결이 운영 Oracle 을 가리켜 BANKING.TRANSFERS 를 지움)가 묶음 P+L 의 같은 꼴이다. F35 의 R, H, P 칸이 차 있어 새 사례군 번호 F96 을 썼다(F88-R, F89-R, F90-R 선례). 카탈로그 §1 의 R 조건을 다음으로 채운다: (가) DB 엔진이 PostgreSQL(F35-H 는 Oracle)이고 거절 문구와 관측 길이 다르다. (나) F35-H 는 DDL 이 119 에 남지 않아 오류 문구, APM, DPM 으로 원인이 서는데, F96-R 은 SMS 데이터뿐인 VM 포털에서 운영자 sudo 줄이 DROP 문장을 그대로 보인다. 대신 트레이스, APM, DPM, KCM 이 없다. (다) 지운 표가 앱이 쓰지 않고 읽기만 하는 참조 표라 영향이 읽기 두 경로에 몰리고 쓰기(신청)는 된다.

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | 로컬에서 돌린 마이그레이션 명령이 운영 환경을 가리킴 | 운영자가 다른 DB 에 돌리려던 부서 개편 마이그레이션의 첫 단계를 운영 포털 DB(petition)에 실행 |
| 원인이 된 결함 | 의도한 변경(표 지우기)이 잘못된 대상(운영)에 적용 | 같은 꼴: DROP TABLE department CASCADE 가 살아 있는 부서 표와 외래 키 셋을 지움 |
| 전파 경로 | 운영의 표가 없어 API 가 요청을 받지 못함 | 지금 WAR 의 조회와 통계 SELECT 가 없는 relation 으로 거절, 앱이 503 |
| 사용자 증상 | 메일 발송, API, 대시보드 전면 중단 | 접수번호 조회와 부서별 통계 5xx, 나머지 경로 정상 |
| 탐지된 경로 | 1분 안에 운영에서 표가 지워지는 것을 알아챔 | 재구성에서는 접근 로그 5xx, 앱 로그 ERROR, (전달되면) PostgreSQL ERROR |
| 완화와 복구 | 백업에서 복원(약 12시간) | 운영자가 변경 전에 떠 둔 사본으로 psql -f(표, 행, 키, 외래 키 셋 추가와 검증) |

원본과 다른 점(재구성이 고른 것):

1. 원본은 모든 표를 지웠고 재구성은 표 하나(부서 표)를 지운다. 같은 꼴을 F35-H 가 표 하나로 냈다. 모든 표를 지우면 포털 전체가 멈춰 증상이 DB 중단(F80-H 등)과 같아지고, 표 하나를 지우면 "어느 표가 사라졌나" 가 오류 문구와 경로 몰림으로 갈린다. 증상 성격이 "전면 중단" 에서 "그 표를 부르는 경로만 실패" 로 바뀐다.
2. 원본은 엔지니어의 로컬 PC 에서 네트워크로 운영 DB 에 붙었고, 재구성은 운영자가 DB 서버에 로그인해 psql 을 친다. 둘 다 "의도한 대상이 아닌 살아 있는 DB 에 마이그레이션이 돌았다" 는 고리가 같다. 이 SMS 테스트베드에는 개발 PC 와 배포 파이프라인이 없고, 고객사 운영 꼴(운영자가 DB 서버에서 친다)에 맞췄다. 어느 DB 를 뜻했는지는 데이터 밖(beyond_data)이다.
3. 원본 복구는 백업 복원(약 12시간)이고 재구성은 변경 전에 떠 둔 사본 복원(1초 안)이다. 녹화 길이(장애 약 14분) 안에 회복을 담으려는 선택이고, 운영자가 사본을 떠 둔 것은 원본에 없다.

## 3. 숫자 근거 (2026-12-10, `scenario-stats.py`, 정식 + 후보)

- 서비스: civil-petition(민원, T 와 S 합) 20 → 21, commerce 40, core-banking 39, food-delivery 39(합 138 → 139). 민원이 가장 적다. 지휘 세션 요청이 민원 두 도메인 절반씩이고 이번 반복은 `civil-petition-sms`. S 의 기존 후보: F80-P(A+B, 노드), F81-R(F, DB 테이블(민원)), F84-R(G, 민원 포털 앱), F87-R(G, DB 인스턴스), F88-R(Q, DB 테이블(민원 이력)), F90-R(L, DB 테이블(민원)), F92-R(D, DB 테이블(민원)), F94-R(G, 민원 웹 서버). S 에 P 묶음은 없었다.
- 묶음: 주 묶음 P(운영 작업의 대상 착오) 16(12%) → 17, 보조 묶음 L. 같은 원본 선례(장부 §6 의 F53-R, F53-P, F35-H 기록, "결함이 앱이 기대하는 표가 없는 꼴로 드러나 P+L 로 적는다")를 따라 P+L 로 적었다. 처음에는 P 하나로 적고 "계획된 스키마 변경이 코드와 어긋난 L(F90-R)과 다르다" 고 설명했는데, 선례의 L 은 원인이 아니라 드러난 꼴(앱이 기대하는 표가 없음)을 보조로 세는 것이라 이 시나리오에도 그대로 맞는다(1차 평가 권고 2). 주 묶음이 P 그대로라 묶음 수와 단순 규칙 판정은 바뀌지 않는다(§3-1 재측정). 20% 상한(약 28) 아래. 가장 큰 묶음은 J 21(15%), D 19, G 19(13%).
- 정답 위치: DB 테이블(부서) 0 → 1(§2-1 의 "DB 테이블(<무엇>)" 꼴, 새 줄 필요 없음). 결제 경로 합계 14(10%)와 무관.
- 단순 규칙 적중률(§3-1): 통과.
- 장부와 catalog 대조: 어긋난 id 없음(장부 맞출 것 없음).

이 후보를 고른 이유: S 의 기존 후보 여덟은 DB 자원, 질의 계획, 앱 설정, 접속 규칙, 키 생성기, 열 이름, 잠금 대기열, 웹 균형기이고 "운영 작업이 엉뚱한 대상에 적용" 꼴(P)은 없다. 정답 위치도 새 자리(부서 표)다. 같은 접수번호 조회 경로를 깨는 F90-R(열 이름 변경), F81-R(색인 삭제)과 겉 증상이 겹치고 정답과 증거 꼴(없는 relation 대 없는 열 대 DB CPU 포화, 신청 실패 여부, 통계 경로 실패 여부)이 달라 관계 H 성격의 감별 가치가 있다(§8). 거절이 즉시라 새 평시의 웹 작업자 150, 읽기 상한 300초 필수 중단 위험이 없다(§9-2).

### 3-1. 단순 규칙 적중률

`python3 scenario-stats.py <WT> --candidate F96-R`(정답지와 장부 행을 쓴 뒤):

- 판정 **통과**. 세트 구성 변경 원인 19/34(55.9%) → 20/35(57.1%), 하한 30% 위.
- 규칙 1, 2, 6: 적중률 8.8% → 8.6%, 정밀 75.0% → 75.0%(미끼와 함께 60.0%). 규칙 5: 38.2% → 40.0%. 규칙 3, 4: 0.
- 상한(정밀 75%)을 넘는 규칙이 없다. 조건이나 권고 없음.
- 장부 묶음을 P+L 로 맞춘 뒤 다시 잼(2026-12-10): 판정 통과, 수치 같음(주 묶음 P 그대로, P 17(12%), L 은 보조 묶음이라 주 묶음 집계와 변경 원인 몫에 들지 않음).

### 3-2. 후보 목록과 버린 이유 (3단계 넓게 뽑기)

출발은 부품 지도와 기전(M1 ~ M23)이다. S 부품은 웹(Apache 프록시, 균형기, mpm, 접근 규칙), WAS(Tomcat, JVM, 풀, 세션 복제), DB(PostgreSQL 설정, 계정, 스키마, 표, 권한), 서버 자원과 망, 시계, 부하기다. 서로 다른 부품 일곱(DB 표, 서버 NIC, DB 계정, DB 인스턴스, 웹 서버, WAS 앱, 배치)에서 11개를 적었다.

| # | 후보(기전 × 부품) | 원본 | 결과 |
|---|---|---|---|
| 1 | 다른 DB 용 마이그레이션 첫 단계를 운영 DB 에 실행해 부서 표를 지움 (P+L, DB 테이블(부서)) | Resend 2024-02-21 공식 | **선택**. F35-H 와 같은 원본, 같은 기전의 SMS 판, 차이는 §2 |
| 2 | 하이퍼바이저 쪽 dbsvr01 업무 NIC 패킷 손실 (K, 노드) | Magic Pages 2026-10-20(사설망이 연결을 버림) | 버림 원칙 4: tc netem 손실은 손실의 이유(장비 고장)를 재현하지 않는 인공 손실(rejected 231행과 같은 벽). 같은 원본을 F72-H 가 이미 썼고, `vmlink.qdisc` 링크 표가 T 탭만 허가해 66 도우미 재설치가 필요하다(사람 검토) |
| 3 | 앱 계정 petition_app 비밀번호 회전, 만료(VALID UNTIL), 계정 연결 상한(CONNECTION LIMIT) (O, DB 계정) | Harness 2026-01-08 공식, GitHub 2025-03-29 공식 | 버림 원칙 9: 셋 다 새 연결에만 듣는다. 119 `host_connections` 에서 두 풀은 WAS 마다 표본당 5 연결을 하루 내내 쥐고 새 연결은 피크 시간대에 시간당 7 ~ 20 뿐이라(§7 조회) 피해가 거의 없다. 세션을 끊어 피해를 내면 F89-R(T, NOLOGIN 과 세션 끊기)과 같다 |
| 4 | 인스턴스 statement_timeout 을 짧게 바꿔 구절 검색이 끊김 (G, DB 인스턴스) | 없음 | 버림 원칙 1: 문장 시간 제한을 낮춘 설정이 사용자 피해를 낸 공식 사후 보고를 찾지 못함(이번 웹 검색 3회: GitLab delivery#485 는 스테이징 배포 실패로 사용자 영향 없음, production#300 은 잠금 경합이 원인). rejected 40, 101, 297행과 같은 벽 |
| 5 | websvr01 Apache MaxRequestWorkers 축소 (G+E, 민원 웹 서버) | Google 2020-12-14 공식(쿼터가 실제 사용량 아래로 줄어 정상 요청 차단) | 버림 원칙 3, 9: 작업자가 차면 요청은 5xx 없이 줄을 서 감시 패턴(접근 로그 5xx)에 피해 흔적이 남지 않고, 줄이 10초를 넘으면 부하기 신청이 시간 초과돼 필수 중단에 걸린다. 그 사이 문턱이 좁아 강도를 고를 수 없다 |
| 6 | websvr01 담당자 경로 접근 규칙(Require ip)을 좁혀 정상 담당자 요청이 403 (G, 민원 웹 서버) | Harness 2024-09-01 공식(너무 넓던 방화벽 규칙을 좁혀 정상 구성 요소를 막음) | 순위 뒤: `vm.service` 설정 동작은 한 줄 바꾸기라 새 `<Location>` 블록을 넣는 새 동작이 필요하고, 403 은 접근 로그 감시 패턴(5xx) 밖이라 피해 흔적이 Apache 오류 로그 AH01630 줄 하나뿐이다. "접근 규칙을 좁혀 정상 상대를 막음" 은 S 에 F87-R(pg_hba)이 이미 있다. 다음 반복 후보로 남긴다 |
| 7 | 두 WAS 의 Tomcat maxThreads 나 JVM 힙(-Xmx) 축소 롤아웃 (G, 민원 포털 앱) | 없음 | 버림 원칙 1: 공식 사후 보고 없음(F90-R 반복의 웹 검색 2회와 같음). 원칙 9: 스레드나 힙이 모자라면 요청이 붙잡혀 웹 작업자 150 과 읽기 상한 300초로 필수 중단 위험이 크다 |
| 8 | 내부 백필 작업이 포털의 비싼 공개 검색을 과하게 불러 DB 포화 (E+A, 내부 배치 작업) | Atlassian Bitbucket 2025-05-08 공식 | 버림 원칙 9, 3: DB 가 포화되면 풀 기다림 3초 동안 요청이 웹 작업자를 쥐어 피크에 동시 약 270 이 150 을 넘어 필수 중단(F86-R 이 같은 까닭으로 보류된 꼴). 작업의 HTTP 호출은 접근 로그 감시(5xx 만)에 남지 않아 원인 흔적이 약하다 |
| 9 | 운영자 분석 도구가 무거운 LIKE 질의를 여러 세션으로 되풀이 (A, DB 인스턴스, `vmdb.workload`) | Onfido 2025-03-13 공식 | 버림 원칙 9: 4코어에 16세션이 돌아도 포털이 쓰는 약 1.2코어를 내려면 포털 백엔드 약 7개만 동시에 있으면 되어 풀 40 에 한참 못 미치고 5xx 가 나지 않는다(vm-testbeds "CPU 를 고르게 나눈다"). rejected 115행과 같은 벽 |
| 10 | 앱 계정의 표 권한 회수(REVOKE) (O, DB 계정) | 없음 | 버림 원칙 1: 권한 회수가 앱 장애를 낸 공식 사후 보고를 찾지 못함(이번 웹 검색 2회, Cloudflare 2025-11-18 은 권한 변경이 질의 결과를 바꾼 다른 기전) |
| 11 | wassvr02 시계 점프로 복제 세션이 만료 (M17, 민원 포털 앱) | SchemeServe 2025-03-30 공식 | 버림 원칙 1, 사람 검토: 원본은 시간대 불일치로 토큰 수명 계산이 틀린 것이라 시계 점프와 기전이 다르고, 서버 시계를 바꾸려면 66 chrony 도우미가 필요하다 |

이번 실행에서 막힌 후보(지휘 세션 전달): 없음. 이번 실행의 폐기 기록 F91-R(두 WAS 정지), F93-R(읽기 전용 풀 기본값)과 원본, 주입이 겹치지 않는다. rejected 목록, 장부 §4-1, §5 에 같은 원본(Resend 2024-02-21)과 같은 주입이 없다(F35-H 는 같은 원본의 다른 도메인 정식이며 관계를 §8 과 contrast_with 에 밝힘).

## 4. 인과 사슬 (코드와 인프라 위치)

1. 계약: `scripts/scenarios/profiles/vmdb_lock_executor.py:117-124`(CONTRACTS F96-R, mode table-drop, 표 department, 확인 색인 petition_receipt_no_key, min_reads_per_min 60). 파라미터 검사 `check_table_drop`(같은 파일): 표는 허가 목록(`vmdb_executor_common.py` TABLE_DROP_TABLES, department 하나), 확인 색인도 허가 목록(TABLE_DROP_INDEXES).
2. 노드 본체: `scripts/scenarios/profiles/vmdb_executor_common.py` TABLE_DROP_BODY(check: psql, pg_dump, 표 있음과 행 수, 운영자 홈, 사본 디렉터리, 30초 넘게 열린 트랜잭션 0, 15초 idx_scan 으로 분당 조회; prepare: 사본과 외래 키 목록, 행 수 대조; state: 카탈로그에서 표 있음(`to_regclass`)과 목록의 키가 있고 검증됐는지; undo_body: 표가 없으면 사본 psql -f, 목록의 키를 더하거나 검증; op_apply_script `:1071-1073`: 운영자가 치는 DROP TABLE 한 줄; op_remove_script: 표가 없을 때 사본 psql -f).
3. 표: `civil-petition/db/schema.sql:7-11`(department), 외래 키 `:19`(app_user.dept_id), `:29`(petition.dept_id), `:71`(stats_dept_monthly.dept_id). 시드 `seed.sql:17-22`(300행). 앱은 이 표에 쓰지 않는다(PetitionRepository 전부 읽음).
4. 문장: `PetitionRepository.java:48-52`(findByReceipt, `FROM petition p JOIN department d`), `:103-108`(departmentStats, `JOIN department d`). 나머지 문장(findUser, create, listMine, searchPublic, inbox, process, ping)은 department 를 부르지 않는다. create 는 dept_id 를 넣을 뿐이고 그것을 확인하던 외래 키가 CASCADE 로 함께 사라져 INSERT 가 된다.
5. 앱 응답: `ApiExceptionHandler.java:23-26`(DataAccessException → ERROR 'database access failed: <가장 깊은 원인>' 와 503). 없는 relation 오류(BadSqlGrammarException)도 DataAccessException 이다. 조회는 없는 번호(1%)도 SELECT 가 먼저 거절되어 404 가 아니라 503 이다.
6. 균형기: 앱이 응답한 503 은 다른 WAS 로 넘기지 않는다(두 WAS 모두 같은 DB 라 넘겨도 같다).
7. 흔적 통로: `civil-petition/deploy/monitoring/log-monitors.json:23-26`(auth.log sudo COMMAND WARN), 접근 로그 5xx, 앱 로그 ' ERROR '와 'Exception', `:73-80`(PostgreSQL 로그 감시 errorPattern '.*ERROR.*'). 서버 로그 설정 `templates/db/logging.conf:39-43`(log_statement 'ddl': DROP TABLE 은 'LOG: statement:' 줄로 남지만 LOG 수준이라 감시 패턴 밖), lc_messages C(영어 문구).

### 4-1. 로컬 PostgreSQL 16 시험 (2026-12-10 KST 08:5x, 104, docker postgres:16-alpine, 메모리 512m)

스크립트와 결과: scratchpad `f96r/pgtest/run.sh`, `out.txt`. `civil-petition/db/schema.sql` 을 그대로(`-v app_user=petition_app`) 깔고 부서 300, 로그인 1,000, 민원 20만, 통계 300행을 넣었다.

- 실행기의 외래 키 목록 질의가 세 줄을 낸다: `app_user|app_user_dept_id_fkey|FOREIGN KEY (dept_id) REFERENCES department(dept_id)`, petition, stats_dept_monthly 같은 꼴.
- `pg_dump -t public.department` 로 만든 사본: `CREATE TABLE public.department (` 한 줄, COPY 행 300 = 표 행 수 300.
- `DROP TABLE department CASCADE`: 0.11초, NOTICE "drop cascades to 3 other objects"(외래 키 셋), `to_regclass` f, 남은 외래 키 0.
- 연결 하나가 DROP 전에 조회 문장을 PREPARE 하고 여섯 번 실행(서버 쪽 준비된 문장): DROP 뒤 같은 문장이 `ERROR: relation "department" does not exist`, 그동안 민원 INSERT 는 성공, 통계 JOIN 도 같은 오류.
- 사본 psql -f(postgres, ON_ERROR_STOP): 0.15초, 표 있음 t, 외래 키 셋 모두 convalidated t, 소유자 petition_app, 300행. 같은 연결의 준비된 조회가 다시 되고, 장애 중 넣은 민원 행도 검증을 통과했다.
- 표가 있는데 사본을 다시 돌리면 `relation "department" already exists` 로 종료 코드 3, 아무것도 바꾸지 않는다(그래서 되살림은 표가 없을 때만 돈다).

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): dbsvr01 서버 대상 `ef2e9ef9-936c-4a8e-afc8-b4e1a19b715d`, target_kind node(그 서버 PostgreSQL 의 부서 표). S 에는 DB 대상이 없어 서버 대상으로 적는다(F81-R, F88-R, F90-R 과 같음).
- 계기(`trigger_target_id`): 비움(근본과 같은 곳, 운영자 DDL 이 곧 계기).
- 정답 인정(accept): dbsvr01 이름과 대상 번호, PostgreSQL 로그 감시 대상(`0fb375aa-...`, 없는 relation ERROR 가 나올 곳), auth.log 감시 대상(`fb2b26aa-...`, 운영자 변경 줄이 나온 곳). F90-R 과 같은 이름 단위다.
- 부분(partial): wassvr01, wassvr02(오류를 낸 WAS)와 그 앱 로그 감시, websvr01(5xx 를 돌려준 곳).
- 원칙 6: 지금 WAR 의 문장과 사용자 요청은 늘 하던 그대로라 정당하고, PostgreSQL 은 카탈로그대로 거절했다. 잘못된 것은 살아 있는 DB 에 다른 DB 용 마이그레이션 단계를 친 운영자의 DDL 이다(원본 Resend 의 "운영을 가리킨 마이그레이션 명령" 과 같은 층위, F35-H 정답과 같은 층위).
- 원칙 5: 관제 데이터만으로 낼 수 있다. dbsvr01 auth.log 감시 줄이 DROP TABLE department CASCADE 를 그대로 보이고, 앱 ERROR 가 없는 relation 이름(department)을 직접 말한다. 어느 DB 를 뜻했는지와 앱의 어느 문장이 그 표를 부르는지는 beyond_data.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 기대 |
|---|---|---|
| 감지 | websvr01 접근 로그 5xx 급증(평시 날마다 0 ~ 1줄), wassvr02 앱 로그 ERROR 급증(평시 0), 전달되면 dbsvr01 PostgreSQL 로그 ERROR | 이벤트, 군집, 인시던트는 기대로만 적는다(합격 조건 아님) |
| 피해 판정 | 러너: 상주 부하 접수번호 조회 비정상 비율(설계 1.0, 문턱 0.5) | 평시 창별 최대 약 0.04 ~ 0.05(없는 번호 1%) |
| RCA | dbsvr01 auth.log 운영자 DROP TABLE 줄과 없는 relation ERROR, 실패가 조회와 부서 통계 두 경로이고 신청은 되며 DB 자원은 평시 | §7 |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

평시 값은 2026-12-10 KST 08:3x ~ 08:5x 119 조회(읽기 전용, 날짜 분할과 시각 범위를 건 질의, 119 자료는 11-30 부터). 조회와 결과 전문: scratchpad `f96r/baseline-119.txt`. 날짜별 수치는 하루 전부인 날(12-01 ~ 12-09)만 센다.

| 단계 | 읽는 곳(표, 칸, 대상) | 평시 | 장애 때(설계 예상, 첫 실행에서 확인) |
|---|---|---|---|
| 1. 사용자 피해 | `lucida_logs_local`, `event_source=log_monitor`, websvr01 접근 로그 감시 `d4394f56-01ae-48fe-a0e5-25d6c308db36`(ERROR = 5xx 줄, 본문에 경로와 상태가 있음) | 11일 5xx 14줄(12-08 한 묶음 12, 그 가운데 조회 경로 1, 통계 0, 그 밖에 11-30 감시 밀림 건너뜀 알림 WARN 1) | 5xx 줄이 cleanup 무렵까지 이어지고 대부분의 경로가 GET /petition/api/petitions/CP<8자리>, GET /petition/api/stats/departments. POST /petition/api/petitions 에는 이어지지 않음 |
| 2. 어느 WAS, 왜 | 같은 표, wassvr02 앱 로그 감시 `c97d51e4-...`(전달 확인됨), wassvr01 앱 로그 감시 `d2063720-...`(11-30 뒤 0줄) | wassvr02 WARN 날마다 1 ~ 3(야간 배치 느린 요청), ERROR 0 | 'database access failed: ... relation "department" does not exist' ERROR 와 예외 줄: 연결 문제가 아니라 DB 가 문장을 없는 relation 으로 거절 |
| 3. DB 쪽에서 무엇이 보이나 | dbsvr01 PostgreSQL 로그 감시 `0fb375aa-...`(ERROR) | 11일 0줄. 다만 S 흔적 표(`ref-civil-petition-injection-traces.md` §4) s07-dbwork 행(11-26)에서 이 서버 로그의 FATAL 6줄이 로그 감시로 119 에 갔다. 그래서 0줄은 "전달이 안 된다" 보다 "평시에 패턴에 맞는 줄이 없다" 일 가능성이 크다(1차 평가 권고 4). 11-30 뒤의 전달은 실측이 없어 정답지는 조건부로 둔다 | 전달이 확인되면 petition_app@petition ERROR 'relation "department" does not exist' |
| 4. 누가 무엇을 바꿨나 | dbsvr01 auth.log 감시 `fb2b26aa-3056-4c45-a0c9-eea0d766271e`(WARN, 'COMMAND=') | sudo COMMAND 줄 KST 날짜별 12-01 ~ 12-09: 16, 12, 10, 14, 10, 10, 16, 22, 25. psql 줄은 12-08 의 5, 12-09 의 11(설계, 평가 세션의 읽기 조회), 보이는 문장에 DROP 이나 department 0(11일). 날마다 흔들리므로 정답지는 녹화 앞 구간 대비로 적었다 | 운영자 sysop(TTY 있음, USER=postgres)의 psql -X -d petition -c 'DROP TABLE department CASCADE' 한 줄 |
| 5. DB 가 멀쩡한가 | `process_snapshot`(dbsvr01, name postgres), `host_connections`(dbsvr01, local_port 5432, remote_addr), VM `sms.cpu.utilization`, `/pgdata` 사용률 | 5432 연결 192.168.131.21 과 .22 에서 표본마다 5(밤과 오전), 피크 시간대(KST 14 ~ 22시) 표본 평균 5.1 ~ 5.4, 최대 6 ~ 8. 새 연결(다른 클라이언트 포트)은 시간당 5(그대로) ~ 20 | 연결 수가 풀 상한 쪽으로 늘지 않음, postmaster pid 같음, CPU 포화 없음. 실패한 조회가 DB 일을 덜어 CPU 가 조금 낮아질 수 있다 |
| 6. 다른 원인 배제 | 두 WAS 와 websvr01 auth.log 감시, 접근 로그의 다른 경로, `sms.server.icmp_status` | 평시 | WAS, 웹 쪽 운영자 줄은 미끼(설정 재적용, WAR 재배포)일 수 있으나 오류 문구가 DB 의 없는 relation 이고 실패가 부서 표를 부르는 두 경로에 몰린다 |

조회 예(평시 dbsvr01 쪽 5432 연결, 2026-12-10 08:3x KST, 26시간 시간별):
```
SELECT toStartOfHour(timestamp + INTERVAL 9 HOUR) h_kst, remote_addr, uniqExact(remote_port) ports,
       round(count()/uniqExact(timestamp),1) avg_conns, max(c) mx
FROM (SELECT timestamp, remote_addr, remote_port, count() over (partition by timestamp, remote_addr) c
      FROM lucida.host_connections WHERE timestamp > now() - INTERVAL 26 HOUR
        AND host_name='192.168.131.31' AND local_port = 5432 AND direction='in') GROUP BY 1,2 ORDER BY 2,1
→ 192.168.131.21: 12-09 06 ~ 13시 ports 5 avg 5 mx 5, 14시 7/5/6, 16시 19/5.4/8, 17시 20/5.4/8, 23시 ~ 12-10 08시 5/5/5
  192.168.131.22: 같은 꼴(14시 12/5.1/8, 18시 20/5.4/8)
```
조회 예(dbsvr01 auth.log 감시 11일, 날짜별): `countIf(body LIKE '%COMMAND=%')`, `countIf(body LIKE '%COMMAND=%psql%')`, `countIf(body ILIKE '%DROP%' OR body ILIKE '%department%')` → 위 4단계 값. 접근 로그 감시 5xx 본문 예: `192.168.132.10 - - [08/Dec/2026:03:36:45 +0000] "GET /petition/api/staff/petitions?size=10 HTTP/1.1" 502 0 ...`(경로와 상태가 본문에 있다).

핵심 증거가 표본 데이터가 아니다: 로그 감시는 패턴에 맞는 줄 전수, 연결과 프로세스는 30초, 60초 전체 표본이다. 트레이스, APM, DPM 은 이 도메인에 없다.

## 8. 감별

### 8-1. 같은 증상의 다른 원인과 가르기

| 비교 | 공통 | 가르는 관측 |
|---|---|---|
| F35-H(같은 원본, 같은 기전, 정식. 같은 원본 정식은 F23-P, F32-P, F35-P, F53-R, F53-P 도 있고 모두 쿠버네티스 도메인 db.ddl, 다른 표) | 다른 대상용 마이그레이션이 살아 있는 표를 지움 | F35-H 는 쿠버네티스 은행 도메인의 Oracle 표, DDL 이 관측에 없고 APM, DPM 으로 선다. F96-R 은 운영자 sudo 줄이 DROP 을 보이고 SMS 로그 감시 줄로만 보인다 |
| F90-R(같은 S 포털, 같은 접수번호 조회 경로, 운영자 psql DDL) | dbsvr01 운영자 psql 줄 뒤 조회가 즉시 5xx, DB 평시 | F90-R 은 오류가 없는 열(category), 신청도 실패, 통계는 된다. F96-R 은 없는 relation(department), 신청은 되고 통계가 실패한다. 운영자 줄의 문장도 RENAME 대 DROP |
| F81-R(같은 S 포털, 같은 조회 경로, 운영자 psql 색인 삭제) | dbsvr01 운영자 psql 줄 뒤 조회 경로 피해 | F81-R 은 DB CPU 포화, 풀 고갈, 모든 경로 5xx. F96-R 은 DB 한가, 조회가 즉시 5xx, 다른 경로는 정상 |
| F88-R(같은 S 포털, 운영자 psql 시퀀스 되돌림) | 일부 경로만 즉시 5xx, DB 평시 | F88-R 은 쓰기(신청, 담당자 처리)가 기본 키 중복으로 실패하고 조회는 된다. F96-R 은 읽기(조회, 통계)가 실패하고 쓰기는 된다 |
| F84-R(같은 S 포털, WAS 앱 설정 5433) | 포털 5xx, 운영자 줄 | F84-R 은 운영자 줄이 두 WAS 에, 오류가 연결 거부, 모든 DB 경로 실패. F96-R 은 운영자 줄이 dbsvr01 에, 두 경로만 |
| 미끼 WAR 재배포(U7) | WAS 쪽 운영자 줄, Tomcat 재시작 | 재배포는 한 WAS 에서 짧게 5xx 뒤 정상이고 오류 문구가 없다. F96-R 은 cleanup 까지 같은 문구로 실패하고 운영자 줄은 dbsvr01 의 DROP 이다 |

### 8-2. 정답지 감별(must_support, must_rule_out, contrast_with)

정답지 `scenario-metadata.json` F96-R 에 적었다. must_support 다섯: dbsvr01 auth.log 의 DROP 줄, 접근 로그 5xx 의 경로 몰림(신청 경로 제외), wassvr02 앱 로그 ERROR(wassvr01 은 전달 조건), PostgreSQL 로그 ERROR(전달 조건), DB 자원 포화 없음. must_rule_out 여섯: DB 다운이나 연결, 인증 거부 아님, 열 이름 변경 아님, 색인 삭제나 느린 질의, 잠금 대기 아님, 키 생성기 어긋남이나 읽기 전용 아님, WAS 배포나 앱 설정 변경(미끼 포함) 아님, 부하 급증 아님. contrast_with: F35-H(같은 원본 정식 여섯 F23-P, F32-P, F35-H, F35-P, F53-R, F53-P 를 함께 적음), F90-R, F81-R, F88-R, F84-R.

근거 칸 쓰기(2026-12-09 사용자 결정, 스킬 `references/files-and-checks.md` 의 "정답지 근거 항목 쓰기"): 근거 칸(must_support, must_rule_out, distinguishing_evidence 영문과 _ko, user_impact 영문과 _ko, 원인의 관측 도달 경로)에는 처음부터 숫자, 상태코드 글자, 서버 사이 순서와 시각을 쓰지 않았다. 상태코드는 5xx, 시각은 "장애 시작 무렵", "장애 동안", "cleanup 무렵까지", 주입이 덜어 내는 자원(DB CPU)은 "포화되지 않는다", /pgdata 는 "가득 참 근처로 가지 않는다(평시처럼 조금 늘 수 있다)", 연결 수는 "풀 상한 쪽으로 늘지 않는다(DROP 이 잠금을 기다린 짧은 순간은 뺀다)". 119 에 없는 원천(부하기 비율, 도착률)은 근거에 쓰지 않았다. 11-30 뒤 0줄인 감시(dbsvr01 PostgreSQL 로그, wassvr01 앱 로그)는 "없다" 근거로 쓰지 않고, "생긴다" 근거에는 "전달이 확인되면" 조건을 달았으며, 전달되는 다른 길(wassvr02 앱 로그, websvr01 접근 로그)을 함께 두었다. 앞 구간의 "없다" 는 전달이 확인된 auth.log 감시(DROP 줄 없음)와 그 감시의 "전달이 확인되면" 조건부로만 썼다. 설계 수치(503, 몇 ms, 약 10분, 300행, 외래 키 셋)는 이 시트와 story_ko.design_notes 에 둔다.

### 8-3. 미끼와 "운영자 변경 줄 = 정답" 지름길

러너 미끼(U7)는 웹 서버 설정 재적용과 WAS WAR 재배포라 WAS, 웹 쪽 운영자 줄과 재배포가 섞일 수 있다. 정답은 dbsvr01 의 DROP 줄이고, 가르는 근거는 오류 문구가 PostgreSQL 의 없는 relation 이고 실패가 부서 표를 부르는 두 경로에 몰리며 두 WAS 가 같은 꼴로 실패한다는 것이다. 정답지에 미끼 이름을 적지 않고 "운영자 줄의 자리와 오류 문구" 로 가르게 썼다. dbsvr01 auth.log 에는 평시에도 읽기 점검 psql 줄이 있다(12-08 ~ 12-09, §7 4단계). 그래서 정답지는 "운영자 줄이 없다" 가 아니라 "보이는 문장에 DROP 을 담은 줄이 없다" 로 좁혔다.

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유: 문장이 부르는 표가 없다

- 조회 SELECT 와 통계 SELECT 는 department 를 JOIN 한다. 표가 사라진 뒤 PostgreSQL 은 문장을 해석하는 단계에서 거절한다(PgJDBC 의 서버 쪽 준비된 문장도 같은 오류, §4-1). 거절은 즉시이고 풀 연결을 붙잡지 않는다.
- 조회는 행이 없는 번호도 같은 SELECT 라 모두 실패한다. 그래서 조회 비정상 비율은 1.0 이 된다(평시는 없는 번호 1% 의 404).
- "별도 작업이 CPU 를 쓴다" 꼴이 아니라 "문장이 즉시 거절된다" 꼴이라 테스트베드가 한가해도 피해가 난다.
- 피해 양(HTTP 요청 단위, 상주 부하 baseline B, browse W, 조회 몫 baseline 요청의 0.23 ~ 0.30 과 browse 0.45, 통계 몫 baseline 0.06, browse 0.05): 조회 초당 저점(B 5, W 10) 약 5.7 ~ 6.0, 중간(15, 30) 약 17 ~ 18, 피크(30, 60) 약 34 ~ 36. 통계 초당 저점 약 0.8, 피크 약 4.8. 모두 몇 ms 안에 503.
- 503 은 로그인 상태를 바꾸지 않고(부하기는 401 에만 로그인을 다시 한다) 조회는 로그인이 필요 없어 가상 사용자가 조회를 계속 보낸다. 신청은 된다.

### 9-2. 러너 필수 중단 조건(entry_status 0)에 걸리지 않는 이유

- entry_status 는 부하기의 마지막 민원 신청 상태다. 신청은 부서 표를 부르지 않아(INSERT 의 외래 키도 함께 사라짐, §4-1 에서 성공 확인) 장애 내내 200 이다. 0(응답 없음, 10초 시간 초과)이 되려면 요청이 10초 넘게 붙잡혀야 하는데 그런 꼴이 없다.
- 웹 작업자 150 과 WAS 응답 읽기 상한 300초(지휘 세션 메모 9): 실패 요청이 몇 ms 라 동시 요청은 평시처럼 rps × 지연(피크 약 90 × 0.13초 ≈ 12) 근처다. 150 에 한참 못 미친다.
- 운영자의 DROP 은 참조하는 표들(petition, app_user, stats_dept_monthly)과 department 에 순간 ACCESS EXCLUSIVE 를 잡는다. 진행 중인 문장이 끝나기를 기다리는데 새 평시의 가장 긴 온라인 문장은 구절 검색(부하기 browse p95 약 125 ~ 155ms)이라 기다림은 그 길이 안팎이고, 그동안 뒤의 petition 문장이 줄을 선다(부하기 10초에 한참 못 미침). 오래 열린 트랜잭션 뒤에 줄을 서면 표 전체가 멈추므로(다른 장애, F60, F66 꼴) preflight 가 30초 넘게 열린 트랜잭션이 있으면 거절하고, 녹화 시각도 KST 02 ~ 05시(야간 보관 배치의 묶음 트랜잭션, 백업)를 피한다. 실행기 DROP 에 lock_timeout 은 두지 않았다(운영자 줄을 원본 꼴 그대로 두려는 선택, F90-R 과 같음). §9-4 6번에서 확인한다.
- **DROP 이 앞선 트랜잭션을 기다리는 동안 신청을 포함한 petition 경로도 함께 멈춘다**(1차 평가 권고 1, 평가자 로컬 PostgreSQL 16 시험: 6초 열린 petition 읽기 트랜잭션 뒤에서 DROP 이 5.1초 기다리는 동안 민원 INSERT 와 내 목록 SELECT 가 4.6초 줄을 섰고, 로그인 조회와 SELECT 1 은 0.13초). 진입 관측(신청)도 그 길이만큼 늦어진다. 필수 중단(entry_status 0 이 15초 틱 2번)에는 약 25 ~ 40초 넘는 멈춤이 필요하다. 낮 시간 평시에 그 길이의 petition 트랜잭션은 확인되지 않았고, 확인된 긴 문장은 KST 01:10 통계 배치(약 5초, 119 wassvr02 앱 로그 'slow request uri=/petition/admin/batch/stats took_ms=4760')와 02:20 ~ 05:00 보관 배치다. 그래서 녹화 대기 큐 note 가 KST 01:05 ~ 01:20 과 02:00 ~ 05:00 을 피한다.
- preflight 의 "30초 넘게 열린 트랜잭션" 검사가 거르지 못하는 두 경우: (가) 검사 때 30초가 안 됐던 긴 트랜잭션(그 뒤 계속 열려 DROP 을 붙잡음), (나) 검사 뒤 DROP 까지(15초 idx_scan 탐침, pg_dump, 운영자 ssh 로그인, 약 20초) 사이에 시작한 긴 트랜잭션. 둘 다 위 시각 조건 밖의 낮 시간에는 확인된 작업이 없다. 실행기 동작은 평가 뒤 바꾸지 않았다(바꾸면 재평가가 필요하다). **사람이 할 일(후속 판단)**: prepare 끝(pg_dump 뒤, 가드 걸기 직전)에 long_xacts 를 더 짧은 문턱(예: 5초)으로 한 번 더 재는 검사를 더할지 정한다. 더하면 실행기 동작 변경이라 재평가가 필요하다.
- 되살림(cleanup)의 외래 키 추가(NOT VALID)는 petition 쓰기를 순간 막고, 검증은 SHARE UPDATE EXCLUSIVE 라 읽기, 쓰기를 막지 않는다(로컬 시험 0.15초, 운영 200만 행은 몇 초 안으로 예상).

### 9-3. 판정과 강도

- 강도: 계약 하나(표 department, 분당 조회 60 이상, 30초 넘게 열린 트랜잭션 없음, 표에 행 있음), 10분 유지(min_hold 10m, settle 60s, timeout 15m, max_injection_duration 20m). 강도 찾기 사다리 없음.
- 성공: `lookup_nonok_rate`(loadgen.read_step_status_rate, 읽기 단계 lookup) ≥ 0.5, 3틱. 설계 예상 1.0.
- 배제: achieved_rps < 2.0(2틱), 중단: entry_status = 0(2틱), 회복: target_health 200, entry_status 200, submit_nonok_rate < 0.1, lookup_nonok_rate < 0.1(2틱).
- 모의(scratchpad `f96r/sim.py`, 결과 `sim.out`, 30초 창 조회 수 포아송, 장애 중 실패 확률 1.0, 평시 0.01, 20만 창): 저점(5 + 10 rps) 창당 조회 평균 170 ~ 180, 평시 창이 회복 문턱 0.1 이나 성공 문턱 0.5 를 넘는 창 0, 장애 창이 0.5 아래인 창 0. 중간과 피크도 0. 모의는 평시의 튐(1분짜리 몰림 등)을 빼고 고정 흐름만 넣었으므로 실제 문턱 밖 창의 확률은 모의보다 클 수 있다. 다만 성공 판정은 실패 확률 1.0 이라 튐의 영향을 받지 않고, 회복은 2틱 연속이다.
- preflight 문턱의 통과율(두 번 잼: preflight 와 arm 의 check): 분당 조회 60 은 새 평시 저점에도 약 340 ~ 360 이라 두 번 모두 통과한다. 부하가 거의 끊겼을 때만 막는다.
- 녹화 시각: KST 01:05 ~ 01:20(01:10 통계 배치)과 02 ~ 05시를 피한다(큐 note, §9-2). k6 부하 시각 위상(약 37분 어긋남)은 피해가 비율이라 판정에 영향이 없다. 새벽 창(F81-R, F86-R, F92-R)을 쓰지 않는다.

### 9-4. 첫 실행 확인 항목 (아직 실측 없음)

1. dbsvr01 auth.log 감시의 운영자 줄 꼴(sudo 가 빈칸 든 인자를 작은따옴표로 감싸 `-c 'DROP TABLE department CASCADE'` 로 적는지), cleanup 의 psql -f 줄.
2. 사본(`/var/lib/postgresql/department.sql`, postgres 600)이 써지는지(postgres 홈 /var/lib/postgresql 이 있는지)와 cleanup 뒤 지워지는지.
3. websvr01 접근 로그 감시(`d4394f56`)의 5xx 가 조회와 부서 통계 경로에 몰리고 신청 경로에 없는지. 피크에는 조회 실패가 초당 약 36 이라 분당 전달 상한(약 1,450줄)으로 밀린다(장애 뒤 남은 줄이 늦게 오거나 빠질 수 있다).
4. wassvr02 앱 로그 감시(`c97d51e4`)의 'database access failed' ERROR 와 예외 줄 문구. 그리고 (가) 실패 하나당 감시 줄 수(logback 패턴에 예외 변환이 없어 전체 스택 트레이스가 붙고, 감시 errorPattern 이 'Exception' 을 담은 스택 줄도 잡는다), (나) 분당 전달 상한(약 1,450줄, F86-R 기록은 앱 로그 감시 분당 약 840줄 실측)과 64MB 뒤처짐으로 생기는 건너뜀 WARN('monitor fell more than 67108864 bytes behind', 11-30 websvr01 접근 로그에 실례)이 있는지, (다) 녹화 창 안에 든 마지막 ERROR 줄 시각(장애 첫 몇 분의 줄은 들어오므로 must_support 3번은 서지만, 저점에도 전달 상한을 넘어 줄이 밀릴 수 있다, 1차 평가 권고 3).
5. 119 전달 확인: dbsvr01 PostgreSQL 로그 감시(`0fb375aa-e758-4101-a680-6cfb43b719a1`), wassvr01 앱 로그 감시(`d2063720-6a36-4452-b3d5-64a2d2167207`)는 11-30 뒤 119 에 0줄이다(2026-12-10 재조회). 정답지 must_support 3, 4번이 이 감시가 줄을 '남긴다' 를 "전달이 확인되면" 조건으로 쓴다. **0fb375aa 가 줄을 안 보내면 정답지 accept 의 0fb375aa 와 must_support 4번을 사람이 다시 본다.**
6. DROP 이 바로 끝났는가: dbsvr01 서버 로그(로컬)의 'LOG: statement: DROP TABLE department CASCADE' 시각과 첫 없는 relation ERROR 시각의 차이. 몇 초를 넘으면 사람이 본다.
7. 신청 비정상 비율이 장애 중 약 0 인지(외래 키가 함께 사라져 INSERT 가 되는지).
8. cleanup 뒤 외래 키 셋이 검증된 채 돌아오고(실행기 state default) 다음 조회부터 200 인지, 검증에 걸린 시간.

첫 녹화 결과(2026-12-24, F96-R-run-e7eedee1, 검증 `~/dev/testbed-ops/verifications/2026-12-24-1347-F96-R-run-e7eedee1.md`, 정식 승격 때 기록): 1번 운영자 sudo 줄은 `COMMAND=/usr/bin/psql -X -d petition -c 'DROP TABLE department CASCADE'`(작은따옴표, `USER=postgres`, TTY 있음)로 와서 §1, 정답지 description 과 injection_summary, 실행 매트릭스 행의 큰따옴표 표기를 작은따옴표로 맞췄다. cleanup 의 psql -f 줄도 왔다. 2번 사본은 되살림 psql -f 가 그 경로를 읽어 써진 것만 간접 확인(지워졌는지는 미확인). 3번 5xx 는 모두 조회와 부서 통계 두 경로의 503, 신청 5xx 0, 분당 1,921 ~ 2,062줄로 밀림 없음. 4번 실패 하나에 앱 로그 감시 줄 3줄, 두 WAS petition.log 감시가 64MB 뒤처짐 상한에 걸려 본문 약 03:51 ~ 03:58:31 UTC 를 건너뜀(건너뜀 WARN 각 1줄, 장애 첫 2분과 끝 25초는 남음). 5번 감시 둘(0fb375aa, d2063720)이 모두 119 에 줄을 보내 정답지 must_support 3, 4 와 distinguishing_evidence, root_cause.mechanism 의 '첫 실행에서 전달을 확인한다' 조건을 뺐다(범인과 인과는 그대로, 장부 §6). 6번 sudo DROP 줄 뒤 첫 없는 relation ERROR 까지 약 0.08초(서버 로컬 LOG 줄과는 대조하지 않음). 7번 신청 비정상 비율 장애 내내 0. 8번 되살린 뒤 다음 요청부터 200(외래 키 검증 상태는 119 에 없어 미확인).

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(Resend 2024-02-21, 공식 블로그 사고 보고)와 요소별 대응표, 기전 동일(의도한 대상이 아닌 살아 있는 DB 에 마이그레이션 단계가 돌아 표를 지움), 차이(표 하나, 운영자 psql, 사본 복원)는 §2 (§2)
- [x] 장부 갱신(§4-1 행, §6 기록), 주 묶음 P 16→17(12%, 보조 L), 정답 위치 DB 테이블(부서) 0→1, 결제 경로 14(10%) 무관, 서비스 민원 21(가장 적음), 고른 이유, 20% 상한 아래, 단순 규칙 판정 통과 (§3)
- [x] 근본 원인 위치: `civil-petition/db/schema.sql:7-11`(표), `:19`, `:29`, `:71`(외래 키), `PetitionRepository.java:48-52`, `:103-108`(그 표를 부르는 문장), 계약 `vmdb_lock_executor.py:117-124` (§4)
- [x] 근본 원인의 흔적이 119 에서 조회됨: auth.log 감시의 운영자 sudo 줄 평시 꼴(KST 날짜별 10 ~ 25줄, 보이는 문장에 DROP, department 0, 정답지는 녹화 앞 구간 대비), 접근 로그 감시(평시 날마다 0 ~ 1줄, 본문에 경로), wassvr02 앱 로그 감시(전달 확인, ERROR 평시 0) (§7)
- [x] 핵심 증거가 표본 데이터(트레이스, APM)에만 있지 않다: 이 도메인은 트레이스, APM 이 없고 증거는 로그 감시 전수 (§7)
- [x] 계기 흔적: auth.log 감시의 운영자 DROP TABLE 줄(표 이름). 인공 지연 없음 (§7)
- [x] 정답이 관제 데이터로 낼 수 있는 결론(없는 relation 이름과 변경 줄이 직접 말함), 코드 설계 결함 추론 불필요 (§5)
- [x] 정답지 세 칸이 원칙 6대로(근본 dbsvr01 부서 표, 계기 비움, 부분 두 WAS 와 websvr01) (§5)
- [x] 감지, 피해 판정, RCA 증거 각각 (§6)
- [x] 주입 도구가 데이터에 시나리오 id 를 남기지 않음: 운영자 줄은 표 이름뿐이고, 사본 파일 이름 `department.sql`, 실행기 상태 파일 이름 `tbl-department` 는 중립이며 상태 파일은 119 로 가지 않는다. 실행기 배관 줄은 첫 rsyslog 규칙이 거른다(S 흔적 표 §4-1). run 입력과 인자에 F96 낱말이 없음을 시험이 본다
- [x] 피해 계산(§9-1)과 필수 중단 조건 회피(§9-2, 웹 작업자 150 과 읽기 상한 300초 포함), 모의(§9-3)

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

- S 는 DB 안의 스키마(표 목록, 외래 키)를 수집하지 않는다(DPM 없음). 표가 사라졌다는 사실은 운영자 줄과 거절 문구로만 추론된다.
- change-detect 는 DB 안 변경(DDL)을 원천으로 갖지 않는다. DROP TABLE 은 change-detect 이벤트로 서지 않고 auth.log 감시 줄로만 선다. 서버 로그의 'LOG: statement:' DDL 줄은 감시 패턴 밖이다.
- dbsvr01 PostgreSQL 로그 감시와 wassvr01 앱 로그 감시가 11-30 뒤 119 에 줄을 보내지 않는다(지휘 세션 메모 3 과 같은 관찰). 다만 S 흔적 표 §4 s07-dbwork(11-26)에서 dbsvr01 서버 로그 FATAL 6줄이 로그 감시로 119 에 간 실측이 있고, wassvr02 앱 로그의 평시 줄이 모두 배치 느린 요청 WARN 이며 배치 타이머는 wassvr02 에서만 돈다. 그래서 두 감시의 0줄은 전달 결함보다 평시에 패턴에 맞는 줄이 없어서일 가능성이 크다. 첫 실행에서 확인한다.

## 12. 이번에 바꾼 공용 부분

- `vmdb_lock_executor.py`: 계약 `CONTRACTS["F96-R"]`(기존 계약 블록 뒤, 기존 정답지 코드 위치 43 ~ 116행은 그대로), 새 모드 `table-drop`(파라미터 검사 `check_table_drop`, 운영자 경로 호출), 기존 모드와 파라미터는 그대로. 모듈 머리 설명문은 건드리지 않았다(기존 code_anchor 가 가리키는 줄 위쪽).
- `vmdb_executor_common.py`: `TABLE_DROP_TABLES`, `TABLE_DROP_INDEXES`, `TABLE_PROBE_SECONDS`, `TABLE_DROP_BODY` 를 파일 끝에 더함(기존 본체와 줄 번호는 그대로). 되돌리기에 표의 행이 필요해 바꾸기 전에 사본과 외래 키 목록을 쓰고(prepare, 가드보다 먼저), 상태는 카탈로그(표, 목록의 키와 검증 여부)에서 읽는다. 사본은 표와 키가 모두 돌아온 뒤에만 지운다.
- 시험 `tests/vm_sandbox.py`: 가짜 psql 이 표 있음, 외래 키 목록과 검증 여부, 행 수, DROP, 사본 psql -f, 키 추가와 검증에 답하게 함(맨 앞에 더해 기존 답보다 먼저 맞음, 기존 답은 그대로), psql `-f` 읽기, 가짜 pg_dump. `test_ready_profile_executors.py` `SmsVmExecutorTests` 에 시험 셋: 거절(한가한 시간, 긴 트랜잭션, 빈 표, 짧은 사본과 실패한 pg_dump 는 가드와 로그인 전에 거절)과 운영자 경로 run, 사본 꼴, cleanup, root 되살림, 가드 되살림; cleanup 의 경우들(재부팅으로 가드 파일이 지워진 뒤, 사람이 먼저 되살린 뒤 가드 발동, 표는 돌아왔는데 키가 없는 반쪽 상태, 낡은 사본과 목록이 남은 채 preflight, 카탈로그를 못 읽을 때 가드와 사본 유지); 파라미터 거절과 run 입력에 시나리오 id 없음.
- 러너 코드 변경 없음(기존 관측 쿼리 재사용).

## 13. 검사 기록과 VM 접속

- VM 접속: 없음. 설계 조사는 119 조회(q119-ch.sh, q119-vm.sh)와 저장소, 104 의 로컬 PostgreSQL 16 컨테이너 시험(§4-1)으로 했다. VM 안 DB 조회는 하지 않았다.
- `files-and-checks.md` 의 검사 5개 결과는 아래에 적는다(전용 워크트리, 2026-12-10 KST).

- `python3 -m unittest discover -s scripts/scenarios/tests -q`: 1095 통과(새 시험 셋 포함. 처음 붙인 시험에서 F90-R 파라미터 시험 끝 두 줄이 새 시험 안으로 밀려 들어간 것을 되돌렸고, 가짜 psql 이 세 키를 한 수로 세어 반쪽 상태 시험의 기대를 그 꼴에 맞췄다). 정답지 문구 두 곳(서버 사이 순서 낱말 'then', '그 뒤')을 뺀 뒤 다시 돌려 1095 통과
- `bash scripts/scenarios/test-scenarios.sh`: 통과(개수 핀 164, ready 139, fixed 158)
- `python3 scripts/scenarios/generate-manifests.py --check`: 164 통과
- `python3 scripts/scenarios/compile-plan.py --scenario f96-r-petition-sms-department-table-dropped-on-live-db`: 통과(live_allowed)
- 러너 `uv run pytest tests -q`(옆 폴더 testbed-services 교차 검사 포함): 838 통과, 건너뜀 0

## 14. 잠금 대기 cleanup 결함 수정 (2026-12-10, 사용자 결정, 실행기 동작 변경)

- 결함(감사 `audit-lockwait` 2026-12-10, 평가 13a 첫 차단 항목): 운영자 줄 `sudo -u postgres psql -X -d petition -c "DROP TABLE department CASCADE"` 에는 lock_timeout 이 없다. 앞선 트랜잭션이 표를 쥐고 있으면 이 문장이 ACCESS EXCLUSIVE 를 기다린다. 그동안 run 이 끝나면(운영자 세션 300초 제한, abort, 클라이언트 끊김) 서버 쪽 백엔드는 계속 기다린다(client_connection_check_interval 0). 옛 state 는 카탈로그(to_regclass 와 외래 키 목록)만 보아 "아직 안 바뀜" 으로 읽었다. 그래서 cleanup 이 아무것도 되돌리지 않고 가드를 풀었다(복원 사본 department.sql 과 외래 키 목록까지 지웠다). 앞 트랜잭션이 끝나면 기다리던 문장이 커밋돼 가드도 실행 기록도 없는 장애가 남았다.
- 고친 동작(실행기 동작 변경, F92-R 과 F86-R 의 방식): `vmdb_executor_common.py` 끝의 공용 도우미 `OP_DDL_WAIT_FUNCTIONS` 를 이 모드 본체 앞에 붙이고 본체가 운영자 문장을 `op_ddls` 에 적는다(`DROP TABLE department CASCADE`).
  - state: pg_stat_activity 에 그 문장을 그대로 실행 중이거나 잠금을 기다리는 다른 클라이언트 백엔드(state active)가 있으면 ours 로 답한다(못 읽어도 ours). 그래서 그동안 preflight 와 run 은 거절하고, cleanup 은 가드를 풀지 않고, recovery 는 기다린다.
  - 되돌리기: cleanup 의 root 되돌리기(remove, 재부팅 뒤 정리도 같은 길)와 가드 되돌리기 파일이 모두 먼저 그 백엔드를 pg_terminate_backend 로 끝내고, 0.5초 간격으로 최대 10초 동안 없어진 것을 본 뒤에 카탈로그를 읽고 고친다. 끝난 대기는 되감겨 아무것도 커밋되지 않는다. 10초 뒤에도 남으면 되돌리기가 실패하고(가드 되돌리기도 멈춘다) 가드는 걸린 채로 남는다.
  - 복원 사본과 외래 키 목록은 대기 백엔드가 없고 표와 키 셋이 돌아온 것(state default)을 본 뒤에만 지운다. 가드 되돌리기는 사본을 지우지 않는다.
  - 운영자 되돌리기 줄(hold): 대기 중에는 카탈로그가 설치 그대로라 운영자가 칠 줄이 없다. 운영자 로그인 없이 root 가 끝낸다. 그래서 대기로 끝난 run 의 cleanup 에는 새 운영자 흔적이 없다.
  - preflight 의 긴 트랜잭션 검사: 클라이언트 백엔드만 센다(backend_type = 'client backend', 반 랩어라운드 autovacuum 은 §15 에서 다시 셈). autovacuum 은 ACCESS EXCLUSIVE 요청이 오면 스스로 물러나므로(반 랩어라운드 제외) 막을 대상이 아니고, 로컬에서 98초 autovacuum 이 F90-R 을 헛거절했다(감사 덧붙임 1). 검사 위치는 탐침 뒤 맨 끝으로 옮겨 검사와 운영자 줄 사이 틈을 줄였다(탐침 15초 만큼). §9 의 사람이 할 일(prepare 끝에 한 번 더 재기)은 하지 않았다: 남는 틈(pg_dump 와 운영자 로그인, 약 몇 초)의 대기는 위 되돌리기가 막는다.
- lock_timeout 판단: 두지 않는다. (1) 원본 사례의 운영자는 lock_timeout 없이 문장을 쳤고 설치 기본도 0 이다(원칙 1). (2) 두면 운영자 sudo 줄(auth.log COMMAND=, 원인 흔적, 원칙 4)이 `-c SET lock_timeout ... -c DROP TABLE department CASCADE` 로 바뀌어 정답지 근거 칸, story_ko, 시트 §7 의 운영자 줄 서술을 모두 다시 써야 하고, 기다림이 문턱을 넘으면 "canceling statement due to lock timeout" ERROR 라는 다른 흔적이 생긴다. (3) 남는 빈틈(대기가 세션보다 오래감)은 위 state 와 되돌리기가 막는다. 대신 대기가 300초보다 짧게 끝나면 그동안의 줄 선 멈춤이 장애 앞에 붙어 녹화되는 것은 그대로다(녹화 시각 조건과 검사 위치로 줄인다, 큐 note). 정답지와 운영자 줄을 바꾸지 않으므로 정답지 근거 칸은 고치지 않았다.
- 시험: 저장소 `tests/test_ready_profile_executors.py` `SmsVmExecutorTests.test_s_table_drop_waiting_for_its_locks_is_ended_by_every_take_back`(DDL 대기 중 다섯 경우: 운영자 세션 시간 제한으로 run 실패와 자기 cleanup, abort 뒤 러너 cleanup, 가드 발동, pg_terminate_backend 뒤에도 남는 백엔드로 cleanup 실패와 가드 유지, 대기 중 재부팅), `test_long_transaction_preflights_leave_autovacuum_out`, `test_operator_ddl_take_back_lines_and_names`. `tests/vm_sandbox.py` 의 가짜 psql 이 ddl-blocker 가 있으면 운영자 문장을 클라이언트보다 오래 사는 따로 세션의 백엔드로 기다리게 한다. 기존 정상, 재부팅 뒤, 가드 발동, 낡은 상태 파일 시험은 그대로 통과.
- 재현(실제 PostgreSQL 16.14 docker, 민원 10만 행 시드, 감사 하네스 순서): 고친 실행기 노드 프로그램으로 "arm, 표를 쥔 트랜잭션 40초, 운영자 줄, 운영자 psql SIGHUP" 뒤 cleanup 과 가드 되돌리기를 각각 돌렸다. 두 경우 모두 state ours, 되돌리기가 대기 백엔드를 끝냄, 앞 트랜잭션이 끝난 뒤에도 department 300 행, 검증된 외래 키 셋, 대기 백엔드 없음. 같은 하네스로 정상 경로(운영자 줄, hold 의 운영자 되돌리기, finish 뒤 default), 30초 넘게 열린 클라이언트 트랜잭션의 preflight 거절, 42초째 트랜잭션을 연 autovacuum 이 있는 채로 arm 통과도 확인했다(결과 파일은 리뷰 자료의 임시 경로에 있고 저장소에는 넣지 않는다).
- hold 는 이 수정에서 풀지 않는다(리뷰와 배포 뒤 지휘 세션).

## 15. 리뷰 fix05 권고 반영 (2026-12-11, tb-master 지시, 실행기 동작 변경)

- 대기 문장 판정 범위: `op_ddl_where` 에 `datname = current_database()` 를 더했다. 다른 DB 에서 같은 글자의 문장이 돌아도 세거나 끝내지 않는다.
- preflight 순서: 본체 check 가 `SELECT 1` 바로 뒤에 `op_ddl_refuse_waiting` 을 부른다. 이 변경의 문장이 아직 잠금을 기다리면 "the change is ours: N statements of it still wait for their lock" 로 곧바로 거절한다. 전에는 그 뒤의 읽기(부서 표 행 수 세기)가 대기 중인 ACCESS EXCLUSIVE 요청 뒤에 줄을 서 실행기 호출 상한까지 멈출 수 있었다(리뷰 fix05 실 DB 재현). pg_stat_activity 를 못 읽으면 "cannot read pg_stat_activity" 로 거절한다.
- 긴 트랜잭션 검사 강화(탐침 뒤 맨 끝, 그대로): (1) 반 랩어라운드 autovacuum 은 다시 센다. 보통 autovacuum 과 달리 ACCESS EXCLUSIVE 요청에도 물러나지 않기 때문이다. (2) 30초가 안 됐어도 5초 넘게 열린 트랜잭션이 이 변경이 잠글 표(department, 그리고 department 를 가리키는 외래 키의 표 petition, app_user, stats_dept_monthly)의 잠금을 쥐고 있으면 거절한다("N sessions have held a lock on the change's tables for more than 5 s", 문턱은 `OP_DDL_HOLD_SECONDS`, 기본 5). PostgreSQL 16 은 잠금을 얻은 시각을 주지 않아 트랜잭션이 열린 시간으로 잰다(거절이 늘어나는 쪽이라 안전하다). 평시에 걸리지 않는다는 근거는 설계치다: 앱의 트랜잭션은 1초 안에 끝난다(가장 긴 온라인 문장인 구절 검색이 p95 약 0.15초). 119 로는 실측할 수 없다(PostgreSQL 로그 감시는 ERROR, FATAL 만 보내고 DPM 지표는 커머스 DB 것뿐, 리뷰 fix05b). 헛거절이 나도 주입 전 거절이라 장애는 생기지 않는다. 이 개수를 psql 이 못 읽으면 1 로 세어 거절한다(fail closed, 리뷰 fix05b). 검사와 운영자 줄 사이에 운영자 문장이 기다리게 될 가능성을 줄이는 코드 몫이다(운영자 줄은 그대로).
- `op_ddl_end`: 기다림이 끝난 뒤 한 번 더 본다. `OP_DDL_END_SECONDS` 0 이면 기다리지 않고 terminate 뒤 바로 확인한다(대기 문장이 없으면 성공).
- 시작 시각: controller 에 `start_not_before_kst` 05:00, `start_not_after_kst` 23:39 를 넣었다(운영 메모 4번). 장애 구간(약 14분, max_injection_duration 20분과 run 원격 탐침 여유 1분)이 05:00 ~ 24:00 안에 들어 큐 note 의 01:05 ~ 01:20 과 02:00 ~ 05:00 을 피한다(F97-R 과 같은 창). 실행기는 그 밖의 preflight 와 run 을 거절한다. 러너는 예상 주입 시각이 상한을 넘으면 평시를 시작하지 않고, 하한보다 이르면 1시간 안쪽은 미루고 그보다 멀면 멈춘다.
- 남는 위험(운영자 줄을 바꾸지 않고는 코드로 더 줄이지 못함, 첫 실행에서 본다):
  - 대기 중 앱 요청 지연: 운영자 문장이 잠금을 기다리는 동안 그 표의 다른 문장이 모두 뒤에 줄을 선다(리뷰 재현: 대기 5 ~ 15초 동안 앱 꼴 조회가 4초 제한에 2 ~ 3건 걸림). 위 검사로 기다릴 일을 줄였고, 대기가 길어 운영자 세션이 끝나면 cleanup 이 문장을 끝내고 아무것도 남기지 않는다. 그 실행은 실패(ABORTED)로 끝나 녹화로 쓰이지 않는다.
  - 교착(deadlock): `DROP TABLE department CASCADE` 는 department 의 ACCESS EXCLUSIVE 를 먼저 얻고, 외래 키를 지우려고 참조 표(petition, app_user, stats_dept_monthly)를 요청한다. petition 을 먼저 잡고 department 를 나중에 잡는 문장(조회의 JOIN 이 잠금을 얻는 순간, 또는 petition 을 읽은 뒤 department 를 읽는 여러 문장 트랜잭션)과 엇갈리면 PostgreSQL 이 'deadlock detected' 로 한쪽을 끝낸다(리뷰 로컬 재현 1회, 앱 꼴 JOIN 조회와). 운영자 DROP 쪽이 끝나면 운영자 세션 실패, run 실패, cleanup(바뀐 것 없음)으로 끝나 가드 없는 장애는 남지 않고 녹화로 쓰이지 않는다. 앱 쪽이 끝나면 그 요청 하나가 실패한다. 순서를 정하려면 운영자 줄에 잠금 문장을 더해야 해 원본 사례 꼴과 원인 흔적(sudo 줄)이 바뀐다. 그래서 두지 않고 큐 note 첫 실행 확인(운영자 DROP 이 deadlock detected 로 실패했는지)으로 본다.
- 정답지 근거 칸은 바꾸지 않았다(운영자 줄, 장애 꼴, 관측 길이 그대로).
- 시험(`SmsVmExecutorTests`): `test_operator_ddl_with_an_unreadable_activity_view_stays_the_change`(못 읽으면 state ours, preflight 거절, cleanup 실패와 가드 유지, 읽히면 회복), `test_operator_ddl_that_lands_between_hold_and_finish_is_taken_back`(hold 뒤 커밋되면 finish 가 root 로 되돌림), `test_s_index_drop_of_a_plain_index_waiting_for_its_lock_is_ended`(제약 아닌 색인의 DROP INDEX 대기와 정상 경로), `test_op_ddl_end_with_no_wait_seconds`, `test_long_transaction_preflights_leave_autovacuum_out`(반 랩어라운드, 5초 잠금 보유 거절 추가), DDL 대기 다섯 경우 시험의 preflight 가 아무 표도 읽지 않고 거절함.
- 실 PostgreSQL 16 재현(2026-12-11 KST, 104 docker, 시드 민원 10만): arm 뒤 표를 쥔 트랜잭션 40초 뒤에서 운영자 문장이 기다리고 클라이언트가 끊긴 상태에서, preflight check 가 읽기 전에 약 0.35초 만에 'the change is ours: 1 statements of it still wait for their lock' 으로 거절했고(전에는 읽기가 대기 뒤에 줄을 섰다), cleanup 이 대기 문장을 끝내 앞 트랜잭션이 끝난 뒤에도 department 300 행과 검증된 외래 키 셋이 그대로였다(가드 되돌리기 경로도 같음). 6초째 petition 을 쥔 트랜잭션(30초 미만)이 있으면 check 가 탐침 뒤 '1 sessions have held a lock on the change's tables for more than 5 s' 로 거절했고, 없으면 통과했다.
