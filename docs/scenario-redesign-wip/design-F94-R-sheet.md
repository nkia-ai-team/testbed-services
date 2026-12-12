# F94-R 설계 시트: SMS 전용 민원 포털 웹 서버 균형기에 정상 404 에도 켜지는 차단 조건

> 상태: 후보(ready, stage candidate, 녹화 대기). 반복 10(2026-12-09, 지휘 세션 지시 'civil-petition-sms 쪽 절반').
> 정답지 `scripts/scenarios/registry/scenario-metadata.json` F94-R, 진행 대본 `registry/controllers.json` F94-R,
> 주입 계약 `scripts/scenarios/profiles/vm_service_executor.py:552-569`(CONTRACTS["F94-R"]).

## 1. 한 문단 요약과 비유

SMS 전용 민원 포털(civil-petition-sms)의 웹 서버(Apache, websvr01, 192.168.131.11)는 mod_proxy_balancer 로 /petition/ 을 WAS 두 대(Tomcat, wassvr01, 192.168.131.21, wassvr02, 192.168.131.22)에 나눈다. 운영자 sysop 이 균형기를 빨리 실패하는 차단기(서킷브레이커)처럼 쓰려고 /petition/ 을 균형기로 넘기는 줄 `ProxyPass "/petition/" "balancer://wascluster/petition/" timeout=30` 의 인자를 바꿔, 구성원을 기다리는 `timeout=30` 자리에 `failonstatus=404 forcerecovery=Off` 를 넣고 apache2 를 재시작한다. failonstatus 는 그 상태코드를 돌려준 구성원을 retry(30초) 동안 오류 상태로 빼고, forcerecovery=Off 는 모든 구성원이 빠졌을 때 억지로 되살리지 않게 하며, timeout 이 없으면 쓸 구성원이 없는 요청을 기다리지 않고 바로 거절한다. 그런데 이 포털의 접수번호 조회는 없는 번호에 404 를 정상 결과로 돌려준다(이 포털에서 조회 약 백 번에 한 번). 그래서 멀쩡한 WAS 가 404 를 줄 때마다 빠지고, 남은 WAS 도 곧 같은 까닭으로 빠지며, 둘 다 빠진 동안 Apache 가 WAS 에 묻지 않고 /petition/ 요청에 바로 503 을 준다. 바쁜 시간일수록 다음 404 가 빨리 와서 둘 다 빠진 시간이 길다. WAS, DB, 망은 멀쩡하다.

비유: 건물 출입문 경비가 "문제 있는 창구로는 손님을 보내지 말라"는 지시를 받았는데, "없는 서류입니다" 라는 평범한 안내를 문제 신호로 적어 받았다. 창구 두 곳이 번갈아 그 안내를 하자 경비가 두 창구를 모두 닫고 손님을 문 앞에서 돌려보낸다. 창구 직원은 일을 제대로 했다.

## 2. 원본 사례

- **Spreedly, 2022-03-28**, 상태 페이지 사고 "Degradation of service with Adyen gateway", 사후 보고 "Circuit Breaker Triggered at Lower than Intended Threshold for Adyen Gateway"(게시 2022-04-08). 링크: https://status.spreedly.com/incidents/yplj1mlfrvsl (자료 문서 `docs/ref-real-world-incidents.md` M23, 2026-12-09 원문 다시 읽음)
- 원문 사실: Spreedly 는 평시에 "'Circuit Breakers' to manage traffic flow" 를 "when a downstream gateway is producing too many failures, or consuming too many resources" 하려고 쓴다. 2022-03-28 18:45 ~ 19:22 UTC "the Circuit Breaker for the Adyen Gateway erroneously activated" 해 "some customers to receive an HTTP 503 error in response to their request". 복구는 원문 그대로 "We discovered an errant configuration in the Circuit Breaker and took steps to address it, returning systems to normal operation." 후속은 "We've undertaken a tech initiative to reexamine how Circuit Breakers are configured and their optimal use going forward." Monitoring 갱신(2022-03-28 17:34 EDT)은 "There was an issue with our gateway performance monitoring service that caused a degradation of service with our Adyen gateway" 라고 적는다: 차단기가 실패로 세는 입력(게이트웨이 성능 감시)에 문제가 있었다는 쪽이며, 그 감시 서비스의 무엇이 잘못됐는지, 어떤 설정값이었는지, 탐지 경로는 보고에 없다.
- 같은 원본을 쓴 기존 시나리오: F64-R(정식, commerce api-gateway resilience4j 느린 호출 임계 30ms), F64-P(정식, banking api-service 느린 호출 임계 100ms). 거부 목록의 같은 원본 줄: 2026-10-11 food order → dispatch(원칙 3), order → payment(원칙 9, 7), 2026-10-12 food payment → 외부 PG. 이 후보는 도메인(VM, SMS 만), 차단기(Apache 균형기의 구성원 오류 상태), 차단 조건(응답 상태코드), 수단(운영자 설정 배포)이 다르다. F64 의 R, P 칸이 차 새 사례군 F94(F93 은 이번 실행 폐기 후보 번호라 건너뜀, F92 선례).

### 요소별 대응표

| 요소 | 원본(Spreedly 2022-03-28) | 테스트베드 재구성(F94-R) |
|---|---|---|
| 촉발 계기 | 서킷브레이커의 잘못된 설정("an errant configuration in the Circuit Breaker") | 운영자가 웹 서버 /petition/ 균형기 줄 인자를 빨리 실패하는 차단기 꼴(`timeout=30` 자리에 `failonstatus=404 forcerecovery=Off`)로 바꾸고 apache2 재시작 |
| 원인이 된 결함 | 브레이커가 의도보다 낮은 문턱에서 작동("Triggered at Lower than Intended Threshold") | 실패로 세는 조건이 정상 응답 404 라 의도한 문턱(WAS 가 정말 고장 남)보다 훨씬 낮다 |
| 전파 경로 | 브레이커가 멀쩡한 하류(Adyen 게이트웨이)로 가는 요청을 막음 | 균형기가 멀쩡한 WAS 를 번갈아 빼고 둘 다 빠지면 되살리지 않아 포털 요청을 막음 |
| 사용자 증상 | 일부 고객 요청이 HTTP 503 | 두 WAS 가 함께 빠진 토막 동안 포털 요청이 웹 서버의 5xx(설계 503), 몫은 요청량에 비례 |
| 원본의 탐지 경로 | 보고에 없음 | (재구성) websvr01 Apache 오류 로그 감시의 failonstatus 줄과 'All workers are in error state' 줄, 접근 로그 5xx, auth.log 의 운영자 sudo 줄 |
| 완화와 복구 | "We discovered an errant configuration in the Circuit Breaker and took steps to address it, returning systems to normal operation." | 운영자가 백업을 되돌리고 apache2 를 다시 재시작(cleanup) |

