---
title: F92-R 설계 시트, SMS 전용 민원 포털에서 내보내기가 민원 표를 읽는 동안 운영자의 열 추가 마이그레이션이 잠금 대기열을 만듦
status: Draft
owner: project
last_reviewed: 2026-12-09
tags:
  - scenario
  - design
  - operator-change
  - db-lock
  - civil-petition-sms
summary: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 통계 자료 내보내기가 민원 표를 오래 읽는(ACCESS SHARE) 동안 운영자 sysop 이 같은 표에 열을 더하는 마이그레이션을 lock_timeout 없이 일시 유닛으로 띄워, ALTER 가 내보내기 뒤에서 기다리고 민원 표를 부르는 모든 포털 문장이 그 뒤에 줄을 서 두 WAS 풀이 차고 포털이 5xx 가 되는 시나리오(Honeycomb 2024-08-06 재구성, F66-R 의 VM, SMS 전용 판)의 설계 근거.
---

# F92-R 설계 시트

- id `F92-R`, slug `f92-r-petition-sms-migration-lock-queue`, 도메인 `civil-petition-sms`(SMS 테스트베드)
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드, 녹화 대기 큐에 추가
- 주입 수단: 기존 실행기 `vmdb.lock` 에 새 모드 `migration-queue` 와 첫 계약(기존 모드 lock, drop-index, export, sequence-rewind, login-disable, column-rename, read-only-default 와 그 파라미터는 그대로). 동반 부하 없음(상주 부하가 피해를 낸다)
- 반복 8 의 두 번째 후보(첫 후보 F91-R 은 정답지 근거 칸 문제로 폐기, 거부 목록 361행). 번호 F91 은 그 폐기 후보가 쓴 번호라 혼동을 피해 F92 로 했다(§13)
- 2026-12-10 프록시 300초 정정: 웹 서버의 WAS 응답 읽기 상한은 30초가 아니라 Ubuntu 기본 300초다(§4 6번). 중단 모의를 웹 작업자 150 과 300초를 넣어 다시 했고(§9-2), 녹화 시각을 장애 구간 KST 05:10~07:20 로 좁혔다. 원인, 정답 위치, 기전, 강도는 그대로다

## 1. 요약과 비유

SMS 전용 민원 포털은 웹(websvr01), WAS 두 대(wassvr01, wassvr02), DB(dbsvr01) VM 이 한 업무망(192.168.131.0/24)에 있는 전통 3계층이고 SMS 에이전트로만 관제된다(syslog 전달, 라우터, NMS, DPM 없음). 포털 요청은 거의 모두 민원 표(petition)를 부른다: 접수번호 조회, 내 목록, 공개 검색과 구절 검색, 민원 신청, 담당자 함과 처리. 로그인(app_user)과 통계 화면(stats_dept_monthly)만 그 표를 부르지 않는다. WAS 마다 Tomcat JDBC 풀은 최대 40 연결이고 빌리기 기다림 3초, 열린 연결의 읽기 시간 제한은 없다.

dbsvr01 에서 통계 담당 부서용 기록 내보내기가 돈다(이름 붙은 일시 유닛 `records-stats-export`, root 가 띄우고 psql 은 postgres 계정). 민원 표부터 다섯 표를 한 읽기 전용 REPEATABLE READ 트랜잭션으로 COPY 해 xz 로 `/pgdata/backup` 에 쓴다. 스스로 잠금을 잡지 않지만 읽기가 민원 표의 ACCESS SHARE 를 커밋 때까지(이 서버에서 십몇 분) 쥔다. 혼자서는 아무것도 막지 않는다.

그 사이 운영자 sysop 이 dbsvr01 에 로그인해 다음 릴리스의 스키마 단계를 로그인이 끊겨도 돌도록 일시 유닛으로 띄운다: `sudo systemd-run --unit=petition-schema-update --uid=postgres psql -X -d petition -c 'ALTER TABLE petition ADD COLUMN reply_channel varchar(20)'`. null 허용, 기본값 없는 열 추가는 카탈로그만 바꾸지만 그 순간 ACCESS EXCLUSIVE 가 필요하고, lock_timeout 이 0(설치값)이라 ALTER 가 내보내기 뒤에서 기다린다. PostgreSQL 은 잠금을 대기열 순서로 주므로 그 뒤 민원 표의 모든 문장이 읽기까지 ALTER 뒤에서 풀 연결을 쥔 채 기다린다. 두 풀이 몇 초 안에 차고, 그다음 요청은 풀 기다림 3초 뒤 실패한다(읽기 503, 트랜잭션 쓰기 500). 약 10분 뒤 운영자가 기다리는 ALTER 를 취소하면(pg_cancel_backend) 대기열이 곧바로 풀린다.

비유: 문서고에서 자료 담당자가 민원 서류철을 통째로 복사하며 한참 펼쳐 두었는데, 관리자가 그 서류철에 "회신 방법" 칸을 하나 붙이려고 서류철을 잠깐 통째로 가져가겠다고 줄을 섰다. 문서고 규칙은 먼저 줄 선 사람부터라, 서류 한 장만 보러 온 창구 직원들도 모두 관리자 뒤에 줄을 선다. 관리자가 할 일은 1초면 끝나지만 복사가 끝날 때까지 창구 전체가 멈춘다.

## 2. 원본 사례

- **Honeycomb, 2024-08-06**, 공식 상태 페이지 사고 "UI and API unavailable" 와 사후 보고(2024-08-07 15:42 PDT 게시). 자료 문서 `ref-real-world-incidents.md` M21 에 이미 있다(2026-10-11 추가). 이번에 자료 문서에 더한 것은 없다. 자료 문서가 옮긴 출처 사실:
  - 12:59:39~13:20:05 PDT 여러 구성 요소 장애: 약 17분 동안 들어온 텔레메트리의 약 4분의 1 을 버리고 API 가 요청의 75% 를 거절(대부분 /1/auth 끝점), UI 는 적어도 19분 쓸 수 없었다.
  - 스키마 마이그레이션은 기술적으로 안전한 변경이었다("a column addition to the `teams` table using an `INSTANT` algorithm"). 그런데 마이그레이션 몇 초 앞서 같은 표를 읽는 느린 SELECT 가 시작됐고(일부 고객 조직에서 5분 넘게 걸릴 수 있음), 마이그레이션이 메타데이터 잠금을 얻으려다 그 질의 뒤에서 기다리는 동안("the `ALTER` statement itself waits for already running queries and transactions using this table to terminate") 그 잠금 요청이 인증을 포함한 그 표의 다른 질의를 막았다.
  - 배포 직후에 시작돼 진단이 어려웠고 DB 성능과 마이그레이션의 상관을 좁히는 데 몇 분 걸렸다. 후속: 그 느린 질의를 점검하고 클라이언트 쪽 시간 제한과 맞는 DB 쪽 시간 제한을 둔다.
- 같은 자료 문서 M21 의 GoCardless 엔지니어링 블로그(PostgreSQL 잠금 대기열: 얻지 못한 잠금은 대기열에 들어가고 그와 충돌하는 뒤의 잠금은 모두 그 뒤에 줄을 서며, AccessExclusive 가 대기열에 있으면 그 표의 모든 작업이 막힘)는 PostgreSQL 에서의 기전 설명으로만 쓴다(사고 날짜가 없어 원본으로 삼지 않음).
- **같은 원본, 같은 기전의 정식 시나리오가 있다**: F66-R(commerce PostgreSQL 회원 표, 느린 내보내기 뒤 열 추가), F66-P(재고 이벤트 outbox), F67-H(주문 품목), F73-R(상품 표), MySQL 판 F36-P, F53-H, F60-H. 모두 쿠버네티스 도메인이고 DPM 세션 표가 blocked 사슬을 직접 보인다. F66 의 R, P 칸이 차 있어 새 사례군 번호를 썼다(F86-R, F88-R 선례). 카탈로그 §1 의 R 조건(DB 엔진, 진입 경로, 영향 범위, 노이즈 가운데 하나 이상을 달리함)을 다음으로 채운다: (가) 관측이 SMS 뿐이라 잠금 사슬(누가 누구를 기다리는지)이 데이터 밖이고, 원인은 운영자 sudo 줄, 연결 표본, 프로세스 표본, 로그 감시 줄로만 선다. (나) 마이그레이션 문장이 auth.log 감시 줄로 그대로 보인다(쿠버네티스 판은 마이그레이션 문장이 관측에 없다). (다) 영향 범위가 서비스 하나가 아니라 포털 거의 전부(같은 표를 부르는 모든 경로, 풀이 찬 뒤 로그인과 통계까지)이고 서비스 사이 전파가 없다.

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | teams 표에 INSTANT 열 추가 마이그레이션 배포 | 운영자가 다음 릴리스의 열 추가(ALTER TABLE petition ADD COLUMN reply_channel varchar(20), 카탈로그만)를 일시 유닛으로 띄움 |
| 원인이 된 결함 | 몇 초 앞서 시작한 같은 표의 느린 SELECT 뒤에서 ALTER 가 메타데이터 잠금을 기다림(잠금 대기 상한 없음) | 통계 자료 내보내기가 민원 표의 ACCESS SHARE 를 쥔 동안 ALTER 가 ACCESS EXCLUSIVE 를 기다림(lock_timeout 0) |
| 전파 경로 | 그 잠금 요청 뒤에서 인증을 포함한 그 표의 다른 질의가 모두 막힘 | 민원 표를 부르는 모든 포털 문장이 ALTER 뒤에 줄을 서고 풀 연결을 쥔 채 멈춤, 두 풀이 차 그다음 요청은 3초 뒤 실패 |
| 사용자 증상 | API 요청의 75% 거절, UI 19분 불가 | 포털 거의 모든 요청 5xx 또는 시간 초과(풀이 찬 뒤 로그인과 통계도) |
| 탐지된 경로 | 13:00 경 저하 인지, 13:04 경보, DB 성능과 마이그레이션의 상관을 좁히는 데 몇 분 | 재구성에서는 바로: 접근 로그 5xx, 앱 로그 ERROR, 연결 수 증가, 운영자 ALTER 줄 |
| 완화와 복구 | 멈춘 질의를 찾았으나 DB 과부하로 그것을 끝낼 높은 권한 로그인에 실패해 DB 를 failover 해 풀림(장애 구간 13:20:05 까지), 13:29 UI 와 API 회복, 같은 마이그레이션은 몇 분 뒤 문제없이 다시 적용 | 운영자가 기다리는 ALTER 를 취소(pg_cancel_backend), 실행기가 내보내기를 멈춤 |

