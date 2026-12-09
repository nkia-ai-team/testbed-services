---
title: F55-P 설계 시트, 민원 포털에서 운영자가 WAS 두 대에 클라이언트 주소 기준 요청 한도 필터를 켜 포털 전체가 한 클라이언트로 세어짐
status: Draft
owner: project
last_reviewed: 2026-12-09
tags:
  - scenario
  - design
  - operator-change
  - civil-petition
summary: 민원 포털(civil-petition, SMS + NMS 테스트베드)에서 운영자 sysop 이 자동화 도구를 막으려는 보호 조치로 WAS 두 대(was01, 2분 뒤 was02)의 Tomcat 전역 /etc/tomcat10/web.xml 에 Tomcat 기본 요청 한도 필터(RateLimitFilter, 클라이언트 주소마다 1분 100회, 넘으면 503)를 넣고 tomcat10 을 재시작하자, WAS 로 오는 요청이 모두 웹 서버 web01 균형기 주소 하나에서 와서 필터가 포털 전체를 한 클라이언트로 세고 요청 대부분을 앱에 닿기 전에 거절하는 시나리오(PostHog 2025-10-24 재구성)의 설계 근거.
---

# F55-P 설계 시트

- id `F55-P`, slug `f55-p-petition-was-rate-limit-filter-rollout`, 도메인 `civil-petition`(SMS + NMS 테스트베드)
- 반복 9 의 둘째 후보(첫 후보 F93-R 폐기 뒤, 지휘 세션 지시 'civil-petition 쪽 절반')
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드, 녹화 대기 큐에 추가
- 주입 수단: 기존 실행기 `vm.service` 에 새 동작 `rollout-add` 와 첫 계약. 기존 동작(stop, restart, config, war, rollout)과 파라미터, 줄 위치는 그대로(새 코드는 파일 끝 `if __name__` 앞에 덧붙임). 동반 부하 없음(상주 부하가 피해를 낸다)
- 정답지 근거 칸은 처음부터 방향과 조건으로 썼다(사용자 결정 2026-12-09, `files-and-checks.md` "정답지 근거 항목 쓰기"). 실측 숫자와 시각은 이 시트와 story_ko.design_notes 에 둔다.

## 1. 요약과 비유

민원 포털은 웹(web01), WAS 두 대(was01, was02), DB(db01) VM 이 라우터(rt-core01)로 이어진 전통 3계층이다. web01 의 Apache 균형기가 /petition/ 요청을 두 WAS 의 Tomcat 으로 넘기므로, WAS 가 8080 으로 받는 연결은 모두 web01 업무 주소(192.168.124.11)에서 온다(연결 표본 실측, §7). Tomcat 에는 방문자의 원래 주소를 되살리는 설정(RemoteIpValve, RemoteIpFilter)이 없다.

운영자 sysop 이 자동화 도구 몰림을 막으려는 보호 조치로 Tomcat 이 기본으로 주는 요청 한도 필터(`org.apache.catalina.filters.RateLimitFilter`)를 두 WAS 의 모든 앱에 건다. was01 에 로그인해 Tomcat 전역 설정 `/etc/tomcat10/web.xml` 을 옆에 백업하고(`sudo cp -p`), 닫는 줄 `</web-app>` 앞에 필터 선언(클라이언트 주소마다 1분 100회, 넘으면 503)과 `/*` 매핑을 sed 하나로 넣고, `sudo systemctl restart tomcat10` 뒤 `systemctl status` 가 active 인 것만 보고, 2분 뒤 was02 에서 같은 네 줄을 친다. 필터는 요청의 원격 주소로 센다. WAS 에서는 그 주소가 늘 web01 하나라, 필터가 포털 방문자 모두를 한 사람으로 세고 약 1분 창마다 처음 109건만 통과시킨 뒤 나머지를 앱과 DB 에 닿기 전에 바로 503 으로 돌려준다. 약 10분 뒤 운영자가 서버마다 백업을 되돌려 재시작하면 포털이 돌아온다. DB, 망, 웹 서버 설정, 앱 코드는 내내 그대로다.

비유: 건물 입구 경비가 "한 사람이 1분에 100번 넘게 드나들면 막는다" 는 규칙을 세웠는데, 손님은 모두 같은 셔틀버스 한 대로 들어와 경비가 버스 번호판으로 사람을 센다. 버스가 1분에 100명을 넘게 내려 주면 나머지는 모두 문 앞에서 돌아간다. 건물 안 사무실은 오히려 한가하다.

## 2. 원본 사례

