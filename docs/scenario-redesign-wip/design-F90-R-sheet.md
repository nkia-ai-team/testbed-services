---
title: F90-R 설계 시트, SMS 전용 민원 포털에서 운영자가 다음 릴리스의 열 이름 변경을 WAR 보다 먼저 적용함
status: Draft
owner: project
last_reviewed: 2026-12-09
tags:
  - scenario
  - design
  - operator-change
  - civil-petition-sms
summary: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자 sysop 이 다음 릴리스의 스키마 단계(민원 표 열 category 를 petition_type 으로 바꿈)를 그 릴리스의 WAR 보다 먼저 실행해, 아직 category 를 부르는 포털의 접수번호 조회와 민원 신청이 없는 열 오류로 503 이 되고 나머지 경로는 정상인 시나리오(Onfido 2024-10-18 재구성)의 설계 근거.
---

# F90-R 설계 시트

- id `F90-R`, slug `f90-r-petition-sms-category-column-renamed-ahead-of-release`, 도메인 `civil-petition-sms`(SMS 테스트베드)
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드, 녹화 대기 큐에 추가
- 주입 수단: 기존 실행기 `vmdb.lock` 에 새 모드 `column-rename` 과 첫 계약(기존 모드 lock, drop-index, export, sequence-rewind, login-disable 과 그 파라미터는 그대로). 동반 부하 없음(상주 부하가 피해를 낸다)
- 반복 6(이번 실행 목표: VM 테스트베드 두 도메인 20개, 이번 반복 도메인 `civil-petition-sms`)

## 0. 새 평시 정정 (2026-12-09): 강도와 문턱 변경 없음, 서술과 시각 조건 글만 고침

- 바뀐 평시(testbed-services 77bb1be, 정본 `vm-testbeds.md` "피해 계산"): 상주 부하에 로그인 없는 조회 시나리오 browse(저점 10 ~ 피크 60 rps: 접수번호 조회 45, 공개 검색 35, 구절 검색 15, 통계 5)가 더해졌다. 접수번호 조회가 시각마다 약 4배다(초당 0.30R + 0.45B, 저점 KST 4시 1.5 → 6.0, 피크 16시 9.0 → 36.0, scratchpad `fix02/hours.txt`).
- 평시 재조회(2026-12-09 14:40 ~ 16:15 KST, 77bb1be 뒤, 5분 평균, scratchpad `fix02/baseline-summary.md`): dbsvr01 CPU 중앙 28.6%(user 27.5%), 1분 부하 약 1.2, postgres 표본당 약 16개(cpu_pct 평균 6.7, 최대 26.7), 5432 연결 WAS 주소별 표본당 약 5.2, ESTABLISHED 19 ~ 20, 로그 감시 5xx, Pool empty, 느린 요청 0. 밤 저점 DB CPU 는 미실측(설계 목표 4 ~ 8%).
- 피해: 이 시나리오의 거절은 즉시(ms)라 풀, 연결, 웹 작업자를 붙잡지 않는다. 조회가 늘어난 만큼 실패도 는다(피크 초당 약 38건 = 조회 36 + 신청 2.4, 저점 약 6.4). entry_status 0 위험은 그대로 없다. 구절 검색과 공개 검색은 category 를 부르지 않아(§4, 두 문장뿐) 평시처럼 된다.
- ALTER 의 잠금 대기: 새 평시에는 구절 검색(p95 약 125 ~ 155ms)이 피크에 초당 약 9건 돌아 ACCESS EXCLUSIVE 가 그 끝을 기다리는 시간이 ms 단위에서 약 0.1 ~ 0.2초로 늘 수 있다. 그동안 뒤의 petition 질의가 줄을 선다(부하기 10초에 한참 못 미침). 첫 실행 확인 6번 그대로.
- preflight: 분당 조회 60(부하가 거의 끊긴 때만 막는 하한)은 새 평시 저점에도 약 360 이라 늘 통과한다. 그래서 옛 시트의 "preflight 가 한밤 대부분을 거절한다" 는 더는 맞지 않고, KST 02 ~ 05시 피하기(야간 보관 배치의 긴 트랜잭션, 백업)는 녹화 대기 큐 note 의 시각 조건과 30초 넘게 열린 트랜잭션 검사가 지킨다. 문턱을 올리지 않은 까닭: 이 하한의 뜻은 "피해의 양이 측정될 만큼 조회가 있다" 이고 새 평시에는 하루 내내 그렇다. 시각을 문턱으로 막으려면 01 ~ 07시 전체를 막게 되어 원래 뜻과 다르다.
- 성공(조회 비정상 비율 ≥ 0.5, 3틱)과 회복(< 0.1) 문턱은 그대로다. 평시 창별 값은 없는 번호 1% 인데 30초 창 조회가 저점에도 약 170 ~ 180건이라 창별 최대가 약 0.04 ~ 0.05(이항 계산, ≥ 0.1 확률 약 1e-12)로 옛 평시(최대 약 0.087)보다 문턱에서 멀다.
- 119 부담: 실패 하나가 감시 줄 약 6 ~ 7개(웹 접근, Tomcat 접근, 앱 ERROR 와 예외 줄, PostgreSQL ERROR)라 피크에 10분 약 15만 줄, 저점 약 2.5만 줄이다(옛 평시 피크의 약 4배). 첫 실행에서 119 수집 지연이나 누락이 없는지 본다.
- 정답지 근거 칸은 이미 방향과 문턱 문장('DB CPU 와 부하 평균이 포화되지 않는다' 등)이라 고치지 않았다. 고친 것: design_notes(피해 꼴 수치, 정정 기록), injection_summary(_ko) 의 "한밤 한가한 시간이면 거절" 문장, controllers 의 조회 관측과 성공, 회복 주석 수치, 녹화 대기 큐 note 의 시각 조건 글.

## 1. 요약과 비유

SMS 전용 민원 포털은 웹(websvr01), WAS 두 대(wassvr01, wassvr02), DB(dbsvr01) VM 이 한 업무망(192.168.131.0/24)에 있는 전통 3계층이고 SMS 에이전트로만 관제된다(syslog 전달, 라우터, NMS, DPM 없음). 지금 도는 WAR 가 민원 표(petition)의 열 `category` 를 이름으로 부르는 문장은 둘이다: 접수번호 조회(여정 30%, 로그인 없음, `SELECT p.petition_id, p.receipt_no, p.category, ...`)와 민원 신청(여정 8%, `INSERT INTO petition (..., category, ...)`).

다음 릴리스는 이 열의 이름을 `petition_type` 으로 바꾸는 판이다(재구성, 그런 릴리스가 있었는지는 데이터 밖). 운영자 sysop 이 그 릴리스의 스키마 단계를 WAR 가 두 WAS 에 올라가기 전에 dbsvr01 에서 먼저 친다: `sudo -u postgres psql -X -d petition -c 'ALTER TABLE petition RENAME COLUMN category TO petition_type'`. 이름 바꾸기는 카탈로그만 바꾸는 즉시 변경이라 DB 는 한 순간도 멈추지 않지만, 그 뒤 지금 WAR 의 조회와 신청 문장마다 PostgreSQL 이 'column p.category does not exist', 'column "category" of relation "petition" does not exist' 로 거절하고 앱이 몇 ms 안에 503 을 낸다. 내 목록, 공개 검색, 담당자 함과 처리, 통계, 로그인은 그 열을 부르지 않아 평시와 같다. 약 10분 뒤 운영자가 열 이름을 되돌리면 다음 요청부터 정상이다.

비유: 민원 창구 서식의 칸 이름을 "분류" 에서 "민원 유형" 으로 바꾸는 개정판이 오기로 했는데, 서식 보관함의 칸 이름표를 새 서식이 창구에 오기 전에 먼저 바꿔 붙였다. 창구 직원은 옛 서식대로 "분류" 칸을 찾다가 그런 칸이 없다는 말만 듣고, 그 칸이 필요 없는 다른 업무는 그대로 된다.

## 2. 원본 사례