### 원본과 재구성의 차이(숨기지 않음)

1. 원본은 어떤 설정값이 잘못됐는지 밝히지 않는다. 재구성은 "정상 응답 하나에도 켜지는 조건" 을 골랐다(F64-R, F64-P 가 "정상 처리 시간보다 낮은 느린 호출 임계" 를 고른 것과 같은 층위의 선택). 낮은 문턱에서 켜져 멀쩡한 하류를 막는 고리는 같다.
2. 원본의 차단은 고객 일부(그 게이트웨이를 쓰는 요청)였다. 재구성의 균형기는 포털 앞단이라 막히는 요청은 포털 전체이고, 대신 토막(둘 다 빠진 동안)으로만 막힌다.
3. 재구성은 forcerecovery=Off 를 함께 넣는다. 기본값(On)이면 두 구성원이 다 빠질 때 Apache 가 바로 되살려 피해가 거의 없다(`mod_proxy_balancer.c` force_recovery). 차단기라면 "하류가 다 아프면 쉬게 둔다" 가 자연스럽고 Apache 문서도 과부하 하류 보호용으로 끄라고 적는다. 운영자가 왜 404 를 넣고 forcerecovery 를 껐는지는 데이터 밖이라 beyond_data 로 둔다.
4. 재구성은 운영자가 새 인자를 쓰며 평시 줄의 균형기 `timeout=30`(쓸 구성원이 없을 때 30초까지 기다림, `mod_proxy.c:399-408`, `mod_proxy_balancer.c:395-426` find_best_worker)을 뺐다고 둔다. 빨리 실패하는 것이 차단기의 뜻이라(원본 차단기도 하류로 보내지 않고 바로 503) 운영자가 '기다림' 을 '차단' 으로 바꾼 꼴이다. 평시 timeout=30 을 남기면 둘 다 빠진 토막마다 그 토막에 처음 온 요청 하나가 구성원이 돌아올 때까지 최대 약 30초 붙잡혀 부하기 10초 시간 초과로 끝날 수 있다. 그동안 온 나머지 요청은 바로 503 이다(find_best_worker 가 기다리는 동안 균형기 timeout 을 0 으로 둠, `mod_proxy_balancer.c:403-424`, 평가자 docker 동시 요청 시험 `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/f94r-waiter.ot5L/`). 빨리 실패하는 차단기 꼴로 그 인자를 뺀 재구성이다(작성자 단일 요청 시험은 아래 §9-1). 왜 뺐는지는 데이터 밖이라 beyond_data 에 둔다. 사이트 파일의 균형기 timeout 이 읽기 상한이 아니라 구성원 기다림 상한이라는 사실(지휘 세션 전달, F86-R 평가)은 이 설계를 바꾼 계기다.
5. 원본 증상 성격(브레이커가 하류로 보내지 않고 503)은 재구성(균형기가 WAS 로 보내지 않고 503)과 같다.

## 3. 숫자 근거 (원칙 2)

`python3 ~/.claude/skills/testbed-scenario-create/scripts/scenario-stats.py <WT>`(2026-12-09, 후보 넣기 전):

- 서비스(정식 + 후보): civil-petition 18, commerce 40, core-banking 39, food-delivery 39 → 민원이 가장 적다(민원 한 몫 안에서 지휘 세션이 civil-petition-sms 를 지정).
- 묶음 G(설정 오배포): 정식 + 후보 18(136 중 13%) → 19(137 중 14%), 20% 미만. 다른 묶음 최대 J 21(15%).
- 정답 위치 민원 웹 서버: 1(F39-P) → 2(1.5%). 최대 정답 위치 노드, 디스크 14(10%). 결제 경로 14(10%) 그대로.
- 단순 규칙 적중률(`--candidate F94-R`): 판정 **통과**. 변경 원인 몫 17/32 → 18/33(54.5%), 규칙 1, 2, 6 정밀 75.0% 그대로(미끼와 함께 60.0%), 규칙 5 40.6% → 39.4%.
- 고른 이유: SMS 테스트베드의 기존 후보 7개(F80-P, F81-R, F84-R, F87-R, F88-R, F90-R, F92-R)가 모두 DB 서버(6)나 WAS 데이터소스(1)에서 원인이 나 "SMS 포털이면 DB 쪽" 지름길이 생기고 있다. 웹 서버 원인은 S 에 0이고, 이 테스트베드에서 전달이 확인된 로그 감시(websvr01 Apache 오류, 접근 로그, auth.log)가 원인 흔적을 그대로 실어 원칙 3이 가장 튼튼하다.

## 3-1. 후보 목록 (3단계, 버린 이유 포함)

| # | 후보(실제 기전 × 부품) | 원본 | 결과 |
|---|---|---|---|
| 1 | websvr01 균형기 차단 조건이 정상 404 에 켜짐(이 시나리오) | Spreedly 2022-03-28 | 채택 |
| 2 | websvr01 Apache MaxRequestWorkers 축소 배포 | 공식 사후 보고 못 찾음(웹 검색 2회, Wikimedia Phabricator T277127 은 증설 과제) | 원칙 1. 또 event MPM 은 ThreadsPerChild 25 아래로 줄일 수 없고 평시 동시 요청이 그보다 작아 피해 계산이 서지 않음(원칙 9) |
| 3 | websvr01 Apache 파일 기술자 한도 도달(Chromium CT 2026-01-27, nginx 'Too many open files' 기본 1k 한도에 부하가 닿음) | ct-policy 메일 공지 | 원칙 1: 원본 계기는 기본 한도 위의 부하인데 Ubuntu apache2ctl 은 8192 를 걸어 부하기 상한으로 닿지 않고, 한도를 낮추는 설정 변경을 넣으면 계기가 바뀜 |
| 4 | wassvr JVM 힙(-Xmx) 축소 롤아웃 | 공식 사후 보고 못 찾음(웹 검색 1회) | 원칙 1. 또 WAS catalina.out 감시가 11-30 뒤 0줄이라 GC, OOM 흔적 통로가 약함 |
| 5 | dbsvr01 statement_timeout 인스턴스 설정 | 공식 사후 보고 못 찾음(웹 검색 1회, GitLab 은 시간 초과 급증 사고이지 설정 변경이 아님) | 원칙 1. 그리고 S 에 DB 정답이 이미 6개(쏠림 우려, 상한 아래지만 고른 이유 §3) |
| 6 | dbsvr01 앱 계정 비밀번호 회전 어긋남(Harness 2026-01-08) | 자료 문서 M7 | 같은 원인, 같은 자리: F89-R(DB 계정, O)과 원인 묶음과 정답 위치가 같아짐(지휘 세션이 넘긴 F93-R 폐기 사유와 같은 벽) |
| 7 | dbsvr01 민원 표 VACUUM FULL 이 표 잠금을 쥠(Coveralls 2025-04-06) | 자료 문서 M22 | F92-R(S, 같은 표 잠금 대기열, DB 테이블(민원), D)과 묶음, 정답 위치, 피해 꼴이 같고 F86-R(hold) 과 같은 "유지보수 작업의 잠금" 기전 |
| 8 | 내보내기 작업이 사용자 표에 공유 잠금(KnowBe4 2025-10-13) | 자료 문서 M20 | 지휘 세션 지시: F86-R 과 같은 기전(내보내기의 SHARE 잠금) 새 후보 금지 |
| 9 | 제휴 연동 폴링 빈도 상향으로 비싼 구절 검색이 DB CPU 포화(Fly.io 2026-04-23) | 자료 문서 M3 | 원칙 5: S 에는 요청 수, 경로별 흐름이 없고(접근 로그 감시는 5xx 줄만) 모든 요청이 부하기 한 주소라 "어느 클라이언트가 늘렸나" 를 데이터로 못 가림. 또 F74-R 과 같은 꼴 |
| 10 | 서버 NIC 패킷 손실(Magic Pages 2026-10-20 사설망 연결 버림) | 자료 문서 M15 | S VM 탭은 66 도우미 허용 표에 없음(S 문서 §7-1). 66 도우미 수정은 사람 검토 필요라 보류 |
| 11 | dbsvr01 호스트 방화벽이 wassvr02 를 빠뜨림(Harness 2024-09-01) | 자료 문서 M15 | F87-R(S, 같은 원본, 같은 '빠뜨린 클라이언트' 고리)과 겹침. 또 vmhost.firewall 의 흔적(nft log 접두)이 syslog 감시 패턴에 안 걸려 원칙 4가 약함 |

