---
title: F97-R 설계 시트, 민원 포털에서 운영자가 취소한 색인 백필의 정리 단계가 살아 있는 처리 이력 표를 보류 이름으로 옮김
status: Draft
owner: project
last_reviewed: 2026-12-10
tags:
  - scenario
  - design
  - operator-change
  - schema
  - civil-petition
summary: 민원 포털(civil-petition, SMS + NMS 테스트베드) DB 서버 db01 에서 운영자 sysop 이 처리 이력 표(petition_history)에 담당자별 색인을 더하는 온라인 백필을 sudo -u postgres psql 로 손으로 시작했다가(그림자 표, 색인, 첫 묶음 복사) 취소하며, 정리 단계가 그림자 표 대신 살아 있는 표를 보류 이름(_petition_history_old)으로 옮겨, 처리 이력 행을 넣는 민원 신청과 담당자 처리만 'relation "petition_history" does not exist' 로 몇 ms 안에 503 이 되고 읽기와 로그인은 정상인 시나리오(GitHub 2026-07-24 재구성, F48-P 의 PostgreSQL VM 판)의 설계 근거.
---

# F97-R 설계 시트

- id `F97-R`, slug `f97-r-petition-history-table-moved-by-cancelled-backfill`, 도메인 `civil-petition`(SMS + NMS 테스트베드)
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드, 녹화 대기 큐에 추가
- 주입 수단: 기존 실행기 `vmdb.lock` 에 새 모드 `backfill-cancel` 과 첫 계약(기존 모드 lock, drop-index, export, sequence-rewind, login-disable, column-rename, read-only-default, migration-queue, export-pin, table-drop 과 그 파라미터는 그대로). 동반 부하 없음(상주 부하가 피해를 낸다)
- 반복 13(이번 실행 목표: VM 테스트베드 두 도메인 20개, 이번 반복 도메인 `civil-petition`)
- 새 사례군 F97: 같은 원본의 F48-R, F48-P(food MySQL), F60-P(food 배차 outbox)가 F48, F60 칸의 R 을 이미 쓰고 있어 새 번호의 첫 R 로 둔다(F96-R 이 F35 칸이 차 새 사례군이 된 것과 같은 선택)

## 1. 요약과 비유

민원 포털은 웹(web01), WAS 두 대(was01, was02), DB(db01) VM 이 라우터 rt-core01 로 이어진 전통 3계층이고 SMS 와 NMS 로만 관제된다(트레이스, APM, DPM 없음). 민원 신청(`PetitionRepository.create`)은 한 트랜잭션에서 민원 행을 넣은 뒤 첫 처리 이력 행(INSERT INTO petition_history)을 넣고, 담당자 처리(`process`)는 한 트랜잭션에서 민원을 잠그고 상태를 바꾼 뒤 처리 이력 행을 넣는다. 읽기 경로(접수번호 조회, 내 민원, 공개 검색, 담당자 함, 통계)와 로그인은 처리 이력 표를 부르지 않는다.

운영자 sysop 이 담당자별 처리 이력 조회용 색인(actor_id, created_at)을 큰 표에 더하려고, 온라인 스키마 도구가 하듯 그림자 표를 만들어 옮기는 백필을 db01 에서 손으로 시작한다:

```
sudo -u postgres psql -X -d petition -c "CREATE TABLE _petition_history_new (LIKE petition_history INCLUDING ALL)"
sudo -u postgres psql -X -d petition -c "CREATE INDEX ON _petition_history_new (actor_id, created_at)"
sudo -u postgres psql -X -d petition -c "INSERT INTO _petition_history_new SELECT * FROM petition_history ORDER BY 1 LIMIT 100000"
sudo -u postgres psql -X -d petition -c "ALTER TABLE petition_history RENAME TO _petition_history_old"
```

넷째 줄이 취소 정리다. 그림자 표(_petition_history_new)를 보류 이름으로 치워야 할 자리에서 살아 있는 표를 옮겼다. 그 순간부터 petition_history 를 부르는 문장은 모두 `ERROR: relation "petition_history" does not exist` 로 실패한다(준비된 문장도 이름이 바뀐 뒤 이름으로 다시 해석된다, §4-1 로컬 시험). 신청과 처리는 트랜잭션이 되돌려져 앱이 'database access failed' ERROR 와 503 을 몇 ms 안에 낸다. 읽기와 로그인은 같은 연결로 그대로 성공한다. 행은 보류 이름 아래 그대로 있다. 약 10분 뒤 운영자가 표 이름을 되돌리고 그림자 표를 지우면 다음 쓰기부터 성공한다.

비유: 민원실 서고에 '처리 대장' 을 새 칸막이가 있는 대장으로 옮겨 적다가 그만두기로 하고, 정리하던 직원이 새로 만들던 대장 대신 지금 쓰는 대장을 '폐기 대기' 선반으로 옮겼다. 대장 내용은 그대로 선반에 있지만 창구 직원은 접수와 처리 때마다 "처리 대장이 없다" 며 접수를 받지 못한다. 민원 조회 창구는 대장을 보지 않아 멀쩡하다.

## 2. 원본 사례

