---
title: F87-R 설계 시트, SMS 전용 민원 포털에서 운영자가 DB 서버의 PostgreSQL 접속 허용 규칙을 좁히며 둘째 WAS 를 빠뜨림
status: Draft
owner: project
last_reviewed: 2026-12-08
tags:
  - scenario
  - design
  - operator-change
  - civil-petition-sms
summary: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자 sysop 이 PostgreSQL 접속 허용 규칙(pg_hba.conf)의 앱 계정 줄을 업무망 전체(192.168.131.0/24)에서 앱 서버 한 대 주소(192.168.131.21/32)로 좁히고 PostgreSQL 을 재시작하자, wassvr01 은 다시 붙지만 wassvr02 의 새 연결마다 PostgreSQL 이 FATAL 'no pg_hba.conf entry for host' 로 거부해 포털 요청 절반쯤이 503, 500 으로 실패하는 시나리오(Harness 2024-09-01 재구성)의 설계 근거.
---

# F87-R 설계 시트

- id `F87-R`, slug `f87-r-petition-sms-db-access-rule-omits-second-was`, 도메인 `civil-petition-sms`(SMS 테스트베드)
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드, 녹화 대기 큐에 추가
- 주입 수단: 기존 실행기 `vm.service` 의 기존 동작 `config`(한 파일의 한 줄을 다른 한 줄로, 유닛 재시작)에 첫 계약. 실행기 코드와 기존 동작은 바꾸지 않았다(계약과 설명 주석만 더함). 동반 부하 없음(상주 부하가 피해를 낸다)
- 반복 2(이번 실행 목표: VM 테스트베드 두 도메인 20개, 이번 반복 도메인 `civil-petition-sms`)

## 1. 요약과 비유

SMS 전용 민원 포털은 웹(websvr01), WAS 두 대(wassvr01, wassvr02), DB(dbsvr01) VM 이 한 업무망(192.168.131.0/24)에 있는 전통 3계층이고 SMS 에이전트로만 관제된다(syslog 전달, 라우터, NMS 없음). 두 WAS 의 앱은 같은 계정 `petition_app` 으로 dbsvr01 의 PostgreSQL 16(192.168.131.31:5432)에 붙고, PostgreSQL 은 `/etc/postgresql/16/main/pg_hba.conf` 의 한 줄 `host petition petition_app 192.168.131.0/24 scram-sha-256` 로 그 접속을 받는다. pg_hba.conf 는 기동이나 reload 때 읽히고 이미 열린 연결은 다시 검사하지 않는다.

운영자 sysop 이 이 규칙을 "앱 서버만" 으로 좁힌다. dbsvr01 에서 파일을 백업하고(`sudo cp -p`), 그 줄이 `/24` 대신 `192.168.131.21/32`(wassvr01)를 적은 사본을 만들어(`sudo awk`) 덮어쓰고, `sudo systemctl restart postgresql@16-main` 으로 적용한다(reload 로 충분하지만 재시작한다). 왜 wassvr01 주소만 적었는지는 데이터 밖이다(재구성 가정: 앱 서버를 한 대로 적은 낡은 자산 목록). 재시작이 열린 풀 연결을 모두 끊는다. wassvr01 은 새 줄에 맞아 다시 붙고, wassvr02(192.168.131.22)의 새 연결은 PostgreSQL 이 인증 단계에서 FATAL `no pg_hba.conf entry for host "192.168.131.22", user "petition_app", database "petition"` 로 모두 거부한다. wassvr02 의 DB 를 쓰는 요청은 몇 ms 안에 503(신청과 처리는 500)과 ERROR 를 내고, 웹 서버 균형기는 응답한 503 을 빼지 않아 포털 요청 절반쯤이 실패한다. 약 10분 뒤 운영자가 백업을 되돌리고 다시 재시작하면 돌아온다.

비유: 건물 출입 명부를 "직원만" 으로 정리하면서 두 지점 가운데 한 지점 직원 이름만 옮겨 적고, 경비원이 모두를 한 번 내보냈다가 명부로 다시 들인다. 한 지점 직원은 들어오고 다른 지점 직원은 문 앞에서 "명부에 없음" 으로 돌아간다. 명부를 고친 기록과 거절 기록이 둘 다 경비실에 남는다.

## 2. 원본 사례

