---
title: F96-H 설계 시트, SMS 전용 민원 포털에서 운영자의 앱 계정 권한 정합화가 정의에 없던 부서 표 권한을 지움
status: Draft
owner: project
last_reviewed: 2026-12-12
tags:
  - scenario
  - design
  - operator-change
  - civil-petition-sms
summary: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자 sysop 이 앱 계정 petition_app 의 표 권한을 선언된 정의대로 맞추는 정합화(REVOKE ALL ...; GRANT ... 한 명령)를 실행하는데 정의에 부서 표가 빠져, 부서 표를 읽는 접수번호 조회, 부서별 통계, 민원 신청이 권한 없음으로 5xx 가 되는 시나리오. 원본 Inngest 2026-07-16, F96-R 과 같은 증상 다른 원인.
---

# F96-H 설계 시트

- id `F96-H`, slug `f96-h-civil-petition-sms-department-privileges-reconciled-away`, 도메인 `civil-petition-sms`(SMS 테스트베드)
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드, 녹화 대기 큐에 추가(waiting)
- 주입 수단: 기존 실행기 `vmdb.lock` 에 새 모드 `grant-reconcile` 과 첫 계약(기존 모드와 그 파라미터는 그대로). 동반 부하 없음(상주 부하가 피해를 낸다)
- 반복 16(이번 실행 목표: 민원 두 도메인, 이번 반복 도메인 `civil-petition-sms`)
- 평시 기준: 2026-12-09 새 평시(testbed-services 77bb1be, baseline 저점 5 ~ 피크 30 rps + browse 저점 10 ~ 피크 60 rps)
- id 를 F96-H 로 둔 까닭: F96-R(같은 S, 같은 부서 표, 표 삭제)과 사용자 증상(접수번호 조회와 부서별 통계가 바로 5xx)이 같고 원인이 다르다(카탈로그 §1 의 H). 가르는 관측 근거는 §8-1.

## 1. 요약과 비유

SMS 전용 민원 포털은 웹(websvr01), WAS 두 대(wassvr01, wassvr02), DB(dbsvr01) VM 이 한 업무망(192.168.131.0/24)에 있는 전통 3계층이고 SMS 에이전트로만 관제된다(syslog 전달, 라우터, NMS, DPM 없음). 앱은 PostgreSQL 계정 `petition_app` 으로 붙고, 이 계정이 포털 DB 의 표 열 개를 모두 소유한다(`schema.sql:3`). 부서 표 `department`(300행)는 접수번호 조회와 부서별 통계가 JOIN 하고, 민원 표의 외래 키가 가리킨다.

운영자 sysop 이 dbsvr01 에서 앱 계정 권한을 선언된 정의대로 맞추는 정합화를 친다(재구성, 왜 정의에 부서 표가 빠졌는지는 데이터 밖): `sudo -u postgres psql -X -d petition -c 'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM petition_app; GRANT SELECT, INSERT, UPDATE, DELETE ON app_user, batch_run, petition, petition_answer, petition_archive, petition_attachment, petition_history, petition_history_archive, stats_dept_monthly TO petition_app'`. psql 이 두 문장을 한 트랜잭션으로 보내므로 다른 아홉 표는 권한이 끊기는 틈 없이 SELECT, INSERT, UPDATE, DELETE 를 다시 받고, 정의에 없는 department 만 권한이 하나도 남지 않는다. 그 순간부터 PostgreSQL 이 부서 표를 읽는 세 문장(접수번호 조회 JOIN, 부서별 통계 JOIN, 새 민원의 외래 키 검사)을 'permission denied for table department' 로 거절하고, 두 WAS 가 그때마다 'database access failed' ERROR 와 503 을 낸다. 약 10분 뒤 운영자가 `GRANT ALL ON ALL TABLES IN SCHEMA public TO petition_app` 으로 되돌린다.

비유: 출입 권한 명부를 "공식 명단"대로 다시 찍었는데 명단에 부서 안내판 방이 빠져 있었다. 방도 안내판도 그대로인데, 창구 직원이 안내판을 보러 들어갈 수 없어 접수번호로 민원을 찾아 주거나 새 민원을 부서에 배정하는 일이 모두 막힌다. 안내판이 필요 없는 일(내 민원 목록, 검색, 처리)은 그대로 된다.

## 2. 원본 사례