이번 실행의 막힌 후보(F91-R, F93-R)와 같은 원본, 같은 주입은 목록에 없다.

## 4. 인과 사슬: 코드와 인프라 위치

1. 주입 계약: `scripts/scenarios/profiles/vm_service_executor.py:565-571`(CONTRACTS["F94-R"]: websvr01, apache2, config, 사이트 파일, 옛 줄 `\tProxyPass        "/petition/" "balancer://wascluster/petition/" timeout=30` → 끝의 ` timeout=30` 자리에 ` failonstatus=404 forcerecovery=Off`). 설명 주석 `:552-564`.
2. 운영자 경로: `vm_service_executor.py:158-166`(op_apply_script, config: sudo cp -p 백업, sudo awk 로 고친 사본, sudo cp, sudo systemctl restart), `:174-183`(op_remove_script, cleanup). 가드: `:150-156`(undo_body, config).
3. 평시 균형기: `civil-petition/deploy/templates/web/petition-site.conf:11-16`(Proxy balancer 와 ProxySet 13행은 그대로, 바뀌는 줄 16 `ProxyPass "/{{app_context}}/" "balancer://wascluster/{{app_context}}/" timeout=30`: balancer 로 넘기는 ProxyPass 의 timeout 은 균형기 인자, 곧 쓸 구성원을 기다리는 상한이다. 구성원 줄에 timeout 이 없어 WAS 응답 읽기 상한은 Apache 기본 Timeout 300초이고 이 시나리오는 그 값을 쓰지 않는다), `civil-petition/deploy/render.py:459-466`(balancer_members: wassvr01, wassvr02 업무 주소 8080, connectiontimeout=3 retry=30).
4. Apache 2.4.58(Ubuntu 24.04 apache2) `modules/proxy/mod_proxy_balancer.c`(태그 2.4.58 원문 2026-12-09 확인): `proxy_balancer_post_request` 691-704(응답 상태가 errstatuses 에 있으면 ERROR AH01174 "%s: Forcing worker (%s) into error state due to status code %d matching 'failonstatus' balancer parameter" 와 PROXY_WORKER_IN_ERROR, error_time), `force_recovery` 453-487(모든 구성원이 오류이고 forcerecovery 가 켜졌을 때만 되살림), `proxy_balancer_pre_request` 611-617(보낼 구성원이 없으면 ERROR AH01170 "%s: All workers are in error state" 와 HTTP_SERVICE_UNAVAILABLE). `proxy_util.c:2280-2310`(ap_proxy_retry_worker: error_time + retry 가 지나야 다시 씀). `find_best_worker` 395-426(쓸 구성원이 없고 균형기 timeout 이 있으면 timeout/100 간격으로 다시 찾으며 기다림). `mod_proxy.c:399-408`(균형기 인자 timeout: "maximum time to wait for a free worker"), `:450-506`(failonstatus, forcerecovery 인자), `:2150-2170`(balancer 로 넘기는 ProxyPass 의 키=값은 균형기 인자).
5. 정상 404: `civil-petition/petition-web/src/main/java/com/civilpetition/web/PortalController.java:75-81`(lookup, 없는 번호 → ApiException NOT_FOUND 'no such petition'), `ApiExceptionHandler.java:18-21`(business: 업무 응답은 로그 없이 상태만 돌려줌. 404 는 앱 로그에 남지 않는다).
6. 평시 404 의 양: `civil-petition/loadgen/script.js:74-79`(LOOKUP_NOT_FOUND_RATE 0.01), `:186-192`(lookup: 404 를 정상 결과로 셈), 여정 비중 `:274-282`(상주 조회 30%), `:298-303`(읽기 부하 조회 45%).
7. 흔적 통로: `civil-petition/deploy/monitoring/log-monitors.json:37-42`(apache-error, ':error]' → ERROR), `:32-35`(apache-access, 5xx), `:22-26`(auth-log, sudo COMMAND → WARN).

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): websvr01 SMS 서버 대상 `dc676773-1fe4-4aae-899f-966f6677d37a`, target_kind config(그 서버 Apache 사이트 설정의 /petition/ 균형기 줄). S 에는 Apache 대상이 없어 서버 대상으로 적는다(F87-R 과 같은 꼴).
- 계기(`trigger_target_id`): 비움(근본과 같은 곳, 운영자 설정 배포가 곧 계기).
- 정답 인정(accept, 입도 node): websvr01 이름과 대상 번호, Apache 오류 로그 감시 `b5d1b809-...`(failonstatus 줄이 나온 곳), 접근 로그 감시 `d4394f56-...`, auth.log 감시 `fe9ee207-...`(운영자 변경 줄이 나온 곳). F39-P 의 accept 꼴(서버와 그 세 감시)과 같다.
- 부분(partial): wassvr01 `ad2f807f-...`, wassvr02 `ae050ba5-...`(404 를 준 곳, 빠진 구성원).
- 원칙 6: WAS 와 앱은 정상 결과(404)를 냈고 Apache 는 받은 설정대로 구성원을 뺐다. 잘못된 것은 정상 응답을 실패로 세게 한 균형기 설정이다(원본의 "errant configuration in the Circuit Breaker", F64-R 정답과 같은 층위).
- 원칙 5: 관제 데이터만으로 낼 수 있다. websvr01 auth.log 의 awk 줄이 바뀐 줄을 그대로 보이고, Apache 오류 로그 줄이 "status code 404 matching 'failonstatus'" 로 구성원을 뺀 까닭을, "All workers are in error state" 로 503 의 출처를 직접 말한다. 왜 404 를 넣었는지는 beyond_data.