- **Harness, 2024-09-01**, 공식 상태 페이지 사고 "Harness cloud builds failing at initialise step for MAC users"(사후 보고 게시 2024-09-17), [https://status.harness.io/incidents/bs6qp18g8l21](https://status.harness.io/incidents/bs6qp18g8l21). 자료 문서 `ref-real-world-incidents.md` M15 에 이미 있다(F72-R 설계 때 더함). 이번에 자료 문서에 더한 것은 없다. 자료 문서가 옮긴 출처 문장:
  - "We tightened a firewall rule for our Mac VM registry that was previously too permissive."
  - "the new rule did not account for the NAT IP address of one of these components". 그 구성 요소는 지속 소켓 연결을 유지해 다시 맺거나 재시작할 때까지 영향을 받지 않아 문제가 바로 드러나지 않음.
  - 영향: 일부 고객의 macOS 호스팅 CI 파이프라인이 초기화 단계에서 실패. 탐지 9월 4일 06:03 UTC 고객 보고, 완화 08:39 UTC 규칙을 다시 만들고 검증. 후속: 필요한 NAT IP 를 넣어 다시 좁히기, 방화벽 제한을 적용할 때 관련 서비스 재시작, 변경 시 연결을 비우고 다시 맺게 하기.
- 웹 조사(2026-12-08, 검색 약 7번): pg_hba.conf 변경으로 앱이 DB 에 못 붙은 공식 사후 보고는 찾지 못했다(벤더 KB, 포럼 글뿐). 그래서 "좁힌 접속 허용 규칙이 정당한 클라이언트 하나를 빠뜨림" 이라는 같은 기전의 공식 사례인 Harness 를 원본으로 둔다.
- **F71-H 의 다른 도메인 R 변형이다.** F71-H(정식, 쇼핑몰)는 같은 원본으로 commerce PostgreSQL pg_hba.conf 를 좁히며 앱 파드 대역(10.244.3.0/24)을 빠뜨려 새 로그인이 'FATAL: no pg_hba.conf entry for host' 로 거절되는 시나리오이고, 묶음 G, 정답 위치 DB 인스턴스, 기전(DB 서버 안 접속 허용 규칙, 인증 단계 FATAL)이 같다. F71 의 R 칸(F71-R, 역할 비밀번호 기한 경과)이 차 있어 새 사례군 번호 F87 을 썼다(F84-R 이 F65 의 R, P 가 차서 새 번호를 쓴 선례). F71-H 와 다른 점: (가) 진입 경로가 Apache 고정 세션 균형기 뒤 WAS 두 대이고 두 클라이언트 가운데 하나만 빠져 요청 절반쯤만 실패한다(F71-H 는 여덟 서비스 모두 빠짐). (나) 관측이 SMS 데이터뿐이다(DPM, KCM, APM 없음). 변경은 운영자 sudo 줄로 보이고 DB 쪽 사건은 PostgreSQL 로그 감시 줄로만 닿는다. (다) 적용이 reload 가 아니라 restart 라 열린 연결이 곧바로 끊겨 피해가 바로 난다(F71-H 는 Hikari 연결 수명에 따라 10분, 30분 두 물결).
- 같은 원본을 쓰는 F72-R(쿠버네티스 노드 방화벽), F72-P(라우터 ACL)도 있다. 둘은 거부가 망에서 끊기는 꼴이다.

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | 너무 넓던 레지스트리 방화벽 규칙을 좁힘(운영 변경) | 업무망 전체를 받던 PostgreSQL 접속 허용 규칙(pg_hba.conf)의 앱 계정 줄을 앱 서버 한 대 주소로 좁힘(운영자 손 변경) |
| 원인이 된 결함 | 새 규칙이 레지스트리를 쓰는 구성 요소 하나의 NAT IP 를 빠뜨림 | 새 줄이 같은 계정을 쓰는 둘째 WAS(wassvr02, 192.168.131.22)를 빠뜨림 |
| 전파 경로 | 그 구성 요소가 지속 연결이라 다시 연결할 때부터 레지스트리 접근 실패 | 열린 풀 연결은 다시 검사되지 않는다. 운영자의 재시작이 모든 연결을 끊어 wassvr02 의 재연결이 곧바로 거부된다 |
| 사용자 증상 | 일부 고객의 macOS CI 파이프라인이 초기화 단계에서 실패 | wassvr02 로 나뉘거나 고정된 포털 요청(절반쯤)이 503, 500 |
| 탐지된 경로 | 고객 보고(사흘 뒤) | 재구성에서는 바로: wassvr02 앱 ERROR, 접근 로그 5xx, PostgreSQL 거부 FATAL |
| 완화와 복구 | 규칙을 다시 만들고 검증 | 운영자가 백업을 되돌리고 PostgreSQL 을 다시 재시작 |

원본과 다른 점(재구성이 고른 것):

1. 원본은 네트워크 방화벽이고 재구성은 DB 서버 안의 접속 허용 규칙이다. 둘 다 "출발 주소로 클라이언트를 고르는 허용 규칙" 이고, 빠뜨린 클라이언트만 다시 연결할 때 실패한다는 고리가 같다. 거부가 망에서 조용히 끊기는 대신 PostgreSQL 서버 로그에 FATAL 로 남는 것은 이 규칙 자리의 성질이다.
2. 원본은 지속 연결 탓에 사흘 늦게 드러났다. 재구성은 운영자가 재시작으로 적용해 곧바로 드러난다(원본의 후속 조치 "방화벽 제한을 적용할 때 관련 서비스 재시작" 이 바로 이 꼴이다). reload 로 적용했다면 wassvr02 풀이 새 연결을 맺어야 할 때까지 피해가 늦고 들쭉날쭉해 강도를 고정할 수 없다(§9-1).
3. 왜 한 대만 적었는지는 원본도 말하지 않고 재구성에서도 데이터 밖이다(beyond_data).

## 3. 숫자 근거 (2026-12-08, `scenario-stats.py`, 정식 + 후보)

- 서비스: civil-petition(민원, T 와 S 합) 10, commerce 40, core-banking 39, food-delivery 39(합 128). 지휘 세션 요청이 민원 두 도메인 20개이고 이번 반복은 `civil-petition-sms`. S 의 기존 후보는 F80-P(DB 메모리 OOM), F81-R(DB 색인 삭제), F84-R(WAS 앱 설정) 셋이다.
- 묶음: G(설정 오배포) 14(10%) → 15. 20% 상한(약 26) 아래. 가장 큰 묶음은 J 21(16%), D 18(14%).
- 정답 위치: DB 인스턴스 4(3%) → 5. 결제 경로 합계 14(10%)와 무관.
- 단순 규칙 적중률(§3-1): 통과.
- 장부와 catalog 대조: 어긋난 id 없음(장부 맞출 것 없음).

이 후보를 고른 이유: S 의 세 후보가 DB 자원(A+B), DB 질의 계획(F), WAS 앱 설정(G)인데, DB 서버 쪽 운영자 설정 변경은 없다. 같은 묶음, 기전, 정답 위치의 F71-H(쇼핑몰, 정식)가 있어 이것은 그 R 변형이고 정답 위치 상한(DB 인스턴스 3%)과 묶음 상한(G 10%) 안이다(서비스 이름만 바꾼 복제가 아님은 §2). 겉 증상(WAS 가 DB 에 못 붙어 포털 503, 500)은 F84-R, F80-P 와 같고 정답이 다른 관계 H 성격이라 관제 AI 가 "어느 WAS 가, 어떤 문구로, 어디의 변경 뒤에" 실패하는지 추론해야 맞힌다. 정답 위치 DB 인스턴스는 3% 로 적다.

### 3-1. 단순 규칙 적중률

`python3 scenario-stats.py <WT> --candidate F87-R`(정답지와 장부 행을 쓴 뒤):

- 판정 **통과**. 세트 구성 변경 원인 9/21(42.9%) → 10/22(45.5%), 하한 30% 위.
- 규칙 1, 2, 6: 적중률 14.3% → 13.6%, 정밀 100% → 100%(미끼와 함께 75.0%). 규칙 5: 33.3% → 36.4%. 규칙 3, 4: 0.
- 상한(정밀 75%)을 넘는 규칙 1, 2, 6 은 이 후보가 들어오기 전부터 넘어 있고 이 후보가 더 밀지 않는다(적중률은 내려간다). 조건이나 권고 없음.

### 3-2. 후보 목록과 버린 이유 (3단계 넓게 뽑기)

출발은 부품 지도와 기전(M1~M23)이고 S 부품은 웹(Apache), WAS(Tomcat, JVM, 풀), DB(PostgreSQL 설정, 계정, 접속 규칙), 서버 자원, 망이다. 웹 서버는 정답 0 이다.

| # | 후보(기전 × 부품) | 원본 | 결과 |
|---|---|---|---|
| 1 | DB 서버 pg_hba.conf 를 좁히며 둘째 WAS 를 빠뜨리고 재시작 (G, DB 인스턴스) | Harness 2024-09-01 공식 | **선택**. F71-H(쇼핑몰)의 다른 도메인 R 변형, 차이는 §2 |
| 2 | websvr01 균형기 구성원 주소나 포트를 잘못 배포 (G, 웹 서버 0) | GitHub 2026-03-05 LB 잘못된 호스트 | 버림 원칙 1, 9: 원본은 이미 여러 번 막힌 원본(rejected 34, 60, 325행)이고, `config` 는 한 줄만 바꿔 구성원 하나만 틀어지면 균형기가 연결 실패 구성원을 빼서 피해가 흡수된다. GitLab 2021-01-14 HAProxy 상태 파일 블로그는 스테이징이라 사용자 피해가 없다 |
| 3 | Apache MaxRequestWorkers 하향 배포 (E/G, 웹 서버) | 없음 | 버림 원칙 1: 공식 사후 보고를 못 찾음(벤더 KB, 포럼). 원칙 9: mpm_event 는 유휴 keep-alive 가 작업자를 쥐지 않고 요청이 ms 라 피해 계산이 서지 않음 |
| 4 | WAS JVM 힙(-Xmx)을 줄이는 /etc/default/tomcat10 배포 (G, 민원 포털 앱) | 없음 | 버림 원칙 1: 공식 사후 보고 없음(웹 검색) |
| 5 | postgresql.conf shared_buffers 오타로 재시작 실패 (G, DB 인스턴스) | 없음 | 버림 원칙 1: 벤더 KB(Broadcom), Fly.io 포럼뿐 |
| 6 | PostgreSQL 기본 읽기 전용 설정을 reload 로 모든 세션에 퍼뜨림 (G, DB 인스턴스) | Vapi 2025-01-21 공식 | 버림 카탈로그 §1: F38-R(food MySQL read_only)과 원본, 실패 꼴(쓰기만 거절)이 같고 은행판이 같은 사유로 버려짐(rejected 177행) |
| 7 | PostgreSQL max_connections 하향 + 재시작 (G/E, DB 인스턴스) | Buttondown 2026-03-31 | 버림 원칙 9: 평시 두 풀 최소 유휴 10개, 한도를 그 아래로 내려야 피해가 나고 어느 WAS 가 굶을지 무작위(rejected 의 food 판과 같은 벽) |
| 8 | 앱 계정 비밀번호 회전 또는 만료 (O, DB 계정) | GitHub 2025-03 | 버림 원칙 9: 풀이 minIdle 5 를 영구히 쥐고 maxAge 가 없어, 재연결 계기 없이는 피해가 나지 않음 |
| 9 | dbsvr01 호스트 방화벽이 WAS 를 막음 (K, 노드) | Pinpoint 2026-03-19 | 버림 원칙 4: `vmhost.firewall` 은 root 경로라 S 에 운영자 줄이 안 남고, S 는 syslog 를 보내지 않아 커널 기록 줄도 감시 패턴 밖이라 계기 흔적이 없음 |
| 10 | statement_timeout 단위 착오 (G, DB 인스턴스) | Flagsmith 2022-08-18 | 버림 원칙 9: 앱 질의가 ms 라 값이 몇 ms 가 아니면 피해가 없고 그 값이면 원본의 착오 꼴과 다름(은행판도 같은 사유) |
| 11 | 점검 중 VACUUM FULL 이 민원 표를 잠금 (D, DB 테이블) | Coveralls 2025-04-06 공식 | 버림 원칙 9: 민원 표 200만 행 재작성이 1~3분이라 짧고 강도를 고정할 수 없음, F86-R(표 잠금)과 근접 |

## 4. 인과 사슬 (코드와 인프라 위치)

1. 계약: `scripts/scenarios/profiles/vm_service_executor.py:294-310`(CONTRACTS F87-R, action config, 파일 `/etc/postgresql/16/main/pg_hba.conf`, 옛 줄 → 새 줄, 유닛 `postgresql@16-main`).
2. 운영자 줄: `vm_service_executor.py:158-166`(op_apply_script config: `sudo cp -p`, `sudo awk -v m=... -v r=... > ~/pg_hba.conf.new`, `sudo cp`, `sudo systemctl restart`), 되돌리기 `:167` 아래 op_remove_script.
3. 맞는 규칙: `civil-petition/deploy/templates/db/pg_hba.conf:6`(`{{pg_hba_app_lines}}`), `civil-petition/deploy/render.py:471-474`(WAS 망 CIDR 마다 한 줄, S 는 `192.168.131.0/24` 한 줄), 배치 `render.py:159`(postgres 0640).
4. 풀: `civil-petition/deploy/templates/was/petition-context.xml:9-15`(initialSize 5, minIdle 5, maxActive 40, maxWait 3000, testOnBorrow, validationInterval 30000, maxAge 없음): 열린 연결은 재연결 전까지 규칙 변경의 영향을 받지 않는다.
5. 앱 응답: `ApiExceptionHandler.java:23-26`(DataAccessException → ERROR 'database access failed' 와 503), `PetitionRepository.java:29`(@Transactional, 신청과 처리는 500).
6. 균형기: `render.py:463-464`(BalancerMember connectiontimeout=3 retry=30): 연결 실패한 구성원만 뺀다.
7. 흔적 통로: `civil-petition/deploy/monitoring/log-monitors.json:77`(PostgreSQL FATAL), `:26`(auth.log sudo COMMAND WARN), `:56`(앱 ERROR), `:35`, `:69`(접근 로그 5xx). 서버 로그 설정 `templates/db/logging.conf`(log_connections on, 영어 문구).

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): dbsvr01 서버 대상 `ef2e9ef9-936c-4a8e-afc8-b4e1a19b715d`, target_kind config(그 서버의 PostgreSQL 접속 허용 규칙). 고쳐야 재발이 막히는 곳이다.
- 계기(`trigger_target_id`): 비움(근본과 같은 곳, 운영자 변경이 곧 계기).
- 정답 인정(accept): dbsvr01 이름과 대상 번호, PostgreSQL 로그 감시 대상(`0fb375aa-...`, 거부 FATAL 이 나온 곳), auth.log 감시 대상(`fb2b26aa-...`, 운영자 변경 줄이 나온 곳).
- 부분(partial): wassvr02(증상을 낸 WAS)와 그 앱 로그 감시, websvr01(503 을 돌려준 곳).
- 원칙 6: 요청은 정당했고 wassvr02 앱은 받은 거부를 그대로 503 으로 냈을 뿐이다. PostgreSQL 은 받은 규칙대로 거부했다. 잘못된 것은 운영자가 바꾼 규칙이다(원본 Harness 의 "좁힌 규칙이 빠뜨린 구성 요소" 와 같은 층위).
- 원칙 5: 관제 데이터만으로 낼 수 있다. dbsvr01 auth.log 감시의 awk 줄이 옛 줄과 새 줄을 그대로 보이고, PostgreSQL FATAL 이 거부 이유와 거부된 주소를 직접 말한다. 왜 한 대만 적었는지는 beyond_data.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 기대 |
|---|---|---|
| 감지 | wassvr02 앱 로그 ERROR 급증, websvr01 과 wassvr02 접근 로그 5xx, dbsvr01 PostgreSQL 로그 FATAL 급증(평시 0) | 이벤트, 군집, 인시던트는 기대로만 적는다(합격 조건 아님) |
| 피해 판정 | 러너: 상주 부하 접수번호 조회 비정상 비율(설계 약 0.5, 문턱 0.3) | 평시 창 최대 약 0.09(모의) |
| RCA | dbsvr01 auth.log 운영자 줄과 같은 초 postgres 새 pid, wassvr02 주소만 적힌 pg_hba 거부 FATAL, 연결 표본의 wassvr02 출발 5432 에 지속되는 연결이 없어짐(평시 5, 표본마다 짧은 거부 시도만 잡힐 수 있다) | §7 |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

