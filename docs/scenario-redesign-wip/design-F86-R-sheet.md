---
title: F86-R 설계 시트, 민원 포털 DB 서버에서 감사 자료 내보내기 작업의 표 잠금이 쓰기를 세워 연결 풀이 고갈됨
status: Draft
owner: project
last_reviewed: 2026-12-09
tags:
  - scenario
  - design
  - lock
  - batch
  - civil-petition
summary: 민원 포털(civil-petition) DB 서버 db01 에서 감사 자료 내보내기 작업이 다섯 표의 사본을 맞추려고 한 트랜잭션에서 SHARE 잠금을 잡은 채 약 15분 동안 COPY 를 xz 로 내보내, 신청과 담당자 처리가 빌린 풀 연결을 쥔 채 기다리고 두 WAS 풀이 약 20초 안에 차 포털 전체가 503, 500 을 낸다. 원본 KnowBe4 2025-10-13.
---

# F86-R 설계 시트

- id `F86-R`, slug `f86-r-petition-audit-export-share-lock-stalls-writes`, 도메인 `civil-petition`(SMS + NMS 테스트베드)
- 지시: 이번 실행 반복 1(전체 목표 VM 테스트베드 두 도메인 20개, 이번 반복 도메인 civil-petition)
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드, 녹화 대기 큐에 추가(note: 녹화 시각 KST 14~18시)
- 주입 수단: 기존 실행기 `vmdb.lock` 에 새 모드 `export`(이름 붙은 유닛으로 도는 psql 내보내기, 표 잠금을 쥔 채 COPY 를 xz 로)와 첫 계약. 기존 모드(lock, drop-index)의 동작과 파라미터는 그대로다. 러너 코드 변경 없음, 66 도우미 변경 없음, 앱과 기본 설정 템플릿 변경 없음

## 1. 요약과 비유

민원 포털은 웹(web01), WAS 두 대(was01, was02), DB(db01) VM 이 라우터(rt-core01)로 이어진 전통 3계층이고 SMS 와 NMS 로만 관제된다. 두 WAS 는 Tomcat JDBC 풀(minIdle 5, maxActive 40, maxWait 3초)로 db01 의 PostgreSQL 16 에 붙고, 문장, 잠금, 읽기 시간 제한은 없다.

db01 에서 감사 부서에 줄 자료를 내보내는 작업(이름 붙은 유닛 `records-audit-export`)이 시작된다. 스크립트는 다섯 표(민원, 처리 이력, 답변, 보관 민원, 보관 이력)의 사본이 서로 맞도록 한 트랜잭션에서 `LOCK TABLE ... IN SHARE MODE` 를 잡고, 다섯 표를 차례로 `COPY ... TO STDOUT` 해 xz 로 압축한다. SHARE 잠금은 읽기를 모두 통과시키지만 쓰기(INSERT, UPDATE, DELETE 가 잡는 ROW EXCLUSIVE)와는 맞지 않는다. 글이 약 3.24 GB 이고 db01 에서 xz 가 1.8~8.4 MB/s 라 사본과 잠금이 약 15분 간다. 그동안 민원인의 신청과 담당자 처리가 빌린 풀 연결을 쥔 채 잠금을 기다리고, 바쁜 시간에는 WAS 마다 풀 40 이 약 15~20초 안에 기다리는 쓰기로 찬다. 그 뒤로는 읽기를 포함한 모든 요청이 연결을 3초 기다리다 실패한다(읽기 503, 신청과 처리 500). DB 서버는 멀쩡하다: CPU 는 xz 코어 하나, 메모리 평평, postmaster 그대로, 작업을 멈출 때까지 PostgreSQL FATAL 없음. 기다리는 쓰기는 기다리는 동안 로그를 남기지 않아, 앱 로그에는 풀이 찬 뒤 모든 경로의 3초 실패가 같은 때 나온다. 쓰기가 먼저 멈췄다는 근거는 회복 때 남는다(§7 7단계). 12분 뒤 작업을 멈추면 기다리던 쓰기가 한꺼번에 끝나고 같은 분에 회복한다.

비유: 도서관이 장부 다섯 권을 복사하는 동안 "아무도 장부에 쓰지 마시오" 팻말을 걸었다. 읽는 사람은 들어가지만 쓰려는 사람은 창구 번호표를 쥔 채 줄을 선다. 창구 번호표가 40장뿐이라 쓰려는 사람들이 번호표를 다 쥐고 서 있으면, 읽기만 하려는 사람도 번호표를 못 받아 돌아간다. 복사가 끝나 팻말을 떼야 줄이 풀린다.

## 2. 원본 사례