- **Onfido, 2024-10-18**, 공식 상태 페이지 사후 보고(https://status.onfido.com/incidents/fvl7r5k973p2 , 게시 2024-11-14). 자료 문서 `ref-real-world-incidents.md` M8 에 이미 있다(F36-R 설계 때 더함). 이번에 자료 문서에 더한 것은 없다. 자료 문서가 옮긴 출처 사실:
  - 08:18 릴리스 중 Studio 테이블 하나에 데이터베이스 스키마 마이그레이션이 배포됐는데, 갱신된 코드가 아직 모든 인스턴스에 퍼지지 않은 상태였다.
  - 마이그레이션이 데이터베이스와 애플리케이션 쪽 ORM 모델 사이에 일시적 불일치를 만들어 옛 코드를 돌던 인스턴스가 더는 없는 열에 접근하려 했다.
  - 여러 Studio 엔드포인트에서 5xx, 15분 구간 트래픽의 약 23%(하루 전체 0.52%). 08:20 자동 알람, 08:31 원인 식별, 08:33 해결(조치 방법은 기재 없음).
  - 재발 방지로 두 단계로 나눠야 하는 스키마 변경을 자동으로 찾아 강제하도록 마이그레이션 검토와 출시 절차를 고침.
- **F36-R 과 같은 원본, 같은 기전이다.** F36-R(정식, 음식배달 MySQL `fooddelivery.restaurants.region` 열 이름을 바꾸는 마이그레이션이 restaurant-service 코드보다 먼저 적용되어 가게 조회와 검색이 1054 로 실패, order 502)이 묶음 L 의 같은 꼴이다. F36 의 R, P 칸이 차 있어 새 사례군 번호 F90 을 썼다(F88-R, F89-R 선례). 카탈로그 §1 의 R 조건(DB 엔진, 진입 경로, 영향 범위, 노이즈 가운데 하나 이상을 달리함)을 다음으로 채운다: (가) DB 엔진이 PostgreSQL(F36-R 은 MySQL)이고 거절 문구와 관측 길이 다르다. (나) F36-R 은 DDL 문장이 119 에 남지 않아(DPM Top SQL 은 DML 다이제스트만) 오류 문구와 "다른 변경이 없다" 로만 원인이 서는데, F90-R 은 SMS 데이터뿐인 VM 포털에서 운영자 sudo 줄이 DDL 문장을 그대로 보인다. 대신 트레이스, APM, DPM, KCM 이 없다. (다) 영향 범위가 공개 읽기(조회)와 쓰기(신청) 두 경로이고 서비스 사이 전파(order 502, 서킷)가 없다.

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | 릴리스 중 표 하나의 스키마 마이그레이션이 코드가 모든 인스턴스에 퍼지기 전에 배포됨 | 운영자가 다음 릴리스의 열 이름 변경을 그 릴리스의 WAR 가 두 WAS 에 올라가기 전에 dbsvr01 에서 먼저 실행 |
| 원인이 된 결함 | DB 스키마와 앱 ORM 모델의 일시적 불일치(두 단계로 나눠야 할 변경을 한 번에) | 민원 표에 category 가 없어지고 petition_type 이 생김, 지금 WAR 는 category 를 부름 |
| 전파 경로 | 옛 코드 인스턴스가 더는 없는 열에 접근 | 지금 WAR 의 조회 SELECT 와 신청 INSERT 가 없는 열로 거절, 앱이 503 |
| 사용자 증상 | 여러 엔드포인트 5xx, 15분 구간 트래픽 약 23% | 접수번호 조회와 민원 신청 503(여정 38%), 나머지 정상 |
| 탐지된 경로 | 자동 알람(2분 뒤) | 재구성에서는 바로: PostgreSQL 로그 감시 ERROR, 두 WAS 앱 ERROR, 접근 로그 503 |
| 완화와 복구 | 13분 뒤 해결(방법 기재 없음) | 운영자가 열 이름을 되돌림 |

원본과 다른 점(재구성이 고른 것):

1. 원본은 배포 파이프라인이 마이그레이션을 돌린 것이고 재구성은 운영자가 psql 로 친 한 줄이다. 둘 다 "스키마 변경이 그 스키마를 기대하는 코드보다 먼저 적용되어 옛 코드가 없는 열에 접근" 하는 고리가 같다. 이 SMS 테스트베드에는 배포 파이프라인이 없고, 고객사 운영 꼴(운영자가 DB 서버에서 스크립트를 친다)에 맞췄다.
2. 원본은 코드가 "일부 인스턴스에 아직 안 퍼진" 상태이고 재구성은 새 WAR 가 "어느 WAS 에도 아직 안 올라간" 상태다. 그래서 원본은 트래픽 일부(23%)만 실패했고 재구성은 그 열을 부르는 경로 전부(조회와 신청)가 실패한다. 증상 성격이 "인스턴스 일부의 실패" 에서 "경로 일부의 실패" 로 바뀐다. 실패하는 요청의 몫(여정 38%)은 원본의 23% 와 같은 자릿수다.
3. 원본의 표와 열 이름, 열이 어떻게 바뀌었는지(지움, 이름 바꿈)는 출처에 없다. 재구성은 F36-R 과 같이 이름 바꾸기를 골랐다.

## 3. 숫자 근거 (2026-12-08, `scenario-stats.py`, 정식 + 후보)

- 서비스: civil-petition(민원, T 와 S 합) 14 → 15, commerce 40, core-banking 39, food-delivery 39(합 132 → 133). 지휘 세션 요청이 민원 두 도메인 20개이고 이번 반복은 `civil-petition-sms`. S 의 기존 후보는 F80-P(DB 메모리 OOM, A+B, 노드), F81-R(DB 색인 삭제, F, DB 테이블(민원)), F84-R(WAS 앱 설정, G, 민원 포털 앱), F87-R(DB 접속 허용 규칙, G, DB 인스턴스), F88-R(DB 시퀀스 되돌림, Q, DB 테이블(민원 이력)) 다섯이다.
- 묶음: L(데이터 형식 불일치) 9(7%) → 10. 20% 상한(약 26) 아래. 민원 두 도메인에는 L 이 없었다(이 후보 앞 민원 14건의 주 묶음: K 3, A 3, G 3, F 1, P 1, D 1, Q 1, O 1, 장부 §4, §4-1). 가장 큰 묶음은 J 21(16%), D 18(14%), G 16(12%).
- 정답 위치: DB 테이블(민원) 1(F81-R) → 2(§2-1 의 "DB 테이블(<무엇>)" 꼴, 새 줄 필요 없음). 결제 경로 합계 14(10%)와 무관.
- 단순 규칙 적중률(§3-1): 통과.
- 장부와 catalog 대조: 어긋난 id 없음(장부 맞출 것 없음).

이 후보를 고른 이유: 현실에서 가장 흔한 원인 계열(배포, 설정 변경) 가운데 "스키마와 코드의 순서 어긋남" 은 묶음 L 로 세는데 민원 포털에는 L 이 하나도 없다. S 의 기존 후보 다섯은 DB 자원, 질의 계획, 앱 설정, 접속 규칙, 키 생성기이고 "스키마와 앱이 기대하는 모양의 어긋남" 은 없다. 같은 접수번호 조회 경로를 깨는 F81-R(색인 삭제, 느려짐)과 겉 증상이 겹치고 정답(같은 표, 다른 기전)과 증거 꼴(DB CPU 100% 대 DB 평시, 느린 요청 대 즉시 503)이 달라 관계 H 성격의 감별 가치가 있다(§8). 앞 반복(F88-R 시트 §3-2 후보 2)이 "다음 반복 후보" 로 남긴 것이다.

### 3-1. 단순 규칙 적중률

`python3 scenario-stats.py <WT> --candidate F90-R`(정답지와 장부 행을 쓴 뒤):

- 판정 **통과**. 세트 구성 변경 원인 13/25(52.0%) → 14/26(53.8%), 하한 30% 위.
- 규칙 1, 2, 6: 적중률 12.0% → 11.5%, 정밀 100% → 100%(미끼와 함께 75.0%). 규칙 5: 40.0% → 42.3%. 규칙 3, 4: 0.
- 상한(정밀 75%)을 넘는 규칙 1, 2, 6 은 이 후보가 들어오기 전부터 넘어 있고 이 후보가 더 밀지 않는다(적중률은 내려간다). 조건이나 권고 없음.

### 3-2. 후보 목록과 버린 이유 (3단계 넓게 뽑기)

출발은 부품 지도와 기전(M1~M23)이다. S 부품은 웹(Apache 프록시, 균형기, mpm), WAS(Tomcat, JVM, 풀, 세션 복제), DB(PostgreSQL 설정, 계정, 스키마, 표 상태), 서버 자원(메모리, 디스크, CPU), 망과 서버 도달성, 부하기다. 이번 실행의 반복 1~5 가 버린 후보(MaxRequestWorkers, JVM 힙, shared_buffers, 읽기 전용 기본값, max_connections, 비밀번호 회전, 호스트 방화벽, statement_timeout, VACUUM FULL, 균형기 구성원)는 같은 사유라 사유만 짧게 적는다.

| # | 후보(기전 × 부품) | 원본 | 결과 |
|---|---|---|---|
| 1 | 다음 릴리스의 열 이름 변경을 WAR 보다 먼저 dbsvr01 에 적용 (L, DB 테이블(민원)) | Onfido 2024-10-18 공식 | **선택**. F36-R 과 같은 원본, 같은 기전의 SMS 판, 차이는 §2 |
| 2 | PostgreSQL default_transaction_read_only 를 ALTER SYSTEM 과 reload 로 모든 세션에 퍼뜨림 (G, DB 인스턴스) | Vapi 2025-01-21 공식 | 버림 카탈로그 §1: F38-R(food MySQL read_only)과 원본, 실패 꼴(쓰기만 거절)이 같고, 반복 2, 3 과 은행판(rejected 177행)이 같은 사유로 버렸다. 같은 S 에서 쓰기만 실패하는 F88-R 과도 겹친다 |
| 3 | 두 WAS 의 JVM 힙(-Xmx)을 /etc/default/tomcat10 롤아웃으로 낮춤 (G, 민원 포털 앱) | 없음 | 버림 원칙 1: 공식 사후 보고 없음(이번 반복 웹 검색 2회, 벤더 KB 와 블로그뿐). 원칙 3: APM, JMX 가 없어 힙 사용량이 119 에 없고 GC 로그는 감시하지 않는다(반복 5 와 같은 벽) |
| 4 | wassvr02(배치 서버)에서 메모리 작업이 커널 OOM 으로 Tomcat 을 죽임 (A+B, 노드) | Wikimedia 2017-07-28 공식(OOM 킬러가 mysqld 를 죽임) | 버림 원칙 9: 균형기가 연결 실패 WAS 를 30초씩 빼고 다른 WAS 로 넘기며 세션도 복제돼 사용자 피해가 거의 흡수된다(vm-testbeds 피해 계산). S 의 DB OOM 은 F80-P 가 이미 냄 |
| 5 | websvr01 메모리 thrashing 으로 웹 서버가 대답 없이 멈춤 (A, 노드) | F83-R 원본과 같은 꼴 | 버림(사람 검토 필요): 멈춘 서버를 되돌리는 66 하이퍼바이저 리셋 도우미가 T 에만 있고, 도우미를 고치는 후보는 이 실행에서 다루지 않는다(vm-testbeds 주입 수단 절) |
| 6 | WAS 또는 웹 서버의 루트 파일 시스템을 로그로 채움 (A, 노드) | GitLab.com 2026-11-04(M18, DR 복제본 데이터 볼륨) | 버림 원칙 9, 1: Apache 와 Tomcat 은 로그 쓰기 실패를 삼키고 요청 경로가 디스크에 쓰지 않아 피해가 없고, 원본은 데이터 볼륨이 차 DB 가 못 뜬 것이라 기전이 다르다. /pgdata 판은 §4-1 후보 F85-R 과 같은 원본이라 3단계 4 로 지움 |
| 7 | wassvr02 업무 NIC 손실이나 단절 (K, 노드) | Magic Pages 2026-10-20(사설망이 연결을 버림) | 버림(사람 검토 필요): `vmlink.*` 의 하이퍼바이저 링크 표(HV_LINKS)가 T 의 탭만 허가해 S 에 쓰려면 66 도우미 재설치가 필요하다. 호스트 방화벽 판은 S 에 계기 흔적이 없다(반복 2 후보 9 와 같음) |
| 8 | 상주 부하의 같은 여정 동반 부하 120 rps 몰림 (E, 웹, WAS) | GitHub 2026-05-04(마이그레이션과 피크 트래픽 겹침) | 버림 원칙 9: 평시 26~28 rps 에 WAS CPU 약 1.6%, DB CPU 약 1% 라 150 rps 로도 풀, CPU 한도 근처에 가지 않고, 원본은 마이그레이션과의 겹침이라 기전이 다르다 |
| 9 | 운영자가 점검 중 두 WAS 의 Tomcat 을 함께 멈춤 (P+B, 민원 포털 앱) | AWS S3 2017-02-28 공식(명령 입력 하나가 의도보다 많은 서버를 뺌) | 순위 뒤: P 15(11%)로 많고, 같은 테스트베드 계열에 '운영자가 서비스 유닛을 잘못 멈춤' 인 F80-H(P+B, 정식)가 있어 기전이 겹친다. 다음 반복 후보로 남긴다 |
| 10 | Tomcat 세션 복제(동기 확인, channelSendOptions 6)가 한 WAS 의 멈춤을 다른 WAS 요청 지연으로 옮김 (C/K, 민원 포털 앱) | 없음 | 버림 원칙 1: 공식 사후 보고를 찾지 못했고, 한 WAS 를 대답 없이 멈추게 할 계기(위 5, 7)가 S 에서 막혀 있다 |

이번 실행에서 막힌 후보(지휘 세션 전달): 없음. rejected 목록, 장부 §4-1, §5 에 같은 원본(Onfido 2024-10-18)과 같은 주입이 없다(F36-R 은 같은 원본의 다른 도메인 정식이며 관계를 §8 과 contrast_with 에 밝힘).

## 4. 인과 사슬 (코드와 인프라 위치)

1. 계약: `scripts/scenarios/profiles/vmdb_lock_executor.py:83-92`(CONTRACTS F90-R, mode column-rename, 표 petition, 열 category, 새 이름 petition_type, 확인 색인 petition_receipt_no_key, min_reads_per_min 60). 파라미터 검사 `check_column_rename`(같은 파일 202행부터): 표와 열은 허가 목록(`vmdb_executor_common.py` RENAME_COLUMNS, petition 의 category 하나), 새 이름은 소문자 식별자이고 시나리오, test 같은 낱말 금지(원칙 8).
2. 노드 본체: `scripts/scenarios/profiles/vmdb_executor_common.py` COLUMN_BODY(check: 열 상태 `1|0`, 운영자 홈, 30초 넘게 열린 트랜잭션 0, 15초 idx_scan 으로 분당 조회; state: 카탈로그 pg_attribute 로 `1|0` 이면 default, `0|1` 이면 ours, 못 읽으면 ours; undo_body: 새 이름이 서 있을 때만 되돌림; op_apply_script `:576-578`: 운영자가 치는 ALTER TABLE RENAME COLUMN 한 줄; op_remove_script: 새 이름이 서 있을 때만 되돌림).
3. 열: `civil-petition/db/schema.sql:30`(petition.category varchar(20) NOT NULL). 이 열을 쓰는 색인, 뷰가 없다. 보관 표 petition_archive 는 `(LIKE petition, ...)` 로 만든 따로인 표이고 보관 배치의 `SELECT pt.*` 는 자리 순서라 이름 바꾸기와 무관하다(야간에만 돈다).
4. 문장: `PetitionRepository.java:48-52`(findByReceipt, `SELECT ... p.category ...`), `:29-36`(create, `INSERT INTO petition (..., category, ...)`). 나머지 문장(listMine, searchPublic, inbox, process, departmentStats, findUser, ping)은 category 를 부르지 않는다(같은 파일 전부 읽음).
5. 앱 응답: `ApiExceptionHandler.java:23-26`(DataAccessException → ERROR 'database access failed: <가장 깊은 원인>' 와 503 'database unavailable'). 없는 열 오류(BadSqlGrammarException)도 DataAccessException 이다. 조회는 행이 없는 번호(1%)도 SELECT 가 먼저 거절되어 404 가 아니라 503 이다.
6. 균형기: 앱이 응답한 503 은 다른 WAS 로 넘기지 않는다(두 WAS 모두 같은 WAR, 같은 DB 라 넘겨도 같다).
7. 흔적 통로: `civil-petition/deploy/monitoring/log-monitors.json:73-80`(PostgreSQL 로그 감시 errorPattern '.*ERROR.*'), `:23-26`(auth.log sudo COMMAND WARN), 앱 로그 ' ERROR '와 'Exception', 접근 로그 5xx. 서버 로그 설정 `templates/db/logging.conf:39-43`(log_statement 'ddl': ALTER TABLE 은 'LOG: statement:' 줄로 남지만 LOG 수준이라 감시 패턴 밖), lc_messages C(영어 문구).

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): dbsvr01 서버 대상 `ef2e9ef9-936c-4a8e-afc8-b4e1a19b715d`, target_kind node(그 서버 PostgreSQL 민원 표의 열 이름). S 에는 DB 대상이 없어 서버 대상으로 적는다(F81-R, F88-R 과 같음).
- 계기(`trigger_target_id`): 비움(근본과 같은 곳, 운영자 DDL 이 곧 계기).
- 정답 인정(accept): dbsvr01 이름과 대상 번호, PostgreSQL 로그 감시 대상(`0fb375aa-...`, 없는 열 ERROR 가 나온 곳), auth.log 감시 대상(`fb2b26aa-...`, 운영자 변경 줄이 나온 곳).
- 부분(partial): wassvr01, wassvr02(오류를 낸 WAS)와 그 앱 로그 감시, websvr01(503 을 돌려준 곳). "WAS 의 WAR 가 새 스키마에 맞지 않는다" 는 답은 사실의 반쪽(불일치의 다른 쪽)이라 부분이다.
- 원칙 6: 지금 WAR 의 문장과 사용자 요청은 늘 하던 그대로라 정당하고, PostgreSQL 은 카탈로그대로 거절했다. 잘못된 것은 그 열을 부르는 코드가 아직 도는 때에 열 이름을 바꾼 운영자의 DDL 이다(원본 Onfido 의 "코드가 퍼지기 전에 배포된 스키마 마이그레이션" 과 같은 층위, F36-R 정답과 같은 층위).
- 원칙 5: 관제 데이터만으로 낼 수 있다. dbsvr01 auth.log 감시 줄이 ALTER TABLE petition RENAME COLUMN category TO petition_type 을 그대로 보이고, PostgreSQL ERROR 가 없는 열 이름(category)을 직접 말한다. 다음 릴리스가 있었는지와 왜 먼저 적용했는지, 앱의 어느 문장이 그 열을 부르는지는 beyond_data.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 기대 |
|---|---|---|
| 감지 | dbsvr01 PostgreSQL 로그 감시 ERROR 급증(녹화 앞 구간에 이런 줄 없음), 두 WAS 앱 로그 ERROR 급증, websvr01 과 두 Tomcat 접근 로그 5xx | 이벤트, 군집, 인시던트는 기대로만 적는다(합격 조건 아님) |
| 피해 판정 | 러너: 상주 부하 접수번호 조회 비정상 비율(설계 약 1.0, 문턱 0.5) | 평시 창별 최대 약 0.087(없는 번호 1%) |
| RCA | dbsvr01 auth.log 운영자 ALTER TABLE 줄과 같은 분부터의 없는 열 ERROR, 실패가 조회와 신청 두 경로이고(미끼 WAS 재시작 순간의 몇 줄 제외) DB 자원은 평시 | §7 |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

