---
title: F84-R 설계 시트, SMS 전용 민원 포털에서 운영자가 WAS 두 대에 낡은 DB 데이터소스 설정을 다시 내보냄
status: Draft
owner: project
last_reviewed: 2026-11-30
tags:
  - scenario
  - design
  - operator-change
  - civil-petition-sms
summary: SMS 전용 민원 포털(civil-petition-sms)에서 운영자 sysop 이 WAS 두 대(wassvr01, wassvr02)의 앱 데이터소스 petition.xml 에 낡은 판의 값(DB 포트 5432 → 5433, 풀 initialSize, minIdle 5 → 0)을 2분 사이를 두고 차례로 다시 내보내고 tomcat10 을 재시작하자, 앱은 뜨지만 DB 를 쓰는 요청마다 새 연결이 바로 거부되어 포털이 503, 500 으로 실패하고, 약 10분 뒤 운영자가 백업을 되돌리는 시나리오(E2B 2026-06-25 재구성)의 설계 근거. 사용자와 정한 교체 카드 C14.
---

# F84-R 설계 시트

- id `F84-R`, slug `f84-r-petition-was-db-port-config-rollout`, 도메인 `civil-petition-sms`(SMS 테스트베드)
- 사용자와 정한 카드: 교체 카드 C14 "운영자가 WAS 설정을 잘못 바꿔 배포"(`~/dev/testbed-ops/v4/scenario-design/cards.md`, 지시 `brief-C14-was-bad-config.md`, 11-30 승인)
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드, 녹화 대기 큐에 추가(note: 새 테스트베드 첫 시나리오, 흔적 표 실측과 119 보강 뒤 녹화)
- 주입 수단: 기존 실행기 `vm.service` 에 새 동작 `rollout` 과 첫 계약. 기존 동작(stop, restart, config, war)과 파라미터, 줄 위치는 그대로(새 동작은 파일 끝쪽에 덧붙임). 동반 부하 없음(상주 부하가 피해를 낸다)
- 2판(2026-11-30): 1회차 평가 FAIL(차단: 1판은 포트만 바꿔 앱이 기동에 실패하고 사용자 응답이 404 라 실패한 요청을 적은 줄이 119 에 없었다) 뒤 지휘 세션 결정으로 원본 E2B 처럼 "낡은 설정을 다시 내보냄" 꼴로 바꿨다. 낡은 판은 풀이 기동 때 연결을 맺지 않아(initialSize, minIdle 0) 앱이 뜨고 요청마다 503, 500 과 ERROR 줄, 접근 로그 5xx 가 남는다.

## 1. 요약과 비유

SMS 전용 민원 포털은 웹(websvr01), WAS 두 대(wassvr01, wassvr02), DB(dbsvr01) VM 이 한 업무망(192.168.131.0/24)에 있는 전통 3계층이고 SMS 에이전트로만 관제된다(syslog 전달, 라우터, NMS 없음). 두 WAS 의 Spring 앱은 Tomcat 이 기동 때 읽는 JNDI 데이터소스 파일 `/etc/tomcat10/Catalina/localhost/petition.xml`(root:tomcat 0640, DB 비밀번호를 담음)로 dbsvr01 의 PostgreSQL(192.168.131.31:5432)에 붙는다. Tomcat 은 autoDeploy 가 꺼져 그 파일을 재시작 때만 읽는다.

운영자 sysop 이 그 데이터소스 설정의 낡은 판을 다시 내보낸다(재구성의 가정: 어딘가 남아 있던 예전 판, 값의 출처는 데이터 밖). 낡은 판은 DB 주소의 포트가 5433 이고 풀이 예전의 게으른 시작(initialSize, minIdle 0)이다. wassvr01 에 로그인해 파일을 옆에 백업하고(`sudo cp -p`), 두 식의 sed 하나로 옛 값을 제자리에 넣고(`sudo sed -i -e 's|192.168.131.31:5432/petition|192.168.131.31:5433/petition|' -e 's|initialSize="5" minIdle="5"|initialSize="0" minIdle="0"|'`), `sudo systemctl restart tomcat10` 을 친 뒤 `systemctl status tomcat10` 이 active 인 것만 보고, 약 2분 뒤 wassvr02 에서 같은 네 줄을 친다. 기동 때 맺을 연결이 없어 앱은 정상으로 뜬다. dbsvr01 의 5433 에는 듣는 쪽이 없어 DB 를 쓰는 요청마다 새 연결이 바로 거부되고, 읽기는 503 'database unavailable', 신청과 처리는 500 이며 요청마다 ERROR 줄이 남는다. 웹 서버 균형기는 연결이 실패한 WAS 만 30초 빼고 503 을 내는 WAS 는 빼지 않아, 두 배포 사이에는 요청 절반쯤, 둘째 배포 뒤에는 거의 모든 요청이 실패한다. 약 10분 뒤 운영자가 서버마다 백업을 되돌려 재시작하면 포털이 돌아온다. DB 는 내내 멀쩡하다.

비유: 매장 두 곳에 창고 주소가 옛 번지로 적힌 예전 주소록을 다시 돌렸다. 창고는 그대로 문을 열고 있는데 두 매장 모두 주문마다 배송이 반송된다. 주소록을 바꾼 기록은 두 매장에 남는다.

## 2. 원본 사례

