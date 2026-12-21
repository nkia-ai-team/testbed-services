# F94-P 설계 시트: 민원 포털(T) 웹 서버 균형기에 정상 404 에도 켜지는 차단 조건

> 상태: 후보(ready, stage candidate, 녹화 대기). 반복 19(2026-12-22 KST, 12-21 재개 실행, 지휘 세션 지시 'civil-petition 쪽 2' 의 첫째).
> 정답지 `scripts/scenarios/registry/scenario-metadata.json` F94-P, 진행 대본 `registry/controllers.json` F94-P,
> 주입 계약 `scripts/scenarios/profiles/vm_service_executor.py:704-710`(CONTRACTS["F94-P"], 설명 주석 `:695-703`).
> F94-R(SMS 전용 포털, 정식, 녹화 case-f94-r-v4-0d11224d)과 같은 장애의 SMS + NMS 테스트베드 판이다. 기전, 수단, 강도, 피해 계산은
> F94-R 설계 시트(`design-F94-R-sheet.md`)를 그대로 따르고, 이 시트는 T 에서 다른 것(관측 통로, 주소, 대상 번호, 시각 창, 로그 꼬리)과 그 근거를 적는다.

## 1. 한 문단 요약과 비유

민원 포털(civil-petition, SMS + NMS 테스트베드)의 웹 서버(Apache, web01, 192.168.124.11)는 mod_proxy_balancer 로 /petition/ 을 라우터(Linux, rt-core01) 건너 WAS 두 대(Tomcat, was01, 192.168.125.11, was02, 192.168.125.12)에 나눈다. 운영자 sysop 이 web01 에 로그인해 균형기를 빨리 실패하는 차단기(서킷브레이커)처럼 쓰려고 `ProxyPass "/petition/" "balancer://wascluster/petition/" timeout=30` 의 인자에서 구성원을 기다리는 `timeout=30` 자리에 `failonstatus=404 forcerecovery=Off` 를 넣고 apache2 를 재시작한다. 포털의 접수번호 조회는 없는 번호에 404 를 정상 결과로 돌려주므로(조회 약 백 번에 한 번), 멀쩡한 WAS 가 404 를 줄 때마다 30초씩 빠지고 남은 WAS 도 곧 빠지며, 둘 다 빠진 동안 Apache 가 WAS 에 묻지 않고 /petition/ 요청에 바로 503 을 준다. WAS, DB 서버(PostgreSQL, db01, 192.168.126.11), 라우터와 링크는 멀쩡하다.

비유: 건물 출입문 경비가 "문제 있는 창구로는 손님을 보내지 말라"는 지시를 받았는데, "없는 서류입니다" 라는 평범한 안내를 문제 신호로 적어 받았다. 창구 두 곳이 번갈아 그 안내를 하자 경비가 두 창구를 모두 닫고 손님을 문 앞에서 돌려보낸다. 이번 건물은 경비 일지(syslog)가 본사로 바로 올라가는 건물이다.

## 2. 원본 사례

- **Spreedly, 2022-03-28**, 상태 페이지 사고 "Degradation of service with Adyen gateway", 사후 보고 "Circuit Breaker Triggered at Lower than Intended Threshold for Adyen Gateway"(게시 2022-04-08). 링크: https://status.spreedly.com/incidents/yplj1mlfrvsl (자료 문서 `docs/ref-real-world-incidents.md` M23 에 있음, 이번에 바꾸지 않음)
- 원문 사실(F94-R 시트 §2 에서 옮김, 원문 문장 그대로): 평시에 "'Circuit Breakers' to manage traffic flow" 를 "when a downstream gateway is producing too many failures, or consuming too many resources" 하려고 쓴다. 2022-03-28 18:45 ~ 19:22 UTC "the Circuit Breaker for the Adyen Gateway erroneously activated" 해 "some customers to receive an HTTP 503 error in response to their request". 복구: "We discovered an errant configuration in the Circuit Breaker and took steps to address it, returning systems to normal operation." 후속: "We've undertaken a tech initiative to reexamine how Circuit Breakers are configured and their optimal use going forward." 설정값과 탐지 경로는 보고에 없다.
- 같은 원본을 쓴 기존 시나리오: F64-R, F64-P(정식, 쿠버네티스 resilience4j 느린 호출 임계), **F94-R**(정식, SMS 전용 포털 websvr01, 이 시나리오와 같은 계약 꼴). 이 시나리오는 F94-R 의 T 판이라 사례군 F94 의 P(S 문서 `spec-testbed-sms-only.md` §2-4 쌍 후보, F86-H 와 F86-P 의 선례: 같은 장애의 다른 테스트베드 판을 P 로 둠)로 둔다.

### 요소별 대응표

| 요소 | 원본(Spreedly 2022-03-28) | 테스트베드 재구성(F94-P) |
|---|---|---|
| 촉발 계기 | 서킷브레이커의 잘못된 설정("an errant configuration in the Circuit Breaker") | 운영자가 web01 /petition/ 균형기 줄 인자를 빨리 실패하는 차단기 꼴(`timeout=30` 자리에 `failonstatus=404 forcerecovery=Off`)로 바꾸고 apache2 재시작 |
| 원인이 된 결함 | 브레이커가 의도보다 낮은 문턱에서 작동("Triggered at Lower than Intended Threshold") | 실패로 세는 조건이 정상 응답 404 라 의도한 문턱(WAS 가 정말 고장 남)보다 훨씬 낮다 |
| 전파 경로 | 브레이커가 멀쩡한 하류(Adyen 게이트웨이)로 가는 요청을 막음 | 균형기가 멀쩡한 WAS 를 번갈아 빼고 둘 다 빠지면 되살리지 않아 포털 요청을 막음 |
| 사용자 증상 | 일부 고객 요청이 HTTP 503 | 두 WAS 가 함께 빠진 토막 동안 포털 요청이 웹 서버의 5xx(설계 503), 몫은 요청량에 비례 |
| 원본의 탐지 경로 | 보고에 없음 | (재구성) 119 syslog(web01)의 운영자 로그인, sudo 줄, apache2 유닛 줄, web01 Apache 오류 로그 감시의 failonstatus 줄과 'All workers are in error state' 줄, 접근 로그 5xx |
| 완화와 복구 | 설정을 바로잡아 정상 운영으로 되돌림 | 운영자가 백업을 되돌리고 apache2 를 다시 재시작(cleanup) |

### 원본과 재구성의 차이(숨기지 않음)