원본과 다른 점(재구성이 고른 것):

1. 원본의 긴 읽기는 고객 트래픽의 느린 SELECT 이고 재구성은 운영 쪽 내보내기 작업이다. 이 포털의 사용자 질의는 가장 무거운 구절 검색도 수백 ms 라 몇 분 걸리는 사용자 읽기가 없다. 쿠버네티스 판 F66-R, F67-H, F73-R 도 같은 이유로 내보내기를 긴 읽기로 썼다. "긴 읽기가 표를 쥔 동안 잠금 대기 상한 없는 DDL 이 대기열 맨 앞에 선다" 는 고리는 같다.
2. 원본은 MySQL 메타데이터 잠금(INSTANT)이고 재구성은 PostgreSQL 의 표 잠금(ACCESS EXCLUSIVE)이다. 두 엔진 모두 대기 중인 배타 잠금 요청 뒤에 그 표의 새 요청이 줄을 선다(GoCardless 설명, F66-R 로컬 실측). 원본 엔진은 MySQL 이다(사후 보고가 'within MySQL' 이라고 적음).
3. 원본은 멈춘 질의를 끝내려 했으나 DB 과부하로 높은 권한 로그인에 실패해 DB 를 failover 해 풀었고("could not log in with the elevated privileges required to terminate it", "had to fail the database over"), 같은 마이그레이션은 몇 분 뒤 다시 적용했다. 재구성은 운영자가 기다리는 ALTER 를 취소해 푼다(Jamf School 2025-09-24 의 "잠금을 쥔 DDL 세션을 끝냄" 과 같은 완화). 이 테스트베드는 PostgreSQL 한 대라 failover 할 짝이 없고, 이 장애에서 DB 는 과부하가 아니라(문장이 기다릴 뿐) 관리자 로그인이 된다. 마이그레이션을 다시 적용하는 단계는 재구성하지 않는다(cleanup 이 더한 열이 없게 되돌린다). 내보내기 길이(약 16.6분 추정, §9-3-1)가 녹화 길이에 맞지 않아 10분에 cleanup 이 끝낸다.
4. 운영자가 마이그레이션을 `systemd-run` 일시 유닛으로 띄운 것은 재구성이 고른 꼴이다(로그인이 끊겨도 기다리는 문장이 남는 길, 고객사 운영자가 긴 작업을 띄우는 흔한 꼴). 그 sudo 줄이 계기 흔적이다.

## 3. 숫자 근거 (2026-12-09, `scenario-stats.py`, 정식 + 후보)

- 서비스: civil-petition(민원, T 와 S 합) 16 → 17, commerce 40, core-banking 39, food-delivery 39(합 134 → 135). 지휘 세션 요청이 민원 두 도메인 20개이고 이번 반복은 `civil-petition-sms`. S 의 기존 후보는 F80-P(DB 메모리 OOM, A+B, 노드), F81-R(색인 삭제, F, DB 테이블(민원)), F84-R(WAS 앱 설정, G, 민원 포털 앱), F87-R(접속 허용 규칙, G, DB 인스턴스), F88-R(시퀀스 되돌림, Q, DB 테이블(민원 이력)), F90-R(열 이름 변경, L, DB 테이블(민원)) 여섯이다.
- 묶음: D(DB 잠금) 18(13%) → 19(14%). 20% 상한(약 27) 아래. S 에는 D 가 없었다(민원 16건의 주 묶음: G 4, K 3, A 3, F 1, P 1, D 1(F86-R, T), Q 1, O 1, L 1, A+B 1). 가장 큰 묶음은 J 21(15%), D, G 17(13%).
- 정답 위치: DB 테이블(민원) 2(F81-R, F90-R) → 3. 결제 경로 합계 14(10%)와 무관. 가장 큰 정답 위치는 노드, 디스크 14(10%).
- 단순 규칙 적중률(§3-1): 통과.
- 장부와 catalog 대조: 어긋난 id 없음(장부 맞출 것 없음).

이 후보를 고른 이유: S 의 기존 여섯은 DB 자원, 질의 계획, 앱 설정, 접속 규칙, 키 생성기, 스키마 불일치이고 "멀쩡한 두 작업이 겹쳐 잠금 대기열을 만드는" 꼴은 없다. 특히 같은 표, 같은 운영자 psql 경로, 같은 ALTER TABLE 줄을 쓰는 F90-R(열 이름 변경, 즉시 오류)과 계기 줄이 거의 같고 피해 꼴(대기열과 풀 고갈 대 즉시 없는 열 오류)이 달라, 관제 AI 가 "운영자 ALTER 줄이 보이면 그 문장이 스키마를 깼다" 로 찍지 못하고 연결 표본과 오류 꼴을 읽어야 한다(관계 H 성격의 감별 가치, §8). 잠금 대기열은 현실에서 반복되는 마이그레이션 사고 꼴이고(M21 의 Honeycomb, GoCardless, Jamf, Harness 2026-01-26), 원본 계기(배포, 스키마 변경)는 현실에서 가장 흔한 원인 계열이다.

### 3-1. 단순 규칙 적중률

`python3 scenario-stats.py <WT> --candidate F92-R`(정답지와 장부 행을 쓴 뒤):

- 판정 **통과**. 세트 구성 변경 원인 16/30(53.3%) → 16/31(51.6%), 하한 30% 위(묶음 D 는 변경 계기 '아니오').
- 규칙 1, 2, 6: 적중률 10.0% → 9.7%, 정밀 75.0% → 75.0%(미끼와 함께 60.0%). 규칙 5: 40.0% → 41.9%. 규칙 3, 4: 0.
- 상한(정밀 75%)을 넘는 규칙이 없고 이 후보가 밀지 않는다. 조건이나 권고 없음.

### 3-2. 후보 목록과 버린 이유 (3단계 넓게 뽑기)

출발은 부품 지도와 기전(M1~M23)이다. S 부품은 웹(Apache 프록시, 균형기), WAS(Tomcat, JVM, 풀, 세션 복제), DB(PostgreSQL 설정, 계정, 스키마, 표 상태, 잠금), 서버 자원(메모리, 디스크, CPU), 망과 서버 도달성, 부하기다. F90-R 시트 §3-2 가 버린 후보(MaxRequestWorkers, JVM 힙, shared_buffers, 비밀번호 회전, 호스트 방화벽, 균형기 구성원 등)는 같은 사유라 다시 적지 않는다.

| # | 후보(기전 × 부품) | 원본 | 결과 |
|---|---|---|---|
| 1 | 긴 내보내기 뒤에서 운영자의 열 추가 마이그레이션이 기다려 민원 표 전체가 줄을 섬 (D, DB 테이블(민원)) | Honeycomb 2024-08-06 공식 | **선택**. F66-R 등과 같은 원본, 같은 기전의 SMS 판, 차이는 §2 |
| 2 | 앱 계정이나 인스턴스의 statement_timeout 을 낮춰 구절 검색이 취소됨 (G, DB 계정) | 없음 | 버림 원칙 1: 공식 사후 보고를 찾지 못함(이번 반복 웹 검색 3회: GitLab 운영 이슈는 시간 초과를 줄이는 계획이나 느린 질의 사고, Broadcom KB 는 유지보수 실패, Supabase 는 안내 글) |
| 3 | WAS 의 Tomcat RateLimitFilter 가 모든 요청을 웹 서버 주소 하나에서 온 것으로 봐 거절 (G, 민원 포털 앱) | PostHog 2025-10-24 공식(M19, 리미터가 로드밸런서 IP 하나만 봄) | 버림 원칙 3: 거절이 429 라 접근 로그 감시 패턴(5xx)에 걸리지 않고 필터가 앱 로그를 남기지 않아 피해 흔적이 119 에 없다 |
| 4 | Apache 균형기 health check(mod_proxy_hcheck) 경로를 앱에 없는 곳으로 둬 두 WAS 를 다 뺌 (G, 민원 웹 서버) | Spreedly 2023-01-25 공식(M11, 코드 배포가 헬스 엔드포인트를 없앰) | 버림 원칙 1: 원본 계기가 코드 배포(엔드포인트 제거)이고, 설정이 헬스 경로를 잘못 가리킨 공식 사후 보고는 찾지 못함(웹 검색 2회, 교재와 예시 글뿐) |
| 5 | Apache failonstatus 가 정상 4xx(없는 접수번호 404, 처리 경합 409)에 WAS 를 오류 상태로 돌림 (G, 민원 웹 서버) | Spreedly 2022-03-28 공식(M23, 서킷브레이커가 의도보다 낮은 문턱에서 열림) | 버림 원칙 9: Apache 의 forcerecovery(기본 On)가 모든 구성원이 오류 상태면 곧바로 되살려 보내고, 문턱을 넘긴 응답 자체는 그대로 가서 사용자 피해가 거의 없다 |
| 6 | 운영자 VACUUM FULL 이 처리 이력 표를 다시 쓰는 내내 ACCESS EXCLUSIVE (D, DB 테이블(민원 이력)) | Coveralls 2025-04-06 공식(F67-R 정식과 같은 원본) | 버림 원칙 9: petition_history 는 heap 582 MB(약 450만 행, 12-09 실측)라 다시 쓰기가 4 vCPU 에서 수십 초로 짧고 포털은 그 표에 쓰기만 한다. F67-R 은 0.5 CPU 한도라 약 3분이었다 |
| 7 | dbsvr01 업무 NIC 패킷 손실이나 링크 끊김 (K, 노드) | Magic Pages 2026-10-20(F72-H 정식과 같은 원본) | 버림(사람 검토 필요): `vmlink.*` 하이퍼바이저 링크 표(HV_LINKS)가 T 의 탭만 허가해 S 에 쓰려면 66 도우미 재설치가 필요하다 |
| 8 | 외부 연계 폴링 빈도 증가나 동반 부하 몰림으로 DB 포화 (E, DB 인스턴스) | Fly.io 2026-04-23 | 버림 3단계 4: Fly.io 는 §4-1 후보 F74-R 의 원본이다. 다른 원본으로 동반 부하(vmload.north_south, 상한 120 rps)를 써도 동반 부하는 상주 여정 그대로(구절 검색 없음)라 DB 가 버티고 CPU 나눔은 앱을 몇 ms 만 늦춘다(vm-testbeds 피해 계산) |
| 9 | 두 WAS 의 JVM 힙 축소 롤아웃 (G, 민원 포털 앱) | 없음 | 버림 원칙 1, 3: 공식 사후 보고를 찾지 못함(웹 검색 1회, 벤더 KB 뿐), APM, JMX 가 없어 힙이 119 에 없다(F90-R 시트 후보 3 과 같음) |
| 10 | PostgreSQL max_connections 를 낮춤 (G, DB 인스턴스) | Gadget 2024-12-13(한도를 올리려던 재시작이 실패), Buttondown 2026-03-31(오래된 한도에 도달) | 버림 원칙 1, 9: 두 원본 모두 "한도를 잘못 낮춘 변경" 이 아니고, 평시 풀은 WAS 마다 연결 5 라 한도를 낮춰도 닿지 않는다 |
| 11 | 이름 해석 변경으로 DB 나 WAS 주소를 못 찾음 (M, 민원 포털 앱) | Intercom 2024-11-05(M16) | 버림 구조: JDBC URL 과 균형기 구성원이 모두 IP 라 포털이 이름 해석을 쓰지 않는다(`civil-petition/deploy/render.py:448-466`) |