- **PostHog, 2025-10-24**, 공식 사후 보고 [Feature flags recurring outages post-mortem](https://posthog.com/handbook/company/post-mortems/2025-10-21-feature-flags-recurring-outages.md) (2025-10-21 ~ 10-28 사고 묶음 문서의 10-24 절). 자료 문서 `ref-real-world-incidents.md` M19 에 이미 있다(F55-R 설계 때 더함, 2026-10-10 공식 사후 보고에서 세부 보강). 이번에 자료 문서에 더한 것은 없다. 자료 문서 행의 사실(원문에서 옮긴 것):
  - 18:00 ~ 19:12 UTC(72분) 전 세계 flag 평가 요청의 약 97% 가 HTTP 429.
  - 보호 조치로 /flags 엔드포인트에 IP 기준 요청 한도(PR #40074)를 배포했는데, tower-governor 미들웨어가 "saw all traffic as coming from a single IP (our load balancer) rather than actual client IPs".
  - X-Forwarded-For 를 무시하는 기본값이 신뢰하는 로드밸런서 뒤 구성에 맞지 않았고, 시험은 서비스로 직접 들어오는 트래픽만 다뤄 운영 로드밸런서 뒤 트래픽을 다루지 않았음.
  - 탐지는 고객 보고("No alerting configured for 429 errors", 탐지까지 62분). 19:02 원인 확인, 19:05 요청 한도를 꺼 19:12 회복.
- 재구성에 쓰는 Tomcat 의 사실(원문 확인, 2026-12-09 웹 조회): Tomcat 10.1.55 의 `RateLimitFilter` 는 `request.getRemoteAddr()` 로 세고, 한도를 넘으면 `sendError(statusCode, statusMessage)` 로 끝내고 WARN 줄을 남긴다. 기본 bucketDuration 60, bucketRequests 300, statusCode 429. 기본 계수기(FastRateLimiter)는 창을 2의 거듭제곱 ms 로 맞춰 60초를 65.536초로 하고 몫을 같은 비로 늘린다(100 → 109). 창 번호는 `현재 시각 ms >> 16` 이라 시계가 맞는 두 서버는 같은 창 경계를 쓴다. 클래스 문서의 경고: "if Tomcat is behind a reverse proxy then you must make sure that the Rate Limit Filter sees the client IP address", 그러지 않으면 "will result in a self-inflicted DoS attack". 출처: `https://raw.githubusercontent.com/apache/tomcat/10.1.55/java/org/apache/catalina/filters/RateLimitFilter.java` 와 같은 판의 `util/FastRateLimiter.java`, `util/RateLimiterBase.java`, `util/TimeBucketCounter.java`, `filters/LocalStrings.properties`. 이 필터는 Tomcat 10.1.9 / 9.0.76 에서 더해졌다.

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | 보호 조치로 /flags 에 IP 기준 요청 한도를 배포(PR #40074) | 운영자가 보호 조치로 두 WAS 의 Tomcat 전역 설정에 주소 기준 요청 한도 필터를 넣고 재시작(손 배포, 2분 사이 차례) |
| 원인이 된 결함 | 한도 미들웨어가 클라이언트를 연결 주소로 셈. 로드밸런서 뒤라 모두 LB IP 하나(X-Forwarded-For 무시가 기본) | 필터가 클라이언트를 요청의 원격 주소로 셈. Apache 균형기 뒤라 모두 web01 주소 하나(RemoteIp 설정 없음) |
| 전파 경로 | 한 IP 의 몫이 곧 차서 나머지 요청이 모두 거절 | WAS 마다 약 1분 창의 앞 109건만 통과, 나머지 거절. 두 WAS 가 각자 센다 |
| 사용자 증상 | flag 평가 요청 약 97% 가 429 | 포털 요청 대부분이 503(필터의 statusCode 설정값), 시각에 따라 약 77 ~ 96%(§9) |
| 원인 쪽 상태 | 서비스는 건강하고 빠름(거절은 미들웨어) | WAS 의 Tomcat 과 앱은 떠 있고 한가함, DB 정상 |
| 탐지된 경로 | 고객 보고(429 경보 없음), 62분 | 접근 로그 감시의 5xx 줄(web01, 두 WAS), WAS auth.log 와 syslog 의 운영자 sudo 줄(필터 블록이 sed 줄에 보임), java 재시작, 연결 표본의 상대 주소 하나 |
| 완화와 복구 | 요청 한도를 꺼 회복(19:05 끔, 19:12 회복) | 운영자가 web.xml 백업을 되돌리고 재시작(cleanup) |

기전 확인: "보호 조치로 클라이언트 주소 기준 요청 한도를 켬 → 서비스가 로드밸런서(프록시) 뒤라 모든 요청의 연결 주소가 하나 → 한도가 모든 트래픽을 한 클라이언트로 세어 요청 대부분을 거절 → 한도를 꺼 복구" 고리가 같다. 다른 점(기전을 바꾸지 않음):

1. **상태코드**: 원본은 429(미들웨어 기본값), 재구성은 운영자가 503 으로 둔다(필터 기본은 429). 고른 까닭: 이 테스트베드의 접근 로그 감시 패턴(`log-monitors.json:35`, `:69`)이 5xx 줄만 싣고 정답지가 피해 흔적을 119 에 남겨야 해서다(vm-testbeds.md 합격 기준). 429 면 거절 줄이 119 어디에도 남지 않는다(Tomcat 자신의 WARN 줄은 catalina 로그에만 있고 그 로그는 119 에 오지 않는다, §7). 증상 성격(빠른 거절, 서비스는 건강함)은 같다. 거절 상태코드를 503 으로 두는 것은 흔한 운영 선택이라(예: nginx limit_req 의 기본 거절 상태 503) 재구성의 몫으로 적는다. 그 대가로 원본의 탐지 공백은 재현하지 않는다: 원본은 429 라 경보가 없어("No alerting configured for 429 errors") 고객 보고로 62분 뒤에야 알았지만, 이 재구성의 503 은 5xx 감시 줄로 바로 119 에 남는다(평가 review-09c 추가 권고).
2. **배포 방식**: 원본은 코드 PR 배포, 재구성은 Tomcat 기본 필터를 설정 파일로 켬. 결함의 자리(한도가 세는 열쇠가 프록시 주소)는 같다. 그래서 묶음은 J 가 아니라 G 다(§3).
3. **거절 비율의 모양**: 원본은 한도가 곧 차서 약 97% 거절. 재구성은 고정 창(약 65초)마다 앞 109건이 통과해 거절 비율이 부하에 따라 다르고(저점 약 77%, 피크 약 96%) 창 경계마다 물결처럼 오르내린다. 원본의 한도 수치와 창은 보고에 없다.
4. **배포 차례**: 원본은 한 번 배포, 재구성은 두 WAS 에 2분 사이로 차례(전통 3계층의 손 배포 꼴). 처음 2분은 was01 몫(약 절반)만 영향.
5. **길이**: 원본 72분, 재구성 약 14분(첫 재시작부터 둘째 서버 되돌림까지, min_hold 10분).
6. 원본이 말하지 않은 원인 귀속: 원본은 누가 왜 그 기본값을 썼는지 말하지 않는다. 재구성은 운영자가 값을 골랐다고 하고 그 까닭은 데이터 밖(beyond_data)이다.

같은 원본의 기존 시나리오: F55-R(정식, 음식배달 dispatch 새 릴리스의 원격 주소 기준 한도, J+G, 배달 서비스). 같은 원본의 막힌 후보: 장부 §5 와 거부 목록의 banking nginx limit_req, food MySQL 계정 쓰기 한도(2026-10-08), food restaurant 릴리스 IP 한도. 이 후보는 도메인(VM 민원), 수단(vm.service 운영자 설정 배포), 피해 경로(Tomcat 필터가 앱 앞에서 거절)가 모두 다르다. ID 는 같은 원본이고 일부만 비슷해(설정 배포, 다른 부품) F55 사례군의 P 로 두었다(R 은 F55-R 이 씀).

## 3. 숫자 근거 (2026-12-09, `scenario-stats.py`, 정식 + 후보)

- 서비스(정식 + 후보, 고를 때 기준): civil-petition 17, commerce 40, core-banking 39, food-delivery 39(합 135). 민원이 가장 적다. 지휘 세션 지시로 이 반복은 civil-petition(T) 쪽이다. T 후보 10개 가운데 정답이 WAS 인 것은 0개(S 의 F84-R 하나뿐), 라우터 3, DB 쪽 6, 웹 1.
- 묶음(합계 135 → 136, 20% = 27.2): **G 17 → 18(13.2%)**. J 21(15%), D 19(14%), P 15, A 13, L 10. 주 묶음 G(설정 오배포): 바뀐 것은 두 WAS 의 Tomcat 전역 설정 파일에 넣은 필터 선언이고 WAR 코드(J), DB, 자격 증명(O), 망(K), 자원(A)은 그대로다. 거절은 WAS 가 바쁘거나 풀이 차서가 아니라 필터의 셈 열쇠가 웹 서버 주소 하나뿐이어서 나므로 E 가 아니고, 의도한 대상(두 WAS)에 의도한 필터를 넣었으니 P 도 아니다. 원본과 같은 M19(레이트 리밋 오설정) 계열이고, 장부가 M19 를 G 로 본 F55-R(J+G)의 G 부분과 같다. 보조 묶음은 두지 않았다. G 는 변경 계기 '예'.
- 정답 위치: **민원 포털 앱 1 → 2(1.5%)**. 장부 §2-1 정의 '민원 포털 WAS 의 Tomcat 앱 자체(WAR 코드, 앱 설정 petition.xml 의 데이터소스, Tomcat 프로세스)' 의 Tomcat 몫이다(Tomcat 전역 web.xml 은 WAS 의 Tomcat 설정). 노드, 디스크(14, 10%)와 DB 쪽(DB 인스턴스 6, DB 테이블(민원) 3, DB 계정 5)에 몰린 민원 후보를 덜어 준다. 결제 경로 14/136(10%, 무관).
- 같은 정답 위치의 F84-R(S): 묶음 G 와 '두 WAS 차례 배포' 꼴이 같지만 기전이 다르다(F84-R 은 낡은 DB 접속 설정으로 앱이 DB 에 못 붙어 요청마다 앱 ERROR, F55-P 는 요청이 앱 앞 Tomcat 필터에서 거절되어 앱 로그와 DB 가 조용함). 겉 증상(WAS 설정 배포 뒤 포털 5xx)이 같고 정답 자리가 같아 관제 AI 가 "WAS 설정 배포 = 정답" 으로 찍을 수 있다는 점은 §8-3 에 적었다.
- 왜 이 후보인가: 3-2 목록을 숫자로 줄 세우면 남은 후보 가운데 정답 위치가 가장 적은 축(민원 포털 앱 1)이고, T 테스트베드에서 정답이 WAS 인 첫 후보다. 원본이 공식 사후 보고이고 Tomcat 기본 기능만으로 기전이 그대로 재현된다(§4-3 재현).

### 3-1. 단순 규칙 적중률

`python3 ~/.claude/skills/testbed-scenario-create/scripts/scenario-stats.py <WT> --candidate F55-P`(2026-12-09, 정답지를 쓴 뒤): 판정 **통과**.

- 세트 구성(장부 묶음) 변경 원인 16/31(51.6%) → 17/32(53.1%), 하한 30% 위.
- 규칙 1, 2, 6: 적중률 9.7% → 9.4%, 정밀 75.0% 그대로(미끼와 함께 60.0%). 규칙 5: 41.9% → 40.6%. 규칙 3, 4: 0 그대로. 규칙 내용은 스크립트 안에만 있어 적지 않는다.

### 3-2. 넓게 뽑은 후보와 버린 이유 (반복 9 둘째 후보 단계)

부품 넷 이상(WAS, DB, 라우터, 웹, 망)에서 "실제 기전 × 부품" 으로 뽑았다. 이번 실행에서 이미 만든 것(F86-R, F87-R, F39-P, F88-R, F89-R, F90-R, F38-P, F92-R)과 폐기된 F91-R, F93-R 의 기전은 뺐다.

| # | 후보 | 원본 | 부품, 묶음, 정답 위치 | 결과 |
|---|---|---|---|---|
| 1 | 운영자가 두 WAS 에 Tomcat 주소 기준 요청 한도 필터를 켬(프록시 뒤라 한 클라이언트) | PostHog 2025-10-24 공식 | WAS, G, 민원 포털 앱(1) | **채택** |
| 2 | 운영자가 두 WAS 의 JVM 힙(-Xmx)을 너무 작게 배포 | 공식 사후 보고 못 찾음(웹 검색 2회, 블로그와 벤더 KB 뿐) | WAS, G, 민원 포털 앱 | 버림(원칙 1) |
| 3 | 외부 폴러가 비싼 구절 검색 빈도를 올려 db01 CPU 포화 | Fly.io 2026-04-23 공식 | DB, E, DB 인스턴스 | 보류: `vmload.north_south` 는 부하기 스크립트의 baseline 여정만 보내 구절 검색만 늘릴 수 없고, 바꾸려면 `civil-petition/loadgen` 과 부하기 설치가 바뀌어 '사람 검토 필요'(vm-testbeds.md). CPU 경쟁만으로는 풀 한도까지 가는지도 계산이 갈린다 |
| 4 | db01 에서 무거운 읽기 작업(여러 세션)이 CPU 를 잡음 | Slack 2025-11-01 공식 | DB, A, DB 인스턴스 | 버림(원칙 9): 리눅스가 실행 중 스레드마다 CPU 를 나눠 온라인 질의는 느려질 뿐이고, 두 WAS 풀(80)을 채우려면 작업 세션이 수백 개여야 한다(계산: 온라인 수요 약 1.2 코어, 4 vCPU, 평형 활성 백엔드 k ≈ 0.43 × 작업 세션 수) |
| 5 | 사설망이 연결을 버림: db01 NIC 패킷 손실 | Magic Pages 2026-10-20 공식 | 망, K, 노드, 디스크(14) | 순위 뒤: 정답 위치가 가장 많은 축(노드, 디스크 10%)이고 T 의 K 후보가 이미 셋(F72-P, F72-H, F82-R). `vmlink.qdisc` 는 live 가 아니다 |
| 6 | 라우터 conntrack 표 가득 | (기전 원본 없음) | 라우터, A, 노드 | 버림(원칙 1): 실행기 `router.resource` conntrack 은 쓰이지 않는 주소 사이 항목을 채우는 꼴이라 실제 원인(연결 증가나 한도 하향)과 기전이 다르다 |
| 7 | 라우터 CPU 부족(감시 작업이 프로세스를 끝없이 띄움) | Open Telekom Cloud 2019-03-30 공식 | 라우터, A, 노드 | 버림(원칙 9): 라우터의 패킷 전달은 커널 softirq 라 사용자 공간 busy loop(cpu_workers 최대 2)로는 피해가 거의 안 난다 |
| 8 | WAS 야간 보관 배치 시간대 설정 착오로 낮에 돌아 온라인과 충돌 | 공식 사례 못 찾음(시간대로 배치가 낮에 돈 사후 보고) | WAS, G, 내부 배치 작업 | 버림(원칙 1) |
| 9 | web01 Apache 설정 문법 오류로 재시작 실패 | 자료 문서에 맞는 사례 없음(Azure Front Door 2025-10-29 는 설정 상태 불일치로 노드가 못 뜬 꼴, 자료 문서 밖) | 웹, G, 민원 웹 서버(1) | 순위 뒤: F39-P 와 같은 정답 위치, 같은 수단(vm.service config on web01) |
| 10 | Tomcat 세션 복제 포트(4000) 막힘 | - | WAS, K | 버림(원칙 9): 고정 세션이라 복제가 끊겨도 사용자 피해가 없다 |
| 11 | 작업이 DB 연결 슬롯을 쥐어 max_connections 고갈 | 공식 사례 부족(Resend 2026-02-15 는 자료 문서 밖) | DB, E, DB 인스턴스 | 버림(원칙 1, 9): 두 WAS 풀이 이미 쥔 연결(minIdle 5)로 대부분 처리되어 피해가 몰림 순간에만 난다 |

## 4. 인과 사슬 (코드와 인프라 위치)

1. 계기(was01, 이어 was02): 실행기(opsjob, 상시 관리 연결 192.168.127.31, .32)가 서버마다 운영자 홈, tomcat10 활성, `/etc/tomcat10/web.xml` 에 `</web-app>` 이 온전한 한 줄로 꼭 하나인지, 블록이 아직 없는지, 백업이 없는지(state default) 확인하고 U8 가드(백업이 남아 있으면 되돌리고 재시작)를 먼저 건 뒤, 러너가 운영자 단말 주소에서 운영자 sysop 의 ssh 세션(키, pty)을 열어 `sudo cp -p /etc/tomcat10/web.xml /etc/tomcat10/web.xml.bak`, `sudo sed -i -e 's|^</web-app>$|<filter>...</filter-mapping></web-app>|' /etc/tomcat10/web.xml`, `sudo systemctl restart tomcat10`, `sudo systemctl status tomcat10 --no-pager | head -n 15 || true` 를 친다. was01 다음 120초 쉬고 was02(`scripts/scenarios/profiles/vm_service_executor.py:496-505` CONTRACTS["F55-P"], `:463-491` ADD_BODY 의 rollout-add 노드 함수, `:478-483` op_apply_script, `:378-417` ROLLOUT_DISPATCH, `:280-281` 서버 사이 120초와 되돌림 사이 45초).
2. 넣는 블록(계약 값, 407자, 한 줄): `<filter><filter-name>RateLimit</filter-name><filter-class>org.apache.catalina.filters.RateLimitFilter</filter-class><init-param><param-name>bucketRequests</param-name><param-value>100</param-value></init-param><init-param><param-name>statusCode</param-name><param-value>503</param-value></init-param></filter><filter-mapping><filter-name>RateLimit</filter-name><url-pattern>/*</url-pattern></filter-mapping>`. 따옴표, 역슬래시, `&`, `|`, `;` 가 없어 sed 치환 글자와 운영자 셸 글자로 같게 읽힌다(실행기 `ADD_BLOCK` 정규식이 강제).
3. 설정 자리: `/etc/tomcat10/web.xml` 은 tomcat10 꾸러미 파일이다(render.py 가 그리지 않는다, `civil-petition/deploy/render.py:146-153` FileSpec 목록에 없음). was01 실측(§13): root:tomcat 0640, 173,862 바이트, `</web-app>` 은 4783 번째 줄 하나(`grep -cx` 1, `grep -c` 1), RateLimit, RemoteIp 없음, tomcat10 과 libtomcat10-java 10.1.55-1ubuntu2~24.04.1, catalina.jar 에 `org/apache/catalina/filters/RateLimitFilter.class`.
4. 세는 열쇠: WAS 에 오는 요청은 web01 Apache 균형기가 보낸다(`civil-petition/deploy/templates/web/petition-site.conf:11-17` Proxy balancer, ProxyPass, `render.py:459-466` BalancerMember 는 두 WAS 업무 주소 8080). 균형기는 자기 업무 주소(192.168.124.11)에서 연결을 맺고, 라우터는 주소를 바꾸지 않는다(라우터 ACL 은 상태 기반 forward 허용뿐, NAT 없음). Tomcat `server.xml:20-33`(Connector 8080, AccessLogValve)에 원격 주소를 바꾸는 Valve 가 없다. 그래서 `request.getRemoteAddr()` 는 늘 192.168.124.11 이다(연결 표본 실측, §7 단계 5).
5. 거절 꼴(재현, §4-3): 필터는 `[RateLimit] initialized with [100] requests per [60] seconds. Actual is [109] per [65] seconds. [enforcing].` 로 뜨고, 같은 주소의 110번째 요청부터 `sendError(503, "Too many requests")` 로 끝낸다. 접근 로그 줄은 `<주소> - - [...] "GET ... HTTP/1.1" 503 <크기>` 로 감시 패턴 `.*\" 5[0-9][0-9] .*` 에 걸린다(`log-monitors.json:67-69` tomcat-access). 웹 서버는 그 503 을 그대로 돌려주고(균형기는 응답한 구성원을 빼지 않는다, vm-testbeds.md), web01 접근 로그 줄도 5xx 패턴에 걸린다(`:33-35`).
6. 앱 쪽: 거절된 요청은 필터 체인에서 끝나 앱 컨트롤러와 DB 에 닿지 않는다. 앱 로그 ERROR 는 DB 접근 실패 때 남는다(`petition-web/.../ApiExceptionHandler.java:24-26`). 통과한 요청(창마다 앞 109건)은 평시처럼 처리된다.
7. 영향받지 않는 것: db01(PostgreSQL 프로세스와 설정), 라우터, web01 설정, 두 WAS 의 WAR, 데이터소스(petition.xml), 서버 자원.
8. 곁가지: 필터는 루프백(127.0.0.1)도 한 클라이언트로 센다. was02 의 밤 배치 타이머(01:10 통계, 02:20 보관)는 루프백으로 한 번씩 부르므로 막히지 않지만, 녹화 장애 구간을 KST 01 ~ 05시 밖에 두어 평시 배치 줄과 섞이지 않게 한다(큐 note).

### 4-3. 재현 (104 docker, 2026-12-09 13:06 UTC = 22:06 KST)

- 이미지 `tomcat:10.1.55-jdk17-temurin`(VM 의 꾸러미와 같은 Tomcat 판), `--memory 1g --cpus 1`, 컨테이너 안 `conf/web.xml` 의 `</web-app>` 줄 하나(`grep -cx` 1)에 실행기와 같은 sed(`s|^</web-app>$|<블록></web-app>|`)로 같은 블록을 넣고 정적 파일 하나를 `webapps/petition/` 에 둠. `diff` 로 마지막 줄 말고는 원본과 같음을 확인.
- 기동: 'RateLimitFilter [RateLimit] initialized with [100] requests per [60] seconds. Actual is [109] per [65] seconds. [enforcing].', 'Server startup in [803] milliseconds'.
- 같은 주소에서 250번 연속(0.88초): 200 109번, 그다음 503 141번(첫 실패는 110번째). 접근 로그에 503 141줄('100.80.0.1 - - [09/Dec/2026:13:06:35 +0000] "GET /petition/index.html HTTP/1.1" 503 772'), catalina 로그에 거절마다 WARNING 141줄('[RateLimit] [110] Requests from [100.80.0.1] have exceeded the maximum allowed of [109] in a [65] second window.').
- 기록: scratchpad `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/f55p/repro-notes.txt`, `burst.txt`, `block.txt`. 실제 앱 WAR 로는 재현하지 않았다(정적 파일 대신 Spring 앱이어도 필터는 앱 체인 앞이거나 안에서 같은 sendError 로 끝난다. Spring 오류 경로가 거절마다 다른 ERROR 줄을 남기는지는 첫 실행 확인, §9-5).

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): was01 SMS 서버 대상 번호 `bda0dfa8-d90c-455f-b4ae-d20fcb0ae7bd`(target_kind `config`, 결함은 그 서버의 Tomcat 설정, 배포가 먼저 간 서버). 결함은 두 WAS 의 web.xml 에 넣은 필터 선언(세는 열쇠가 프록시 주소)이고, 되돌려야 회복된다.
- 계기(`trigger_target_id`): 비움. 계기도 같은 곳(두 WAS 의 같은 설정 변경과 재시작)이다.
- 원칙 6: 5xx 를 낸 곳도 WAS 지만 Tomcat 이나 앱이 스스로 고장 난 것이 아니고 운영자가 넣은 필터 설정이 원인이다. 웹 서버는 응답을 전달한 피해자, DB 는 오히려 한가해진 구경꾼이다. 원본도 "보호 조치로 배포한 IP 기준 한도가 로드밸런서 IP 하나만 봄" 을 원인으로 적었다(같은 층위).
- 정답 위치 배정 근거: 장부 §2-1 '민원 포털 앱'(WAS 의 Tomcat 앱 자체, Tomcat 프로세스와 그 설정). '민원 웹 서버' 가 아닌 까닭: web01 설정은 바뀌지 않았고 균형기는 원래대로 요청을 넘겼다(원본에서도 로드밸런서는 원인이 아니고 그 뒤의 한도가 원인). '노드, 디스크' 가 아닌 까닭: WAS 자원과 망은 그대로다.
- 채점: 입도 `node`(같은 테스트베드의 F39-P, F80-H, F84-R 과 같은 층위). accept: `was01`, `bda0dfa8-...`, `was02`, `ebdf15e2-477d-4c8f-9afc-f4c4b1baf69b`(원인 자리가 두 서버), 두 WAS auth.log 감시 `245aa6a2-77ec-49eb-a814-387ea4243279`, `c32b8ef2-a73e-4b36-91c6-b039f109189a`, 두 WAS syslog 감시 `2665200d-0f51-4dab-9afe-e8a509d371db`, `e2ed49f0-8d96-4e28-8966-8eb3221173b7`, 두 WAS Tomcat 접근 로그 감시 `69ebf84f-81c2-42f0-b45d-a49f93804e1f`, `63de5bcc-f7cf-478b-ba1e-d9f044a70730`, 두 WAS 프로세스 대상 `9025a962-ad32-4b85-aa11-bc09533a0757`, `26f8af02-0a8e-40dc-817a-684c1da60d58`. partial: `web01`, `c5f7161d-74ea-431d-90a7-09a9d534098f`, web01 접근 로그 감시 `d510390b-d2d3-4da4-9f1b-64af8cd16bdd`(증상 서버만 본 답). db01 은 partial 에 두지 않았다(DB 는 원인 쪽 흔적이 없고 오히려 한가해진다).
- 채점 판별력 한계: accept 에 WAS 서버 대상이 있어 '원인은 모르고 WAS 만 짚은' 답도 입도 채점에서 만점이다(F84-R 과 같은 한계).
- 원칙 5: 정답 "두 WAS 에 넣은 주소 기준 요청 한도 필터가 프록시 주소 하나만 보아 포털 요청 대부분을 거절했다" 는 관제 데이터(운영자 sed 줄에 든 RateLimitFilter 블록, 각 WAS 의 재시작, web01 과 WAS 접근 로그의 5xx, 앱 로그와 DB 의 고요, 연결 표본의 상대 주소 하나)로 낼 수 있다. 필터가 거절마다 남기는 WARN 줄(가장 직접적인 증거)은 catalina.out 감시가 지금까지 119 에 0줄이라 `beyond_data` 로 옮겼다(첫 실행 확인, 오면 must_support 로). 운영자 의도는 요구하지 않는다.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 기대(합격 조건 아님) |
|---|---|---|
| 감지(lucida-next) | 이 도메인에서 이벤트가 되는 것은 지표 이상(stream-anomaly)이 주다. 후보: db01 `sms.cpu.utilization`(앱까지 가는 요청이 줄어 내려감), db01, 두 WAS, web01 `sms.netstat.established_count`, WAS 네트워크 수신량 | 이벤트, 이벤트 클러스터, 인시던트는 기대로만. 로그 감시 줄(5xx, auth.log WARN)은 이벤트가 되지 않는다(§11) |
| 피해 판정(러너) | 상주 부하(loadgen VM, domain civil-petition)의 접수번호 조회 비정상 비율 ≥ 0.5, 3틱(§9-3) | 평시 약 0.01, 두 WAS 필터 뒤 30초 창 값이 창 경계마다 오르내림(저점 중앙 약 0.46, 바쁜 시간 0.7 이상, 모의) |
| RCA(합격 기준) | §7 의 SRE 길 | 각 단계 평시 데이터가 119 에 있음을 조회로 확인(§7) |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

알람과 AI 설정과 상관없이 119 에 쌓인 데이터만으로 간다. 장애 때 모양은 모두 "첫 실행에서 확인" 이고, 같은 수단(vm.service 운영자 경로, tomcat10 재시작)과 같은 감시의 실측(12-08 WAS 재시작 작업, F80-H 실행)을 참고로 적는다. 평시 값은 2026-12-09 KST 조회(새 평시 부하 77bb1be 적용 14:36 KST 뒤 포함).

| 단계 | 질문 | 어느 표, 칸, 대상 번호 | 평시 값(119 실조회) | 장애 때 모양 |
|---|---|---|---|---|
| 1 | 사용자가 실패하나 | CH `lucida.lucida_logs_local`(`event_source='log_monitor'`), web01 접근 로그 감시(`host_target_id` c5f7161d, 파일 /var/log/apache2/access.log, 감시 d510390b, 패턴 5xx) | 12-02 ~ 12-09 날마다 0줄(12-08 F80-H 실행 날만 14,708줄) | 첫 실행에서 확인. 기대: 포털 요청의 503 줄이 장애 동안 이어짐(피크에 분당 수천 줄이라 전달이 밀릴 수 있다) |
| 2 | 어느 층이 실패를 냈나 | 같은 표, was01 Tomcat 접근 로그(파일 localhost_access_log.<날짜>.txt, 감시 69ebf84f), was02(63de5bcc) | 12-02 ~ 12-09 날마다 0줄(12-08 F80-H 날 WAS 마다 약 7,330줄, 전달 실측 있음) | 첫 실행에서 확인. 기대: WAS 마다 503 줄. web01 의 5xx 가 WAS 접근 로그에도 있으니 WAS 가 낸 응답이다 |
| 3 | 앱이나 DB 가 고장 났나 | 같은 표, was01 앱 로그(petition.log, 감시 5aad9fbb), was02(e466fa3e); db01 PostgreSQL 로그 감시(17a5d386); VM `sms.cpu.utilization`, `sms.netstat.established_count`, `sms.server.icmp_status`(192.168.126.11, .125.11, .125.12); CH `process_snapshot`(postgres, java) | 앱 로그 ERROR 12-02 ~ 12-09 0줄(12-08 F80-H 날 WAS 마다 약 2.9만), WARN(느린 요청)은 날에 따라 0 ~ 130줄. PostgreSQL 로그 감시 12-09 0줄. 6시간(07:15 ~ 13:15 UTC) db01 CPU 20.2 ~ 33.1%, WAS 3.0 ~ 6.2%, web01 2.5 ~ 5.2%, ESTABLISHED db01 16 ~ 24, WAS 27 ~ 36, web01 76 ~ 86, ICMP 모두 1 | 첫 실행에서 확인. 기대: 앱 로그에 'database access failed' ERROR 가 5xx 만큼 생기지 않고, postgres 가 이어지며, db01 CPU 와 연결 수가 내려간다(앱까지 가는 요청이 준다) |
| 4 | 무엇이 바뀌었나(계기) | 같은 표, was01 auth.log 감시(245aa6a2), was02(c32b8ef2)(warnPattern `sudo:.*COMMAND`); CH `syslog_local`(hostname was01, was02, app_name sudo, systemd); `process_snapshot` 의 java pid | 두 WAS sudo 줄은 12-02 ~ 12-07, 12-09 날마다 `systemctl status tomcat10 --no-pager` 와 `journalctl -u tomcat10 -n 20 --no-pager` 각 3 ~ 6줄(cp, restart 는 12-08 WAR 재배포와 설치 작업 날뿐, 12-09 22:04 ~ 22:05 KST 의 grep, tail 줄은 이 설계의 읽기 확인, §13). syslog 에 sudo 줄과 systemd 의 'Stopping/Stopped/Starting/Started tomcat10.service' 줄(12-08 04:49 UTC 실측). java pid 12-07, 12-09 하루 1개(12-08 재시작 작업 날 was01 6, was02 2) | 첫 실행에서 확인. 기대: 각 WAS 에 'COMMAND=/usr/bin/cp -p /etc/tomcat10/web.xml /etc/tomcat10/web.xml.bak', 'COMMAND=/usr/bin/sed -i -e s\|^</web-app>$\|<filter>...RateLimitFilter...</web-app>\| /etc/tomcat10/web.xml', 'COMMAND=/usr/bin/systemctl restart tomcat10', status 줄(WARN), syslog 의 tomcat10 멈춤과 시작, java 새 pid |
| 5 | 왜 거의 모두가 한도에 걸리나 | CH `lucida.host_connections`(target_id 두 WAS, local_port 8080, direction in, remote_addr) | 12-09 06:00 ~ 13:00 UTC: 두 WAS 8080 들어온 연결 11,299행(표본 시각 1,680) 모두 remote_addr 192.168.124.11(web01) 하나 | 장애 때도 같은 꼴(웹 서버 주소 하나). 원격 주소로 세는 한도에게 포털 전체가 한 클라이언트다 |
| 6 | 되돌렸나 | 4 단계와 같은 표 | 위 | 첫 실행에서 확인. 기대: 약 10분 뒤 was01 'COMMAND=/usr/bin/cp /etc/tomcat10/web.xml.bak /etc/tomcat10/web.xml', restart, 'rm -f /etc/tomcat10/web.xml.bak', 45초 뒤 was02 같은 꼴, 5xx 멈춤 |

조회 근거(모두 분할 칸과 시각 범위를 건 읽기 전용, `q119-ch.sh`, VictoriaMetrics 는 `q119-vm.sh` 와 `/api/v1/series`, 2026-12-09 12:58 ~ 13:31 UTC):

```
-- 단계 1~3: T 로그 감시 날짜별(auth.log, syslog 제외)
SELECT toDate(timestamp,'Asia/Seoul') d, multiIf(host_target_id='c5f7161d-...','web01',host_target_id='bda0dfa8-...','was01',
  host_target_id='ebdf15e2-...','was02','db01') h, replaceRegexpAll(log_attributes['file_path'],'[0-9]{4}-[0-9]{2}-[0-9]{2}','D') f,
  severity_text s, count() c FROM lucida.lucida_logs_local WHERE timestamp_date >= '2026-12-02' AND timestamp > '2026-12-02 00:00:00'
  AND event_source='log_monitor' AND host_target_id IN (<web01, was01, was02, db01>) AND log_attributes['file_path'] NOT LIKE '%auth.log'
  AND log_attributes['file_path'] NOT LIKE '%/syslog' GROUP BY 1,2,3,4 ORDER BY 1,2,3,4
-- 11-30 이후 T 감시 전달 실측(감시별 첫, 마지막 줄)
SELECT host_target_id h, log_attributes['file_path'] f, severity_text s, count() c, min(timestamp), max(timestamp) FROM lucida.lucida_logs_local
  WHERE timestamp_date >= '2026-11-30' AND timestamp > '2026-11-30 00:00:00' AND event_source='log_monitor' AND host_target_id IN (<넷>) GROUP BY 1,2,3
-- 단계 4: 두 WAS sudo 명령 꼴 날짜별
SELECT toDate(timestamp,'Asia/Seoul') d, if(host_target_id='bda0dfa8-...','was01','was02') h,
  replaceRegexpAll(substring(body, position(body,'COMMAND=')+8, 70),'[0-9]+','N') cmd, count() FROM lucida.lucida_logs_local
  WHERE timestamp_date >= '2026-12-02' AND timestamp > '2026-12-02 00:00:00' AND event_source='log_monitor'
  AND host_target_id IN ('bda0dfa8-...','ebdf15e2-...') AND body LIKE '%COMMAND=%' GROUP BY 1,2,3
-- 단계 4: tomcat10 재시작 syslog 줄(12-08 WAR 재배포)
SELECT hostname, app_name, replaceRegexpAll(substring(message,1,110),'[0-9]+','N') m, count(), min(received_at) FROM lucida.syslog_local
  WHERE toYYYYMM(received_at)=202612 AND received_at between '2026-12-08 04:49:00' AND '2026-12-08 04:52:00' AND hostname='was01'
  AND message LIKE '%tomcat%' GROUP BY 1,2,3 ORDER BY 5
-- T 서버 syslog 프로그램 이름(2일): tomcat10 이름 줄 없음(Tomcat 표준 출력은 119 로 오지 않는다)
SELECT hostname, app_name, count(), max(received_at) FROM lucida.syslog_local WHERE received_at > now() - INTERVAL 2 DAY
  AND hostname IN ('web01','was01','was02','db01','rt-core01') GROUP BY 1,2
-- 단계 4: java pid
SELECT target_id, toDate(ts,'Asia/Seoul') d, uniqExact(pid), count() FROM lucida.process_snapshot WHERE ts > now() - INTERVAL 3 DAY
  AND name='java' AND target_id IN ('bda0dfa8-...','ebdf15e2-...') GROUP BY 1,2
-- 단계 5: 8080 상대 주소
SELECT local_port, remote_addr, count(), uniqExact(timestamp) FROM lucida.host_connections WHERE toYYYYMMDD(timestamp) = 20261209
  AND timestamp between '2026-12-09 06:00:00' and '2026-12-09 13:00:00' AND target_id IN ('bda0dfa8-...','ebdf15e2-...')
  AND local_port=8080 AND direction='in' GROUP BY 1,2
-- 단계 3: VictoriaMetrics(13:15 UTC 에 6시간 창)
min_over_time / max_over_time({__name__="<sms.cpu.utilization | sms.netstat.established_count | sms.server.icmp_status>",
  host_name=~"192.168.12[456].1[12]"}[6h])
```

표본 데이터 여부: 1, 2, 4, 6 단계의 로그 감시 줄과 syslog 는 전수 원천(감시 패턴에 걸린 줄), 3 단계의 지표는 1분 SMS 표본, 프로세스 표본은 60초 전체 목록, 5 단계 연결 표본은 30초 표본이다. 트레이스, APM, DPM 은 이 도메인에 없다.

T 감시 전달 실측(지휘 세션 메모 3, 11-30 ~ 12-09): 전달됨: 네 서버 auth.log, syslog 감시, web01 접근 로그와 오류 로그, 두 WAS Tomcat 접근 로그(12-08), 두 WAS 앱 로그, 두 WAS tomcat-localhost(12-08 각 1줄), db01 PostgreSQL 로그(12-08). 0줄: 두 WAS catalina.out(9833b877, abf0bc83). 정답지는 catalina.out 을 쓰지 않는다. 근거 칸에 쓴 감시는 모두 11-30 뒤 전달이 실측된 것이다.

## 8. 관측 근거 요약과 감별

### 8-1. 겉 증상이 비슷한 시나리오와 가르기

| 관측 | F55-P(T, WAS 요청 한도 필터) | F84-R(S, WAS 낡은 데이터소스 설정) | F39-P(T, web01 프록시 대상 오주소) | F80-H(T, db01 PostgreSQL 멈춤) |
|---|---|---|---|---|
| 운영자 줄 | 두 WAS: web.xml cp, RateLimitFilter 블록 sed, restart tomcat10 | 두 WAS: petition.xml cp, 포트 sed, restart | web01: petition.conf cp, awk, restart apache2 | db01: systemctl stop postgresql |
| 5xx 가 나는 층 | web01 과 WAS 접근 로그 둘 다 | web01 과 WAS 접근 로그 둘 다 | web01 만(WAS 접근 로그 조용) | web01 과 WAS |
| 앱 로그 | DB 오류 ERROR 가 5xx 만큼 없음 | 요청마다 'database access failed'(5433 거부) | 조용 | 요청마다 DB 연결 실패 |
| db01 | 떠 있고 한가해짐 | 떠 있고 한가해짐 | 떠 있고 한가해짐 | postgres 사라짐, FATAL |
| 실패 모양 | 창마다 앞 몫 통과, 물결 | 그 WAS 몫 전부 | 전부 | 전부 |
| WAS 8080 연결 | 이어짐(상대 주소 web01 하나) | 이어짐 | 사라짐 | 이어짐 |

### 8-2. 정답지 감별

- must_support(정답지 5개): 두 WAS auth.log 감시와 syslog 의 cp, RateLimitFilter 블록 sed, restart 줄(녹화 앞 구간에는 web.xml 변경이나 재시작 꼴이 없음), 두 WAS 의 tomcat10 재시작 줄과 java pid 바뀜, web01 과 WAS 접근 로그 양쪽의 5xx, 앱 로그의 DB 오류 ERROR 가 5xx 만큼 없음과 db01 의 고요, 8080 상대 주소가 web01 하나.
- must_rule_out(정답지 5개): DB 서버나 PostgreSQL 장애, 망 경로 장애, 웹 서버 설정이나 웹 서버 장애, WAS 자원 고갈이나 처리 한도 초과, 요청 몰림이나 WAR 배포, DB 접속 설정 변경.
- contrast_with: F84-R, F55-R(같은 원본), F39-P, F80-H.
- 근거 칸 글의 규칙 적용(사용자 결정 2026-12-09): 상태코드는 '5xx' 로만 썼다(503 은 설정값이고 VM 에서 실측 전). 수치는 쓰지 않았다(창 길이, 몫, 거절 비율은 설명 칸과 이 시트에만). 서로 다른 서버나 감시 사이의 앞뒤와 간격("2분 뒤", "직전")을 근거 칸에 쓰지 않았다. 주입이 덜어 내는 자원(db01 CPU, 연결)은 "오르지 않는다(내려간다)" 로 썼다. 범위 없는 절대 문장은 "장애 동안", "재기동 순간에는 잠깐 오를 수 있다", "평시처럼 한 표본씩 0 이 날 수 있다" 로 좁혔다. 평시 잡음이 있는 느린 요청 WARN 은 근거로 쓰지 않았다(12-04 WAS 마다 약 100줄). 평시 운영자 점검 줄(status, journalctl)이 있어 "운영자 줄 없음" 대신 "web.xml 을 바꾸거나 재시작하는 꼴이 없다" 로 썼다. 119 에 없는 원천(부하기 결과, 도착률)은 근거 칸에 없다.

### 8-3. 미끼와 "WAS 운영자 설정 배포 = 정답" 지름길

- 러너 U7 미끼(`decoy-deployments.json`, T 대상: web01 config_reapply, was01, was02 war_redeploy)는 정답지 글이 web01, was01, was02 를 모두 이름으로 적어 경로 위 대상으로 빠진다. 이 녹화에는 T VM 미끼가 없을 것이다.
- 같은 정답 위치의 F84-R(S)과 이 후보는 "두 WAS 설정 배포와 재시작 뒤 포털 5xx" 라는 겉 꼴이 같다. 둘 다 정답이 WAS 라 "WAS 설정 배포 줄 = 정답" 이 데이터셋에서 정밀 100% 가 될 수 있다(규칙 판정은 통과). 가르는 근거(앱 로그 ERROR 유무, 바뀐 파일)는 정답지에 있다. WAS 에 무해한 설정 미끼(예: 같은 web.xml 의 세션 시간 값을 바꿨다 되돌림)를 둘지는 사람이 정할 일이다(§13).

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유: 한도가 찬다

- 평시(vm-testbeds.md 피해 계산, 2026-12-09 77bb1be): 합계 저점 15 ~ 피크 90 rps(baseline 5 ~ 30, browse 10 ~ 60). 조회(lookup)는 baseline 30%, browse 45%. 모든 요청이 web01 → 두 WAS 로 간다(byrequests, 세션은 고정).
- 피해는 "자원 경쟁으로 느려짐" 이 아니라 **한도가 찬다**: WAS 마다 약 65.5초 창에 109건까지만 통과. WAS 한 대가 받는 요청은 저점 약 7.5 rps(창에 약 490건), 피크 약 45 rps(약 2,950건)라 창마다 저점 약 78%, 피크 약 96% 가 거절된다. 거절은 Tomcat 이 바로 응답해 앱, DB, 풀, 스레드를 쓰지 않는다. CPU 계산과 무관하다.
- 한 대만 필터인 구간(첫 2분): was01 로 간 몫(약 절반)만 영향. 두 대 구간: 위 비율. was02 재시작 직후 30초는 균형기가 was02 를 빼 모든 요청이 was01(필터)로 간다.
- 지속: 첫 재시작 t0, 둘째 t0 + 약 2분 7초, run 끝 t0 + 약 2분 10초, min_hold 10분 뒤 cleanup: was01 되돌림, 45초 뒤 was02 되돌림. 사용자 피해 구간 약 14분.
- 피해 건수와 로그 줄: 둘째 뒤 web01 접근 로그 5xx 줄은 분당 15rps 약 690, 20rps 약 990, 30rps 약 1,600, 45rps 약 2,500, 90rps 약 5,200(모의 중앙값). WAS 접근 로그는 그 절반씩. 감시 한 대상의 분당 전달 상한(지휘 세션 실측 약 1,450줄)을 30rps 이상에서 넘어 전달이 밀릴 수 있다(줄이 늦게 들어오고, 너무 밀리면 일부를 건너뛸 수 있다, F80-P 11-27 사례). 정답지 must_support 3 은 그래서 "전달이 밀려 늦게 들어올 수 있다" 를 단다.
- 문턱: 설계 §6-3 피해 판정 "사용자 비정상 비율 5% 이상 2분 지속" 에 대해 약 77 ~ 96% 가 약 12분.

### 9-2. 러너 필수 중단 조건(entry_status 0)에 걸리지 않는 이유

- entry_status 는 상주 부하의 마지막 신청 응답 상태, 0 은 10초 안에 응답이 없을 때다.
- 필터의 거절은 즉시 응답이라(재현: 250번이 0.88초) 시간 초과를 만들지 않는다. 신청은 통과하거나 503 이고, 로그인이 거절되어 로그인 상태를 잃은 가상 사용자는 신청이 401 이다. 응답이 온다.
- 0 이 날 길은 재시작 중 포트가 열리고 기동 전인 WAS 로 간 요청이 10초를 넘길 때뿐이다. 균형기가 재시작으로 연결을 거부당한 WAS 를 30초 빼고, T WAS 의 Tomcat 기동은 몇 초(12-08 04:49:02 UTC 재시작: systemd Stopping 부터 Started 까지 0.17초, 앱 기동은 F84-R 시트 인용 실측 약 7초)라 그 창이 거의 없다. 필터는 기동을 늦추지 않는다(재현 'Server startup in [803] milliseconds'). 이 재시작 꼴은 F84-R 의 중단 모의(기동 7 ~ 25초 갈래 모두 2틱 연속 0 이 0/100)와 같다. 재시작 뒤에는 응답이 늘 즉시라 F84-R 보다 중단 길이 넓지 않다.
- 새 평시의 Apache 작업자 한도(지휘 세션 메모 2): 이 장애는 요청을 붙잡지 않고 바로 돌려줘 web01 의 동시 요청이 평시보다 늘지 않는다(오히려 짧아진다). 그래서 F86-R 이 hold 된 "실패 요청이 몰려 작업자 한도를 넘어 신청까지 10초 시간 초과" 길이 없다. 작업자 한도 값에 기대지 않는 논리라 그 값은 재지 않았다.

### 9-3. 판정과 강도

- 강도: 하나로 고정(`approved-fixed-f55-p`): host 192.168.127.31, node was01, unit tomcat10, action rollout-add, file /etc/tomcat10/web.xml, match `</web-app>`, replace = §4 의 블록(bucketRequests 100, statusCode 503), release '-', release_sha256 '-'. 사다리가 없다.
- success: 상주 부하(domain civil-petition) 접수번호 조회 비정상 비율 ≥ 0.5, 3틱(45초). min_hold 10m, settle 60s, level timeout 15m, max_injection_duration 20m. 신청 단계 비율은 쓰지 않는다(F72-P 평가 지적).
- must_rule_out: achieved_rps < 2.0(부하가 끊겼을 때만).
- abort: entry_status = 0, 2틱(§9-2).
- recovery: target_health 200, entry_status 200, 조회 비정상 비율 < 0.1, 2틱, 10분.
- cleanup timeout 15m(서버마다 운영자 세션, 사이 45초).
- preflight: coordinator-clean, clean-window, baseline-traffic, target-health, vm-entry-health. 실행기 preflight(check, 두 WAS 모두): 운영자 홈, tomcat10 활성, `</web-app>` 이 온전한 한 줄로 꼭 하나, 블록 없음, 백업 없음.
- 실행기 run 시간: 운영자 세션 둘(각 몇 초, 상한 300초) + 120초 ≈ 2분 10초.
- 녹화 시각: 장애 구간이 KST 01 ~ 05시에 걸치지 않게(큐 note).
- 안전: 실행기 가드(U8)가 서버마다 변경보다 먼저 걸리고, 기한(max_injection_duration + 600초)이 되면 백업이 남은 서버를 되돌리고 재시작한다. 한 서버에서 운영자 세션이 실패하면 그때까지 간 서버를 root 가 되돌리고 run 이 실패한다. 바꾼 것은 web.xml 끝 줄 하나이고 백업은 같은 폴더에 같은 권한(0640 root:tomcat)으로 남는다.

### 9-4. 모의 (성공 판정과 피해)

- 스크립트 `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/f55p/f55p_sim.py`, 결과 `f55p_sim_result.txt`(2026-12-09). 가정: 합계 R rps 를 baseline 1/3, browse 2/3 로 나누고 조회 비중 30%, 45%, 포아송 도착, 두 WAS 에 번갈아, 필터는 epoch 기준 65.536초 창에 WAS 마다 109건, 창 위상 무작위, 재시작 때 포트 닫힘 3초 또는 7초와 균형기 30초 뺌(그동안 다른 WAS 로), 없는 번호 1% 404, 30초 창 15초 틱. R 마다 40회.

| R(rps) | 둘째 뒤 30초 창 조회 비정상 최소(최소/중앙) | 성공(≥0.5, 3틱)까지 초(중앙/최대), 못 이룸 | 둘째 뒤 거절 비율(중앙) | web01 5xx 줄/분(중앙) |
|---|---|---|---|---|
| 15 | 0.276 / 0.458 | 165 / 240, 0 | 0.769 | 691 |
| 20 | 0.408 / 0.589 | 165 / 165, 0 | 0.826 | 994 |
| 30 | 0.607 / 0.714 | 165 / 165, 0 | 0.883 | 1,596 |
| 45 | 0.746 / 0.803 | 165 / 165, 0 | 0.922 | 2,501 |
| 60 | 0.798 / 0.858 | 165 / 165, 0 | 0.942 | 3,403 |
| 90 | 0.871 / 0.905 | 165 / 165, 0 | 0.962 | 5,207 |

  포트 닫힘 7초 갈래도 같은 값(결과 파일). 평시(필터 없음) 30초 창 조회 비정상 최대: 15rps 0.044, 90rps 0.018(회복 문턱 0.1 근거). 모의는 평시의 1분짜리 몰림 같은 튐을 넣지 않았다: 튐은 거절 비율을 올리는 쪽이라 성공 판정에 불리하지 않고, 응답이 즉시라 중단 확률도 바꾸지 않는다.
- 저점(15rps, 녹화를 피하는 KST 4시 무렵)에서는 둘째 뒤 30초 창 값이 0.5 아래로 내려가는 창이 있지만 3틱 연속이 한 번 이뤄지면 성공이라 40회 모두 이뤘다. 녹화가 피하지 않는 가장 한가한 시각(KST 05 ~ 07시, 합계 약 15 ~ 20rps)도 이 범위다.

### 9-5. 첫 실행 확인 항목 (아직 실측 없음)

- 두 WAS auth.log 감시와 syslog 에 sed 줄이 한 줄로(약 450자) 오는지, 블록 글자가 그대로 실리는지.
- 두 WAS catalina.out 감시(9833b877, abf0bc83, warnPattern WARNING)에 필터의 거절 WARN('Requests from [192.168.124.11] have exceeded ...')이 오는지. 11-20 뒤 0줄이라 오지 않는다고 보고 beyond_data 에 두었지만 확인된 사실은 아니다(평가 권고 4). 재현(§4-3)에서 거절 WARNING 이 catalina 로그뿐 아니라 표준 출력(catalina.sh run 의 /tmp/out.log, 141줄)으로도 나왔고, VM 의 tomcat10 은 표준 출력이 journal 로 가서 rsyslog tomcat10.conf 가 catalina.out 에 쓰므로 감시가 그 파일을 읽을 수 있으면 올 수 있다. 꼭 확인하고, 오면 정답지 must_support 로 옮긴다(사람 검토).
- 두 WAS tomcat10 이 그 web.xml 로 뜨는지(syslog Started, java 새 pid), Tomcat 접근 로그 감시에 503 줄이 오는지.
- web01 접근 로그 감시의 5xx 줄 수와 전달 지연(분당 상한을 넘는 시각대).
- 앱 로그 감시에 'database access failed' ERROR 가 5xx 에 견줘 없거나 아주 적은지, Spring 오류 경로가 거절마다 다른 ERROR 를 남기지 않는지(실제 WAR 미재현).
- 연결 표본의 8080 상대 주소, db01 CPU 와 연결 수 하락.
- 조회 비정상 비율의 오르내림과 성공 판정 시각, entry_status 0 틱(기대 0).
- cleanup 의 운영자 되돌림 줄과 회복.

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(PostHog 2025-10-24 공식 사후 보고, 링크)와 요소별 대응표가 있고 기전이 같다. 상태코드(429 대 503), 배포 방식, 거절 모양, 차례 배포, 길이 차이를 적었다(§2) (원칙 1)
- [x] 분류 장부를 갱신했다(§4-1 행, §6 기록). 묶음 G 17 → 18(13.2%), 정답 위치 민원 포털 앱 1 → 2, 결제 경로 14/136(무관), 민원 17 → 18(가장 적은 서비스). 어느 축도 20% 에 닿지 않고 단순 규칙 판정은 통과(§3-1) (원칙 2)
- [x] 근본 원인 위치가 인프라 지점(was01 의 web.xml 실측, Tomcat 필터 원문, 균형기 설정, server.xml)과 코드 위치(실행기 계약과 운영자 줄, ApiExceptionHandler, 감시 패턴)로 확인됐다(§4) (G1)
- [x] 근본 원인의 흔적 자리가 119 실데이터에 있다: 두 WAS auth.log 감시와 syslog 의 sudo 줄과 tomcat10 재시작 줄(12-08 실측), Tomcat 접근 로그와 web01 접근 로그 감시(12-08 전달 실측), 연결 표본의 8080 상대 주소(12-09 실측)(§7) (원칙 3)
- [x] 핵심 증거가 표본 데이터에만 있지 않다: 로그 감시 줄과 syslog 는 전수, SMS 지표와 60초 전체 프로세스 목록(§7) (원칙 3)
- [x] 계기의 흔적이 있다: 운영자 sudo cp, sed(필터 블록이 줄에 있음), restart 줄과 java 재시작. 인공 지연 없음 (원칙 4)
- [x] 사용자 피해가 나고 그 흔적이 119 에 남는다: web01 과 두 WAS 접근 로그 5xx 줄(원칙 9, 합격 기준)
- [x] 정답이 관제 데이터로 낼 수 있는 결론이다(§5) (원칙 5)
- [x] 정답지 세 칸이 원칙 6대로 채워졌다(§5)
- [x] 감지, 피해 판정, RCA 증거가 각각 적혀 있다(§6) (원칙 7)
- [x] 주입 도구가 데이터에 시나리오 id 를 남기지 않는다: 운영자 줄은 cp, sed, systemctl 뿐이고 블록의 필터 이름은 'RateLimit', 가드 작업 이름 `svc-tomcat10`, 백업 이름 `web.xml.bak`, 실행기 계정 줄은 감시 밖. compile-plan 으로 만든 실행기 입력에 F55, scenario id 가 없음을 §12 시험이 확인 (원칙 8)
- [x] 부하 상한과 타임아웃 사슬(즉시 거절, 균형기 retry 30초와 connectiontimeout 3초, 부하기 10초, 웹 30초)을 넣은 피해 계산과 모의가 있다(§9) (원칙 9)

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

| 근거 | 지금 | 보강하면 |
|---|---|---|
| Tomcat 자신의 로그(catalina): 필터가 거절마다 남기는 WARN 'Requests from [<주소>] have exceeded the maximum allowed ...' | catalina.out 감시가 11-20 뒤 0줄이고 전달되는 syslog 에 tomcat10 이름 줄이 없다(syslog_local). 못 읽는 쪽일 가능성이 크지만 확인은 첫 실행에서 한다 | catalina 로그(또는 journal 의 tomcat10)가 119 로 오면 한도에 걸린 주소가 web01 하나라는 것이 바로 보인다(지금은 beyond_data) |
| 접근 로그 감시가 5xx 만 싣는다 | 429 같은 4xx 거절은 119 에 남지 않는다 | 4xx 비율 지표가 있으면 상태코드를 바꾸지 않은 원본 꼴(429)도 재구성할 수 있다 |
| 접근 로그 5xx 급증, auth.log 운영자 설정 변경 줄 | 이벤트 안 됨 | F39-P, F84-R 시트 §11 과 같음 |
| 감시 한 대상의 분당 전달 상한 | 피크에 줄이 밀림 | 읽기 상한을 올리면 줄이 제시각에 온다 |
| db01, WAS `sms.netstat.established_count`, db01 CPU 하락 | 판정 대상. 이벤트가 생길 가장 유력한 길 | 첫 실행에서 실제로 이벤트가 되는지 본다 |

## 12. 이번에 바꾼 공용 부분 (지휘 세션 검토)

1. `vm_service_executor.py`: 새 동작 `rollout-add`(같은 역할의 VM 모두에 차례로, 닫는 줄 앞에 설정 블록 하나를 sed 로 넣음, 제자리 sed, 서버 사이 120초, 되돌림 사이 45초, ROLLOUT_DISPATCH 재사용)와 계약 F55-P. 노드 본문은 기존 `NODE_BODY` 를 건드리지 않고 파일 끝에 `ADD_BODY` 로 덧붙여 rollout-add 일 때만 그 함수들을 다시 정의한다. 파이썬 쪽은 기존 `check_parameters`, `build_invocation` 을 그대로 두고 rollout-add 를 먼저 받는 감싸개를 파일 끝(`if __name__` 앞)에 더했다. 기존 줄(1 ~ 438)의 위치는 그대로라 F80-H, F84-R, F87-R, F39-P 정답지 앵커가 그대로다. 블록 글자는 `ADD_BLOCK`(글자, 숫자, `< > / . _ : = * -`, 빈칸)으로, 닫는 줄은 `ADD_ANCHOR`(`</이름>`)로 묶는다.
2. `registry/profiles.json` vm.service: allowed_scenarios 에 F55-P, scenario_parameters F55-P.
3. 시험: `test_f55p_contract_adds_the_request_limit_filter_to_both_was_and_takes_it_back`(두 WAS 의 운영자 줄과 차례, sed 로 블록이 닫는 줄 앞에 들어가고 닫는 줄은 하나, 백업 권한, 두 번째 run 거절, 둘째 서버 운영자 세션 실패 때 첫 서버까지 root 되돌림, cleanup 의 운영자 되돌림과 운영자 세션 실패 때 root, cleanup 네 경우: (1) run 중 재부팅으로 가드 파일이 지워져도 파일과 백업이 남아 recovery 가 기다리고 cleanup 이 되돌림 (2) 운영자가 이미 되돌린 뒤 가드가 울려도 아무것도 하지 않음 (3) 앞 실행이 남긴 낡은 백업이 있으면 preflight 와 run 이 거절하고 cleanup 이 거두어 다음 preflight 통과 (4) cleanup 이 오지 않으면 서버마다 가드가 되돌림, 서버에서 닫는 줄이 둘이거나 블록이 이미 있으면 check 거절, 계약 밖 값, 따옴표, `&`, 닫는 줄 아닌 match, 관리 주소, 허용 밖 파일, 한 대뿐인 역할, release 거절, 다른 동작의 인자 그대로). 변이 둘에서 실패함을 확인했다(운영자 sed 가 블록 없이 닫는 줄만 다시 쓰게 바꾼 변이, rollout-add 의 가드 되돌리기를 빈 명령으로 바꾼 변이, 2026-12-09). F80-H 시험의 허가 목록 핀에 F55-P 를 덧붙였다. `test_answer_keys.py` 의 주입 자리 계산이 vm.service rollout-add 의 대상 VM(was02)도 알도록 rollout 과 같은 줄에 동작 이름을 더했다(rollout 의 계산은 그대로).
4. 개수 핀(카탈로그 161, ready 136, fixed 155, 후보 수)과 live 고정 목록, 끝 순서 시험.
5. 러너 저장소 변경 없음.

## 13. 사람이 정할 것, VM 접속 기록, 검사 기록

사람이 정할 것:

1. **"WAS 설정 배포 줄 = 정답" 지름길**(§8-3): F84-R 과 이 후보가 같은 꼴이다. WAS 에 무해한 설정 미끼를 둘지.
2. **상태코드 503 고름**(§2 차이 1): 503 은 원본(429)과도 필터 기본값(429)과도 다르고, 고른 까닭은 관측 도구 사정(119 접근 로그 감시가 5xx 만 실음)이다. 원본의 429 를 그대로 쓰면 피해 흔적이 남지 않는다. 4xx 감시를 더하는 쪽(§11)을 택하면 429 로 되돌릴지 다시 본다(평가 review-09c 권고 1).
3. **설계 읽기 흔적**: 12-09 13:04 ~ 13:05 UTC 의 was01 읽기(sudo grep 'RateLimit' 등)가 auth.log 감시와 syslog 에 남았다. 녹화는 그 시각에서 하루 넘게 떨어진 때에 한다(큐 note, 평가 권고 3).

VM 접속 기록(지휘 세션 메모 7, 녹화 창 밖 확인 뒤 `when-outside-recording.sh` 로 감쌈, 운영자 계정 sysop, 66 을 거쳐 관리 주소 192.168.127.31(was01). DB 조회는 하지 않았다):

- 2026-12-09 13:04:32 UTC(22:04 KST), 녹화 창 판정 '밖 (큐 phase completed, 진행 중 실행 없음)'. 명령 전문:
  `ssh -o BatchMode=yes -o UserKnownHostsFile=$HOME/.ssh/known_hosts_civil-petition -J root@192.168.200.66 sysop@192.168.127.31 'hostname; dpkg-query -W tomcat10 libtomcat10-java; stat -c "%U:%G %a %s" /etc/tomcat10/web.xml; readlink -f /var/lib/tomcat10/conf; echo exact=$(grep -cx "</web-app>" /etc/tomcat10/web.xml) ...; tail -n 2 /etc/tomcat10/web.xml; python3 -c "import zipfile;...catalina.jar...RateLimit..."; systemctl show tomcat10 -p StandardOutput -p ExecStart --no-pager; ls /etc/rsyslog.d/; ls -l /var/log/tomcat10/ | head -20'`
  결과: was01, tomcat10 과 libtomcat10-java 10.1.55-1ubuntu2~24.04.1, web.xml root:tomcat 640 173862 바이트, conf → /etc/tomcat10, web.xml 은 sysop 이 sudo 없이 못 읽음(grep, tail 거부), catalina.jar 에 RateLimitFilter.class 와 FastRateLimiter, ExactRateLimiter 들, tomcat10 StandardOutput=journal, /etc/rsyslog.d 에 tomcat10.conf, /var/log/tomcat10 에 catalina.out(syslog:adm, 12-08 04:49 마지막)과 날짜별 catalina, localhost, localhost_access_log 파일.
- 2026-12-09 13:05:21 UTC(22:05 KST), 같은 판정. 명령 전문:
  `ssh -o BatchMode=yes -o UserKnownHostsFile=$HOME/.ssh/known_hosts_civil-petition -J root@192.168.200.66 sysop@192.168.127.31 'sudo -n grep -c -x "</web-app>" /etc/tomcat10/web.xml; sudo -n grep -c -e "</web-app>" -e RateLimit -e RemoteIp /etc/tomcat10/web.xml; sudo -n grep -n -e "<filter>" -e "<filter-mapping>" -e "</web-app>" -e "metadata-complete" -e "<web-app" /etc/tomcat10/web.xml | head; sudo -n tail -n 3 /etc/tomcat10/web.xml | cat -A | cut -c1-80'`
  결과: 1, 1(`</web-app>` 만, RateLimit, RemoteIp 0), `<web-app` 18번째 줄, `<filter>` 506, 516, 531, 574번째 줄과 `<filter-mapping>` 603, 612, 620, 628번째 줄(꾸러미 기본 필터 예시, 주석 안 여부는 보지 않음), `</web-app>` 4783번째 줄, 끝 세 줄은 `    </welcome-file-list>`, 빈 줄, `</web-app>`. 이 두 접속이 was01 auth.log 감시와 syslog 에 남긴 sudo 줄(grep, tail 넷)은 12-09 22:04 ~ 22:05 KST 평시 데이터에 있다(§7 단계 4).
- 강도 가정의 근거 실측은 모두 위 §4-3(104 docker 재현, 13:06 UTC), §7 조회(119, 12:58 ~ 13:31 UTC), §9-4 모의(scratchpad)에 명령, 시각, 장소와 함께 있다.

검사 기록(2026-12-09 KST 밤, 전용 워크트리, origin/main 4e63556 위, 커밋 안 함): `python3 -m unittest discover -s scripts/scenarios/tests -q` 1087 OK(736초), `bash scripts/scenarios/test-scenarios.sh` rc 0, `generate-manifests.py --check` 161 PASS, `compile-plan.py --scenario f55-p-petition-was-rate-limit-filter-rollout` rc 0, 러너 `uv run pytest tests -q`(옆 폴더 testbed-services 교차 검사 포함) 838 passed, 건너뜀 없음. 실행기 입력(preflight, run, cleanup, recovery)에 F55, f55 가 없음을 확인했다. 평가(review-09c PASS, 권고 5) 반영과 origin/main a8b4273 위 rebase, 정식 F80-H 재녹화 큐 항목(맨 앞 waiting) 추가 뒤 다시: unittest 1087 OK, test-scenarios.sh rc 0, manifests 161 PASS, compile-plan rc 0, 러너 pytest 838 passed(러너 origin/main 7725c30).