평시 값은 2026-12-08 KST 119 조회(읽기 전용, 날짜 분할과 시각 범위를 건 질의).

| 단계 | 읽는 곳(표, 칸, 대상) | 평시 | 장애 때(설계 예상, 첫 실행에서 확인) |
|---|---|---|---|
| 1. 사용자 피해 | `lucida_logs_local`, `event_source=log_monitor`, websvr01 접근 로그 감시 `d4394f56-...`(ERROR = 5xx 줄) | 7일 12줄(12-08 12:36 ~ 12:48 KST 세 번의 502, error.log 21줄도 같은 세 때의 AH00957) | /petition/api 요청의 503, 500 이 cleanup 까지 이어짐 |
| 2. 어느 WAS 인가 | 같은 표, wassvr02 Tomcat 접근 로그 감시 `0c4c7c2b-...`, 앱 로그 감시 `c97d51e4-...`, wassvr01 의 같은 감시 `86fc8dcd-...`, `d2063720-...` | wassvr02 앱 로그 7일 ERROR 0(WARN 9 은 배치 느린 요청), wassvr01 0, 두 Tomcat 접근 로그 5xx 0 | wassvr02 에만 'database access failed' ERROR 와 5xx, wassvr01 은 재시작 직후 몇 초를 빼면 평시 꼴 |
| 3. 왜 DB 를 못 쓰나 | wassvr02 앱 ERROR 줄 본문 | 없음 | 원인 문구가 'FATAL: no pg_hba.conf entry for host "192.168.131.22"': 연결 실패가 아니라 DB 의 인증 거부 |
| 4. DB 쪽에서 무엇이 바뀌었나 | dbsvr01 PostgreSQL 로그 감시 `0fb375aa-...`(FATAL) | 7일 0줄 | 재시작의 'terminating connection due to administrator command' FATAL, 그 뒤 wassvr02 주소만 적힌 pg_hba 거부 FATAL(시도마다 한두 줄) |
| 5. 누가 무엇을 바꿨나 | dbsvr01 auth.log 감시 `fb2b26aa-...`(WARN, 'COMMAND=') | sudo COMMAND 줄 하루 8~18(운영자의 점검, 로그 읽기 줄. 설정 파일 변경과 restart 줄 없음) | 운영자 sysop 의 cp -p pg_hba.conf, 옛 줄(/24)과 새 줄(192.168.131.21/32)을 값으로 가진 awk, cp, systemctl restart postgresql@16-main |
| 6. 재시작 확인 | `process_snapshot`, dbsvr01(`ef2e9ef9-...`), name postgres | 표본마다 16, 같은 pid | 운영자 restart 줄 시각에 새 pid 와 시작 시각 |
| 7. 연결 확인 | `host_connections`, dbsvr01, local_port 5432, remote_addr | 192.168.131.21 에서 5, 192.168.131.22 에서 5(1시간 표본 120 모두). 새 평시(12-09 14:40 ~ 16:30 KST, 표본 213) .21 5 ~ 7, .22 5 ~ 8(중앙 5) | .21 출발은 다시 생기고 .22 출발은 평시 5 에서 지속되는 연결이 없어진다(표본마다 짧은 거부 시도만 잡힐 수 있다: 거부되는 시도가 30초 표본에 ESTABLISHED 로 잡혀도 출발 포트가 표본마다 다르다. 2026-12-11 첫 녹화 보정 §9-4) |
| 8. 다른 원인 배제 | VM `sms.cpu.utilization`, `sms.memory.*`, `/pgdata` 사용률, `sms.server.icmp_status`(dbsvr01, wassvr02), 두 WAS, websvr01 auth.log 감시 | 평시. 새 평시(12-09 14:40 ~ 16:15 KST, 5분 평균) dbsvr01 CPU 중앙 28.6%(28 ~ 32.7, 대부분 browse 의 구절 검색), 1분 부하 약 1.15 | 포화나 바닥 없음, ICMP 와 보고 이어짐(DB 자원 문제, 망 단절, WAS 설정 변경 아님). dbsvr01 CPU 는 wassvr02 몫의 질의가 끊겨 평시보다 내려갈 수 있다 |

