---
title: F86-R 설계 시트, 민원 포털 DB 서버에서 감사 자료 내보내기 작업이 열린 민원 행을 공유 잠금으로 붙잡아 담당자 처리가 연결 풀을 고갈시킴
status: Draft
owner: project
last_reviewed: 2026-12-09
tags:
  - scenario
  - design
  - lock
  - batch
  - civil-petition
summary: 민원 포털(civil-petition) DB 서버 db01 에서 감사 자료 내보내기 작업이 한 트랜잭션에서 열린 민원 행을 SELECT ... FOR SHARE 로 고정한 채 약 15분 동안 민원 표를 xz 로 내보내, 열린 민원을 처리하려는 담당자 요청이 빌린 풀 연결을 쥔 채 기다리고 두 WAS 풀이 몇 분 안에 차 포털 전체가 5xx 를 낸다. 신청(새 행)은 잠금에 걸리지 않는다. 원본 KnowBe4 2025-10-13. 2026-12-09 재설계(옛 다섯 표 SHARE 표 잠금은 새 평시에서 필수 중단 위험으로 hold).
---

# F86-R 설계 시트

- id `F86-R`, slug `f86-r-petition-audit-export-share-lock-stalls-writes`(재설계 뒤에도 그대로: 잠금이 공유 잠금이고 막히는 것이 쓰기다), 도메인 `civil-petition`(SMS + NMS 테스트베드)
- 지시: 이번 실행 반복 1 에서 만들고(커밋 f012452), 평시 부하 상향(77bb1be, 12-09 14:36 KST) 뒤 러너 필수 중단 위험으로 녹화 대기에서 hold(5fe2321). 이 시트는 그 hold 를 풀기 위한 **기전 재설계**다(2026-12-09 밤, 작업 공간 `~/dev/testbed-create/fix02/`)
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드. 녹화 대기 큐 항목은 평가 통과 뒤 커밋에서 hold → waiting
- 주입 수단: 기존 실행기 `vmdb.lock` 에 새 모드 `export-pin`(이름 붙은 유닛으로 도는 psql 내보내기, 첫 문장이 행 묶음을 FOR SHARE 로 고정, 이어서 COPY 를 xz 로)과 계약. 옛 모드 `export`(표 단위 LOCK TABLE)는 동작과 파라미터 그대로 계약 없이 남는다. 러너 코드 변경 없음, 66 도우미 변경 없음, 앱과 기본 설정 템플릿 변경 없음

## 0. 무엇을 바꿨나 (재설계 요약)

| 칸 | 옛 설계(2026-12-08) | 재설계(2026-12-09) |
|---|---|---|
| 잠금 | 한 트랜잭션에서 `LOCK TABLE petition, petition_history, petition_answer, petition_archive, petition_history_archive IN SHARE MODE` | 한 트랜잭션에서 첫 문장 `COPY (SELECT ... FROM petition WHERE status IN ('RECEIVED', 'IN_PROGRESS') FOR SHARE) TO STDOUT`(열린 민원 행마다 공유 행 잠금, 표에는 ROW SHARE 만) |
| 막히는 것 | 모든 쓰기(신청 INSERT, 담당자 처리 UPDATE) | 고정된 행을 갱신하는 담당자 처리(첫 문장 SELECT ... FOR UPDATE)만. 신청(새 행 INSERT), 조회, 목록, 검색은 지나감 |
| 필수 중단(entry_status 0 2틱) 위험 | 바쁜 시간 약 0.5~0.75, 한가한 시간 약 0.4(신청이 잠금에 걸려 10초 시간 초과, 또는 찬 풀 앞 3초 실패가 웹 서버 작업자 150 을 채움) | 웹 서버 읽기 상한 300초 모의에서 4, 5, 6시 값 0, 7시 값 1.0(작업자 140 이면 6시 값 0.97). 신청은 잠금에 안 걸리고, preflight 가 조회 상한(분당 450)으로 4, 5시 값만 주입 |
| preflight | petition_history INSERT 분당 300 이상(바쁜 시간만) | 열린 민원 1,000 행 이상, 조회 색인이 있고 유효함, 접수번호 조회 분당 450 이하(4, 5시 값만) |
| 녹화 시각 | KST 14~18시 | 주입 KST 약 05:40~06:15(장애 구간이 05:15~06:35 안, 5시 값 k6 반복 안, k6 반복 시작 xx:37 을 품지 않음) |
| 감별 근거 | 회복 때 몇백 초 POST 느린 요청 줄(앱 로그) | 일찍 오는 web01 접근 로그: 줄 본문 시각으로 가장 이른 5xx 가 담당자 처리 POST. 앱 로그 회복 줄은 '녹화 안에 있으면' 조건으로만(1차 평가 차단 반영, §9-5) |
| 그대로인 것 | id, 원본 사례, 묶음 D, 정답 위치 내부 배치 작업, 정답 대상 db01, 유닛 이름과 설명, application_name, 내보내는 다섯 표와 길이, 12분 유지, 성공 조건(조회 비정상 비율) | |

## 1. 요약과 비유

민원 포털은 웹(web01), WAS 두 대(was01, was02), DB(db01) VM 이 라우터(rt-core01)로 이어진 전통 3계층이고 SMS 와 NMS 로만 관제된다. 두 WAS 는 Tomcat JDBC 풀(minIdle 5, maxActive 40, maxWait 3초)로 db01 의 PostgreSQL 16 에 붙고, 문장, 잠금, 읽기 시간 제한은 없다.

db01 에서 감사 부서에 줄 자료를 내보내는 작업(이름 붙은 유닛 `records-audit-export`)이 시작된다. 스크립트는 한 트랜잭션에서 먼저 열린 민원(접수, 처리 중)을 `COPY (SELECT ... FOR SHARE) TO STDOUT` 로 복사한다. 나머지 사본(처리 이력, 답변, 보관 표)을 다 만들 때까지 그 민원의 상태가 바뀌지 않게 하려는 것이다. 이어서 다섯 표를 차례로 `COPY ... TO STDOUT` 해 xz 로 압축한다. FOR SHARE 는 열린 민원 행마다 공유 행 잠금을 건다: 읽기와 새 행 INSERT 는 통과시키지만, 그 행을 고치려는 SELECT ... FOR UPDATE, UPDATE, DELETE 는 트랜잭션이 끝날 때까지 기다리게 한다. 글이 약 3.24 GB 이고 db01 에서 xz 가 1.8~8.4 MB/s 라 사본과 잠금이 약 15분 간다.

담당자는 함(부서의 가장 오래된 열린 민원 10건)에서 하나를 무작위로 골라 처리하는데(`civil-petition/loadgen/script.js:228`), 처리의 첫 문장이 그 민원의 SELECT ... FOR UPDATE 라 빌린 풀 연결을 쥔 채 기다린다. 민원인의 신청은 새 행이라 지나가고, 조회, 목록, 검색도 된다. 허용 시각(상주 부하 4, 5시 값)에는 담당자 처리가 초당 약 0.5건 오므로 WAS 마다 풀 40 이 몇 분(가장 한가한 허용 시각에는 약 6분까지) 안에 기다리는 담당자 처리로 찬다. 그 뒤로는 읽기를 포함한 모든 요청이 연결을 3초 기다리다 실패한다(읽기 503, 신청 500. 담당자 여정은 앞 단계 함 열기에서 실패로 끝나 처리 POST 를 보내지 않을 수 있다, 2026-12-11 첫 녹화 보정 §9-4). DB 서버는 멀쩡하다: CPU 는 xz 코어 하나, 메모리 평평, postmaster 그대로, 작업을 멈출 때까지 PostgreSQL FATAL 없음. 12분 뒤 작업을 멈추면 기다리던 담당자 처리가 한꺼번에 끝나고 몇 분 안에 회복한다. 회복 때 몇백 초짜리 느린 요청 줄이 담당자 처리 POST 로만 남아, 막힌 것이 기존 민원 행의 갱신이었다는 근거가 된다.

비유: 도서관이 장부를 복사하는 동안 "지금 진행 중인 건의 쪽에는 쓰지 마시오" 쪽지를 붙였다. 새 건을 새 쪽에 적는 사람과 읽는 사람은 그대로 들어가지만, 진행 중인 건을 고치려는 담당자는 창구 번호표를 쥔 채 줄을 선다. 번호표가 40장뿐이라 담당자들이 다 쥐고 서 있으면 다른 손님도 번호표를 못 받아 돌아간다.

## 2. 원본 사례