- **E2B, 2026-06-25**, 공식 사후 보고 [Service Disruption Postmortem](https://status.e2b.dev/incidents/01KVYDD98RNPD48XQ9RREZFPN3/write-up)(상태 페이지 사고 "Investigating 503 status code on API"). 자료 문서 `ref-real-world-incidents.md` 114줄에 이미 있다(F65-R 설계 때 더함). 이 시나리오에서 2026-11-30 원문을 다시 열어 아래 문장을 확인했고 자료 문서에 더한 것은 없다.
  - "The outage was caused by configuration drift between our production environment and our infrastructure-as-code (IaC)." 6월 4일 운영 DB 자격 증명을 운영에서만 회전했고, 6월 25일 "a routine infrastructure update reapplied the stale IaC configuration", "This published a new version of the database secret containing an outdated connection string."
  - "every instance reloaded the bad configuration at once, leaving no healthy instances and taking the service down." 08:26~08:55 PM PDT(03:26~03:55 UTC, 29분).
  - 당직이 잘못된 DB 비밀값을 찾아 올바른 연결 문자열로 되돌려 복구. 후속: "Configuration and secret changes will roll out gradually with health checks between deployment steps", API health check 가 실제 DB 연결을 확인하게, 비밀값 갱신과 재시작 분리.
  - 누가 갱신을 돌렸는지, 연결 문자열의 어느 부분이 낡았는지는 적혀 있지 않다.
- 웹 조사(2026-11-30, 검색 약 13번): "운영자가 앱의 DB 접속 설정이나 자격 증명을 잘못 배포해 DB 에 못 붙은" 다른 공식 사후 보고를 찾았으나 공신력 있는 것은 E2B 뿐이었다(Cloudflare 2025-03-21 R2 는 저장소 인증이고 rejected 에 같은 주입으로 이미 버려짐, Polar, Beyond Identity, Twingate 는 원문이 열리지 않거나 다른 기전). E2B 는 F65-R, F65-P 의 원본이다.

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | 일상 인프라 갱신이 낡은 인프라 코드 설정을 다시 적용 | 운영자 sysop 이 WAS 데이터소스 설정의 낡은 판을 다시 내보냄(출처는 데이터 밖) |
| 원인이 된 결함 | 낡은 연결 문자열을 담은 DB 비밀값 | 낡은 DB 포트(5433)와 예전 풀 시작 값을 담은 앱 데이터소스 설정(petition.xml) |
| 전파 경로 | 모든 API 인스턴스가 새 비밀값을 읽어(동시 재시작) DB 에 연결하지 못함 → 건강한 인스턴스 없음 | 두 WAS 가 차례로 재시작하며 설정을 읽고, 요청마다 새 연결이 거부됨 → 둘째 배포 뒤 건강한 WAS 없음 |
| 사용자 증상 | API, 샌드박스 생성, 대시보드 전부 불가(503) | 포털 API 전부 503, 500(정적 첫 화면만 뜸), 두 배포 사이에는 절반쯤 |
| 원인 쪽 상태 | DB 는 정상(연결 문자열만 낡음) | dbsvr01 과 PostgreSQL 정상, 5432 에서 다른 접속에 답함 |
| 탐지된 경로 | 적혀 있지 않음(당직이 잘못된 DB 비밀값을 찾음) | 접근 로그 5xx, 앱 로그의 5433 연결 거부 ERROR, WAS auth.log 감시의 운영자 sudo 줄(cp, sed, restart), java 새 pid, 연결 표본에서 WAS 출발 DB 연결 사라짐 |
| 완화와 복구 | 올바른 연결 문자열로 되돌림(29분) | 약 10분 뒤 운영자가 서버마다 백업을 되돌려 재시작(cleanup) |

기전 확인: "낡은 DB 접속 설정을 앱 인스턴스 모두에 다시 내보냄 → 인스턴스가 다시 뜨며 그 설정을 읽어 DB 에 연결하지 못함 → 건강한 인스턴스가 없어 서비스 중단(503) → 옛 설정으로 되돌려 복구" 고리가 같다. 다른 점(기전을 바꾸지 않음):
① 원본의 계기는 사람 손을 거치지 않은 일상 인프라 갱신(드리프트)이고 재구성은 운영자의 손 배포다. 이 테스트베드에는 인프라 코드 배포 도구가 없어 같은 "낡은 설정 다시 내보냄" 을 운영자 경로로 만든다. 낡은 값이 어디서 왔는지는 둘 다 데이터 밖이라 `beyond_data` 로 옮겼다.
② 원본은 모든 인스턴스가 한꺼번에 다시 읽었고 재구성은 2분 사이를 둔 차례 배포다(실제 두 대 배포 꼴, 카드 지시). 원본 후속 조치가 말한 "단계 사이 health 확인" 이 재구성에는 없다(운영자가 유닛 상태만 본다). 이 차이 때문에 처음 2분은 절반 장애다.
③ 원본은 연결 문자열의 어느 부분이 낡았는지 말하지 않는다. 재구성은 포트와 풀 시작 값을 골랐다: 비밀번호 줄을 건드리지 않아 비밀값이 명령 줄, 로그, 사본 어디에도 나오지 않고, 듣는 쪽 없는 포트는 즉시 거부라 기다림이 없으며, 풀 시작 값이 0 이라야 앱이 떠서 요청마다 실패한다(이 앱은 풀이 기동 때 첫 연결을 맺으므로 포트만 바꾸면 앱이 기동에 실패하고 사용자는 404 를 받는다, 1판 재현). 원본의 낡은 값이 자격 증명이었을 가능성은 있다(회전 뒤 드리프트). 이 고름은 재구성의 몫이다.
④ 원본 29분, 재구성 약 13분(첫 재시작부터 둘째 서버 되돌림까지, 실행기 min_hold 10분).

## 3. 숫자 근거 (2026-11-30, `scenario-stats.py`, 정식 + 후보)

- 이번 실행에서 다른 점(공통 지시): 후보는 사용자와 정한 카드라 넓게 뽑기를 하지 않는다. 숫자는 상한 확인용이다.
- 서비스: 설계 GT0 결정 3 (다)와 S 결정 4(T 와 S 한 몫)로 민원 7 → 8. `scenario-stats.py` 는 정답지 domain 으로 civil-petition 5, civil-petition-sms 2 → 3 으로 센다. 사용자가 정한 카드라 서비스 균형으로 막지 않는다.
- 묶음(합계 125 → 126, 20% = 25.2): **G 13 → 14(11.1%)**, J 21(16.7%), D 17(13.5%), P 15, A 12 등. 주 묶음 G(설정 오배포): 바뀐 것은 앱 설정 파일의 값 두 곳(DB 포트, 풀 시작 값)이고 WAR 코드, 자격 증명, DB, 망, 자원은 그대로라 J, O, K, A 가 아니며, 의도한 대상(두 WAS 의 그 설정)에 낡은 값이 들어가 P(대상 착오)도 아니다. 앱은 떠서 요청마다 실패하므로 보조 묶음은 두지 않았다. G 는 변경 계기 '예' 다.
- 정답 위치: 장부 §2-1 에 새 말 **민원 포털 앱**(민원 포털 WAS 의 Tomcat 앱 자체: WAR 코드, 앱 설정 petition.xml, Tomcat 프로세스)을 더해 0 → 1(0.8%). 기존 말에 맞는 것이 없었다. 민원 후보 여덟 가운데 처음으로 정답이 WAS 쪽이라 노드, 디스크(13, 10.3%)와 DB 쪽 몰림을 덜어 준다. 결제 경로 14/126(11.1%, 무관).
- 단순 규칙 적중률(`--candidate F84-R`): §3-1.
- ID: 원본 E2B 는 F65 사례군(F65-R, F65-P)의 원본이고 이 재구성은 같은 원인의 다른 대상(R)이지만 F65 의 R, P 가 이미 있어 같은 사례군에 둘 접미사가 없다. `scenario-stats.py` 가 알려 준 새 사례군 번호 F84 의 R 로 두었다(§13).
- 왜 이 후보인가: 사용자와 정한 교체 카드(11-30). 목적은 ① 이 테스트베드 안 변경 원인 몫 올리기(새 민원 후보만 보면 변경 원인 1/7 → 2/8) ② 정답 위치를 노드와 DB 에서 WAS 앱 설정으로 퍼뜨리기 ③ 겉 증상이 같은 F80-P(WAS 가 DB 에 못 붙어 포털 503, 500)와 갈라 관제 AI 가 DB 가 멀쩡한지, 오류가 가리키는 포트, WAS 의 운영자 줄과 시각 차를 읽어야만 맞히게 하기.

### 3-1. 단순 규칙 적중률

`python3 ~/.claude/skills/testbed-scenario-create/scripts/scenario-stats.py <WT> --candidate F84-R` 결과(2026-11-30): 판정 **보류**(v4 세트 19건 < 20건, 통과로 본다).

- 세트 구성(장부 묶음) 변경 원인 8/18(44.4%) → 9/19(47.4%), 하한 30% 위.
- 규칙 1, 2, 6: 적중률 16.7% → 15.8%, 정밀 100% 그대로(미끼와 함께 75.0%). 이 후보를 맞히지 않는다.
- 규칙 5: 적중률과 정밀 27.8% → 26.3%. 이 후보를 맞히지 않는다(규칙 내용은 스크립트 안에만 있어 적지 않는다).
- 규칙 3, 4: 0 그대로.
- 정식 + 후보 숫자(추가 뒤): G 14(11%), 민원 포털 앱 1, 노드, 디스크 13(10%), 결제 경로 14(11%), civil-petition 5, civil-petition-sms 3(합 126).

## 4. 인과 사슬 (코드와 인프라 위치)

1. 계기(wassvr01, 이어 wassvr02): 실행기(opsjob, 상시 관리 연결 192.168.133.21, .22)가 서버마다 운영자 홈, tomcat10 활성, 바꿀 조각마다 그 조각을 담은 줄이 파일에 꼭 하나인지(글자와 정규식 둘 다) 확인하고 U8 가드(백업이 남아 있으면 되돌리고 재시작)를 먼저 건 뒤, 러너가 운영자 단말 주소(192.168.133.5 로 SNAT)에서 운영자 sysop 의 ssh 세션(키, pty)을 열어 `sudo cp -p <파일> <파일>.bak`, `sudo sed -i -e 's|192.168.131.31:5432/petition|192.168.131.31:5433/petition|' -e 's|initialSize="5" minIdle="5"|initialSize="0" minIdle="0"|' <파일>`, `sudo systemctl restart tomcat10`, `sudo systemctl status tomcat10 --no-pager | head -n 15 || true` 를 친다. wassvr01 다음 120초 쉬고 wassvr02(`scripts/scenarios/profiles/vm_service_executor.py:285-291` CONTRACTS["F84-R"], `:221-255` rollout 의 op_apply_script, `:378-425` ROLLOUT_DISPATCH). 고친 사본은 어디에도 쓰지 않는다: 파일에 DB 비밀번호가 있어 기존 `config` 동작(운영자 홈에 고친 사본을 만듦)을 쓰지 않고 제자리 sed 로 바꾸며, 백업은 같은 폴더에 같은 소유자와 권한(0640 root:tomcat)으로 남는다. 명령 줄에도 비밀값이 없다(바꾸는 조각은 주소, 포트, 풀 값뿐이고 비밀번호 줄은 건드리지도 출력하지도 않는다).
2. 설정 자리: `civil-petition/deploy/templates/was/petition-context.xml:9-15`(Resource: url, initialSize 5, minIdle 5, maxActive 40, maxWait 3000, connectTimeout, loginTimeout 3초)를 `civil-petition/deploy/render.py:153` 이 `/etc/tomcat10/Catalina/localhost/petition.xml`(0640 root:tomcat)로 그리고, 주소는 `render.py:450` jdbc_url(dbsvr01 업무 주소 192.168.131.31:5432)이다. 두 조각 `192.168.131.31:5432/petition`, `initialSize="5" minIdle="5"` 은 3초 설정 적용 전후 모두 각각 한 줄에 있다(풀 줄은 maxWait 만 3초 설정으로 바뀐다).
3. 읽는 때와 실패 꼴: `templates/was/server.xml:30` autoDeploy="false" 라 바뀐 파일은 tomcat10 재시작 때 읽힌다. 104 docker(Tomcat 10.1.16, 이 앱 WAR, 같은 꼴 petition.xml)에서 낡은 판(포트 5433, initialSize 0, minIdle 0)으로 바꿔 재시작한 결과(2026-11-30 03:04 UTC, 기록 scratchpad `c14/repro-notes.txt`, `exp2.*/probe-stale.txt`): 앱이 'Started PetitionApplication in 2.7 seconds' 로 뜨고, 그 뒤 /petition/api 요청(조회, 로그인, health)이 모두 5~13ms 안에 503 `{"error":"database unavailable"}`, 앱 로그에 요청마다 'ERROR ... ApiExceptionHandler - database access failed: java.net.ConnectException: Connection refused' 와 스택('CannotGetJdbcConnectionException: Failed to obtain JDBC Connection', 'Caused by: org.postgresql.util.PSQLException: Connection to <DB>:5433 refused. Check that the hostname and port are correct ...', 'Caused by: java.net.ConnectException: Connection refused'), Tomcat 접근 로그 503. Tomcat 자신의 SEVERE 는 없었다. 1판(포트만 바꿈)은 풀이 기동 때 첫 연결을 맺다 실패해 앱이 뜨지 못하고 404 였다(Tomcat JDBC `DataSourceFactory.createDataSource` 가 `createPool()` 을 부르고 `ConnectionPool.init` 은 initialSize 만큼 연결을 맺으며 실패하면 예외를 던진다. initialSize 0 이면 맺을 것이 없다).
4. 앱 쪽: 읽기 경로 `ApiExceptionHandler.java:23-26`(DataAccessException → ERROR 'database access failed' 와 503), 신청과 담당자 처리 `PetitionRepository.java:29`(@Transactional, 트랜잭션을 열 때 연결을 못 얻으면 500). 연결 거부는 즉시라 maxWait 3초와 PgJDBC 3초 상한에 닿지 않는다. 앱 로그 감시 `log-monitors.json:56`(' ERROR |Exception'), 접근 로그 감시 `:35`(websvr01), `:69`(Tomcat)는 5xx 줄을 싣는다.
5. 웹: websvr01 Apache 균형기(`render.py:463-464` BalancerMember connectiontimeout=3 retry=30, `templates/web/petition-site.conf:13,16` 고정 세션 byrequests, ProxyPass timeout=30). WAS 재시작으로 8080 이 닫힌 순간 연결 거부를 받으면 그 WAS 를 30초 빼고 오류 로그에 '[proxy:error] (111)Connection refused: AH00957: http: attempt to connect to 192.168.131.21:8080 ... failed' 를 남긴다(11-25, 11-26 S WAR 교체 시험 실측). 30초 뒤 다시 넣고, 그 WAS 가 503 을 내도 빼지 않는다. S 실측(11-26 s13, wassvr01 WAR 교체와 재시작): 재시작 중 균형기가 wassvr02 로 넘겨 check 실패 최대 18.5%, 5% 넘는 60초.
6. 영향받지 않는 것: dbsvr01(커널, 메모리, CPU, PostgreSQL 프로세스와 설정, 5432 듣기), websvr01 설정, 두 WAS 의 서버 자원과 WAR 코드.
7. 곁가지: wassvr02 의 밤 배치 타이머(통계 01:10, 보관 02:20 KST 무렵, DB 에 못 붙으면 실패)가 장애 구간에 걸리지 않게 녹화를 밤 02~05시 밖에 둔다(큐 note).

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): wassvr01 SMS 서버 대상 번호 `ad2f807f-49ec-4527-bb88-9325bdeb4a9b`(target_kind `config`, 결함은 그 서버의 앱 설정, 배포가 먼저 간 서버). 결함은 두 WAS 의 petition.xml 에 다시 내보낸 낡은 값이고, 되돌려야 회복된다.
- 계기(`trigger_target_id`): 비움. 계기도 같은 곳(두 WAS 의 같은 설정 변경과 재시작)이다.
- 원칙 6: 앱(요청마다 503, 500)과 웹 서버(그 응답 전달)는 피해자이고, dbsvr01 은 듣지 않는 포트를 정상적으로 거부했을 뿐이다. 원본도 "낡은 연결 문자열을 내보낸 설정 드리프트" 를 원인으로 적었다(같은 층위).
- 정답 위치 배정 근거(카드 지시): 장부 §2-1 새 말 '민원 포털 앱'(WAS 앱 자체: 코드, 앱 설정, 프로세스). '노드, 디스크' 가 아닌 까닭: 두 WAS 의 CPU, 메모리, 디스크, NIC 는 평시 그대로이고 바뀐 것은 앱 설정 파일이다. 'DB 인스턴스', 'DB 계정' 이 아닌 까닭: dbsvr01 과 그 계정은 바뀌지 않았다.
- 채점: 입도 `node`(같은 테스트베드의 F80-P, F81-R 과 같은 층위, 이 도메인에는 서비스 대상이 없다). accept: `wassvr01`, `ad2f807f-...`, `wassvr02`, `ae050ba5-a15b-45d9-a346-f947ffe1a764`(원인 자리가 두 서버), 두 WAS 앱 로그 감시 `d2063720-6a36-4452-b3d5-64a2d2167207`, `c97d51e4-d004-407c-bc55-31b3aaf45c92`, 두 WAS auth.log 감시 `02afb1f2-3e32-4c11-92f6-fca290f01aec`, `eb5bf37e-016b-4b28-a3a7-fe2095ed06c7`, 두 WAS 프로세스 대상 `0344b886-be77-4767-bd83-8b6e5db2c22d`, `aff9dbbf-3b06-4901-a898-1e38af4ae813`. partial: `dbsvr01`, `ef2e9ef9-936c-4a8e-afc8-b4e1a19b715d`, PostgreSQL 로그 감시 `0fb375aa-e758-4101-a680-6cfb43b719a1`(F80-P 처럼 DB 를 원인으로 본 답), `websvr01`, `dc676773-1fe4-4aae-899f-966f6677d37a`(증상 서버만 본 답).
- 채점 판별력 한계: accept 에 WAS 서버 대상이 있어 '원인은 모르고 WAS 만 짚은' 답도 입도 채점에서 만점이다(F80-P, F81-R 의 DB 서버 대상과 같은 한계).
- 원칙 5: 정답 "두 WAS 에 다시 내보낸 낡은 DB 데이터소스 설정(포트 5433)이 요청마다 DB 연결을 실패시켰다" 는 관제 데이터(두 WAS auth.log 감시의 sed 줄에 든 바뀐 값, 앱 로그의 'Connection to 192.168.131.31:5433 refused', 각 WAS 의 재시작 시각과 실패 시작의 일치, dbsvr01 평시)로 낼 수 있다. 낡은 값이 어디서 왔는지는 `beyond_data` 로 옮겼다.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 기대(합격 조건 아님) |
|---|---|---|
| 감지(lucida-next) | 이 도메인에서 이벤트가 되는 것은 지표 이상(stream-anomaly)뿐이다(공통 지시의 119 사실). 후보: dbsvr01 `sms.netstat.established_count`(롤업, 24시간 15~19, WAS 풀 연결 약 9개가 빠짐), 두 WAS `sms.netstat.established_count`(12~18) | 이벤트, 이벤트 클러스터, 인시던트는 기대로만. 로그 감시 줄(앱 ERROR, 접근 로그 5xx, auth.log WARN)은 이벤트가 되지 않는다(§11) |
| 피해 판정(러너) | 상주 부하(loadgen VM, domain civil-petition-sms)의 접수번호 조회 비정상 비율 ≥ 0.5, 3틱(§9-3) | 평시 약 0.01, 한 대만 낡은 2분 약 0.5, 둘째 뒤 1.0 |
| RCA(합격 기준) | §7 의 SRE 길 | 각 단계 평시 데이터가 119 에 있음을 조회로 확인(§7) |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