F94-R 시트 §2 의 차이 1 ~ 5 가 그대로다(설정값은 원본에 없어 '정상 응답 하나에도 켜지는 조건' 을 고름, 원본은 고객 일부이고 재구성은 포털 앞단이라 전체가 토막으로 막힘, forcerecovery=Off 를 함께 넣음, 균형기 timeout=30 을 뺌, 증상 성격 같음). 더하는 차이:

6. 재구성의 웹 서버와 WAS 사이에 라우터가 있다. 이 장애는 라우터를 건드리지 않고, Apache 가 WAS 로 보내지 않은 요청에는 라우터를 지나는 흐름도 없다.

## 3. 숫자 근거 (원칙 2)

`python3 ~/.claude/skills/testbed-scenario-create/scripts/scenario-stats.py <WT>`(2026-12-22 KST 00:4x, 후보 넣기 전 → `--candidate F94-P`):

- 서비스(정식 + 후보): civil-petition 27, commerce 40, core-banking 39, food-delivery 39 → 민원이 가장 적다(지휘 세션이 civil-petition 쪽을 지정).
- 묶음 G(설정 오배포): 정식 + 후보 21(145 중 14%) → 22(146 중 15%), 20% 미만. 다른 묶음 최대 J 21(14%).
- 정답 위치 민원 웹 서버: 2(F39-P, F94-R) → 3(2%). 최대 정답 위치 노드, 디스크 15(10%). 결제 경로 14(9%) 그대로.
- 단순 규칙 적중률(`--candidate F94-P`): 판정 **통과**. 변경 원인 몫 24/41 → 25/42(59.5%), 규칙 1, 2, 6 정밀 25.0% 그대로(미끼와 함께 23.1%), 규칙 5 48.8% → 47.6%.
- 고른 이유: 민원 T(civil-petition) 정식 + 후보 15개의 정답이 DB 서버(인스턴스, 표, 계정, 그 위 작업, 디스크와 메모리) 9, 라우터 4, 웹 서버 1(F39-P), WAS 1(F55-P)이라 "T 포털이면 DB 나 라우터" 지름길이 생기고 있다. 웹 서버 원인을 더하는 것이 T 안의 쏠림을 가장 많이 줄인다. 또 같은 web01 의 같은 ProxyPass 줄을 바꾸는 F39-P(대상 주소 오류)와 같은 증상 다른 원인(오류 로그 까닭으로만 갈림)이라 관제 AI 가 "web01 설정 변경이면 대상 주소 오류" 로 외우지 못하게 한다.

## 3-1. 후보 목록 (3단계, 버린 이유 포함)

부품 지도의 T 부품(라우터, 웹, WAS, DB, 링크)과 원본 자료 M1 ~ M23 의 기전에서 출발했다. 지휘 세션이 넘긴 폐기 후보(F91-R, F93-R, F99-R, F72-Q)와 같은 원본, 같은 주입은 넣지 않았다.

| # | 후보(실제 기전 × 부품) | 원본 | 결과 |
|---|---|---|---|
| 1 | web01 균형기 차단 조건이 정상 404 에 켜짐(G, 민원 웹 서버) | Spreedly 2022-03-28 | **채택(F94-P)** |
| 2 | rt-core01 conntrack 표 가득 참(router.resource conntrack, 노드) | 공식 사후 보고 못 찾음(웹 검색 2회, 2026-12-22: 벤더 KB, 문제 해결 글뿐) | 원칙 1. 거부 목록 2026-10-09, 10-11 의 같은 벽 |
| 3 | rt-core01 CPU 포화(감시 작업이 프로세스를 끝없이 띄움, router.resource cpu) | Open Telekom Cloud 2019-03-30 | 원칙 9: 패킷 전달은 커널 softirq 라 사용자 공간 busy loop 로 피해가 거의 안 남(F55-P 시트 §3-1 의 같은 결론) |
| 4 | db01 위 일회성 작업이 프로세스를 끝없이 띄워 CPU 포화(vmhost.job) | Open Telekom Cloud 2019-03-30 | 원칙 9: systemd 가 서비스(cgroup)마다 CPU 를 고르게 나눠 PostgreSQL 몫이 남음(vm-testbeds.md 피해 계산, F80-R 시트 같은 벽) |
| 5 | WAS 데이터소스 풀 상한(maxActive)을 줄인 설정 롤아웃(E+G, 민원 포털 앱) | GitLab.com 2021-07-27 production#5238(리팩터 배포가 풀 크기를 낮게 계산) | 원본 계기가 코드 배포(J)라 설정 배포로는 기전 고리가 다름(원칙 1). 설정 배포로 풀을 줄인 공식 사후 보고는 웹 검색 2회로 못 찾음. 같은 파일의 F84-R 과도 가까움(F86-P 시트 §3-1 #4 와 같은 판단) |
| 6 | db01 max_connections 를 낮춘 설정과 재시작(G, DB 인스턴스, F86-H 와 같은 증상 다른 원인) | 공식 사후 보고 못 찾음(웹 검색 1회: Gadget 2024-12-13 은 연결 한도를 '올리는' 재시작이 메모리 조각남으로 실패한 사례라 기전이 다름) | 원칙 1 |
| 7 | web01 또는 WAS 의 수신 주소를 루프백으로 바꾼 설정(G) | 공식 사후 보고 못 찾음(웹 검색 1회) | 원칙 1 |
| 8 | web01 WAF 꼴 정규식 규칙이 CPU 를 다 씀(G, 민원 웹 서버) | Cloudflare 2019-07-02 | 원칙 9: mod_security 없고, 실제 요청 URL 길이로는 정규식 비용이 작아 피크에도 CPU 를 채우지 못함. 채우면 작업자 150 이 차 필수 중단(F86-H 시트 #5 와 같은 판단) |
| 9 | WAS JVM 힙 축소 롤아웃(G, 민원 포털 앱) | 공식 사후 보고 못 찾음 | 원칙 1, 그리고 F99-R(같은 /etc/default/tomcat10) 폐기 |
| 10 | 부하 몰림(vmload.north_south, 조회 급증) | Slack 2021-01-04(연휴 뒤 몰림) | 원칙 9, 5: 상한 120 rps 를 더해도 피크 DB CPU 약 70% 로 포화 안 됨, 부하기 원천은 119 에 없어 "누가 늘렸나" 를 데이터로 못 가림 |

## 4. 인과 사슬: 코드와 인프라 위치

F94-R 시트 §4 와 같고 자리만 다르다.

1. 주입 계약: `scripts/scenarios/profiles/vm_service_executor.py:704-710`(CONTRACTS["F94-P"]: web01, apache2, config, 사이트 파일, 옛 줄 → 끝의 ` timeout=30` 자리에 ` failonstatus=404 forcerecovery=Off`). 다른 시나리오의 code_anchor 가 가리키는 줄 위에 줄을 더하지 않으려고 파일 맨 끝(`if __name__` 앞)에 더했다(HEAD 대비 기존 줄 번호 그대로, diff 는 덧붙임 18줄뿐).
2. 운영자 경로: `vm_service_executor.py:158-166`(op_apply_script, config), `:174-183`(op_remove_script, config), 가드 `:150-156`(undo_body, config).
3. 평시 균형기: `civil-petition/deploy/templates/web/petition-site.conf:11-16`(바뀌는 줄 16), `civil-petition/deploy/render.py:459-466`(T 구성원 `http://192.168.125.11:8080 route=was01`, `http://192.168.125.12:8080 route=was02`, connectiontimeout=3 retry=30. 시험이 T 인벤토리로 렌더해 확인).
4. Apache 2.4.58 `mod_proxy_balancer.c`: post_request(AH01174), force_recovery, pre_request(AH01170), find_best_worker(F94-R 시트 §4 의 줄 번호).
5. 정상 404: `PortalController.java:75-81`, `ApiExceptionHandler.java:18-21`(404 는 앱 로그에 남지 않음).
6. 평시 404 의 양: `civil-petition/loadgen/script.js:74-79`(LOOKUP_NOT_FOUND_RATE 0.01).
7. 흔적 통로: `log-monitors.json:37-42`(apache-error), `:32-35`(apache-access), `:22-26`(auth-log), `civil-petition/deploy/templates/common/rsyslog-forward.conf:1-2`(T 서버 syslog 전체를 119 로, S 에는 없음).

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): web01 SMS 서버 대상 `c5f7161d-74ea-431d-90a7-09a9d534098f`, target_kind config(그 서버 Apache 사이트 설정의 /petition/ 균형기 줄). F39-P 와 같은 꼴.
- 계기(`trigger_target_id`): 비움(근본과 같은 곳, 운영자 설정 배포가 곧 계기).
- 정답 인정(accept, 입도 node): web01 이름과 대상 번호, Apache 오류 로그 감시 `66b554a1-…`(failonstatus 줄), 접근 로그 감시 `d510390b-…`, auth.log 감시 `84be1294-…`, syslog 파일 감시 `0155d826-…`(F39-P accept 꼴에 접근 로그를 더함, F94-R 과 같음).
- 부분(partial): was01 `bda0dfa8-…`, was02 `ebdf15e2-…`(404 를 준 곳, 빠진 구성원). 라우터는 이 장애의 경로가 아니라 넣지 않았다(F39-P 는 연결 시도가 라우터를 지나 넣었음).
- 원칙 6, 5: F94-R 시트 §5 와 같다. T 는 syslog 의 sudo 줄과 apache2 유닛 줄이 변경과 적용을 제때 함께 보인다.