**KnowBe4, 2025-10-13**, 상태 페이지 사고(제목 'KSAT & PER - Login Issues', 사후 보고 게시 2025-10-27), [공식](https://status.knowbe4.com/incidents/mm0hdhwtjzrz). 자료 문서 `ref-real-world-incidents.md` M20 표에 이미 있다(이번에 더하지 않음). 2026-12-09 재설계 때 원문을 다시 읽었다(web-fetch, 원문 인용은 짧은 조각만 허용됨).

출처가 말한 것(원문 조각은 그대로):

- 시각과 범위: "Between 7:30 p.m. and 9:58 p.m. UTC"(10월 13일), "Canada (CA)" 환경, "All other regions remained unaffected." 영향: PhishER, KSAT 콘솔 로그인.
- 근본: 그날 배포한 새 데이터 내보내기 작업. "The new workflow issued heavy queries against authentication tables", "creating locks that prevented user sessions and enrollment updates from completing." 기술 세부: "These operations held shared locks incompatible with concurrent updates".
- 2차 원인: "The workflow's exclusion settings targeted outdated schema names", "When encountering unprocessable records, the workflow automatically restarted,", "repeatedly locking the same tables and prolonging the outage."
- 탐지: DB 층에서 시간 초과하는 인증 요청 감시. "Initial hypotheses focused on campaign update backlogs and database saturation." "The lack of targeted database lock monitoring delayed the identification of the blocking component."
- 완화와 복구: "Oct 13, 9:58 p.m. UTC: Workflow fully removed from CA environment.", "Database locks released immediately; login operations restored.", "Redeployed affected services to reinitialize connections."
- 후속: "Refactored export connector logic to prevent interaction with high-traffic authentication tables.", "Database Lock Monitoring: Implement proactive monitoring and alerting for lock contention on critical tables.", "Workflow Design Safeguards: Introduce alternative mechanisms to avoid live locks on transactional databases."
- 밝히지 않은 것: DB 엔진, 표 이름, 잠금을 만든 질의의 모양.

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | 그날 배포한 새 데이터 내보내기 작업이 운영 DB 에서 돌기 시작 | 감사 자료 내보내기 작업(이름 붙은 유닛 `records-audit-export`)이 db01 에서 시작 |
| 원인이 된 결함 | 내보내기 질의가 인증 표에 동시 갱신과 맞지 않는 공유 잠금을 쥠 ("shared locks incompatible with concurrent updates") | 내보내기 질의(`SELECT ... FOR SHARE`)가 열린 민원 행에 동시 갱신과 맞지 않는 공유 행 잠금을 쥐고, 같은 트랜잭션에서 COPY 와 xz 가 이어지는 동안 놓지 않음 |
| 전파 경로 | 사용자 세션과 등록 갱신이 잠금 뒤에서 끝나지 못함 → 인증 요청 시간 초과 | 담당자 처리(그 행의 SELECT ... FOR UPDATE, UPDATE)가 잠금 뒤에서 풀 연결을 쥔 채 기다림 → WAS 풀 고갈 → 모든 요청이 3초 풀 기다림 뒤 실패 |
| 사용자 증상 | 콘솔 로그인 실패와 시간 초과 | 먼저 담당자 처리가 응답 없이 멈추고(웹 서버 읽기 시간 제한 뒤 5xx), 풀이 차면 포털 거의 모든 요청 5xx |
| 탐지된 경로 | DB 층에서 시간 초과하는 인증 요청 감시. 잠금 감시가 없어 원인 짚기가 늦음 | 접근 로그 5xx(담당자 처리 POST 부터), 앱 로그 풀 고갈 ERROR, 연결 수 증가. 이 테스트베드도 잠금 데이터가 없다(DPM 없음, 잠금 대기 줄은 LOG 수준) |
| 완화와 복구 | 작업을 치우자 잠금이 곧바로 풀리고 로그인 회복, 연결 재초기화를 위해 서비스 재배포 | 12분 뒤 작업 유닛을 멈추면 트랜잭션이 끝나 잠금이 풀리고 몇 분 안에 회복(재배포 불필요: 풀은 기다리던 연결이 돌아와 빈다) |

재구성이 고른 것(차이 목록, 원본 고리로 적지 않는다):

- 막힌 갱신: 원본은 사용자 세션과 등록 갱신(인증 표), 재구성은 담당자의 민원 처리(민원 표 열린 행)다. 민원 포털의 로그인(app_user)은 읽기뿐이라 로그인을 직접 막는 갱신이 없다. 고리(내보내기 질의의 공유 잠금 → 동시 갱신이 끝나지 못함 → 요청 시간 초과, 작업을 치우면 회복)는 같다.
- 잠금 꼴: 원본은 "질의가 쥔 공유 잠금"이고 질의 모양과 잠금 단위는 밝히지 않았다. 재구성은 PostgreSQL 에서 같은 성질(공유, 동시 갱신과 맞지 않음)을 가진 `SELECT ... FOR SHARE` 행 잠금을 질의가 쥔다. 옛 설계의 `LOCK TABLE ... IN SHARE MODE` 보다 "질의가 만든 공유 잠금"에 가깝다.
- **증상 성격의 차이**: 원본 증상은 막힌 갱신 자체(로그인 실패, 시간 초과)다. 재구성은 막힌 갱신(담당자 처리)이 풀 연결을 쥐어 포털 전체로 번진다. 원본은 연결 재초기화를 위해 서비스를 재배포했다고 적었으나 풀 고갈을 말하지는 않았다. 포털 전체 실패는 이 테스트베드 풀 구조(시간 제한 없는 연결, 풀 40)가 더한 증폭이다.
- 2차 원인(작업이 죽고 다시 떠 잠금을 계속 다시 잡음)은 넣지 않았다. 재구성의 잠금은 한 번 잡아 작업이 끝나거나 멈출 때까지 쥔다.
- 작업을 띄운 사람: 원본은 배포, 재구성은 이름 붙은 유닛(root 가 띄움)이다. 누가 띄웠는지는 정답에 요구하지 않는다.

같은 원본, 같은 기전의 기존 시나리오: **F69-R**(정식, 쿠버네티스 음식배달 MySQL 의 mysqldump 기본 표 잠금, KCM Job 이벤트와 DPM 세션이 근거). F86-R 은 F69 의 R, P 칸이 차 있어 새 사례군 번호를 썼다(F81-R, F84-R 선례, §13).

## 3. 숫자 근거 (2026-12-09 재설계 때 다시 셈, `scenario-stats.py --candidate F86-R`, 정식 + 후보)

| 축 | 이 후보 | 수(F86-R 포함) | 상한 20% |
|---|---|---|---|
| 서비스 | 민원 | 민원 17, 쇼핑몰 40, 은행 39, 음식배달 39(합 135) | 민원이 가장 적다 |
| 묶음 | D(DB 잠금) | 19(14%) = 정식 17 + 후보 2(F86-R, F92-R) | 아래 |
| 정답 위치 | 내부 배치 작업 | 4(2%) = 정식 3 + 후보 1 | 아래 |
| 결제 경로 합계 | 무관 | | |
| 단순 규칙 적중률 | 판정 **통과** | 변경 원인 몫 53.3% → 51.6%(하한 30%), 규칙 5 적중률과 정밀 40.0% → 41.9%, 규칙 1, 2, 6 은 정밀 75.0% 그대로(이 후보에 예상 변경 흔적 없음) | 띠 75% |

재설계는 id, 묶음, 정답 위치, 정답 대상을 바꾸지 않으므로 원칙 2 판단은 옛 설계와 같다. 옛 설계가 이 후보를 고른 이유(민원 정식 + 후보의 정답 위치가 노드, 디스크에 쏠려 있어 다른 위치로, 민원에 D 가 없어서)는 그대로다. 그사이 F92-R(S, 같은 D, 정답 위치 DB 테이블(민원))이 들어와 민원 D 는 둘이 됐다.

재설계 선택지(같은 원본의 고리를 지키면서 필수 중단을 피하는 길. 버린 까닭 포함):

| # | 선택지 | 결과 |
|---|---|---|
| 1 | 옛 주입 그대로 시각이나 쓰기 하한만 바꿈 | 버림: 평가자 셋이 확인. 한가한 시각은 풀이 늦게 차는 동안 신청이 잠금에 걸려 10초 시간 초과, 바쁜 시각은 찬 풀 앞 3초 실패와 멈춘 쓰기가 웹 서버 작업자 150 을 채움(fix02/sim-F86-R, 10시 0.43, 13시 0.67, 16시 0.75) |
| 2 | 표 단위 SHARE 를 신청이 쓰지 않는 표(petition_answer)에만 | 버림: 처리 가운데 답변 완료(ANSWER)만 막히고 접수(ACCEPT)는 지나가며, `LOCK TABLE` 문장은 원본의 "질의가 쥔 공유 잠금"에서 한 걸음 더 멀다. 행 잠금 안(채택)이 같은 효과를 더 원본에 가깝게 낸다 |
| 3 | 로그인 경로를 막음(원본 증상 그대로) | 버림: 이 앱의 로그인은 app_user 읽기뿐이라 막을 갱신이 없다(`PortalController.java:37-54`, `PetitionRepository.java:23-27`) |
| 4 | 짧은 잠금을 되풀이(원본 2차 원인 꼴) | 버림: 잠금 창이 부하기 시간 제한 10초보다 짧으면 피해가 느려짐뿐이고, 길면 옛 설계처럼 신청이 시간 초과된다 |
| 5 | 앱 쪽에 lock_timeout 을 둠 | 버림: 앱이나 기본 설정 템플릿 변경이라 금지(vm-testbeds.md) |
| 6 | **열린 민원 행만 FOR SHARE 로 고정 + preflight 조회 상한** | **채택**: 신청은 새 행이라 잠금에 안 걸리고(로컬 PostgreSQL 16 실측 §4), 담당자 처리만 풀을 채운다. 찬 풀 앞의 3초 실패가 웹 서버 작업자를 채우는 시각은 preflight 가 거절한다(§9) |

## 4. 인과 사슬 (코드와 인프라 위치)

1. `scripts/scenarios/profiles/vmdb_lock_executor.py:53-66` CONTRACTS `F86-R`(mode export-pin) → `check_export_pin` → `vmdb_executor_common.py:851-868`(`PIN_ROWSETS`, `export_pin_script`) → `vmdb_executor_common.py:872-932`(`EXPORT_PIN_BODY`) apply: `systemd-run --unit=records-audit-export --description='Petition records export for the audit office' --property=RuntimeMaxSec=1200` 로 postgres 계정 psql(application_name records-export)이 표준 입력의 `BEGIN; COPY (SELECT petition_id, receipt_no, dept_id, status, created_at, updated_at FROM petition WHERE status IN ('RECEIVED', 'IN_PROGRESS') FOR SHARE) TO STDOUT; COPY petition TO STDOUT; COPY petition_history TO STDOUT; COPY petition_answer TO STDOUT; COPY petition_archive TO STDOUT; COPY petition_history_archive TO STDOUT; COMMIT;` 을 읽고 출력이 `xz -T1` 로 `/pgdata/backup/records-audit-export.tsv.xz` 에 간다.
2. PostgreSQL 16: `SELECT ... FOR SHARE` 는 읽은 행마다 공유 행 잠금(FOR SHARE)을, 표에는 ROW SHARE 를 잡는다. FOR SHARE 는 FOR UPDATE, FOR NO KEY UPDATE(UPDATE 가 잡음)와 맞지 않고 FOR KEY SHARE(외래 키 검사)와 FOR SHARE 와는 맞는다(PostgreSQL 문서 13.3.2 표 13.3). ROW SHARE 는 EXCLUSIVE, ACCESS EXCLUSIVE 와만 맞지 않아 INSERT, 읽기, 다른 행 UPDATE 는 지나간다. `lock_timeout 0`, `statement_timeout 0`(db01 pg_settings, 2026-12-10 00:10 KST 조회, §13)이라 기다림에 끝이 없다.
3. 같은 문장의 **로컬 PostgreSQL 16 실측**(2026-12-09 15:0x UTC, 104 docker `postgres:16`, 기록 `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/fix02/f86r-v2/pgtest-forshare.md`): 내보내기 세션이 `COPY (SELECT ... FOR SHARE) TO STDOUT` 를 마치고 트랜잭션을 연 채일 때, 다른 세션에서 고정된 행의 `SELECT ... FOR UPDATE` 는 5초 lock_timeout 까지 기다렸다('while locking tuple (0,1) in relation "petition"'). 새 행 INSERT 와 그 행을 가리키는 자식 INSERT(신청 꼴), 고정된 행을 가리키는 자식 INSERT(외래 키의 FOR KEY SHARE), 함 조회 꼴 읽기, 고정 안 된 행 UPDATE 는 모두 0.13~0.16초에 끝났다. pg_locks 의 petition 표 잠금은 RowShareLock 하나뿐이었다. `COPY (SELECT ... FOR SHARE) TO STDOUT` 문법은 오류 없이 돌았다.
4. `civil-petition/petition-web/src/main/java/com/civilpetition/web/PetitionRepository.java:71-76`(inbox): 담당자 함은 부서의 열린 민원(RECEIVED, IN_PROGRESS)을 created_at 순으로 10개 준다(부하기 size=10). 고정은 작업 시작 때 열려 있던 행 전부라, 함의 앞쪽(가장 오래된 열린 민원)은 고정된 행이다. 작업 뒤 새로 들어온 신청 행은 고정되지 않아, 열린 민원이 10 미만인 부서의 함에는 그 행이 섞일 수 있다(고정 행 몫, §9).
5. `PetitionRepository.java:78-100`(process): 처리는 `@Transactional` 로 연결을 빌린 뒤 첫 문장 `SELECT status, dept_id FROM petition WHERE petition_id = ? FOR UPDATE`(82행)에서 고정된 행이면 기다린다.
6. `PetitionRepository.java:29-46`(create): 신청은 새 petition 행 INSERT, 그 행을 가리키는 petition_history, petition_attachment INSERT 라 고정된 행과 맞부딪치지 않는다.
7. `civil-petition/deploy/templates/was/petition-context.xml:9-17`: Tomcat JDBC 풀 maxActive 40, maxWait 3000, 문장과 읽기 시간 제한 없음 → 멈춘 담당자 처리는 연결을 놓지 않는다. 풀이 차면 빌리기가 3초 뒤 `PoolExhaustedException`('Timeout: Pool empty. Unable to fetch a connection in 3 seconds').
8. `ApiExceptionHandler.java:23-27`: DataAccessException → ERROR 'database access failed: <원인>' 와 503. 신청과 처리는 트랜잭션을 열 때 연결을 못 얻으면 CannotCreateTransactionException(DataAccessException 아님) → ErrorPageFilter ERROR 와 500(12-08 F80-H 꼴 녹화에 'Could not open JDBC Connection for transaction' 실측).
9. `SlowRequestFilter.java:17-33`: 3초 넘는 요청은 'slow request method= uri= status= took_ms=' WARN 인데 `chain.doFilter` 가 끝난 뒤 finally 에서만 찍힌다. 기다리는 담당자 처리는 클라이언트가 10초에 포기하고 웹 서버가 읽기 시간 제한(300초)에 끊어도 Tomcat 스레드가 JDBC 에서 계속 기다리므로 기다리는 동안 줄이 없고, 잠금이 풀릴 때 몇백 초짜리로 한꺼번에 남는다. uri 는 컨텍스트 경로를 포함한 `/petition/api/staff/petitions/<번호>/process` 꼴(12-04, 12-08 실측 줄의 uri=/petition/api/... 꼴).
10. web01 Apache(`templates/web/petition-site.conf:11-17`): `ProxyPass ... balancer://wascluster/... timeout=30` 의 timeout 은 balancer 에 붙은 값이라 남는 멤버를 기다리는 상한이고, 멤버 줄(`civil-petition/deploy/render.py:463-464` 의 `BalancerMember ... connectiontimeout=3 retry=30`)에는 timeout 이 없으며 저장소가 Timeout, ProxyTimeout 을 덮어쓰지 않는다. 그래서 백엔드 응답 읽기 상한은 Ubuntu 기본 `Timeout 300` 이다. 2차 평가 review-f86r2b 가 같은 패키지(apache2 2.4.58-1ubuntu8.20)와 같은 balancer 꼴로 docker 시험했다(`/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/apache-bal.98wa/`): balancer timeout=3 에서도 5초 응답은 200, 서버 Timeout 을 넘긴 응답은 502 와 오류 로그 '(70007)The timeout specified has expired ... AH01102: error reading status line', 'AH00898', 클라이언트가 떠나도 작업자는 서버 Timeout 까지 쥐였다. 그래서 기다리는 담당자 처리는 약 300초 동안 웹 서버 작업자를 쥐고 502 로 끝나며, 그 접근 로그 줄(%t 는 받은 시각)은 받은 지 약 5분 뒤 파일에 쓰인다. 옛 시트(1차까지)는 이것을 30초 프록시 시간 제한으로 잘못 읽었다.

인프라: db01(업무 192.168.126.11, 관리 192.168.127.41, 4 vCPU Xeon Silver 4214R, 메모리 8GB, /pgdata 98G 중 9%). 표와 내보내기 길이(2026-12-08 17:4x KST db01 실측, 읽기 전용 COPY 와 xz 표본, 옛 설계 그대로):

| 표 | 행 | COPY 글 | COPY 만 | xz -6 한 스레드 | 압축 시간 추정 |
|---|---|---|---|---|---|
| petition | 307만 | 461 MB | 3.4초 | 3.41 MB/s | 135초 |
| petition_history | 453만 | 429 MB | 4.2초 | 2.04 MB/s | 210초 |
| petition_answer | 222만 | 175 MB | 1.4초 | 1.79 MB/s | 98초 |
| petition_archive | 241만 | 1,665 MB | 8.3초 | 8.40 MB/s | 198초 |
| petition_history_archive | 541만 | 511 MB | 5.0초 | (이력과 같다고 봄) 2.0 MB/s | 255초 |
| 합 | | 약 3.24 GB | | | 약 900초(15분) |

고정 행 묶음(2026-12-10 00:10 KST db01 읽기 전용 조회, §13): 열린 민원 RECEIVED 2,705, IN_PROGRESS 315(합 3,020). 부서 300 가운데 열린 민원 0 인 부서 32, 10 미만 182, 중앙값 7, 90% 분위 24, 최대 106. 고정 질의(같은 SELECT, FOR SHARE 없이 EXPLAIN ANALYZE)는 `petition_dept_status_created_idx` 색인 훑기 135ms(행 3,022). 열린 민원은 vm-testbeds.md 의 모의 기대 약 2,400~2,700 으로 줄어드는 중이라 preflight 하한 1,000 과 멀다.

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): db01 SMS 서버 대상 `73343434-0302-468f-b738-643aec7ab84b`(DB 서버 위에서 돈 내보내기 작업. 이 도메인은 DPM 이 없어 DB 대상이 없고 작업 대상도 없으므로 F83-R 과 같은 층위). 고칠 것은 작업의 잠금 방식과 시각이다. PostgreSQL 은 정당한 갱신을 잠금 순서대로 기다리게 했을 뿐이고(원칙 6 의 '정당한 요청 A, 잘못된 로직 B' 에서 잘못된 것은 작업의 FOR SHARE), WAS 와 웹 서버는 피해자다.
- 계기(`trigger_target_id`): 근본과 같은 곳(작업 시작)이라 비운다.
- 부분 점수(`scoring.partial`): was01, was02, web01(오류가 크게 나는 곳).
- 정답 입도 node: accept 는 db01, 서버 대상, 프로세스 대상(psql, xz), syslog 감시 대상(유닛 줄), netstat 대상(연결 증가), PostgreSQL 로그 감시 대상(원인이 PostgreSQL 잠금 안에 있다). 옛 설계와 같다.
- `beyond_data`: 어떤 잠금이 무엇을 막았는지(열린 민원의 공유 행 잠금과 그 행의 FOR UPDATE 대기), 작업이 왜 그 잠금을 잡았는지, 담당자 처리가 기다리는 동안 연결을 쥐었다는 것. 119 에 잠금, 세션 데이터가 없다.
- 관제 AI 가 낼 수 있는 결론: "db01 에서 시작된 내보내기 작업이 DB 의 기존 민원 갱신(담당자 처리)을 막아(잠금으로 보임) WAS 풀이 찼다, 작업을 멈추자 회복". 회복 때 분 단위 기다림이 담당자 처리 POST 로만 남는 것은 관측으로 보인다. 코드 설계 결함 추론이 필요하지 않다.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 기대 |
|---|---|---|
| 감지 | web01 접근 로그 5xx(평시 0, 12-09 14:40 KST 뒤 0줄), 두 WAS 앱 로그 ERROR 급증(평시 0), 연결 수 급증 | 이벤트, 군집, 인시던트는 기대로만 적는다(합격 조건 아님) |
| 피해 판정(러너) | 상주 부하 접수번호 조회 비정상 비율 ≥ 0.5 가 3틱 | 풀이 찬 뒤 1.0 |
| RCA 증거 | db01 syslog 유닛 시작과 멈춤 줄, 프로세스 표본 psql, xz, 연결 표본, 담당자 처리 POST 5xx, 풀이 찬 뒤 여러 경로 3초 실패, 멈춘 뒤 몇백 초 담당자 처리 POST 느린 요청 줄(신청, 조회는 분 단위로 기다리지 않음) | §7 |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