## 6. 감지, 피해 판정, RCA 증거 (원칙 7)

| 층 | 무엇으로 | 기대 |
|---|---|---|
| 감지 | websvr01 접근 로그 5xx 급증, Apache 오류 로그 ERROR 급증(평시 하루 0 ~ 몇 줄) | 이벤트, 군집, 인시던트는 기대로만 적는다(합격 조건 아님) |
| 피해 판정 | 러너: 상주 부하 접수번호 조회 비정상 비율(평시 약 0.01, 저점 30초 창 최대 약 0.03) | 문턱 0.3, 3틱 연속 |
| RCA | websvr01 auth.log 운영자 awk 줄(failonstatus), apache2 주 pid 바뀜, 오류 로그 AH01174 와 AH01170 줄, WAS java pid 그대로, wassvr02 앱 로그 DB 오류 없음, DB CPU 포화 아님 | §7 |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

평시 값은 2026-12-09 KST 23시 ~ 12-10 00시 50분(UTC 12-09 14:00 ~ 15:50) 119 조회(읽기 전용, 날짜 분할과 시각 범위를 건 질의, 119 자료는 11-30 부터). 장애 때 모양은 같은 수단(vm.service config, 웹 서버)의 흔적 실측이 F39-P(녹화 전)뿐이라 "첫 실행에서 확인" 이다.

| 단계 | 읽는 곳(표, 칸, 대상) | 평시 | 장애 때(설계 예상, 첫 실행에서 확인) |
|---|---|---|---|
| 1. 사용자 피해 | `lucida_logs_local`, `event_source='log_monitor'`, websvr01 접근 로그 감시 `d4394f56-...`(ERROR = 5xx 줄) | 11-29 ~ 12-09 14줄(12-08 WAS 재시작 때 502 묶음, 12-09 502 한 줄, 11-30 WARN 한 줄) | /petition/api 여러 경로의 5xx 가 장애 동안 이어짐. 바쁜 시간에 분당 수천 줄이어도 제때 들어올 수 있다(첫 녹화 2026-12-12 에서 밀리지 않음. 늦게 오는 쪽은 단계 2, 3 의 오류 로그) |
| 2. 어디서 5xx 가 났나 | 같은 표, websvr01 Apache 오류 로그 감시 `b5d1b809-...`(ERROR ':error]') | 22줄(12-08, 12-09 WAS 재시작 때 AH00957 연결 거부 2, AH00959, AH01114, AH01102, AH00898). AH01170, failonstatus 0줄 | 'balancer://wascluster: All workers are in error state'(AH01170): 웹 서버가 WAS 로 보내지 않고 직접 503. 503 마다 한 줄이라 바쁜 시간에는 분당 수천 줄로 감시 한 대상의 분당 전달 상한(119 실측 최대 1,455, 2026-12-08 11:57 UTC)을 넘어 늦게 들어오거나 일부 빠질 수 있다. 첫 녹화(2026-12-12)에서는 이 감시의 전달이 몇 분씩 묶여 밀려 cleanup 뒤 녹화 끝(post_window 20분)을 넘겨서까지 들어와, 녹화본에는 장애 앞쪽 몫만 담겼다(실측은 §9-4) |
| 3. 왜 구성원이 빠졌나 | 같은 오류 로그 줄 본문 | 0 | 'Forcing worker (http://192.168.131.21:8080) into error state due to status code 404 matching 'failonstatus' balancer parameter'(AH01174)꼴 줄이 하나 이상의 WAS 주소로: 연결 실패가 아니라 정상 응답 404 를 실패로 세는 설정. 드문 줄이 AH01170 흐름에 섞여 바쁜 시간에는 함께 늦게 들어와, 녹화본에는 장애 앞쪽 몫의 줄만 있을 수 있다 |
| 4. 누가 무엇을 바꿨나 | websvr01 auth.log 감시 `fe9ee207-...`(WARN, 'COMMAND=') | KST 날짜별 줄 12-01 ~ 12-09: 188, 195, 199, 191, 191, 189, 191, 215, 191. COMMAND 줄은 날마다 6 ~ 22개이고 모두 운영자 sysop 의 'tail -n 20 /var/log/apache2/error.log' 와 'systemctl status apache2 --no-pager'(각 56), failonstatus 0 | 운영자 sysop(TTY 있음)의 'cp -p .../petition.conf .../petition.conf.bak', 둘째 값에 'failonstatus=404 forcerecovery=Off' 가 붙은 awk 줄, 'cp /home/sysop/petition.conf.new .../petition.conf', 'systemctl restart apache2' 가 장애 시작 무렵 |
| 5. 변경이 적용됐나 | `process_snapshot`(websvr01 `dc676773-...`, name apache2, user root, ppid 1) | 7일 동안 주 프로세스 pid 하나(시작 2026-11-26 01:58 UTC), www-data 작업 프로세스 pid 16개 | 주 pid 와 시작 시각이 바뀜(재시작). cleanup 때 한 번 더 |
| 6. WAS 와 DB 는 멀쩡한가 | `process_snapshot`(wassvr01 `ad2f807f-...`, wassvr02 `ae050ba5-...`, name java), wassvr02 앱 로그 감시 `c97d51e4-...`, dbsvr01 `process_snapshot` postmaster, `host_connections`(dbsvr01 5432), VM `sms.cpu.utilization` | java pid 7일 wassvr01 4개, wassvr02 2개(12-08 재시작들), postmaster pid 하나(11-27 12:41 UTC 시작). wassvr02 앱 로그 11-29 뒤 WARN 13, ERROR 0, 'database access failed' 0. CPU(12-10 00:44 KST 1시간 평균) websvr01 2.1%, wassvr01 2.3%, wassvr02 2.3%, dbsvr01 15.8%(새 평시 14:40 ~ 15:41 KST 약 26 ~ 31%) | java pid, postmaster pid 그대로, 앱 DB 오류 없음, DB CPU 포화 아님(일이 줄어 내려갈 수 있음), 5432 연결이 풀 상한 쪽으로 쌓이지 않음 |
| 7. 망과 도달성 | VM `sms.server.icmp_status`(네 서버), SMS 보고 | 24시간 최소값 네 서버 모두 1 | 내려간 채로 있지 않음(평시처럼 한 표본씩 0 이 날 수 있음) |