평시 값은 2026-12-09 KST(04:2x) 119 조회(읽기 전용, 날짜 분할과 시각 범위를 건 질의, 119 자료는 11-30 부터). 날짜별 수치는 하루 전부인 날(12-01~12-08)만 센다.

| 단계 | 읽는 곳(표, 칸, 대상) | 평시 | 장애 때(설계 예상, 첫 실행에서 확인) |
|---|---|---|---|
| 1. 사용자 피해 | `lucida_logs_local`, `event_source=log_monitor`, websvr01 접근 로그 감시 `d4394f56-...`(ERROR = 5xx 줄) | 8일 12줄(12-08 한 묶음) | 503 줄이 cleanup 까지 이어지고 대부분의 경로가 GET /petition/api/petitions/CP<8자리>, POST /petition/api/petitions(미끼 WAS 재시작 순간의 몇 줄 제외) |
| 2. 어느 WAS 인가 | 같은 표, 두 WAS 의 Tomcat 접근 로그 감시 `86fc8dcd-...`, `0c4c7c2b-...`, 앱 로그 감시 `d2063720-...`, `c97d51e4-...` | 앱 로그 ERROR 0(wassvr02 WARN 날마다 1~3 은 야간 배치 느린 요청), Tomcat 접근 로그 5xx 0, catalina.out 0 | 두 WAS 모두 같은 때 'database access failed' ERROR 와 조회, 신청 경로 503 |
| 3. 왜 실패하나 | 두 WAS 앱 ERROR 줄 본문 | 없음 | 원인 문구가 'column p.category does not exist' 또는 'column "category" of relation "petition" does not exist': 연결 문제가 아니라 DB 가 문장을 없는 열로 거절 |
| 4. DB 쪽에서 무엇이 보이나 | dbsvr01 PostgreSQL 로그 감시 `0fb375aa-...`(ERROR) | 8일 0줄 | 같은 분부터 petition_app@petition ERROR 없는 열 줄이 조회와 신청 속도(초당 몇 건)로 |
| 5. 누가 무엇을 바꿨나 | dbsvr01 auth.log 감시 `fb2b26aa-...`(WARN, 'COMMAND=') | sudo COMMAND 줄 KST 날짜별 12-01~12-08: 16, 12, 10, 14, 10, 10, 16, 22. psql 줄은 30일에 12-08 의 5 뿐(둘은 -c 로 읽기 전용 조회 문장이 보이고 셋은 문장이 표준 입력이라 119 에 내용 없음), 보이는 문장에 ALTER, RENAME 0. 날마다 흔들리므로 정답지는 녹화 앞 구간 대비로 적었다 | 운영자 sysop(TTY 있음, USER=postgres)의 psql -c "ALTER TABLE petition RENAME COLUMN category TO petition_type" 한 줄이 첫 ERROR 직전 |
| 6. DB 가 멀쩡한가 | `process_snapshot`(dbsvr01, name postgres), `host_connections`(dbsvr01, local_port 5432, remote_addr), VM `sms.cpu.utilization`(대상 `1b3e4ab0-...`), `/pgdata` 사용률 | 5432 연결 192.168.131.21 과 .22 에서 표본마다 5(1시간 120 표본), CPU 24시간 중앙 약 0.95%, 최대 약 29%(야간 배치)(옛 평시). 새 평시(12-09 14:40~16:15 KST) CPU 중앙 약 29%, postgres 표본당 약 16개, 5432 연결 WAS 별 약 5(§0) | 녹화 앞 구간 대역 안: pid 같음, 연결 수 같음, CPU 평시 대역, /pgdata 평시. FATAL 없음 |
| 7. 다른 원인 배제 | 두 WAS 와 websvr01 auth.log 감시, 접근 로그의 다른 경로, `sms.server.icmp_status` | 평시 | WAS, 웹 쪽 운영자 줄은 미끼(설정 재적용, WAR 재배포)일 수 있으나 오류 문구가 DB 의 없는 열이고 두 WAS 가 같은 때 실패한다. 목록, 검색, 처리, 통계 경로는 5xx 가 이어지지 않는다 |