평시 값은 2026-12-09 14:40 KST(평시 부하 올림 77bb1be 적용 뒤) 이후 119 조회다(질의 원문 아래). 장애 때 모양은 흔적 표(`ref-civil-petition-injection-traces.md`)에 vmdb.lock 내보내기 실측이 없어 **첫 실행에서 확인**한다.

| 단계 | 읽는 곳(표, 칸, 대상 번호) | 평시(12-09 14:40 KST 뒤) | 장애 때 기대 |
|---|---|---|---|
| 1. 피해 | `lucida_logs_local` web01 접근 로그 감시 `d510390b-d2d3-4da4-9f1b-64af8cd16bdd`, 두 WAS Tomcat 접근 로그 `69ebf84f-81c2-42f0-b45d-a49f93804e1f`, `63de5bcc-f7cf-478b-ba1e-d9f044a70730` 의 5xx 줄 | 0줄(셋 다). 전달 확인: 12-08 작업 때 web01 14,709줄(503, 500, 502), 두 Tomcat 접근 로그 7,330, 7,331줄이 왔다 | 담당자 처리 POST(`/petition/api/staff/petitions/<번호>/process`) 5xx(웹 서버 읽기 시간 초과 502 예상. 풀이 찬 뒤에는 담당자 여정이 앞 단계 함 열기에서 실패로 끝나 처리 POST 를 보내지 않을 수 있다, 2026-12-11 첫 녹화 보정 §9-4), 풀이 찬 뒤 /petition/api 여러 경로 5xx 가 작업이 멈출 때까지. **줄 본문 시각(combined 의 %t, 웹 서버가 요청을 받은 시각)으로 줄 세우면 가장 이른 5xx 줄들은 담당자 처리 POST** 다: 풀은 기다리는 담당자 처리로만 차므로 풀을 채운 요청이 먼저 받아졌고, 그 요청은 웹 서버 읽기 시간 제한(Ubuntu 기본 Timeout 300초)이나 풀이 찬 뒤 3초 실패로 5xx 로 끝난다(모의 §9-5, 300초에서 다른 경로 첫 5xx 보다 본문 시각으로 약 1분 이상 앞섬, 작성자 모의 최소 82초, 평가 review-f86r2c 의 다른 시드 최소 73초) |
| 2. 어디서 실패하나 | 두 WAS 앱 로그 감시 `5aad9fbb-ec04-44b0-ba02-f81ced10af73`(was01), `e466fa3e-c26a-41a6-9c04-90e840b6df21`(was02) | ERROR, WARN 0줄. 전달 확인: 12-08 작업 때 ERROR 와 스택 줄 약 2만 9천씩, 느린 요청 WARN 은 날마다 01:10 KST was02 통계 배치 1줄(16:10~16:11 UTC, 11-30, 12-01, 12-06, 12-07, 12-08, 12-09 실측. 허용 녹화 시각(주입 05:40~06:15)과는 겹치지 않는다)과 02:20 KST was02 보관 배치 1~2줄, 다른 작업이 있던 12-04, 12-08 에 몰림 | 풀이 찬 뒤 두 WAS 모두 여러 경로의 'database access failed ... Pool empty' ERROR 와 문턱을 갓 넘는 느린 요청 WARN. 기다리는 담당자 처리는 기다리는 동안 줄 없음 |
| 3. DB 가 멈췄나, 느린가 | db01 `sms.cpu.utilization`(cpu 대상 `60579e7c-ac4f-41a0-a479-3cf25654fa28`), `sms.cpu.load_average_1m`, `sms.memory.utilization`, ICMP, PostgreSQL 로그 감시 `17a5d386-4f83-42c2-9e05-e7eecbafeb74` | CPU 시각별 중앙값(5분 평균) 14시 27.3%, 15시 27.4, 16시 29.4, 17시 30.2, 18시 30.0, 19시 29.2, 20시 27.6, 21시 25.2, 22시 22.2, 23시 19.0. 1분 부하 0.81~1.21, 메모리 1.1~1.3%(에이전트 값). PostgreSQL 로그 감시 0줄(전달 확인: 12-08 16줄) | CPU 포화 없음(새 평시에는 DB CPU 대부분이 앱 질의라, 풀이 차면 그 몫이 빠지고 xz 코어 하나가 더해져 녹화 앞 구간보다 오를 수도 내려갈 수도 있다), 메모리와 ICMP 그대로, postmaster 그대로, 작업을 멈출 때까지 FATAL 없음(멈춘 분에 내보내기 세션 하나의 FATAL 가능) → DB 가 죽거나 바쁜 것이 아니다 |
| 4. 연결은 | `host_connections` host_name 192.168.126.11, local_port 5432, state ESTABLISHED, remote_addr 별 | WAS 마다 표본당 평균 5.0~5.4, 시각별 최대 5~9(14~23시 KST, 30초 표본) | WAS 마다 풀 상한 40 근처로 올라 열린 채 남음 → 연결이 안 끊기고 다 쓰였다(기다리는 중) |
| 5. 그때 db01 에서 무엇이 시작됐나 | `syslog_local` source_ip 192.168.126.11(db01 syslog 감시 `66d5e86a-9d40-45f2-ad66-f8c35f2ce18f`) | 유닛 줄은 sysstat-collect(10분마다), pg-table-stats(:05, :35), fwupd-refresh(하루 한 번 꼴). records-audit-export 줄은 11-30 뒤 0 | 'Started records-audit-export.service - Petition records export for the audit office.' 가 장애 시작 무렵 |
| 6. 그 작업이 무엇을 하나 | `process_snapshot` host_name 192.168.126.11, 프로세스 대상 `57c91d56-a180-4991-8d46-02cb13afb50c` | 10일 동안 xz 1표본(12-08 설계 실측), psql 2표본(설계 조회, 타이머), pg_dump 날마다 1표본(03:30 백업). 정답지는 녹화 앞 구간(pre_window)에 없음을 기준으로 적는다 | postgres 계정 psql 과 xz 가 장애 내내, xz 코어 하나 가까이 → DB 에서 데이터를 내보내는 작업 |
| 7. 무엇이 막혔나(회복) | 같은 syslog 와 web01 접근 로그 감시, 두 WAS 앱 로그, web01 오류 로그 감시 `66b554a1-5bdd-4452-bbbf-ed2a24877701` | (평시 0) | 'Stopping', 'Stopped records-audit-export.service'(또는 스스로 끝나면 'Deactivated successfully') 뒤 web01 5xx 가 줄 본문 시각으로 몇 분 안에 그친다. 로그 감시는 쌓인 줄을 늦게 보내므로(§9-5) 그친 시각은 수집 시각이 아니라 본문 시각으로 본다. 두 WAS 앱 로그의 'slow request method=POST uri=/petition/api/staff/petitions/<번호>/process ... took_ms=' 몇백 초 줄은 **녹화 안에 들어오면** 줄 시각에서 took_ms 를 뺀 값이 작업 시작 무렵이고, 분 단위 기다림은 담당자 처리 POST 뿐이다(신청, 조회, 목록, 검색은 없다). 앱 로그 감시 밀림(허용 시각 4, 5시 값에서 약 8~14분 추정, §9-5)으로 녹화 끝 뒤로 밀릴 수도 있어, 막힌 것이 기존 행 갱신이라는 감별은 1단계의 '가장 이른 5xx 가 담당자 처리 POST' 가 먼저 맡는다 |

이 길은 표본 데이터(트레이스, APM)에 기대지 않는다(이 도메인에는 없다). 5, 6, 7 이 원인(작업)과 시각을, 1(가장 이른 5xx 가 담당자 처리 POST), 2, 4, 7 이 기전(기존 행 갱신이 연결을 쥔 채 기다림)을 가리킨다.

로그 감시 전달(12-09 재조회, 11-30 07:24 UTC 부터 119 보존): 위 표의 감시는 모두 12-08 에 줄이 왔고 12-09 평시에는 맞는 줄이 없어 0 이다. 녹화 때 줄이 오는지는 첫 실행 확인(§9-4)이다. T 의 catalina.out 감시 둘(`9833b877-5582-43bd-8648-eaa6a09b584a`, `abf0bc83-ab86-456e-82b9-dd54dd576a2d`)은 11-30 뒤 0줄이라 정답지 근거로 쓰지 않는다. auth.log 감시(넷), syslog 감시(넷)는 12-09 에도 줄이 온다.

119 조회 원문(2026-12-09 14:4x~15:2x UTC, `q119-ch.sh`, `q119-vm.sh` 길, 결과 위 표):