조회 예(평시 dbsvr01 쪽 5432 연결):
```
SELECT host_name, remote_addr, direction, state, count() rows, uniqExact(timestamp) snaps
FROM lucida.host_connections WHERE timestamp > now() - INTERVAL 1 HOUR
  AND target_id='ef2e9ef9-936c-4a8e-afc8-b4e1a19b715d' AND local_port=5432 GROUP BY 1,2,3,4
→ 192.168.131.21 in ESTABLISHED 600 120 / 192.168.131.22 in ESTABLISHED 600 120
```
조회 예(dbsvr01 로그 감시 7일): PostgreSQL 감시 0줄, syslog 감시 ERROR 348(fwupd 등 평시 잡음), auth.log 감시 WARN 1,387(CRON 세션 줄 포함).

핵심 증거가 표본 데이터가 아니다: 로그 감시는 패턴에 맞는 줄 전수, 연결과 프로세스는 30초, 60초 전체 표본이다. 트레이스, APM, DPM 은 이 도메인에 없다.

## 8. 감별

### 8-1. 같은 증상의 다른 원인과 가르기

| 비교 | 공통 | 가르는 관측 |
|---|---|---|
| F71-H(쇼핑몰, 같은 원본, 같은 기전, 정식) | PostgreSQL pg_hba.conf 축소로 새 로그인이 'no pg_hba.conf entry' 로 거절 | F71-H 는 쿠버네티스 여덟 서비스가 모두 빠지고 reload 라 Hikari 수명대로 두 물결, DPM 과 서비스 로그로 보인다. F87-R 은 WAS 두 대 중 하나만 빠져 요청 절반쯤, restart 라 곧바로, SMS 데이터와 운영자 sudo 줄로만 보인다(R 변형) |
| F84-R(같은 S 포털, WAS 두 대 앱 설정 5433 배포) | WAS 가 DB 에 못 붙어 503, 500 | F84-R 은 두 WAS 모두 실패하고 오류가 'Connection to ...:5433 refused'(TCP 거부), 운영자 줄이 두 WAS 에, dbsvr01 은 조용. F87-R 은 wassvr02 만 실패, 오류가 DB 의 인증 거부 FATAL, 운영자 줄이 dbsvr01 에 |
| F80-P(같은 포털, dbsvr01 OOM 이 PostgreSQL 을 죽임) | DB 쪽 문제로 포털 5xx | F80-P 는 메모리 급등과 OOM, 유닛 실패 줄, 두 WAS 모두 실패, postgres 사라짐. F87-R 은 postgres 가 다시 뜨고 wassvr01 은 정상 |
| F81-R(같은 포털, dbsvr01 운영자 psql 색인 삭제) | dbsvr01 운영자 줄 | F81-R 은 DB CPU 100%, 두 WAS 풀 고갈 'Pool empty', 느린 요청. F87-R 은 DB 한가, 즉시 거부 |
| F80-H(T 포털, 운영자 PostgreSQL stop) | DB 운영자 systemctl 줄 | F80-H 는 stop 뒤 듣는 쪽이 없어 두 WAS 모두 즉시 TCP 거부. F87-R 은 restart 뒤 PostgreSQL 이 떠서 한 WAS 만 인증 거부 |
| F72-R, F72-P(같은 원본) | 좁힌 허용 규칙이 클라이언트를 빠뜨림 | 규칙 자리가 노드 방화벽, 라우터 ACL 이라 거부가 망에서 끊김. F87-R 은 DB 서버 안 규칙이고 거부가 PostgreSQL FATAL 로 남음 |