**KnowBe4, 2025-10-13**, 상태 페이지 사고 "KSAT & PhishER - Login Issues"(사후 보고 게시 2025-10-27), [공식](https://status.knowbe4.com/incidents/mm0hdhwtjzrz). 자료 문서 `ref-real-world-incidents.md` M20 표에 이미 있다(이번에 더하지 않음).

출처가 말한 것: 10월 13일 19:30~21:58 UTC 캐나다(CA) 지역에서 KSAT, PhishER 콘솔 로그인 실패와 시간 초과. 그날 앞서 배포한 새 데이터 내보내기("data processing") 작업이 공유 인증 표에 무거운 질의를 돌렸고("intensive queries against shared authentication tables"), 그 질의가 동시 갱신과 맞지 않는 공유 잠금을 만들어 로그인과 등록 갱신이 끝나지 못함. 제외 필터가 운영 스키마 이름 불일치로 듣지 않아 큰 이진 열까지 처리하다 작업이 죽고 다시 뜨기를 되풀이하며 핵심 표의 잠금을 계속 다시 잡음(2차 원인). 탐지는 DB 층에서 시간 초과하는 인증 요청 감시였고, 처음엔 캠페인 갱신 적체와 DB 포화를 의심했으며 "The lack of targeted database lock monitoring delayed the identification of the blocking component". 완화는 CA 에서 그 작업을 치운 것(21:58 UTC)으로 잠금이 풀리고 로그인이 곧바로 회복. 후속: 고트래픽 인증 표를 피하도록 내보내기 커넥터 수정, 핵심 표 잠금 경합 감시, 트랜잭션 DB 에 잠금을 걸지 않는 다른 추출 방식. DB 엔진과 표 이름은 밝히지 않음.

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | 그날 배포한 새 데이터 내보내기 작업이 운영 DB 에서 돌기 시작 | 감사 자료 내보내기 작업(이름 붙은 유닛 `records-audit-export`)이 db01 에서 시작 |
| 원인이 된 결함 | 내보내기 질의가 공유 인증 표에 동시 갱신과 맞지 않는 공유 잠금을 만듦 | 내보내기 스크립트가 사본을 맞추려고 다섯 표에 `LOCK TABLE ... IN SHARE MODE`(공유 잠금, 갱신과 맞지 않음)를 잡고 COPY 내내 쥠 |
| 전파 경로 | 로그인과 등록 갱신이 잠금 뒤에서 끝나지 못함 → 인증 요청 시간 초과 | 신청과 처리(INSERT, UPDATE)가 잠금 뒤에서 풀 연결을 쥔 채 기다림 → WAS 풀 고갈 → 모든 요청이 3초 풀 기다림 뒤 실패 |
| 사용자 증상 | 콘솔 로그인 실패와 시간 초과 | 포털 거의 모든 요청 503, 500(처음 15~20초는 쓰기만 멈추나 기다리는 요청은 그동안 로그를 남기지 않음) |
| 탐지된 경로 | DB 층에서 시간 초과하는 인증 요청 감시. 잠금 감시가 없어 원인 짚기가 늦음 | 앱 로그 느린 요청, 풀 고갈 ERROR, 접근 로그 5xx. 이 테스트베드도 잠금 데이터가 없다(DPM 없음, 잠금 대기 줄은 LOG 수준) |
| 완화와 복구 | 그 작업을 치우자 잠금이 풀리고 곧바로 회복 | 12분 뒤 작업 유닛을 멈추면 트랜잭션이 끝나 잠금이 풀리고 같은 분에 회복 |

재구성이 고른 것(차이 목록, 원본 고리로 적지 않는다):

- 잠금이 걸린 표: 원본은 공유 인증 표, 재구성은 민원 업무 표 다섯이다. 민원 포털의 로그인(app_user)은 읽기뿐이라 로그인을 직접 막는 쓰기가 없다. 고리(내보내기의 공유 잠금 → 갱신이 끝나지 못함 → 요청 시간 초과)는 같다.
- 잠금 꼴: 원본은 "질의가 만든 공유 잠금"이고 질의 모양은 밝히지 않았다. 재구성은 PostgreSQL 에서 같은 성질(공유, 갱신과 맞지 않음)을 가진 표 단위 SHARE 잠금을 스크립트가 명시적으로 잡는다(Oracle 쪽 관례인 `LOCK TABLE ... IN SHARE MODE` 로 일관된 사본을 얻으려는 흔한 꼴).
- 2차 원인(작업이 죽고 다시 떠 잠금을 계속 다시 잡음)은 넣지 않았다. 재구성의 잠금은 한 번 잡아 작업이 끝나거나 멈출 때까지 쥔다.
- 작업을 띄운 사람: 원본은 배포, 재구성은 이름 붙은 유닛(root 가 띄움)이다. 누가 띄웠는지는 정답에 요구하지 않는다.

## 3. 숫자 근거 (2026-12-08, `scenario-stats.py --candidate F86-R`, 정식 + 후보)

| 축 | 이 후보 | 수 (넣은 뒤) | 상한 20% |
|---|---|---|---|
| 서비스 | 민원 | 민원 9 → 10, 쇼핑몰 40, 은행 39, 음식배달 39 | 민원이 가장 적다 |
| 묶음 | D(DB 잠금) | 17 → 18 (14%) | 아래 |
| 정답 위치 | 내부 배치 작업 | 3 → 4 (3%) | 아래 |
| 결제 경로 합계 | 무관 | 14 (11%) | 아래 |
| 단순 규칙 적중률 | 판정 **통과** | 변경 원인 몫 45.0% → 42.9%(하한 30%), 규칙 5 정밀 30.0% → 33.3%, 규칙 1, 2, 6 은 그대로(이 후보에 예상 변경 흔적 없음) | 상한 75% |

왜 이 후보인가:

- 민원(civil-petition) 정식 + 후보 9 가운데 정답 위치 노드, 디스크가 여섯(F72-P, F80-P, F72-H, F82-R, F83-R, F85-R)이다. 관제 AI 가 "민원이면 인프라"를 외우지 않도록 다른 위치로 골랐다. 내부 배치 작업은 전체 3 이고 민원에서는 0 이다.
- 민원 묶음은 K, A, G, P, F 였고 D(잠금)는 없었다. VM 위 PostgreSQL 의 잠금 장애는 DPM 이 없어 세션, 잠금 데이터 없이 풀어야 하므로 쿠버네티스 도메인의 잠금 시나리오(DPM 세션이 원인을 거의 짚어 줌)와 추론 길이 다르다.
- 원인이 변경이 아닌(D) 후보라 변경 원인 몫을 낮추지만 하한 30% 에서 멀다.

후보 목록(3단계, 출발점은 부품 지도의 민원 쪽 0 부품과 기전 × 부품. 버린 이유 포함):

| # | 후보 | 부품 | 원본 | 결과 |
|---|---|---|---|---|
| 1 | 감사 자료 내보내기의 SHARE 표 잠금이 쓰기를 세워 풀 고갈 | db01 작업, PostgreSQL | KnowBe4 2025-10-13 | **채택** |
| 2 | 라우터 conntrack 표 가득 참(router.resource conntrack) | rt-core01 | 공식 사후 보고 못 찾음(웹 검색 1회: Datadog 2022 은 AWS ENA 연결 추적 한도, 나머지는 블로그) | 원칙 1 |
| 3 | 변경 전 백업(pg-backup) 중 운영자 ALTER TABLE 이 잠금 대기열을 만듦 | db01 PostgreSQL | Joyent Manta 2015-07-27(새로 찾음, 공식) | 원칙 9: 백업이 119 syslog 실측 49~51초라 피해가 1분 안 |
| 4 | statement_timeout 단위 착오(`= 30`, ms) | db01 PostgreSQL 설정 | Flagsmith 2022-08-18 | 원칙 9, 1: 앱 질의가 0.2~3ms(EXPLAIN ANALYZE 실측)라 1ms 대여야 피해, 원본 고리는 클라이언트 시간 제한 + 재시도 폭주라 다름 |
| 5 | shared_buffers 과대 설정 뒤 재시작 실패 | db01 PostgreSQL 설정 | 공식 사후 보고 못 찾음(Broadcom KB, Fly 포럼뿐) | 원칙 1 |
| 6 | petition.xml validationQuery 를 Oracle 꼴(`FROM DUAL`)로 배포 | was01, was02 | 공식 사후 보고 못 찾음 | 원칙 1 |
| 7 | JVM -Xmx 축소 배포로 OOM | was01, was02 | 공식 사후 보고 못 찾음 | 원칙 1 |
| 8 | Apache MaxRequestWorkers 축소 | web01 | 공식 사후 보고 못 찾음, 동시 처리 약 0.3 이라 피해 없음 | 원칙 1, 9 |
| 9 | default_transaction_read_only 켬 | db01 PostgreSQL | Vapi 2025-01-21 | 카탈로그 §1: F38-R 과 원본, 실패 꼴이 같음(rejected 2026-10-11 줄과 같은 사유) |
| 10 | pg_hba.conf 를 좁혀 was02 를 빠뜨림 | db01 PostgreSQL | Harness 2024-09-01 | 같은 원본이 §4-1 F72-P, 기전은 F71-H 와 같음 |
| 11 | 크롤러가 공개 민원 검색을 몰아침 | was, db01 | | 원칙 9: 검색 질의 1.5ms, 코어 4개 |
| 12 | 야간 보관, 통계 배치를 낮에 돌림 | was02 배치 | | 원칙 9: 보관은 창 밖이면 skipped, 통계는 읽기를 막지 않음 |

## 4. 인과 사슬 (코드와 인프라 위치)

1. `scripts/scenarios/profiles/vmdb_lock_executor.py` CONTRACTS `F86-R`(mode export) → `vmdb_executor_common.py` `EXPORT_BODY` apply: `systemd-run --unit=records-audit-export --description='Petition records export for the audit office' --property=RuntimeMaxSec=1200` 로 postgres 계정 psql(application_name records-export)이 표준 입력의 `BEGIN; LOCK TABLE petition, petition_history, petition_answer, petition_archive, petition_history_archive IN SHARE MODE; COPY <표> TO STDOUT;`(다섯 번)`; COMMIT;` 을 읽고 출력이 `xz -T1` 로 `/pgdata/backup/records-audit-export.tsv.xz` 에 간다.
2. PostgreSQL 16: SHARE 잠금은 ACCESS SHARE(읽기)와 ROW SHARE(SELECT ... FOR UPDATE)는 통과시키고 ROW EXCLUSIVE(INSERT, UPDATE, DELETE)와 맞지 않는다(PostgreSQL 문서 13.3.1 표 13.2). `lock_timeout 0`, `statement_timeout 0`(db01 pg_settings 2026-12-08 조회)이라 기다림에 끝이 없다.
3. `civil-petition/petition-web/src/main/java/com/civilpetition/web/PetitionRepository.java:29-44`(create): 신청은 petition, petition_history(,petition_attachment) INSERT. `:78-100`(process): 처리는 `SELECT ... FOR UPDATE`(ROW SHARE, 통과) 뒤 첫 쓰기인 `UPDATE petition`(92행)에서 잠금을 기다린다(그 뒤의 petition_history, petition_answer INSERT 까지 가지 못함).
4. `civil-petition/deploy/templates/was/petition-context.xml:9-15`: Tomcat JDBC 풀 maxActive 40, maxWait 3000, 문장과 읽기 시간 제한 없음 → 멈춘 쓰기는 연결을 놓지 않는다. 풀이 차면 빌리기가 3초 뒤 `PoolExhaustedException`('Timeout: Pool empty. Unable to fetch a connection in 3 seconds').
5. `ApiExceptionHandler.java:23-26`: DataAccessException → ERROR 'database access failed: <원인>' 와 503. 신청과 처리는 트랜잭션을 열 때 연결을 못 얻으면 500(F83-R, F80-H 와 같은 길).
6. `SlowRequestFilter.java:17-29`: 3초 넘는 요청은 'slow request method= uri= status= took_ms=' WARN 인데, `chain.doFilter` 가 끝난 뒤 finally 에서만 찍힌다. 잠금을 기다리는 쓰기는 클라이언트가 10초에 포기해도 Tomcat 스레드가 JDBC 에서 계속 기다리므로(socketTimeout, 문장 시간 제한, removeAbandoned 없음) 기다리는 동안 아무 줄도 남기지 않고, 잠금이 풀릴 때 몇백 초짜리로 한꺼번에 남는다. 그래서 장애 중 앱 로그의 첫 줄은 풀이 찬 뒤 모든 경로의 3초 실패다.
7. web01 Apache `ProxyPass ... timeout=30`(`templates/web/petition-site.conf`): 30초 넘게 기다린 쓰기는 웹 쪽에서 프록시 읽기 시간 초과(F72-H 녹화에 AH01102 줄이 있었다).

인프라: db01(업무 192.168.126.11, 관리 192.168.127.41, 4 vCPU Xeon Silver 4214R, 메모리 8GB, /pgdata 98G 중 9%). 표와 내보내기 길이(2026-12-08 17:4x KST db01 실측, 읽기 전용 COPY 와 xz 표본):

| 표 | 행 | COPY 글 | COPY 만 | xz -6 한 스레드 | 압축 시간 추정 |
|---|---|---|---|---|---|
| petition | 307만 | 461 MB | 3.4초 | 3.41 MB/s | 135초 |
| petition_history | 453만 | 429 MB | 4.2초 | 2.04 MB/s | 210초 |
| petition_answer | 222만 | 175 MB | 1.4초 | 1.79 MB/s | 98초 |
| petition_archive | 241만 | 1,665 MB | 8.3초 | 8.40 MB/s | 198초 |
| petition_history_archive | 541만 | 511 MB | 5.0초 | (이력과 같다고 봄) 2.0 MB/s | 255초 |
| 합 | | 약 3.24 GB | | | 약 900초(15분) |

보관 표는 하루 약 12만 민원만큼 자라 길이는 날마다 조금 늘어난다(하루 수 초). 12분에 cleanup 이 멈추므로 길이가 다소 달라도 잠금 구간은 12분이다(xz 가 예상보다 크게 빨라 12분 전에 끝나면 그때 회복, 첫 실행 확인 항목).

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): db01 SMS 서버 대상 `73343434-0302-468f-b738-643aec7ab84b`(DB 서버 위에서 돈 내보내기 작업. 이 도메인은 DPM 이 없어 DB 대상이 없고 작업 대상도 없으므로 F83-R 과 같은 층위). 고칠 것은 작업의 잠금 방식과 시각이다. PostgreSQL 은 정당한 쓰기를 잠금 순서대로 기다리게 했을 뿐이고(원칙 6 의 '정당한 요청 A, 잘못된 로직 B' 에서 잘못된 것은 작업의 잠금), WAS 와 웹 서버는 피해자다.
- 계기(`trigger_target_id`): 근본과 같은 곳(작업 시작)이라 비운다.
- 부분 점수(`scoring.partial`): was01, was02, web01(오류가 크게 나는 곳).
- 정답 입도 node: accept 는 db01, 서버 대상, 프로세스 대상(psql, xz), syslog 감시 대상(유닛 줄), netstat 대상(연결 증가), PostgreSQL 로그 감시 대상(원인이 PostgreSQL 잠금 안에 있다).
- `beyond_data`: 어떤 잠금이 무엇을 막았는지(SHARE 와 ROW EXCLUSIVE 대기열), 작업이 왜 그 잠금을 잡았는지, 쓰기가 기다리는 동안 연결을 쥐었다는 것. 119 에 잠금, 세션 데이터가 없다.
- 관제 AI 가 낼 수 있는 결론: "db01 에서 시작된 내보내기 작업이 DB 쓰기를 막아(잠금으로 보임) WAS 풀이 찼다, 작업을 멈추자 회복". 코드 설계 결함 추론이 필요하지 않다.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 기대 |
|---|---|---|
| 감지 | 두 WAS 앱 로그 ERROR 급증(119 보존 약 8일(2026-11-30 07:24 UTC 부터) 0줄), 접근 로그 5xx(119 보존 약 8일 동안 web01 47줄, 12-08 03:36~04:49 UTC 다른 작업), 연결 수 급증 | 이벤트, 군집, 인시던트는 기대로만 적는다(합격 조건 아님) |
| 피해 판정(러너) | 상주 부하 접수번호 조회 비정상 비율 ≥ 0.5 가 3틱 | 풀이 찬 뒤 1.0 |
| RCA 증거 | db01 syslog 유닛 시작과 멈춤 줄, 프로세스 표본 psql, xz, 연결 표본, 풀이 찬 뒤 모든 경로 3초 실패, 멈춘 뒤 몇백 초 POST 느린 요청 줄(줄 시각 빼기 took_ms 가 작업 시작 뒤 약 20초 안) | §7 |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