서로 다른 부품: DB 표(1, 6), DB 계정과 인스턴스(2, 10), WAS 앱(3, 9, 11), 웹 서버(4, 5), 망(7), 부하(8). 이번 실행에서 막힌 후보(지휘 세션 전달): 없음. rejected 목록, 장부 §4-1, §5 에 같은 원본(Honeycomb 2024-08-06)과 같은 주입이 없다(F66-R 등은 같은 원본의 다른 도메인 정식이며 관계를 §8 과 contrast_with 에 밝힘).

## 4. 인과 사슬 (코드와 인프라 위치)

1. 계약: `scripts/scenarios/profiles/vmdb_lock_executor.py:101-116`(CONTRACTS F92-R, mode migration-queue, 내보내기 유닛 records-stats-export, application_name records-stats, 다섯 표, /pgdata/backup, 표 petition, 열 reply_channel varchar(20), 마이그레이션 유닛 petition-schema-update, min_reads_per_min 300, runtime_seconds 1500). 파라미터 검사 `check_migration_queue`: 표는 허가 목록(QUEUE_TABLES, petition 하나)이고 내보내기가 그 표를 맨 먼저 COPY 해야 하며(처음부터 쥐도록), 열 이름은 소문자 식별자이고 시나리오, test 같은 낱말 금지, 열 꼴은 허가 목록(QUEUE_COLUMN_TYPES, 기본값 없는 꼴만), 유닛 이름은 중립 이름(원칙 8).
2. 노드 본체: `scripts/scenarios/profiles/vmdb_executor_common.py` QUEUE_BODY. check: psql, xz, 다섯 표, 열 없음, 운영자 홈, records-stats 세션 없음, 30초 넘게 열린 트랜잭션 0, /pgdata/backup 에 2048 MiB 이상, 15초 동안 민원 표 seq_scan + idx_scan 으로 분당 접근. state: 두 유닛, 내보내기 세션, 기다리는 ALTER 세션, 파일, 카탈로그의 열 가운데 하나라도 있으면 ours, 못 읽으면 ours. op_apply_script `:809-816`: 가드를 건 뒤 root 가 내보내기 유닛을 띄우고(`queue_export_script`: BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY, COPY 다섯 번, COMMIT, LOCK 문장 없음) 그것이 민원 표의 AccessShareLock 을 쥘 때까지 20초까지 기다린 다음 운영자 한 줄을 낸다. 못 쥐면 모두 되돌리고 run 실패(운영자 로그인 없음). op_remove_script: 기다리는 ALTER 가 있을 때만 운영자의 pg_cancel_backend 한 줄. remove(root): ALTER 취소 → 마이그레이션 유닛 멈춤 → 내보내기 유닛 멈춤 → 세션 끝냄 → 파일 지움 → 열이 생겼으면 `SET lock_timeout = '10s'; ALTER TABLE petition DROP COLUMN reply_channel`(되돌리기가 다시 대기열을 만들지 않게). 가드(U8)의 되돌리기도 같은 순서.
3. 문장: `PetitionRepository.java:48-75`(findByReceipt, listMine, searchPublic, inbox: 모두 FROM petition), `:29-36`(create, @Transactional, 첫 문장 INSERT INTO petition), `:79-92`(process, @Transactional, SELECT ... FOR UPDATE 와 UPDATE petition). 로그인(findUser, app_user)과 통계(departmentStats, stats_dept_monthly)는 민원 표를 부르지 않는다.
4. 풀: `civil-petition/deploy/templates/was/petition-context.xml:12-14`(connectTimeout, loginTimeout 3, maxActive 40, maxWait 3000, socketTimeout 없음). 대기열에 선 문장은 연결을 끝없이 쥐고, 40 이 차면 그다음 빌리기는 3초 뒤 실패한다.
5. 앱 응답: `ApiExceptionHandler.java:23-26`(DataAccessException → ERROR 'database access failed: <가장 깊은 원인>' 와 503). 읽기(@Transactional 아님)는 JdbcTemplate 이 연결을 못 얻으면 CannotGetJdbcConnectionException(DataAccessException)이라 ERROR 와 503 이다. 트랜잭션인 신청과 처리는 트랜잭션 시작에서 CannotCreateTransactionException 이라 이 처리기를 거치지 않아 ERROR 줄 없이 500 일 수 있다(F86-R 시트 §9-4 3번과 같은 주의, 첫 실행 확인).
6. 웹 서버: `civil-petition/deploy/templates/web/petition-site.conf:16`(ProxyPass ... timeout=30). 이 timeout=30 은 균형기(balancer://) ProxyPass 에 붙어 "남는 구성원을 기다리는 상한" 이다. 구성원 줄(`civil-petition/deploy/render.py:463-464`, connectiontimeout=3 retry=30)에는 timeout 이 없고 저장소는 Timeout, ProxyTimeout 을 덮어쓰지 않으므로 WAS 응답 읽기 상한은 Ubuntu 기본 Timeout 300초다(2026-12-10 프록시 300초 점검, docker 시험). 그래서 대기열에 걸린 요청은 부하기가 10초에 떠나도 웹 작업자(mpm_event 기본 MaxRequestWorkers 150) 하나를 응답이 오거나 약 300초가 될 때까지 쥔다. 300초가 되면 접근 로그 502 와 오류 로그 '(70007)The timeout specified has expired ... AH01102', 'AH00898' 이 그 요청을 받은 지 약 300초 뒤 쓰인다. 그 전에 대기열이 풀리면(ALTER 취소나 내보내기 끝) 그 요청은 200(처리는 409 일 수 있음)으로 끝난다. 앱이 돌려준 503 은 다른 WAS 로 넘기지 않는다(두 WAS 모두 같은 DB).
7. DB 설정(2026-12-09 dbsvr01 읽기 전용 조회): lock_timeout 0, statement_timeout 0, idle_in_transaction_session_timeout 0, client_connection_check_interval 0, max_connections 200, log_lock_waits on, log_statement ddl, log_min_duration_statement 1000. 잠금 대기 줄('process N still waiting for AccessExclusiveLock on relation ... after 1000 ms')과 DDL 문장 줄은 LOG 수준이라 로그 감시 패턴(ERROR, FATAL, WARNING) 밖이다(`templates/db/logging.conf:27`, `:43`).
8. 흔적 통로: `civil-petition/deploy/monitoring/log-monitors.json:23-26`(auth.log sudo COMMAND WARN), `:54-58`(앱 로그 ' ERROR '), 접근 로그 5xx, 오류 로그 ':error]'. 30분마다 도는 표 통계 작업(`templates/db/pg-table-stats`)은 첫 읽기가 민원 표를 잠그지 않고 다시 세기는 lock_timeout 200ms 로 조용히 끝나 이 장애에 흔적을 섞지 않는다(그 파일 머리 주석).

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): dbsvr01 SMS 서버 대상 `ef2e9ef9-936c-4a8e-afc8-b4e1a19b715d`, target_kind node(그 서버 PostgreSQL 민원 표에 운영자가 lock_timeout 없이 돌린 마이그레이션). S 에는 DB 대상이 없어 서버 대상으로 적는다(F81-R, F88-R, F90-R 과 같음).
- 계기(`trigger_target_id`): 비움(근본과 같은 곳, 운영자 DDL 이 곧 계기).
- 정답 인정(accept): dbsvr01 이름과 대상 번호, auth.log 감시 대상(`fb2b26aa-...`, 운영자 변경 줄이 나온 곳), PostgreSQL 로그 감시 대상(`0fb375aa-...`, DB 서버 로그). 입도가 node 라 내보내기 작업을 원인으로 든 답도 같은 서버라 정답이다(내보내기와 마이그레이션은 같은 서버의 두 작업).
- 부분(partial): wassvr01, wassvr02(오류를 낸 WAS)와 그 앱 로그 감시, websvr01(5xx 를 돌려준 곳).
- 원칙 6: 포털 문장과 내보내기(읽기)는 정당하고, PostgreSQL 은 잠금을 대기열 순서로 줬을 뿐이다. 잘못된 것은 긴 읽기가 도는 동안 잠금 대기 상한 없이 그 표의 배타 잠금을 요청한 운영자의 마이그레이션이다(원본 Honeycomb 의 "기술적으로 안전한 마이그레이션이 느린 질의 뒤에서 기다리며 표를 막음" 과 같은 층위, F66-R 정답과 같은 층위).
- 원칙 5: 관제 데이터만으로 낼 수 있다. dbsvr01 auth.log 감시 줄이 ALTER TABLE petition ADD COLUMN 을 그대로 보이고, 같은 서버에서 내보내기(psql, xz)가 돌며, 연결이 풀 상한 쪽으로 쌓이고 오류가 풀 기다림 꼴이라 "DB 에서 문장이 끝나지 않아 연결이 쌓였다" 까지 선다. 누가 누구를 기다렸는지(잠금 사슬)는 DPM 이 없어 데이터 밖이라 beyond_data 로 둔다.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 기대 |
|---|---|---|
| 감지 | websvr01 접근 로그 5xx 급증, wassvr02 앱 로그 ERROR 급증, dbsvr01 5432 연결과 postgres 프로세스 수 급증 | 이벤트, 군집, 인시던트는 기대로만 적는다(합격 조건 아님) |
| 피해 판정 | 러너: 상주 부하 접수번호 조회 비정상 비율(설계 약 1.0, 문턱 0.5) | 평시 창별 최대 약 0.087(없는 번호 1%) |
| RCA | dbsvr01 auth.log 운영자 systemd-run ... ALTER 줄, 같은 서버의 psql, xz, 연결과 postgres 프로세스 증가, 풀 기다림 꼴 오류, DB 자원은 포화되지 않음 | §7 |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