## 6. 감지, 피해 판정, RCA 증거 (원칙 7)

| 층 | 무엇으로 | 기대 |
|---|---|---|
| 감지 | web01 접근 로그 5xx 급증, Apache 오류 로그 ERROR 급증(평시 하루 0 ~ 몇 줄) | 이벤트, 군집, 인시던트는 기대로만 적는다(합격 조건 아님) |
| 피해 판정 | 러너: 상주 부하 접수번호 조회 비정상 비율(평시 약 0.01, 저점 30초 창 최대 약 0.03) | 문턱 0.3, 3틱 연속 |
| RCA | syslog(web01) 운영자 로그인, sudo awk 줄(failonstatus), apache2 멈춤과 시작 줄, apache2 주 pid 바뀜, 오류 로그 AH01174 와 AH01170 줄, WAS java pid 그대로, 두 WAS 앱 로그 DB 오류 없음, Tomcat 접근 로그 5xx 없음, DB CPU 포화 아님, 라우터 설정 명령 없음 | §7 |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

평시 값은 2026-12-22 KST 00:2x ~ 00:5x(UTC 12-21 15:2x ~ 15:5x) 119 조회(읽기 전용, 날짜 분할과 시각 범위를 건 질의). 그때 러너는 녹화 중이 아니었다(`/api/active` is_active false, live-queue completed). 장애 때 모양은 같은 장애의 S 녹화(F94-R)와 같은 web01 의 F39-P 녹화 실측을 옮겼다.