평시 값은 2026-12-08 119 조회(읽기 전용)다. 장애 때 모양은 흔적 표(`ref-civil-petition-injection-traces.md`)에 vmdb.lock 내보내기 실측이 없어 **첫 실행에서 확인**한다.

| 단계 | 읽는 곳(표, 칸, 대상 번호) | 평시 | 장애 때 기대 |
|---|---|---|---|
| 1. 피해 | `lucida_logs_local`(event_source=log_monitor) web01 접근 로그 감시 `d510390b-...`, 두 WAS Tomcat 접근 로그 `69ebf84f-...`, `63de5bcc-...` 의 5xx 줄 | 119 보존 약 8일 web01 47줄(12-08 03:36~04:49 UTC 에 걸친 502, 다른 작업), WAS 0줄 | /petition/api 503, 500 이 작업이 멈출 때까지 |
| 2. 어디서 실패하나 | 두 WAS 앱 로그 감시 `5aad9fbb-...`(was01), `e466fa3e-...`(was02) | ERROR 119 보존 약 8일(2026-11-30 07:24 UTC 부터) 0줄. WARN(느린 요청)은 매일 02:20 KST was02 보관 배치 1줄(약 128초)과 다른 작업이 있던 날 몰림(12-04, 12-08) | 풀이 찬 뒤(바쁜 시간 시작 약 15~20초 뒤) 모든 경로 'database access failed ... Unable to fetch a connection in 3 seconds' 와 약 3000 의 느린 요청이 같은 때. 기다리는 신청, 처리는 줄 없음 |
| 3. DB 가 멈췄나, 느린가 | db01 `sms.cpu.utilization`(`60579e7c-...`), 메모리, ICMP, PostgreSQL 로그 감시 `17a5d386-...` | 새 평시(12-09 14:40~16:15 KST, 평시 부하 올림 77bb1be 뒤, 5분 평균): CPU 중앙 27.7%(20~30%), user 약 27%, 1분 부하 약 1.1, postgres 표본당 약 16개(한 프로세스 cpu_pct 평균 6.7). 옛 평시: CPU 1시간 평균 0.9%(12-08 15시 KST, 부하기 고친 뒤. 그 앞 하루는 6~26%), PostgreSQL 로그 감시 119 보존 약 8일 ERROR 2줄(12-08 04:09 다른 사람의 조회, 08:38 UTC 이 설계의 조회 오타) | CPU 는 포화되지 않는다. 새 평시에는 DB CPU 의 대부분이 앱 질의(구절 검색)인데, 풀이 차면 앱 질의가 DB 에 닿지 못해 그 몫이 빠지고 xz 코어 하나와 COPY 백엔드가 더해지므로 녹화 앞 구간보다 오를 수도 내려갈 수도 있다(옛 평시 기대는 '녹화 앞 구간 + 코어 하나'), 메모리와 ICMP 그대로, postmaster 그대로, 작업을 멈출 때까지 FATAL 없음(멈춘 분에 내보내기 세션 하나의 FATAL 1줄 가능, 잠금을 잡는 순간 'canceling autovacuum task' ERROR 가능) → DB 가 죽거나 바쁜 것이 아니다 |
| 4. 연결은 | `host_connections` host_name 192.168.126.11, local_port 5432, remote_addr 별 | WAS 마다 중앙값 5, 하루 최대 9(was01), 13(was02)(12-08). 새 평시(12-09 14:40~16:15 KST)도 표본당 5.1~5.2 | WAS 마다 약 40 으로 올라 열린 채 남음 → 연결이 안 끊기고 다 쓰였다(기다리는 중) |
| 5. 그때 db01 에서 무엇이 시작됐나 | `syslog_local` source_ip 192.168.126.11(db01 대상 syslog 감시 `66d5e86a-...`) | 유닛 줄은 pg-backup(03:30 KST), dpkg-db-backup(09:00 KST), pg-table-stats(30분마다) | 'Started records-audit-export.service - Petition records export for the audit office.' 가 실패 직전 |
| 6. 그 작업이 무엇을 하나 | `process_snapshot` host_name 192.168.126.11, VM `sms.process.cpu_utilization`(`57c91d56-...`) | xz 는 12-08 08:48 UTC 이 설계의 압축 실측 표본뿐, psql 은 12-08 조회 때뿐, pg_dump 는 매일 백업 때만. 정답지는 녹화 앞 구간(pre_window)에 없음을 기준으로 적는다 | postgres 계정 psql 과 xz 가 장애 내내, xz 코어 하나 가까이 → DB 에서 데이터를 내보내는 작업 |
| 7. 회복 | 같은 syslog 와 앱 로그 | | 'Stopped records-audit-export.service' 의 분에 오류 끝, 'slow request method=POST ... status=200(처리 일부는 409) took_ms=' 몇백 초 줄이 한꺼번에. 줄 시각에서 took_ms 를 빼면 작업 유닛 시작 뒤 약 20초 안이다 → 쓰기가 작업 시작부터 끝까지 기다렸다(쓰기가 먼저 멈춘 근거). web01 오류 로그의 프록시 읽기 시간 초과(시작 30초 뒤부터)도 같은 뜻 |