### 8-2. 정답지 감별(must_support, must_rule_out, contrast_with)

정답지 `scenario-metadata.json` F87-R 에 적었다. must_rule_out 다섯: DB 멈춤 아님, WAS 설정 배포 아님, 계정 자체 잠금이나 비밀번호 아님(같은 계정이 wassvr01 에서 붙고 문구가 'no pg_hba.conf entry'), 망 경로 아님(wassvr02 시도가 PostgreSQL 까지 닿아 FATAL 이 남음), DB 자원이나 느린 질의 아님.

**근거 칸 정정(2026-12-09, 사용자 결정, 스킬 `references/files-and-checks.md` 의 "정답지 근거 항목 쓰기")**: 정답지의 근거 칸(must_support, must_rule_out, distinguishing_evidence, user_impact, 원인의 관측 도달 경로)에서 숫자, 상태코드 글자, 정확한 순서와 시각을 녹화마다 확인할 수 있는 방향과 문턱으로 바꿨다. 상태코드는 5xx 로, '직전', '같은 초', '같은 분', '같은 때' 는 빼거나 '장애 시작 무렵', '장애 동안' 으로, 주입이 덜어 내거나 더하는 자원의 '평시와 같다' 는 '포화되지 않는다, 바닥나지 않는다, 오르지 않는다(내려갈 수 있다)' 로, 부하기 원천(초당 실패 건수, 실패 비율)은 119 에 없어 근거에서 뺐다. db01, dbsvr01, WAS CPU 절대값은 평시 부하를 올리는 작업이 진행 중이라 근거에 쓰지 않는다. 뺀 설계 수치는 이 시트의 다른 절과 정답지 story_ko.design_notes 마지막 항목에 기록으로 남는다. 이 시나리오에서 뺀 것: 실패 몫 '약 절반', 실패 요청 초당 약 14건, 평시 연결 5, 503 과 500. 119 에 줄을 보낸 실측이 없는 감시(아래 §9-4 6번)의 '오류 없음' 근거(wassvr01 앱 로그와 Tomcat 접근 로그)는 뺐다. 2차 평가 반영: /pgdata 는 평시 3시간에 53번 올라 '가득 참 근처로 가지 않는다' 로, wassvr01 이 답하는 것은 연결 표본의 wassvr01 출발 5432 연결로 적었다. 3차 정정: apache2 는 주 프로세스(root) pid 만 근거로 쓰고(자식 pid 는 날마다의 graceful reload 로 바뀐다), ICMP 는 '내려간 채로 있지 않다(평시처럼 한 표본씩 0 이 날 수 있다)' 로 적었다. 같은 감시의 '녹화 앞 구간에는 이 꼴이 없다' 는 '생긴다' 와 묶어 '전달이 확인되면' 조건으로만 정답지에 남겼다(2차 평가 반영).

### 8-3. 미끼와 "운영자 변경 줄 = 정답" 지름길