조회 예(평시 dbsvr01 쪽 5432 연결, 2026-12-09 04:28 KST):
```
SELECT remote_addr, state, count() rows, uniqExact(timestamp) snaps
FROM lucida.host_connections WHERE timestamp > now() - INTERVAL 1 HOUR
  AND target_id='ef2e9ef9-936c-4a8e-afc8-b4e1a19b715d' AND local_port=5432 GROUP BY 1,2
→ 192.168.131.22 ESTABLISHED 600 120 / 192.168.131.21 ESTABLISHED 600 120
```
조회 예(dbsvr01 auth.log 감시 30일, 날짜별): `countIf(body LIKE '%COMMAND=%')`, `countIf(body LIKE '%psql%')`, `countIf(body ILIKE '%ALTER%' OR body ILIKE '%RENAME%')` → 위 5단계 값, ALTER/RENAME 0. 로그 감시 8일 날짜별 집계(PostgreSQL, 두 앱 로그, 두 catalina.out, 세 접근 로그) → 위 1, 2, 4단계 값.

핵심 증거가 표본 데이터가 아니다: 로그 감시는 패턴에 맞는 줄 전수, 연결과 프로세스는 30초, 60초 전체 표본이다. 트레이스, APM, DPM 은 이 도메인에 없다.

## 8. 감별

### 8-1. 같은 증상의 다른 원인과 가르기