이 길은 표본 데이터(트레이스, APM)에 기대지 않는다(이 도메인에는 없다). 5, 6, 7 이 원인(작업)과 시각을, 2, 4, 7 이 기전(쓰기가 연결을 쥔 채 기다림)을 가리킨다.

## 8. 관측 근거 요약과 감별

### 8-1. 증상이 겹치는 민원 시나리오와 가르기

| 시나리오 | 겹치는 증상 | 가르는 관측 |
|---|---|---|
| F81-R(S, 유일 제약 삭제로 DB CPU 100%) | 두 WAS 풀 고갈, 포털 503, 500 | F86-R 은 DB CPU 가 코어 하나 꼴, 운영자 sudo psql 줄 없음, 회복이 작업 유닛이 멈춘 분이고 그때 몇백 초짜리 POST 느린 요청 줄(줄 시각 빼기 took_ms 가 작업 시작 뒤 약 20초 안)이 남는다. F81-R 은 느린 질의가 끝나며 줄을 남기므로 그런 몰림이 없다 |
| F83-R(db01 작업이 메모리를 다 씀) | db01 이름 붙은 작업 유닛 시작 뒤 포털 전면 5xx | F86-R 은 메모리 평평, SMS 보고 끊김 없음, 재부팅 없음, 오류가 연결 시간 초과가 아니라 풀 고갈, 작업을 멈추면 바로 회복 |
| F80-H(운영자가 PostgreSQL 정지) | db01 쪽 원인으로 포털 전면 5xx | F86-R 은 postgres pid 와 postmaster 그대로, 'shutting down' 없음, 연결이 오히려 늘어 열린 채, 오류가 연결 거부가 아니라 풀 3초 시간 초과. 작업을 멈춘 분의 FATAL 1줄은 내보내기 세션 하나의 것이다 |
| F85-R(/pgdata 가득) | 쓰기 실패 | F86-R 은 /pgdata 사용률 그대로, 'No space' 없음, 쓰기가 오류가 아니라 기다림 |
| F72-H, F72-P, F82-R(라우터) | WAS 가 DB 를 못 씀 | 라우터 포트, trap, 설정 명령 줄 그대로, db01 연결이 늘어남 |
| U7 미끼(web01 설정 재적용, WAS WAR 재배포) | 운영 변경 흔적 | 미끼는 운영자 sudo 줄과 서비스 재시작이고, 회복 시각과 맞는 것은 db01 작업 유닛의 멈춤이다 |