러너 미끼(U7)는 웹 서버 설정 재적용과 WAS WAR 재배포라 WAS, 웹 쪽 운영자 줄과 재시작이 섞일 수 있다. 정답은 그 줄이 아니라 dbsvr01 의 pg_hba 변경이고, 가르는 근거는 실패가 wassvr02 에만 있고 그 오류 문구가 DB 의 인증 거부이며 거부 FATAL 이 dbsvr01 운영자 restart 줄 뒤에만 나온다는 것이다. 정답지에 이름이 나온 대상(websvr01, wassvr01, wassvr02)은 같은 도메인 VM 미끼에서 빠진다(decoy-deployments.json relation_weights.on_path 0, path_scope mentioned, 러너 decoys.py). 또 dbsvr01 auth.log 감시에는 평시에도 운영자 sudo 줄(점검, 로그 읽기, 그 가운데 awk 로 로그를 읽는 줄도 있다)이 있어 "DB 서버 운영자 줄이 있다" 나 "awk 줄이 있다" 만으로는 정답이 서지 않는다: awk 줄의 값(옛 pg_hba 줄과 새 줄)과 그 뒤의 cp, restart 를 읽어야 한다.

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유: 한 WAS 가 DB 길을 잃는다

- 평시 부하: 옛 평시(12-09 이전) 약 26~28 rps(저점 5, 피크 30). 새 평시(12-09 testbed-services 77bb1be 뒤) baseline 저점 5 ~ 피크 30 에 로그인 없는 조회 browse 저점 10 ~ 피크 60 이 더해져 합계 15 ~ 90 rps(하루 평균 약 53). 대부분 DB 를 쓴다(정적 첫 화면 제외). browse 요청도 쿠키가 없어 균형기가 요청마다 두 WAS 에 나눈다(§9-5).
- pg_hba.conf 는 새 연결에만 적용된다. reload 였다면 wassvr02 풀의 기존 연결 5개가 maxAge 없이 계속 살아 피해가 나지 않거나, 부하가 몰려 풀이 6개째를 맺을 때만 들쭉날쭉 실패한다(강도를 고정할 수 없음, 원본이 사흘 늦게 드러난 것과 같은 성질). 운영자가 재시작으로 적용해 열린 연결이 모두 끊기고, wassvr02 의 다음 연결부터 거부된다.
- wassvr02 의 요청마다 풀이 새 연결을 맺으려 하고 PostgreSQL 이 인증 단계에서 곧바로 거부한다(TCP 와 인증 교환 수 ms, PgJDBC 3초 상한에 닿지 않음). 풀은 실패를 기다리지 않고 예외를 내 503(신청과 처리 500)이 빠르게 돌아간다.
- websvr01 균형기는 연결 실패만 구성원을 빼고 응답한 503 은 빼지 않는다(`render.py:463-464`, retry=30 은 연결 실패에만). 쿠키 없는 요청은 byrequests 로 두 WAS 에 번갈아, 세션이 wassvr02 에 고정된 사용자는 계속 wassvr02 로 간다. 그래서 요청 절반쯤이 실패한다: 옛 평시 평균 초당 약 14건(하루 중 약 2.5~15), 새 평시 하루 평균 초당 약 26건(하루 중 약 7.5~45).
- "별도 작업이 CPU 를 쓴다" 꼴이 아니라 "길이 막힌다" 꼴이라 테스트베드가 한가해도 피해가 난다.

### 9-2. 러너 필수 중단 조건(entry_status 0)에 걸리지 않는 이유

- entry_status 는 부하기의 마지막 민원 신청 상태다. wassvr02 로 간 신청은 몇 ms 안에 500, wassvr01 로 간 신청은 200 이다. 0(응답 없음, 10초 시간 초과)이 되려면 요청이 10초 넘게 붙잡혀야 하는데, 거부가 즉시이고 PgJDBC 연결과 로그인 상한이 3초라 생기지 않는다.
- 두 번의 PostgreSQL 재시작 몇 초 동안도 새 연결은 바로 거부되거나('the database system is shutting down', 연결 거부) 3초 안에 실패한다. 이미 열린 풀 연결에 걸린 요청은 fast 종료가 연결을 끊어 바로 오류가 난다. F80-H 설계와 11-25 운영자 restart 실측(Stopping 에서 Stopped 까지 0.57초)이 같은 꼴이다.

### 9-3. 판정과 강도

- 강도: 계약 하나(옛 줄 → 192.168.131.21/32 줄), 10분 유지(min_hold 10m, settle 60s, timeout 15m, max_injection_duration 20m). 강도 찾기 사다리 없음.
- 성공: `lookup_nonok_rate`(loadgen.read_step_status_rate, 접수번호 조회 단계, 쿠키 없는 공개 경로라 요청마다 두 WAS 에 나뉨) ≥ 0.3, 3틱. 설계 예상 약 0.5.
- 배제: achieved_rps < 2.0(2틱), 중단: entry_status = 0(2틱), 회복: target_health 200, entry_status 200, lookup_nonok_rate < 0.1(2틱).
- 옛 평시(12-09 이전) 모의(scratchpad `f87/sim_lookup.py`, 결과 `sim_lookup.out`, 비관적으로 나눔을 독립 무작위로 둠): wassvr02 몫 0.5 일 때 임의의 연속 3틱이 모두 0.3 이상일 확률 저점 5rps 0.990, 10rps 0.999, 20rps 이상 1.000. 몫이 0.4 로 치우쳐도 5rps 0.80, 10rps 0.94, 20rps 0.99 이고 10분(40틱) 안에 한 번 서면 되므로 성공한다. 평시(장애 없음) 창 최댓값 5rps 0.087, 30rps 0.036 이라 문턱 0.3 과 겹치지 않는다. 모의는 1분짜리 몰림 같은 평시의 튐을 넣지 않았다(성공 쪽으로는 영향이 작다). 새 평시 모의는 §9-5(조회가 약 4 배라 저점에서도 1.000).
- 신청 단계는 성공 조건에 쓰지 않는다(장애 중 로그인 상태가 바뀌면 신청 수가 흔들린다, F72-P, F84-R 과 같은 이유).
- 녹화 시각: KST 02~05시(야간 보관 배치, 백업)를 피한다. 피해가 비율이라 그 밖의 시간대는 어디든 선다.

### 9-4. 첫 실행 확인 항목 (아직 실측 없음)