평시 값은 2026-12-09 KST(15~16시 반) 119 조회(읽기 전용, 날짜 분할과 시각 범위를 건 질의, 119 자료는 11-30 부터). 날짜별 수치는 하루 전부인 날(12-01~12-08)만 센다. 민원 두 테스트베드의 읽기 부하가 12-09 14:40 KST 쯤 올라(커밋 77bb1be) CPU 값은 그 뒤 값을 함께 적는다.

| 단계 | 읽는 곳(표, 칸, 대상) | 평시 | 장애 때(설계 예상, 첫 실행에서 확인) |
|---|---|---|---|
| 1. 사용자 피해 | `lucida_logs_local`, `event_source=log_monitor`, websvr01 접근 로그 감시 `d4394f56-...`(ERROR = 5xx 줄) | 9일 13줄(12-08 한 묶음 12, 11-30 WARN 1) | 5xx 가 cleanup 까지 이어지고 경로가 조회, 목록, 검색, 신청, 함, 처리에 걸침, 풀이 찬 뒤 로그인과 통계도 |
| 2. 어느 WAS 인가 | 같은 표, wassvr02 앱 로그 감시 `c97d51e4-...`(전달 확인됨), wassvr01 앱 로그 감시 `d2063720-...`(11-30 뒤 0줄) | wassvr02 WARN 하루 1~3(야간 배치 느린 요청), ERROR 0 | 두 WAS 모두 같은 꼴 'database access failed' ERROR(연결을 제때 못 얻음). wassvr01 은 전달이 확인되면 |
| 3. 왜 실패하나 | 앱 ERROR 줄 본문 | 없음 | 원인 문구가 풀 기다림 시간 초과 꼴(Tomcat JDBC 'Timeout: Pool empty. Unable to fetch a connection in 3 seconds' 예상): 없는 열, 연결 거부, 로그인 거절이 아님 |
| 4. DB 쪽에서 무엇이 쌓이나 | `host_connections`(dbsvr01 `ef2e9ef9-...`, local_port 5432, remote_addr), `process_snapshot`(dbsvr01, name postgres 수) | WAS 별 5432 연결 표본 중앙 5, 최대 7~8(7일, 그리고 읽기 부하를 올린 뒤 12-09 14:45~16:33 KST 도 같음). 한 표본의 postgres 프로세스 중앙 16, 올린 뒤 최대 19 | WAS 별 연결이 풀 상한 쪽으로 쌓이고 postgres 프로세스 수가 함께 늚: 문장이 DB 에서 끝나지 않고 있다 |
| 5. DB 서버에서 무엇이 돌았나 | `process_snapshot`(dbsvr01, name psql, xz, user postgres) | 7일 동안 psql, xz 0(12-09 16:33 KST 재조회, 설계 실측의 짧은 실행은 표본에 걸리지 않았다) | postgres 계정의 psql 과 xz 가 장애 동안 이어서 보임(내보내기와 기다리는 마이그레이션) |
| 6. 누가 무엇을 바꿨나 | dbsvr01 auth.log 감시 `fb2b26aa-...`(WARN, 'COMMAND=') | WARN 줄 KST 날짜별 12-01~12-08: 204, 195, 191, 199, 191, 193, 203, 210(대부분 CRON 의 root 세션 열림과 운영자 확인), 보이는 문장에 ALTER 0 | 운영자 sysop(TTY 있음, USER=root)의 'systemd-run --unit=petition-schema-update --uid=postgres psql -X -d petition -c ...ALTER TABLE petition ADD COLUMN reply_channel varchar(20)...' 한 줄이 장애 시작 무렵 |
| 7. DB 가 멀쩡한가 | VM `sms.cpu.utilization`(dbsvr01 `1b3e4ab0-...`), 메모리, `/pgdata` 사용률(`4cde88d8-...`), `process_snapshot` postmaster pid, `sms.server.icmp_status` | CPU 12-09 14:40 KST 전 약 1%(12-08 15시 KST 뒤. 그 앞 12-05~12-08 은 시간 평균 1~22%), 뒤 약 26~31%(구절 검색, 14:40~15:41 KST 실측, 밤 저점 미실측), /pgdata 9% | CPU 포화 아님(압축 코어 하나, 포털 문장은 기다림), 메모리 평평, /pgdata 조금 늘 수 있음(압축 파일), postmaster pid 그대로, ICMP 정상 |
| 8. 다른 원인 배제 | 두 WAS 와 websvr01 auth.log 감시, VM `sms.cpu.utilization`(websvr01 `896ac068-...`, wassvr01 `80067856-...`, wassvr02 `c5b08966-...`) | 웹, WAS CPU 12-09 14:40 KST 뒤 약 3.6~4.2% | 웹, WAS 쪽 운영자 변경 줄 없음. 웹, WAS CPU 는 근거로 쓰지 않는다(일이 줄어 내려갈 수도, 실패마다 예외 기록이 늘어 오를 수도 있다) |

조회 예(평시 dbsvr01 쪽 5432 연결, 2026-12-09 KST):
```
SELECT quantiles(0.5,0.99,1)(c) FROM (SELECT timestamp, remote_addr, count() c FROM lucida.host_connections
 WHERE timestamp > now() - INTERVAL 7 DAY AND target_id='ef2e9ef9-936c-4a8e-afc8-b4e1a19b715d' AND local_port=5432
   AND remote_addr IN ('192.168.131.21','192.168.131.22') GROUP BY 1,2)
→ [5,5,7]
```
조회 예(dbsvr01 프로세스 표본 7일, psql, xz, postgres): `SELECT name, user, count(), uniqExact(ts), uniqExact(pid) FROM lucida.process_snapshot WHERE ts > now() - INTERVAL 7 DAY AND target_id='ef2e9ef9-...' AND name IN ('psql','xz','postgres','pg_dump') GROUP BY 1,2` → postgres 160,019 행(표본 10,062), pg_dump 6(밤 백업), psql, xz 는 이 조회 시점에 0. 로그 감시 9일 날짜별 집계(dbsvr01 auth.log, syslog, websvr01 접근, 오류, 두 앱 로그, 두 Tomcat 접근, 두 catalina.out, PostgreSQL) → 위 1, 2, 6단계 값과 아래 "전달 실측 없음".

전달 실측이 없는 감시(11-30 뒤 119 에 0줄, 12-09 재조회): dbsvr01 PostgreSQL 로그 `0fb375aa`, 두 WAS Tomcat 접근 로그 `86fc8dcd`, `0c4c7c2b`, 두 catalina.out `7c75136a`, `af15e17d`, wassvr01 앱 로그 `d2063720`. 정답지 근거에 '없다' 로 쓰지 않았고 '생긴다' 로 쓴 곳은 wassvr01 앱 로그 하나이며 '전달이 확인되면' 조건을 달았다. 다른 증거 길(wassvr02 앱 로그, 연결 표본, 프로세스 표본, websvr01 접근 로그, auth.log)이 전달 확인된 통로다.

핵심 증거가 표본 데이터가 아니다: 로그 감시는 패턴에 맞는 줄 전수, 연결과 프로세스는 30초, 60초 전체 표본이다. 트레이스, APM, DPM 은 이 도메인에 없다.

## 8. 감별

### 8-1. 같은 증상의 다른 원인과 가르기