| 단계 | 읽는 곳(표, 칸, 대상) | 평시 | 장애 때(설계 예상, 첫 실행에서 확인) |
|---|---|---|---|
| 1. 사용자 피해 | `lucida_logs_local`, `event_source='log_monitor'`, web01 접근 로그 감시 `d510390b-…`(ERROR = 5xx 줄) | 12-13 ~ 12-21 날마다 0 ~ 3줄(12-18 ~ 12-20 은 0, 12-11, 12-12 는 F39-P, F95-R 녹화) | /petition/api 여러 경로의 5xx 가 장애 동안 이어짐. F94-R 녹화와 F39-P 녹화에서 이 꼴 감시는 분당 수천 줄도 제때 보냄 |
| 2. 어디서 5xx 가 났나 | 같은 표, web01 Apache 오류 로그 감시 `66b554a1-…`(ERROR ':error]') | 12-13 ~ 12-21 날마다 0 ~ 6줄(12-18, 12-19, 12-20 은 0, 있는 날은 AH01102 꼴 절반). 12-01 뒤 AH01170 0, failonstatus 0. AH00957, AH01114 는 F39-P(12-11), F95-R(12-12) 녹화 때만 | 'balancer://wascluster: All workers are in error state'(AH01170): 503 마다 한 줄. 바쁜 시간에는 분당 수천 줄로 이 감시의 전달 상한을 넘어 묶음으로 늦게 들어오고 cleanup 뒤 녹화 끝을 넘길 수 있다(F39-P 녹화: 장애 동안 0줄, cleanup 약 4분 뒤부터 분당 약 1,000줄, 마지막 줄은 cleanup 64분 뒤. F94-R 녹화: 39.5분 뒤) |
| 3. 왜 구성원이 빠졌나 | 같은 오류 로그 줄 본문 | 0 | 'Forcing worker (http://192.168.125.11:8080) into error state due to status code 404 matching 'failonstatus' balancer parameter'(AH01174) 꼴이 하나 이상의 WAS 주소로. AH01170 흐름에 섞여 함께 늦을 수 있다 |
| 4. 누가 무엇을 바꿨나 | `syslog_local`(hostname web01, app_name sshd, sudo), web01 auth.log 감시 `84be1294-…`(WARN 'COMMAND=', 패턴 `log-monitors.json:22-26` 이 sudo COMMAND 줄만 싣고 sshd 로그인 줄은 싣지 않음: 12-10 ~ 12-12 591줄 가운데 'Accepted publickey' 0) | auth.log 감시 날마다 179 ~ 203줄, COMMAND 줄 날마다 4 ~ 16(12-01 뒤 'tail -n 20 /var/log/apache2/error.log' 99, 'systemctl status apache2 --no-pager' 99, 그 밖은 12-11 F39-P 주입과 cleanup 줄뿐). failonstatus 0 | syslog 에 운영자 sysop 의 sshd 로그인(운영자 단말 192.168.127.5 에서), syslog 와 auth.log 감시에 sudo 'cp -p …/petition.conf …/petition.conf.bak', 둘째 값에 'failonstatus=404 forcerecovery=Off' 가 붙은 awk 줄, 'cp /home/sysop/petition.conf.new …/petition.conf', 'systemctl restart apache2'. syslog 는 제때(F39-P 녹화: 07:08:00 sudo 네 줄과 apache2 Stopping, Stopped, Starting, Started 가 1초 안에 옴), auth.log 감시는 같은 에이전트의 오류 로그 감시가 밀리면 함께 늦을 수 있음(F39-P 녹화: 본문 07:08:00 ~ 07:18:13 줄 일곱이 07:21:54 에 한 묶음, cleanup 뒤 약 4분) |
| 5. 변경이 적용됐나 | `syslog_local`(web01, systemd apache2 줄), `process_snapshot`(web01 `c5f7161d-…`, name apache2, user root, ppid 1) | syslog 날마다 00:00 무렵 logrotate 'Reloading apache2.service' 와 'Reloaded'(재시작 아님). 7일 동안 주 프로세스 pid 하나(시작 2026-12-11 07:18:12 UTC, F39-P cleanup 재시작), www-data 작업 pid 17개 | 'Stopping apache2.service', 'Started apache2.service' 와 주 pid, 시작 시각 바뀜. cleanup 때 한 번 더 |
| 6. WAS 와 DB 는 멀쩡한가 | `process_snapshot`(was01 `bda0dfa8-…`, was02 `ebdf15e2-…`, name java), 두 WAS 앱 로그 감시 `5aad9fbb-…`, `e466fa3e-…`, Tomcat 접근 로그 감시 `69ebf84f-…`, `63de5bcc-…`, VM `sms.cpu.utilization`(host_target_id) | java pid 7일 동안 WAS 마다 하나(12-11 14:57 UTC 시작). 두 앱 로그와 두 Tomcat 접근 로그 ERROR 는 12-13 뒤 0(12-12 까지는 DB 장애 녹화 때만). CPU 1시간 평균(12-21 KST 15 ~ 16시): db01 26.2%, was01 4.5%, was02 4.4%, web01 3.5%. (12-22 KST 00:40 무렵): db01 15.1%, was01 2.4%, was02 2.3%, web01 2.0% | java pid 그대로, 앱 DB 오류 없음, Tomcat 접근 로그 5xx 없음(5xx 는 웹 서버가 냄), DB CPU 포화 아님(일이 줄어 내려갈 수 있음) |
| 7. 라우터와 망 | rt-core01 syslog, NMS 포트 상태(`t.targets.json` ens19, ens20), VM `sms.server.icmp_status` | 라우터 평시 운영자 조회 줄('nft list ruleset' 47줄, 'tail -n 20 /var/log/syslog' 47줄, 12-13 뒤 syslog)과 짧은 거짓 DOWN 이 있음(vm-testbeds.md) | 설정을 바꾸는 명령(nft -f, tc qdisc, ip link set) 줄 없음(평시 조회 줄은 있을 수 있음), 포트가 내려간 채로 있지 않음, ICMP 가 내려간 채로 있지 않음 |

조회(2026-12-21 UTC 15:2x ~ 15:5x, `q119-ch.sh`, VictoriaMetrics HTTP):
```
-- web01 auth.log 날짜별, COMMAND 와 failonstatus
SELECT toDate(timestamp,'Asia/Seoul') d, count(), countIf(body LIKE '%COMMAND=%'), countIf(body LIKE '%failonstatus%')
  FROM lucida.lucida_logs_local WHERE timestamp_date >= '2026-12-08' AND event_source='log_monitor'
   AND target_id='84be1294-8be9-4b68-a371-028272f284b1' GROUP BY d ORDER BY d
→ 12-08 123/8/0, 12-09 195/12/0, … 12-20 197/12/0, 12-21 192/8/0
SELECT substring(body, position(body,'COMMAND='), 140) cmd, count() FROM lucida.lucida_logs_local
 WHERE timestamp_date >= '2026-12-01' AND event_source='log_monitor' AND target_id='84be1294-8be9-4b68-a371-028272f284b1'
   AND body LIKE '%COMMAND=%' GROUP BY cmd ORDER BY 2 DESC
→ tail -n 20 error.log 99, systemctl status apache2 99, systemctl restart apache2 2, 그 밖 F39-P 의 cp -p, awk, cp, cp, rm 각 1
-- web01 Apache 오류 로그 날짜별 꼴
SELECT toDate(timestamp,'Asia/Seoul') d, count(), countIf(body LIKE '%All workers are in error state%'), countIf(body LIKE '%failonstatus%'),
       countIf(body LIKE '%AH00957%'), countIf(body LIKE '%AH01114%'), countIf(body LIKE '%AH01102%')
  FROM lucida.lucida_logs_local WHERE timestamp_date >= '2026-12-01' AND event_source='log_monitor'
   AND target_id='66b554a1-5bdd-4452-bbbf-ed2a24877701' GROUP BY d ORDER BY d
→ AH01170 과 failonstatus 는 모든 날 0. 12-11 61,368줄(F39-P), 12-12 38,598줄(F95-R), 그 밖 날마다 2 ~ 62줄
-- syslog 전달(F39-P 주입 날)
SELECT received_at, app_name, substring(message,1,150) FROM lucida.syslog_local
 WHERE received_at >= '2026-12-11 00:00:00' AND received_at < '2026-12-12 00:00:00' AND hostname='web01'
   AND (message LIKE '%COMMAND=%' OR message LIKE '%apache2%') ORDER BY received_at
→ 00:00:17 Reloading/Reloaded apache2(logrotate), 07:08:00.316 ~ .526 sudo 네 줄과 Stopping, Stopped, Starting, Started apache2,
  07:18:09 ~ 13 cleanup 줄, 그 밖은 운영자 점검(status, tail) 줄
-- apache2, java 프로세스 7일
SELECT name, user, ppid=1, count(), uniqExact(ts), uniqExact(pid), min(create_time), max(create_time) FROM lucida.process_snapshot
 WHERE ts > now() - INTERVAL 7 DAY AND target_id='c5f7161d-74ea-431d-90a7-09a9d534098f' AND name='apache2' GROUP BY 1,2,3
→ www-data 0 21068 10044 17 …, root 1 10044 10044 1 1796973492(2026-12-11 07:18:12 UTC)
SELECT name, uniqExact(pid), min(create_time), max(create_time) FROM lucida.process_snapshot
 WHERE ts > now() - INTERVAL 7 DAY AND target_id IN ('bda0dfa8-…','ebdf15e2-…') AND name='java' GROUP BY target_id, name
→ 두 WAS 각 1 pid(2026-12-11 14:57 UTC 시작)
-- 두 WAS 앱 로그, Tomcat 접근 로그, web01 접근 로그 ERROR 날짜별(12-12 뒤)
→ 12-12 녹화 날 뒤로는 web01 접근 로그 날마다 1 ~ 3줄만, 나머지 0
-- CPU: avg_over_time({__name__="sms.cpu.utilization",host_target_id=~"<web01|was01|was02|db01>"}[1h]) @ 2026-12-21 07:00 UTC, 15:40 UTC
```
로그 감시 전달(12-01 뒤): web01 Apache 오류, 접근, auth.log, 두 WAS 앱 로그, 두 Tomcat 접근 로그, db01 PostgreSQL 로그 모두 전달 실측 있음. 두 catalina.out 감시는 0줄이라 근거로 쓰지 않았다.