| 비교 | 공통 | 가르는 관측 |
|---|---|---|
| F36-R(같은 원본, 같은 기전, 정식) | 열 이름 변경이 코드보다 먼저, 옛 코드가 없는 열에 접근 | F36-R 은 쿠버네티스 도메인의 MySQL 1054, DDL 이 관측에 없고 서비스 사이 전파(order 502)가 있다. F90-R 은 운영자 sudo 줄이 DDL 을 보이고, SMS 로그 감시 줄로만 보인다 |
| F81-R(같은 S 포털, 같은 접수번호 조회 경로, 운영자 psql 색인 삭제) | dbsvr01 운영자 psql 줄 뒤 조회 경로 피해 | F81-R 은 DB CPU 100%, 풀 고갈, 느린 요청 WARN, 모든 경로 5xx. F90-R 은 DB 한가, 조회가 즉시 503, 다른 경로는 정상, 오류가 없는 열 |
| F88-R(같은 S 포털, 운영자 psql 시퀀스 되돌림) | dbsvr01 운영자 psql 줄 뒤 일부 경로만 즉시 503, DB 평시 | F88-R 은 신청과 담당자 처리(쓰기)가 기본 키 중복으로 실패하고 조회는 된다. F90-R 은 조회와 신청이 없는 열로 실패하고 담당자 처리는 된다 |
| F87-R(같은 S 포털, 운영자 pg_hba 축소) | dbsvr01 운영자 변경, DB 쪽 거절이 서버 로그에 | F87-R 은 wassvr02 연결만 인증 단계 FATAL, 모든 경로가 그 WAS 에서 실패. F90-R 은 두 WAS 모두 연결되고 열을 부르는 문장만 ERROR |
| F84-R(같은 S 포털, WAS 앱 설정 5433) | 포털 5xx, 운영자 줄 | F84-R 은 운영자 줄이 두 WAS 에, 오류가 TCP 거부, 모든 DB 경로 실패. F90-R 은 운영자 줄이 dbsvr01 에, 두 경로만 |
| 미끼 WAR 재배포(U7) | WAS 쪽 운영자 줄, Tomcat 재시작 | 재배포는 한 WAS 에서 몇 초 503 뒤 정상이고 오류 문구가 없다. F90-R 은 두 WAS 가 같은 때 같은 문구로 cleanup 까지 실패하고, 첫 오류 직전 운영자 줄은 dbsvr01 의 DDL 이다 |

### 8-2. 정답지 감별(must_support, must_rule_out, contrast_with)

정답지 `scenario-metadata.json` F90-R 에 적었다. must_rule_out 여섯: DB 다운이나 연결, 인증 거부 아님, 색인 삭제나 느린 질의 아님, 표 잠금 대기 아님, 디스크 가득이나 키 생성기 어긋남(쓰기 실패) 아님, WAS 배포나 앱 설정 변경(미끼 포함) 아님, 부하 급증 아님. contrast_with: F36-R, F81-R, F88-R, F87-R, F84-R.

**근거 칸 정정(2026-12-09, 사용자 결정, 스킬 `references/files-and-checks.md` 의 "정답지 근거 항목 쓰기")**: 정답지의 근거 칸(must_support, must_rule_out, distinguishing_evidence, user_impact, 원인의 관측 도달 경로)에서 숫자, 상태코드 글자, 정확한 순서와 시각을 녹화마다 확인할 수 있는 방향과 문턱으로 바꿨다. 상태코드는 5xx 로, '직전', '같은 초', '같은 분', '같은 때' 는 빼거나 '장애 시작 무렵', '장애 동안' 으로, 주입이 덜어 내거나 더하는 자원의 '평시와 같다' 는 '포화되지 않는다, 바닥나지 않는다, 오르지 않는다(내려갈 수 있다)' 로, 부하기 원천(초당 실패 건수, 실패 비율)은 119 에 없어 근거에서 뺐다. db01, dbsvr01, WAS CPU 절대값은 평시 부하를 올리는 작업이 진행 중이라 근거에 쓰지 않는다. 뺀 설계 수치는 이 시트의 다른 절과 정답지 story_ko.design_notes 마지막 항목에 기록으로 남는다. 이 시나리오에서 뺀 것: 503, 실패 '몇 ms', 'DB 자원 녹화 앞 구간 대역 안'. 119 에 줄을 보낸 실측이 없는 감시(아래 §9-4 7번)의 '없다' 근거(PostgreSQL 로그 FATAL 없음, 앱 로그 느린 요청 WARN 이 늘지 않음, 'Pool empty' 없음)는 뺐다. 2차 평가 반영: /pgdata 는 '가득 참 근처로 가지 않는다' 로, 같은 도메인 미끼 후보가 0개라 '미끼 WAS 재시작 순간 제외' 문구를 뺐다. 3차 정정: must_support 5번에 'ALTER 가 잠금을 기다린 짧은 순간은 뺀다' 를 더했다(실행기 ALTER 에 lock_timeout 없음). 같은 감시의 '녹화 앞 구간에는 이 꼴이 없다' 는 '생긴다' 와 묶어 '전달이 확인되면' 조건으로만 정답지에 남겼다(2차 평가 반영).

### 8-3. 미끼와 "운영자 변경 줄 = 정답" 지름길

러너 미끼(U7)는 웹 서버 설정 재적용과 WAS WAR 재배포라 WAS, 웹 쪽 운영자 줄과 재배포가 섞일 수 있다. 원본 Onfido 처럼 "배포가 보이니 배포가 범인" 으로 읽히기 쉬운 꼴이다(실제로는 코드가 아니라 스키마가 먼저 갔다). 정답은 dbsvr01 의 DDL 줄이고, 가르는 근거는 오류 문구가 PostgreSQL 의 없는 열이고 그 ERROR 가 dbsvr01 서버 로그에서 DDL 줄 뒤에만 나오며, 두 WAS 가 같은 때 같은 꼴로 실패한다는 것이다. 정답지에 미끼 이름을 적지 않고 "앞선 운영자 줄의 자리와 오류 문구" 로 가르게 썼다.

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유: 문장이 부르는 열이 없다

- 조회 SELECT 와 신청 INSERT 는 category 를 이름으로 부른다. 이름이 바뀐 뒤 PostgreSQL 은 문장을 해석하는 단계에서 거절한다(PgJDBC 의 서버 쪽 준비된 문장도 DDL 뒤 다시 계획되며 같은 오류). 거절은 즉시이고 풀 연결을 붙잡지 않는다.
- 조회는 행이 없는 번호도 같은 SELECT 라 모두 실패한다. 그래서 조회 비정상 비율은 1.0 이 된다(평시는 없는 번호 1% 의 404).
- "별도 작업이 CPU 를 쓴다" 꼴이 아니라 "문장이 즉시 거절된다" 꼴이라 테스트베드가 한가해도 피해가 난다. 다만 한밤에는 피해의 양이 작아 preflight 가 분당 조회 60 미만이면 거절한다(요청 가운데 조회 몫 23~30% 로 상주 부하 약 3.3~4.3 rps 미만, 옛 평시. 2026-12-09 새 평시에는 저점에도 조회가 분당 약 360 이라 이 하한은 부하가 끊겼을 때만 막는다, §0).
- 피해 몫: 여정의 38%(조회 30, 신청 8). 503 은 로그인 상태를 바꾸지 않고(부하기는 401 에만 로그인을 다시 한다) 조회는 로그인이 필요 없어 가상 사용자가 조회와 신청을 계속 보낸다.
- 나머지 경로는 평시라 DB 와 풀의 부담이 오히려 줄어든다(실패한 문장은 ms).

### 9-2. 러너 필수 중단 조건(entry_status 0)에 걸리지 않는 이유

- entry_status 는 부하기의 마지막 민원 신청 상태다. 열 이름이 바뀐 동안 신청은 몇 ms 안에 503 이다. 0(응답 없음, 10초 시간 초과)이 되려면 요청이 10초 넘게 붙잡혀야 하는데 거절이 즉시이고 풀, 연결, DB 자원이 평시라 생기지 않는다.
- 운영자의 ALTER TABLE 은 순간 ACCESS EXCLUSIVE 를 잡는다. 평시 문장은 ms 라 기다림이 ms 단위다. 오래 열린 트랜잭션 뒤에 줄을 서면 표 전체가 멈춰(다른 장애, F60, F66 꼴) 필수 중단에 닿을 수 있으므로 preflight 가 30초 넘게 열린 트랜잭션이 있으면 거절한다(야간 보관 배치의 묶음 트랜잭션과 겹치지 않게 녹화 시각도 KST 02~05시를 피한다).

### 9-3. 판정과 강도