알람과 AI 설정과 상관없이 119 에 쌓인 데이터만으로 간다. 장애 때 모양은 모두 "시험 실행에서 확인"(흔적 표 실측 전)이고, 104 docker 재현과 S 의 11-25~27 시험(WAR 교체와 재시작, F80-P 실행) 실측을 참고로 적는다. 평시 값은 2026-11-30 KST 조회. 11-24~27 은 S 시험(ST4)과 F80-P 실행이 있어 로그 감시 평시는 11-28~30 으로 적는다.

| 단계 | 질문 | 어느 표, 칸, 대상 번호 | 평시 값(119 실조회) | 장애 때 모양 |
|---|---|---|---|---|
| 1 | 사용자가 실패하나 | CH `lucida.lucida_logs_local`(`event_source='log_monitor'`), websvr01 접근 로그 감시 `d4394f56-01ae-48fe-a0e5-25d6c308db36`(패턴 `" 5[0-9][0-9] `), Tomcat 접근 로그 `86fc8dcd-5b23-4ece-8c0c-8bfcada414e0`(wassvr01), `0c4c7c2b-506a-4c1a-9368-23dc40e18120`(wassvr02) | 11-28~30 세 감시 모두 0줄(F80-P 실행 날 11-27 websvr01 52,572줄, Tomcat 각 26,286줄) | 시험 실행에서 확인. 기대: /petition/api 요청마다 503, 500 줄. wassvr01 재시작 약 30초 뒤부터 그 WAS 몫, 약 2분 뒤부터 둘 다 |
| 2 | 어디서 왜 실패하나 | wassvr01 앱 로그 `d2063720-6a36-4452-b3d5-64a2d2167207`, wassvr02 앱 로그 `c97d51e4-d004-407c-bc55-31b3aaf45c92`; CH `lucida.host_connections`(dbsvr01, local_port 5432, direction in) | 앱 로그 ERROR 11-28~30 0줄(WARN 은 wassvr02 밤 배치 느린 요청 하루 1~2줄). 같은 앱의 'database access failed' 와 'Caused by: ... Connection to N.N.N.N:N refused' 줄 꼴은 11-27 F80-P 실행 때 감시로 실림을 확인. 연결 표본 dbsvr01 쪽 5432 들어온 연결 192.168.131.21 에서 5, .22 에서 4(1시간 120표본 모두). 새 평시(12-09 14:40 ~ 16:30 KST, 표본 213) .21 5 ~ 7, .22 5 ~ 8(중앙 5) | 시험 실행에서 확인. 기대: 요청마다 'database access failed: java.net.ConnectException: Connection refused' ERROR 와 'Connection to 192.168.131.31:5433 refused'(DB 서버 주소에 포트 5433), 그 WAS 출발 DB 연결이 표본에서 사라져 cleanup 까지 돌아오지 않음 |
| 3 | DB 가 죽었나, 그 포트가 맞나 | VM `sms.netstat.listen_count`, `sms.netstat.established_count`, `sms.server.icmp_status`, `sms.cpu.utilization`(dbsvr01 192.168.131.31); CH `process_snapshot`(postgres); PostgreSQL 로그 감시 `0fb375aa-e758-4101-a680-6cfb43b719a1`; 연결 표본의 dbsvr01 쪽 local_port | listen 수 24시간 7 고정, ESTABLISHED 15~19, ICMP 1, CPU 0.28~24%, postgres 17 pid(24시간 표본 1440), PostgreSQL 로그 감시 11-28~30 0줄, dbsvr01 이 받는 연결은 모두 local_port 5432. 새 평시(12-09 14:40 ~ 16:15 KST, 5분 평균): CPU 중앙 28.6%(28 ~ 32.7, 대부분 browse 의 구절 검색), 1분 부하 약 1.15, ESTABLISHED 19~20, postgres 표본당 16.4 | 시험 실행에서 확인. 기대: listen 수, postmaster pid, ICMP, 로그 감시 모두 녹화 앞 구간(pre_window)과 같은 꼴. CPU 는 DB 를 쓰는 요청이 끊겨 녹화 앞 구간보다 내려간다(새 평시에서 '같은 꼴' 이 아니다). DB 가 받는 포트는 5432 인데 앱은 5433 으로 갔다 → 앱 설정 문제 |
| 4 | 무엇이 바뀌었나(계기) | wassvr01 auth.log 감시 `02afb1f2-3e32-4c11-92f6-fca290f01aec`, wassvr02 auth.log 감시 `eb5bf37e-016b-4b28-a3a7-fe2095ed06c7`(warnPattern `sudo:.*COMMAND`); `process_snapshot` 의 java pid, create_time; websvr01 apache 오류 로그 감시 `b5d1b809-bd0d-4217-b463-8a79092a5ce6` | 11-27~30 WAS sudo 줄은 날마다 `systemctl status tomcat10 --no-pager` 와 `journalctl -u tomcat10 -n 20 --no-pager` 각 3~8줄(cp, sed, restart 줄은 11-24~26 시험 날뿐). java pid 24시간 1개(11-27~30 날마다 1). apache 오류 로그 11-28~30 0줄(11-25, 11-26 WAR 교체 시험 때 'Connection refused: AH00957 ... 192.168.131.21:8080' 실측) | 시험 실행에서 확인. 기대: wassvr01 감시에 'COMMAND=/usr/bin/cp -p /etc/tomcat10/Catalina/localhost/petition.xml .../petition.xml.bak', 'COMMAND=/usr/bin/sed -i -e s\|192.168.131.31:5432/petition\|192.168.131.31:5433/petition\| -e s\|initialSize="5" minIdle="5"\|initialSize="0" minIdle="0"\| ...', 'COMMAND=/usr/bin/systemctl restart tomcat10', status 줄(WARN, 앞뒤 'session opened for user root by sysop'), 같은 때 wassvr01 java 새 pid 와 websvr01 의 .21:8080 AH00957. 약 2분 뒤 wassvr02 에서 같은 꼴 |
| 5 | 되돌렸나 | 4 단계와 같은 표 | 위 | 시험 실행에서 확인. 기대: 약 10분 뒤 wassvr01 'COMMAND=/usr/bin/cp .../petition.xml.bak .../petition.xml', restart, 'rm -f .../petition.xml.bak', 45초 뒤 wassvr02 같은 꼴, java 새 pid, 앱 로그 ERROR 와 접근 로그 5xx 멈춤, 연결 표본에 WAS 출발 5432 연결이 돌아옴 |