조회 예(2026-12-09 UTC 15:4x):
```
-- websvr01 auth.log 날짜별, COMMAND 내용
SELECT toDate(timestamp,'Asia/Seoul') d, count(), countIf(body LIKE '%COMMAND=%'), countIf(body LIKE '%failonstatus%')
  FROM lucida.lucida_logs_local WHERE timestamp_date >= '2026-11-30' AND event_source='log_monitor'
   AND target_id='fe9ee207-aa64-439a-aa4c-4716fb45fd88' GROUP BY d ORDER BY d
SELECT substring(body, position(body,'COMMAND='), 160) cmd, count() FROM lucida.lucida_logs_local
 WHERE timestamp_date >= '2026-11-30' AND event_source='log_monitor' AND target_id='fe9ee207-aa64-439a-aa4c-4716fb45fd88'
   AND body LIKE '%COMMAND=%' GROUP BY cmd ORDER BY 2 DESC
→ 'COMMAND=/usr/bin/tail -n 20 /var/log/apache2/error.log' 56, 'COMMAND=/usr/bin/systemctl status apache2 --no-pager' 56
-- Apache 오류 로그 평시 꼴
SELECT countIf(body LIKE '%All workers are in error state%'), countIf(body LIKE '%failonstatus%'), countIf(body LIKE '%AH00957%'), count()
  FROM lucida.lucida_logs_local WHERE timestamp_date >= '2026-11-29' AND event_source='log_monitor'
   AND target_id='b5d1b809-bd0d-4217-b463-8a79092a5ce6'
→ 0, 0, 2, 22
-- apache2 프로세스 7일
SELECT name, user, ppid=1, count(), uniqExact(ts), uniqExact(pid), min(create_time) FROM lucida.process_snapshot
 WHERE ts > now() - INTERVAL 7 DAY AND target_id='dc676773-1fe4-4aae-899f-966f6677d37a' AND name='apache2' GROUP BY 1,2,3
→ www-data 0 20124 10062 16 ..., root 1 10062 10062 1 1795658306(2026-11-26 01:58:26 UTC)
```
로그 감시 전달(11-29 뒤, 2026-12-09 재조회): 전달 확인 websvr01 Apache 오류 22, 접근 14, auth.log 1,841, syslog 470, wassvr02 앱 로그 13, 세 서버 auth.log 각 약 1,850 ~ 1,880. 0줄: wassvr01 앱 로그 `d2063720`, 두 catalina.out, 두 Tomcat 접근 로그, wassvr02 tomcat-localhost, dbsvr01 PostgreSQL 로그. 정답지 근거는 전달이 확인된 통로만 쓰고, 0줄 감시를 '없다' 근거로 쓰지 않았다(wassvr01 앱 로그는 근거에서 뺐다고 명시).

핵심 증거가 표본 데이터가 아니다: 로그 감시는 패턴에 맞는 줄 전수, 프로세스와 연결은 30초, 60초 전체 표본이다. 트레이스, APM, DPM 은 이 도메인에 없다.

## 7-1. 119 보강 후보 (고치지 않음, 기록)

- 접근 로그 감시가 5xx 줄만 보내 404 응답 자체(차단 조건을 켠 요청)는 119 에 없다. 그래서 "404 가 났다" 는 오류 로그의 AH01174 줄로만 보인다.
- 바쁜 시간에 늦게 오는 것은 접근 로그 5xx 줄이 아니라 Apache 오류 로그 줄이다(첫 녹화 2026-12-12: 접근 로그는 제때, 오류 로그는 몇 분씩 묶여 밀려 cleanup 뒤 녹화 끝을 넘김). 이벤트 시각이 실제보다 늦게 찍힐 수 있고, 녹화본에 장애 뒤쪽 몫이 빠질 수 있다(로그 꼬리 칸 `receive_tail_log_monitors` 는 지휘가 정한다).
- 이벤트가 구조적으로 안 생길 근거는 없다(5xx 와 ERROR 급증은 평시 0 근처라 로그 이상 탐지 대상).

## 8. 감별

### 8-1. 같은 증상의 다른 원인과 가르기

| 비교 | 공통 | 가르는 관측 |
|---|---|---|
| F64-R, F64-P(같은 원본, 정식) | 차단기가 정상 호출을 실패로 세어 멀쩡한 하류를 막음, 503 | 쿠버네티스 resilience4j 느린 호출 임계, 트레이스와 게이트웨이 로그. F94-R 은 VM 웹 서버 균형기, 상태코드 조건, SMS 데이터와 운영자 sudo 줄 |
| F39-P(T, web01 ProxyPass 오주소, 같은 정답 위치) | 운영자가 웹 서버 사이트 설정을 바꿔 재시작, 웹 서버가 직접 503 | F39-P 는 오류 로그 까닭이 연결 시도 실패(서버 없는 주소)이고 WAS 가 요청을 전혀 받지 않으며 실패가 거의 전부. F94-R 은 구성원 주소가 진짜 WAS 이고 까닭이 failonstatus, 토막 사이에는 WAS 가 요청을 받아 답함 |
| F55-P(T, WAS 요청 한도 필터) | 운영자 설정 배포 뒤 포털 대부분 503, 앱과 DB 한가 | F55-P 는 변경 줄이 두 WAS 에 있고 503 을 Tomcat 이 냄(웹 서버 오류 로그에는 구성원 상태 줄이 없음). F94-R 은 변경 줄이 websvr01 에 있고 503 을 Apache 가 냄 |
| F84-R(S, WAS 데이터소스 낡은 판) | 같은 S 포털 전면 5xx | F84-R 은 두 WAS 앱이 DB 연결 실패 ERROR, 변경 줄이 WAS. F94-R 은 앱 오류 없음 |
| F87-R(S, pg_hba 가 wassvr02 를 빠뜨림) | 같은 S 포털 일부 5xx | F87-R 은 변경 줄이 dbsvr01, wassvr02 몫만 실패하고 앱 ERROR. F94-R 은 두 WAS 가 번갈아 빠지고 앱 오류 없음 |
| WAS 정지나 재시작(미끼 WAR 재배포, F91-R 폐기 꼴) | 웹 서버 오류 로그의 구성원 오류 | 그쪽은 연결 거부(AH00957, AH01114)와 java pid 바뀜. F94-R 은 java pid 그대로, 까닭이 failonstatus |
| DB 장애(F80-P, F81-R, F92-R) | 포털 전면 5xx | 그쪽은 앱 ERROR(DB 접근 실패, 풀 대기)와 DB 쪽 변화. F94-R 은 앱과 DB 조용 |