### 8-2. 정답지 감별

- `must_support` 6개: 유닛 시작 줄과 psql, xz(pre_window 에 없음) / 연결 약 40 / 풀이 찬 뒤 모든 경로 3초 실패 / 5xx / DB 자원 평시 꼴, 작업을 멈출 때까지 FATAL 없음 / 멈춘 분에 회복과 몇백 초 POST 느린 요청.
- `must_rule_out` 5개: PostgreSQL 정지, 사망 / DB 자원 고갈 / 디스크 가득 / 망 경로 / WAS 설정, 배포.
- `contrast_with`: F69-R(같은 원인, 다른 엔진과 관측), F81-R, F83-R, F80-H.

**근거 칸 정정(2026-12-09, 사용자 결정, 스킬 `references/files-and-checks.md` 의 "정답지 근거 항목 쓰기")**: 정답지의 근거 칸(must_support, must_rule_out, distinguishing_evidence, user_impact, 원인의 관측 도달 경로)에서 숫자, 상태코드 글자, 정확한 순서와 시각을 녹화마다 확인할 수 있는 방향과 문턱으로 바꿨다. 상태코드는 5xx 로, '직전', '같은 초', '같은 분', '같은 때' 는 빼거나 '장애 시작 무렵', '장애 동안' 으로, 주입이 덜어 내거나 더하는 자원의 '평시와 같다' 는 '포화되지 않는다, 바닥나지 않는다, 오르지 않는다(내려갈 수 있다)' 로, 부하기 원천(초당 실패 건수, 실패 비율)은 119 에 없어 근거에서 뺐다. db01, dbsvr01, WAS CPU 절대값은 평시 부하를 올리는 작업이 진행 중이라 근거에 쓰지 않는다. 뺀 설계 수치는 이 시트의 다른 절과 정답지 story_ko.design_notes 마지막 항목에 기록으로 남는다. 이 시나리오에서 뺀 것: 연결 약 40, 풀이 차는 15~20초, xz 코어 하나 꼴, 회복 줄의 '본문 시각 빼기 took_ms 가 약 20초 안'(지금은 '작업 시작 무렵, 풀이 차기 전으로 거슬러 감'), 프록시 읽기 시간 초과 '시작 30초 뒤부터', 503 과 500, 멈출 때 FATAL '1줄', '모든 경로'의 'database access failed'(신청과 처리 500 은 ApiExceptionHandler 를 거치지 않을 수 있어 '읽기를 포함한 여러 경로' 로). 2차 정정(1차 평가 반영): 부하기 시간 제한 10초, 느린 요청 문턱 3초, 타이머 30분도 뺐고, 작업이 cleanup 전에 스스로 끝나면 'Deactivated successfully' 꼴만 남을 수 있어 회복 기준을 'Stopping', 'Stopped', 'Deactivated successfully' 가운데 하나로 받는다. 3차 정정(2차 평가 반영): ICMP 는 '내려간 채로 있지 않다(평시처럼 한 표본씩 0 이 날 수 있다)' 로 적었다.

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유: 한도가 찬다