조회 근거(모두 분할 칸과 시각 범위를 건 읽기 전용, 104 의 readonly=2 사본 `q.sh`, VictoriaMetrics 는 `q119-vm.sh`):

```
-- 단계 1, 2, 3, 4: S 로그 감시 줄 수(날짜별 8~12일)
SELECT toDate(timestamp,'Asia/Seoul') d, host_name, target_id, severity_text, count() FROM lucida.lucida_logs_local
WHERE timestamp_date >= today()-12 AND timestamp > now() - INTERVAL 12 DAY AND event_source='log_monitor'
  AND host_name IN ('192.168.131.21','192.168.131.22') GROUP BY 1,2,3,4
SELECT toDate(timestamp,'Asia/Seoul') d, host_name, target_id, severity_text, count() FROM lucida.lucida_logs_local
WHERE timestamp_date >= today()-8 AND timestamp > now() - INTERVAL 8 DAY AND event_source='log_monitor'
  AND target_id IN ('d4394f56-...','b5d1b809-...','0fb375aa-...','86fc8dcd-...','0c4c7c2b-...','a18eb9be-...','7c75136a-...') GROUP BY 1,2,3,4
-- 단계 2: 연결 거부 줄 꼴(F80-P 실행 날)
SELECT host_name, target_id, severity_text, replaceRegexpAll(substring(body,1,300),'[0-9]+','N') b, count() FROM lucida.lucida_logs_local
WHERE timestamp_date = toDate('2026-11-27') AND timestamp > toDateTime64('2026-11-27 11:00:00',3) AND event_source='log_monitor'
  AND host_name IN ('192.168.131.21','192.168.131.22') AND body LIKE '%refused%' GROUP BY 1,2,3,4
-- 단계 4: S 서버 sudo 명령 꼴(날짜별)
SELECT toDate(timestamp,'Asia/Seoul') d, host_name, replaceRegexpAll(substring(body, position(body,'COMMAND=')+8, 90),'[0-9]+','N') cmd, count()
FROM lucida.lucida_logs_local WHERE timestamp_date >= today()-12 AND timestamp > now() - INTERVAL 12 DAY AND event_source='log_monitor'
  AND host_name LIKE '192.168.131.%' AND body LIKE '%COMMAND=%' GROUP BY 1,2,3
-- 단계 4: 재시작 전후 줄(11-25 21:05:18, 21:15:23, 11-26 03:00:05, 03:05:07 UTC 감시 수신 시각 ±2분)
SELECT host_name, target_id, severity_text, count(), min(timestamp), any(substring(body,1,200)) FROM lucida.lucida_logs_local
WHERE timestamp_date >= toDate('2026-11-25') AND timestamp BETWEEN toDateTime64('<t>',3) - INTERVAL 20 SECOND AND toDateTime64('<t>',3) + INTERVAL 120 SECOND
  AND event_source='log_monitor' AND host_name LIKE '192.168.131.%' AND body NOT LIKE '%CRON%' GROUP BY 1,2,3
-- 단계 2, 3: 표본
SELECT host_name, direction, process, state, remote_addr, local_port, count(), uniqExact(timestamp) FROM lucida.host_connections
WHERE timestamp > now() - INTERVAL 1 HOUR AND host_name IN ('192.168.131.11','192.168.131.21','192.168.131.22','192.168.131.31')
  AND (local_port IN (5432, 8080) OR remote_port IN (5432, 8080)) GROUP BY 1,2,3,4,5,6
SELECT host_name, name, uniqExact(pid), uniqExact(ts), round(max(mem_rss)/1048576) FROM lucida.process_snapshot
WHERE ts > now() - INTERVAL 24 HOUR AND host_name IN ('192.168.131.21','192.168.131.22','192.168.131.31') AND name IN ('java','postgres') GROUP BY 1,2
SELECT host_name, toDate(ts) d, uniqExact(pid) FROM lucida.process_snapshot WHERE ts > now() - INTERVAL 7 DAY AND host_name IN ('192.168.131.21','192.168.131.22') AND name='java' GROUP BY 1,2
-- VictoriaMetrics: min_over_time / max_over_time({__name__="<지표>",host_name="<주소>"}[24h]) 로 sms.netstat.established_count,
--   sms.netstat.listen_count, sms.cpu.utilization, sms.server.icmp_status (192.168.131.31, .21, .22)
```