- 강도: 계약 하나(표 petition, 열 category → petition_type, 분당 조회 60 이상, 30초 넘게 열린 트랜잭션 없음), 10분 유지(min_hold 10m, settle 60s, timeout 15m, max_injection_duration 20m). 강도 찾기 사다리 없음.
- 성공: `lookup_nonok_rate`(loadgen.read_step_status_rate, 읽기 단계 lookup) ≥ 0.5, 3틱. 설계 예상 1.0.
- 배제: achieved_rps < 2.0(2틱), 중단: entry_status = 0(2틱), 회복: target_health 200, entry_status 200, submit_nonok_rate < 0.1, lookup_nonok_rate < 0.1(2틱).
- 모의(scratchpad `f90r/sim.py`, 결과 `sim.out`, 30초 창 조회 수 포아송(rps x 몫 x 30), 장애 중 실패 확률 1.0, 평시 0.01). 가정: rps 는 HTTP 요청 수이고 여정 하나가 요청 여럿(로그인, 함 조회 뒤 처리 등)을 내므로 요청 가운데 조회 몫은 여정 몫 30% 보다 작은 약 23~26% 다(평가 실측). 모의는 보수 쪽 23% 와 여정 몫 30% 둘로 돌렸다. 23% 일 때: 저점 5rps 에서 창당 평균 약 34.5건, 장애 중 빈 창과 문턱 아래 창 0(2만 창), 평시 창이 성공 문턱 0.5 를 넘는 확률 0, 평시 창이 회복 문턱 0.1 을 넘는 확률 0.0014(30% 일 때 45건, 0.0001). 그 위 rps 는 두 몫 모두 0. 모의는 평시의 튐(1분짜리 몰림 등)을 빼고 고정 흐름만 넣었으므로 실제 문턱 밖 창의 확률은 모의보다 클 수 있다. 다만 성공 판정은 실패 확률 1.0 이라 튐의 영향을 받지 않고, 회복 판정은 2틱 연속이라 0.0014 의 창 하나는 회복을 15초 늦출 뿐이다.
- 녹화 시각: KST 02~05시(야간 보관 배치, 백업)를 피한다. 새 평시(2026-12-09)에는 preflight 의 분당 조회 60 이 그 시간을 거절하지 않으므로 녹화 대기 큐 note 의 시각 조건이 지키고, 긴 트랜잭션 검사가 배치의 긴 트랜잭션과 겹치는 것만 막는다(§0).

### 9-4. 첫 실행 확인 항목 (아직 실측 없음)

1. dbsvr01 auth.log 감시의 운영자 줄 꼴(sudo 가 따옴표를 어떻게 적는지, 문장이 그대로 보이는지).
2. dbsvr01 PostgreSQL 로그 감시에 없는 열 ERROR 가 조회와 신청마다 한 줄 오는가(HINT, STATEMENT 줄은 ERROR 낱말이 없어 감시에 안 맞는다). 'LOG: statement: ALTER TABLE ...' 줄이 감시에 오지 않는가. 이 감시(postgresql-dbsvr01, `0fb375aa-...`)는 119 에서 11-01 이후 줄이 0건이라(같은 서버 auth.log, syslog 감시는 들어옴) 지금 판에서 줄을 보내는지 실증된 적이 없다(평가 권고). 원인 추적 길은 두 WAS 앱 로그 감시의 ERROR 줄(`ApiExceptionHandler.java:25` 가 없는 열 문구를 담음)로도 이어진다. **검증 때 0fb375aa 줄이 안 오면 정답지 accept 의 0fb375aa 와 must_support 2번을 사람이 다시 본다.**
3. 두 WAS 앱 ERROR 줄의 문구와 여러 줄 예외(스택 추적의 'Exception' 줄)가 감시 줄을 몇 줄씩 만드는가.
4. 접근 로그 503 이 대부분 조회와 신청 경로인가, 미끼 WAS 재시작 순간의 다른 5xx 가 있는가, 조회 비정상 비율이 1.0 근처이고 목록, 검색, 처리, 통계가 200 인가.
5. cleanup 뒤 다음 조회부터 200 인가(PgJDBC 준비된 문장이 이름을 되돌린 뒤 다시 계획되는지).
6. ALTER 가 바로 끝났는가: dbsvr01 서버 로그(로컬)의 'LOG: statement: ALTER TABLE petition RENAME COLUMN ...' 시각과 첫 없는 열 ERROR 시각의 차이. 실행기 ALTER 에 lock_timeout 이 없어, preflight 뒤 틈에 긴 읽기가 끼면 이름 바꾸기가 그 뒤에 줄을 서 표 전체가 멈출 수 있다(평가 권고, 실행기 코드는 그대로 둠). 차이가 몇 초를 넘으면 사람이 본다.
7. 119 전달 확인: 위 2번의 PostgreSQL 로그 감시와 함께 두 WAS Tomcat 접근 로그 감시(`86fc8dcd-5b23-4ece-8c0c-8bfcada414e0`, `0c4c7c2b-506a-4c1a-9368-23dc40e18120`), wassvr01 앱 로그 감시(`d2063720-6a36-4452-b3d5-64a2d2167207`)도 11-30 뒤 119 에 0줄이다(2026-12-09 재조회, `lucida_logs_local` 의 `event_source='log_monitor'` 를 서버 대상 번호와 파일 경로로 셈)(wassvr02 앱 로그 감시는 WARN 이 온다). 정답지 must_support 2, 3, 4번이 이 감시가 줄을 '남긴다' 를 근거로 쓰므로 **첫 실행에서 전달을 확인한다**. 이 감시들의 '없다'(FATAL 없음, 느린 요청 WARN 이 늘지 않음, 'Pool empty' 없음)는 근거에서 뺐다. 같은 감시의 '녹화 앞 구간에는 이 꼴이 없다' 는 '생긴다' 와 묶어 '전달이 확인되면' 조건으로만 정답지에 남겼다(2차 평가 반영).

첫 녹화 결과(2026-12-23, F90-R-run-044b7d5e, 검증 `~/dev/testbed-ops/verifications/2026-12-23-0902-F90-R-run-044b7d5e.md`, 정식 승격 때 기록): 1번 운영자 sudo 줄은 `COMMAND=/usr/bin/psql -X -d petition -c 'ALTER TABLE petition RENAME COLUMN category TO petition_type'`(작은따옴표, `USER=postgres`, TTY 있음)로 와서 §1, 정답지 description 과 injection_summary, 실행 매트릭스 행의 큰따옴표 표기를 작은따옴표로 맞췄다. 2번 없는 열 ERROR 는 조회와 신청마다 한 줄, HINT, STATEMENT, LOG 줄은 오지 않았다. 3번 실패 하나에 앱 로그 감시 줄 3줄. 4번 5xx 는 모두 조회와 신청 두 경로의 503, 미끼 0건. 5번 되돌린 뒤 다음 요청부터 200. 6번 sudo ALTER 줄 뒤 첫 없는 열 ERROR 까지 약 0.14초(서버 로컬 LOG 줄과는 대조하지 않음). 7번 감시 넷(0fb375aa, 86fc8dcd, 0c4c7c2b, d2063720)이 모두 119 에 줄을 보내 정답지 must_support 2, 3, 4 와 distinguishing_evidence 의 '첫 실행에서 전달을 확인한다' 조건을 뺐다(범인과 인과는 그대로, 장부 §6).

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(Onfido 2024-10-18, 공식 상태 페이지 사후 보고)와 요소별 대응표, 기전 동일(스키마 변경이 그것을 기대하는 코드보다 먼저 적용되어 옛 코드가 없는 열에 접근), 증상 성격 차이(인스턴스 일부 → 경로 일부)는 §2 (§2)
- [x] 장부 갱신(§4-1 행, §6 기록), 묶음 L 9→10(7%), 정답 위치 DB 테이블(민원) 1→2, 결제 경로 14(10%) 무관, 서비스 민원 15, 고른 이유, 20% 상한 아래, 단순 규칙 판정 통과 (§3)
- [x] 근본 원인 위치: `civil-petition/db/schema.sql:30`(열), `PetitionRepository.java:48-52`, `:29-36`(그 열을 부르는 문장), 계약 `vmdb_lock_executor.py:83-92` (§4)
- [x] 근본 원인의 흔적이 119 에서 조회됨: auth.log 감시의 운영자 sudo 줄 평시 꼴(KST 날짜별 10~22줄, 보이는 문장에 ALTER, RENAME 0, 정답지는 녹화 앞 구간 대비), PostgreSQL 로그 감시(평시 0줄, ERROR 패턴), 앱 로그 감시(ERROR 평시 0) (§7)
- [x] 핵심 증거가 표본 데이터(트레이스, APM)에만 있지 않다: 이 도메인은 트레이스, APM 이 없고 증거는 로그 감시 전수 (§7)
- [x] 계기 흔적: auth.log 감시의 운영자 ALTER TABLE 줄(표, 옛 이름, 새 이름). 인공 지연 없음 (§7)
- [x] 정답이 관제 데이터로 낼 수 있는 결론(없는 열 이름과 변경 줄이 직접 말함), 코드 설계 결함 추론 불필요 (§5)
- [x] 정답지 세 칸이 원칙 6대로(근본 dbsvr01 민원 표 열 이름, 계기 비움, 부분 두 WAS 와 websvr01) (§5)
- [x] 감지, 피해 판정, RCA 증거 각각 (§6)
- [x] 주입 도구가 데이터에 시나리오 id 를 남기지 않음: 운영자 줄은 표와 열 이름뿐이고 새 이름 petition_type 은 금지 낱말 검사를 통과한 업무 말이다. 실행기 배관 줄은 첫 rsyslog 규칙이 거른다(S 흔적 표 §4-1). 실행기 상태 파일 이름 `col-petition-category` 는 중립이고 119 로 가지 않는다. run 입력에 F90 낱말이 없음을 시험이 본다
- [x] 피해 계산(§9-1)과 필수 중단 조건 회피(§9-2), 모의(§9-3)

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