```
-- 로그 감시별 전달(11-30 뒤)과 14:40 KST 뒤 줄 수
SELECT target_id, count() c, min(timestamp) mn, max(timestamp) mx, countIf(timestamp > toDateTime('2026-12-09 05:40:00')) since_1440kst
FROM lucida.lucida_logs_local WHERE timestamp_date >= '2026-11-30' AND timestamp >= toDateTime('2026-11-30 00:00:00') AND target_id IN (<T 로그 감시 23개>) GROUP BY target_id
-- 14:40 KST 뒤 앱, 접근, 오류, PostgreSQL 감시 줄(결과 0행)
SELECT target_id, severity_text, count(), countIf(body LIKE '%slow request%'), countIf(body LIKE '%Pool empty%'), countIf(match(body, '" 5[0-9][0-9] '))
FROM lucida.lucida_logs_local WHERE timestamp_date >= '2026-12-08' AND timestamp >= toDateTime('2026-12-09 05:40:00') AND target_id IN (<위 표 일곱>) GROUP BY 1,2
-- 연결
SELECT toHour(timestamp + INTERVAL 9 HOUR) kst, remote_addr, count() c, uniqExact(timestamp) t, round(c/t,1) per, max(cc) mx FROM (SELECT timestamp, remote_addr, count() OVER (PARTITION BY timestamp, remote_addr) cc FROM lucida.host_connections WHERE timestamp >= toDateTime('2026-12-09 05:40:00') AND host_name='192.168.126.11' AND local_port=5432 AND state='ESTABLISHED' AND remote_addr IN ('192.168.125.11','192.168.125.12')) GROUP BY kst, remote_addr
-- 프로세스
SELECT name, user, count(), uniqExact(ts), max(cpu_pct) FROM lucida.process_snapshot WHERE ts >= now() - INTERVAL 10 DAY AND host_name='192.168.126.11' AND name IN ('psql','xz','pg_dump','gzip','zstd') GROUP BY 1,2
-- syslog
SELECT app_name, substring(replaceRegexpAll(message,'[0-9]+','N'),1,110) m, count() FROM lucida.syslog_local WHERE received_at >= toDateTime('2026-12-08 15:00:00') AND source_ip='192.168.126.11' GROUP BY 1,2
SELECT count() FROM lucida.syslog_local WHERE received_at >= toDateTime('2026-11-30 00:00:00') AND message LIKE '%records-audit-export%'   -- 0
-- 웹 서버 작업자 한도 흔적(결과 0행)
SELECT target_id, count() FROM lucida.lucida_logs_local WHERE timestamp_date >= '2026-11-30' AND (body LIKE '%AH00484%' OR body LIKE '%MaxRequestWorkers%' OR body LIKE '%scoreboard is full%') GROUP BY 1
-- 지표(VictoriaMetrics, 5분 평균, 시각별 중앙값): 스크립트 scratchpad/fix02/f86r-v2/vmhour.py
avg_over_time({__name__="sms.cpu.utilization",host_name="192.168.126.11"}[5m])  (load_average_1m, memory.utilization, web01, was01, was02 도 같은 꼴)
```

## 8. 관측 근거 요약과 감별

### 8-1. 증상이 겹치는 민원 시나리오와 가르기

| 시나리오 | 겹치는 증상 | 가르는 관측 |
|---|---|---|
| F92-R(S, 내보내기 읽기 잠금 뒤 운영자 열 추가가 잠금 대기열) | 내보내기 작업 유닛 뒤 풀 고갈, 포털 5xx | F86-R 은 운영자 sudo 줄(ALTER 꼴)이 없고, 막힌 것이 열린 민원 갱신뿐이라 줄 본문 시각으로 가장 이른 web01 5xx 가 담당자 처리 POST 다. F92-R 은 민원 표의 모든 문장(조회 포함)이 대기열에 선다 |
| F81-R(S, 유일 제약 삭제로 DB CPU 100%) | 두 WAS 풀 고갈, 포털 5xx | F86-R 은 DB CPU 가 포화되지 않고 운영자 sudo psql 줄이 없으며, 가장 이른 web01 5xx 가 조회가 아니라 담당자 처리 POST 이고, 회복이 작업 유닛이 끝난 뒤다 |
| F83-R(db01 작업이 메모리를 다 씀) | db01 이름 붙은 작업 유닛 시작 뒤 포털 전면 5xx | F86-R 은 메모리 평평, SMS 보고 끊김 없음, 재부팅 없음, 오류가 연결 시간 초과가 아니라 풀 고갈, 작업을 멈추면 바로 회복 |
| F80-H(운영자가 PostgreSQL 정지) | db01 쪽 원인으로 포털 전면 5xx | F86-R 은 postmaster 그대로, 'shutting down' 없음, 연결이 오히려 늘어 열린 채, 오류가 연결 거부가 아니라 풀 3초 시간 초과 |
| F38-P(운영자가 인스턴스 읽기 전용 설정) | db01 쓰기 경로만 먼저 실패 | F86-R 은 갱신이 오류 없이 기다리고 신청은 지나가며, 'read-only transaction' ERROR 와 운영자 sudo 줄이 없다 |
| F85-R(/pgdata 가득) | 쓰기 실패 | F86-R 은 /pgdata 사용률 그대로, 'No space' 없음, 갱신이 오류가 아니라 기다림 |
| F72-H, F72-P, F82-R(라우터) | WAS 가 DB 를 못 씀 | 라우터 포트, trap, 설정 명령 줄 그대로, db01 연결이 늘어남 |
| U7 미끼(web01 설정 재적용, WAS WAR 재배포) | 운영 변경 흔적 | 미끼는 운영자 sudo 줄과 서비스 재시작이고, 회복 시각과 맞는 것은 db01 작업 유닛의 끝이다. 정답지가 WAS, 웹을 부분 점수로 적어 러너 미끼는 이 경로에 오지 않는다 |

### 8-2. 정답지 감별

- `must_support` 6개: 유닛 시작 줄과 psql, xz(pre_window 에 없음) / 연결이 pre_window 최대보다 뚜렷이 많음 / web01 접근 로그의 담당자 처리 POST 5xx 와 줄 본문 시각으로 가장 이른 5xx 가 담당자 처리 POST / 풀이 찬 뒤 여러 경로 Pool empty ERROR, 문턱을 갓 넘는 느린 요청 WARN, 접근 로그 5xx / DB 자원 포화 없음, 작업을 멈출 때까지 FATAL 없음 / 유닛이 끝난 뒤 web01 5xx 가 줄 본문 시각으로 그침, 앱 로그 회복 줄은 녹화 안에 있으면 분 단위 기다림이 담당자 처리 POST 뿐.
- `must_rule_out` 7개: PostgreSQL 정지, 사망 / DB 자원 고갈 / 표 단위 잠금이나 운영자 스키마, 설정 변경 / 디스크 가득 / 망 경로 / WAS 설정, 배포 / 웹 서버 쪽 장애(F39-P 꼴 프록시 대상 오설정, 작업자 한도 고갈. 2026-12-11 첫 녹화 뒤 추가, §9-6).
- `contrast_with`: F69-R(같은 원본, 다른 엔진과 관측), F92-R, F81-R, F83-R, F80-H, F38-P.

근거 칸은 2026-12-09 사용자 결정(스킬 `references/files-and-checks.md` "정답지 근거 항목 쓰기")대로 방향과 문턱으로만 썼다: 상태코드는 5xx, 순서는 인과로 정해지는 것(풀이 찬 뒤, 작업 유닛이 끝난 뒤)만, 주입이 덜거나 더하는 자원(CPU, postgres 백엔드 수)은 "포화되지 않는다, 바닥나지 않는다, 늘어난다", 부하기 원천(초당 건수, 실패 비율)은 쓰지 않았다. 범위 없는 "없다" 는 "장애 동안", "녹화 앞 구간 대비", "분 단위로 기다린 줄로" 처럼 범위를 달았다. 설계 수치(연결 상한 40, 웹 서버 읽기 상한 300초, 502 예상, 풀이 차는 몇 분(약 6분까지), 기다리던 담당자 처리 최대 약 80건)는 이 시트와 story_ko.design_notes 마지막 항목에 기록으로 둔다.

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유: 한도가 찬다

리눅스 CPU 나눔은 이 장애와 무관하다(xz 는 코어 하나). 피해는 "기다리는 담당자 처리가 풀 40 을 다 쥔다"는 한도에서 온다.

- 담당자 처리 빈도: 여정 비중 11%(baseline 만, `civil-petition/loadgen/script.js:279`) × 함이 비지 않은 몫. 2026-12-10 00:10 KST db01 실측 60초 petition UPDATE 93건(상주 부하 23시 값 baseline 14 rps: 0.11 × 14 × 60 = 92 와 맞음, 함이 빈 부서는 다른 담당자로 바꾸고 처리 없이 끝나므로 실제는 그보다 조금 적을 수 있다). 신청 77건/분.
- 고정 행 몫: 함은 부서의 가장 오래된 열린 민원 10개다. 작업 시작 때 열려 있던 행은 다 고정되므로, 작업 뒤 들어온 신청 행이 함에 섞이는 부서(열린 민원 10 미만, 300 가운데 182)만 고정 안 된 행을 고를 수 있다. 부서당 새 신청은 0.08 × R / 300 건/초라(R 6 이면 분당 약 0.1건) 처음 몇 분의 고정 행 몫은 약 0.85~1.0 이다. 모의는 0.6, 0.85, 1.0 셋으로 돌렸다.
- 풀이 차는 시간: 허용 시각(4, 5시 값, R 5~6)의 WAS 마다 고정 행 담당자 처리 초당 약 0.15~0.3 → 40 이 약 3~5분에 찬다(웹 서버 읽기 상한 300초 모의 성공 도달 중앙값 4시 값 199~299초, 5시 값 174~254초, 고정 행 몫 1.0~0.6). 가장 느린 경우는 4시 값과 고정 행 몫 0.6 으로 95% 분위 351초(약 6분, `sweep3-w150-f0.6.out`, 평가 review-f86r2 의 다른 시드에서 344초)다. min_hold 12분, timeout 16분 안이다.
- 그 뒤 모든 빌리기가 maxWait 3초 뒤 실패한다. 성공 조건(조회 비정상 비율 ≥ 0.5, 3틱)은 두 WAS 풀이 다 찬 뒤 닿는다.

### 9-2. 판정, 강도, 중단 모의

- 강도 하나로 고정: 열린 민원 FOR SHARE, 다섯 표 내보내기, 12분 유지(min_hold 12m, timeout 16m), RuntimeMaxSec 1200, preflight 열린 민원 1,000 행 이상, 조회 색인 유효, 접수번호 조회 분당 450 이하(30초 측정, preflight 와 run 에서 두 번).
- 성공: `lookup_nonok_rate`(loadgen.read_step_status_rate, 접수번호 조회, 로그인 없는 공개 경로) ≥ 0.5 가 3틱. 신청 단계는 쓰지 않는다(로그인 풀린 가상 사용자는 신청을 안 보냄).
- 배제: `achieved_rps` < 2.0 이 2틱(부하가 실제로 끊겼을 때만).
- 필수 중단: `entry_status`(마지막 신청 상태) = 0 이 2틱. 재설계로 신청은 잠금에 걸리지 않는다. 풀이 차기 전 신청은 평소처럼 200, 풀이 찬 뒤는 3초 뒤 500 이다. 0 이 나는 길은 하나뿐이다: 풀을 채운 담당자 처리(두 WAS 합 최대 약 80)가 웹 서버 작업자를 읽기 시간 제한(300초)까지 쥐고, 남는 작업자로 찬 풀 앞의 3초 실패((R + B) × 3)를 받지 못하면 신청이 웹 서버 대기 줄에서 10초를 넘긴다.

웹 서버 작업자 한도 확인: 저장소 `civil-petition/deploy` 에 MPM 설정이 없다(`grep -rn -i 'MaxRequestWorkers\|mpm_\|ThreadsPerChild\|ServerLimit' civil-petition/deploy` 0줄, `steps/web.sh:3` 은 proxy 계열 a2enmod 만). VM 은 Ubuntu 24.04(`docs/spec-testbed-vm-3tier.md:48`)이고, 그 apache2 패키지(noble-updates 2.4.58-1ubuntu8.x)의 mpm_event.conf 가 ThreadsPerChild 25, MaxRequestWorkers 150 이며 postinst 가 mpm_event 를 켠다(평가 review-fix02c 가 패키지를 받아 풀어 확인, `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/review-fix02c-verdict.md` 5번). 119 에 남은 web01, websvr01 로그 자료(11-30 16:44 KST 부터, 그 전 날짜 칸은 119 에 없다)로는 12-09 까지 web01, websvr01 의 AH00484, MaxRequestWorkers, 'scoreboard is full' 줄이 0건이라 포화 실측은 없다(2026-12-31 고침: 옛 문장 '11-01 뒤 0건' 은 실제로 본 구간보다 넓게 적었다. web01 오류 로그 감시는 error 줄만 보내고 첫 줄이 12-08 12:36 KST 라 그 앞의 0건은 감시가 보내지 않았을 가능성과 가를 수 없다. web01 의 포화 없음을 가를 수 있는 근거는 §9-6 끝의 프로세스 1분 집계다. websvr01 오류 로그 감시(b5d1b809)도 첫 줄이 12-08 12:37 KST 라 같은 한계가 있고 1분 집계는 재지 않았다). 모의는 150 으로 두고, 여유를 보려고 140 도 돌렸다. 읽기 상한은 §4 의 10번대로 300초다.

모의(`/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/fix02/sim-F86-R-v3/`: `sim3.py` 는 `sim-F86-R-v2/sim2.py` 에서 웹 서버 읽기 상한 PROXY_TO 를 30 → 300초, 모의 길이를 t0 뒤 420 → 660초로만 바꿨다. 시각별 훑기 `sweep3.py`, 신청 걸린 시간 `latency3.py`, 첫 5xx `first5xx.py`, 한꺼번에 돌린 `runall.sh`): k6 두 시나리오 baseline R, browse B, 일정 간격 도착, 가상 사용자 시나리오마다 150, 모자라면 반복 버림, 부하기 시간 제한 10초, 서버는 버려진 요청도 처리, 웹 서버 작업자 150 FIFO, 읽기 상한 300초, WAS 풀 40, maxWait 3초, 읽기 연결 2~10ms, 구절 검색 지수 평균 70ms, 틱 15초 무작위 위상, t0 뒤 담당자 처리 POST 가운데 고정 행 몫 F_PIN 만 연결을 끝까지 쥠, 신청 3ms.