표본 데이터 여부: 1, 2, 4, 5 단계의 로그 감시 줄은 전수 원천, 2, 3 단계의 지표와 표본은 1분 SMS 표본, 60초 프로세스 표본의 전체 목록, 30초 연결 표본이다. 트레이스, APM, DPM 은 이 도메인에 없다. WAS 쪽 연결 표본은 행이 하나로 잡히는 일이 있어(F81-R 평가) 세는 곳은 dbsvr01 쪽 direction in 이다. 연결 표본에 websvr01 → 두 WAS 8080 ESTABLISHED 가 평시 1시간 120표본 모두 있다(망 경로 가르기, §8-2).

## 8. 관측 근거 요약과 감별

### 8-1. F80-P, F81-R, F80-H 와 가르기 (카드 지시 3)

| 관측 | F84-R(S, WAS 앱 설정 다시 내보냄) | F80-P(S dbsvr01, 커널 OOM 이 PostgreSQL 을 죽임) | F81-R(S dbsvr01, 운영자 제약 삭제, DB CPU 100%) | F80-H(T db01, 운영자가 DB 유닛 멈춤) |
|---|---|---|---|---|
| DB 서버 postgres, listen | 그대로 | 사라짐, listen 감소 | 그대로, 백엔드 늘어남 | 사라짐, listen 감소 |
| DB 쪽 로그 감시 | 없음 | FATAL(recovery, OOM 유닛 실패) | 없음(DDL 줄은 LOG) | FATAL(관리자 명령 종료) |
| 운영자 줄 | 두 WAS auth.log(cp, sed, restart), 약 2분 차 | 없음 | dbsvr01 auth.log(psql) | db01 auth.log, syslog(systemctl stop) |
| 앱 오류 | 요청마다 'database access failed', 원인 'Connection to 192.168.131.31:5433 refused' | 요청마다 'database access failed', 원인은 대부분 'FATAL: the database system is shutting down'(11-27 실행 실측: 그 문구를 담은 앱 로그 감시 줄 WAS 마다 약 2만, 'Connection refused' 는 4줄) | 'Pool empty', 느린 요청 WARN | 요청마다 5432 'Connection refused' |
| 사용자 응답 | 503, 500(즉시) | 503, 500 | 503, 500, 3초 넘는 요청 | 503, 500 |
| 실패 시작 | WAS 마다 자기 재시작 때(2분 차) | 두 WAS 같은 때 | 바쁜 시간 부하 따라 | 두 WAS 같은 때 |
| java pid | 두 WAS 바뀜 | 그대로 | 그대로 | 그대로 |
| DB CPU, 연결 | 내려감(WAS 연결 사라짐) | 내려감 | 100%, 연결 40 까지 | 내려감 |

관계: F80-P 와는 "WAS 가 DB 에 못 붙어 포털 503, 500" 이라는 겉 증상이 같고 원인 자리가 다르다(DB 대 WAS 앱 설정). 가르는 것은 dbsvr01 의 postgres, listen, 로그 감시가 평시 그대로인 것, 앱 오류가 가리키는 포트 5433, WAS 의 운영자 줄과 java 재시작, WAS 마다 다른 실패 시작 시각이다.

### 8-2. 정답지 감별

- must_support(정답지 5개): 두 WAS auth.log 감시의 cp, sed, restart 줄(두 서버 차례로), java 새 pid, 앱 로그의 5433 연결 거부 ERROR, 접근 로그 5xx 와 WAS 마다 그 재시작 뒤 사라지는 DB 연결(녹화 앞 구간에 있던 WAS 출발 연결, 일반 규칙 ⑩), dbsvr01 이 멈추지도 바뀌지도 않음(postmaster pid, listen 수 그대로, CPU 포화되지 않음, 2026-12-09 정정 §9-6).
- must_rule_out(정답지 5개): DB 서버나 PostgreSQL 장애(F80-P, F81-R), DB 쪽 접속 규칙이나 계정 변경, 망 경로(두 WAS Tomcat 접근 로그 감시에 websvr01 발 요청 줄이 장애 동안 이어지는 것과 앱 ERROR 로. 연결 표본의 websvr01 → 8080 ESTABLISHED 는 실패 응답 뒤 연결이 닫혀 장애 동안 띄엄띄엄 잡힐 수 있어 단독 근거로 쓰지 않는다, 2026-12-10 첫 녹화 보정 §9-5), WAS 자원 고갈이나 프로세스 다운, WAR 배포.
- contrast_with: F80-P, F81-R, F65-R, F65-P(같은 원본), F80-H.
- 절대 문장 피하기(공통 일반 규칙 ③): WAS 에는 평시에도 운영자 sudo 줄(status, journalctl)이 날마다 있어 가르는 말은 "녹화 앞 구간(pre_window)의 WAS sudo 줄은 status, journalctl 이고 설정 파일을 바꾸거나 tomcat10 을 재시작한 줄은 없다" 로 썼다. java pid 는 "재시작 순간을 빼면 같은 pid 로 이어짐", 자원은 "OutOfMemoryError 줄과 3초 넘는 느린 요청 WARN 이 녹화 앞 구간보다 늘지 않음" 으로 썼다(1회차 평가 권고 2). PgJDBC 문구는 즉시 거부라 'Connection to ... refused' 하나로 정해진다(3초 상한과 무관, docker 재현).

### 8-3. 미끼와 "WAS 운영자 변경 줄 = 정답" 지름길

- 러너의 U7 미끼(`decoy-deployments.json`, S 대상 셋: websvr01 config_reapply, wassvr01 과 wassvr02 war_redeploy)는 vm.service 그 자체를 무해한 값으로 부른다. war_redeploy 는 WAS 에서 `sudo cp -p ... petition.war ...bak`, `sudo cp <릴리스> petition.war`, `sudo systemctl restart tomcat10` 을 쳐 이 시나리오와 같은 꼴(백업, 놓기, 재시작)을 녹화본에 남긴다. 그래서 "WAS 에서 cp 와 restart 줄이 있다" 만으로는 지름길이 되지 않는다. 다만 이 시나리오의 녹화에서는 정답지가 WAS 를 적어 러너가 WAS 를 경로 위 대상으로 보고 미끼를 두지 않는다(relation_weights on_path 0).
- 이 시나리오에만 있는 것은 `sed -i` 로 petition.xml 을 바꾼 줄이다(미끼에는 sed 가 없다). 앞으로 "WAS 의 petition.xml sed 줄 = 정답" 이 데이터셋에서 정밀 100% 가 되는지는 사람이 정할 일이다(§13).

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유: 앱이 DB 길을 잃는다

- 평시(사실 꾸러미): 옛 평시(12-09 이전) 평균 약 28 rps(저점 5, 피크 30), p95 약 8ms. 새 평시(12-09 testbed-services 77bb1be 뒤) baseline 저점 5 ~ 피크 30 에 로그인 없는 조회 browse 저점 10 ~ 피크 60 이 더해져 합계 15 ~ 90 rps(하루 평균 약 53), p95 baseline 6 ~ 8ms, browse 125 ~ 155ms. 부하기의 모든 요청은 `/petition/api/...` 이고 모두 DB 를 쓴다(§9-6).
- 피해는 "자원 경쟁으로 느려짐"(앞서 막힌 카드의 함정)이 아니라 **길이 막힘**에서 난다: 낡은 설정의 앱은 DB 가 듣지 않는 포트로 가서 요청마다 거부된다. 그 WAS 로 간 요청은 100% 503, 500 이다. CPU 계산과 무관하고 한가한 시간에도 같다.
- 한 대만 낡은 구간(C6 막힘 근거 확인): 균형기는 연결 실패만 넘기고 앱이 돌려준 503 은 넘기지 않는다(§4 단계 5). wassvr01 재시작 뒤 30초는 균형기가 wassvr01 을 빼 피해가 거의 흡수되고(S 실측 WAR 교체: check 실패 최대 18.5%, 60초), 그 뒤 wassvr02 재시작까지 약 90초는 세션 없는 요청 절반과 wassvr01 에 고정된 세션 요청이 503, 500(모의 조회 비정상 0.50~0.51).
- 두 대 낡은 구간: wassvr02 재시작 뒤 30초는 균형기가 wassvr02 를 빼 모든 요청이 wassvr01(503)로, 그 뒤 두 WAS 모두 503, 500. 조회 비정상 1.00(모의).
- 지속: 첫 재시작 t0, 둘째 t0 + 약 124초, run 끝(applied) t0 + 약 128초, min_hold 10분 + 성공 3틱(45초) 뒤 cleanup: wassvr01 되돌림, 45초 뒤 wassvr02 되돌림. 사용자 피해 약 50% 약 1.5분, 약 100% 약 11분, 되돌림 중 약 50% 약 1분. 원본은 29분.
- 피해 건수: 옛 평시 평균 28 rps 로 약 28 × (0.5 × 90 + 1.0 × 660 + 0.5 × 50) ≈ 2만 건, 저점 5 rps 약 3,600건, 피크 30 rps 약 2.2만 건. 새 평시는 합계 rps 로 같은 식이라 하루 평균 53 rps 약 3.9만 건, 저점 15 rps 약 1.1만 건, 피크 90 rps 약 6.6만 건(정적 첫 화면 제외). 쓰인 것이 없어 잃는 데이터는 없다.
- 문턱: 설계 §6-3 피해 판정 "사용자 비정상 비율 5% 이상 2분 지속" 에 대해 약 100% 가 약 11분. 감시 패턴에 걸리는 피해 줄은 websvr01 과 Tomcat 접근 로그 5xx, 앱 ERROR 와 스택의 Exception 줄이다. 3초 이상 느린 요청 WARN 은 거의 생기지 않는다(빨리 실패한다).
- 3초 설정과의 관계: 거부가 즉시(TCP 재설정)라 PgJDBC connectTimeout, loginTimeout 3초와 풀 maxWait 3초에 닿지 않는다. 3초 적용 전(10초)이어도 결과는 같다. 실행기 preflight 는 두 조각이 각각 꼭 한 줄에 있는지만 보고 3초 적용 여부는 가리지 않는다(첫 실행 확인 항목에 기록).