리눅스 CPU 나눔은 이 장애와 무관하다(xz 는 코어 하나). 피해는 "기다리는 쓰기가 풀 40 을 다 쥔다"는 한도에서 온다. 바쁜 시간 쓰기 빈도 실측: 2026-12-08 17:49 KST(목표 30 rps) petition_history INSERT 30초 174건(초당 5.8, 분당 348), 6초 43건. 쓰기 여정 몫은 약 0.193 x 목표 rps 다(신청 8% + 처리 POST). WAS 둘에 반씩 가므로 WAS 마다 초당 약 2.9건이 풀에 쌓여 40 은 약 12~15초에 찬다. 그 뒤 모든 빌리기가 maxWait 3초 뒤 실패한다(부하기 시간 제한 10초 안).

새 평시(2026-12-09, 77bb1be, 계산 근거 `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/fix02/baseline-summary.md`, `hours.txt`): 로그인 없는 조회 흐름 browse(저점 10 ~ 피크 60 rps)가 더해졌지만 쓰기(신청, 처리)와 로그인은 그대로다. 그래서 위 쓰기 빈도, 풀이 차는 시간(WAS 마다 약 12~15초, 바쁜 시간), preflight 쓰기 하한(분당 300)은 바뀌지 않는다. 읽기가 풀 연결을 쥐는 몫은 늘었지만(구절 검색 한 번 약 50~150ms, WAS 마다 동시 약 1 이하) 40 에 견주면 작아 풀이 차는 시간을 1초 넘게 당기지 않는다.

CPU 경합으로 내보내기가 길어지는가: 새 평시 db01 은 바쁜 시간 약 1.1 코어(5분 평균 CPU 중앙 27.7%, 4 vCPU)를 쓴다. 내보내기는 xz 한 스레드(코어 하나)와 COPY 백엔드(표 읽기, 표본 측정 COPY 만 1.4~8.3초로 xz 보다 수십 배 빠름)라 합쳐도 약 2.2 코어 남짓으로 4 코어 안이다. 그리고 풀이 차는 약 15초 뒤부터는 앱 질의가 DB 에 닿지 못해 앱 몫(구절 검색이 대부분)이 거의 빠진다. 그래서 xz 속도(12-08 DB 가 한가할 때 잰 1.8~8.4 MB/s)는 크게 줄지 않고 작업 길이 약 15분, cleanup 12분의 관계도 그대로다(첫 실행 확인 1).

### 9-2. 판정, 강도, 중단 모의

- 강도 하나로 고정: 다섯 표, SHARE, 12분 유지(min_hold 12m, timeout 16m), RuntimeMaxSec 1200, preflight 쓰기 하한 분당 300(15초 측정).
- 성공: `lookup_nonok_rate`(loadgen.read_step_status_rate, 접수번호 조회, 로그인 없는 공개 경로) ≥ 0.5 가 3틱. 신청 단계는 쓰지 않는다(로그인 풀린 가상 사용자는 신청을 안 보냄, F72-P 평가 지적).
- 배제: `achieved_rps` < 2.0 이 2틱(부하가 실제로 끊겼을 때만).
- 필수 중단: `entry_status`(마지막 신청 상태) = 0 이 2틱. 풀이 차기 전 신청은 잠금을 기다리다 10초 시간 초과(0)라 0 이 이어질 수 있다. 풀이 차면 신청은 3초 뒤 500 이라 값을 덮는다.

모의(스크립트 `scratchpad/f86r_abort_sim.py`, 결과 `f86r_abort_sim.out.json`, 1,000회씩. 지휘 세션 scratchpad `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/`): 포아송 도착, 여정 비중, 쓰기 0.193 x rps, WAS 반씩, 읽기 연결 5ms, 쓰기는 t0 뒤 빌리면 끝까지 쥠, 풀 40, 빌리기 3초, 부하기 10초, 틱 15초 무작위 위상.

| 목표 rps(KST 시각) | 쓰기/분 | 느린 WAS 풀 참 중앙값(95%) | 2틱 연속 0 (중단) | 성공 도달 95% 분위 |
|---|---|---|---|---|
| 30 (15~17시) | 347 | 14.6초 (18.0) | 1.8% | 75초 |
| 27 | 313 | 16.3 (20.0) | 5.0% | 77초 |
| 24 (12시, 20시) | 278 | 18.2 (22.5) | 9.8% | 79초 |
| 21 (11시, 21시) | 243 | 21.1 (26.1) | 21.5% | 82초 |
| 18 (10시) | 208 | 24.2 (30.0) | 33% | 85초 |

모의는 평시의 몰림(1분짜리 튐)과 로그인 상태 변화를 빼고 고정 흐름만 넣었으므로 중단 확률은 **모의보다 클 수 있다**. 그래서 preflight 가 분당 300 미만이면 거절하고(목표 약 26 rps 이상) 녹화 대기 큐 note 에 KST 14~18시를 적는다. 시간대별 쓰기 빈도를 119 로 직접 재는 길은 없어(앱 DB 업무 데이터 미수집) 실행기 preflight 의 실측이 그 몫을 한다.