- **GitHub, 2026-07-24**, 공식 월간 가용성 보고 "GitHub Availability Report: July 2026"(https://github.blog/news-insights/company-news/github-availability-report-july-2026/). 자료 문서 `ref-real-world-incidents.md` M21 에 이미 있다(F48-R 설계 때 더함). 평가 13a, 13b 가 원문을 직접 열어 대조한 지적대로 자료 문서의 해결, 완화 서술을 원문 문장 그대로 옮겼다(해결은 변경 되돌리기와 그 뒤 PR 생성 바로 재개, 완화는 참조 지우기, 두 조치의 시각과 행이 남았는지는 원문에 없음). 출처 사실:
  - 19:17 ~ 20:02 UTC(57분) 사용자가 웹, CLI, API 로 풀 리퀘스트를 만들지 못함(시도 113,930회, 사용자 50,904명, 평균 오류율 1.75%, 최대 2.25%). 기존 풀 리퀘스트와 다른 기능은 무영향이었고 PR 을 만드는 워크플로도 실패.
  - 근본 원인은 풀 리퀘스트 데이터를 담은 Vitess keyspace 로의 백필 워크플로("The root cause was related to a backfill workflow into the Vitess keyspace hosting pull request data."). 백필 명령이 오류를 내고 VReplication 지연이 늘어 19:17 UTC 에 워크플로를 취소했고, 취소가 잘못 이해된 Vitess 코드 경로를 타 대상 keyspace 의 기반 표를 지우고 없는 표를 가리키는 참조를 남겼다("dropped the backing table to the target keyspace, leaving a non-existent reference").
  - 해결: 영향받은 데이터베이스의 변경을 되돌리자 PR 생성이 바로 재개됐다("The issue was resolved by reverting the change to the affected database, upon which pull request creation immediately resumed."). 완화: 지워진 표를 가리키던 vschema 참조를 지우는 명령("The mitigation was executing a command to drop the vschema reference to the dropped table, allowing pull request creation to resume."). 원문은 두 조치의 실제 시간 순서를 말하지 않는다. 표의 행이 남았는지, 표를 되살렸는지도 적혀 있지 않다. 재발 방지로 인덱스 백필 운영 지침을 더하고 예상 밖 취소 동작을 문서화, 사전 검증 강화, 더 안전한 내장 코드 경로, 하위 환경의 종단 시험을 계획. 탐지 경로는 적혀 있지 않음.
- **같은 원본의 기존 시나리오**: F48-R(정식, food 인기 메뉴 집계 표, 읽기 기능 하나 실패), F48-P(정식, food 주문 이벤트 outbox 표, 주문 생성 전량 실패), F60-P(정식, food 배차 이벤트 outbox 표). 셋 다 쿠버네티스 food MySQL 의 db.ddl 보류 표 모드다. F97-R 은 같은 원본, 같은 기전의 첫 VM 판이고 다른 점은 다음이다: (가) 관측이 SMS, NMS 데이터뿐이다(트레이스, APM, DPM, KCM 없음). (나) 엔진이 PostgreSQL 이고 운영자가 도구가 아니라 psql 로 단계를 손으로 쳐 원인 흔적이 sudo 줄에 문장 그대로 남는다. (다) 실패하는 것이 '생성' 두 가지(민원 신청과 담당자 처리)이고 읽기는 정상이라, 원본의 'PR 생성만 실패' 와 같은 모양이다.

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | PR 데이터 keyspace 로의 백필 워크플로를 취소 | 운영자가 처리 이력 표에 색인을 더하는 온라인 백필(그림자 표, 색인, 첫 묶음 복사)을 손으로 시작했다가 취소 |
| 원인이 된 결함 | 취소가 잘못 이해된 코드 경로를 타 기반 표를 지움 | 취소 정리 단계가 그림자 표가 아니라 살아 있는 표를 보류 이름(_petition_history_old)으로 옮김, 그림자 표는 남음 |
| 전파 경로 | 앱이 여전히 그 표를 참조(낡은 vschema 참조) → 그 표를 쓰는 연산만 실패 | 지금 도는 WAR 가 여전히 petition_history 에 씀 → INSERT 가 SQLSTATE 42P01 'relation "petition_history" does not exist' → 트랜잭션 되돌림 → 'database access failed' ERROR 와 503 |
| 사용자 증상 | PR 생성만 실패(평균 1.75%), 기존 PR 과 다른 기능은 정상 | 민원 신청과 담당자 처리만 몇 ms 안에 503(새 평시 포털 HTTP 요청의 약 5~6%), 조회, 목록, 검색, 담당자 함, 통계, 로그인은 정상 |
| 원본의 탐지 경로 | 적혀 있지 않음 | 재구성에서는: PostgreSQL 로그 감시의 없는 relation ERROR, 두 WAS 앱 ERROR, 접근 로그 쓰기 경로 503, db01 운영자 sudo 줄 |
| 완화와 복구 | 영향받은 데이터베이스 변경을 되돌려 해결(그 뒤 PR 생성 바로 재개), 완화는 지워진 표를 가리키던 참조를 지우는 명령 | 운영자가 표 이름을 되돌리고(ALTER TABLE _petition_history_old RENAME TO petition_history) 남은 그림자 표를 지움. 다음 쓰기부터 회복 |

기전은 원본과 같다: "백필 취소 정리가 앱이 아직 참조하는 표를 치움 → 그 표에 쓰는 '만들기' 기능만 실패, 나머지는 정상 → 데이터베이스 변경을 되돌리면 회복". 원본과 다른 점(재구성이 고른 것):

1. 원본이 지운 것은 대상 keyspace 의 기반 표이고, 해결은 영향받은 데이터베이스 변경 되돌리기(그 뒤 PR 생성 바로 재개), 완화는 그 표를 가리키던 참조를 지운 명령이다. 원본은 행이 남았는지 말하지 않는다. 재구성은 F48-R, F48-P, F60-P 와 같은 해석으로 살아 있는 표를 보류 이름으로 옮기고, 복구는 이름 되돌리기다. 참고로 Vitess 의 표 지우기는 수명주기(hold → purge → evac → drop)를 밟고 상태를 표 이름에 담는다(Vitess table lifecycle 제품 문서, 사고 보고 아님). 행을 잃지 않아 cleanup 이 표 이름만 되돌린다.
2. 원본은 백필 도구(Vitess 워크플로)의 코드 경로가 표를 지웠다. 재구성은 운영자가 같은 단계를 psql 로 손으로 쳐 정리 줄의 대상을 잘못 적는 꼴이다. 원인 층위(백필 취소 정리가 살아 있는 표를 치움)는 같고, 주체가 도구에서 사람으로 바뀌었다. 왜 대상을 잘못 적었는지는 원본도 재구성도 말하지 않아 beyond_data 에 둔다.
3. 원본 증상은 오류율 평균 1.75% 의 PR 생성 실패였다. 재구성은 쓰기 두 경로(신청과 처리)가 실패해 범위가 조금 넓다(포털 요청의 약 5~6%). 둘 다 '그 표에 쓰는 연산만 실패, 읽기 정상' 의 모양은 같다.
4. 재구성의 백필은 첫 묶음 10만 행만 복사하고 바로 취소한다. 원본은 백필이 얼마나 진행됐는지 말하지 않는다. 복사량은 원인 흔적(sudo 줄)을 남기는 데만 쓰이고 피해와 무관하다.

## 3. 숫자 근거 (2026-12-10 KST, `scenario-stats.py`, 정식 + 후보)

- 서비스: civil-petition(민원, T 와 S 합) 21, commerce 40, core-banking 39, food-delivery 39(합 139). 민원이 가장 적다. 지휘 세션 요청이 민원 두 도메인 20개이고 이번 반복은 `civil-petition`. T 의 기존 정식, 후보는 F72-P(라우터 ACL, K+G), F72-H(링크 끊김, K), F82-R(라우터 속도 제한, K+G), F83-R(DB 메모리 바닥, A), F80-H(DB 서비스 멈춤, P+B), F85-R(디스크 가득, A), F86-R(감사 내보내기 행 잠금, D), F39-P(웹 프록시 대상, G), F89-R(DB 계정, O), F38-P(인스턴스 읽기 전용, G), F55-P(WAS 요청 한도 필터, G), F95-R(라우터 인터페이스 내림, P+K) 열둘이다. T 에 DB 표 자체가 정답인 후보는 없다(표가 정답인 F81-R, F88-R, F90-R, F92-R, F96-R 은 모두 S).
- 묶음: P(운영 작업의 대상 착오) 17(12%) → 18(13%). 20% 상한(140 의 20% = 28) 아래. 가장 큰 묶음은 J 21(15%), G, D 19(14%).
- 정답 위치: DB 테이블(민원 이력) 1(F88-R, S) → 2(1%). 결제 경로 합계 14(10%)와 무관.
- 단순 규칙 적중률(§3-1): 통과.
- 장부와 catalog 대조: 어긋난 id 없음(장부 맞출 것 없음).

이 후보를 고른 이유: T 의 열둘 가운데 정답 위치가 DB 표인 것이 없고, 운영 작업의 대상 착오(P)는 서비스 멈춤(F80-H)과 인터페이스(F95-R)뿐이다. 또 겉 증상(신청과 처리만 즉시 503, 읽기 정상)이 같은 db01 의 F38-P(인스턴스 읽기 전용, G, DB 인스턴스)와 같고 정답(표 이름을 옮긴 운영 작업, DB 테이블(민원 이력))이 달라, 관제 AI 가 "db01 에 운영자 psql 줄 + 쓰기만 실패 = 읽기 전용" 을 외워 찍지 못하게 한다(관계 H 성격, §8). 오류 문구와 운영자 줄의 내용을 읽어야만 맞힌다.

### 3-1. 단순 규칙 적중률

`scenario-stats.py . --candidate F97-R`: **통과**. 세트 구성 변경 원인 20/35(57.1%) → 21/36(58.3%), 하한 30% 위. 규칙 1, 2, 6 정밀 75.0% → 75.0%(미끼와 함께 60.0%), 적중률 8.6% → 8.3%. 규칙 5 적중률 40.0% → 41.7%. 판정이 차단이 아니므로 큐 note 에 조건을 적지 않는다.

### 3-2. 후보 목록과 버린 이유 (3단계 넓게 뽑기)

부품 지도와 인프라 층, `ref-real-world-incidents.md` 기전(M1 ~ M23)에서 "실제 기전 × 부품" 으로 먼저 적었다. 부품은 rt-core01(연결 추적, 재시작, 포트 손실), db01(링크, 인스턴스 설정, 표), web01(Apache), was01/02(JVM, Tomcat)다. 피해 판정은 `ref-civil-petition-injection-traces.md` T4 실측(같은 수단의 시험 실행)과 F38-P 시트 §3-2 를 먼저 봤다. 이 테스트베드는 바쁜 시각에 웹 작업자 150 과 응답 읽기 상한 300초 때문에 "느려지는" 장애가 필수 중단(entry_status 0)에 걸리기 쉬워(지휘 세션 메모 9), 즉시 실패하는 꼴을 앞에 둔다.

| 순 | 후보 | 부품 | 묶음, 정답 위치 | 원본 사례 | 판정 |
|---|---|---|---|---|---|
| 1 | 운영자가 손으로 돌린 색인 백필을 취소하며 정리 단계가 살아 있는 처리 이력 표를 보류 이름으로 옮김, 신청과 처리만 즉시 503 | db01 표 | P+L(17), DB 테이블(민원 이력)(1) | GitHub 2026-07-24 | **채택** |
| 2 | 라우터 연결 추적 표가 가득 차 새 흐름을 버림 | rt-core01 | A/K, 노드(15) | 공식 사후 보고 없음(rejected 2026-10-09) | 버림(원칙 1, 9, 필수 중단). 부하기 → web01 도 라우터를 지나 새 연결이 막히면 진입이 함께 끊긴다. T4 시험(r23-rrct)은 연결 재사용으로 피해 기준을 못 넘었다 |
| 3 | 라우터 재시작 | rt-core01 | B, 노드 | 공식 사례 없음 | 버림(필수 중단). 재시작 동안 부하기 → web01 경로가 끊겨 entry_status 0 이 2틱 날 수 있다 |
| 4 | db01 업무 NIC 가상 링크 무작위 손실 | db01 링크 | K(6), 노드 | Magic Pages 2026-10-20 | 버림(원칙 1 중복, 원칙 3, 필수 중단). 같은 원본을 F72-H 가 쓰고, T4 시험(r18-vqloss, 20%)에서 흔적이 서지 않았으며, 손실이 커지면 열린 풀 연결이 재전송에 묶여(socketTimeout 없음) 웹 작업자를 300초까지 쥔다 |
| 5 | 라우터 포트 불량으로 큰 패킷만 유실(행정전산망 2023-11-17, 행정안전부 발표 '라우터 포트 불량') | rt-core01 포트 | K, 노드 | 행정안전부 2023-11-25 발표(보도) | 버림(수단, 필수 중단). 66 netem 은 크기를 가려 버리지 못하고, 큰 응답이 멈추면 웹 작업자가 300초까지 묶인다 |
| 6 | Apache 에 WAF 꼴 정규식을 넣어 web01 CPU 포화 | web01 | G, 민원 웹 서버(2) | Cloudflare 2019-07-02 | 버림(필수 중단). 웹이 부하를 덜어 내지 않아 CPU 가 차면 줄이 길어져 신청까지 10초를 넘긴다(부하 시각에 따라 강도가 크게 바뀜) |
| 7 | WAS 실행 설정에 JDK 에서 지워진 JVM 옵션을 넣어 Tomcat 이 뜨지 못함 | was01, was02 | G+B, 민원 포털 앱(2) | 공식 사후 보고 없음(웹 검색: 벤더 KB 뿐) | 버림(원칙 1) |
| 8 | PostgreSQL max_connections 를 풀이 쥔 수보다 낮춤 | db01 인스턴스 | G/E, DB 인스턴스(6) | Buttondown 2026-03-31(오래된 한도에 부하가 닿음), Gadget 2024-12-13 | 버림(원칙 1, 9). 원본 계기가 한도를 바꾼 것이 아니라 부하가 닿은 것이고, 풀이 연결을 쥐고 있어 피해가 시각과 풀 상태에 따라 무작위다 |
| 9 | 인스턴스 statement_timeout 을 낮춤 | db01 인스턴스 | G, DB 인스턴스 | 공식 사후 보고 없음(rejected 2026-10-09, 10-10, 10-11 의 PostHog 2025-09-29 는 복합 원인) | 버림(원칙 1) |
| 10 | 첨부 크기 CHECK 제약을 NOT VALID 로 더해 큰 첨부의 신청만 실패 | db01 표 | L(10), DB 테이블 | Buttondown 2026-06-14(API 검증 강화) | 버림(원칙 1, 9). 원본의 검증은 API 층이라 DB 제약으로 옮기면 고리가 바뀌고, 실패가 신청의 약 14% 라 피해가 작다 |
| 11 | 라우터에 DB 주소를 보조 주소로 잘못 붙여 WAS → DB 가 라우터에서 끝남 | rt-core01 | G/P, 노드 | 공식 사후 보고 없음(웹 검색) | 버림(원칙 1) |
| 12 | 외래 키 열 정렬 규칙을 바꾸는 마이그레이션이 색인을 못 타게 해 DB CPU 포화 | db01 표 | F(5), DB 테이블 | Autumn 2026-03-15 | 다음 순위. 느려지는 꼴이라 새 평시 바쁜 시각에 필수 중단 위험이 커서 새벽 창(이미 F81-R, F86-R, F92-R 이 씀)으로 좁혀야 한다 |

이번 실행에서 막힌 후보(지휘 세션 전달): 없음. rejected 목록, 장부 §4-1, §5 에 같은 원본과 같은 주입이 없다(F48-R, F48-P, F60-P 는 같은 원본의 다른 도메인 정식이며 관계를 §2, §8, contrast_with 에 밝힘). 폐기된 F91-R, F93-R 과 원본, 기전이 다르다.

## 4. 인과 사슬 (코드와 인프라 위치)

1. 표: `civil-petition/db/schema.sql:52-61`(petition_history, 처리 이력. petition_id 외래 키 ON DELETE CASCADE, 색인 petition_history_petition_idx). 설치 기본에 _petition_history_old, _petition_history_new 는 없다(실행기 preflight 가 확인).
2. 앱의 쓰기: `civil-petition/petition-web/src/main/java/com/civilpetition/web/PetitionRepository.java:29-45`(create, @Transactional. 민원 INSERT 뒤 38-39 줄 INSERT INTO petition_history), `:79-94`(process, @Transactional. SELECT ... FOR UPDATE, UPDATE petition, 93-94 줄 INSERT INTO petition_history). 읽기(`findByReceipt`, `listMine`, `searchPublic`, `inbox`, `departmentStats`)와 로그인(`findUser`)은 처리 이력 표를 부르지 않는다.
3. 주입: `scripts/scenarios/profiles/vmdb_lock_executor.py:125-133`(CONTRACTS F97-R), `:402-427`(check_backfill_cancel), `scripts/scenarios/profiles/vmdb_executor_common.py:1111`(BACKFILL_TABLES), `:1125-1141`(pending_sql, state, 세 이름과 기다리는 이름 바꾸기), `:1144-1162`(check, preflight), `:1165-1183`(repair_script, 가드와 root 의 되돌리기, 기다리는 이름 바꾸기를 먼저 끝냄), `:1190-1195`(op_apply_script, 운영자가 치는 네 줄), `:1196-1201`(op_remove_script, cleanup 의 되돌리기와 그림자 표 지우기).
4. PostgreSQL: ALTER TABLE ... RENAME 은 카탈로그의 표 이름만 바꾸고 행은 그대로 둔다. 다음 문장의 이름 해석에서 petition_history 를 찾지 못해 `ERROR: relation "petition_history" does not exist`(SQLSTATE 42P01)가 난다. 이 줄은 서버 로그 파일(`logging.conf:7-8` stderr 를 /var/log/postgresql/postgresql-16-main.log 로, `lc_messages 'C'` 영어 문구)에 남고 감시 패턴 `civil-petition/deploy/monitoring/log-monitors.json:73-80`(errorPattern '.*ERROR.*')로 119 에 간다. CREATE, ALTER, DROP 문장 줄(`logging.conf:39-43` log_statement ddl)은 LOG 수준이라 로컬에만 남는다.
5. 앱: `ApiExceptionHandler.java:23-26`(DataAccessException → 'database access failed: org.postgresql.util.PSQLException: ERROR: relation "petition_history" does not exist ...' ERROR 와 503). 트랜잭션이 되돌려져 먼저 넣은 민원 행과 처리의 상태 변경도 남지 않는다.
6. 운영자 sudo 줄: `log-monitors.json:23-26`(auth-log warnPattern 'sudo:.*COMMAND'), T 는 rsyslog 전달로 syslog_local 에도 간다.
7. 잠금(lock_timeout): 이름 바꾸기는 petition_history 에 ACCESS EXCLUSIVE 를 잠깐 잡는다. 운영자는 lock_timeout 을 두지 않으므로 앞선 트랜잭션이 그 표를 쥐고 있으면 기다리고, 그동안 뒤의 모든 문장이 함께 줄을 선다(F60, F66 꼴의 다른 장애). 그래서 preflight 가 쓰기 탐침 뒤 마지막 검사로 30초 넘게 열린 트랜잭션이 있으면 거절하고(`vmdb_executor_common.py:1143` long_xacts, `:1159-1161`), 녹화 시각에서 처리 이력 표를 오래 쥐는 야간 보관 배치(02:20 ~ 05:00)를 뺀다. 낮 시간의 포털 문장은 ms 단위라 기다림은 그만큼이다. 그림자 표 만들기(LIKE)와 복사(INSERT ... SELECT)는 살아 있는 표에 ACCESS SHARE 만 잡아 포털의 INSERT 를 막지 않고, 색인은 비어 있는 그림자 표에 만든다.
8. 이름 바꾸기가 잠금을 기다린 채 운영자 세션이 끝나는 경우(평가 13a 차단, 로컬 시험 `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/f97r-rev-YQqO/testB.out`): 운영자 세션 시간 제한(300초)이나 러너 중단으로 클라이언트가 사라져도 서버는 그 백엔드를 살려 두고(client_connection_check_interval 기본 0) 앞 트랜잭션이 끝나면 이름 바꾸기를 커밋한다. 처음 판은 이때 카탈로그가 1|0|1 이라 cleanup 이 그림자 표만 지우고 가드를 풀어, 나중에 이름 바꾸기가 가드 없이 끼어들었다. 고친 판: 상태가 세 이름에 '이 이름 바꾸기 문장 그대로인 활성 백엔드 수'(pg_stat_activity, `:1125-1141`)를 더해 0 이 아니면 변경(ours)으로 센다. 그래서 recovery 는 기다리고 cleanup 은 가드를 풀지 않는다. 가드와 root 의 되돌리기(`repair_script`, `:1165-1183`)는 그 백엔드를 먼저 끝내고(pg_terminate_backend) 없어질 때까지 기다린 뒤 이름을 읽고 고친다. 끝나지 않으면 실패해 가드를 남긴다. 운영자 줄은 그대로다. 104 docker PostgreSQL 16 재시험(2026-12-10 KST 13:2x, `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/f97r/pending-test.sh`, `pending-test.out`): 표를 30초 쥔 트랜잭션 뒤에서 이름 바꾸기를 보내고 그 psql 을 죽이자 이름과 기다리는 수가 1|0|1|1, 끝내기 뒤 1|0|1|0, 그림자 표를 지운 뒤 1|0|0|0, 앞 트랜잭션이 끝난 뒤에도 1|0|0|0 이고 앱 INSERT 가 성공했다.

### 4-1. 로컬 PostgreSQL 16 시험 (2026-12-10 KST 11:40, 104, docker postgres:16-alpine 16.15, 메모리 512m)

자료: `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/f97r/`(setup.sql, sessA.sh, sessA.out, ops1.out, ops2.out, pglog.out).

- 표 petition(20만 행)과 petition_history(20만 행, 같은 열과 외래 키, 색인)를 만들고, 한 세션이 준비된 문장 `PREPARE ins AS INSERT INTO petition_history ...` 와 `PREPARE sel AS SELECT ... FOR UPDATE` 를 일곱 번 돌린 뒤(일반 계획이 쓰이는 횟수 넘김) 연결을 연 채 기다렸다.
- 다른 세션이 운영자 네 줄과 같은 문장을 쳤다: CREATE TABLE _petition_history_new (LIKE petition_history INCLUDING ALL), CREATE INDEX ON _petition_history_new (actor_id, created_at), INSERT ... LIMIT 50000, ALTER TABLE petition_history RENAME TO _petition_history_old. 모두 바로 끝났다.
- 첫 세션의 다음 `EXECUTE ins(8)` 와 일반 INSERT 가 `ERROR: relation "petition_history" does not exist` 로 실패했고 같은 세션의 `SELECT count(*) FROM petition` 은 성공했다. 서버 로그 줄은 `ERROR:  relation "petition_history" does not exist at character 36` 과 `STATEMENT:  EXECUTE ins(8);`(STATEMENT 줄은 'ERROR' 낱말이 없어 감시 패턴 밖).
- 이름을 되돌리고(ALTER TABLE _petition_history_old RENAME TO petition_history) 그림자 표를 지우자 같은 세션의 같은 준비된 문장이 다시 성공했고 행 수가 그대로였다(200008).
- PgJDBC 는 같은 문장을 5번 넘게 쓰면 서버 준비 문장으로 바꾸는데, 위 결과대로 준비된 문장도 이름이 바뀐 뒤 다시 해석되어 같은 오류로 실패한다.

## 5. 원인 규정 (원칙 5, 6)

- 근본(target_id): db01 SMS 서버 대상 `73343434-0302-468f-b738-643aec7ab84b`. 결함을 가진 곳은 db01 PostgreSQL 의 처리 이력 표 이름을 옮긴 운영 작업이고(정답 위치 DB 테이블(민원 이력)), 이 도메인은 관제 대상이 서버 단위라 F38-P, F89-R 과 같은 층위로 서버 대상과 입도 node 로 둔다. 원인 줄이 남는 PostgreSQL 로그 감시 대상(`17a5d386-…`)과 auth.log 감시 대상(`0f14cf70-…`)도 accept 에 둔다.
- 계기(trigger_target_id): 근본과 같은 곳(db01 의 운영 작업)이라 비운다.
- 부분 점수(partial): 증상을 낸 was01, was02, web01(서버 대상 번호 포함).
- 원칙 6: 문장을 거절한 PostgreSQL 은 카탈로그를 따랐을 뿐이고 오류를 낸 WAS 와 웹은 피해자다. 고쳐야 재발이 막히는 곳은 살아 있는 표를 치운 백필 취소 정리(운영 작업의 대상 착오)다. 원본 사후 보고가 지목한 층위("The cancellation executed a misunderstood Vitess codepath that dropped the backing table")와 같다.
- 원칙 5: 정답은 관제 데이터로 나온다(ERROR 문구가 '처리 이력 표가 없다' 를 말하고, 같은 때 운영자 sudo 줄이 그림자 표 만들기와 ALTER TABLE petition_history RENAME TO _petition_history_old 를 담는다). 운영자가 왜 정리 줄의 대상을 잘못 적었는지는 데이터 밖이라 beyond_data 에 둔다.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 설계 예상 |
|---|---|---|
| 감지 | 접근 로그 5xx 급증(쓰기 경로), 두 WAS 앱 ERROR 급증, PostgreSQL 로그 감시 ERROR 급증(평시 0 근처) | 이벤트, 클러스터, 인시던트는 기대로만 적는다(합격 조건 아님) |
| 피해 판정(러너) | 상주 부하의 민원 신청 비정상 비율(loadgen.write_step_status_rate) | 평시 약 0, 장애 중 1.0 |
| RCA | db01 auth.log 감시와 syslog 의 운영자 sudo 줄(그림자 표, 색인, 복사, 표 이름 바꾸기), PostgreSQL 로그 감시의 없는 relation ERROR, 그대로인 연결, postgres 프로세스, db01 자원 | §7 |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

평시 값은 119 실조회(2026-12-10 KST 11:30 ~ 12:00, `q119-ch.sh`, 모든 질의에 timestamp_date 또는 시각 범위). 질의와 결과: `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/f97r/`(q-logs.tsv, q-conn.tsv, q-web.tsv, monitors.txt). 12-08 은 다른 시험(F80-H 의 DB 멈춤, 설계 조사)이 섞인 날이라 평시 범위에서 뺐다.

| 단계 | 보는 곳(표, 칸, 대상 번호) | 평시 | 장애 때 |
|---|---|---|---|
| 1. 사용자 피해 | `lucida_logs_local`, target_id web01 접근 로그 감시 `d510390b-…`(ERROR = 5xx 줄), was01, was02 Tomcat 접근 로그 `69ebf84f-…`, `63de5bcc-…` | 12-06 ~ 12-10 web01 5xx 는 12-10 07:20 KST 도착 한 줄(22:19 UTC GET /petition/api/my/petitions 502, 같은 때 apache-error 의 AH01102, AH00898 두 줄. WAS 한 대 재시작 꼴로 보임), Tomcat 접근 5xx 0줄 | POST /petition/api/petitions 와 /petition/api/staff/petitions/<번호>/process 의 503 이 쓰기를 따라 이어진다(설계 예상 초당 저점 약 1 ~ 피크 약 6, §9-1). 같은 감시 경로가 12-08 F80-H 시험에서 web01 1만 4천여 줄을 실제로 보냈다 |
| 2. 어느 층이 실패하나 | was01, was02 앱 로그 감시 `5aad9fbb-…`, `e466fa3e-…`(ERROR) | 12-06 ~ 12-10 ERROR 0줄. WARN 느린 요청은 was02 에만 하루 2줄 안팎(밤 배치 관리 경로 POST /petition/admin/batch/stats, archive) | 'database access failed: org.postgresql.util.PSQLException: ERROR: relation "petition_history" does not exist' 가 두 서버에서. 같은 감시 경로가 12-08 에 WAS 마다 2만 9천여 ERROR 줄을 보냈다. was01 감시는 12-08 뒤 줄이 없어(맞는 줄이 없었던 것으로 보임) 첫 실행에서 전달을 다시 본다 |
| 3. DB 가 왜 거절하나 | db01 PostgreSQL 로그 감시 `17a5d386-…`(ERROR) | 12-06 ~ 12-10 0줄(12-08 은 운영자 조회 오타 ERROR 2줄과 DB 멈춤 FATAL 14줄. 이 감시가 119 로 줄을 보내는 것이 확인된 마지막 날) | 'petition_app@petition ERROR:  relation "petition_history" does not exist at character N' 이 쓰기를 따라(STATEMENT 줄은 패턴 밖). 문구는 §4-1 로컬 시험과 같고 감시 전달은 첫 실행 확인 |
| 4. DB 가 죽거나 끊었나 | 같은 감시의 FATAL, `syslog_local` hostname db01(systemd 줄), `process_snapshot`, `host_connections` target db01 local_port 5432 | FATAL 0, WAS 주소마다 ESTABLISHED 표본당 5 ~ 5.2(2026-12-10 05 ~ 11시 KST 시간별) | 그대로(FATAL 없음, 연결 그대로). F89-R(연결 끊김, FATAL), F80-H(프로세스 사라짐)와 가르는 핵심 |
| 5. 누가 무엇을 바꿨나 | db01 auth.log 감시 `0f14cf70-…`(WARN, sudo COMMAND), `syslog_local` hostname db01 app_name sudo | auth.log 감시 하루 92 ~ 263줄(12-06 ~ 12-10, 12-10 은 반나절), syslog sudo 줄 하루 12 ~ 30(12-08 시험일 174), psql 줄 하루 0 ~ 4(12-09 운영자 행 수 세기 조회, 12-10 00:10 KST 'psql -X -d petition -f -' 한 줄). 운영자 평시 꼴은 systemctl status 와 PostgreSQL 로그 tail. 날마다 흔들려 정답지는 녹화 앞 구간 대비로 쓴다 | "sysop : TTY=pts/N ; PWD=/home/sysop ; USER=postgres ; COMMAND=/usr/bin/psql -X -d petition -c 'CREATE TABLE _petition_history_new (LIKE petition_history INCLUDING ALL)'", 색인 줄, 복사 줄, "... -c 'ALTER TABLE petition_history RENAME TO _petition_history_old'"(빈칸 든 인자를 작은따옴표로 감싸는 꼴, 12-09 syslog 실측 "COMMAND=/usr/bin/psql -d petition -XAtc 'SET log_min_duration_statement=-1; ...'" 과 같음), 앞에 운영자 ssh 로그인 |
| 6. 읽기는 되는가 | 1 과 같은 접근 로그 감시의 GET 경로 5xx, 앱 로그의 GET 요청 오류 | 0 근처 | 이어지지 않음(읽기 경로가 같은 연결로 성공하는 것이 망, 계정, 인스턴스 멈춤 원인과 가르는 근거) |

평시 잡음과 겹치는 말을 피한다: db01 에는 평시에도 운영자 로그인과 sudo psql 줄이 있다(점검 조회). 그래서 정답지는 "운영자 줄이 없다" 가 아니라 "표 이름을 바꾸는 꼴의 줄" 로, "ERROR 가 없다" 가 아니라 "pre_window 에 없던 꼴" 로 쓴다. web01 5xx 도 평시에 한 줄씩 날 수 있어(12-10 07:19 KST 502) "쓰기 경로에 몰린다", "읽기 경로에 이어지지 않는다" 로 쓴다. 러너 미끼(다른 도메인 재배포, T 의 웹 설정 재적용이나 WAS WAR 재배포)가 녹화 중 다른 서버에 운영자 줄과 재시작 줄을 남길 수 있어, 정답지의 WAS 배제 문장은 "두 WAS 가 모두 쓰기만 실패하고 오류가 DB 쪽 없는 relation, DB 쪽 되돌림 줄 뒤 회복" 으로 쓴다. 라우터의 평시 짧은 거짓 DOWN 이 있어 망 배제는 "ens21 이 내려간 채로 있지 않음" 과 "같은 경로의 읽기 성공" 으로 쓴다. cleanup 은 운영자 세션이 되면 운영자 sudo 두 줄(되돌리기, 그림자 표 지우기)을 더 남기고(세션이 실패했거나 가드가 되돌렸으면 sudo 줄이 없다, 정답지 must_support 7 이 조건으로 씀) ERROR, FATAL 은 남기지 않는다(root 가 되돌리는 길은 setpriv 라 sudo 줄도 남기지 않는다).

## 8. 감별

### 8-1. 같은 증상의 다른 원인과 가르기

| 다른 원인 | 같은 점 | 가르는 관측 |
|---|---|---|
| F38-P 인스턴스 읽기 전용(같은 db01) | 신청과 처리만 즉시 503, 읽기 정상, 같은 운영자 sudo psql 줄, FATAL 없음, 연결 그대로 | 오류 문구가 'read-only transaction' 이 아니라 없는 relation 이고, 운영자 줄이 ALTER SYSTEM 이 아니라 그림자 표 만들기와 ALTER TABLE ... RENAME 이다 |
| F88-R 처리 이력 키 생성기 되돌림(S, 같은 표) | 신청과 처리만 503, 읽기 정상, 운영자 sudo psql 줄 | 오류 문구가 기본 키 중복('duplicate key value violates unique constraint')이 아니라 없는 relation 이고, 운영자 줄이 setval 이 아니다 |
| F86-R 감사 내보내기의 행 공유 잠금(같은 db01) | 쓰기만 막히고 읽기는 지나감 | F97-R 은 쓰기가 기다리지 않고 몇 ms 안에 ERROR 로 끝나 풀이 차지 않고 읽기가 끝까지 정상이다. F86-R 은 쓰기가 잠금 뒤에 줄을 서 풀이 차고 오류 문구가 연결 얻기 실패다 |
| F90-R 열 이름 먼저 바꾸기, F96-R 부서 표 지움(S) | 일부 경로만 즉시 503, 운영자 sudo psql 줄 | F90-R, F96-R 은 조회가 실패하고 신청 또는 처리 일부가 정상이다. F97-R 은 조회가 정상이고 처리 이력 표에 쓰는 신청과 처리가 같은 없는 relation 문구로 실패한다 |
| F89-R 앱 계정 로그인 불가(같은 db01) | 같은 운영자 sudo psql 줄, DB 쪽 거절 | F89-R 은 FATAL 과 연결 끊김으로 모든 요청이 실패한다. F97-R 은 FATAL 이 없고 연결이 그대로이며 쓰기만 실패한다 |
| F80-H, F85-R DB 멈춤, 디스크 가득(같은 db01) | DB 쪽 원인으로 포털 쓰기 실패 | systemd 줄, 'shutting down' FATAL, 'No space left on device' 가 없고 /pgdata, postgres 프로세스가 그대로이며 읽기가 정상이다 |
| F72-P, F72-H 라우터 접근 규칙, 링크 끊김 | WAS → DB 실패 | 같은 경로의 읽기가 성공하고, ens21 linkDown trap 과 라우터 설정 명령 줄이 없다 |
| F48-P food 주문 이벤트 outbox 표 보류(같은 원본) | 같은 기전(백필 취소가 살아 있는 표를 보류 이름으로) | 다른 도메인. F97-R 은 PostgreSQL 의 없는 relation 이고 원인 흔적이 sudo 줄과 서버 로그 감시다 |

### 8-2. 정답지 감별(must_support, must_rule_out, contrast_with)

정답지 `must_support` 7개(운영자 sudo 줄, 없는 relation ERROR, 두 WAS 앱 ERROR, 쓰기 경로에 몰린 5xx, FATAL 없음과 연결 그대로, PostgreSQL 과 db01 그대로, cleanup 뒤 그침), `must_rule_out` 7개(인스턴스 읽기 전용, 키와 열, 잠금, 계정과 접속 허용, 멈춤과 디스크, 망과 라우터, WAS 변경), `contrast_with` 5개(F48-P, F38-P, F88-R, F96-R, F86-R). 평가 13a 권고 반영(2026-12-10): must_support 2번(PostgreSQL 로그 감시의 ERROR)은 그 감시가 12-08 뒤 줄이 없어 "전달이 녹화에서 확인되면" 조건을 달고, 전달이 없을 때 원인까지 잇는 길(두 WAS 앱 로그 ERROR 의 같은 문구, 운영자 sudo 줄)을 같은 항목에 적었다. must_support 7번(cleanup 뒤 그침)은 운영자 되돌리기 줄을 단정하지 않고, 운영자 세션이 실패했거나 가드가 되돌린 경우 sudo 줄 없는 되돌리기를 조건으로 넣었다.

근거 칸은 처음부터 스킬 `references/files-and-checks.md` 의 "정답지 근거 항목 쓰기"(2026-12-09 사용자 결정)대로 방향과 문턱으로 썼다: 상태코드는 5xx 로, 줄 수는 '쓰기 시도를 따라 이어진다(줄 수는 쓰기 속도를 따른다)' 로, 순서는 인과에 필요한 것만(표 이름이 옮겨진 뒤 cleanup 까지, cleanup 줄 뒤 그침, 같은 원인에서 갈라지는 결과의 앞뒤는 정하지 않음), 주입이 덜어 내는 자원은 '포화되지 않는다, 바닥나지 않는다, 가득 참 근처로 가지 않는다(평시처럼 조금 늘 수 있다)' 로, ICMP 는 '내려간 채로 있지 않다(평시처럼 한 표본씩 0 이 날 수 있다)' 로, 느린 요청 WARN 은 '쓰기 경로(POST)에 몰리지 않는다' 로 썼다. 부하기 원천(초당 실패 건수, 실패 비율)은 119 에 없어 근거에 쓰지 않았다. db01, WAS CPU 절대값도 근거에 쓰지 않았다. 설계 수치는 이 시트와 story_ko.design_notes 에 둔다.

### 8-3. 미끼와 "운영자 변경 줄 = 정답" 지름길

이 후보는 운영자 변경이 원인이고 그 줄이 정답 서버에 있다. 그러나 같은 db01 에서 운영자 sudo psql 줄로 시작하는 후보가 이미 둘(F89-R 계정, F38-P 인스턴스 설정)이고 S 의 dbsvr01 에도 넷(F88-R, F90-R, F92-R, F96-R)이며 정답 위치가 각각 다르다(DB 계정, DB 인스턴스, DB 테이블(민원 이력), DB 테이블(민원), DB 테이블(부서)). "db01 에 운영자 줄이 있다" 만으로는 인스턴스, 계정, 표를 가를 수 없고, 줄의 내용(표 이름 바꾸기)과 ERROR 문구를 함께 읽어야 정답 위치가 선다. 특히 F38-P 와는 증상, 서버, 운영자 경로가 모두 같아 문구를 읽지 않으면 둘 중 하나를 틀린다. 단순 규칙 판정은 통과다(§3-1).

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유와 크기 (HTTP 요청 단위)

- 표 이름이 옮겨지면 다음 문장부터 petition_history 를 부르는 문장이 모두 실패한다. 풀 연결은 끊기지 않고, 실패는 질의 한 번 왕복(수 ms)이라 연결과 Tomcat 스레드를 붙잡지 않는다. 그래서 피해는 쓰기 요청의 비율로 정해지고 풀 고갈로 번지지 않는다. 실패하는 요청의 집합이 F38-P 와 같다(신청과 담당자 처리 POST, 둘 다 처리 이력 행을 넣는다).
- 부하 몫(F38-P 와 같은 계산, 모의 `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/f38p/sim.py`, 결과 `sim-result.txt`): 상주 부하는 여정(iteration) 단위 도착률이고 담당자 처리 여정(11%)만 함 조회 GET 뒤 처리 POST 1개(함이 비지 않으면)를 더 낸다. baseline 흐름 HTTP 요청 가운데 쓰기 실패 몫 = (0.08 + 0.11q) / (1 + 0.11q), q = 1 이면 17.1%, q = 0.7 이면 14.6%. 장애 중 처리가 실패해 열린 건이 줄지 않으므로 q 는 1 에 가깝다.
- 새 평시(2026-12-09 부터, 77bb1be, 근거 `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/fix02/baseline-summary.md`): 로그인 없는 조회 흐름 browse(저점 10 ~ 피크 60 rps)는 모두 GET 읽기라 이 장애에 걸리지 않는다. 쓰기와 로그인은 그대로라 쓰기 실패 초당 수(baseline R 의 0.19배: 피크 R 30 에서 약 5.7, 저점 R 5 에서 약 1)와 신청 비정상 비율(판정 신호)은 옛 평시와 같다. 전체 HTTP 요청 가운데 실패 몫은 (0.08 + 0.11q)R / ((1 + 0.11q)R + B) 로 q = 1 이면 피크(R 30, B 60), 저점(R 5, B 10) 모두 약 6.1%.
- 신청은 로그인한 시민만 보낸다. 표 이름 바꾸기는 로그인(app_user SELECT)을 막지 않고 503 은 가상 사용자의 로그인 상태를 바꾸지 않아(401 만 바꿈) 신청이 장애 내내 실린다.
- db01 쪽 부담: 실패한 쓰기마다 ERROR 한 줄, 초당 몇 줄. 주입 자체의 부담은 그림자 표 복사 10만 행(로컬 시험 5만 행이 바로 끝남, 행 하나 약 100 바이트라 약 10MB)이라 몇 초 안에 끝난다.

### 9-2. 러너 필수 중단 조건(entry_status 0)과 웹 작업자 계산

근거는 코드뿐이다: 같은 실패 요청 집합의 F38-P 도 아직 녹화 전이라(큐 waiting, 녹화본 없음) 실측이 없고, 이 시나리오의 첫 실행이 첫 실측이다. entry_status 는 부하기의 마지막 신청 상태이고(`scripts/scenarios/profiles/loadgen_monitor.py:122-125`, 신청 단계 http_reqs 의 status, 숫자가 아니면 0) 0 은 10초 안에 응답이 없을 때다. 이 장애는 기다림 없이 몇 ms 안에 503 으로 답하므로 0 이 나지 않는다. 웹 작업자(mpm_event MaxRequestWorkers 150)와 WAS 응답 읽기 상한(Timeout 300초)도 닿지 않는다: 실패 요청이 작업자를 쥐는 시간이 ms 단위라 피크 합계 90 rps 에서도 동시 작업자는 평시(약 90 × 0.1초 ≈ 9) 근처다. WAS 구성원은 503 응답으로 Err 가 되지 않으므로(지휘 세션 메모 9) 균형기가 구성원을 빼지 않는다. 즉시 실패 꼴이라 부하 크기와 시각에 무관하고 시간대별 통과율을 좁힐 필요가 없다.

남는 위험은 표 이름 바꾸기의 잠금 대기다(§4 7번, 8번): 앞선 트랜잭션이 petition_history 를 오래 쥐고 있으면 이름 바꾸기가 기다리고 그 뒤의 처리 이력 문장이 모두 멈춰 신청이 응답 없이 묶일 수 있다. 그때는 필수 중단(entry_status 0 이 2틱)이 날 수 있다. 막는 것: preflight 가 쓰기 탐침 뒤 마지막 검사로 30초 넘게 열린 트랜잭션이 있으면 거절하고(확인과 이름 바꾸기 사이는 가드, ssh 로그인, 그림자 표와 복사 약 1초로 몇 초), 낮 시간 포털 트랜잭션은 ms 단위이며, 처리 이력 표를 오래 쥐는 01:10 통계 배치, 02:20 ~ 05:00 보관 배치, 03:30 백업은 녹화 시각에서 뺀다(controller 의 시작 시각 창 start_not_before_kst 05:00, start_not_after_kst 23:39 가 실행기에서 강제한다. 등록부 검사(`tests/test_timing_contracts.py`)가 하한을 상한보다 앞에 두고 가장 긴 주입이 KST 하루 안에 끝나게 해 자정을 넘는 창은 쓰지 않는다. 23:39 는 24:00 에서 max_injection_duration 20분과 원격 탐침 여유 1분을 뺀 값(F86-R 과 같은 셈)이라 모든 주입이 01:00 전에 끝난다. 기대값 표에 F97-R 을 더함). 그래도 그 사이에 긴 트랜잭션이 시작돼 기다림이 생기면, 운영자 세션 시간 제한이나 중단 뒤 cleanup 이 기다리는 이름 바꾸기를 끝내고 이름을 고치며, 끝나기 전에는 가드를 풀지 않는다(§4 8번). 그 경우 그 녹화는 필수 중단으로 버려지고 다음 녹화가 깨끗한 상태에서 시작한다.

### 9-3. 판정과 강도

- 성공: submit_nonok_rate ≥ 0.5 를 3틱(15초 간격). F38-P 와 같은 모의(2만 창, 신청 여정 8%, 포아송 도착): 30초 창 신청 수가 저점 5 rps 평균 12.0 최소 1(0건 창 없음), 10 rps 평균 24 최소 8, 27 rps 평균 64.8 최소 38. 장애 중 창 값 최소 1.00, 값 없는 창 0. 평시 신청 비정상은 약 0.
- 미끼: T 의 WAS WAR 재배포(흔적 표 'WAR 교체' check 실패 최대 12.3%, S 18.5%)를 60초 동안 신청 20% 실패로 넉넉히 넣은 모의에서 0.5 이상 3틱 연속이 저점 5 rps 5천 번 중 3번, 10 rps 와 27 rps 0번.
- 회복: submit_nonok_rate < 0.1, lookup_nonok_rate < 0.1, entry_status 200, target_health 200 을 2틱(F38-P 와 같음).
- 강도: 하나로 고정. 계약 `host 192.168.127.41, node db01, mode backfill-cancel, table petition_history, index_columns 'actor_id, created_at', copy_rows 100000, min_writes_per_min 60`. preflight 가 처리 이력 표만 있고(보류, 그림자 없음) 30초 넘게 열린 트랜잭션이 없으며 처리 이력 표 쓰기가 분당 60 이상(baseline R 약 6 rps 이상, 새 평시 합계로는 약 17 rps 이상)일 때만 주입한다. baseline 저점 KST 4시(R 5)는 쓰기 분당 약 57 로 거절될 수 있다. min_hold 10m, timeout 15m, cleanup 10m. 원본은 57분.
- 배제: achieved_rps < 2.0(부하가 실제로 끊겼을 때만).
- 녹화 시각: 장애 구간(주입 ~ cleanup 약 15분)이 KST 01:00 ~ 05:00 에 걸치지 않게 한다(controller 시작 시각 창 05:00 ~ 23:39 가 강제, §9-2)(01:10 통계 배치, 02:20 ~ 05:00 보관 배치가 처리 이력 표를 옮기며 긴 트랜잭션을 쥐고 이름 바뀜에 걸리면 원인 흔적이 섞임, 03:30 백업). 큐 note 에 적었다. 이 시나리오는 새벽 창(F81-R, F86-R, F92-R 이 쓰는 05 ~ 07시)을 쓰지 않아도 된다.

### 9-4. 첫 실행 확인 항목 (아직 실측 없음)

1. db01 auth.log 감시와 syslog 의 운영자 sudo 네 줄 꼴(USER=postgres, 문장이 그대로 보이는지, 빈칸 든 인자를 작은따옴표로 감싸는지)과 cleanup 의 두 줄.
2. PostgreSQL 로그 감시(17a5d386)의 없는 relation ERROR 전달과 줄 수(12-08 뒤 이 감시 줄이 없어 전달을 다시 확인, STATEMENT 줄은 패턴 밖). 전달이 확인되지 않으면 정답지 accept 의 17a5d386 과 must_support 2번을 사람이 다시 본다. 그때도 원인 흔적은 auth.log 감시와 syslog 의 sudo 줄, 앱 로그와 접근 로그의 실패 꼴로 선다.
3. 두 WAS 앱 로그 감시(5aad9fbb, e466fa3e)의 ERROR 문구와 여러 줄 예외의 감시 줄 수, 분당 전달 상한(약 1,450줄)으로 밀리는지. was01 감시(app-log-was01, 5aad9fbb)는 12-08 뒤 줄이 없어(같은 VM 의 auth-log-was01 은 전달 중) 전달을 다시 확인한다. 전달이 없으면 정답지 must_support 3 의 조건대로 전달되는 감시만으로 읽는다.
4. 접근 로그 5xx 가 쓰기 경로에 몰리는지, 읽기 경로 5xx 가 평시 수준인지, 신청 비정상 비율이 1.0 근처인지.
5. 연결 표본(WAS → 5432)과 postgres 프로세스가 그대로인지, PostgreSQL 로그 감시에 FATAL 이 없는지.
6. 복사 10만 행과 이름 바꾸기가 바로 끝났는지(서버 로컬 로그의 DDL LOG 줄 시각), 이름 바꾸기 뒤 첫 ERROR 까지의 시차, cleanup 뒤 카탈로그가 설치 때 이름으로 돌아오고 다음 쓰기부터 200 인지.

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(GitHub 2026-07-24, 링크)와 요소별 대응표가 있고 기전이 같다(백필 취소가 살아 있는 표를 치워 그 표에 쓰는 생성만 실패, 변경을 되돌리면 즉시 회복). 다른 점 넷을 §2 에 적었다 (원칙 1)
- [x] 분류 장부를 갱신했다(§4-1 행, §6 기록). 묶음 P 17 → 18(13%), 정답 위치 DB 테이블(민원 이력) 1 → 2(1%), 결제 경로 14(10%) 무관, 서비스 민원 21(가장 적음). 어느 축도 20% 에 닿지 않고 단순 규칙 적중률 판정 통과 (원칙 2)
- [x] 근본 원인 위치: db01 PostgreSQL 의 petition_history(`civil-petition/db/schema.sql:52-61`), 주입 `vmdb_executor_common.py:1190-1195` (G1)
- [x] 근본 원인의 흔적: `lucida_logs_local` 의 db01 PostgreSQL 로그 감시(ERROR)와 auth.log 감시(WARN), `syslog_local` hostname db01. 같은 감시 경로가 12-08 같은 db01 에서 ERROR, FATAL 줄을, 12-09 ~ 12-10 운영자 sudo psql 줄을 119 에 보낸 것을 조회했다(§7) (원칙 3)
- [x] 핵심 증거가 표본 데이터에 있지 않다(로그 감시는 패턴에 맞는 줄 전수, 트레이스, APM 없음) (원칙 3)
- [x] 계기의 흔적: 운영자 ssh 로그인과 sudo psql 네 줄(그림자 표, 색인, 복사, 표 이름 바꾸기). 인공 지연 없음 (원칙 4)
- [x] 정답이 관제 데이터로 낼 수 있는 결론이다(ERROR 문구가 '처리 이력 표가 없다' 를 말하고 sudo 줄이 이름 바꾸기를 담음). 운영자의 의도는 beyond_data (원칙 5)
- [x] 정답지 세 칸: target_id db01 서버 대상, trigger_target_id 비움, partial 은 was01, was02, web01 (원칙 6)
- [x] 감지, 피해 판정, RCA 증거를 §6 에 나눠 적었다 (원칙 7)
- [x] 주입 도구가 데이터에 시나리오 id 를 남기지 않는다: 운영자가 치는 문장은 실제 표 이름과 일반 SQL 뿐(그림자 _petition_history_new, 보류 _petition_history_old), 가드 작업 이름은 bf-petition_history, 실행기 시험이 stdin 과 인자에 'F97', 'f97' 이 없음을 확인 (원칙 8)
- [x] 피해 계산(§9-1, HTTP 요청 단위)과 중단 조건 회피(§9-2, 웹 작업자 150 과 읽기 상한 300초 포함), 판정 모의(§9-3) (원칙 9)

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

- DB 인스턴스와 표 단위의 관제 대상이 없다(DPM 없음). 표 이름 변경이 구성 변경 이벤트로 서지 않고 운영자 sudo 줄로만 닿는다.
- 문장 기록(log_statement 'ddl')의 'statement: ALTER TABLE petition_history RENAME TO _petition_history_old' 줄은 변경의 가장 직접적인 흔적인데 LOG 수준이라 감시 패턴(ERROR, FATAL, PANIC, WARNING)에 걸리지 않아 119 에 오지 않는다.

## 12. 이번에 바꾼 공용 부분

- `vmdb_executor_common.py`: `BACKFILL_TABLES`, `BACKFILL_PROBE_SECONDS`, `BACKFILL_BODY`(모드 backfill-cancel 의 노드 몸체)를 파일 끝에 덧붙임. 기존 몸체와 줄 번호는 그대로(다른 시나리오 code_anchor 의 줄 범위가 바뀌지 않음).
- `vmdb_lock_executor.py`: 계약 F97-R(CONTRACTS 끝, F96-R 뒤), `BACKFILL_KEYS`, `MODES` 에 backfill-cancel, `check_backfill_cancel`, 호출 분기. 모듈 설명문은 바꾸지 않았다. 기존 code_anchor 범위(43-124 의 계약들)는 그대로다.
- `tests/vm_sandbox.py`: 가짜 psql 이 처리 이력 표의 세 이름(bf-names)과 기다리는 이름 바꾸기 수(bf-pending, pg_terminate_backend 가 비움, FAKE_BF_PENDING_STAYS 면 남음), 그림자 표 만들기, 색인, 복사, 이름 바꾸기와 되돌리기, 그림자 표 지우기에 답함. F96-R 의 to_regclass 줄보다 앞에 두어 그 꼴과 섞이지 않는다. 기존 꼴은 그대로.
- `registry/controllers.json` F97-R 블록에 시작 시각 창(start_not_before_kst 05:00, start_not_after_kst 23:39, 2026-12-10 origin/main 4586ea2 의 칸), `tests/test_timing_contracts.py` 의 EXPECTED_START_CAPS, EXPECTED_START_FLOORS 에 F97-R 을 덧붙임(기존 값은 그대로).
- 상태 파일을 두지 않는다: 상태, cleanup, 가드가 카탈로그(to_regclass)를 읽는다. 시험이 확인한 경우(cleanup 네 경우 포함): 정상 cleanup(운영자), 운영자 없이 root cleanup, 가드 발동, db01 재부팅 뒤(가드 파일 지워짐, 이름은 카탈로그에 남음) cleanup, 운영자가 먼저 되돌린 뒤 가드 발동(아무것도 안 함), 낡은 가드 파일이 남은 채 preflight 와 run, 운영자 세션이 이름 바꾸기 전에 끊겨 그림자 표만 남은 경우(preflight 와 recovery 가 거절, cleanup 이 운영자 없이 root 로 지움), 카탈로그를 못 읽을 때 cleanup 실패와 가드 유지, 이름 바꾸기가 잠금을 기다린 채 세션이 끝난 경우(평가 13a: preflight 와 recovery 가 거절, cleanup 과 가드가 그 백엔드를 끝낸 뒤 고침, 끝나지 않으면 cleanup 실패와 가드 유지).

## 13. VM 접속 기록

설계 조사에서 VM 에 접속하지 않았다(66 쪽 ssh 없음). 평시 값은 119 조회만, 기전은 104 로컬 docker PostgreSQL 16 시험(§4-1)으로 확인했다.

## 14. 검사 기록

2026-12-10 KST(전용 워크트리, 커밋 전). 처음 origin/main 68aaca4 위에서 전체 unittest 1098 통과, test-scenarios.sh, generate-manifests --check, compile-plan, 러너 pytest 845 통과. 그 사이 origin/main 이 75160de(실행기 시작 시각 상한, F92-R, F81-R, F86-R 의 controllers 칸과 큐 note)로 나아가 작업 트리를 그 위로 옮겼고(충돌 없음, vmdb 실행기 파일은 그 커밋이 건드리지 않아 code_anchor 줄 그대로), 다시 돌린 결과: 전체 unittest 1109 통과(826초), test-scenarios.sh 통과, generate-manifests --check 165 통과, compile-plan `f97-r-petition-history-table-moved-by-cancelled-backfill` 통과, 러너 pytest 845 통과(러너 origin/main 25c8e46, 옆 폴더 testbed-services 를 읽는 교차 검사 포함, 건너뜀 없음). 새 실행기 시험 셋(test_backfill_cancel_*)은 첫 실행에 통과했다. 기존 시험과 핀은 지우거나 완화하지 않았고 개수 핀과 고정 목록에 F97-R 만 덧붙였다. 로그: `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/f97r/`(unit.log, unit2.log, ts.log, ts2.log, pytest.log, pytest2.log).

평가 13a 반영 뒤(2026-12-10 KST 14:3x ~ 15:0x, origin/main c8ed991 위, 그 사이 4586ea2 시작 시각 하한과 c8ed991 큐 hold 를 합침. 큐는 F96-R hold 줄과 충돌해 origin/main 판에 F97-R 항목만 다시 덧붙였다): 전체 unittest 1120 가운데 1119 통과, 실패 1 은 F92-R 의 test_s_migration_queue_goes_the_operator_way_and_drains_again(5초 안에 기다림 상태를 보는 시각 의존 시험)이다. 이 시험은 F97-R 변경 없는 origin/main 사본(`/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/base.YoMf`)에서도 같은 꼴로 실패했고, 같은 워크트리에서 따로 다섯 번 돌려 한 번 통과, 네 번 실패했다. 그때 104 부하 평균이 약 95 ~ 108(다른 작업의 llama-server, VM)이라 부하 탓의 흔들림으로 본다(앞선 두 전체 실행에서는 통과). test_backfill_cancel_* 셋과 test_timing_contracts 는 통과. test-scenarios.sh 통과, generate-manifests --check 165 통과, compile-plan 통과(시작 시각 창 05:00 ~ 23:39 가 계획에 실림), 러너 pytest 853 통과(러너 origin/main 8483b86, 교차 검사 포함, 건너뜀 없음). 로그: unit5.log, ts3.log, pytest3.log.

커밋 전 마지막(2026-12-10 KST 16:4x ~ 17:0x, origin/main c8ed991 위, 평가 13b PASS 뒤 글만 고침: 자료 문서와 §2 의 해결 문장 원문 그대로, must_support 3 과 큐 note 의 app-log-was01 전달 조건): 전체 unittest 1120 통과(927초, 부하 평균 약 36 ~ 50 이라 F92-R 시각 의존 시험도 통과), test-scenarios.sh 통과, generate-manifests --check 165 통과, compile-plan 통과, 러너 pytest 853 통과(러너 origin/main 8483b86, 건너뜀 없음). 로그: unit6.log, ts4.log, pytest4.log.