| KST 시각 값 | baseline R | browse B | 접수번호 조회/분(0.30R + 0.45B) | 2틱 연속 0 (F_PIN 1.0 / 0.85 / 0.6, 작업자 150, 200회) | 2틱 연속 0 (F_PIN 1.0, 작업자 140, 100회) | 성공 도달 중앙값, 95% 분위 초(1.0 / 0.85 / 0.6) |
|---|---|---|---|---|---|---|
| 4 | 5 | 10 | 360 | 0 / 0 / 0 | 0 | 199, 226 / 223, 258 / 299, 351 |
| 5 | 6 | 11 | 405 | 0 / 0 / 0 | 0 | 174, 196 / 195, 225 / 254, 293 |
| 6 | 7 | 14 | 504 | 0 / 0 / 0 | 0.97 | 156, 177 / 175, 202 / 225, 266 |
| 7 | 9 | 18 | 648 | 1.0(100회, 0 한 틱 평균 11.7) | | 135, 148 |

t0 뒤 신청 걸린 시간(`latency3-f1.0.out`, F_PIN 1.0, 시각마다 60회): 4시 값 신청 15,953, 5시 값 18,934, 6시 값 22,218 모두 10초 시간 초과 0, 8초 넘음 0, 최대 3.0초, 웹 서버 대기 줄 0.

- 평가 review-f86r2b 의 같은 300초 모의(다른 시드, `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/review-f86r2b-sim.Y68G/`)도 0, 7, 8, 9, 23시 값 1.0, 4, 5, 6시 값 0 이었다. 까닭: 풀을 채운 담당자 처리 약 80 이 작업자를 300초 쥐어 남는 작업자 약 70 으로 (R + B) × 3초를 받아야 하는데 7시 값(27 rps, 약 81)부터 넘친다. 6시 값(21 rps, 약 63)은 여유가 약 7% 라 작업자 140 에서 0.97 이 된다. 4시 값(15 rps, 약 45), 5시 값(17 rps, 약 51)은 여유가 크다.
- 작업자 여유(평가 review-f86r2c 의 같은 300초 모의, 다른 시드): 작업자 한도 150 에서 최대 점유는 4시 값 126, 5시 값 132 다. 5시 값 고정 행 몫 1.0 에서 작업자 130 은 2틱 연속 0 이 0(대기 줄 평균 최대 57), 125 는 1.0, 120 은 4시 값도 1.0 이다. 여유는 약 18~24개(약 15%)이고 경계가 가파르다. 한도 150 은 Ubuntu 패키지 기본값을 풀어 확인한 값이라 그대로 두고, 첫 실행에서 작업자 여유를 잰다(§9-4 6번).
- 옛 모의(`sim-F86-R-v2`, 읽기 상한을 30초로 잘못 둠)의 "모든 시각 0" 은 버린다. 그 결과 파일은 기록으로 남는다.
- **preflight 조회 상한 분당 450**: 4시 값 360, 5시 값 405 만 통과시키고 6시 값 504 부터 거절한다. 30초 측정의 흔들림(5시 값 약 202건, 표준편차 약 14, 약 7%)으로 5시 값이 상한을 넘어 한 번 재기에 거절될 확률은 약 5%(z 약 1.6, 두 번 재므로 합쳐 약 10%)이고, 6시 값이 두 번 다 통과할 확률은 약 0.2%(한 번 약 4.5%)다. 거절은 주입하지 않을 뿐 장애를 내지 않는다. 측정 식은 db01 실측과 맞다: 2026-12-10 00:10 KST 의 60초 접수번호 색인 읽기 1,023(그때 돌던 23시 값, 식 1,035).
- **preflight 열린 민원 하한 1,000**: 고정 행이 적으면 함이 비는 부서가 늘고 고정 안 된 새 행 몫이 커져 풀이 늦게 찬다(고정 행 몫 0.6 모의도 성공 도달 95% 분위 약 6분 안). 지금 3,020, 모의 기대 2,400~2,700 이라 평시에는 거절하지 않는다.
- **녹화 시각**: 상주 부하 k6 1시간 반복이 약 xx:37 에 시작해 그 시각의 값이 돈다(77bb1be 적용 14:36~14:38 KST 기준, 부하기 재시작마다 바뀜, 119 web01 송신 계열의 23:37, 00:37 계단으로 평가가 확인). 조회 상한 아래 값은 4시 값(약 04:37~05:37)과 5시 값(약 05:37~06:37)이다. 02:20~05:00 야간 보관 배치와 03:30 백업 뒤여야 하고, 장애 구간이 k6 반복 시작(xx:37)을 품지 않아야 하므로(평가 권고: 풀이 찬 동안 k6 가 새로 시작하면 setup() 의 공개 검색(`civil-petition/loadgen/script.js:121-128`)이 실패해 가장 최근 접수번호가 시드 값(200만)으로 떨어지고, 신청하지 않는 browse 가상 사용자는 그 번호대를 골라 보관 배치가 옮긴 옛 번호의 404 가 늘어(read_nonok_rate 는 404 도 셈) 회복 조건(조회 비정상 비율 < 0.1)이 그 1시간 동안 늦어질 수 있다) **주입을 KST 약 05:40~06:15** 에 한다(장애 구간, 주입 ~ cleanup 약 12분과 회복 몇 분이 05:40~06:35 안). 4시 값 창(05:00~05:37)은 앞 구간(pre_window 10분, clean_window 30분)이 보관 배치에 걸리고 장애 구간이 05:37 을 품기 쉬워 쓰지 않는다. preflight 가 6시 값부터 거절하므로 note 의 시각을 어겨도 중단 위험 쪽으로 가지는 않는다.
- 2026-12-21 정정(위상 실측): ld-01(a99fc84) OOM 고침 뒤 부하기 저널 'starting 1h k6 run' 실측: T(civil-petition) 12-21 15:41:18, 16:41:18, 17:41:19 KST, S(civil-petition-sms) 15:41:16, 16:41:16, 17:41:17 KST. 반복마다 0~1초씩 늦어진다. 고정값으로 둔다(tb-master). 이 줄의 xx:37, 04:37~05:37, 05:37~06:37 은 지금 xx:41:18, 04:41~05:41, 05:41~06:41 이다.
- **성공과 회복이 그 창에서 서는가**: 5시 값 성공 도달 중앙값 약 3~4분, 95% 분위 약 5분(고정 행 몫 0.6 에서 293초)이라 12분 유지 안에 닿는다. cleanup(주입 + 12분, 늦어도 06:27) 뒤 행 잠금이 풀리면 기다리던 담당자 처리가 끝나 풀이 비고 그다음 조회부터 성공하므로, 회복 조건(조회 비정상 < 0.1 이 2틱, 10분 안)은 06:37 k6 재시작 전에 선다. 06:37 에 k6 가 새로 시작해도 그때는 풀이 비어 setup() 검색이 성공한다.
- 옛 1차 표(30초 가정)의 KST 0, 8, 9, 10, 12, 14, 16, 23시 값 행과 신청 걸린 시간 표는 이 정정으로 근거에서 뺐다(결과 파일 `sim-F86-R-v2/sweep2-*.out`, `latency2-f100.out` 은 남김).

### 9-5. 로그 감시 전달 밀림과 회복 근거 (1차 평가 차단 반영)

- 실측(119, 12-08 F80-H 꼴 녹화, 실행 11:47~11:58 UTC): 두 WAS 앱 로그 감시(`5aad9fbb`, `e466fa3e`)는 11:48~12:22 UTC 내내 수집 분당 중앙값 836, 최대 840줄로만 들어왔고(합 29,322, 29,319), 본문 시각 11:57 인 줄이 수집 12:20:42~12:23:44 UTC 에 왔다(약 26분 밀림). 그때 생산은 사건당 약 4줄(머리, 예외, Caused by 둘)로 분당 약 2,880줄이었다. web01 접근 로그 감시(`d510390b`)는 12분 동안 수집 분당 중앙값 1,451.5, 최대 1,455줄(합 14,661)로 평평해 이 감시도 상한에 닿아 있었을 수 있다. 앞선 시트의 "분당 약 1,450줄 상한" 은 이 web01 값이고 앱 로그 감시에는 맞지 않았다.
  ```
  SELECT target_id, count() mins, min(c), median(c), max(c), sum(c) FROM (SELECT target_id, toStartOfMinute(timestamp) m, count() c FROM lucida.lucida_logs_local WHERE timestamp_date='2026-12-08' AND timestamp BETWEEN toDateTime('2026-12-08 11:47:00') AND toDateTime('2026-12-08 12:25:00') AND target_id IN ('5aad9fbb-...','e466fa3e-...','d510390b-...') GROUP BY 1,2) GROUP BY 1
  SELECT target_id, min(timestamp), max(timestamp), count() FROM lucida.lucida_logs_local WHERE timestamp_date='2026-12-08' AND timestamp > toDateTime('2026-12-08 11:40:00') AND timestamp < toDateTime('2026-12-08 12:30:00') AND target_id IN ('5aad9fbb-...','d510390b-...') AND body LIKE '2026-12-08 11:57%' GROUP BY 1   -- 5aad9fbb 12:20:42 ~ 12:23:44, 454줄
  ```
- 녹화는 이 표를 수집 시각으로 자르고 끝이 cleanup 뒤 30분이다(평가 확인: `scripts/capture-eval-case.sh` 의 시각 조건, 러너 live_queue). 그래서 수집이 밀리면 회복 줄이 녹화 밖으로 나가고, 수집 시각으로는 작업이 끝난 뒤에도 앱 오류가 이어져 보인다.
- 셈(F86-R, 풀이 찬 뒤 WAS 마다 거의 모든 요청이 3초 뒤 실패하고 실패마다 ERROR 머리, 예외, Caused by 와 느린 요청 WARN 약 4줄, 앱 로그 감시 분당 약 840줄): 풀이 찬 뒤 남은 장애 길이(12분 - 풀이 차는 시간)와 WAS 마다 요청 (R + B)/2 로

(아래 표의 8, 0, 9, 23시 값은 2차 정정 뒤 허용 시각이 아니다. 허용 시각은 4, 5시 값이다.)

| 시각 값 | WAS 마다 요청/초 | 앱 로그 생산/분 | 풀 찬 뒤 길이 | 앱 로그 밀림(cleanup 때) | web01 5xx 생산/분 | web01 밀림(상한 1,450 가정) |
|---|---|---|---|---|---|---|
| 4 | 7.5 | 약 1,800 | 약 7~8분 | 약 8~9분 | 약 900 | 없음 |
| 5, 6 | 8.5~10.5 | 약 2,000~2,500 | 약 8~9분 | 약 11~18분 | 약 1,000~1,260 | 없음 |
| 8, 0 | 17 | 약 4,100 | 약 10분 | 약 39분 | 약 2,040 | 약 4분 |
| 9, 23 | 21.5 | 약 5,200 | 약 10분 | 약 51분 | 약 2,580 | 약 8분 |

  허용 시각(4, 5시 값)은 앱 로그 회복 줄이 녹화 끝(cleanup 뒤 30분) 안에 들 만하다(밀림 약 8~14분). 그래도 정답지는 그 줄을 '녹화 안에 있으면' 조건으로만 쓴다. web01 접근 로그는 그 시각에 밀리지 않을 것으로 본다(생산 분당 약 900~1,020).
- 그래서 고쳤다(정답지): 회복 근거는 "web01 5xx 가 줄 본문 시각으로 그친다" 로, 앱 로그의 분 단위 느린 요청 줄은 "녹화 안에 있으면" 조건으로만 쓴다. 막힌 것이 기존 민원 행의 갱신이라는 감별은 일찍 오는 근거로 옮겼다: **web01 접근 로그 감시의 5xx 를 줄 본문 시각(combined 의 %t, 요청을 받은 시각, `templates/web/petition-site.conf:20` CustomLog combined)으로 줄 세우면 가장 이른 /petition/api 5xx 줄들은 담당자 처리 POST 다.** 인과: 풀은 기다리는 담당자 처리로만 차므로 풀을 채운 담당자 처리 요청은 다른 경로가 풀 기다림으로 실패하기 전에 받아졌고, 그 요청은 웹 서버 읽기 시간 제한(Ubuntu 기본 Timeout 300초, §4 의 10번)에 5xx(502 예상)로 끝난다. 그 줄은 받은 지 약 5분 뒤에 파일에 쓰이므로 파일 순서(수집 순서)로는 풀이 찬 뒤의 다른 경로 3초 실패 줄이 먼저 쓰인다. 그래서 근거는 본문 시각(받은 시각)으로만 적는다. 풀이 차기 전에는 다른 경로가 실패할 까닭이 없다(평시 web01 5xx 0).
- 모의 확인(웹 서버가 요청을 읽은 시각으로 5xx 줄을 줄 세움, 시각 값마다 40회). 2차 정정 뒤 읽기 상한 300초 모의 `sim-F86-R-v3/first5xx.py`(결과 `first5xx3-f0.6.out`, `first5xx3-f1.0.out`): 4, 5시 값, 고정 행 몫 0.6, 1.0 모두 가장 이른 5xx 가 처리 POST 인 몫 1.0, 다른 경로 첫 5xx 앞의 처리 POST 5xx 줄 수 최소 60~62, 본문 시각 간격 최소 82~141초(0.6: 4시 값 136초, 5시 값 141초, 1.0: 4시 값 99초, 5시 값 82초). 아래는 1차(읽기 상한 30초 가정) 결과 `sim-F86-R-v2/first5xx-f060.out`, `first5xx-f100.out` 로, 순서 결론은 같다(평가 review-f86r2b 도 30초와 300초 모두 1.0 을 다른 시드로 재현):