| 비교 | 공통 | 가르는 관측 |
|---|---|---|
| F66-R(같은 원본, 같은 기전, 정식) | 느린 내보내기 뒤 열 추가 마이그레이션, 표 전체가 줄을 섬 | F66-R 은 쿠버네티스 commerce 에서 DPM 세션 표가 blocked 사슬을 보이고 마이그레이션 문장은 관측에 없다. F92-R 은 사슬이 데이터 밖이고 운영자 sudo 줄이 ALTER 문장을 보인다 |
| F90-R(같은 S 포털, 같은 운영자 psql 경로, 같은 민원 표 ALTER TABLE) | dbsvr01 운영자 ALTER TABLE petition 줄 뒤 포털 5xx | F90-R 은 오류가 없는 열 이름이고 그 열을 부르는 두 경로만 즉시 실패, 연결 수는 늘지 않음. F92-R 은 오류가 풀 기다림 꼴이고 민원 표를 부르는 모든 경로가 멈추며 연결이 풀 상한 쪽으로 쌓인다 |
| F86-R(T 포털 db01, 내보내기 작업의 표 잠금) | DB 서버의 내보내기 작업, 풀 고갈, 503 | F86-R 은 내보내기 자신이 SHARE 를 잡아 쓰기만 막고 운영자 변경 줄이 없다. F92-R 은 내보내기가 읽기 잠금뿐이고 운영자 ALTER 줄이 있으며 읽기까지 막힌다 |
| F81-R(같은 S 포털, 운영자 psql 색인 삭제) | dbsvr01 운영자 psql 줄 뒤 풀 고갈, 전면 5xx | F81-R 은 DB CPU 포화(조회마다 표 전체 읽기)와 느린 요청. F92-R 은 DB CPU 포화 아님(문장이 실행 중이 아니라 기다림) |
| F87-R, F84-R, F89-R(접속 규칙, 앱 데이터소스, 계정) | 포털 DB 경로 5xx | 그쪽은 연결 단계 거절이라 연결 수가 늘지 않거나 줄고 오류가 거부, 인증 꼴. F92-R 은 연결이 맺어진 채 쌓인다 |
| F80-P(같은 S 포털 DB 메모리 OOM) | DB 쪽 장애, 전면 5xx | F80-P 는 postmaster 재시작, 메모리 바닥. F92-R 은 둘 다 아님 |
| 미끼(웹 설정 재적용, WAR 재배포, U7) | 웹, WAS 쪽 운영자 줄 | 재배포는 한 WAS 의 짧은 503 이고 오류 꼴과 DB 연결 증가가 없다. F92-R 은 두 WAS 가 같은 꼴로 실패하고 장애 시작 무렵 변경 줄은 dbsvr01 의 ALTER 다 |

### 8-2. 정답지 감별(must_support, must_rule_out, contrast_with)

정답지 `scenario-metadata.json` F92-R 에 적었다. must_support 여섯: auth.log ALTER 줄(녹화 앞 구간에 민원 표 ADD COLUMN 문장 없음. 같은 dbsvr01 에 ALTER 를 쓰는 F81-R, F90-R 이 앞에 녹화될 수 있어 ALTER 전체가 아니라 ADD COLUMN 으로 좁혔다), psql 과 xz, 연결과 postgres 프로세스 증가(맺어진 채), wassvr02 앱 ERROR 풀 기다림 꼴(wassvr01 은 전달 확인되면), 접근 로그 5xx 가 여러 민원 경로, DB 자원 포화나 바닥 아님. must_rule_out 여섯: 스키마 불일치(F90-R) 아님, DB 다운이나 거부 아님, 색인 삭제나 느린 질의나 부하 급증 아님, 디스크나 키 생성기 아님, WAS 나 웹 서버 변경 아님, 망 아님. contrast_with: F66-R, F90-R, F86-R, F81-R, F80-P.

근거 칸 규칙(2026-12-09 사용자 결정, 스킬 `references/files-and-checks.md` 의 "정답지 근거 항목 쓰기")을 처음부터 따랐다: 숫자(풀 40, 3초, 10초, 300초, 약 10분), 상태코드 글자(503, 500, 502), 서버를 건너는 순서를 근거 칸에 넣지 않고 설명 칸, story_ko.design_notes, 이 시트에 둔다. 주입이 덜어 내는 자원(DB 의 질의 CPU)은 '포화되지 않는다' 로 적고, 방향을 정할 수 없는 웹과 WAS CPU(일은 줄지만 실패마다 예외 기록이 는다)는 근거에서 뺐다. 부하 급증 배제는 '연결이 쌓이는 동안 DB CPU 가 포화되지 않음' 과 운영자 ALTER 줄로 세웠다. /pgdata 는 '가득 참 근처로 가지 않는다(조금 늘 수 있다)' 로, ICMP 는 '내려간 채로 있지 않다(평시처럼 한 표본씩 0 이 날 수 있다)' 로 적었다. 부하기 원천(도착률, 단계 결과)은 근거에 쓰지 않았다. 평시에도 나는 느린 요청 WARN 은 근거에 쓰지 않았다(회복 때 몇 줄 생길 수 있음, §9-4).

### 8-3. 미끼와 "운영자 변경 줄 = 정답" 지름길

장애 시작 무렵의 운영자 줄은 dbsvr01 의 ALTER 하나이고 그것이 정답 서버라 "운영자 줄을 찍는" 지름길이 이 시나리오에서는 맞는다. 다만 그 줄을 F90-R 처럼 "스키마가 깨졌다" 로 읽으면 기전이 틀리고(정답 서버는 같아 입도 node 에서는 맞음), 같은 S 의 F81-R, F88-R, F90-R 과 이 시나리오가 모두 dbsvr01 운영자 psql 줄을 가지므로 기전 설명(must_support 3, 4)이 감별 몫을 한다. 단순 규칙 적중률은 §3-1 대로 상한 아래다.

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유: 한도가 찬다

리눅스 CPU 나눔은 이 장애와 무관하다(xz 는 코어 하나). 피해는 "대기열에 선 문장이 풀 40 을 다 쥔다" 는 한도에서 온다. 민원 표를 부르는 요청 몫: 상주 여정(신청 8, 조회 30, 목록 25, 검색 15, 담당자 11, 통계 6, 로그인 5)의 89%, 읽기 부하 여정(조회 45, 검색 35, 구절 검색 15, 통계 5)의 95%. 저점(상주 5 + 읽기 10 rps)에서 WAS 마다 초당 약 6.7 요청이 풀에 쌓여 40 은 약 6초에, 바쁜 시간(30 + 60 rps)에는 약 1초에 찬다. 그 뒤 연결이 필요한 모든 빌리기가 maxWait 3초 뒤 실패한다(부하기 시간 제한 10초 안). 대기열에 걸린 요청(WAS 마다 최대 40)은 부하기에서는 10초 시간 초과로 끝나지만, 웹 서버는 그 요청마다 작업자를 WAS 응답 읽기 상한 약 300초까지 쥐고(§4 6번, 그때 502), Tomcat 스레드는 대기열이 풀릴 때까지 묶인다(maxThreads 200 안). 그래서 두 번째 한도가 있다: 두 WAS 합 약 80 요청이 websvr01 웹 작업자 150 가운데 80 을 약 300초 쥐어, 남은 약 70 으로는 3초짜리 실패를 초당 약 22건(70 / 3.15)만 받는다. 합계 부하가 그보다 크면 요청이 웹 접수 줄에서 기다려 신청까지 부하기 10초 시간 초과(entry_status 0)가 되므로 이 한도가 녹화 시각을 정한다(§9-2). 연결은 맺기와 로그인이 잠금과 무관해 막히지 않는다(max_connections 200 안: 두 풀 80 + 내보내기, 마이그레이션, 배경 프로세스).

### 9-2. 판정, 강도, 중단 모의

- 강도 하나로 고정: 다섯 표 내보내기(petition 먼저), 열 reply_channel varchar(20), 10분 유지(min_hold 10m, timeout 15m), RuntimeMaxSec 1500, preflight 민원 표 접근 하한 분당 300(15초 측정), 긴 트랜잭션 30초.
- 성공: `lookup_nonok_rate`(loadgen.read_step_status_rate, 접수번호 조회, 로그인 없는 공개 경로) ≥ 0.5 가 3틱. 신청 단계는 쓰지 않는다(로그인이 풀린 가상 사용자는 신청을 안 보냄).
- 배제: `achieved_rps` < 2.0 이 2틱(부하가 실제로 끊겼을 때만. 읽기 부하 피크 60 rps 에서 3초 응답이면 가상 사용자 상한 150 에 닿아 일부 반복이 빠질 수 있으나 2 아래로는 가지 않는다).
- 필수 중단: `entry_status`(마지막 신청 상태) = 0 이 2틱. 풀이 차기 전 신청은 대기열에서 10초 시간 초과(0)라 0 이 한 틱 나올 수 있다. 풀이 차면 신청이 3초 뒤 500(또는 503)이라 값을 덮는다.

모의(2026-12-10 다시 함, 웹 작업자 150 과 WAS 응답 읽기 상한 300초를 넣음. 스크립트 `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/fix03/f92r/f92r_sim_web.py` 와 구동 `drive.py`, 결과 `p300.txt`(300초), `p30.txt`(참고, 옛 30초 가정), 각 100회. 지휘 세션 프록시 300초 점검의 `audit300/f92r_sim_web.py` 가 출발점): 두 k6 시나리오(baseline 옛 여정 R, browse 로그인 없는 조회 B, 시나리오마다 가상 사용자 상한 150), WAS 번갈아 나눔과 로그인 세션 유지, 웹 작업자 150(요청은 도착 순서대로 빈 작업자를 받고 커널 접수 줄에서 기다리며, 부하기가 10초에 떠나도 작업자는 끝까지 쥠). t0 에 대기열이 생기고 t0 + 600초(ALTER 취소)에 풀린다. t0 뒤 민원 표를 쓰는 요청은 풀에 자리가 있으면(WAS 마다 40) 취소까지 연결을 쥐고, 웹 작업자는 min(취소까지 남은 시간, 300초) 동안 쥐인다(그때 502, 웹이 놓아도 WAS 풀은 취소까지 차 있음). 풀이 찬 뒤에는 로그인과 통계를 포함한 DB 요청이 3.0~3.3초에 503(신청 500). 틱 15초 무작위 위상, 조회 창 30초, 신청 문서 10초.