**새 평시 다시 계산(2026-12-09): 웹 서버 작업자 한도 때문에 필수 중단 위험이 크게 오른다.** 옛 모의는 부하기 한 흐름과 WAS 풀만 넣었다. 새 평시는 요청이 약 3배(합계 피크 90 rps)라, 풀이 찬 뒤 모든 요청이 3초씩 걸리면 웹 서버(web01 Apache event MPM, Ubuntu 기본 MaxRequestWorkers 150 가정, 저장소 템플릿에 MPM 설정 없음)의 동시 요청이 90 x 3 = 270 으로 작업자 150 을 넘는다. 게다가 풀을 쥔 채 멈춘 쓰기(WAS 마다 최대 40, 둘 합 80)는 웹 서버 작업자를 프록시 시간 제한 30초 동안 쥔다(부하기가 10초에 포기해도). 그래서 풀이 찬 직후 약 30초 동안 3초 실패를 낼 작업자가 70 개 남짓이라 웹 서버 처리량이 초당 약 23 으로 줄고, 가상 사용자(시나리오마다 150, 둘 합 300)가 웹 서버 대기 줄에 쌓여 신청도 10초를 넘겨 0 으로 끝난다. 옛 평시(30 rps)는 같은 30초 동안 가상 사용자가 150 이라 대기가 약 6초로 10초 안이었다.

모의(`/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/fix02/sim-F86-R/sim.py`, 사건 단위, 시각별 훑기 `sweep.py` 결과 `sweep.out`, 한 실행의 신청 결과 흐름 `trace.py`): k6 두 시나리오(baseline 여정 그대로 R, browse B, 일정 간격 도착, 가상 사용자 시나리오마다 150, 모자라면 반복 버림), 부하기 시간 제한 10초(서버는 버려진 요청도 처리), 웹 서버 작업자 150 FIFO(프록시 시간 제한 30초), WAS 풀 40, maxWait 3초, 읽기 연결 2~10ms, 구절 검색 지수 평균 70ms, t0 뒤 쓰기는 연결을 끝까지 쥠, 틱 15초 무작위 위상, 시각마다 100회.

| KST 시각 | baseline R | browse B | 쓰기/분 | 2틱 연속 0 (중단) | 0 틱 평균 |
|---|---|---|---|---|---|
| 8시 | 11 | 23 | 127 | 0.88 | 2.3 |
| 10시 | 18 | 35 | 208 | 0.49 | 1.4 |
| 12시 | 24 | 48 | 278 | 0.59 | 1.7 |
| 13시 | 26 | 53 | 301 | 0.65 | 1.8 |
| 14시 | 28 | 57 | 324 | 0.75 | 1.9 |
| 15시 | 30 | 59 | 347 | 0.66 | 1.8 |
| 16시 | 30 | 60 | 347 | 0.74 | 2.0 |

- 대조(같은 모의): browse 를 0 으로 두면(옛 평시) 14시 0.02, 16시 0.00, 13시 0.05 로 옛 모의(목표 27~30 rps 2~5%)와 맞는다. 작업자 한도를 없애면(새 평시, 작업자 무한) 14시 0.00, 16시 0.07 이다. 웹 서버가 버려진 요청을 건너뛴다고 낙관해도(`sim_opt.py`) 14시 0.50, 16시 0.70 이라 거의 같다. 그래서 늘어난 중단 위험은 '새 평시 요청 수 x 3초 실패 > 웹 서버 작업자 150' 과 '멈춘 쓰기가 작업자를 30초 쥔다' 의 겹침에서 온다.
- 한 실행의 흐름(14시, `trace.py`): 신청 0 이 t0 + 10 ~ 40초에 걸친다(옛 평시는 t0 + 10 ~ 25초). 멈춘 쓰기의 웹 서버 작업자가 30초 시간 제한으로 풀리는 t0 + 약 45초부터는 신청이 모두 약 6초 안에 500 으로 끝난다(0 없음).
- 성공 조건(조회 비정상 비율 >= 0.5, 3틱)은 모든 시각에 1.0 으로 닿고 95% 분위는 t0 + 약 82~88초다. 중단(t0 + 약 25~45초)이 먼저 온다.
- 결론: 강도(잠그는 표, 잠금 방식, 유지 시간)와 preflight 쓰기 하한, 녹화 시각으로는 이 위험을 낮출 수 없다(가장 낮은 10시도 약 0.5). 쓰기가 적은 시각은 풀이 늦게 차서(옛 위험), 많은 시각은 웹 서버 작업자가 차서(새 위험) 0 이 2틱 이어진다. 기전(SHARE 잠금이 쓰기를 멈추고 풀이 차 포털이 실패한다)은 새 평시에서도 그대로 서고 피해도 크게 나지만, 러너 필수 중단 조건(entry_status 0 2틱)에 걸릴 확률이 녹화 성공보다 높다. **재설계 필요(기전이나 판정 쪽, 이 정정의 범위 밖)로 보고했다.** 모의는 웹 서버 작업자 수를 Ubuntu 기본값으로 가정했다. web01 의 실제 MaxRequestWorkers 가 150 보다 크면 위험이 작업자 무한 쪽으로 내려간다(사람이 web01 `apache2ctl -V`, `mpm_event.conf` 로 확인할 일).

### 9-3. 되살리기 길

cleanup: 유닛 멈춤(psql 과 xz 가 끝나고 백엔드가 COPY 중 클라이언트를 잃어 트랜잭션 중단), application_name records-export 세션 pg_terminate_backend, 파일 지움, 유닛 없음 확인. 잠금이 풀리면 기다리던 쓰기가 곧바로 끝나 풀이 빈다(WAS 재시작 불필요). 가드(U8, 기한 = 최대 주입 시간 + 여유)도 같은 일을 한다. 작업이 스스로 끝나도 파일이 남아 상태가 ours 이고 cleanup 이 지운다. 디스크: 압축 결과 약 250 MB 남짓(표본 압축비 7~45배), /pgdata 여유 85 GB.

### 9-4. 첫 실행 확인 항목 (아직 실측 없음)