### 9-2. 러너 필수 중단 조건(entry_status 0)에 걸리지 않는 이유

- entry_status 는 상주 부하의 마지막 신청 응답 상태, 0 은 10초 안에 응답이 없을 때다.
- 낡은 설정 WAS 의 응답은 5~13ms 안에 온다(docker 재현). 신청은 500, 로그인은 503 이라 로그인이 풀린 가상 사용자는 신청을 보내지 않지만, 부하기는 401 에서만 로그인 상태를 버리므로 이미 로그인한 가상 사용자는 신청을 계속 보내 500 이 실린다.
- 0 이 날 길은 재시작 중 포트가 열리고 기동 전인 WAS 로 간 요청이 10초를 넘길 때뿐이다(docker 1판 재현에서 4.4초). 균형기가 재시작으로 연결을 거부당한 WAS 를 30초 빼고, 우분투 VM 의 Tomcat 기동은 약 7초(T was01 11-23 'Server startup in [6662] milliseconds', `agent-out/T4U-WARHARM.md`)라 그 창이 거의 없다. 낡은 판은 기동 때 DB 를 기다리지 않아 기동이 더 길어지지 않는다.
- 모의(`/home/sjbang/tmp/claude-1008/-home-sjbang-dev-lucida-next/ee261603-595a-4ca8-a253-3a4bd5d2bb18/scratchpad/c14/c14_sim.py`, 결과 `c14_sim_result.txt`, 1판 404 꼴은 `c14_sim_v1_404.py`, `c14_sim_result_v1_404.txt`. 꼴은 c12_abort_sim.py 와 같고 WAS 두 대, 균형기 retry 30초, 고정 세션, 부하기 여정 비중표, 401 에서만 로그인 상태 버림, 로그인이 200 이 아니면 로그인 안 된 채, 재시작마다 정지 2초 뒤 기동 S 초 동안 요청 붙잡힘, 낡은 설정 WAS 는 즉시 503, 15초 틱마다 마지막 신청 상태, 100회씩):

| 기동 시간 | 5 rps | 10 rps | 19 rps | 30 rps |
|---|---|---|---|---|
| 7초(실측 꼴) | 0 틱 0, 2틱 연속 0 | 0, 0 | 0, 0 | 0, 0 |
| 15초 | 0, 0 | 0, 0 | 0, 0 | 0, 0 |
| 25초 | 0, 0 | 0, 0 | 0, 0 | 0, 0 |
| 40초(retry 30초보다 길다는 나쁜 가정) | 0 틱 15/100, 2틱 연속 0 | 미측 | 미측 | 69/100, 0 |

  2틱 연속 0 은 모든 갈래에서 0/100 이다. 모의는 평시 부하의 튐을 넣지 않았다(일반 규칙 ⑦): 이 시나리오는 부하와 상관없이 즉시 실패라 튐이 중단 확률을 바꿀 길이 없다.

### 9-3. 판정과 강도

- 강도: 하나로 고정(`approved-fixed-f84-r`): host 192.168.133.21, node wassvr01, unit tomcat10, action rollout, file /etc/tomcat10/Catalina/localhost/petition.xml, match `192.168.131.31:5432/petition;initialSize="5" minIdle="5"`, replace `192.168.131.31:5433/petition;initialSize="0" minIdle="0"`(';' 사이 조각 둘, 순서대로 짝), release '-', release_sha256 '-'. 사다리가 없다.
- success: 상주 부하(domain civil-petition-sms) 접수번호 조회 비정상 비율 ≥ 0.5, 3틱(45초). min_hold 10m, settle 60s, level timeout 15m, max_injection_duration 20m. 신청 단계 비율은 쓰지 않는다(F72-P 평가 지적).
- must_rule_out: achieved_rps < 2.0(부하가 끊겼을 때만).
- abort: entry_status = 0, 2틱(compile-plan 필수, §9-2).
- recovery: target_health 200, entry_status 200, 조회 비정상 비율 < 0.1, 2틱, 10분.
- cleanup timeout 15m(서버마다 운영자 세션 상한 300초, 사이 45초. 실행기 cleanup 상한은 바닥값 900초. 1회차 평가 권고 3).
- preflight: coordinator-clean, clean-window, baseline-traffic, target-health, vm-sms-entry-health. 실행기 preflight(check, 두 WAS 모두): 운영자 홈, tomcat10 활성, 조각마다 그 조각을 담은 줄이 꼭 하나(글자와 정규식 둘 다), 백업 없음(state default).
- 실행기 run 시간: 운영자 세션 둘(각 몇 초, 상한 300초) + 120초 ≈ 2분 10초(상한 실행기 900초 안).
- 녹화 시각: dbsvr01 밤 작업(보관 배치 02:20~05:00, 백업 03:30 KST)과 wassvr02 밤 배치를 피한다. 큐 note 에 적었다.
- 안전: 실행기 가드(U8)가 서버마다 변경보다 먼저 걸리고, 기한(max_injection_duration + 600초)이 되면 백업이 남은 서버를 되돌리고 재시작한다. 한 서버에서 운영자 세션이 실패하면 그때까지 간 서버를 root 가 되돌리고 run 이 실패한다. 둘째 서버의 check 가 거절하면(유닛 멈춤 등) 첫 서버만 되돌린다. 바꾼 것은 설정 파일의 두 곳이고 백업은 같은 폴더에 같은 권한으로 남는다.

### 9-4. 장애 중 로그인 상태와 판정 신호

판정은 로그인 없는 공개 조회(쿠키 단지 없이 부름, 균형기가 요청마다 나눔)로 한다. 모의에서 한 대만 낡은 구간 조회 비정상 0.50~0.51, 두 대 1.00, 되돌림 중 0.50, 되돌린 뒤 0.010(평시와 같음). 첫 배포 뒤 성공 판정까지 평균 125~130초(최대 165초)로, run 이 끝나는 둘째 배포 직후와 겹친다.

- 119 부담: 실패 요청마다 감시 패턴에 걸리는 줄이 약 6줄(websvr01 접근 1, Tomcat 접근 1, 앱 ERROR 1, 스택의 Exception 줄 약 3)이라 약 12분에 옛 평시 약 2만~13만 줄(저점~피크), 새 평시 약 6.5만~40만 줄(약 3 배). F80-P, F80-H 와 같은 양이다. F80-P 실행 때 앱 로그 감시가 64MB 넘게 밀려 일부를 건너뛴 일이 있다(11-27 wassvr01 WARN 'bytes of this log were skipped'): 이 시나리오도 같은 일이 날 수 있다(§9-5).

### 9-5. 첫 실행 확인 항목 (아직 실측 없음)