- S 는 DB 안의 스키마(표의 열 목록)를 수집하지 않는다(DPM 없음). 열 이름이 바뀌었다는 사실은 운영자 줄과 거절 문구로만 추론된다.
- change-detect 는 DB 안 변경(DDL)을 원천으로 갖지 않는다. ALTER TABLE 은 change-detect 이벤트로 서지 않고 auth.log 감시 줄로만 선다. 서버 로그의 'LOG: statement:' DDL 줄은 감시 패턴(ERROR, FATAL, PANIC, WARNING) 밖이다.
- 없는 열 ERROR 가 "스키마 불일치" 범주로 이벤트화되는지는 제품 쪽 관찰이다.

## 12. 이번에 바꾼 공용 부분

- `vmdb_lock_executor.py`: 계약 `CONTRACTS["F90-R"]`, 새 모드 `column-rename`(파라미터 검사 `check_column_rename`, 운영자 경로 호출), 기존 모드와 파라미터는 그대로.
- `vmdb_executor_common.py`: `RENAME_COLUMNS`, `RENAME_INDEXES`, `COLUMN_PROBE_SECONDS`, `LONG_XACT_SECONDS`, `column_name`, `COLUMN_BODY` 를 끝에 더함(기존 본체는 그대로). 상태 파일 없이 카탈로그(pg_attribute)에서 상태를 읽어, 장애 중 재부팅으로 가드 파일이 지워져도 cleanup 이 이름을 되돌린다(F89-R 의 ROLE_BODY 와 같은 꼴).
- 시험 `tests/vm_sandbox.py`: 가짜 psql 이 열 상태 질의, RENAME COLUMN, 긴 트랜잭션 질의에 답하게 함(기존 답은 그대로). `test_ready_profile_executors.py` `SmsVmExecutorTests` 에 시험 셋: 거절 셋(한가한 시간, 긴 트랜잭션, 열 상태 어긋남)과 운영자 경로 run, cleanup, root 되돌림, 가드 되돌림; cleanup 네 경우(재부팅으로 가드 파일이 지워진 뒤, 사람이 먼저 되돌린 뒤 가드 발동, 낡은 가드 파일이 남은 채 preflight, 카탈로그를 못 읽을 때 가드 유지); 파라미터 거절과 run 입력에 시나리오 id 없음.
- 러너 코드 변경 없음(기존 관측 쿼리 재사용).

## 13. 검사 기록

`files-and-checks.md` 의 검사 5개(전용 워크트리, 2026-12-08):

- `python3 -m unittest discover -s scripts/scenarios/tests -q`: 1072 통과(2차. 1차는 1071 통과 1 실패: 새 모드 설명 단락을 실행기 머리 주석에 넣어 F81-R 정답지 코드 위치 `vmdb_lock_executor.py:34-43` 이 밀렸다. 기존 항목을 고치지 않고 그 단락을 빼 줄 번호를 되돌렸다. 새 모드 설명은 `check_column_rename` 위 주석과 `vmdb_executor_common.py` COLUMN_BODY 위 주석에 있다)
- `bash scripts/scenarios/test-scenarios.sh`: 통과
- `python3 scripts/scenarios/generate-manifests.py --check`: 158 통과
- `python3 scripts/scenarios/compile-plan.py --scenario f90-r-petition-sms-category-column-renamed-ahead-of-release`: 통과(live_allowed)
- 러너 `uv run pytest tests -q`(옆 폴더 testbed-services 교차 검사 포함): 838 통과, 건너뜀 0

평가 권고 5개 반영 뒤(postgresql-dbsvr01 감시 실증 없음 주의와 사람 재검토 조건, wassvr02 WARN 1~3, 조회 몫 23~30% 모의, ALTER 즉시 완료 확인 항목, profiles.json 들여쓰기, 실행기 동작 코드는 그대로) 다시 돌린 검사 5개: unittest 1072 통과, test-scenarios.sh 통과, generate-manifests --check 158 통과, compile-plan live_allowed, 러너 pytest 838 통과(건너뜀 0).

## 14. 잠금 대기 cleanup 결함 수정 (2026-12-10, 사용자 결정, 실행기 동작 변경)

- 결함(감사 `audit-lockwait` 2026-12-10, 평가 13a 첫 차단 항목): 운영자 줄 `sudo -u postgres psql -X -d petition -c "ALTER TABLE petition RENAME COLUMN category TO petition_type"` 에는 lock_timeout 이 없다. 앞선 트랜잭션이 표를 쥐고 있으면 이 문장이 ACCESS EXCLUSIVE 를 기다린다. 그동안 run 이 끝나면(운영자 세션 300초 제한, abort, 클라이언트 끊김) 서버 쪽 백엔드는 계속 기다린다(client_connection_check_interval 0). 옛 state 는 카탈로그(pg_attribute)만 보아 "아직 안 바뀜" 으로 읽었다. 그래서 cleanup 이 아무것도 되돌리지 않고 가드를 풀었다. 앞 트랜잭션이 끝나면 기다리던 문장이 커밋돼 가드도 실행 기록도 없는 장애가 남았다.
- 고친 동작(실행기 동작 변경, F92-R 과 F86-R 의 방식): `vmdb_executor_common.py` 끝의 공용 도우미 `OP_DDL_WAIT_FUNCTIONS` 를 이 모드 본체 앞에 붙이고 본체가 운영자 문장을 `op_ddls` 에 적는다(`ALTER TABLE petition RENAME COLUMN category TO petition_type`).
  - state: pg_stat_activity 에 그 문장을 그대로 실행 중이거나 잠금을 기다리는 다른 클라이언트 백엔드(state active)가 있으면 ours 로 답한다(못 읽어도 ours). 그래서 그동안 preflight 와 run 은 거절하고, cleanup 은 가드를 풀지 않고, recovery 는 기다린다.
  - 되돌리기: cleanup 의 root 되돌리기(remove, 재부팅 뒤 정리도 같은 길)와 가드 되돌리기 파일이 모두 먼저 그 백엔드를 pg_terminate_backend 로 끝내고, 0.5초 간격으로 최대 10초 동안 없어진 것을 본 뒤에 카탈로그를 읽고 고친다. 끝난 대기는 되감겨 아무것도 커밋되지 않는다. 10초 뒤에도 남으면 되돌리기가 실패하고(가드 되돌리기도 멈춘다) 가드는 걸린 채로 남는다.
  - 상태 파일이 없는 모드라 지울 파일은 없다.
  - 운영자 되돌리기 줄(hold): 대기 중에는 카탈로그가 설치 그대로라 운영자가 칠 줄이 없다. 운영자 로그인 없이 root 가 끝낸다. 그래서 대기로 끝난 run 의 cleanup 에는 새 운영자 흔적이 없다.
  - preflight 의 긴 트랜잭션 검사: 클라이언트 백엔드만 센다(backend_type = 'client backend', 반 랩어라운드 autovacuum 은 §15 에서 다시 셈). autovacuum 은 ACCESS EXCLUSIVE 요청이 오면 스스로 물러나므로(반 랩어라운드 제외) 막을 대상이 아니고, 로컬에서 98초 autovacuum 이 F90-R 을 헛거절했다(감사 덧붙임 1). 검사 위치는 탐침 뒤 맨 끝으로 옮겨 검사와 운영자 줄 사이 틈을 줄였다(탐침 15초 만큼).