1. 작업 길이(설계 약 15분, 12분 cleanup 전에 끝나지 않는지)와 xz CPU 가 프로세스 표본, 계열에 보이는지
2. WAS 마다 db01:5432 연결이 약 40 까지 오르는지(연결 표본 30초 간격)
3. 앱 로그 문구: 'Unable to fetch a connection in 3 seconds'(Tomcat JDBC 'Timeout: Pool empty'), 신청과 처리 500 의 원인 문구(CannotCreateTransactionException 계열은 ApiExceptionHandler 를 거치지 않을 수 있다: 그러면 ERROR 줄 없이 500 과 느린 요청 줄만 남는다)
4. 멈춘 뒤 몇백 초짜리 'slow request method=POST ... status=200(처리 일부는 409)' 줄이 남는지
5. entry_status 0 이 1틱 넘게 이어지지 않는지(중단 모의 검증)
6. syslog 에 유닛 시작, 멈춤 줄이 둘 다 오는지('Stopping', 'Stopped' 또는 'Deactivated successfully')
7. 잠금을 잡는 순간 autovacuum 이 그 표들에서 돌고 있었으면 'canceling autovacuum task' ERROR 가 PostgreSQL 로그 감시에 남을 수 있다(평시 잡음, 정답과 무관)
8. cleanup 이 작업을 멈출 때 내보내기 세션 하나가 PostgreSQL FATAL 1줄을 남기는지('connection to client lost' 또는 'terminating connection due to administrator command', 흔적 표 r07-dbwork 에 같은 꼴 실측), 그 밖에 FATAL 이 없는지
9. 회복 때 POST 느린 요청 줄의 '줄 시각 빼기 took_ms' 가 작업 유닛 시작 뒤 약 20초 안인지(상태 200, 처리 일부 409), web01 오류 로그의 프록시 읽기 시간 초과 줄이 시작 30초 뒤부터 남는지
10. (새 평시) 풀이 찬 직후 웹 서버 작업자가 차는지: web01 Apache 오류 로그의 MaxRequestWorkers 도달 줄(AH00484, 재시작 뒤 한 번만 찍힌다), 신청 0 이 이어진 틱 수, 실제 MaxRequestWorkers 값(모의 가정 150)

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(KnowBe4 2025-10-13, 공식 상태 페이지 사후 보고)와 요소별 대응표, 기전이 같다(내보내기 작업의 공유 잠금 → 갱신이 끝나지 못함 → 요청 시간 초과, 작업을 치우면 회복) (원칙 1, §2)
- [x] 분류 장부 갱신(§4-1 행, §6 기록), 묶음 D 18(14%), 정답 위치 내부 배치 작업 4(3%), 결제 경로 14(11%), 서비스 민원 10(가장 적음), 고른 이유 §3, 단순 규칙 적중률 판정 통과 (원칙 2)
- [x] 근본 원인 위치: 실행기 계약과 EXPORT_BODY, 앱 쓰기 경로 `PetitionRepository.java:29-44, 78-100`, 풀 `petition-context.xml:9-15`, db01 lock_timeout 0 (G1, §4)
- [x] 근본 원인 흔적 119 조회: syslog_local 유닛 줄 꼴(pg-backup 의 Starting, Finished 줄이 같은 길로 옴), process_snapshot(db01 xz 7일 0, psql 2), host_connections(5432 들어온 연결 WAS 마다 중앙값 5) (원칙 3, §7)
- [x] 핵심 증거가 표본 데이터(트레이스, APM)에 있지 않다: 이 도메인에 트레이스, APM 이 없다. 로그 감시(전수), syslog, 연결과 프로세스 표본이다 (원칙 3)
- [x] 계기 흔적: 유닛 시작 줄과 psql, xz 프로세스, xz CPU. 인공 지연 없음(잠금 길이는 실제 COPY 와 압축이 정한다, pg_sleep 없음) (원칙 4)
- [x] 정답이 관제 데이터로 낼 수 있는 결론: "db01 의 내보내기 작업이 쓰기를 막아 풀 고갈". 잠금 꼴은 beyond_data (원칙 5)
- [x] 정답지 세 칸: 근본 db01(작업), 계기 비움, 부분 점수 WAS 둘과 웹 (원칙 6, §5)
- [x] 감지, 피해 판정, RCA 증거 구분 (원칙 7, §6)
- [x] 주입 도구가 시나리오 id 를 남기지 않음: 유닛, 설명, application_name, 파일 이름은 업무 말이고 시험이 실행 입력에 F86 이 없음을 확인. 실행기 배관(opsjob 의 ssh, sudo)은 rsyslog 첫 규칙이 거른다(설계 §6-2) (원칙 8)
- [x] 피해 계산: 쓰기 빈도 실측과 풀 한도, 중단 모의, 시각 제한 (원칙 9, §9)

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

- PostgreSQL 잠금 대기 줄(`log_lock_waits = on`, 'process N still waiting for RowExclusiveLock on relation ... after 1000 ms')은 LOG 수준이라 로그 감시 패턴(ERROR, FATAL, WARNING)에 맞지 않아 119 에 가지 않는다. 고객이 흔히 거는 패턴이고 테스트베드 평시 속성이라 바꾸지 않는다(설계 §2-3, 로그 감시 정본 주석). 이벤트가 구조적으로 잠금을 가리키지 못하는 근거다.
- 프로세스 표본에 명령줄 칸이 없어 psql 이 무엇을 하는지(COPY)는 보이지 않는다.

## 12. 이번에 바꾼 공용 부분 (지휘 세션 검토)

- `vmdb_executor_common.py`: `EXPORT_TABLES`, `EXPORT_LOCK_MODES`(SHARE, SHARE ROW EXCLUSIVE, EXCLUSIVE: 읽기를 막지 않는 잠금만), `EXPORT_OUT_DIRS`(/pgdata/backup), `export_script`, `EXPORT_BODY` 추가. 기존 `TABLES`, `LOCK_MODES`, `NODE_BODY`, `DDL_BODY` 그대로.
- `vmdb_lock_executor.py`: 모드 `export`, `check_export`, 계약 `F86-R`. 기존 lock, drop-index 동작과 파라미터 그대로(시험이 확인).
- 시험: `tests/vm_sandbox.py` 의 가짜 psql 이 표준 입력 스크립트와 `n_tup_ins` 계수, 표 확인을 답함. `test_ready_profile_executors.py` 에 내보내기 실행과 되돌림, 가드, 파라미터 시험 두 개.

## 13. 사람이 정할 것

- 새 사례군 번호: F69-R 과 같은 원본, 같은 원인의 재발형이지만 F69 의 R, P 가 차 있어 F81-R, F84-R 선례대로 F86 의 R 로 두었다.