같은 주입 중복 점검: vm.service config 계약 가운데 같은 꼴의 줄(`ProxyPass "/petition/" "balancer://wascluster/petition/" timeout=30`)을 바꾸는 것은 F39-P(T web01, 대상을 서버 없는 주소로)와 이 시나리오(S websvr01, 대상은 그대로 두고 균형기 인자를 바꿈)이고 서버와 바뀌는 값이 달라 같은 주입이 아니다. 웹 설정 재적용 미끼도 이 줄의 timeout 값만 바꾸지만(25 ~ 60초) 실패 조건 인자를 넣지 않고, 이 시나리오에서는 websvr01 이 장애 경로라 오지 않는다.

### 8-2. 정답지 감별

정답지 F94-R 에 적었다. must_support 여섯: auth.log 운영자 줄(녹화 앞 구간에는 failonstatus 를 넣는 줄 없음), apache2 주 pid 바뀜, 오류 로그 AH01174 꼴이 하나 이상의 WAS 주소로와 AH01170 꼴(앞 구간에 없음, 바쁜 시간에는 늦거나 일부 빠질 수 있음), 접근 로그 여러 경로 5xx(같은 조건), 두 WAS 멀쩡(java pid, 변경 줄 없음, wassvr02 DB 오류 없음), DB CPU 포화 아님과 5432 연결이 쌓이지 않음, ICMP. must_rule_out 여섯: WAS 와 앱 고장 아님(F55-P, F84-R), 프록시 대상 오주소 아님(F39-P), WAS 멈춤 아님, DB 장애 아님, 망 아님, 웹 서버 자원 고갈 아님. contrast_with: F64-R, F64-P, F39-P, F55-P, F84-R, F87-R.

근거 칸 규칙(스킬 `references/files-and-checks.md` "정답지 근거 항목 쓰기", 2026-12-09 사용자 결정)을 처음부터 따랐다: 근거 칸에 숫자(30초, 0.3, 약 몇 %), 상태코드 글자(503)를 쓰지 않았다. "404" 와 오류 로그 문구는 Apache 소스가 로그에 남기는 글자 그대로(`mod_proxy_balancer.c:698-700` 'status code %d matching 'failonstatus''), 실제 값이 404 하나뿐인 설정이라 근거로 썼다. 서버를 건너는 순서를 근거에 쓰지 않았다(AH01174 와 AH01170 의 앞뒤도 정하지 않음). 주입이 덜어 내는 자원(WAS, DB CPU)은 "포화되지 않는다" 로만, ICMP 는 "내려간 채로 있지 않다(평시처럼 한 표본씩 0)" 로 적었다. 부하기 원천(도착률, 단계 결과)과 119 에 없는 404 응답 자체는 근거에 쓰지 않았다. 0줄 감시(wassvr01 앱 로그 등)는 '없다' 근거로 쓰지 않았다.

### 8-3. 미끼와 "운영자 변경 줄 = 정답" 지름길

장애 시작 무렵의 운영자 변경 줄은 websvr01 의 awk 하나이고 그것이 정답 서버라 그 지름길이 여기서는 맞는다. 다만 이 S 테스트베드의 다른 후보들은 모두 dbsvr01 또는 WAS 의 운영자 줄이 정답이라 "S 포털이면 DB 서버" 를 찍는 답은 여기서 틀린다. 웹 서버 설정 재적용 미끼(같은 사이트 파일의 ProxyPass timeout)는 이 시나리오에서 정답 경로 위라 가지 않는다(러너가 scoring 의 이름으로 경로를 계산, `rca-scenario-runner/backend/app/decoys.py:355-357`). 단순 규칙 판정은 §3 대로 통과.

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유: 길이 막힌다

CPU, 메모리 나눔과 무관하다. 피해는 "균형기에 보낼 구성원이 없다" 에서 온다. 상태를 바꾸는 것은 공개 접수번호 조회의 없는 번호 404 뿐이다(다른 경로는 404 를 내지 않고, 처리의 409, 로그인의 401 은 목록 밖). 조회 흐름은 상주 30% + 읽기 부하 45% 라 초당 저점(5 + 10 rps) 약 6, 상주 10 + 조회 20 rps 약 12, 피크(30 + 60 rps) 약 36 이다. 없는 번호 1% 면 404 가 저점 약 17초, 피크 약 3초마다 온다. retry 30초보다 짧아 한 WAS 가 빠진 동안 남은 WAS 가 곧 404 를 주어 둘 다 빠진다. 404 를 준 그 요청 자체는 404 로 끝나고, 둘 다 빠진 동안의 요청은 Apache 가 바로 503 을 준다(WAS 로 연결을 시도하지 않고, 균형기 timeout 을 뺐으므로 기다리지도 않음).

Apache 동작 실측(104 docker, ubuntu:24.04 에 apt apache2 2.4.58, 2026-12-09 UTC 16시대, 스크립트와 설정 `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/f94/apache-test/`): 구성원 둘(127.0.0.1:8081, 8082, 경로에 missing 이 들면 404), 요청 순서 ok, missing, ok, missing, ok, ok.

| 설정 | 응답(코드 시간) | 오류 로그 |
|---|---|---|
| ProxySet 에 failonstatus=404 forcerecovery=Off, ProxyPass 에 평시 timeout=30 그대로 | 200, 404, 200, 404, **200 30.03초**, 200 | AH01174 두 줄(두 구성원). 셋째 ok 가 구성원이 돌아올 때까지 기다림 |
| ProxyPass 에 timeout=30 자리에 failonstatus=404 forcerecovery=Off(이 계약) | 200, 404, 200, 404, **503 0.0005초**, **503 0.0005초** | AH01174 두 줄, AH01170 'All workers are in error state' 두 줄 |

평시 timeout=30 을 남기면 둘 다 빠진 토막마다 그 토막에 처음 온 요청 하나가 구성원이 돌아올 때까지 최대 약 30초 붙잡혀 부하기 10초 시간 초과로 끝날 수 있다. 그동안 온 나머지 요청은 바로 503 이다(find_best_worker 가 기다리는 동안 균형기 timeout 을 0 으로 둠, `mod_proxy_balancer.c:403-424`, 평가자 docker 동시 요청 시험 `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/f94r-waiter.ot5L/`). 빨리 실패하는 차단기 꼴로 그 인자를 뺀 재구성이다. 이 계약은 그 인자를 빼 토막 동안 모든 요청이 바로 503 이다.

### 9-2. 판정, 강도, 중단 모의