핵심 증거가 표본 데이터가 아니다: 로그 감시와 syslog 는 줄 전수, 프로세스는 전체 표본이다. 트레이스, APM, DPM 은 이 도메인에 없다.

## 7-1. 119 보강 후보 (고치지 않음, 기록)

- 접근 로그 감시가 5xx 줄만 보내 404 응답 자체(차단 조건을 켠 요청)는 119 에 없다. "404 가 났다" 는 오류 로그의 AH01174 줄로만 보인다(F94-R 과 같음).
- web01 Apache 오류 로그 감시가 바쁜 시간에 밀리면 같은 에이전트의 auth.log 감시도 함께 늦는다(F39-P 녹화 약 14분, cleanup 뒤 꼬리 약 4분). 119 timestamp 는 받은 시각이라 이벤트 시각이 실제보다 늦게 찍힐 수 있다. 오류 로그 감시만 `receive_tail_log_monitors` 에 둔다(§9-2).
- web01 auth.log 감시는 sudo COMMAND 줄만 싣는다(패턴). ssh 로그인 줄은 syslog 전달로만 119 에 온다.

## 8. 감별

### 8-1. 같은 증상의 다른 원인과 가르기

| 비교 | 공통 | 가르는 관측 |
|---|---|---|
| F94-R(S, 같은 장애) | 같은 줄, 같은 인자, 같은 Apache 줄 | 테스트베드가 다르다(S 는 syslog 전달과 라우터가 없음). 관제 AI 에게는 다른 대상 번호의 같은 꼴 장애다 |
| F39-P(T, 같은 web01, 같은 ProxyPass 줄) | 운영자가 web01 사이트 설정을 바꿔 재시작, 웹 서버가 직접 503 | F39-P 는 awk 둘째 값이 서버 없는 대상 주소이고 오류 로그 까닭이 연결 시도 실패(192.168.125.10), WAS 가 요청을 전혀 받지 않으며 실패가 거의 전부. F94-P 는 대상 그대로 균형기 인자만 바뀌고 까닭이 failonstatus, 토막 사이에는 WAS 가 요청을 받아 답함 |
| F55-P(T, WAS 요청 한도 필터) | 운영자 설정 배포 뒤 포털 대부분 503, 앱과 DB 한가 | F55-P 는 변경 줄이 두 WAS 에 있고 503 을 Tomcat 이 내 Tomcat 접근 로그에 5xx 가 남음. F94-P 는 변경 줄이 web01 에 있고 Tomcat 접근 로그 5xx 가 없음 |
| F95-R(T, 라우터 WAS 쪽 포트 내림) | 웹 서버가 WAS 로 못 보내 포털 대부분 5xx | F95-R 은 rt-core01 에 운영자 ip link 줄, 포트 DOWN, WAS 가 관제에서 사라지고 오류 로그 까닭이 연결 실패. F94-P 는 라우터 변경 없음 |
| F80-H, F86-H, F89-R, F38-P(T, DB 쪽) | 포털 5xx | 그쪽은 두 WAS 앱 로그 DB 오류 ERROR 와 db01 쪽 변화. F94-P 는 앱과 DB 조용 |
| WAS 정지나 재시작(미끼 WAR 재배포) | 웹 서버 오류 로그의 구성원 오류 | 그쪽은 연결 거부(AH00957, AH01114)와 java pid 바뀜, tomcat10 유닛 줄. F94-P 는 java pid 그대로, 까닭이 failonstatus |

같은 주입 중복 점검: vm.service config 계약 가운데 이 ProxyPass 줄을 바꾸는 것은 F39-P(T web01, 대상을 서버 없는 주소로), F94-R(S websvr01, 이 인자), 이 시나리오(T web01, 이 인자)다. F94-R 과는 바꾸는 값이 같고 서버(테스트베드)가 달라 같은 파라미터가 아니다(F88-R 과 F88-P, F86-H 와 F86-P 선례). 웹 설정 재적용 미끼도 이 줄의 timeout 값만 바꾸고, 이 시나리오에서는 web01 이 장애 경로라 오지 않는다.

### 8-2. 정답지 감별

정답지 F94-P 에 적었다. must_support 여섯: syslog 의 운영자 로그인과 sudo 줄, auth.log 감시의 같은 sudo 줄(녹화 앞 구간에는 failonstatus 를 넣는 줄 없음, auth.log 는 늦을 수 있음), syslog 의 apache2 멈춤과 시작 줄과 주 pid 바뀜, 오류 로그 AH01174 꼴(하나 이상의 WAS 주소)과 AH01170 꼴(본문 시각으로, 늦거나 앞쪽 몫만 있을 수 있음), 접근 로그 여러 경로 5xx, 두 WAS 멀쩡(java pid, 변경 줄 없음, 앱 로그 DB 오류 없음, Tomcat 접근 로그 5xx 없음), DB CPU 포화 아님과 5432 연결이 쌓이지 않음, 라우터의 설정을 바꾸는 명령 없음(평시 조회 줄은 있을 수 있음)과 포트, ICMP. must_rule_out 여섯: WAS 와 앱 고장 아님(F55-P, F84-R), 프록시 대상 오주소 아님(F39-P), WAS 멈춤 아님, DB 장애 아님, 라우터와 망 아님(F95-R), 웹 서버 자원 고갈 아님. contrast_with: F94-R, F64-R, F64-P, F39-P, F55-P, F95-R.