| 고정 행 몫 | 시각 값 | 가장 이른 5xx 가 처리 POST 인 몫 | 다른 경로 첫 5xx 앞의 처리 POST 5xx 줄 수(최소, 중앙) | 처리 POST 첫 5xx 와 다른 경로 첫 5xx 의 본문 시각 간격(최소, 중앙) |
|---|---|---|---|---|
| 0.6 | 4 | 1.0 | 59, 72 | 139초, 218초 |
| 0.6 | 5 | 1.0 | 65, 75 | 138초, 183초 |
| 0.6 | 9 | 1.0 | 62, 74 | 59초, 79초 |
| 1.0 | 4 | 1.0 | 64, 75 | 101초, 132초 |
| 1.0 | 5 | 1.0 | 63, 73 | 75초, 102초 |
| 1.0 | 9 | 1.0 | 61, 74 | 36초, 46초 |
| 1.0 | 0 | 1.0 | 53, 72 | 42초, 60초 |

  300초 모의에서 기다린 처리 POST 의 5xx 는 받은 지 약 300초 뒤 쓰인다(풀이 찬 뒤 3초 실패한 처리 POST 는 더 일찍 쓰인다, 4시 값 고정 행 몫 1.0 의 가장 이른 처리 POST 5xx 쓰기 t0 + 131초). 잠금이 12분이라 풀을 채운 처리는 모두 300초를 넘겨 기다린다(4시 값 고정 행 몫 0.6 에서도 풀을 채우는 요청은 약 6분 안에 받아진다). web01 접근 로그 감시는 12-08 에 줄이 왔다(§7).

### 9-3. 되살리기 길

cleanup: 유닛 멈춤(psql 과 xz 가 끝나고 백엔드가 COPY 중 클라이언트를 잃어 트랜잭션 중단), application_name records-export 세션 pg_terminate_backend, 파일 지움, 유닛 없음 확인. 행 잠금이 풀리면 기다리던 담당자 처리가 곧바로 끝나 풀이 빈다(WAS 재시작 불필요). 가드(U8, 기한 = 최대 주입 시간 + 여유)도 같은 일을 한다. 작업이 스스로 끝나도 파일이 남아 상태가 ours 이고 cleanup 이 지운다. 디스크: 압축 결과 약 250 MB 남짓(표본 압축비 7~45배), /pgdata 여유 85 GB. 시험(§12)이 정상 cleanup, 작업이 스스로 끝남, 재부팅 뒤(유닛과 세션과 가드 파일이 사라지고 출력 파일만 남음), 남은 가드 파일(낡은 상태 파일) 뒤 preflight 와 다시 걸기, 가드 발동 다섯 경우를 확인한다.

### 9-4. 첫 실행 확인 항목 (아직 실측 없음)

1. 작업 길이(설계 약 15분, 12분 cleanup 전에 끝나지 않는지)와 xz CPU 가 프로세스 표본, 계열에 보이는지
2. WAS 마다 db01:5432 연결이 풀 상한 40 근처까지 오르는지와 걸린 시간(설계 몇 분, 5시 값 모의 중앙값 약 3~4분, 95% 분위 약 5분)
3. web01 접근 로그 감시에 담당자 처리 POST 5xx 줄이 오는지와 그 상태코드(웹 서버 읽기 시간 초과 502 예상, 받은 지 약 5분 뒤 파일에 쓰임. 풀이 찬 뒤 3초 실패한 처리 POST 는 500), web01 오류 로그의 읽기 시간 초과 줄 꼴(AH01102 '(70007)The timeout specified has expired ... error reading status line', AH00898 'Error reading from remote server returned by <uri>' 꼴 예상, 평가 docker 시험 꼴)
4. 앱 로그 문구: 'Unable to fetch a connection in 3 seconds'(Tomcat JDBC 'Timeout: Pool empty'), 신청과 처리 500 의 원인 문구(CannotCreateTransactionException 은 ApiExceptionHandler 를 거치지 않아 ErrorPageFilter ERROR 로 남는다, 12-08 실측 꼴)
5. 줄 본문 시각으로 가장 이른 web01 5xx 가 담당자 처리 POST 인지(§9-5), 앱 로그의 회복 줄이 녹화 안에 들어오는지(수집 밀림, 시각 값별 셈 §9-5)와 분 단위 느린 요청 줄이 담당자 처리 POST 뿐인지, 그 status 값(클라이언트가 떠난 뒤 응답을 쓰므로 200 이 아닐 수 있다), 줄 수(고정 행 몫 짐작)
6. entry_status 0 이 나지 않는지, preflight 와 run 이 적은 조회 측정값(5시 값 기대 약 405)과 고정 행 수, 웹 서버 작업자가 차지 않는지(web01 오류 로그 AH00484 없음. 부모가 녹화 전에 이미 AH00484, AH10159 를 찍었으면 이 근거는 쓸 수 없으니 §9-6 끝 앞으로 볼 항목대로 process_snapshot 의 web01 apache2 프로세스 수와 AH03490 을 본다. 프로세스 수가 상한 프로세스 수(부모 1 + MaxRequestWorkers / ThreadsPerChild: 150 이면 7, 지금 web01 의 400 이면 17)보다 표본 시각마다(분에 한 번) 작으면 그 표본 시각에 작업자가 차지 않은 것이고, 상한 프로세스 수에 닿거나 넘으면(graceful reload 중에는 옛 자식이 남아 넘을 수 있다) 판단할 수 없다. 포화가 끝나 쉬는 작업자가 MaxSpareThreads 75 를 넘으면 event MPM 은 자식 3 까지 줄이므로 표본 사이의 짧은 포화는 프로세스 수에 남지 않을 수 있다. F86-R 은 담당자 처리가 작업자를 300초 쥐어 포화가 몇 분 이어진다. 12-11 녹화는 150 설정에서 7 에 닿았다. 장애 동안 web01 접근 로그 5xx 분당 줄 수로 3초 실패의 양을 보고 작업자 여유를 셈. 모의 최대 점유 5시 값 132/150, 125 에서 필수 중단)
7. syslog 에 유닛 시작, 멈춤 줄이 둘 다 오는지('Stopping', 'Stopped' 또는 'Deactivated successfully')
8. cleanup 이 작업을 멈출 때 내보내기 세션 하나가 PostgreSQL FATAL 을 남기는지('connection to client lost' 또는 'terminating connection due to administrator command'), 그 밖에 FATAL 이 없는지
9. 로그 감시 전달: §7 의 감시(앱 로그 둘, web01 접근, 오류, Tomcat 접근 둘, PostgreSQL)는 12-08 에 줄이 왔고 12-09 평시에는 맞는 줄이 없어 0 이다. 녹화에서 줄이 오는지 확인하고, 안 오면 정답지 must_support 3, 4, 6번을 사람이 다시 본다. 수집 속도: 12-08 실측 앱 로그 감시 분당 약 840줄, web01 접근 로그 감시 분당 약 1,450줄(§9-5). 녹화에서 두 감시의 수집 분당 줄 수와 본문 시각 대비 밀림을 재어 §9-5 셈과 맞춘다
- **2026-12-11 첫 녹화 관측(정답지 문구 보정 근거)**: 녹화 case-f86-r-v4-7a7d053e(실행 F86-R-run-7a7d053e, 주입 05:41:32 KST, 검증 testbed-ops/verifications/2026-12-11-0639-F86-R-run-7a7d053e.md). 1: 유닛은 스스로 끝나지 않고 cleanup 이 11분 40초에 멈춤, xz 12표본. 2: 풀 40 도달 was02 t1 뒤 1분 49초, was01 3분 19초. 3: 담당자 처리 POST 5xx 는 웹 서버 읽기 시간 초과 502 80줄(AH01102 (70007), AH00898 각 80줄)뿐, 받은 지 300초 뒤 쓰임. 4: 읽기 503, 신청 500(ErrorPageFilter 'Could not open JDBC Connection for transaction')은 예상과 같고 처리 500 은 0줄: 풀이 찬 뒤 담당자 여정은 앞 단계 함 열기 GET 이 503 으로 끝나 처리 POST 를 보내지 않았다. 그래서 정답지 description, cause(영문과 _ko), §1, §7 단계 1 의 '신청과 처리 500' 을 고쳤다. 5: 가장 이른 web01 5xx 는 담당자 처리 POST, 다른 경로 첫 5xx 보다 75초 앞. 회복 느린 요청 80줄 녹화 안. 6: entry_status 0 없음, web01 바쁜 작업자 추정 약 130/150(AH10159 1줄, AH00484 없음. 이 '없음' 의 뜻의 한계는 §9-6 끝 참고), preflight 조회 측정값과 고정 행 수는 기록 없음. 7, 8: 유닛 시작과 멈춤 줄 둘 다, FATAL 은 멈출 때 'connection to client lost' 1줄. 9: 일곱 감시 모두 줄이 왔다(두 WAS 앱 로그 감시 최대 밀림 11.4분, 13.0분)

### 9-6. 첫 녹화 뒤 시각, 부하 조건 재검토와 웹 서버 감별 줄 (2026-12-11)

근거: 검증 `~/dev/testbed-ops/verifications/2026-12-11-0639-F86-R-run-7a7d053e.md`(0절, 7절)와 119 재조회(2026-12-11 20시대 KST, 모두 읽기 전용, 날짜 분할 조건).

| 질문 | 재조회 결과 | 판단 |
|---|---|---|
| web01 작업자가 실제로 얼마나 찼나 | `process_snapshot`(toDate(ts)='2026-12-10', web01 apache2, 분별 프로세스 수와 스레드 합): 20:41 UTC 3개 55 → 20:42 4개 82 → 20:43 6개 136 → **20:44 ~ 20:47 7개 163**(부모 1 + 자식 6 x 25 작업자 = 한도 150 을 다 띄움) → 20:48 ~ 20:53 6개 136 → 20:54 4개 82 | 검증 보고서 추정(바쁜 작업자 약 130/150)과 같다. 모의(§9-2, 5시 값 최대 점유 132)와 맞는다 |
| AH10159 가 119 에 닿나 | `lucida_logs_local`(timestamp_date 12-10 ~ 12-11, log_monitor, 본문에 AH10159, AH00484, MaxRequestWorkers): web01 오류 로그 감시 `66b554a1` 에 AH10159 2줄(본문 12-10 20:44:35 UTC 이 녹화, 12-11 07:10:45 UTC 는 F39-P 녹화), **AH00484 1줄(본문 12-11 07:08:04 UTC, F39-P 녹화)**. 감시 패턴 `.*:error\] .*` 에 `[mpm_event:error]` 가 걸려 ERROR 로 들어온다. 119 에 남은 web01 로그 감시 자료(11-30 07:44 UTC 부터, 그 전 날짜 칸은 없다)로는 12-09 까지 둘 다 0줄(2026-12-31 고침: 옛 문장 '11-25 ~ 12-09' 은 실제로 본 구간보다 넓게 적었다. 66b554a1 의 첫 줄은 12-08 03:36 UTC 라 그 앞의 0줄은 감시가 보내지 않았을 가능성과 가를 수 없다, §9-6 끝) | 닿는다. 이 녹화 구간 같은 감시 줄은 AH01102 80, AH00898 80, AH10159 1 뿐이고 AH00484, AH01114, AH00957 은 0 |
| k6 반복 위상이 그대로인가 | `host_connections`(web01 들어온 :80 ESTABLISHED, 12-11 00:00 ~ 20:10 KST 30초 표본)의 계단: 03:36:56, 04:36:56, 05:36:56, 06:36:56, 07:36:56 KST. 12-11 낮에 부하기 재시작 흔적 없음 | 5시 값 반복은 약 05:37 ~ 06:37 그대로다 |
| 2026-12-21 정정(위상 실측) | ld-01(a99fc84) OOM 고침 뒤 부하기 저널 'starting 1h k6 run' 실측: T(civil-petition) 12-21 15:41:18, 16:41:18, 17:41:19 KST, S(civil-petition-sms) 15:41:16, 16:41:16, 17:41:17 KST. 반복마다 0~1초씩 늦어진다. 고정값으로 둔다(tb-master) | F86-R 은 T 라 5시 값 반복은 약 05:41:18 ~ 06:41:18 이다. 하한 05:40 은 반복 시작보다 약 1분 18초 이르고, 상한 06:14 + 20분 + 탐침 1분 = 06:35 는 다음 반복 앞 약 6분, 회복 제한 10분까지 넣으면 06:45 로 반복 시작을 약 4분 넘는다. 시작 창 값은 바꾸지 않았다 |
| 5432 연결(WAS 주소별, db01 쪽) | 12-10 ~ 12-11 KST 시각별 표본당 중앙 5, 05 ~ 08시 5(5시의 40 은 이 녹화) | §9-2 가정(평시 약 5)과 같다 |

시각과 부하 조건은 **바꾸지 않는다**(start_not_before_kst 05:40, start_not_after_kst 06:14, max_reads_per_min 450).