- **Inngest, 2026-07-16**, 공식 블로그 사후 보고 "Root Cause Analysis: July 2026 Service Incidents"(2026-07-23 게시, https://www.inngest.com/blog/2026-07-23-incident-rca-july-2026). 보고의 네 사고 가운데 셋째 사고(7월 16일 둘째) "delayed execution metrics"(15:45 ~ 19:05 UTC). 이번에 자료 문서 `ref-real-world-incidents.md` M1 에 더했다(출처가 말한 사실만).
  - 원인은 보고가 "infrastructure configuration drift" 라 부른다. 지표 토픽과 그 접근 권한이 선언형 정의가 끝나기 전에 운영에 먼저 올라가 있었다.
  - 원문: "During maintenance to prepare the cluster for upcoming capacity work, broker resources were reconciled from those definitions, which unintentionally removed the not-yet-declared permissions."
  - 지표 발행이 곧바로 권한 오류로 실패했다("began failing with authorization errors immediately afterward"). 대시보드에 실행, 처리량 지표가 보이지 않았고, 함수 실행, 스케줄링, 실행 상태는 영향이 없었다.
  - 이 경로에 경보가 없어 바로 탐지되지 않았고 17:44 사고로 선언. 17:55 토픽과 접근 권한 정의를 다시 적용하고 영향받은 서비스를 다시 띄워 회복. 잃은 지표는 채우지 않음. 재발 방지로 선언형 정의 마무리, CI 드리프트 검사, 발행 오류 경보.
  - 보고는 정합화 도구와 실행한 사람을 밝히지 않는다.
- **같은 원본을 쓰는 시나리오는 없다.** 같은 보고(Inngest 2026-07-16, 07-23)는 `~/dev/testbed-ops/rejected-candidates.md` 2026-10-12 줄 두 곳에 있다. 하나는 다른 사고(릴리스가 새 토픽 확인을 기동 의존으로 더함)이고, 다른 하나가 이 사고의 쿠버네티스 판("선언 안 된 권한을 회수한 정합화")이다. 그 판을 버린 까닭은 구조 벽이었다: food 는 네 서비스가 한 계정이고 MySQL 권한이 DB 단위라 회수가 다음 USE 전까지 안 먹고, commerce 앱은 슈퍼유저, banking 앱은 Oracle 표 소유자라 회수할 수 없고, Kafka 에 인가기가 없다. 민원 포털 PostgreSQL 은 표 주인 계정의 권한도 REVOKE 로 지울 수 있고 다음 문장부터 바로 먹는 것을 로컬 시험으로 확인했다(§4-1). 그래서 같은 생각을 다시 내는 것이 아니라 그 벽이 없는 자리에서 처음 짓는 재구성이다.
- 원본과 재구성의 증상 성격 차이(지휘 세션 메모 8): 원본에서 실패한 것은 비동기 지표 발행이고 고객이 본 것은 빈 대시보드다. 재구성에서는 포털 요청(조회, 통계, 신청)이 동기로 실패한다. 고리(정의로 정합화 → 정의에 없던 권한 사라짐 → 그 권한을 쓰는 경로만 즉시 권한 오류 → 정의와 권한을 다시 적용해 회복)는 같다.

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | 용량 작업을 앞둔 유지보수에서 브로커 자원을 선언형 정의로 정합화 | 운영자가 dbsvr01 에서 앱 계정 표 권한을 선언된 정의대로 정합화(REVOKE ALL ...; GRANT ... 한 명령) |
| 원인이 된 결함 | 운영에 먼저 올라간 지표 토픽 접근 권한이 정의에 아직 없었음 | 정의의 표 목록에 부서 표 department 가 없음(재구성, 까닭은 데이터 밖) |
| 전파 경로 | 지표 발행 경로가 권한을 잃어 권한 오류 | 부서 표를 읽는 세 문장(조회 JOIN, 통계 JOIN, 새 민원 외래 키 검사)이 권한 없음으로 거절 → 두 WAS 503 → 웹 서버가 503 전달 |
| 사용자 증상 | 대시보드에 실행, 처리량 지표가 보이지 않음. 다른 기능은 정상 | 접수번호 조회, 부서별 통계, 민원 신청이 바로 5xx. 목록, 검색, 담당자 처리, 로그인은 정상 |
| 탐지된 경로 | 이 경로 경보가 없어 늦게 탐지, 17:44 사고 선언 | (관제 데이터) 접근 로그 5xx, 앱 로그와 PostgreSQL 로그의 권한 없음 ERROR, auth.log 의 운영자 sudo 줄 |
| 완화와 복구 | 정의와 접근 권한을 다시 적용하고 서비스를 다시 띄움 | 운영자가 `GRANT ALL ON ALL TABLES IN SCHEMA public TO petition_app`(재시작 없음. PostgreSQL 은 권한을 문장 실행 때 검사) |

재구성이 고른 것(원본이 말하지 않음): 빠진 대상이 부서 표인 것, 정합화를 운영자가 psql 로 친 것(원본은 도구 미상), 정의가 SELECT, INSERT, UPDATE, DELETE 네 권한인 것.

## 3. 숫자 근거 (2026-12-12, `scenario-stats.py`, 정식 + 후보)

- 서비스: civil-petition 24(민원 T + S 한 몫) → 25, commerce 40, core-banking 39, food-delivery 39(합 142 → 143). 이번 실행은 사용자 요청으로 민원 두 도메인만 만든다(이번 반복 S).
- 묶음: 이 후보는 G(설정 오배포, 변경 계기 예). G 20 → 21(143 중 14.7%), 상한 20% 아래. A 13, P 18, J 21, D 19 와 비슷한 크기이고 0인 묶음(H, I, M 등)은 S 에서 피해와 관측을 함께 세울 후보가 없었다(§3-2).
- 정답 위치: DB 계정 5 → 6(4.2%). 장부 §2-1 정의가 "DB 서버의 특정 접속 계정(잠김, 비밀번호 불일치, 권한 회수)" 로 권한 회수를 이미 담는다. S 의 기존 후보, 정식 정답은 DB 인스턴스(F87-R, F98-R), DB 테이블(F81-R, F88-R, F90-R, F92-R, F96-R), 노드(F80-P), 민원 포털 앱(F84-R), 민원 웹 서버(F94-R)이고 DB 계정은 S 에 처음이다.
- 결제 경로 합계 14(9%), 해당 없음.
- 왜 이 후보인가: (1) 민원 두 테스트베드에 권한 오류 꼴이 하나도 없다. (2) F96-R 과 같은 증상 다른 원인이라 관제 AI 가 "부서 표 오류 + dbsvr01 운영자 psql = 표 삭제" 로 외워 찍으면 틀린다(오류 문구, 신청 실패 여부, 운영자 문장으로만 갈린다). (3) 실패가 기다림 없이 즉시라 필수 중단 위험이 없고, 피해가 비율이라 시작 창 가장 한가한 시각에도 확실하다(§9).

### 3-1. 단순 규칙 적중률

`python3 ~/.claude/skills/testbed-scenario-create/scripts/scenario-stats.py . --candidate F96-H`(정답지와 장부 행을 쓴 뒤, 2026-12-12 KST 07:40):

- 판정 **통과**. 세트 구성(장부 묶음) 변경 원인 23/38(60.5%) → 24/39(61.5%), 하한 30% 위.
- 규칙 1, 2, 6: 적중률 7.9% → 7.7%, 정밀 33.3% → 33.3%(미끼와 함께 30.0%). 규칙 5: 44.7% → 46.2%(정밀 같음). 규칙 3, 4: 0. 띠 정밀 상한 75% 안. 조건부 통과 조건과 권고 없음.

### 3-2. 후보 목록과 버린 이유 (3단계 넓게 뽑기)

실제 기전 × 부품으로 먼저 적고(서로 다른 부품: dbsvr01 PostgreSQL, dbsvr01 OS 와 망, wassvr Tomcat 과 JVM, websvr01 Apache, WAS 야간 배치, 부하기, VM 망), 버릴 사유(원칙 1 ~ 9, 상한, 판정 차단, 같은 주입, 필수 중단)만으로 걸렀다.

| # | 후보 | 원본 | 부품 | 결과와 까닭 |
|---|---|---|---|---|
| 1 | 앱 계정 표 권한 정합화에서 부서 표가 빠짐(이 시트) | Inngest 2026-07-16 | dbsvr01 PostgreSQL 계정 권한 | 채택. G 21(14.7%), DB 계정 6, 판정 통과 |
| 2 | 구성 관리가 DB 서버 호스트 방화벽에 5432 거절 규칙을 내려 WAS 연결이 모두 거절(`vmhost.firewall`) | GitLab.com 2019-11-28(DB 노드 run list 에 iptables cookbook, infrastructure#8528) | dbsvr01 OS 방화벽 | 버림(원칙 4): 실행기가 root 로 넣어 운영자 줄이 없고, 커널 기록 줄 접두가 S syslog 감시 패턴(error, failed, warn 낱말)에 맞지 않아 계기 흔적이 119 에 닿지 않는다. 기전은 F72-R, F72-P 와도 같다 |
| 3 | wassvr02 송신 방화벽이 DB 포트를 빠뜨림(F87-R 과 같은 증상) | Harness 2024-09-01 | wassvr02 OS 방화벽 | 버림(원칙 4): 2 와 같은 까닭. 같은 원본은 F72-R, F71-H 가 쓴다 |
| 4 | PostgreSQL statement_timeout 을 단위 착오로 낮춤(느린 구절 검색만 취소) | 찾지 못함(웹 검색 1회) | dbsvr01 PostgreSQL 설정 | 버림(원칙 1): 공식 사후 보고 없음 |
| 5 | 분석 담당의 무거운 읽기 세션 16개(`vmdb.workload`)가 DB CPU 를 다툼 | Fly.io 2026-04-23, GitLab 2025-10-07 | dbsvr01 PostgreSQL CPU | 버림(원칙 9): 4 vCPU 에서 앱 백엔드도 같은 몫을 받아 무거운 구절 검색이 약 5배 느려질 뿐, 필요한 풀 연결이 수 개라 80 에 닿지 않아 5xx 와 3초 넘는 느린 요청이 서지 않는다 |
| 6 | 같은 여정의 동반 부하 몰림(`vmload.north_south`, F07 의 R) | 진입 트래픽 폭주 | 부하기, 웹, DB | 버림(원칙 9): 동반 k6 는 baseline 여정만(READ_TARGET_RPS 0, 가벼운 문장, p95 약 6 ~ 8ms) 상한 120 rps 를 더해 DB, Apache 가 차지 않는다 |
| 7 | /etc/default/tomcat10 의 JVM 힙을 줄이는 설정 배포 | 찾지 못함(웹 검색 1회) | wassvr Tomcat JVM | 버림(원칙 1). 같은 파일의 F99-R(JAVA_HOME)은 폐기됐다 |
| 8 | 보관 배치 보존 건수 상한을 자릿수 착오로 낮춤 | Logto 2023-12-17(보존 작업이 운영 이미지를 지움) | WAS 야간 배치 | 버림(원칙 3, 9): 피해가 조회 404 와 조용한 목록 축소라 119 로그 감시(5xx, ERROR 패턴)에 남지 않고, 배치는 02:00 ~ 05:00 창에서만 돈다 |
| 9 | S DB 서버 NIC 패킷 손실(`vmlink.qdisc`) | Magic Pages 2026-10-20 | VM 망 | 보류(사람 검토 필요): 66 도우미의 탭 표(HV_LINKS)가 T 만 담아 도우미 변경이 필요 |
| 10 | Tomcat server.xml maxThreads 축소 | 찾지 못함 | wassvr Tomcat | 버림(원칙 9, 1): 피크에도 WAS 당 동시 요청이 몇 개라 터무니없는 값이 아니면 피해가 없다 |
| 11 | Apache MaxRequestWorkers 축소 | 찾지 못함 | websvr01 Apache | 버림(원칙 9, 1): 10 과 같은 계산(평균 응답 약 40ms, 피크 90 rps 에 동시 약 4) |
| 12 | PostgreSQL max_connections 축소 뒤 재시작 | Resend 2026-02-15(풀 상한 과다로 DB 연결 한도 고갈) | dbsvr01 PostgreSQL 설정 | 버림(원칙 9, 7): 풀이 수요만큼만 다시 열어 어느 WAS 가 굶을지 무작위이고 피해가 부하에 따라 들쭉날쭉(같은 원본 쿠버네티스 판이 같은 벽으로 버려짐) |
| 13 | WAS 서버의 메모리 작업이 java 를 OOM 으로 죽임(`vmhost.stress` memprocs) | Wikimedia 2017-07-28 | wassvr OS 메모리 | 버림(원칙 9): 한 대가 죽으면 연결 거부라 균형기가 다른 WAS 로 넘겨 피해가 흡수된다 |

이번 실행의 폐기, 막힘 기록(F91-R, F93-R, F99-R)과 장부 §4-1, §5 의 같은 원본, 같은 주입은 위 목록에 없다.

## 4. 인과 사슬 (코드와 인프라 위치)

| 단계 | 위치 |
|---|---|
| 표의 주인이 앱 계정 | `civil-petition/db/schema.sql:3`("표의 주인은 앱 계정이다"), 설치 단계 `deploy/steps/db.sh:43`(DB 주인 petition_app) |
| 권한을 잃는 표 | `civil-petition/db/schema.sql:7-11`(department) |
| 신청의 외래 키 검사 | `civil-petition/db/schema.sql:29`(petition.dept_id REFERENCES department). PostgreSQL 의 외래 키 검사(`SELECT 1 FROM ONLY "public"."department" x WHERE ... FOR KEY SHARE OF x`)는 부모 표 주인 권한으로 돈다(§4-1 의 CONTEXT 줄) |
| 신청 | `PetitionRepository.java:29-36`(create, @Transactional, 민원 INSERT 에 dept_id) |
| 조회 | `PetitionRepository.java:48-52`(findByReceipt, JOIN department d) |
| 통계 | `PetitionRepository.java:103-108`(departmentStats, JOIN department d) |
| 503 과 ERROR | `ApiExceptionHandler.java:23-26`(DataAccessException → log.error 'database access failed', SERVICE_UNAVAILABLE) |
| 부하기 | `civil-petition/loadgen/script.js:169-184`(submit, 401 에만 다시 로그인), `:186-192`(lookup) |
| 감시 패턴 | `civil-petition/deploy/monitoring/log-monitors.json:23-26`(auth-log warn 'sudo:.*COMMAND'), `:32-35`(apache-access 5xx), `:54-58`(app-log ' ERROR |Exception'), `:73-80`(postgresql '.*ERROR.*') |
| 주입 | `scripts/scenarios/profiles/vmdb_lock_executor.py:143-151`(CONTRACTS F96-H), `vmdb_executor_common.py:1340-1343`(declared, reconcile, restore 문장), `:1385-1387`(op_apply_script) |

### 4-1. 로컬 PostgreSQL 16 시험 (2026-12-12 KST 07:1x ~ 07:3x, 104, docker postgres:16-alpine, 메모리 512m)

입력과 결과 파일: `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/d17/`(t1.sql, t2.sql, t2.out, tb.sh, tb.out). 저장소 `schema.sql` 을 그대로 `psql -v app_user=petition_app` 로 적용(표 주인 petition_app), 부서 300행, 시민과 담당자 각 1, 민원 1.

1. 변경 전 `has_table_privilege` 일곱 권한이 모든 표에서 참(주인, ACL 빈칸).
2. 운영자 문장 한 줄(`REVOKE ALL ...; GRANT SELECT, INSERT, UPDATE, DELETE ON <아홉 표> TO petition_app`): REVOKE, GRANT. department 만 SELECT 거짓, 나머지 아홉은 참.
3. petition_app 으로: 로그인 SELECT(app_user) 성공, 민원 INSERT 는 `ERROR: permission denied for table department` + `CONTEXT: SQL statement "SELECT 1 FROM ONLY "public"."department" x WHERE "dept_id" OPERATOR(pg_catalog.=) $1 FOR KEY SHARE OF x"`, 조회 JOIN 과 없는 번호 조회 둘 다 같은 오류, 내 목록, 공개 검색, 담당자 함, 담당자 처리(SELECT ... FOR UPDATE, UPDATE status, 이력 INSERT, 답변 INSERT ON CONFLICT) 성공, 통계 JOIN 오류, 야간 통계 배치 꼴 INSERT(stats_dept_monthly) 오류.
4. 되돌리기 `GRANT ALL ON ALL TABLES IN SCHEMA public TO petition_app`: 일곱 권한 모두 참, 조회와 신청 성공. ACL 은 `petition_app=arwdDxt/petition_app`(빈칸이던 기본값과 같은 권한을 적어 둔 꼴, 동작 같음).
5. 잠금: department 를 ACCESS SHARE 로, 또 ROW EXCLUSIVE 로 쥔 트랜잭션(4초) 뒤에서 `SET lock_timeout='2s'; REVOKE ...; GRANT ...` 와 `GRANT ...` 가 0.1초에 끝남(기다리지 않음).
6. 실행기 문장 그대로(tb.sh): 표 목록 질의가 열 개 이름 그대로, 빠진 권한 수 0 → 34(department 일곱 + 다른 아홉의 TRUNCATE, REFERENCES, TRIGGER 셋씩) → GRANT ALL 뒤 0.

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): dbsvr01 서버 대상(ef2e9ef9-936c-4a8e-afc8-b4e1a19b715d). 결함은 그 서버 PostgreSQL 의 앱 계정 petition_app 의 표 권한이다(정답 위치 DB 계정). S 에는 DB 대상이 없어 서버 대상으로 적는다(F81-R, F88-R, F90-R, F96-R 과 같음).
- 계기: 같은 곳(운영자의 정합화 명령)이라 `trigger_target_id` 는 비운다.
- 정답 층위: 원본처럼 "정합화가 정의에 없던 권한을 지움". 왜 정의에 빠졌는지는 요구하지 않는다(beyond_data).
- 부분 점수: wassvr01, wassvr02(오류를 낸 WAS)와 그 앱 로그 감시, websvr01(5xx 를 전달한 웹 서버).
- accept 에 dbsvr01 auth.log 감시(fb2b26aa)와 PostgreSQL 로그 감시(0fb375aa)를 둔다(원인 줄이 오는 감시 대상).
- 원칙 6: 앱 문장과 요청은 정당하고, 거절한 PostgreSQL, 오류를 낸 WAS 와 웹 서버는 피해자다.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 기대 |
|---|---|---|
| 감지(기대, 합격 조건 아님) | websvr01 접근 로그 5xx 급증, 두 WAS 앱 로그 ERROR 급증, PostgreSQL 로그 ERROR 급증 | 이벤트, 군집, 인시던트가 생길 것으로 기대 |
| 피해 판정(러너) | 상주 부하 `lookup_nonok_rate`(조회 비정상 비율) ≥ 0.5 3틱 | 설계 예상 1.0 |
| RCA | §7 의 길 | auth.log 운영자 줄 + 권한 없음 오류 문구 + 실패 경로 모양 + DB 자원 평시 |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

| 단계 | 표, 칸, 대상 | 평시(119 실조회, 2026-12-12 KST 07:3x) | 장애 때 |
|---|---|---|---|
| 1. 사용자 증상 | `lucida_logs_local` target_id d4394f56(websvr01 접근 로그, ERROR=5xx 줄) | 11-30 ~ 12-12 의 KST 날짜별 ERROR 0 ~ 12(녹화일 제외). 12-10 S 녹화 때 받은 시각 기준 분당 최대 약 4,366줄 전달 | 조회, 통계, 신청 경로 5xx 가 이어짐 |
| 2. 어느 계층 | target_id c97d51e4(wassvr02 앱 로그), d2063720(wassvr01 앱 로그) ERROR | 평시 WARN 만 날마다 1 ~ 4(야간 배치 느린 요청), ERROR 0. 12-10, 12-11 S 녹화에서 두 감시 모두 ERROR 전달(예: 12-11 F88-R 녹화 c97d51e4 2,926, d2063720 1,527), 분당 최대 약 838 | 'database access failed: org.postgresql.util.PSQLException: ERROR: permission denied for table department' |
| 3. DB 쪽 | target_id 0fb375aa(dbsvr01 PostgreSQL 로그) ERROR | 평시 0. 12-11(KST) 녹화에서 FATAL 21,212, ERROR 1,484 전달, 분당 최대 약 2,128 | 'petition_app@petition ERROR: permission denied for table department' |
| 4. 원인 | target_id fb2b26aa(dbsvr01 auth.log), WARN 'sudo:.*COMMAND' | KST 날짜별 187 ~ 257줄(12-01 ~ 12-11), sudo COMMAND 8 ~ 44, psql 줄 12-08 5, 12-09 11, 12-11 3, 11-30 ~ 12-12 에 GRANT 나 REVOKE 를 담은 줄 0. 운영자 줄 꼴 예(12-11 F88-R): `dbsvr01 sudo:    sysop : TTY=pts/0 ; PWD=/home/sysop ; USER=postgres ; COMMAND=/usr/bin/psql -X -d petition -c '...'` | REVOKE ALL ... FROM petition_app; GRANT ... TO petition_app(표 목록에 department 없음)을 담은 줄 하나, cleanup 의 GRANT ALL 줄 하나 |
| 5. DB 가 멀쩡한가 | `host_connections`(dbsvr01, local_port 5432), VM `sms.cpu.utilization`(target 1b3e4ab0), `process_snapshot`(postgres) | 5432 연결 192.168.131.21, .22 에서 표본마다 4 ~ 5(KST 0 ~ 13시), 피크 시간대 최대 6 ~ 9(12-11 ~ 12 시간별 분위). CPU 시간 평균 12-11 KST 05시 약 5.3%, 07시 약 7.1%, 09시 약 11%, 16시 약 26% | 연결 수가 풀 상한 쪽으로 늘지 않음, postmaster pid 같음, CPU 포화 없음(실패한 조회와 신청이 DB 일을 덜어 조금 낮아질 수 있다) |

이 데이터만으로 SRE 는 "포털 조회, 통계, 신청 5xx → 두 WAS 가 부서 표 권한 없음 → DB 는 살아 있고 연결도 됨 → 같은 시각 dbsvr01 에서 운영자가 앱 계정 권한을 다시 매기며 GRANT 목록에 department 를 빠뜨림" 까지 닿는다. 표본 데이터(트레이스, APM)는 이 도메인에 없고 쓰지 않는다.

## 8. 감별

### 8-1. 같은 증상의 다른 원인과 가르기

| 비슷한 꼴 | 가르는 관측 |
|---|---|
| F96-R 부서 표 삭제(같은 S, 같은 표) | 오류가 'relation "department" does not exist' 가 아니라 'permission denied for table department'. 신청 경로 5xx 가 이어진다(F96-R 은 외래 키도 사라져 신청이 됨). 운영자 줄이 DROP TABLE 이 아니라 REVOKE/GRANT |
| F90-R 열 이름 변경 | 오류가 없는 열이 아님, 부서별 통계도 실패, 운영자 줄이 RENAME COLUMN 이 아님 |
| F88-R, F88-P 키 생성기 되돌림, F38-P 읽기 전용 | 오류가 기본 키 중복이나 read-only 가 아님, 담당자 처리 쓰기는 되고 조회 읽기가 실패 |
| F87-R pg_hba, F98-R 인증서, F80-P OOM, F84-R 데이터소스 | 연결 거부, 로그인 거절, postgres 재시작 흔적이 없음. 5432 연결이 그대로이고 실패 경로가 부서 표를 읽는 셋뿐 |
| F81-R 색인 삭제, F92-R 잠금 대기열 | 'Pool empty' 나 기다림이 없고 DB CPU 와 연결 수가 평시 대역 |
| F89-R 계정 로그인 불가(T) | 로그인과 나머지 경로가 됨(계정은 살아 있고 표 하나 권한만 없음) |

### 8-2. 정답지 감별(must_support, must_rule_out, contrast_with)

- must_support 다섯: 운영자 줄, 접근 로그 실패 경로 모양, 두 WAS 앱 로그의 권한 없음 ERROR, PostgreSQL 로그 감시의 권한 없음 ERROR, DB 자원과 연결 평시 대역. 모두 방향과 조건으로 썼다(정확한 값, 상태코드 글자, 감시 사이 순서 없음). 앱 로그 줄은 분당 전달 상한 때문에 cleanup 뒤에도 얼마간 올 수 있다고 적었다.
- must_rule_out 여섯: DB 다운, 연결, 인증 거부 / 부서 표 삭제 / 열 이름, 키 생성기, 읽기 전용 / 색인, 느린 질의, 잠금 / WAS 배포와 미끼 / 부하 급증.
- contrast_with: F96-R, F89-R, F38-P, F54-R, F90-R, F87-R.

### 8-3. 미끼와 "운영자 변경 줄 = 정답" 지름길

미끼는 websvr01 설정 다시 적용과 WAS WAR 재배포다. WAS 재시작 순간에 짧은 5xx 와 연결 실패 줄이 날 수 있어 must_support 2 는 "대부분의 경로" 와 "이어지지 않는다" 로 썼다. 운영자 줄이 여럿이어도 정답은 "권한 없음 오류의 표 이름과 GRANT 목록에서 빠진 표가 같다" 로 맞춘다. 두 WAS 가 같은 꼴로 실패하므로 한 WAS 미끼가 원인이 될 수 없다.

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유: 문장이 읽는 표의 권한이 없다

자원이 차는 것이 아니라 "길이 막힌다": PostgreSQL 이 문장을 실행할 때마다 권한을 검사해(준비된 문장 포함) 부서 표를 읽는 문장을 거절한다. 실패는 몇 ms 이고 피해는 비율이다.

실패 요청 비율(새 평시 여정 비중): baseline 의 조회 30% + 통계 6% + 신청 8% = 44%, browse 의 조회 45% + 통계 5% = 50%. 실패 요청 초당 F(h) = 0.44 x B(h) + 0.5 x R(h), B(h) = 5 + 25 x p(h), R(h) = 10 + 50 x p(h), p 는 `loadgen/entrypoint.sh` 의 diurnal_pct.

| 부하 시각 값 | p | 합계 rps | 실패 초당 | 30초 창 조회 수 |
|---|---|---|---|---|
| 4시(저점) | 0 | 15 | 7.2 | 약 180 |
| 5시 | 0.02 | 16.5 | 7.9 | 약 198 |
| 7시 | 0.15 | 26.25 | 12.6 | 약 304 |
| 9시 | 0.37 | 42.75 | 20.5 | 약 513 |
| 16시(피크) | 1.0 | 90 | 43.2 | 약 1,080 |

어느 시각에도 조회 비정상 비율은 약 1.0(없는 번호 조회도 SELECT 가 먼저 거절돼 503)이고 문턱 0.5 와 멀다.

### 9-2. 러너 필수 중단과 시작 시각 창

- 필수 중단(entry_status 0 이 2틱): entry_status 는 마지막 민원 신청 상태다. 신청은 503 으로 바로 끝나 0(10초 무응답)이 아니다. GRANT, REVOKE 는 표 잠금을 잡지 않아 대기열이 없고, 실패 요청은 몇 ms 라 websvr01 웹 작업자 150 을 쥐지 않는다(Apache 읽기 상한 300초에 걸리는 꼴 아님). 부하 크기와 무관하게 중단 확률은 평시와 같다.
- 시작 시각 창 KST 05:00 ~ 10:00(`start_not_before_kst`, `start_not_after_kst`, 실행기가 창 밖 preflight, run 을 종료 3 으로 거절):
  - 01:05 ~ 01:20 통계 배치(stats_dept_monthly INSERT 의 부서 외래 키 검사가 권한 없음으로 실패, §4-1), 02:00 ~ 05:00 야간 보관 배치와 03:30 백업을 피한다.
  - 로그 감시 전달 꼬리: 실패 하나에 앱 로그 감시 줄 k(12-11 F88-R 녹화에서 3: ERROR 줄, 예외 줄, Caused by 줄. 12-10 연결 거부 꼴은 4)이고 앱 로그 감시는 받은 시각 기준 분당 약 838 에서 막혔다(12-10 S 녹화, 접근 로그 끝 뒤 12 ~ 24분 꼬리). 장애 길이 T 약 11.5분(settle 30초 + min_hold 10분 + cleanup 약 1분)에서 WAS 당 분당 줄 = F x 30 x k, 꼬리 = max(0, WAS 당 분당 줄 - 838) x T / 838.

| 부하 시각 값 | WAS 당 분당 줄(k=3) | 꼬리(k=3) | 꼬리(k=4) |
|---|---|---|---|
| 5시 | 약 711 | 0 | 약 1분 |
| 7시 | 약 1,134 | 약 4분 | 약 10분 |
| 9시 | 약 1,845 | 약 14분 | 약 22분 |
| 10시 | 약 2,268 | 약 20분 | 약 30분 |
| 16시(피크) | 약 3,888 | 약 42분 | 약 60분 |

  창 끝 10:00 에 시작해도 장애는 10:20 전에 끝나고 그 사이 부하기 반복은 9시 값이다(반복 시작 약 xx:39, S 는 host_connections 추정. 부하기가 다시 시작되면 바뀌니 그날 값을 본다). 그래서 꼬리가 식힘 30분 안에 든다. 접근 로그 감시(분당 약 4,366)와 PostgreSQL 로그 감시(분당 약 2,128 이상)는 창 안 실패 초당 20.5(분당 약 1,230)에 걸리지 않는다.
  2026-12-21 정정(위상 실측): ld-01(a99fc84) OOM 고침 뒤 부하기 저널 'starting 1h k6 run' 실측: T(civil-petition) 12-21 15:41:18, 16:41:18, 17:41:19 KST, S(civil-petition-sms) 15:41:16, 16:41:16, 17:41:17 KST. 반복마다 0~1초씩 늦어진다. 고정값으로 둔다(tb-master). F96-H 는 S 라 반복 시작은 xx:41:16 이다(위 119 추정 xx:39 대신). 창 끝 10:00 + 20분 = 10:20 은 10시 값 반복 10:41:16 앞이라 결론은 같다.
  - 운영 하네스 표시(ops-06 의 `receive_tail_log_monitors`, `loadgen_restart_sensitive_recovery`): 요청마다 앱 로그 감시(d2063720, c97d51e4)와 접근 로그, PostgreSQL 로그 감시에 줄을 남기는 꼴이라 표시 대상 후보다. 위 계산으로 창 안에서는 꼬리가 식힘 안이다. k6 반복 시작의 setup 은 공개 검색(부서 표를 읽지 않음)이라 이 장애에 걸리지 않아 `lookups-recovered` 가 반복 시작에 민감하지 않다. 표시는 ops-06 이 정한다.
- 새벽 창 경합: F81-R(05:40 ~), F86-R, F92-R 이 05:10 ~ 07:20 을 쓰지만 이 시나리오는 07:20 ~ 10:00 도 쓸 수 있어 경합이 덜하다.

### 9-3. 판정과 강도

- 설계 강도 하나(approved-fixed-f96-h): 정합화 한 줄, 10분 유지(min_hold 10m, timeout 15m, max_injection_duration 20m).
- preflight(실행기): 계정 있음, 스키마 표가 정의가 아는 열 개와 같음, 계정이 모든 표의 일곱 권한을 가짐, 접수번호 조회 idx_scan 분당 60 이상(15초). 창 안 가장 한가한 5시 값에서 조회 초당 약 6.6(분당 약 396)이라 부하가 끊겼을 때만 거절한다. 러너 preflight 와 arm 의 두 번 측정 모두 같은 문턱이라 통과율은 사실상 1이다.
- 성공: `lookup_nonok_rate` ≥ 0.5, 3틱. 배제: `achieved_rps` < 2.0, 2틱. 중단: `entry_status` = 0, 2틱. 회복: target_health 200, entry_status 200, `submit_nonok_rate` < 0.1, `lookup_nonok_rate` < 0.1(2틱, timeout 10m).

### 9-4. 첫 실행 확인 항목 (아직 실측 없음)

1. dbsvr01 auth.log 감시의 운영자 sudo psql 줄 꼴(REVOKE 와 GRANT 가 한 줄, 따옴표 꼴, GRANT 목록에 department 없음)과 cleanup 의 GRANT ALL 줄.
2. PostgreSQL 로그 감시의 'permission denied for table department' ERROR 가 실패마다 한 줄인지(CONTEXT, STATEMENT 줄은 패턴 밖).
3. 두 WAS 앱 로그 ERROR 문구(Spring 이 SQLState 42501 을 어떤 DataAccessException 으로 바꾸는지)와 실패 하나에 감시 줄 수, cleanup 뒤 꼬리 길이.
4. 접근 로그 5xx 가 조회, 통계, 신청 경로에 몰리고 목록, 검색, 담당자, 로그인 경로에 이어지지 않는지.
5. 조회와 신청 비정상 비율이 장애 중 1.0 근처인지, cleanup 뒤 다음 요청부터 200 인지, 빠진 권한 0.

첫 녹화 결과(2026-12-26, F96-H-run-d1f543d5, 검증 `~/dev/testbed-ops/verifications/2026-12-26-0557-F96-H-run-d1f543d5.md`, 정식 승격 때 기록): 1번 운영자 sudo 줄은 `COMMAND=/usr/bin/psql -X -d petition -c 'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM petition_app; GRANT SELECT, INSERT, UPDATE, DELETE ON <아홉 표> TO petition_app'`(한 줄, 작은따옴표, `USER=postgres`, TTY 있음, GRANT 목록에 department 없음)로 와서 §1, 정답지 description 과 injection_summary, 실행 매트릭스 행의 큰따옴표 표기를 작은따옴표로 맞췄다. cleanup 의 GRANT ALL 줄도 왔다. 2번 PostgreSQL 로그 감시는 실패마다 ERROR 한 줄(CONTEXT, STATEMENT 줄 없음). 3번 Spring 은 SQLState 42501 을 BadSqlGrammarException 으로 바꾸고, 앱 로그 감시는 실패마다 세 줄(머리 줄 'database access failed: org.postgresql.util.PSQLException: ERROR: permission denied for table department', BadSqlGrammarException 줄, Caused by 줄), WAS 당 분당 약 650줄로 밀림 없음, cleanup 뒤 꼬리 약 1분. 4번 503 은 조회, 부서 통계, 신청 세 경로뿐(다른 경로 5xx 0). 5번 조회와 신청 비정상 비율 1.0, 되돌림 뒤 다음 요청부터 200, 빠진 권한 0 은 cleanup 과 회복 succeeded 로 간접 확인. 셈: 웹 503, PG ERROR, Tomcat 503 합, WAS 머리 줄 합이 모두 4,284(15 rps, 597초)

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(Inngest 2026-07-16, 공식 RCA 링크)와 요소별 대응표, 기전이 같다(§2). 증상 성격 차이(비동기 지표 → 동기 요청)를 적었다 (원칙 1)
- [x] 장부를 갱신했다(§4-1 행, §6 기록). 묶음 G 21(14.7%), 정답 위치 DB 계정 6(4.2%), 결제 경로 해당 없음, 서비스 민원 25, 판정 통과 (원칙 2)
- [x] 근본 원인 위치가 인프라 지점(dbsvr01 PostgreSQL 앱 계정 권한)과 코드 위치로 확인됐다(§4) (G1)
- [x] 근본 원인 흔적의 표와 칸을 119 실데이터로 조회했다(§7, auth.log 감시와 PostgreSQL, 앱 로그 감시 전달 실측) (원칙 3)
- [x] 핵심 증거가 표본 데이터에 있지 않다(로그 감시 전수, 연결 표본, 지표) (원칙 3)
- [x] 계기의 흔적: 운영자 sudo COMMAND 줄(auth.log 감시 WARN)이 문장을 그대로 싣는다. 인공 지연 없음 (원칙 4)
- [x] 정답은 관제 데이터로 낼 수 있는 결론이다(권한 없음 문구 + 운영자 줄). 왜 정의에서 빠졌는지는 beyond_data (원칙 5)
- [x] 정답지 세 칸이 원칙 6대로다(§5)
- [x] 감지, 피해 판정, RCA 증거를 나눠 적었다(§6) (원칙 7)
- [x] 실행기가 VM 에 시나리오 id 를 남기지 않는다(시험 `test_s_grant_reconcile_parameters` 가 stdin 과 argv 에 F96, f96 없음 확인, 유닛과 상태 파일 이름은 grant-petition_app) (원칙 8)
- [x] 부하와 필수 중단, 로그 감시 꼬리를 계산했다(§9) (원칙 9)

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

- 앱 로그 감시의 분당 전달이 약 838 에서 막혀 바쁜 시각의 요청마다 오류 장애는 녹화 뒤까지 꼬리가 남는다(12-10 실측). 감시 전달 상한이나 여러 줄 예외 묶기가 있으면 꼬리가 준다.
- GRANT, REVOKE 문장 기록(log_statement 'ddl')은 LOG 수준이라 PostgreSQL 로그 감시 패턴(ERROR, FATAL, WARNING)에 걸리지 않는다. DB 쪽 변경 흔적은 auth.log 의 운영자 sudo 줄뿐이다.

## 12. 이번에 바꾼 공용 부분

- `vmdb_executor_common.py` 끝에 `GRANT_TABLES`, `GRANT_LEAVE_OUT`, `GRANT_INDEXES`, `GRANT_PROBE_SECONDS`, `GRANT_BODY` 를 더했다(파일 끝이라 다른 시나리오 code_anchor 가 가리키는 줄이 움직이지 않는다).
- `vmdb_lock_executor.py`: CONTRACTS 끝에 F96-H(143-151, 다른 code_anchor 는 모두 142 이하), `GRANT_KEYS`, MODES 에 `grant-reconcile`, `check_grant_reconcile`, 분기 둘. 모듈 설명문은 바꾸지 않았다.
- 시험: `test_ready_profile_executors.py` 의 SmsVmExecutorTests 에 셋(운영자 경로와 되돌림, 카탈로그 기준 되돌림 네 경우: 정상, 재부팅 뒤, 가드 발동 뒤 이미 되돌려진 경우, 낡은 가드 파일과 읽을 수 없는 카탈로그, 파라미터), `vm_sandbox.py` 의 가짜 psql 에 grant-missing 상태.
- cleanup 뒤 카탈로그의 표 relacl 은 빈칸(기본)이 아니라 주인 기본값과 같은 명시 ACL(`petition_app=arwdDxt/petition_app`)로 남는다. has_table_privilege 와 앱 동작은 같고, 저장소에 relacl 을 보는 다른 preflight 는 없다(grep). 바이트 단위 원상은 아니다.
- 운영자 psql 출력은 명령 태그 둘(REVOKE, GRANT)뿐이라 결과 표가 없어 pager 를 열지 않는다(F88-R 의 pty 0 0 pager 멈춤 꼴에 걸리지 않음). 공용 pager 끄기 수정(fix-05)이 들어와도 이 모드에 바꿀 것은 없다.

## 13. 검사 기록과 VM 접속

- VM 접속: 없음. 설계 조사는 119 조회(q119-ch.sh, q119-vm.sh, VictoriaMetrics HTTP), 저장소, 104 의 로컬 PostgreSQL 16 컨테이너 시험(§4-1)으로 했다.
- 119 조회(2026-12-12 KST 07:2x ~ 07:4x): `lucida_logs_local` 의 S 로그 감시 일곱(fb2b26aa, 0fb375aa, c97d51e4, d2063720, d4394f56, b5d1b809, 4127c038) 날짜별 줄 수, 12-10 과 12-11 의 분당 최대와 첫, 끝 시각, auth.log psql 줄 표본, permission denied 줄 수(0), `host_connections` dbsvr01 5432 의 시간별 분위(12-11 01시 ~ 12-12 07시 KST), `sms.cpu.utilization` dbsvr01(target 1b3e4ab0) 12-11 05, 07, 09, 16시 1시간 평균.
- 검사 5개 결과는 보고에 적는다(녹화 창 동안은 바꾼 부분의 시험만, discover 전체와 러너 pytest 는 창 밖에서).