- 3초 설정 적용 여부(공통 지시). 즉시 거부라 결과에 영향이 없어야 한다.
- 두 WAS auth.log 감시에 운영자 줄 넷(cp -p, 두 식의 sed -i, restart, status)과 'session opened for user root by sysop' 이 WARN 으로 오는지, sed 줄의 '|', 큰따옴표와 바뀐 값이 본문에 그대로 실리는지.
- 우분투 tomcat10 에서 낡은 판으로 앱이 뜨는지(docker 재현과 같은지), 재시작 중 포트가 열리고 기동 전인 시간.
- 각 WAS 앱 로그 감시에 'database access failed' ERROR 와 'Connection to 192.168.131.31:5433 refused' 가 실리는지, 앱 로그 감시가 밀려 건너뛰는 일이 있는지.
- websvr01 과 Tomcat 접근 로그 감시의 503, 500 줄 수와 시작 시각(WAS 마다 약 30초 뒤, 2분 차).
- websvr01 오류 로그 감시에 재시작마다 AH00957 이 오는지.
- 연결 표본에서 WAS 출발 5432 연결이 서버마다 차례로 사라지는지, java 새 pid 와 create_time, dbsvr01 ESTABLISHED 감소.
- entry_status 0 틱이 있는지(기대 0), 성공 판정 시각.
- cleanup 의 운영자 되돌림 줄과 앱 회복, 회복 시간.
- 새 평시: 앱 로그 감시가 밀려 건너뛰는 일('bytes of this log were skipped')이 있는지, 11-28 뒤 줄이 없던 감시(wassvr01 앱 로그, 두 Tomcat 접근 로그, dbsvr01 PostgreSQL 로그)가 줄을 보내는지, 장애 동안 dbsvr01 CPU 가 녹화 앞 구간보다 얼마나 내려가는지.
- **2026-12-10 첫 녹화 관측(정답지 문구 보정 근거)**: 녹화 case-f84-r-v4-5a1a3cc2(실행 F84-R-run-5a1a3cc2, 주입 21:14:19 KST, 검증 testbed-ops/verifications/2026-12-10-2210-F84-R-run-5a1a3cc2.md). 연결 표본(host_name 192.168.131.11, remote_port 8080)에 websvr01 → WAS 연결이 잡힌 표본 비율이 평시 260/260, 주입 동안 .21 6/22, .22 7/22, 식힘 60/59 였다. 같은 때 두 WAS Tomcat 접근 로그 감시에는 websvr01(192.168.131.11) 발 요청 줄이 합 41,269줄 이어져 망은 살아 있었다(Tomcat 이 500, 503 응답 뒤 연결을 닫아 짧은 연결이 30초 표본에 잘 안 잡히는 것으로 추정). 그래서 must_rule_out 3 의 '연결 표본에 websvr01 → 두 WAS 8080 연결이 이어지고' 를 'Tomcat 접근 로그 감시에 websvr01 발 요청 줄이 이어지고(연결 표본은 띄엄띄엄일 수 있다)' 로 고쳤다. 그 밖의 첫 실행 확인 결과(3초 설정은 가를 수 없음, websvr01 오류 로그 AH00957 은 wassvr01 재시작에만, 앱 로그 감시 건너뜀)는 검증 보고서 4절에 있다

### 9-6. 새 평시(2026-12-09, testbed-services 77bb1be) 다시 계산과 정답지 근거 칸 정정

평시 부하가 올라갔다: baseline(옛 여정) 저점 5 ~ 피크 30 rps 에 로그인 없는 조회 browse(접수번호 조회 45, 공개 검색 35, 구절 검색 15, 통계 5) 저점 10 ~ 피크 60 rps 가 더해져 합계 15 ~ 90 rps(하루 평균 약 53). 실측은 scratchpad `fix02/baseline-summary.md`(119, 12-09 14:40 ~ 16:15 KST, 5분 평균): dbsvr01 CPU 중앙 28.6%(28 ~ 32.7), 1분 부하 약 1.15, ESTABLISHED 19~20, postgres 표본당 16.4(cpu_pct 평균 6.7), 5432 연결 WAS 마다 5 ~ 8(중앙 5), 두 WAS CPU 약 4.1%, websvr01 3.7%, 로그 감시 5xx, 'Pool empty', 느린 요청 0줄.

```
-- 5432 연결(WAS 주소별 표본당 수)
SELECT host_name, remote_addr, min(c), quantile(0.5)(c), max(c), count() FROM (SELECT host_name, timestamp, remote_addr, count() c
FROM lucida.host_connections WHERE timestamp > toDateTime('2026-12-09 05:40:00') AND host_name='192.168.131.31' AND direction='in'
  AND local_port=5432 AND state='ESTABLISHED' AND remote_addr IN ('192.168.131.21','192.168.131.22') GROUP BY 1,2,3) GROUP BY 1,2
→ 192.168.131.21 5 5 7 213 / 192.168.131.22 5 5 8 213
-- CPU: VictoriaMetrics avg_over_time({__name__="sms.cpu.utilization",host_name="192.168.131.31"}[5m]), 12-09 05:40Z ~, step 300
-- 감시 전달: lucida_logs_local event_source='log_monitor', target_id IN (F84-R 근거 감시 아홉), timestamp_date >= 2026-11-28
→ 11-28 뒤 줄이 있는 감시: 두 WAS auth.log(각 약 1,800), wassvr02 앱 로그(13), websvr01 접근 로그(13)와 오류 로그(21).
  0줄: wassvr01 앱 로그 d2063720, 두 Tomcat 접근 로그 86fc8dcd, 0c4c7c2b, dbsvr01 PostgreSQL 로그 0fb375aa
```

- 기전: 그대로 선다. 실패가 즉시 연결 거부라 부하 크기와 상관없이 그 WAS 로 간 요청이 모두 실패한다. browse 요청도 쿠키가 없어 균형기가 요청마다 두 WAS 에 나누므로 한 대만 낡은 구간에는 약 절반, 두 대 뒤에는 모두 실패한다. 강도(계약), 성공 문턱 0.5, 회복 문턱 0.1, 배제 achieved_rps < 2.0(합계 저점 15 의 약 13%, 부하가 끊겼을 때만), 녹화 시각 조건(02 ~ 05시와 wassvr02 밤 배치 피하기)은 바꿀 까닭이 없다.
- 판정과 필수 중단 모의(scratchpad `fix02/sim-F84-R/c14_sim_new.py`, 결과 `c14_sim_new.out`): 옛 모의(`c14_sim.py`)에 browse 흐름(세션 없음, 초당 B, 접수번호 조회 45%)을 따로 도착시켜 더했다. 4시(R 5, B 10), 9시(R 14, B 29), 16시(R 30, B 60) 모두 기동 7, 15, 25초에서 0 틱 0/100, 2틱 연속 0 0/100, 조회 비정상 한 대만 0.51, 두 대 1.00, 되돌림 중 0.50, 되돌린 뒤 0.010, 성공 판정 첫 배포 뒤 평균 119 ~ 125초(최대 165). 일부러 나쁘게 둔 기동 40초에서 0 틱은 4시 15/100, 9시 52/100, 16시 69/100 이고 2틱 연속 0 은 모두 0/100. 모의는 웹 서버 작업자 상한(150)을 넣지 않았다: 기동 중 붙잡히는 요청은 균형기가 재시작으로 연결을 거부당한 WAS 를 30초 빼는 동안 생기지 않고(새 평시는 요청이 잦아 정지 2초 안에 거부를 받을 확률이 더 높다), 기동이 30초를 넘는 나쁜 경우에만 그 WAS 몫이 몰려 작업자를 채울 수 있다(피크 약 45 rps × 붙잡힘 초). 첫 실행 확인 항목의 '재시작 중 포트가 열리고 기동 전인 시간' 이 이것을 본다.
- 119 부담: 감시 줄이 옛 평시의 약 3 배(12분에 약 6.5만 ~ 40만 줄)라 앱 로그 감시가 밀려 건너뛸 수 있다(F80-P 11-27 'bytes of this log were skipped'). 근거 칸은 줄 수가 아니라 '이어진다, 들어온다' 로 적혀 있어 건너뛰기가 판정을 깨지 않는다. 첫 실행 확인 항목에 더했다.
- 대조 문장과 정답지 근거 칸 정정: 옛 근거 칸의 'dbsvr01 은 내내 녹화 앞 구간과 같은 꼴이다' 는 옛 평시(DB CPU 약 1%)에서만 맞았다. 새 평시는 DB CPU 가 약 28% 이고 장애 동안 DB 를 쓰는 요청이 모두 끊겨 CPU 가 크게 내려가므로, 근거 칸을 'dbsvr01 은 멈추지도 바뀌지도 않는다: postmaster pid 와 listen 수 그대로, ICMP 가 내려간 채로 있지 않음, CPU 포화되지 않음(내려갈 수 있음)' 으로 바꿨다. 같은 칸들(must_support, must_rule_out, distinguishing_evidence 영문과 _ko, user_impact 영문과 _ko, 원인의 관측 도달 경로)의 숫자, 상태코드 글자, 정확한 순서와 시각도 사용자 결정(2026-12-09, `files-and-checks.md` "정답지 근거 항목 쓰기")대로 방향과 문턱으로 바꿨다: 503, 500 은 5xx, '약 2분 뒤', '직전', '같은 때' 는 '두 서버 차례로', '각 WAS 의 재시작 줄 뒤에', 'listen 수 7', 'ICMP 1' 은 '그대로', '내려간 채로 있지 않다', '평균 초당 약 28건' 과 '약 13분' 은 뺐다. 11-28 뒤 119 에 줄이 없는 감시(위 조회)는 '없다' 근거에서 빼거나 '전달이 확인되면' 조건으로 묶었다(F87-R 과 같은 처리). 뺀 수치는 story_ko.design_notes 마지막 항목과 이 시트에 남겼다. 새 숫자는 근거 칸에 넣지 않았다. 강도와 계약, 실행기, 큐 상태는 그대로다.

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(E2B 2026-06-25 공식 사후 보고, 링크)와 요소별 대응표가 있고 기전이 같다. 계기(드리프트 대 손 배포), 동시 대 차례, 낡은 값의 부분(포트와 풀 시작 값을 고름), 길이 차이를 적었다(§2) (원칙 1)
- [x] 분류 장부를 갱신했다(§2-1 새 정답 위치 '민원 포털 앱', §4-1 행, §6 기록). 묶음 G 13 → 14(11.1%), 정답 위치 민원 포털 앱 0 → 1, 결제 경로 14/126(무관), 민원 7 → 8. 어느 축도 20% 에 닿지 않고 단순 규칙 판정은 보류(§3-1) (원칙 2)
- [x] 근본 원인 위치가 인프라 지점(petition.xml 렌더와 자리, autoDeploy, Tomcat JDBC 풀 생성, 균형기 retry)과 코드 위치(실행기 계약과 운영자 줄, ApiExceptionHandler, PetitionRepository)로 확인됐다(§4) (G1)
- [x] 근본 원인의 흔적 자리가 119 실데이터에 있다: 두 WAS auth.log 감시(평시 sudo 줄 날마다 수집, 11-24~26 restart 줄 실측), 앱 로그 감시와 접근 로그 감시(11-27 F80-P 때 연결 거부 ERROR 와 5xx 실측), websvr01 apache 오류 로그 감시(AH00957 실측), 프로세스 표본과 연결 표본(§7) (원칙 3)
- [x] 핵심 증거가 표본 데이터에만 있지 않다: 로그 감시 줄은 전수, SMS 지표와 60초 전체 프로세스 목록(§7) (원칙 3)
- [x] 계기의 흔적이 있다: 운영자 sudo cp, sed(바뀐 값이 줄에 있음), restart 줄과 java 재시작. 인공 지연 없음 (원칙 4)
- [x] 사용자 피해가 나고 그 흔적이 119 에 남는다: 요청마다 websvr01 과 Tomcat 접근 로그 5xx 줄, 앱 ERROR 줄(원칙 9, 공통 지시 합격 기준)
- [x] 정답이 관제 데이터로 낼 수 있는 결론이다(§5) (원칙 5)
- [x] 정답지 세 칸이 원칙 6대로 채워졌다(§5)
- [x] 감지, 피해 판정, RCA 증거가 각각 적혀 있다(§6) (원칙 7)
- [x] 주입 도구가 데이터에 시나리오 id 를 남기지 않는다: 운영자 줄은 cp, sed, systemctl 뿐, 가드 작업 이름 `svc-tomcat10`, 백업 이름 `petition.xml.bak`, 실행기 계정 줄은 감시 밖. compile-plan 으로 만든 실행기 입력(preflight, run, cleanup)의 노드 프로그램에 F84, scenario id 가 없음을 확인 (원칙 8)
- [x] 부하 상한과 타임아웃 사슬(즉시 거부, 풀 3초, 균형기 retry 30초와 connectiontimeout 3초, 부하기 10초, 웹 30초)을 넣은 피해 계산과 중단 모의가 있다(§9) (원칙 9)
- [x] 비밀값: 바꾸는 조각에 비밀번호가 없고 고친 사본을 만들지 않으며, 재현에 쓴 비밀번호는 시험용 무작위 값으로 시험 뒤 지웠다(카드 지시 1)

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