- 강도 하나로 고정: /petition/ 균형기 줄의 `timeout=30` 자리에 `failonstatus=404 forcerecovery=Off`, 10분 유지(min_hold 10m, timeout 15m, max_injection 20m).
- 성공: `lookup_nonok_rate`(loadgen.read_step_status_rate, 접수번호 조회, 로그인 없는 공개 경로) ≥ 0.3 이 3틱. 신청 단계는 쓰지 않는다(토막 동안 로그인이 풀린 가상 사용자는 신청을 안 보냄).
- 배제: `achieved_rps` < 2.0 이 2틱(부하가 실제로 끊겼을 때만, 빠른 503 은 도착률을 바꾸지 않음).
- 필수 중단: `entry_status` = 0 이 2틱. Apache 가 바로 503 을 주고(균형기 timeout 을 뺀 까닭, §9-1 실측) WAS 로 가는 요청은 평시처럼 빨라 부하기 10초 시간 초과가 없다. apache2 재시작 순간은 연결 거부로 바로 끝나지만 부하기는 연결 거부도 0 으로 적으므로, 그 순간에 틱이 걸리면 0 이 한 틱 나올 수 있다(첫 녹화 2026-12-12 에서 cleanup 재시작 틱에 한 번, 주입 재시작은 틱 사이라 없음). 1초 남짓이라 연속 2틱이 되지 않아 중단 확률은 0 에 가깝다. 웹 서버 작업자 한도(설치 템플릿은 MPM 설정을 바꾸지 않아 Ubuntu event 기본 MaxRequestWorkers 150, `civil-petition/deploy/steps/web.sh:2-3`)는 빠른 503 과 평시 요청이라 차지 않는다.
- 회복: target_health 200, entry_status 200, lookup_nonok_rate < 0.1 이 2틱(10분). 되돌린 Apache 는 재시작으로 구성원 상태가 새로 시작해 다음 요청부터 정상.

모의(스크립트 `f94r_breaker_sim.py`, 결과 `f94r_breaker_sim.out.json`, 각 300회 15분, 지휘 세션 scratchpad `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/f94/`): 조회만 포아송으로 넣고 404 확률 p(없는 번호 1% 와 보수적인 0.6% 두 값), 두 WAS byrequests, 404 면 그 WAS 를 30초 오류, 둘 다 오류면 503. 틱 15초, 조회 창 30초.

| 상주 + 읽기 rps(KST 시각 대략) | 둘 다 빠진 시간 평균(p 0.6% ~ 1%) | 창 비정상 중앙값 | 창 0.3 미만 비율 | 성공 도달 95% 분위 | 못 이룸(300번 중) | 30초 창 조회 최소 |
|---|---|---|---|---|---|---|
| 5 + 10 (4시) | 0.22 ~ 0.36 | 0.04 ~ 0.36 | 0.66 ~ 0.45 | 660 ~ 345초 | 6 ~ 0 | 118 |
| 10 + 20 (7 ~ 8시, 0 ~ 1시) | 0.42 ~ 0.58 | 0.45 ~ 0.64 | 0.36 ~ 0.16 | 255 ~ 150초 | 0 | 286 |
| 18 + 36 (10시) | 0.61 ~ 0.74 | 0.66 ~ 0.78 | 0.13 ~ 0.03 | 135 ~ 105초 | 0 | 553 |
| 24 + 48 (12시, 20시) | 0.68 ~ 0.79 | 0.73 ~ 0.83 | 0.06 ~ 0.01 | 105 ~ 60초 | 0 | 743 |
| 30 + 60 (15 ~ 17시) | 0.73 ~ 0.83 | 0.78 ~ 0.86 | 0.03 ~ 0.00 | 105 ~ 60초 | 0 | 943 |

평시(주입 없음) 저점 30초 창 비정상 비율 99% 분위 0.028, 최대 0.033(같은 스크립트) → 회복 문턱 0.1, 성공 문턱 0.3 과 충분히 떨어짐.

모의는 평시의 몰림, 로그인 상태 변화, 고정 세션 쏠림을 빼고 조회 흐름만 넣었다. 고정 세션(로그인한 요청)은 빠진 WAS 를 다른 WAS 로 넘기므로 상태 전이에 영향이 없고, 조회는 쿠키 없이 byrequests 라 모델과 같다. 저점에서 성공이 늦거나 못 이룰 수 있어 녹화 시각을 KST 09 ~ 23시로 좁힌다(큐 note, k6 부하 시각 위상 약 37분을 넣어도 상주 10 + 조회 20 rps 이상).

### 9-3. 되살리기 길

cleanup 은 운영자가 sudo cp 로 백업을 되돌리고 sudo systemctl restart apache2, sudo rm -f 백업. 운영자 세션이 못 하면 root 가 같은 일, cleanup 이 안 오면 가드(max_injection 20m + 600초)가 같은 일을 한다. 상태를 바꾸는 새 동작이 없고(기존 config 동작), cleanup 네 경우(정상, 재부팅 뒤 가드 파일 없음, 운영자가 먼저 되돌린 뒤 가드 발동, 앞 실행이 남긴 백업)와 cleanup 이 안 올 때, 운영자 세션 실패 때를 `tests/test_ready_profile_executors.py` SmsVmExecutorTests.test_f94r_contract_adds_a_breaker_condition_to_the_web_balancer_and_puts_it_back 이 시험한다.

### 9-4. 첫 녹화 실측 (case-f94-r-v4-0d11224d, 2026-12-12)