- 까닭: 필수 중단 위험을 정하는 것은 "풀을 채운 담당자 처리(두 WAS 합 최대 약 80)가 300초 쥐는 작업자 + 찬 풀 앞 3초 실패 (R + B) x 3" 이고 이것은 시각 값(R + B)으로만 정해진다. 실측(5시 값 약 130/150)이 모의와 맞아 모의의 경계(5시 값에서 작업자 한도 125 아래면 중단)를 믿을 수 있고, 실제 한도 150 은 패키지 기본값이라 여유는 추정 약 20(13%)이다. 다만 약 130 은 붙잡힌 80 + 3초 실패 약 51 의 추정이고, 실측이 가리키는 것은 "바쁜 작업자 125 초과"(자식 6개 = 150 을 다 띄움, AH10159 는 쉬는 작업자 25 미만. 이 녹화 중 처음 찍힌 줄)이며 "150 미만" 은 AH00484 0줄에 기댄다(이 '없음' 의 뜻의 한계는 §9-6 끝 참고, 녹화 앞 약 10시간은 판단할 수 없다). 곧 여유 1~24 는 그 조건 아래 값이다. 시각 창 안에서는 어느 시각이든 5시 값이라 창을 좁혀도 여유가 늘지 않는다. 더 한가한 4시 값(모의 최대 126)은 05:37 전이라 앞 구간이 야간 보관 배치에 걸리고 장애 구간이 05:37 을 품어 쓸 수 없다(§9-2). 조회 상한 450 은 6시 값(504/분)을 거절해 경계 밖으로 새지 않게 막는 장치라 그대로 둔다(두 번 재어 6시 값이 둘 다 통과할 확률 약 0.2%).
- 남는 위험: 모의에 평시 튐(1분 몰림)이 없어 실제 중단 확률은 모의보다 클 수 있다. 이번 녹화에서 entry_status 0 은 한 틱도 없었다(200 12틱, 500 37틱).

웹 서버 감별 줄을 **더했다**(must_rule_out 7번째, 2026-12-11). 까닭: 작업자 한도 근접 경고 AH10159 는 이 시나리오의 정상 결과(기다리는 담당자 처리가 작업자를 300초 쥠)로 날 수 있고, 같은 web01 에서 F39-P(웹 서버 프록시 대상 오설정)는 AH00484 와 AH01114, AH00957 을 낸다. 그래서 줄은 "AH10159 는 날 수 있으나 AH00484, AH01114, AH00957 이 없고, 읽기, 신청 경로의 5xx 는 두 WAS 가 만들었으며(Tomcat 접근 5xx, 앱 Pool empty), 웹 서버가 직접 낸 5xx 는 WAS 응답 읽기 시간 초과 줄(AH01102, AH00898)을 남긴 담당자 처리 경로 요청뿐이고(AH00898 은 메서드 없이 경로 …/process 만 담는다), 5xx 가 작업 유닛이 끝난 뒤 그친다" 는 녹화마다 확인할 수 있는 조건으로 썼다(다만 'AH00484 가 없다' 는 web01 부모가 녹화 전에 이미 찍었으면 아무것도 말하지 않는다. 이 녹화에서 그 뜻의 한계는 §9-6 끝 참고). AH00484 가 실제로 나면 작업자 한도가 찬 것이라 설계와 다른 장애가 섞였다는 신호가 맞다. 1차 평가(`review-fix07-verdict.md` 항목 3)에서 첫 판 "5xx 는 웹 서버가 아니라 두 WAS 가 만든 것" 이 이 녹화의 web01 접근 로그 담당자 처리 경로 5xx 80줄(웹 서버 300초 읽기 시간 초과)과 어긋난다는 지적을 받아 위처럼 고쳤다. 기록은 story_ko.design_notes 마지막 항목.

AH00484 감별 근거의 녹화 당시 유효성(2026-12-31 확인, tb-master 지시와 결정, 읽기만). 결론: 녹화 앞 빈 구간(11-26 11:20:30 ~ 11-30 16:44 KST, 약 101시간) 가운데 약 92시간은 녹화본 process_snapshot, 이 녹화본 덤프의 SMS 수집 프로세스 표, 119 1분 집계의 자식 수 표본으로 작업자가 찬 적이 없음을 확인했다(작업자 150 일 때 자식 상한은 6 인데, 보인 자식은 많아야 넷이다. 넷은 F72-H 주입 뒤 11-28 11:09:47 ~ 11:18:47 표본뿐이고, 11-28 의 나머지 녹화 표본은 셋, 그 밖의 아는 구간은 둘). 11-30 16:44 부터 이 녹화 주입까지도 119 1분 집계의 자식은 많아야 둘이다. AH00484 줄을 직접 본 것은 아니고 작업자가 차지 않았다는 데서 끌어낸 결론이다. 남는 약 10시간(11-28 녹화 사이 29분, 11-28 23:46 ~ 11-29 09:00)은 판단할 수 없다. 그 구간에도 넷째 자식 행은 없지만, 이 표는 분마다 한 번 찍은 표본이고 web01 한 대의 보고가 분마다 빠짐없이 닿았는지는 행만으로 보일 수 없다(이 구간 안에서 표 전 대상에 마지막으로 본 시각이 하나도 없는 분은 11-29 00:19, 00:20 KST 둘, 119 재부팅 00:19:52). 범인, 인과 방향, 정답지(scenario-metadata.json)는 그대로이고, 이것은 must_rule_out 7번째 줄의 감별 근거 하나에 대한 기록이다.

Apache 2.4.58 event MPM 은 AH00484 와 AH10159 를 부모 프로세스 하나당 한 번만 찍고, 그 표시는 graceful 재기동(매일 logrotate 의 reload 포함)을 넘어 남는다. 그래서 녹화 전에 같은 부모가 이미 찍었으면 녹화 중 "AH00484 없음" 은 아무것도 말하지 않는다.

- 이 녹화(KST 12-11 03:30:42 ~ 06:23:43, 주입 05:41:32) 동안 web01 부모는 pid 122598 하나였다. web01 journal 에서 이 부모는 11-26 11:20:30 KST 의 `systemctl restart apache2`(운영자 sysop 의 petition.conf 백업 되돌림 뒤)로 떴고(녹화본 process_snapshot 의 create_time 11-26 11:20:29 KST, ppid 1 과 같다), 그 뒤 12-11 16:08:00 KST(F39-P 주입 재시작)까지 전체 재시작은 없고 매일 reload 뿐이다.
- 119 의 web01 로그 감시 자료는 11-30 16:44 KST 부터다(119 로그 표 전체는 11-30 15:45:18 KST 부터). 오류 로그 감시 66b554a1 은 error 줄만 보내고 첫 줄은 12-08 12:36 KST 이며, 같은 web01 의 다른 감시 셋은 11-30 16:44:09 부터 줄이 있다. 그래서 11-30 ~ 12-08 의 0줄은 error 줄이 없었다는 뜻과 감시가 보내지 않았다는 뜻을 행만으로는 가를 수 없다(5xx 만 보내는 접근 로그 감시도 첫 5xx 줄이 12-08 12:35:39 KST 라 조용한 기간이었다는 쪽과 맞기는 한다). 그래서 이 구간은 가를 수 있는 자료로 본다: 119 의 프로세스 1분 집계(process_rollup_1m, 90일 보존, 11-30 16:44 KST 부터)에서 11-30 16:44 ~ 12-11 05:40 KST 의 15,158분 동안 web01 apache2 자식은 분마다 한 번 찍는 표본에서 최대 2개였다(www-data 만 세어 부모는 빠지고, 부모와 합쳐 3. 작업자 150 을 다 띄우면 자식 6, 이 녹화는 주입 뒤 05:43 에 6, 05:44 에 7 프로세스). 1분 표본이지만 event MPM 은 쉬는 작업자가 MaxSpareThreads 75 를 넘을 때만 자식을 줄여 셋째 자식이 다음 매일 reload(09:00 KST)까지 남는다(119 에서 이 녹화 뒤 자식 3 이 12-11 08:59 KST 까지 이어지고 09:00 에 2 로 돌아옴을 확인). 그래서 reload 직전 1분 안의 포화가 아니면 자식 2 를 넘은 흔적이 남는다. 12-08 12:36 부터 이 녹화 주입까지는 오류 로그 감시가 보내고 있었고 122598 의 AH00484, AH10159, AH03490 은 0줄이다. 이 부모의 첫 MPM 경고는 주입 3분 뒤 AH10159(12-11 05:44:35 KST) 한 줄이다.
- 119 에 없는 구간은 11-26 11:20:30 ~ 11-30 16:44 KST(약 101시간)이다. web01 error.log 파일은 logrotate(daily, rotate 14)로 12-17 09:00 KST 앞이 지워졌고, Apache 오류 줄은 journal 로 가지 않는다(journal 은 11-18 01:35 KST 부팅부터 남아 있다). 다만 104 에 있는 같은 기간 녹화본 일곱 개(F72-H 11-28 08:58 ~ 11:49, F57-P, F23-P, F33-P, F06-P 11-28 11:59 ~ 23:46, F60-P, F48-P 11-29 13:10 ~ 19:06 KST, 합 약 20시간 9분)를 2026-12-31 에 parquet 로 다시 쟀다. 66b554a1 줄은 F72-H 의 AH01102 10, AH00898 10 뿐이고 MPM 줄(AH00484, AH10159, AH03490, MaxRequestWorkers, mpm_event)은 일곱 개 모두 0 이다(F72-H 밖의 여섯은 이 감시 줄이 아예 0 이라 감시가 보내지 않은 것과 가를 수 없어 참고로만 쓴다). web01 apache2 프로세스 수는 표본 시각마다 최대 5(작업자 150 을 다 띄우면 부모 1 과 자식 6 으로 7, 이 녹화는 7), 부모는 모두 122598(create_time 11-26 11:20:29 KST)이다. 같은 셋째 자식 논리로 F72-H 첫 표본(11-28 08:59:46 KST, 자식 2개, 둘 다 11-27 09:00:11 reload 에 뜸, 다음 표본 09:00:46 에 11-28 reload 의 새 자식으로 바뀜)은 11-27 09:00 KST reload 부터 F72-H 시작까지를, 11-29 녹화본 둘(최대 3 프로세스, 자식 2, 둘 다 11-29 09:00:11 reload 에 뜸)은 11-29 09:00 KST reload 부터 19:06 까지를, 119 집계 첫 분(11-30 16:44, 자식 2)은 11-30 09:00 reload 부터를 덮는다. 11-28 녹화 사이와 F06-P 뒤는 F72-H 주입(11-28 11:09)으로 자식이 이미 3 이라 이 논리가 닿지 않는다. 녹화본과 합쳐 이 논리로 아는 구간은 약 56시간이다. 나머지는 이 녹화본 `data/postgres.dump` 의 SMS 수집 프로세스 표 `collector_sms_process_snapshot` 으로 본다(2026-12-31 에 그 표만 표준 출력으로 꺼내 읽음). 이 표는 끝난 프로세스 행을 지우지 않고 마지막으로 본 시각(updated_at)을 남긴다(11-20 에 끝난 옛 부모 12055 의 자식 행이 있고, 앞 부모 77324, 113458 아래 11-25 21:34, 23:20, 11-26 09:51 에 넷씩 떠 그 가운데 하나가 5분 안팎 살다 끝난 덧 자식 행도 있다). 부모 122598 아래 자식은 뜰 때(11-26 11:20:29)와 매일 09:00 reload 의 2개씩, F72-H 주입의 2개(11-28 11:09:09, 11:09:11), 이 녹화 주입의 4개(12-11 05:42:27 ~ 05:43:45)뿐이다. 11-26 에 뜬 두 자식(122599, 122601)과 11-29 reload 의 두 자식(168454, 168455)은 수집기가 다음 reload 직전(08:59:56)에 마지막으로 보았고 그 사이 셋째 자식 행은 없다(F48-P 녹화본 덤프의 같은 표도 11-29 까지 같은 목록이다). 이 덤프의 11-30 앞 행은 11-30 에 새로 띄운 119 의 PG 를 F53-R 녹화본 PG 덤프로 채운 것이라(v4 board 305, 324줄) 11-29 19:07 ~ 11-30 09:00 은 복원된 행만 근거다. 그래서 11-26 11:20:30 ~ 11-27 09:00 과 11-29 19:06 ~ 11-30 09:00 도 덮여 아는 구간은 약 92시간이다. 남는 약 10시간(11-28 녹화 사이 넷 합 약 29분, 11-28 23:46 ~ 11-29 09:00)은 자식이 이미 3 이라 셋째 자식 논리가 닿지 않는다. 이 구간에도 넷째 자식 행은 없지만, 이 표는 분마다 한 번 찍은 표본이고 web01 한 대의 보고가 분마다 빠짐없이 닿았는지는 행만으로 보일 수 없다(이 구간 안에서 표 전 대상에 마지막으로 본 시각이 하나도 없는 분은 11-29 00:19, 00:20 KST 둘, 119 재부팅 00:19:52). 덮는 구간도 분에 한 번 찍는 표본과 reload 직전 1분 안의 포화는 남지 않는다는 한계는 위와 같다. 11-28 11:09 뒤 녹화 표본(약 12.1시간)은 자식이 이미 3 이라 셋째 자식 논리가 닿지 않고 분 표본만이 근거라, 표본 사이에 3 에서 6 으로 갔다 3 으로 끝난 포화는 남지 않을 수 있다(이 표에서 본 덧 자식 묶음 다섯은 모두 뜬 뒤 4분 넘게 지나서야 줄었다). 알려진 이 테스트베드 쪽 일인 11-26 15:28:59 ~ 15:34:11 KST 의 두 WAS 재시작(28ab39a 적용, 부모 122598 아래)과 그 뒤 15:34:11 ~ 18:34:11 부하기 350,240 요청(5xx, 응답 없음, 시간 초과 모두 0, v4 board 465, 471줄)은 이제 덮인 구간 안이다. 122598 은 쌍 시험 p11(ProxyPass 설정 변경)의 정리 재시작으로 떴고, 같은 꼴(F39-P 정리 재시작)으로 뜬 새 부모 358976 은 뜰 때 AH00484 를 찍지 않았다(첫 AH00484 는 12-24).
- AH10159 가 이 녹화 중에 처음 찍혔다는 것은 정황일 뿐이다. 새로 뜬 부모 358547(12-11 뜸, 같은 날 찍음)과 358976(12-11 뜸, 12-24 에 첫 AH00484)은 AH00484 를 AH10159 보다 먼저 찍었고, 612475(12-27 뜸, 같은 날 찍음)는 AH10159 4초 뒤 AH00484 를 찍었다.