| 상주 + 읽기 rps(KST 시각 값) | 2틱 연속 0 (필수 중단) | 0 틱 하나 이상 | 성공 도달(중앙/최대, 초) | 장애 중 신청 응답 중앙/최대(초) | browse 버린 반복(최대) | (참고) 옛 30초 가정의 필수 중단 |
|---|---|---|---|---|---|---|
| 5 + 10 (4시) | 0/100(평가 다른 시드 1/100) | 22/100 | 58/70 | 3.1/3.3 | 0 | 0/100 |
| 6 + 11 (5시) | 0/100(평가 다른 시드 1/100) | 28/100 | 59/69 | 3.2/3.3 | 0 | 0/100 |
| 7 + 14 (6시) | 0/100 | 24/100 | 60/70 | 3.1/3.3 | 0 | 0/100 |
| 9 + 18 (7시) | **100/100** | 100/100 | 61/71 | 10.0/10.0 | 881 | 0/100 |
| 11 + 23 (8시) | **100/100** | 100/100 | 62/72 | 10.0/10.0 | 2,700 | 17/100 |
| 14 + 29 (9시) | **100/100** | 100/100 | 64/74 | 10.0/10.0 | 5,576 | 16/100 |
| 30 + 60 (15~17시) | **100/100** | 100/100 | 67/76 | 10.0/10.0 | 25,361 | 53/100 |

읽는 법: 풀이 차는 순간 두 WAS 에서 약 80 요청이 취소(약 10분)까지 대답을 받지 못해 웹 작업자 80 을 300초 쥔다. 남은 약 70 으로는 3초짜리 실패를 초당 약 22건만 받으므로 합계 약 21 rps(6시 값) 이하는 견디고, 27 rps(7시 값) 이상은 요청이 웹 접수 줄에 쌓여 신청까지 10초 시간 초과(entry_status 0)가 이어진다. 300초가 지나 작업자가 풀려도 다시 풀 대기 3초 실패만 남아 필수 중단은 이미 났다. 성공 조건(조회 비정상 0.5, 3틱)은 모든 부하에서 약 1분 안에 선다. 강도로는 살릴 수 없다: 붙잡히는 수는 풀 크기 40 x 2 라 강도 손잡이가 아니고, ALTER 에 짧은 lock_timeout 을 주면 원본 꼴(lock_timeout 0)이 깨져 다른 시나리오가 되며, min_hold 10분이라 300초 전에 풀 수도 없다.

**결정: 녹화 시각을 좁힌다.** 장애 구간(주입 ~ cleanup, 약 12분)이 KST 05:10~07:20 안에 들고, 부하기 k6 1시간 반복이 7시 값(합계 27 rps)으로 바뀌는 약 07:37 전에 cleanup 까지 끝나게 한다. k6 반복은 매시 경계가 아니라 반복 시작 시각(77bb1be 적용 14:36~14:38 KST 기준 약 xx:37, 부하기 재시작마다 바뀜)에 그 시각의 목표를 정하므로 이 창의 실제 부하는 05:10~05:37 4시 값(15 rps), 05:37~06:37 5시 값(17), 06:37~07:37 6시 값(21)이고 모두 위 표에서 0/100 이다. 그날 loadgen 의 반복 시작 시각을 보고 맞춘다. 05:00 전은 야간 보관 배치(02:20~05:00)의 긴 트랜잭션을 preflight 가 거절하고 01:10 월 통계 갱신 배치와 03:30 백업도 있다. preflight 하한(민원 표 접근 분당 300)은 4시 값에서도 약 분당 900 이라 이 창을 막지 않는다. 같은 새벽 창을 F81-R(05:40~07:00), F86-R 도 쓰므로 같은 날에는 하나만 녹화한다(큐 note). 모의는 평시의 몰림과 로그인 상태 변화를 빼고 고정 흐름만 넣었으므로 중단 확률은 **모의보다 클 수 있다**. 6시 값(21 rps)은 견디는 한계(약 22/s) 바로 아래다. 평가 모의(웹 작업자 145 에서 7+14 는 0/50 이지만 신청 응답 중앙이 3.1초에서 4.6초로 늘고, 140 에서 50/50)로 보면 작업자 여유가 약 5~10 개뿐이다. 그래서 **첫 녹화는 장애 구간이 약 06:37 전에 끝나게(4, 5시 값) 하고 06:37~07:20 은 둘째 선택이다.** 또 장애 구간이 k6 반복 시작(약 05:37, 06:37)을 품지 않게 한다(풀이 찬 동안 k6 가 새로 시작하면 setup() 의 공개 검색이 실패해 조회 404 가 늘 수 있다, F86-R 시트와 같은 주의). 1순위 주입은 약 05:40~06:22 다. 4, 5시 값의 필수 중단은 약 1% 이하로 읽는다(다른 시드에서 1/100). 실행기 preflight 에는 부하 상한이 없어(민원 표 접근 하한 분당 300 만 본다) 시각은 큐 note 로만 지켜진다. 상한 계약 키를 더하는 것은 실행기 동작 변경이라 이번 정정 범위 밖이다(사람이 할 일). 300초 값 자체는 아직 실환경에서 터진 적이 없어(119 12-02~12-09 0줄) 이 녹화가 첫 실측이다(§9-4 5번).
- 2026-12-21 정정(위상 실측): ld-01(a99fc84) OOM 고침 뒤 부하기 저널 'starting 1h k6 run' 실측: T(civil-petition) 12-21 15:41:18, 16:41:18, 17:41:19 KST, S(civil-petition-sms) 15:41:16, 16:41:16, 17:41:17 KST. 반복마다 0~1초씩 늦어진다. 고정값으로 둔다(tb-master). F92-R 은 S 라 반복 경계는 약 05:41:16, 06:41:16, 07:41:16 이다(위 05:37, 06:37, 07:37 대신). 상한 07:00 + 20분 = 07:20 cleanup, 회복 제한 10분까지 07:30 으로 7시 값 반복 시작 앞 약 11분이다. 시작 창 값은 바꾸지 않았다.

### 9-3. 되살리기 길

cleanup: 운영자가 다시 로그인해 기다리는 ALTER 를 `pg_cancel_backend` 로 취소(기다리는 것이 있을 때만) → 대기열이 곧바로 풀려 줄 서 있던 문장(WAS 마다 약 40)이 끝나고 풀이 빈다(WAS 재시작 불필요). 이어서 실행기가 root 로 남은 취소, 마이그레이션 유닛 멈춤, 내보내기 유닛 멈춤(psql, xz 끝남), application_name records-stats 세션 끝냄, 파일 지움, 열이 생겼으면 lock_timeout 10s 로 DROP COLUMN. 가드(U8, 기한 = 최대 주입 시간 + 여유)도 같은 순서로 한다. 시험(`tests/test_ready_profile_executors.py` SmsVmExecutorTests 의 migration_queue 셋)이 네 경우를 본다: 정상 cleanup(운영자 취소 뒤 root), 운영자 로그인 실패(root 가 전부), 가드 발동(cleanup 이 안 옴), 재부팅 뒤(유닛과 세션은 사라지고 파일만 남음 → cleanup 이 지움), 낡은 가드 파일(preflight 가 그대로 재고 다음 run 이 새로 검), 활동 뷰를 못 읽을 때(가드 유지, recovery 기다림), 내보내기가 먼저 끝나 ALTER 가 지나간 경우(운영자 취소 없음, root 가 열을 지움), 내보내기가 읽기 잠금을 못 쥔 경우(운영자 로그인 없이 되돌리고 run 실패). 디스크: 압축 결과 수백 MB(표본 압축비 7~11배), /pgdata 여유 약 85 GB.

### 9-3-1. 내보내기 길이 근거 (dbsvr01 표본 실측, 강도 가정의 근거)

10분 cleanup 전에 내보내기가 끝나지 않는다는 가정(§9-2 min_hold, §9-4 2번)의 근거다. 2026-12-09 15:37:31~15:37:46 KST, dbsvr01 에서 운영자 계정 sysop 의 ssh 한 세션(아래 §13 접속 기록 2)으로 표마다 아래를 차례로 돌렸다. **xz 는 dbsvr01 에서 돌았다**(파이프 전체가 dbsvr01 의 원격 셸 안에서 돌고 104 로는 압축 크기 숫자만 왔다).

```
sudo -u postgres psql -X -At -d petition -c "SELECT reltuples::bigint FROM pg_class WHERE relname='<표>'"
/usr/bin/time -f '%e' sudo -u postgres psql -X -q -d petition -c "COPY (SELECT * FROM <표> TABLESAMPLE SYSTEM (5)) TO STDOUT" \
  | tee >(wc -c >/tmp/.c_<표>) | xz -T1 | wc -c          # 끝에 rm -f /tmp/.c_<표>
```

| 표 | 추정 행(reltuples) | 5% 표본 COPY 글 | psql 이 끝날 때까지(초) | 압축 뒤 | 표본 속도(MB/s) | 전체 추정 COPY 글 | 전체 추정 길이 |
|---|---|---|---|---|---|---|---|
| petition | 2,035,216 | 23,027,362 B | 7.80 | 2,084,348 B(11배) | 약 2.95 | 약 460 MB | 약 156초 |
| petition_answer | 2,004,179 | 8,878,863 B | 6.56 | 961,968 B(9배) | 약 1.35 | 약 178 MB | 약 131초 |
| petition_history | 4,367,867 | 21,193,779 B | 12.70 | 2,510,604 B(8배) | 약 1.67 | 약 424 MB | 약 254초 |
| petition_archive | (재지 않음, heap 1,556 MB) | | | | T db01 실측 8.40(F86-R 시트 §4) | T 1,665 MB 와 비슷하다고 봄 | 약 198초 |
| petition_history_archive | (재지 않음, heap 587 MB) | | | | T db01 실측 약 2.0 | T 511 MB 와 비슷하다고 봄 | 약 255초 |
| 합 | | | | | | 약 3.2 GB | **약 994초(약 16.6분)** |