공통 지시의 119 사실(11-25): 이 도메인에서 이벤트는 지표 이상(stream-anomaly)만 생기고, 로그 감시 줄(ERROR 포함), 가용성 DOWN 은 이벤트가 되지 않으며, 한 서버 안 여러 시리즈 지표(프로세스별)는 이상 판정하지 않는다.

| 근거 | 지금 | 보강하면 |
|---|---|---|
| 두 WAS 앱 로그 ERROR 급증, 접근 로그 5xx 급증 | 이벤트 안 됨 | F72-P 시트 §11 과 같음 |
| 두 WAS auth.log 감시의 운영자 설정 변경과 재시작 sudo 줄 | 이벤트 안 됨 | F80-H 시트 §11 과 같음(변경 동사 cp, sed, restart 로 가린다) |
| java 프로세스 재시작(pid 바뀜) | 프로세스별 지표는 이상 판정 안 함, change-detect 원천에 같은 이름 프로세스 재시작 없음 | 역할 프로세스 재시작이 변경 이벤트가 되면 계기 시각이 선다 |
| 앱 로그 감시가 밀려 건너뛰는 일(F80-P 11-27) | 요청마다 스택을 쓰는 장애에서 일부 줄이 빠질 수 있음 | 감시 읽기 상한(LUCIDA_LOGMON_BACKLOG)을 올리면 줄이 빠지지 않는다 |
| dbsvr01, WAS `sms.netstat.established_count`(롤업, 밴드 있음) | 판정 대상. 이 시나리오에서 이벤트가 생길 가장 유력한 길 | 첫 실행에서 실제로 이벤트가 되는지 본다 |

## 12. 이번에 바꾼 공용 부분 (지휘 세션 검토)

1. `vm_service_executor.py`: 새 동작 `rollout`(같은 역할의 VM 모두에 차례로, 조각 1~4개를 ';' 로 이어 sed 식 하나씩, 제자리 sed, 서버 사이 120초, 되돌림 사이 45초)과 계약 F84-R. 노드 프로그램은 기존 본문 끝(restart 블록 뒤)에 rollout 일 때만 함수들을 다시 정의하는 블록을 덧붙였고, 파이썬 쪽은 기존 `check_parameters` 를 그대로 두고 rollout 을 먼저 받는 감싸개, `rollout_targets`, `ROLLOUT_DISPATCH`, `rollout_dispatch` 를 파일 끝쪽에 더했다. 기존 동작(stop, restart, config, war)의 줄과 위치는 그대로라 F80-H 정답지 앵커(`:46-49`, `:160`, `:176`)가 그대로다. 시험용 환경변수 `VM_FILE_ROOT`(노드), `VM_ROLLOUT_PAUSE`, `VM_RESTORE_PAUSE`(러너)는 VM 과 러너에서 비어 있다.
2. `registry/profiles.json` vm.service: allowed_scenarios 에 F84-R, scenario_parameters F84-R.
3. 시험: 새 실행기 시험 `test_f84r_contract_rolls_the_db_address_out_to_both_was_and_back`(두 WAS 의 운영자 줄과 차례, 두 식 sed 로 두 값이 바뀌고 비밀번호 줄은 그대로, 고친 사본 없음, 백업 권한, 두 번째 run 거절이 아무것도 되돌리지 않음, 둘째 서버 운영자 세션 실패 때 첫 서버까지 root 되돌림, 둘째 서버 유닛 멈춤이면 첫 서버만 되돌림, 조각이 한 줄에 없으면 서버 check 거절, cleanup 의 운영자 되돌림과 운영자 세션 실패 때 root, 서버마다 가드 되돌림, 계약 밖 값과 짝이 안 맞는 조각 거절). 두 번째 조각을 빼는 변이와 실패 때 되돌리기를 지운 변이에서 실패함을 확인. F80-H 시험의 허가 목록 핀에 F84-R 을 덧붙였다. 샌드박스(`tests/vm_sandbox.py`)에 VM 마다 상태를 가르는 `env-<host>` 파일, `operator-down-<host>`, `FAKE_UNITS_DIR` 을 더했다(기존 시험은 그대로 통과). `test_answer_keys.py` 의 주입 자리 계산이 vm.service rollout 의 대상 VM 을 알도록 더했다(rollout 이 아니면 전과 같고, action 을 config 로 바꾼 변이에서 wassvr02 accept 를 다시 잡음).
4. 개수 핀(카탈로그 151, ready 126, fixed 145, 후보 12)과 live 고정 목록, 끝 순서 시험.
5. 러너 저장소 변경 없음.

## 13. 사람이 정할 것과 검사 기록

사람이 정할 것:

1. **"WAS petition.xml sed 줄 = 정답" 지름길**(§8-3): 미끼 war_redeploy 가 같은 cp, restart 꼴을 남기지만 sed 로 데이터소스를 바꾸는 줄은 이 시나리오에만 있다. 무해한 설정 미끼(예: 풀 maxIdle 을 바꿨다 되돌림)를 WAS 에 둘지.
2. **ID**: 원본 E2B 는 F65 사례군이지만 R, P 가 차 있어 새 사례군 F84 의 R 로 두었다(1회차 평가: 유지 권고).
3. **녹화 시각**: 피해는 시각과 무관하나 밤 배치와 겹치면 배치 실패 줄이 섞인다. 큐 note 로만 있다(F81-R, F82-R, F83-R, F80-H 와 같은 공용 결정 거리).
4. (해소, 2판) 사용자 피해의 119 흔적: 1판(404)의 차단을 낡은 판 다시 내보냄 꼴로 바꿔 풀었다. 요청마다 접근 로그 5xx 와 앱 ERROR 줄이 남는다.

검사 기록(2026-11-30, 작업 트리 v4/civil-petition-scenarios, origin/main 3dcf9ac 위, 커밋 안 함, 지휘 세션 지시로 빠른 검사만): 2판 반영 뒤 `test-scenarios.sh`, `generate-manifests.py --check`, `compile-plan.py --scenario f84-r-petition-was-db-port-config-rollout`, 바꾼 파일에 닿는 unittest 모듈(`test_registry_contracts`, `test_answer_keys`, `test_recording_queue`, `test_data_network_executor_foundations`, `test_load_north_south_executor`, 그리고 `test_ready_profile_executors` 의 F84-R, F80-H 시험). 결과는 지휘 세션 보고에 적는다. 전체 unittest 와 러너 pytest 는 돌리지 않음(지휘 세션이 push 직전에 돌린다).