앞으로 볼 항목(녹화마다): web01 부모가 녹화 전에 AH00484, AH10159 를 찍었으면 이 두 근거는 쓸 수 없다. 그때는 process_snapshot 의 web01 apache2 프로세스 수와 AH03490 을 대신 쓴다. 프로세스 수는 그 녹화 때의 상한 프로세스 수(부모 1 + MaxRequestWorkers / ThreadsPerChild: 150 이면 7, 지금 web01 의 400 이면 17)와 비교해, 표본 시각마다(분에 한 번) 작으면 그 표본 시각에 작업자가 차지 않은 것이고 닿거나 넘으면 판단할 수 없다(표본 사이의 짧은 포화는 남지 않을 수 있다). 부모를 완전히 다시 띄우는 일은 VM 변경이라 사람 결정이다. 2026-12-31 지금 부모 612475(12-27 12:15:35 KST 뜸)는 12-27 16:25:14 KST 에 AH00484 를 이미 찍었다.

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(KnowBe4 2025-10-13, 공식 상태 페이지 사후 보고)와 요소별 대응표, 기전이 같다(내보내기 질의의 공유 잠금 → 동시 갱신이 끝나지 못함 → 요청 시간 초과, 작업을 치우면 회복). 재설계로 잠금 꼴이 원본 원문("These operations held shared locks incompatible with concurrent updates")에 더 가깝다. 증상 성격 차이(풀 증폭)는 §2 에 적음 (원칙 1)
- [x] 분류 장부 갱신(§4-1 행 고침, §6 기록), 묶음 D 19(14%), 정답 위치 내부 배치 작업 4(2%), 서비스 민원 17(가장 적음), 단순 규칙 적중률 판정 통과, 재설계로 축이 바뀌지 않음 (원칙 2)
- [x] 근본 원인 위치: 실행기 계약 `vmdb_lock_executor.py:53-66`, `PIN_ROWSETS`, `EXPORT_PIN_BODY`, 앱 처리 경로 `PetitionRepository.java:78-100`(82행 FOR UPDATE), 함 `:71-76`, 신청 `:29-46`, 풀 `petition-context.xml:9-17`, db01 lock_timeout 0 (G1, §4)
- [x] 근본 원인 흔적 119 조회: syslog_local 유닛 줄 꼴(sysstat, pg-table-stats 의 Starting, Finished 줄이 같은 길로 옴), process_snapshot(db01 xz 10일 1표본), host_connections(5432 WAS 마다 표본당 5.0~5.4) (원칙 3, §7)
- [x] 핵심 증거가 표본 데이터(트레이스, APM)에 있지 않다: 이 도메인에 트레이스, APM 이 없다. 로그 감시(전수), syslog, 연결과 프로세스 표본이다 (원칙 3)
- [x] 계기 흔적: 유닛 시작 줄과 psql, xz 프로세스, xz CPU. 인공 지연 없음(잠금 길이는 실제 COPY 와 압축이 정한다, pg_sleep 없음) (원칙 4)
- [x] 정답이 관제 데이터로 낼 수 있는 결론: "db01 의 내보내기 작업이 기존 민원 갱신을 막아 풀 고갈". 잠금 꼴은 beyond_data (원칙 5)
- [x] 정답지 세 칸: 근본 db01(작업), 계기 비움, 부분 점수 WAS 둘과 웹 (원칙 6, §5)
- [x] 감지, 피해 판정, RCA 증거 구분 (원칙 7, §6)
- [x] 주입 도구가 시나리오 id 를 남기지 않음: 유닛, 설명, application_name, 파일 이름, 스크립트는 업무 말이고 시험이 실행 입력(표준 입력과 인자)에 F86 이 없음을 확인. 실행기 배관(opsjob 의 ssh, sudo)은 rsyslog 첫 규칙이 거른다(설계 §6-2) (원칙 8)
- [x] 피해 계산: 담당자 처리 빈도 실측과 풀 한도, 고정 행 몫, 웹 서버 작업자 한도를 넣은 중단 모의, preflight 조회 상한과 시각 (원칙 9, §9)

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

- PostgreSQL 잠금 대기 줄(`log_lock_waits = on`, 'process N still waiting for ShareLock on transaction M after 1000 ms')은 LOG 수준이라 로그 감시 패턴(ERROR, FATAL, WARNING)에 맞지 않아 119 에 가지 않는다. 고객이 흔히 거는 패턴이고 테스트베드 평시 속성이라 바꾸지 않는다. 이벤트가 구조적으로 잠금을 가리키지 못하는 근거다.
- 프로세스 표본에 명령줄 칸이 없어 psql 이 무엇을 하는지(COPY, FOR SHARE)는 보이지 않는다.
- Tomcat 접근 로그 감시는 5xx 줄만 실어, 풀이 차기 전 신청이 성공했다는 것(200)은 119 에 남지 않는다. 그래서 정답지는 "신청은 분 단위로 기다리지 않았다"를 회복 때 느린 요청 줄로만 쓴다.

## 12. 이번에 바꾼 공용 부분 (지휘 세션 검토)

- `vmdb_executor_common.py`: 파일 끝(기존 정답지 줄 번호가 밀리지 않게)에 `PIN_ROWSETS`(open-petitions: FOR SHARE 질의, 수 세기 질의, 조회 빈도 색인 petition_receipt_no_key), `PIN_PROBE_SECONDS`(30), `export_pin_script`, `EXPORT_PIN_BODY` 덧붙임. 기존 `EXPORT_BODY`, `export_script`, `EXPORT_*` 상수와 다른 몸체 그대로.
- `vmdb_lock_executor.py`: 계약 `F86-R` 을 mode export-pin 으로 바꿈(같은 14줄, 53~66행, 뒤 계약 줄 번호 그대로), `EXPORT_PIN_KEYS`, 모드 목록에 `export-pin`, `check_export_pin`, 분기 두 곳. 옛 모드 `export` 는 동작과 파라미터 그대로이고 계약이 없어진 것만 다르다(그 위 주석을 사실대로 고침).
- preflight(1차 평가 권고 3): 조회 빈도를 재는 색인(petition_receipt_no_key)이 있고 유효한지 먼저 본다(pg_index indisvalid). F81-R 이 이 색인을 지우는 시나리오라, 없으면 조회 수가 0 으로 재져 바쁜 시각 거절이 조용히 풀리기 때문이다. 시험이 색인이 없을 때 거절을 확인한다.
- 시험: `tests/vm_sandbox.py` 의 가짜 psql 에 FOR SHARE 내보내기 스크립트와 열린 민원 수(FAKE_PIN_ROWS) 답을 더함. `test_ready_profile_executors.py`: 옛 export 시험 둘은 F86-R 의 옛 계약 사본(`EXPORT_SHARE_CONTRACT`)으로 그대로 돌림(검사 내용 같음, 시나리오 id 검사는 시험 id 로), F92-R 시험의 "다른 모드 인자 그대로" 줄의 F86-R 기대값을 새 계약으로, 새 시험 셋(export-pin 실행과 되돌림, 재부팅, 낡은 가드 파일, 가드 발동, 작업이 스스로 끝남, 파라미터 거절과 원칙 8).

## 13. 사람이 정할 것, 접속 기록, 검사 기록

- 새 사례군 번호: F69-R 과 같은 원본, 같은 원인의 재발형이지만 F69 의 R, P 가 차 있어 F81-R, F84-R 선례대로 F86 의 R 로 두었다(옛 설계와 같음).
- 재설계 접속 기록(db01, 운영자 계정 sysop, 104 에서 `bash ~/.claude/skills/testbed-scenario-create/scripts/when-outside-recording.sh` 로 감싸 녹화 창 밖 판정을 받고 돌림. 그때 러너 /api/active 비었고 /api/live-queue 는 cycle-1-23f39879 completed):
  1. 2026-12-10 00:10:48 KST(15:10:48 UTC): `ssh -o UserKnownHostsFile=~/.ssh/known_hosts_civil-petition -o BatchMode=yes -o ConnectTimeout=15 -J root@192.168.200.66 sysop@192.168.127.41 'sudo -u postgres psql -X -d petition -f -' < db01-probe.sql`. 스크립트 전문 `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/fix02/f86r-v2/db01-probe.sql`: 맨 앞 `SET default_transaction_read_only = on;`(결과 ro=on 확인) / now() / pg_settings 의 deadlock_timeout, idle_in_transaction_session_timeout, lock_timeout, log_lock_waits, max_connections, statement_timeout / 열린 민원 상태별 수 / 부서별 열린 민원 수 분포 / 고정 질의의 EXPLAIN (ANALYZE, BUFFERS)(FOR SHARE 없이) / pg_stat_user_indexes, pg_stat_user_tables 계수(접수번호 색인 idx_scan, petition n_tup_upd, n_tup_ins, petition_history n_tup_ins) / pg_sleep(60) / 같은 계수 / pg_stat_activity 계정별 수. 쓰기 없음.
  2. 결과 전문 `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/fix02/f86r-v2/db01-probe.out`: 설정 deadlock_timeout 1000ms, idle_in_transaction_session_timeout 0, lock_timeout 0, log_lock_waits on, max_connections 200, statement_timeout 0. 열린 민원 IN_PROGRESS 315, RECEIVED 2,705. 부서 분포 최소 0, 10% 0, 50% 7, 90% 24, 최대 106, 0 인 부서 32, 10 미만 182, 부서 300. 고정 질의 Index Scan using petition_dept_status_created_idx, rows 3,022, 135.6ms, shared hit 40,957. 계수 15:10:49.879 UTC → 15:11:49.939 UTC: idx_scan 10,651,017 → 10,652,040(+1,023), n_tup_upd 3,168,915 → 3,169,008(+93), petition n_tup_ins 4,640,943 → 4,641,020(+77), petition_history n_tup_ins 10,306,489 → 10,306,659(+170). 세션 petition_app idle 9, active 1, postgres psql 1(이 조회).
  3. 이 접속의 sudo 줄(`sudo -u postgres psql -X -d petition -f -` 한 줄)은 119 의 db01 auth.log 감시에 평시 잡음으로 남는다. 보이는 문장에 ALTER 는 없다.
- 로컬 시험: 104 docker `postgres:16` 컨테이너 하나(메모리 512m, CPU 1), §4 의 3번. 기록 `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/fix02/f86r-v2/pgtest-forshare.md`. 컨테이너는 시험 뒤 지웠다.
- 원본 원문 재확인: 2026-12-09 web-fetch 로 공식 상태 페이지를 한 번 읽음(§2 인용).
- 검사 5개(2026-12-09 밤, 커밋 전 작업 트리 `~/dev/testbed-create/fix02/`): `python3 -m unittest discover -s scripts/scenarios/tests -q` 1089 OK(749초), `bash scripts/scenarios/test-scenarios.sh` 통과, `generate-manifests.py --check` 160 PASS, `compile-plan.py --scenario f86-r-petition-audit-export-share-lock-stalls-writes` 통과, 러너 `uv run pytest tests -q` 838 passed. 그 뒤 story_ko 전파 단계 글만 고쳐 정답지 시험(test_answer_keys 23개), test-scenarios.sh, manifest 검사, compile-plan 을 다시 통과.
- 1차 평가(review-f86r2, 차단 1 권고 4) 반영 뒤 검사 5개(2026-12-10 새벽 KST): unittest 1089 OK(742초), test-scenarios.sh 통과, manifest 검사 160 PASS, compile-plan 통과, 러너 pytest 838 passed.
- 2차 평가(review-f86r2b, 차단 1 권고 1) 반영: 웹 서버 읽기 상한 300초로 모의를 다시 돌리고(`sim-F86-R-v3`), 조회 상한 1,100 → 450, 녹화 주입 KST 약 05:40~06:15, "30초", "23~10시 값", "504 예상" 문장을 고쳤다. 최종본 검사 5개(2026-12-10 KST): unittest 1089 OK(757초), test-scenarios.sh 통과, manifest 검사 160 PASS, compile-plan 통과, 러너 pytest 838 passed(러너 pytest 도중 메인 워크트리 쪽 unittest 하나가 겹쳐 떴다. 결과는 통과).