읽는 법과 한계:

- psql 은 파이프가 차면 xz 를 기다리므로 "psql 이 끝날 때까지" 가 표본을 xz 로 미는 데 걸린 시간이다. 전체 길이는 표본 시간 x 20 으로 셈했다(크기에 비례한다고 봄).
- TABLESAMPLE SYSTEM 은 5% 의 블록을 흩어 읽어 표본 시간에 읽기 시간이 섞였을 수 있다(그 시각 dbsvr01 은 buff/cache 약 7.3 GB, shared_buffers 2 GB 라 대부분 캐시라고 보지만 재지 않았다). 그러면 실제 내보내기(순차 읽기)는 이 추정보다 짧다. 압축이 1.6배 빠르면 다섯 표 합이 약 10분이 된다.
- 같은 날 15:34 KST 조회(§13 접속 기록 1, 읽기 전용 트랜잭션): petition n_live_tup 2,065,431, heap 1,379 MB(색인 포함 2,093 MB), petition_answer heap 226 MB, petition_history heap 582 MB, petition_archive heap 1,556 MB, petition_history_archive heap 587 MB, /pgdata 98G 중 9%.
- 보관 표 둘은 S 에서 재지 않고 T db01 실측(F86-R 시트) 속도를 썼다. 두 테스트베드는 같은 앱과 같은 쓰기 흐름이라 같은 크기 대로 본다.
- 내보내기가 10분 cleanup 전에 끝나면 ALTER 가 그 순간 지나가 대기열이 풀리고 피해가 일찍 끝난다. 그래도 성공 판정(모의 95% 분위 약 61초)은 이미 찬 뒤이고, 열은 cleanup 이 lock_timeout 을 건 DROP COLUMN 으로 지운다. 그래서 강도를 바꾸지 않고 첫 실행 확인 항목(§9-4 2번)으로 둔다.

### 9-4. 첫 실행 확인 항목 (아직 실측 없음)

1. dbsvr01 auth.log 감시의 운영자 sudo 줄 꼴(`COMMAND=/usr/bin/systemd-run --unit=petition-schema-update --uid=postgres psql -X -d petition -c 'ALTER TABLE petition ADD COLUMN reply_channel varchar(20)'`, 빈칸 든 인자를 작은따옴표로 감쌈)과 cleanup 의 pg_cancel_backend 줄
2. 내보내기 길이(설계 약 16.6분 추정, §9-3-1, 10분 cleanup 전에 끝나 ALTER 가 지나가지 않는지. 지나가면 그 순간 대기열이 풀려 피해가 짧아진다)와 프로세스 표본의 postgres psql, xz
3. 연결 표본에서 WAS 별 5432 연결이 풀 상한(40) 근처까지 오르는지와 postgres 프로세스 수 증가
4. wassvr02 앱 로그 감시의 ERROR 문구 꼴(Tomcat JDBC 'Timeout: Pool empty. Unable to fetch a connection in 3 seconds' 예상, 여러 줄 예외가 감시 줄을 몇 줄씩 만드는지), 신청과 처리의 500 이 ERROR 줄 없이 나는지, wassvr01 앱 로그 감시의 전달 여부
5. websvr01 접근 로그 5xx 가 여러 민원 경로에 걸치는지, 대기열에 걸린 요청이 그 요청을 받은 지 약 300초 뒤 접근 로그 502 와 오류 로그(b5d1b809)의 '(70007)The timeout specified has expired', 'AH01102', 'AH00898' 줄로 끝나는지(오류 로그 시각이 접근 로그 %t 보다 약 300초 늦다, combined 형식이라 응답 시간 칸은 없다), 그 전에 대기열이 풀리면 200 으로 끝나는지. 녹화 중 websvr01 의 바쁜 작업자 수(프로세스 표본 apache2 프로세스와 스레드 수, 오류 로그 'server reached MaxRequestWorkers')와 502, AH01102 줄을 보고 검증 보고서에 적는다(프록시 300초 값의 첫 실측)
6. 조회 비정상 비율이 1.0 근처이고 entry_status 0 이 1틱을 넘기지 않는지(중단 모의 검증)
7. cleanup 뒤 다음 요청부터 200 인지, 회복 때 몇백 초짜리 'slow request ... status=200(처리 일부 409)' WARN 과 대기열에서 끝난 신청이 남는지
8. PostgreSQL 로그 감시가 취소된 ALTER 의 'canceling statement due to user request' ERROR 를 보내는지(11-30 뒤 전달 실측 없음), 잠금을 기다리기 시작할 때 autovacuum 이 그 표에서 돌고 있었으면 'canceling autovacuum task' 가 섞일 수 있음(평시 잡음, 정답과 무관)
9. 마이그레이션 유닛의 journal 줄('Started ...', 취소 뒤 'Main process exited, code=exited, status=1/FAILURE' 와 'Failed with result') 가운데 'Failed' 가 /var/log/syslog 감시 패턴(error, failed)에 걸려 cleanup 무렵 dbsvr01 syslog 감시에 오는지(오면 회복 흔적, 근거로 쓰지 않음)

첫 녹화 결과(2026-12-25, F92-R-run-7a221c2e, 검증 `~/dev/testbed-ops/verifications/2026-12-25-0649-F92-R-run-7a221c2e.md`, 정식 승격 때 기록): 1번 운영자 sudo 줄은 `COMMAND=/usr/bin/systemd-run --unit=petition-schema-update --uid=postgres psql -X -d petition -c 'ALTER TABLE petition ADD COLUMN reply_channel varchar(20)'`(작은따옴표, USER=root, TTY 있음)로 와서 §1, 정답지 description, injection_summary, root_cause.mechanism, 실행 매트릭스 행의 큰따옴표 표기를 작은따옴표로 맞췄다. cleanup 의 pg_cancel_backend 줄도 왔다. 2번 psql, xz 가 주입 뒤 10표본 내내 있고 cleanup 뒤 사라져 내보내기는 10분 넘게 돌았고 ALTER 는 지나가지 않았다(전체 길이는 잴 수 없음). 3번 WAS 별 5432 연결 5 → 정확히 40, postgres 프로세스 16 → 88. 4번 문구는 예상대로 'Timeout: Pool empty. Unable to fetch a connection in 3 seconds', 실패 하나에 감시 줄 3줄. 신청 POST 의 500 은 ApiExceptionHandler 를 거치지 않지만 ERROR 줄이 없지는 않았다(ErrorPageFilter 'Could not open JDBC Connection for transaction' 과 CannotCreateTransactionException 줄). wassvr01 앱 로그 감시(d2063720)도 전달돼 정답지 must_support 4 와 distinguishing_evidence 의 '첫 실행에서 확인', '전달이 확인되면' 조건을 뺐다(범인과 인과는 그대로, 장부 §6). 5번 5xx 가 여러 민원 경로에 걸치고, 첫 걸린 요청 80개가 약 300초 뒤 502 와 오류 로그 (70007), AH01102, AH00898 로 끝났다. apache2 스레드 평시 55 → 최대 163, 'server reached MaxRequestWorkers' 줄은 없었다. 6번 조회 비정상 비율 1.0, entry_status 0 틱 없음. 7번 cleanup 뒤 15초 안에 200, 회복 확인 46초, 느린 요청 WARN 81줄(대기열에서 끝난 신청 3건 포함). 8번 PostgreSQL 로그 감시(0fb375aa)가 'canceling statement due to user request' ERROR 를 보냈고 autovacuum 취소 섞임은 없었다. 9번 syslog 감시에 'Failed with result' 가 왔다(회복 흔적, 근거로 쓰지 않음).

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(Honeycomb 2024-08-06, 공식 상태 페이지와 사후 보고)와 요소별 대응표, 기전이 같다(긴 읽기가 표를 쥔 동안 잠금 대기 상한 없는 DDL 이 대기열 맨 앞에 서고 그 표의 모든 질의가 막힘, 긴 쪽이 끝나거나 DDL 이 끝나면 회복) (원칙 1, §2)
- [x] 분류 장부 갱신(§4-1 행, §6 기록), 묶음 D 19(14%), 정답 위치 DB 테이블(민원) 3(2%), 결제 경로 14(10%), 서비스 민원 17(가장 적음), 고른 이유 §3, 단순 규칙 적중률 판정 통과 (원칙 2)
- [x] 근본 원인 위치: 실행기 계약과 QUEUE_BODY, 앱 문장 `PetitionRepository.java:29-92`, 풀 `petition-context.xml:12-14`, dbsvr01 lock_timeout 0 실측 (G1, §4)
- [x] 근본 원인 흔적 119 조회: auth.log 감시 WARN 줄 꼴(운영자 sudo COMMAND 줄이 같은 길로 옴, F90-R, F87-R 과 같음), process_snapshot(dbsvr01 postgres 표본당 약 16, psql, xz 평시 0 근처), host_connections(5432 WAS 별 중앙 5) (원칙 3, §7)
- [x] 핵심 증거가 표본 데이터(트레이스, APM)에 있지 않다: 이 도메인에 트레이스, APM 이 없다. 로그 감시(전수), 연결과 프로세스 표본이다 (원칙 3)
- [x] 계기 흔적: 운영자 sudo 줄(ALTER 문장), psql, xz 프로세스. 인공 지연 없음(대기열 길이는 실제 COPY 와 압축이 정하고 pg_sleep 없음) (원칙 4)
- [x] 정답이 관제 데이터로 낼 수 있는 결론: "dbsvr01 에서 내보내기가 도는 동안 운영자의 민원 표 마이그레이션이 문장들을 멈춰 풀 고갈". 잠금 사슬은 beyond_data (원칙 5)
- [x] 정답지 세 칸: 근본 dbsvr01(마이그레이션), 계기 비움, 부분 점수 WAS 둘과 웹 (원칙 6, §5)
- [x] 감지, 피해 판정, RCA 증거 구분 (원칙 7, §6)
- [x] 주입 도구가 시나리오 id 를 남기지 않음: 유닛 이름, 설명, application_name, 열 이름, 파일 이름은 업무 말이고 시험이 실행 입력에 F92 가 없음을 확인. 실행기 배관(opsjob 의 ssh, sudo)은 rsyslog 첫 규칙이 거르고(설계 §6-2), 운영자 줄만 auth.log 에 남는다 (원칙 8)
- [x] 피해 계산: 풀 한도와 요청 몫, 중단 모의, 시각 제한 (원칙 9, §9)

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