큐 note 의 첫 실행 확인 (1) ~ (7) 결과(검증 보고서 `~/dev/testbed-ops/verifications/2026-12-12-1614-F94-R-run-0d11224d.md` 4절, 6절). 주입은 KST 15:13(약 85 rps). (1) 운영자 sudo 네 줄과 cleanup 세 줄이 WARN 으로 옴, awk 줄의 탭은 syslog 8진 표기 `#011`, 큰따옴표는 그대로, 줄 잘림 없음. (2) AH01174 가 두 WAS 주소로 번갈아(한 WAS 가 빠지고 몇 초 안에 다른 WAS, 그 짝이 retry 30초 주기), AH01170 은 접근 로그 503 수와 같다. 전달은 주입 뒤 약 13분 0줄, 그 뒤 몇 분마다 묶음(분당 약 950줄)으로 밀려 cleanup 뒤 39.5분에 끝났고 skipped 안내 줄은 없었다. 녹화 끝(post_window 20분) 안에 받은 몫은 장애 앞 약 6분 치뿐이다. (3) 접근 로그 5xx 는 분당 4,000 ~ 4,800줄을 다음 분 안에 받았다(설계가 걱정한 분당 상한 약 1,450줄에 묶이지 않음). (4) apache2 주 pid 가 주입과 cleanup 에 바뀜. (5) 503 마다 AH01170 한 줄, 부하기 시간 초과 0(timeout=30 붙잡힘 없음), 조회 비정상 비율 장애 38틱 중앙 0.863(모의 피크 위 끝), 성공 연속 3 은 적용 뒤 78초. entry_status 는 장애 중 0 없음, cleanup 재시작 틱에 한 번 0(§9-2). (6) 두 WAS java pid 그대로, wassvr02 앱 로그 0줄, dbsvr01 CPU 오히려 내려감(평시 1분 값 중앙 약 22%), 5432 연결 평시 수준. (7) cleanup 뒤 차단 줄과 503 이 그치고 회복 확인 46초. 로그 꼬리: 오류 로그 감시 b5d1b809 가 cleanup 뒤 39.5분이라 다음 같은 테스트베드 녹화에 섞일 수 있다. controller `receive_tail_log_monitors` 칸은 아직 없다(검증 덧줄 '로그 꼬리 칸 필요', 지휘가 정한다).

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례와 요소별 대응표가 있고 기전이 원본과 같다(원칙 1): §2. 잘못된 차단 설정 → 의도보다 낮은 문턱에서 작동 → 멀쩡한 하류로 가는 요청 503.
- [x] 분류 장부를 갱신했고 묶음 G 19(14%), 정답 위치 민원 웹 서버 2, 결제 경로 14(10%), 서비스 민원 19, 고른 이유와 단순 규칙 판정 통과(원칙 2): §3, 장부 §4-1 F94-R 행, §6 기록.
- [x] 근본 원인 위치가 확인됐다(G1): §4(사이트 파일 16행, 계약 565-571행, Apache 소스 줄).
- [x] 근본 원인 흔적이 119 실데이터에서 조회됐다(원칙 3): §7 표 4, 5단계(auth.log 감시의 운영자 줄 꼴, apache2 프로세스 표본)와 2, 3단계 통로(오류 로그 감시 전달 실측).
- [x] 핵심 증거가 표본 데이터에만 있지 않다(원칙 3): 로그 감시 전수, 프로세스 전체 표본.
- [x] 계기 흔적(원칙 4): 운영자 sudo 줄(awk 둘째 값에 바뀐 줄), apache2 주 pid 바뀜. 인공 지연 없음.
- [x] 정답이 관제 데이터로 낼 수 있는 결론이다(원칙 5): §5. 오류 로그 문구가 까닭을 직접 말한다.
- [x] 정답지 세 칸이 원칙 6대로 채워졌다: §5.
- [x] 감지, 피해 판정, RCA 증거가 각각 적혀 있다(원칙 7): §6.
- [x] 주입 도구가 데이터에 시나리오 id 를 남기지 않는다(원칙 8): 운영자 계정 sysop, 파일 이름 petition.conf.new, 인자는 Apache 표준 인자. 실행기 연결의 줄은 첫 rsyslog 규칙이 돌린다.
- [x] 부하 상한과 서킷브레이커를 고려해 피해가 실제로 날 계산이 있다(원칙 9): §9(Apache 의 forcerecovery 기본값을 끄는 까닭 포함).

## 13. VM 접속 기록

설계 조사에서 VM(websvr01, wassvr, dbsvr01) 에 접속하지 않았다. 평시 값은 모두 119 조회(q119-ch.sh, VictoriaMetrics HTTP)로 쟀다(§7). 사이트 파일의 /petition/ ProxyPass 줄은 저장소 템플릿과 render.py 렌더 결과로 확인했고(시험이 S 인벤토리로 렌더해 줄이 꼭 하나인지 본다), VM 의 실제 파일은 첫 실행 preflight(그 줄이 파일에 꼭 하나인지)가 확인한다.

## 14. 평가 반영 기록

- 1차 평가(review-10a, 2026-12-09) 차단 3건 반영: (1) 진행 대본 preflight 와 baseline.required 의 진입 탐침을 SMS 테스트베드 것("vm-sms-entry-health", 러너 `backend/app/live_probes.py:1147-1148`)으로 바꿨다(F39-P 블록을 본뜨며 남은 SMS + NMS 탐침). (2) Apache 가 503 마다 AH01170 줄을 남겨 바쁜 시간 오류 로그 감시도 분당 전달 상한(119 실측 최대 1,455)을 넘으므로, 오류 로그 근거(must_support 셋째, distinguishing_evidence 와 _ko, root_cause 관측 경로, §7 2, 3단계)에 "늦게 들어오거나 일부 빠질 수 있다" 조건을 달고 AH01174 는 "하나 이상의 WAS 주소로" 로 좁혔다. (3) 실행 매트릭스 행 둘째 열의 '|'(생성기가 이스케이프를 보지 않고 열을 나눔)를 없애 매니페스트 matrix_location_transport 가 "V/ssh vm.service(civil-petition-sms websvr01, ..." 로 시작하게 했다.
- 권고 반영: 원문 Monitoring 갱신 문장을 §2 와 자료 문서 M23 행에 더했다. user_impact 끝의 사용자 행동 단정("거절된 신청은 다시 한다")을 "거절된 신청은 저장되지 않는다(커밋된 것은 잃지 않는다)" 로 바꿨다.
- 지휘 세션 추가 사실(2026-12-09, F86-R 평가에서 나옴: balancer 로 넘기는 ProxyPass 의 timeout=30 은 읽기 상한이 아니라 구성원 기다림 상한) 반영: 템플릿(T, S 같은 `templates/web/petition-site.conf:16`)을 확인하니 첫 설계의 전제(둘 다 빠지면 바로 503)가 그 인자 때문에 틀렸다. 첫 계약(ProxySet 줄에 인자 덧붙임)은 토막마다 처음 온 요청 하나를 최대 약 30초 붙잡는다(104 docker apache2 2.4.58 시험, §9-1 표). 계약을 같은 기전 안에서 /petition/ ProxyPass 줄로 옮겨, 운영자가 그 줄의 `timeout=30` 자리에 `failonstatus=404 forcerecovery=Off` 를 쓰는 꼴로 바꿨다(§2 차이 4). 정답 위치, 묶음, 판정, 모의는 그대로이고, 정답지, 진행 대본, profiles, 실행기 계약과 주석, 시험, 매트릭스, 장부, 큐 note 를 같이 고쳤다. 이 설계는 WAS 응답 읽기 상한(기본 Timeout 300초)을 쓰지 않는다.
- 2차 평가(review-10b, PASS) 권고 반영: timeout 을 남겼을 때의 동작을 고쳤다. find_best_worker 가 기다리는 동안 균형기 timeout 을 0 으로 두어, 토막마다 처음 온 요청 하나만 최대 약 30초 붙잡히고 나머지는 바로 503 이다(평가자 동시 요청 시험). "작업자 한도 150 을 넘어 진입까지 막힌다" 는 틀린 말이라 지웠다(§2 차이 4, §9-1, story_ko.design_notes, 큐 note). 계약 동작은 그대로다. 큐 note 첫 실행 확인 (5) 의 "접근 로그 응답 시간"(combined 꼴이라 119 로 확인 못 함)을 "오류 로그 AH01170 이 503 마다 남는지와 부하기 entry_status 0 틱이 없는지" 로, user_impact 의 "다시 로그인한다" 를 "로그인이 풀린 세션은 다시 로그인해야 한다" 로 바꿨다.