1. dbsvr01 PostgreSQL 로그 감시에 'no pg_hba.conf entry for host "192.168.131.22"' FATAL 이 오는가, 시도마다 한 줄인가 두 줄인가(PgJDBC sslmode prefer 가 암호화로 한 번, 없이 한 번 시도할 수 있다. 정답지에 한 문구를 단정하지 않았다).
2. wassvr01 이 재시작 뒤 몇 초 안에 다시 붙는가(testOnBorrow 검증 간격 30초 동안 끊긴 연결로 실패하는 몫).
3. 조회 비정상 비율이 약 0.5 인가(byrequests 나눔).
4. 연결 표본의 dbsvr01 쪽 192.168.131.22 출발 5432 연결이 0 으로 남는가.
5. FATAL 줄 양(wassvr02 요청 초당 옛 평시 약 2.5~15, 새 평시 약 7.5~45 × 한두 줄): 로그 감시가 받아 내는가, 밀려 건너뛰는 일('bytes of this log were skipped')이 있는가. 장애 동안 dbsvr01 CPU 가 녹화 앞 구간보다 얼마나 내려가는가(wassvr02 몫의 질의가 끊김).
6. 119 전달 확인: dbsvr01 PostgreSQL 로그 감시(`0fb375aa-e758-4101-a680-6cfb43b719a1`)와 wassvr02 Tomcat 접근 로그 감시(`0c4c7c2b-506a-4c1a-9368-23dc40e18120`)는 11-30 뒤 119 에 0줄이다(2026-12-09 재조회, `lucida_logs_local` 의 `event_source='log_monitor'` 를 서버 대상 번호와 파일 경로로 셈). 정답지 must_support 2, 3, 5번과 must_rule_out 4번이 이 둘이 줄을 '남긴다' 를 근거로 쓰므로 **첫 실행에서 전달을 확인한다**. 안 오면 그 근거를 사람이 다시 본다(원인 추적 길은 auth.log 감시의 운영자 줄, 프로세스 표본, 연결 표본, wassvr02 앱 로그 ERROR 로도 이어진다). wassvr01 앱 로그(`d2063720-6a36-4452-b3d5-64a2d2167207`)와 wassvr01 Tomcat 접근 로그(`86fc8dcd-5b23-4ece-8c0c-8bfcada414e0`) 감시도 0줄이라 '오류 없음' 근거에서 뺐다. 같은 감시의 '녹화 앞 구간에는 이 꼴이 없다' 는 '생긴다' 와 묶어 '전달이 확인되면' 조건으로만 정답지에 남겼다(2차 평가 반영).
- **2026-12-11 첫 녹화 관측(정답지 문구 보정 근거)**: 녹화 case-f87-r-v4-6889b7af(실행 F87-R-run-6889b7af, 주입 01:16:45 KST, 검증 testbed-ops/verifications/2026-12-11-0209-F87-R-run-6889b7af.md). 1: pg_hba 거부 FATAL 은 시도마다 두 줄(SSL, no encryption). 2: wassvr01 은 재시작 뒤 약 1초 안에 다시 붙었다(장애 동안 연결 3). 3: evaluating 36틱 조회 비정상 비율 중앙 0.505(최소 0.472, 최대 0.545). 4: 연결 표본의 .22 출발 5432 는 주입 동안 19표본 중 18표본에 ESTABLISHED 1 이 잡혔지만 출발 포트가 표본마다 달라 지속 연결은 0 이었다(거부되는 시도가 30초 표본에 걸린 것). 그래서 must_support 4 와 story_ko '부분 장애' 단계의 '거의 0(짧게 잡힐 수 있음)' 을 '지속되는 연결은 없고 표본마다 짧은 거부 시도만 잡힐 수 있다' 꼴로 고쳤다. 5: dbsvr01 CPU 는 내려가지 않았다(평시 중앙 15.6% → 16.1%), wassvr02 앱 로그 감시는 약 71MB 를 건너뛰어 7분(01:18:26 ~ 01:25:25 KST) 비었고 접근 로그, PostgreSQL 로그 감시는 다 닿았다. 6: 두 감시(0fb375aa, 0c4c7c2b) 모두 이번에 처음 119 에 전달됐다.

### 9-5. 새 평시(2026-12-09, testbed-services 77bb1be) 다시 계산

평시 부하가 올라갔다: baseline(옛 여정) 저점 5 ~ 피크 30 rps 에 로그인 없는 조회 browse(접수번호 조회 45, 공개 검색 35, 구절 검색 15, 통계 5) 저점 10 ~ 피크 60 rps 가 더해져 합계 15 ~ 90 rps(하루 평균 약 53). 접수번호 조회는 초당 0.30 x baseline + 0.45 x browse 로 저점 6.0, 9시 17.2, 11시 25.2, 피크 36.0(옛 평시 1.5 ~ 9.0). 실측은 scratchpad `fix02/baseline-summary.md`(119, 12-09 14:40 ~ 16:15 KST): dbsvr01 CPU 중앙 28.6%, 1분 부하 약 1.15, postgres 표본당 16.4, 5432 연결 WAS 마다 5 ~ 8(중앙 5), WAS CPU 약 4.1%, 로그 감시 5xx, 'Pool empty', 느린 요청 0줄.

```
SELECT host_name, remote_addr, min(c), quantile(0.5)(c), max(c), count() FROM (SELECT host_name, timestamp, remote_addr, count() c
FROM lucida.host_connections WHERE timestamp > toDateTime('2026-12-09 05:40:00') AND host_name='192.168.131.31' AND direction='in'
  AND local_port=5432 AND state='ESTABLISHED' AND remote_addr IN ('192.168.131.21','192.168.131.22') GROUP BY 1,2,3) GROUP BY 1,2
→ 192.168.131.21 5 5 7 213 / 192.168.131.22 5 5 8 213
```