- PostgreSQL 잠금 대기 줄(`log_lock_waits = on`, 'process N still waiting for AccessExclusiveLock on relation ... after 1000 ms' 와 그 뒤 문장들의 'still waiting for AccessShareLock')은 LOG 수준이라 로그 감시 패턴(ERROR, FATAL, WARNING)에 맞지 않아 119 에 가지 않는다. 고객이 흔히 거는 패턴이고 테스트베드 평시 속성이라 바꾸지 않는다(로그 감시 정본 주석). 이벤트가 구조적으로 잠금을 가리키지 못하는 근거다.
- 프로세스 표본에 명령줄 칸이 없어 psql 이 무엇을 하는지(COPY, ALTER)는 보이지 않는다. 대기 중인 백엔드도 상태 S(자는 중)라 평시 유휴 연결과 같아 보인다.
- dbsvr01 PostgreSQL 로그 감시가 11-30 뒤 119 에 줄을 보낸 적이 없다(지휘 세션 운영 메모 3). 전달이 확인되면 취소된 ALTER 의 ERROR 가 회복 흔적으로 남는다.

## 12. 이번에 바꾼 공용 부분 (지휘 세션 검토)

- `vmdb_executor_common.py`: `QUEUE_TABLES`, `QUEUE_COLUMN_TYPES`, `QUEUE_PROBE_SECONDS`, `QUEUE_LOCK_WAIT_SECONDS`, `queue_export_script`, `QUEUE_BODY` 추가. 기존 `TABLES`, `EXPORT_*`, `LONG_XACT_SECONDS`, 각 모드 본체 그대로(읽기만 함).
- `vmdb_lock_executor.py`: 모드 `migration-queue`, `check_migration_queue`, 계약 `F92-R`(모듈 머리 설명은 기존 정답지 줄 번호를 지키려고 고치지 않음). 기존 모드와 파라미터 그대로(시험이 확인).
- 시험: `tests/vm_sandbox.py` 의 가짜 psql 이 내보내기의 스냅숏 COPY, 읽기 잠금 확인, 기다리는 ALTER(취소되면 오류로 끝, 내보내기가 끝나면 열 추가), 취소, 열 확인, DROP COLUMN, 민원 표 접근 계수를 답한다. 운영자 도구에 `systemd-run`(가짜 유닛)을 더했다. **가짜 `systemd-run` 이 띄운 명령은 이제 끊김 신호(HUP)를 무시하고 시작한 쪽의 다른 서술자를 닫는다**: 실제 systemd 가 띄운 유닛처럼 운영자 pty 세션이 닫혀도 살아남고, 러너의 운영자 잠금(flock 의 fd 8)을 물려받아 쥐지 않게 했다. 실제 유닛과 남은 차이 하나(HUP 무시가 exec 뒤에도 이어져 유닛이 사는 내내 HUP 를 무시함, 실제 유닛은 터미널의 HUP 를 받지 않을 뿐 기본 처리 그대로)는 그 자리 주석에 적었다. 가짜 유닛을 멈추는 쪽은 TERM 을 써 이 차이에 기대는 시험은 없다. 이 바꿈은 같은 가짜 유닛을 쓰는 기존 시험 전부에 적용되며 단위 시험 전체가 통과한다(§13 검사 기록). `test_ready_profile_executors.py` SmsVmExecutorTests 에 시험 셋.

## 13. 사람이 정할 것, 검사 기록

- 새 사례군 번호: F66-R 과 같은 원본, 같은 원인의 VM, SMS 판이지만 F66 의 R, P 칸이 차 있어 새 번호를 썼다. `scenario-stats.py` 가 알려준 다음 번호는 F91 이지만 F91 은 이번 실행 반복 8 에서 폐기한 첫 후보(거부 목록 361행의 F91-R)가 쓴 번호라, 같은 id 가 거부 목록과 카탈로그에 다른 뜻으로 함께 남지 않도록 F92 로 두었다.
- 설계 조사 접속 기록(dbsvr01, 운영자 계정 sysop, 둘 다 104 에서 `bash ~/.claude/skills/testbed-scenario-create/scripts/when-outside-recording.sh` 로 감싸 녹화 창 밖 판정을 받고 돌렸다. 마지막 녹화 F33-R 의 캡처는 12-09 11:27:55 KST 에 끝났고 /api/active 는 비어 있었다. ssh 에 -t 를 주지 않아 sudo 줄에 TTY 가 없다):
  1. 15:34:07 KST: `ssh -o UserKnownHostsFile=~/.ssh/known_hosts_civil-petition-sms -o BatchMode=yes -J root@192.168.200.66 sysop@192.168.133.31 'sudo -u postgres psql -X -d petition -f - ; df -h /pgdata; which tmux screen setsid xz; nproc; free -m'`. `-f -` 로 넘긴 스크립트(전문): `BEGIN READ ONLY;` / pg_stat_user_tables 의 표별 행 추정, 크기, 스캔과 쓰기 수 SELECT / pg_settings 의 lock_timeout, statement_timeout, deadlock_timeout, log_lock_waits, max_connections, log_min_duration_statement, log_statement, client_connection_check_interval, idle_in_transaction_session_timeout SELECT / pg_stat_activity 의 계정, application_name, 상태별 수 SELECT / petition 의 열 이름과 꼴 SELECT / `ROLLBACK;`. 읽기 전용 트랜잭션 안에서만 돌았다.
  2. 15:37:31~15:37:46 KST: 같은 ssh 로 `bash -s` 에 §9-3-1 의 스크립트(세 표마다 reltuples SELECT 와 TABLESAMPLE 표본 COPY, /tmp/.c_<표> 임시 파일을 만들고 지움). 이 세션의 psql 은 **명시적인 읽기 전용 트랜잭션 없이** 돌았다(COPY (SELECT ...) 와 SELECT 뿐이라 쓰기는 없었지만 environment.md 의 "읽기 전용 트랜잭션" 규칙에 어긋남). 다음부터 VM 안 DB 조회는 `SET default_transaction_read_only = on` 을 앞에 둔다.
  3. 이 두 접속의 sudo 줄(psql 여섯과 `-f -` 한 줄)은 119 의 dbsvr01 auth.log 감시에 평시 잡음으로 남았다. 보이는 문장에 ALTER 는 없다. 앞서 지휘 세션 보고에 "15:4x, 15:5x" 로 적은 시각은 틀렸고 위가 실제다(평가 review-08d 가 119 auth.log 로 확인).
- 검사 5개(2026-12-09, 커밋 전 작업 트리): `python3 -m unittest discover -s scripts/scenarios/tests -q` 1086 OK(726초), `bash scripts/scenarios/test-scenarios.sh` 통과, `generate-manifests.py --check` 160 PASS, `compile-plan.py --scenario f92-r-petition-sms-migration-lock-queue` 통과, 러너 `uv run pytest tests -q` 838 passed. 첫 전체 실행에서 이 시나리오가 실행기 모듈 설명에 단락을 더해 기존 정답지 코드 위치(F81-R `vmdb_lock_executor.py:34-43` 등)가 밀린 것을 시험이 잡아, 기존 항목을 고치지 않고 그 단락을 빼 줄 번호를 되돌렸다(F90-R, F38-P 선례). 새 모드 설명은 `check_migration_queue` 위 주석과 `QUEUE_BODY` 위 주석에 있다.

## 14. 긴 트랜잭션 검사 변경 (2026-12-10, F90-R, F96-R, F81-R 잠금 대기 수정에 함께 들어감)

- preflight 의 30초 넘게 열린 트랜잭션 검사(`vmdb_executor_common.py` QUEUE_BODY long_xacts)가 클라이언트 백엔드만 센다(`backend_type = 'client backend'`, 반 랩어라운드 제외, 아래 항목). autovacuum 의 열린 트랜잭션이 헛거절을 만들던 것을 없앴다. 이 모드의 다른 동작과 검사 위치(탐침 앞)는 그대로다.
- 반 랩어라운드 autovacuum 은 다시 센다(2026-12-11, 리뷰 fix05 권고 판단): 보통 autovacuum 과 달리 ACCESS EXCLUSIVE 요청에도 물러나지 않아, petition 에서 30초 넘게 돌고 있으면 운영자 ALTER 가 내보내기가 아니라 그 뒤에서 기다리게 된다(다른 장애). 조건은 `backend_type = 'client backend' OR (backend_type = 'autovacuum worker' AND query LIKE '%(to prevent wraparound)%')` 다. pg_stat_activity 의 autovacuum query 는 'autovacuum: VACUUM public.petition (to prevent wraparound)' 꼴이다. 보통 autovacuum 은 여전히 세지 않는다.