근거 칸 규칙(스킬 `references/files-and-checks.md` "정답지 근거 항목 쓰기")을 처음부터 따랐다: 근거 칸에 숫자(30초, 0.3, 약 몇 %)를 쓰지 않았고, 상태코드 글자 503 은 Apache 접근 로그('" 503 ' 꼴, 119 12-11 d510390b 실측)와 소스(mod_proxy_balancer.c AH01170 뒤 HTTP_SERVICE_UNAVAILABLE)로 확인한 must_rule_out[4] 한 곳에만 썼으며, 오류 로그 문구는 Apache 소스가 남기는 글자 그대로(실제 값이 404 하나뿐인 설정)다. 서버를 건너는 순서와 AH01174, AH01170 의 앞뒤는 정하지 않았다. 늦게 오는 감시 줄은 "본문 시각이 재시작 뒤인 줄이 있다" 로 읽게 했다. 주입이 덜어 내는 자원(WAS, DB CPU)은 "포화되지 않는다" 로만, ICMP 는 "내려간 채로 있지 않다(평시처럼 한 표본씩 0)" 로 적었다. "운영자 줄 없음" 은 "설정을 바꾸는 줄(구체 명령 꼴)이 없다" 로 좁혔다(평시 점검 줄 status, tail 이 있음). 부하기 원천과 119 에 없는 404 응답 자체는 근거에 쓰지 않았다. 0줄 감시(catalina.out)는 근거에 쓰지 않았다. 영문 정답지 글에 'order', 'inventory', 'cart', 'user' 낱말이 없음을 스크립트로 확인했다.

### 8-3. 미끼와 "운영자 변경 줄 = 정답" 지름길

장애 시작 무렵의 운영자 변경 줄은 web01 의 awk 하나이고 그것이 정답 서버라 그 지름길이 여기서는 맞는다. 다만 T 의 다른 후보들은 DB 서버나 라우터의 운영자 줄이 정답이라 "T 포털이면 DB 나 라우터" 를 찍는 답은 여기서 틀리고, 같은 web01 의 F39-P 와는 awk 둘째 값과 오류 로그 까닭을 읽어야 가른다. 단순 규칙 판정은 §3 대로 통과.

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유: 길이 막힌다

F94-R 시트 §9-1 과 같다(CPU, 메모리 나눔과 무관, "균형기에 보낼 구성원이 없다" 에서 피해, 상태를 바꾸는 것은 없는 번호 404 뿐, 104 docker apache2 2.4.58 시험으로 503 0.0005초와 AH01174, AH01170 확인). T 와 S 의 평시 부하, 앱, Apache 판, 사이트 템플릿, 구성원 인자가 같다(77bb1be, `petition-site.conf`, `render.py:459-466`, 시험이 T 인벤토리 렌더로 확인).

### 9-2. 판정, 강도, 시각 창, 중단 모의

- 강도 하나로 고정: /petition/ 균형기 줄의 `timeout=30` 자리에 `failonstatus=404 forcerecovery=Off`, 10분 유지(min_hold 10m, settle 60s, timeout 15m, max_injection 20m). F94-R 과 같은 강도다(쌍 조건 4).
- 성공: `lookup_nonok_rate`(loadgen.read_step_status_rate, civil-petition, 접수번호 조회) ≥ 0.3 이 3틱. 신청 단계는 쓰지 않는다.
- 배제: `achieved_rps` < 2.0 이 2틱(부하가 실제로 끊겼을 때만).
- 필수 중단: `entry_status` = 0 이 2틱. Apache 가 바로 503 을 주어 부하기 10초 시간 초과가 없다(F94-R 녹화 시간 초과 0). apache2 재시작 순간에 틱이 걸리면 0 이 한 틱 나올 수 있다(F94-R 녹화 cleanup 틱에 한 번). 연속 2틱이 되지 않아 중단 확률은 0 에 가깝다. 작업자 150 은 빠른 503 과 평시 요청이라 차지 않는다.
- 회복: target_health 200, entry_status 200, lookup_nonok_rate < 0.1 이 2틱(10분).
- 시각 창: `start_not_before_kst` 09:00, `start_not_after_kst` 23:00. T 부하기 반복은 xx:41:18 에 그 시각의 하루 모양으로 새로 시작한다(`civil-petition/loadgen/entrypoint.sh:24-43`, 08 시 25%, 09 시 37%, 16 시 100%, 22 시 50%, 23 시 37%). 09:00 은 08:41 반복(상주 11 + 읽기 23 rps) 뒤, 23:00 은 가장 긴 주입(20분)과 회복 확인이 22:41 반복(상주 18 + 읽기 35 rps) 안에서 끝나는 시각이다. F94-R 녹화 시각 조건(큐 note KST 09 ~ 23시)과 같은 범위이고 02 ~ 05시 야간 작업(통계 01:10, 보관 02:20 ~ 05:00, 백업 03:30)과 겹치지 않는다. 장애가 반복 시작을 품으면 setup() 의 공개 검색이 503 을 받아 그 반복의 조회가 줄 수 있어 `loadgen_restart_sensitive_recovery` 에 lookups-recovered 를 둔다(운영 하네스가 반복 시작을 품는 주입을 미룸).
- 로그 꼬리: `receive_tail_log_monitors` = web01 Apache 오류 로그 `66b554a1-…` 하나(503 마다 AH01170 한 줄, 바쁜 시각 분당 수천 줄로 F39-P 실측 cleanup 뒤 64분 꼬리, F39-P, F95-R 과 같은 값). web01 auth.log `84be1294-…` 는 같은 에이전트라 장애 동안 늦을 수 있지만 F39-P 실측 cleanup 뒤 꼬리가 약 4분이라 `compile-plan.py:35-46` 의 30분 기준에 닿지 않아 넣지 않았다(1차 평가 권고 반영). 접근 로그는 F94-R, F39-P 녹화에서 제때 와 넣지 않았다.

모의(스크립트 `/home/sjbang/tmp/claude-1008/s/308439890501/scratchpad/f94p/f94p_breaker_sim.py`, 결과 `f94p_breaker_sim.out.json`. F94-R 모의 스크립트를 복사해 시각대 값만 바꿈, 각 300회 15분, 틱 15초, 조회 창 30초):