- 기전: 그대로 선다. browse 요청도 JSESSIONID 가 없어 균형기가 요청마다 두 WAS 에 나누므로(byrequests), wassvr02 로 간 browse 요청도 즉시 인증 거부로 실패한다. 실패 몫은 옛 평시와 같이 약 절반이고 부하 크기와 상관없다. 강도(계약 한 줄), 성공 문턱 0.3, 회복 문턱 0.1, 배제 achieved_rps < 2.0(합계 저점 15 의 약 13%), 녹화 시각 조건(02 ~ 05시 피하기)은 바꿀 까닭이 없다.
- 판정 모의(scratchpad `fix02/sim-F87-R/sim_lookup_new.py`, 결과 `sim_lookup_new.out`, 옛 모의와 같은 꼴, 조회 초당만 새 값): 몫 0.5 일 때 임의의 연속 3틱이 모두 0.3 이상일 확률 저점, 9시, 11시, 피크 모두 1.000(3틱 최소값 하위 1% 0.406 ~ 0.462). 몫 0.4 로 치우쳐도 저점 0.9965, 그 밖 1.000. 평시 창 최댓값 저점 0.042, 피크 0.021. 문턱 0.3 이 옛 평시보다 더 넉넉히 가른다.
- 피해 양: wassvr02 로 가는 요청 초당 약 7.5 ~ 45(옛 평시 2.5 ~ 15)가 즉시 실패하고, 그만큼 PostgreSQL 인증 거부 FATAL(시도마다 한두 줄)과 wassvr02 앱 ERROR, 접근 로그 5xx 가 생긴다. 10분에 감시 줄 약 2.7만 ~ 16만 줄(실패 요청마다 약 6 줄)로 옛 평시의 약 3 배다. 앱 로그 감시가 밀려 일부를 건너뛸 수 있어 첫 실행 확인 항목에 더했다(근거 칸은 줄이 '들어온다, 이어진다' 로 적혀 있어 줄 수에 기대지 않는다).
- 대조 문장: 장애 동안 dbsvr01 CPU 는 wassvr02 몫의 질의(구절 검색 포함)가 끊겨 평시(약 28%)보다 내려갈 수 있다. 정답지 근거 칸은 이미 'CPU 가 포화되지 않고 메모리가 바닥나지 않으며(재시작으로 내려갈 수 있다)' 로 적혀 있어 옛 평시를 전제로 한 문장이 없다. 근거 칸은 바꾸지 않았고, design_notes 의 '실패 요청 평균 초당 약 14건(하루 중 약 2.5~15)' 을 새 평시 값으로 고쳤다. infra_anchor 의 평시 값에 새 평시 실측을 더했다. wassvr01 이 혼자 받는 몫은 그대로라(균형기가 응답한 5xx 를 빼지 않아 wassvr01 로 넘기지 않는다) wassvr01 쪽 풀과 CPU 에는 새 부담이 없다.

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(Harness 2024-09-01, 공식 상태 페이지 사후 보고)와 요소별 대응표, 기전 동일(좁힌 허용 규칙이 정당한 클라이언트 하나를 빠뜨려 그 클라이언트가 다시 연결할 때부터 실패) (§2)
- [x] 장부 갱신(§4-1 행, §6 기록), 묶음 G 14→15(10%), 정답 위치 DB 인스턴스 4→5(3%), 결제 경로 14(10%) 무관, 서비스 민원 10, 고른 이유, 20% 상한 아래, 단순 규칙 판정 통과 (§3)
- [x] 근본 원인 위치: `/etc/postgresql/16/main/pg_hba.conf`(render.py:159, 471-474, templates/db/pg_hba.conf:6), 계약 vm_service_executor.py:294-310 (§4)
- [x] 근본 원인의 흔적이 119 에서 조회됨: PostgreSQL 로그 감시(평시 0줄), auth.log 감시의 운영자 줄 평시 꼴, 연결 표본의 WAS 별 5432 연결 평시 5 와 5, postgres 프로세스 평시 16 (§7)
- [x] 핵심 증거가 표본 데이터(트레이스, APM)에만 있지 않다: 이 도메인은 트레이스, APM 이 없고 증거는 로그 감시 전수와 전체 표본 (§7)
- [x] 계기 흔적: auth.log 감시의 운영자 cp, awk(옛 줄, 새 줄), cp, restart 줄과 같은 초 postgres 새 pid. 인공 지연 없음 (§7)
- [x] 정답이 관제 데이터로 낼 수 있는 결론(거부 문구와 주소, 변경 줄이 직접 말함), 코드 설계 결함 추론 불필요 (§5)
- [x] 정답지 세 칸이 원칙 6대로(근본 dbsvr01 접속 규칙, 계기 비움, 부분 wassvr02, websvr01) (§5)
- [x] 감지, 피해 판정, RCA 증거 각각 (§6)
- [x] 주입 도구가 데이터에 시나리오 id 를 남기지 않음: 운영자 줄의 값은 pg_hba 줄 그대로이고, 실행기 배관 줄은 첫 rsyslog 규칙이 거른다(S 흔적 표 §4-1, vm.service 설정 변경 줄 Q7 0). 고친 사본 이름 `pg_hba.conf.new` 는 중립
- [x] 피해 계산(§9-1)과 필수 중단 조건 회피(§9-2), 모의(§9-3)

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

- 이 판의 change-detect 는 같은 이름 프로세스 재시작을 변경으로 잡지 않는다(원칙 3 S 표). PostgreSQL 재시작은 change-detect 이벤트로 서지 않고 프로세스 표본 pid 와 로그 감시 줄로만 선다.
- S 는 설정 파일 내용 변경을 수집하지 않는다. pg_hba.conf 의 바뀐 내용은 운영자 awk 줄의 두 값으로만 보인다(운영자가 편집기로 고쳤다면 줄 내용이 남지 않았을 것이다. 재구성은 awk 로 고치는 운영자를 가정).
- 'no pg_hba.conf entry' FATAL 은 로그 감시 줄로 들어오지만 그것이 "접속 규칙 거부" 라는 범주로 이벤트화되는지는 제품 쪽 관찰이다.

## 12. 이번에 바꾼 공용 부분

- `vm_service_executor.py`: 계약 `CONTRACTS["F87-R"]` 과 설명 주석만 더함(기존 동작, 파라미터, 줄 위치 그대로).
- 실행기 계약 시험 `test_ready_profile_executors.py` `SmsVmExecutorTests.test_f87r_contract_narrows_the_db_access_rule_through_the_operator_and_puts_it_back`: 계약 그대로 run(운영자 sudo 줄 넷), 중복 run 거절, cleanup(운영자 되돌리기 셋, 고친 사본 지움), recovery, 가드 되돌리기, 다른 주소와 다른 동작 거절, render.py 가 S 인벤토리로 그 줄을 정확히 한 번 쓰는지.
- 러너 코드 변경 없음(기존 관측 쿼리 재사용).

## 13. 검사 기록

`files-and-checks.md` 의 검사 5개(전용 워크트리, 2026-12-08):

- `python3 -m unittest discover -s scripts/scenarios/tests -q`: 1061 통과(첫 실행에서 정답지 코드 위치 하나가 파일 끝을 넘어 `logging.conf:37-51` 로 고친 뒤)
- `bash scripts/scenarios/test-scenarios.sh`: 통과
- `python3 scripts/scenarios/generate-manifests.py --check`: 154 통과
- `python3 scripts/scenarios/compile-plan.py --scenario f87-r-petition-sms-db-access-rule-omits-second-was`: 통과
- 러너 `uv run pytest tests -q`(옆 폴더 testbed-services 교차 검사 포함): 838 통과, 건너뜀 0