- lock_timeout 판단: 두지 않는다. (1) 원본 사례의 운영자는 lock_timeout 없이 문장을 쳤고 설치 기본도 0 이다(원칙 1). (2) 두면 운영자 sudo 줄(auth.log COMMAND=, 원인 흔적, 원칙 4)이 `-c SET lock_timeout ... -c ALTER TABLE petition RENAME COLUMN category TO petition_type` 로 바뀌어 정답지 근거 칸, story_ko, 시트 §7 의 운영자 줄 서술을 모두 다시 써야 하고, 기다림이 문턱을 넘으면 "canceling statement due to lock timeout" ERROR 라는 다른 흔적이 생긴다. (3) 남는 빈틈(대기가 세션보다 오래감)은 위 state 와 되돌리기가 막는다. 대신 대기가 300초보다 짧게 끝나면 그동안의 줄 선 멈춤이 장애 앞에 붙어 녹화되는 것은 그대로다(녹화 시각 조건과 검사 위치로 줄인다, 큐 note). 정답지와 운영자 줄을 바꾸지 않으므로 정답지 근거 칸은 고치지 않았다.
- 시험: 저장소 `tests/test_ready_profile_executors.py` `SmsVmExecutorTests.test_s_column_rename_waiting_for_its_lock_is_ended_by_every_take_back`(DDL 대기 중 다섯 경우: 운영자 세션 시간 제한으로 run 실패와 자기 cleanup, abort 뒤 러너 cleanup, 가드 발동, pg_terminate_backend 뒤에도 남는 백엔드로 cleanup 실패와 가드 유지, 대기 중 재부팅), `test_long_transaction_preflights_leave_autovacuum_out`, `test_operator_ddl_take_back_lines_and_names`. `tests/vm_sandbox.py` 의 가짜 psql 이 ddl-blocker 가 있으면 운영자 문장을 클라이언트보다 오래 사는 따로 세션의 백엔드로 기다리게 한다. 기존 정상, 재부팅 뒤, 가드 발동, 낡은 상태 파일 시험은 그대로 통과.
- 재현(실제 PostgreSQL 16.14 docker, 민원 10만 행 시드, 감사 하네스 순서): 고친 실행기 노드 프로그램으로 "arm, 표를 쥔 트랜잭션 40초, 운영자 줄, 운영자 psql SIGHUP" 뒤 cleanup 과 가드 되돌리기를 각각 돌렸다. 두 경우 모두 state ours, 되돌리기가 대기 백엔드를 끝냄, 앞 트랜잭션이 끝난 뒤에도 열 이름 `1|0`(category), 대기 백엔드 없음. 같은 하네스로 정상 경로(운영자 줄, hold 의 운영자 되돌리기, finish 뒤 default), 30초 넘게 열린 클라이언트 트랜잭션의 preflight 거절, 42초째 트랜잭션을 연 autovacuum 이 있는 채로 arm 통과도 확인했다(결과 파일은 리뷰 자료의 임시 경로에 있고 저장소에는 넣지 않는다).
- hold 는 이 수정에서 풀지 않는다(리뷰와 배포 뒤 지휘 세션).

## 15. 리뷰 fix05 권고 반영 (2026-12-11, tb-master 지시, 실행기 동작 변경)

- 대기 문장 판정 범위: `op_ddl_where` 에 `datname = current_database()` 를 더했다. 다른 DB 에서 같은 글자의 문장이 돌아도 세거나 끝내지 않는다.
- preflight 순서: 본체 check 가 `SELECT 1` 바로 뒤에 `op_ddl_refuse_waiting` 을 부른다. 이 변경의 문장이 아직 잠금을 기다리면 "the change is ours: N statements of it still wait for their lock" 로 곧바로 거절한다. 전에는 그 뒤의 읽기(열 상태, 조회 수)가 대기 중인 ACCESS EXCLUSIVE 요청 뒤에 줄을 서 실행기 호출 상한까지 멈출 수 있었다(리뷰 fix05 실 DB 재현). pg_stat_activity 를 못 읽으면 "cannot read pg_stat_activity" 로 거절한다.
- 긴 트랜잭션 검사 강화(탐침 뒤 맨 끝, 그대로): (1) 반 랩어라운드 autovacuum 은 다시 센다. 보통 autovacuum 과 달리 ACCESS EXCLUSIVE 요청에도 물러나지 않기 때문이다. (2) 30초가 안 됐어도 5초 넘게 열린 트랜잭션이 이 변경이 잠글 표(petition)의 잠금을 쥐고 있으면 거절한다("N sessions have held a lock on the change's tables for more than 5 s", 문턱은 `OP_DDL_HOLD_SECONDS`, 기본 5). PostgreSQL 16 은 잠금을 얻은 시각을 주지 않아 트랜잭션이 열린 시간으로 잰다(거절이 늘어나는 쪽이라 안전하다). 평시에 걸리지 않는다는 근거는 설계치다: 앱의 트랜잭션은 1초 안에 끝난다(가장 긴 온라인 문장인 구절 검색이 p95 약 0.15초). 119 로는 실측할 수 없다(PostgreSQL 로그 감시는 ERROR, FATAL 만 보내고 DPM 지표는 커머스 DB 것뿐, 리뷰 fix05b). 헛거절이 나도 주입 전 거절이라 장애는 생기지 않는다. 이 개수를 psql 이 못 읽으면 1 로 세어 거절한다(fail closed, 리뷰 fix05b). 검사와 운영자 줄 사이에 운영자 문장이 기다리게 될 가능성을 줄이는 코드 몫이다(운영자 줄은 그대로).
- `op_ddl_end`: 기다림이 끝난 뒤 한 번 더 본다. `OP_DDL_END_SECONDS` 0 이면 기다리지 않고 terminate 뒤 바로 확인한다(대기 문장이 없으면 성공).
- 시작 시각: controller 에 `start_not_before_kst` 05:00, `start_not_after_kst` 23:39 를 넣었다(운영 메모 4번: 시각 조건은 큐 note 가 아니라 controller 로 강제). 장애 구간(주입 ~ cleanup, max_injection_duration 20분과 run 원격 탐침 여유 1분)이 05:00 ~ 24:00 안에 든다. 그래서 운영자 ALTER 가 01:10 통계 배치, 02:20 ~ 05:00 보관 배치, 03:30 백업 뒤에 줄 서지 않는다(F97-R 과 같은 창). 실행기는 그 밖의 preflight 와 run 을 거절한다. 러너는 예상 주입 시각이 상한을 넘으면 평시를 시작하지 않고, 하한보다 이르면 1시간 안쪽은 미루고 그보다 멀면 멈춘다.
- 남는 위험(운영자 줄을 바꾸지 않고는 코드로 더 줄이지 못함, 첫 실행에서 본다):
  - 대기 중 앱 요청 지연: 운영자 문장이 잠금을 기다리는 동안 그 표의 다른 문장이 모두 뒤에 줄을 선다(리뷰 재현: 대기 5 ~ 15초 동안 앱 꼴 조회가 4초 제한에 2 ~ 3건 걸림). 위 검사로 기다릴 일을 줄였고, 대기가 길어 운영자 세션이 끝나면 cleanup 이 문장을 끝내고 아무것도 남기지 않는다. 그 실행은 실패(ABORTED)로 끝나 녹화로 쓰이지 않는다.
- 정답지 근거 칸은 바꾸지 않았다(운영자 줄, 장애 꼴, 관측 길이 그대로).
- 시험(`SmsVmExecutorTests`): `test_operator_ddl_with_an_unreadable_activity_view_stays_the_change`(못 읽으면 state ours, preflight 거절, cleanup 실패와 가드 유지, 읽히면 회복), `test_operator_ddl_that_lands_between_hold_and_finish_is_taken_back`(hold 뒤 커밋되면 finish 가 root 로 되돌림), `test_s_index_drop_of_a_plain_index_waiting_for_its_lock_is_ended`(제약 아닌 색인의 DROP INDEX 대기와 정상 경로), `test_op_ddl_end_with_no_wait_seconds`, `test_long_transaction_preflights_leave_autovacuum_out`(반 랩어라운드, 5초 잠금 보유 거절 추가), DDL 대기 다섯 경우 시험의 preflight 가 아무 표도 읽지 않고 거절함.
- 실 PostgreSQL 16 재현(2026-12-11 KST, 104 docker, 시드 민원 10만): arm 뒤 표를 쥔 트랜잭션 40초 뒤에서 운영자 문장이 기다리고 클라이언트가 끊긴 상태에서, preflight check 가 읽기 전에 약 0.35초 만에 'the change is ours: 1 statements of it still wait for their lock' 으로 거절했고(전에는 읽기가 대기 뒤에 줄을 섰다), cleanup 이 대기 문장을 끝내 앞 트랜잭션이 끝난 뒤에도 열은 `1|0`(category) 그대로였다. 6초째 petition 을 쥔 트랜잭션(30초 미만)이 있으면 check 가 탐침 뒤 '1 sessions have held a lock on the change's tables for more than 5 s' 로 거절했고, 없으면 통과했다.