| 상주 + 읽기 rps(KST 반복) | 둘 다 빠진 시간 평균(p 0.6% ~ 1%) | 창 비정상 중앙값 | 창 0.3 미만 비율 | 성공 도달 95% 분위 | 못 이룸(300번 중) | 30초 창 조회 최소 |
|---|---|---|---|---|---|---|
| 5 + 10 (4시, 창 밖 참고) | 0.22 ~ 0.36 | 0.04 ~ 0.36 | 0.66 ~ 0.45 | 660 ~ 345초 | 6 ~ 0 | 118 |
| 11 + 23 (8시, 0시 반복) | 0.46 ~ 0.61 | 0.51 ~ 0.67 | 0.31 ~ 0.12 | 195 ~ 120초 | 0 | 327 |
| 14 + 29 (9시, 23시) | 0.54 ~ 0.68 | 0.59 ~ 0.73 | 0.21 ~ 0.06 | 180 ~ 120초 | 0 | 428 |
| 18 + 35 (10시, 22시) | 0.60 ~ 0.73 | 0.65 ~ 0.77 | 0.14 ~ 0.03 | 135 ~ 105초 | 0 | 525 |
| 24 + 48 (12시, 20시) | 0.68 ~ 0.79 | 0.73 ~ 0.83 | 0.06 ~ 0.01 | 105 ~ 60초 | 0 | 743 |
| 30 + 60 (15 ~ 17시) | 0.73 ~ 0.83 | 0.78 ~ 0.86 | 0.03 ~ 0.00 | 105 ~ 60초 | 0 | 943 |

평시(주입 없음) 저점 30초 창 비정상 비율 99% 분위 0.028, 최대 0.033 → 회복 문턱 0.1, 성공 문턱 0.3 과 충분히 떨어짐. 모의는 평시의 몰림, 로그인 상태 변화, 고정 세션 쏠림을 빼고 조회 흐름만 넣었다(조회는 쿠키 없이 byrequests 라 모델과 같다). 같은 장애의 S 녹화(85 rps)는 장애 38틱 중앙 0.863(모의 피크 위 끝), 성공 3틱은 적용 뒤 78초였다.

### 9-3. 되살리기 길

cleanup 은 운영자가 sudo cp 로 백업을 되돌리고 sudo systemctl restart apache2, sudo rm -f 백업. 운영자 세션이 못 하면 root, cleanup 이 안 오면 가드(max_injection 20m + 600초)가 같은 일을 한다. 새 동작이 없고(기존 config 동작), cleanup 네 경우(정상, 재부팅 뒤 가드 파일 없음, 운영자가 먼저 되돌린 뒤 가드 발동, 앞 실행이 남긴 백업)와 cleanup 이 안 올 때, 운영자 세션 실패 때를 `tests/test_ready_profile_executors.py` CivilPetitionVmExecutorTests.test_f94p_contract_adds_a_breaker_condition_to_the_web01_balancer_and_puts_it_back 이 시험한다(T 인벤토리 렌더 줄로, 운영자 로그인 `sysop@192.168.127.21`).

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례와 요소별 대응표가 있고 기전이 원본과 같다(원칙 1): §2. 잘못된 차단 설정 → 의도보다 낮은 문턱에서 작동 → 멀쩡한 하류로 가는 요청 503. 같은 원본의 F94-R 이 녹화로 기전을 보였다.
- [x] 분류 장부를 갱신했고 묶음 G 22(15%), 정답 위치 민원 웹 서버 3, 결제 경로 14(9%), 서비스 민원 28, 고른 이유와 단순 규칙 판정 통과(원칙 2): §3, 장부 §4-1 F94-P 행, §6 기록.
- [x] 근본 원인 위치가 확인됐다(G1): §4(사이트 템플릿 16행, 계약 704-710행, T 렌더 결과를 시험이 확인).
- [x] 근본 원인 흔적이 119 실데이터에서 조회됐다(원칙 3): §7 표 4, 5단계(syslog 전달의 운영자 줄과 apache2 유닛 줄 꼴, auth.log 감시, apache2 프로세스 표본)와 2, 3단계 통로(오류 로그 감시 전달 실측).
- [x] 핵심 증거가 표본 데이터에만 있지 않다(원칙 3): 로그 감시와 syslog 전수, 프로세스 전체 표본.
- [x] 계기 흔적(원칙 4): 운영자 로그인과 sudo 줄(awk 둘째 값에 바뀐 줄), apache2 유닛 줄과 주 pid 바뀜. 인공 지연 없음.
- [x] 정답이 관제 데이터로 낼 수 있는 결론이다(원칙 5): §5. 오류 로그 문구가 까닭을 직접 말한다. 왜 404 인지는 beyond_data.
- [x] 정답지 세 칸이 원칙 6대로 채워졌다: §5.
- [x] 감지, 피해 판정, RCA 증거가 각각 적혀 있다(원칙 7): §6.
- [x] 주입 도구가 데이터에 시나리오 id 를 남기지 않는다(원칙 8): 운영자 계정 sysop, 파일 이름 petition.conf.new, 인자는 Apache 표준 인자. 시험이 실행기 입력에 'F94-P' 글자가 없음을 확인한다.
- [x] 부하 상한과 서킷브레이커를 고려해 피해가 실제로 날 계산이 있다(원칙 9): §9(시각 창 안 모든 값에서 300번 중 못 이룸 0).

## 13. VM 접속 기록

설계 조사에서 VM(web01, was01, was02, db01, rt-core01)과 66 쪽에 접속하지 않았다. 평시 값은 모두 119 조회(q119-ch.sh, VictoriaMetrics HTTP)와 러너 HTTP(`/api/active`, `/api/live-queue`, `/api/history`)로 쟀다(§7). 사이트 파일의 /petition/ ProxyPass 줄은 저장소 템플릿과 T 인벤토리 렌더 결과로 확인했고(시험), VM 의 실제 파일은 첫 실행 preflight(그 줄이 파일에 꼭 하나인지)가 확인한다. F39-P 가 같은 줄을 12-11 에 바꾸고 되돌렸으며 그 뒤 apache2 주 pid 가 그대로라 같은 줄이 VM 에 있다고 본다.

### 13-1. 근거 칸과 평시 줄 대조 (1차 평가 뒤 자기 점검, 2026-12-22 KST)

평시 줄은 119 `syslog_local` 의 12-13 뒤 COMMAND 줄(서버별)과 tomcat10 줄, 로그 감시 패턴(`log-monitors.json`), 12-01 뒤 감시별 전달 줄을 다시 조회해 확인했다.

```
SELECT hostname, substring(message, position(message,'COMMAND='), 90) c, count() FROM lucida.syslog_local
 WHERE received_at >= '2026-12-13 00:00:00' AND hostname IN ('was01','was02','db01','rt-core01','web01')
   AND message LIKE '%COMMAND=%' GROUP BY 1,2 ORDER BY 1,3 DESC
→ db01 'tail -n 20 …postgresql-16-main.log' 45, 'systemctl status postgresql@16-main --no-pager' 45
  rt-core01 'tail -n 20 /var/log/syslog' 47, 'nft list ruleset' 47
  was01 'journalctl -u tomcat10 -n 20 --no-pager' 46, 'systemctl status tomcat10 --no-pager' 45 (was02 30, 30)
  web01 'tail -n 20 /var/log/apache2/error.log' 38, 'systemctl status apache2 --no-pager' 38
SELECT hostname, substring(message,1,90), count() FROM lucida.syslog_local WHERE received_at >= '2026-12-13 00:00:00'
   AND hostname IN ('was01','was02') AND message LIKE '%tomcat10%' GROUP BY 1,2
→ 위 운영자 조회 sudo 줄과 logrotate 'error opening /var/log/tomcat10/catalina.out' 둘뿐(systemd 의 tomcat10 멈춤, 시작 줄 없음)
```

| 근거 칸 | 부딪힐 수 있는 평시 줄 | 처리 |
|---|---|---|
| must_support[0], distinguishing_evidence | web01 운영자 조회 sudo 줄(tail, status), auth.log 감시가 로그인 줄을 싣지 않음 | 원천을 나눔(syslog 는 로그인과 sudo, auth.log 는 sudo 만), 근거는 줄 내용(awk 둘째 값)이고 평시 조회 명령을 글자로 적어 둠 |
| must_support[1] | 날마다 자정 무렵 logrotate 'Reloading', 'Reloaded apache2.service' | 멈춤, 시작 줄 꼴('Stopping', 'Started')로 좁히고 reload 는 pid 를 지킨다고 적음. 시각 창 09:00 ~ 23:00 이라 녹화와도 겹치지 않음 |
| must_support[2], [3] | web01 오류 로그 평시 0 ~ 6줄(AH01102 꼴), 접근 로그 5xx 0 ~ 3줄 | AH01174, AH01170 꼴은 12-01 뒤 모든 날 0. 5xx 는 "여러 경로의 줄이 장애 동안 이어진다" 로만 씀(평시 0 이라는 단정 없음) |
| must_support[4], must_rule_out[2] | WAS 운영자 조회 'systemctl status tomcat10', 'journalctl -u tomcat10' | "tomcat10 을 멈추거나 재시작하는 줄(꼴 예시)" 과 systemd 멈춤, 시작 줄로 좁히고 평시 조회 줄은 있을 수 있다고 적음 |
| must_support[4] | 두 WAS 앱 로그, Tomcat 접근 로그 | 12-13 뒤 ERROR 0. 근거는 'database access failed' 와 5xx 로 좁힘(평시 WARN 은 근거로 안 씀) |
| must_support[5], must_rule_out[4] | rt-core01 'nft list ruleset', 'tail' 조회, 짧은 거짓 DOWN, ICMP 한 표본 0 | 설정을 바꾸는 명령(nft -f, tc qdisc, ip link set)으로 좁히고 조회 줄은 있을 수 있다고 적음. 포트와 ICMP 는 "내려간 채로 있지 않다" |
| must_rule_out[3] | db01 조회 'systemctl status postgresql@16-main', 'tail', 30분마다 pg-table-stats, 10분마다 sysstat 타이머 | 운영자 sudo 줄은 "설정이나 서비스를 바꾸는" 꼴로 좁히고 조회 줄은 있을 수 있다고 적음. 타이머 유닛 줄은 근거에 쓰지 않음(유닛이 없다는 단정 없음) |
| must_rule_out[0], [1], [5] | (해당 평시 줄 없음) | Apache 오류 로그 까닭 꼴과 java pid, CPU 포화 아님으로만 씀 |
| user_impact | 실패한 신청 | "거절된 신청은 저장되지 않는다(커밋된 것은 잃지 않는다)": Apache 가 WAS 로 보내지 않은 요청이라 열린 DB 연결 위 쓰기가 늦게 커밋되는 경로가 없다(토막 사이에 WAS 로 간 신청은 평시처럼 끝남) |


## 14. 평가 반영 기록

- 1차 평가(review-21a, 2026-12-22) 차단 2건 반영: (1) must_support[5] 의 라우터 괄호를 "설정을 바꾸는 명령(nft -f, tc qdisc, ip link set) 줄이 없고(평시 조회 'nft list ruleset', 'tail -n 20 /var/log/syslog' 줄은 있을 수 있다)" 로 바꾸고, §7 7단계, must_rule_out[4](권고), distinguishing_evidence 영문과 _ko, 큐 note, 매트릭스 행도 같은 말로 맞췄다. (2) must_support[0] 의 원천을 나눴다: 119 syslog(web01)에 ssh 로그인과 sudo 줄, web01 auth.log 감시(WARN)에 같은 sudo 줄(auth.log 감시 패턴은 sudo COMMAND 줄만 싣는다). distinguishing_evidence 와 §7 4단계에도 적었다.
- 권고 반영: `receive_tail_log_monitors` 를 web01 Apache 오류 로그 `66b554a1` 하나로 줄였다(auth.log 꼬리 F39-P 실측 약 4분, 30분 기준 밖). controller, 시험 EXPECTED_RECEIVE_TAILS, 정답지 design_notes, 큐 note, 매트릭스, 시트 §7-1, §9-2 를 같이 고쳤다. 시트 §3 결제 경로 9%, §7 2단계 "0 ~ 6줄" 로 고쳤다.
- 이참에 근거 칸 전부를 평시 줄과 대조했다(§13-1): WAS 의 tomcat10 조회 줄과 db01 의 조회 줄에도 같은 꼴의 혼동이 있어 must_support[4], must_rule_out[2], [3], distinguishing_evidence 에 "바꾸는 줄(꼴 예시), 평시 조회 줄은 있을 수 있다" 를 넣었고, must_support[1] 의 apache2 유닛 줄을 멈춤, 시작 꼴로 좁혀 자정 logrotate reload 와 가렸다.
- 2차 평가(review-21b, PASS) 권고 반영: must_rule_out[1] 의 8080 연결 문장을 "장애 동안에도 web01 에서 두 WAS 8080 으로 가는 연결 표본이 나타난다(표본마다는 아닐 수 있다)" 로 좁혔다(host_connections 30초 표본, Tomcat keepalive 20초, 구성원 30초 빠짐). distinguishing_evidence(영, _ko)의 '평시' 절대 문장을 '녹화 앞 구간' 으로 좁혔다(미끼 config_reapply 가 다른 T 녹화에서 web01 에 같은 꼴 줄을 친다). §8-2 의 503 기록과 §7 1단계 평시 칸(0 ~ 3줄)을 고쳤다.
