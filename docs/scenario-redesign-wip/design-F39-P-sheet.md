---
title: F39-P 설계 시트, 민원 포털 웹 서버에서 운영자가 Apache 프록시 대상을 서버 없는 주소로 바꿈
status: Draft
owner: project
last_reviewed: 2026-12-09
tags:
  - scenario
  - design
  - operator-change
  - civil-petition
summary: 민원 포털(civil-petition) 웹 서버 web01 에서 운영자 sysop 이 Apache 사이트 설정의 /petition/ 프록시 대상 줄(ProxyPass)을 WAS 두 대 균형기에서 WAS 망의 서버 없는 주소 하나(192.168.125.10:8080)로 바꾸고 apache2 를 재시작해, 되돌릴 때까지 포털 요청이 모두 web01 의 503 으로 실패하고 WAS, DB, 라우터는 멀쩡한 채 요청을 받지 못하는 시나리오(GitHub 2026-03-05 재구성)의 설계 근거.
---

# F39-P 설계 시트

- id `F39-P`, slug `f39-p-petition-web-proxy-target-wrong-host`, 도메인 `civil-petition`(SMS + NMS 테스트베드)
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드, 녹화 대기 큐에 추가
- 주입 수단: 기존 실행기 `vm.service` 의 기존 동작 `config`(한 파일의 한 줄을 다른 한 줄로, 유닛 재시작)에 web01 계약. 실행기 코드와 기존 동작은 바꾸지 않았다(계약과 설명 주석만 더함). 동반 부하 없음(상주 부하가 피해를 낸다)
- 반복 3(이번 실행 목표: VM 테스트베드 두 도메인 20개, 이번 반복 도메인 `civil-petition`)

## 1. 요약과 비유

민원 포털은 웹(web01), WAS 두 대(was01, was02), DB(db01)를 라우터(rt-core01)가 잇는 전통 3계층이고 SMS 와 NMS, syslog 로만 관제된다. web01 의 Apache 는 정적 첫 화면을 직접 내고 `/petition/` 은 사이트 설정 `/etc/apache2/sites-available/petition.conf` 의 한 줄 `ProxyPass "/petition/" "balancer://wascluster/petition/" timeout=30` 으로 균형기(구성원 was01 192.168.125.11:8080, was02 192.168.125.12:8080, `connectiontimeout=3 retry=30`)에 넘긴다.

운영자 sysop 이 이 한 줄의 대상을 균형기 대신 대상 하나 `http://192.168.125.10:8080/petition/`(`connectiontimeout=3 retry=30 timeout=30`, 균형기 구성원과 같은 값)로 바꾼다. 192.168.125.10 은 WAS 망에서 어떤 서버도 쓰지 않는 주소다. 왜 그 주소를 적었는지(예정된 가상 주소, 다른 사이트 설정의 잔재, 오타)는 데이터 밖이다. 운영자는 파일을 백업하고(`sudo cp -p`), 옛 줄과 새 줄을 값으로 가진 `sudo awk` 로 고친 사본을 만들어 덮어쓰고(`sudo cp`), `sudo systemctl restart apache2` 로 적용한다. 다시 뜬 Apache 는 포털 요청을 모두 그 주소로 보낸다. 라우터는 WAS 망으로 넘기지만 답할 서버가 없어 연결이 3초 안에 실패하고, Apache 는 요청마다 그 주소로 연결을 시도해 실패를 기다린 뒤 503 을 준다(설계는 대상을 30초씩 꺼 두고 바로 503 을 준다고 봤으나 첫 녹화에서 대상 끄기는 없었다, §9-4). WAS, DB, 라우터는 손대지 않았고 멀쩡하다. 요청을 받지 못할 뿐이다. 약 10분 뒤 운영자가 백업을 되돌려 재시작하면 균형기가 돌아온다.

비유: 건물 안내 데스크가 손님을 1층 창구 두 곳으로 나눠 보내다가, 안내판을 "3층 새 창구로" 로 바꿔 붙였는데 3층에는 아직 창구가 없다. 창구 직원들은 멀쩡하지만 손님이 오지 않고, 안내 데스크는 "지금 창구가 닫혔다" 며 손님을 돌려보낸다. 안내판을 바꿔 붙인 기록과 "3층 창구에 연락이 안 된다" 는 기록이 데스크에 남는다.

## 2. 원본 사례

- **GitHub, 2026-03-05**, 공식 월간 가용성 보고, [https://github.blog/news-insights/company-news/github-availability-report-march-2026/](https://github.blog/news-insights/company-news/github-availability-report-march-2026/). 자료 문서 `ref-real-world-incidents.md` M1 에 이미 있다(F39-R 설계 때 더함). 이번에 자료 문서에 더한 것은 없다. 자료 문서가 옮긴 출처 사실:
  - 16:24 ~ 19:30 UTC GitHub Actions 저하. 워크플로 실행의 95% 가 5분 안에 시작하지 못했고 10% 는 인프라 오류로 실패.
  - 복원력을 높이려고 운영에 롤아웃한 Redis 인프라 갱신이 **Redis 로드밸런서에 잘못된 설정 변경**을 넣었고, 그 설정이 **내부 트래픽을 잘못된 호스트로 보냄**. 잘못된 호스트가 무엇인지, 어떻게 탐지했는지는 적혀 있지 않음.
  - 로드밸런서 설정을 바로잡아 17:24 UTC 부터 정상 실행, 나머지 시간은 밀린 작업 큐 처리.
- **F39-R 의 P 변형이다.** F39-R(은행)은 같은 원본으로 account-service 롤아웃의 하류 주소 env 가 다른 내부 호스트를 가리켜 이체 호출이 연결 시간 초과, 재시도, 차단기를 거쳐 502 가 되는 시나리오다. 같은 점은 원본과 기전(트래픽을 보내는 쪽 설정이 대상을 잘못된 호스트로 바꿈)이다. 다른 점(카탈로그 §1 의 진입 경로, 영향 범위, 노이즈): (가) 바뀐 곳이 원본처럼 **트래픽을 나누는 앞단(로드밸런서 자리)** 인 Apache 균형기 설정이라 포털 전체가 실패한다(F39-R 은 서비스 하나의 하류 호출 한 경로). (나) 실패 꼴이 Apache 의 대상 끔(30초 오류 상태)과 즉시 503 이고 재시도와 차단기가 없다. (다) 관측이 SMS, syslog, NMS 뿐이고 변경은 운영자 sudo 줄로만 보인다(KCM, APM 없음). (라) 노이즈가 VM 미끼(웹 설정 재적용, WAR 재배포)다. F39 의 R, H 칸이 차 있어 P 로 적었다(F72-P 가 F72-R 과 같은 원본의 라우터 재구성을 P 로 적은 선례).
- 앞 반복(F87-R 설계 시트 §3-2 후보 2)이 "websvr01 균형기 구성원 주소나 포트를 잘못 배포" 를 버린 이유는 `config` 가 한 줄만 바꿔 **구성원 하나**만 틀어지면 균형기가 연결 실패 구성원을 빼서 피해가 흡수된다는 것이었다. 이 재구성은 구성원 줄이 아니라 **프록시 대상 줄 자체**(ProxyPass)를 바꿔 균형기를 통째로 우회하므로 흡수가 없다(§9-1). 같은 앞 반복이 든 "막힌 원본" 은 rejected 34행(commerce gateway 하류 URL env 롤아웃, 카탈로그 §1: F39-R 과 같은 실패 꼴과 같은 주입 k8s.env)이다. 이 후보는 주입(VM 운영자의 Apache 설정 편집)과 실패 꼴(앞단의 대상 끔, 포털 전체)이 다르다.

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | 운영에 롤아웃한 Redis 인프라 갱신(로드밸런서 설정 변경) | 운영자가 웹 서버 Apache 사이트 설정의 프록시 대상 줄을 바꾸고 재시작 |
| 원인이 된 결함 | 로드밸런서의 잘못된 설정이 트래픽 대상을 잘못된 호스트로 바꿈 | 프록시 대상이 WAS 두 대의 균형기에서 서버 없는 주소 192.168.125.10:8080 으로 바뀜 |
| 전파 경로 | 내부 트래픽이 잘못된 호스트로 가서 Actions 작업이 시작하지 못하거나 인프라 오류 | 포털 요청이 모두 그 주소로 가서 연결 실패, Apache 가 요청마다 연결 실패를 기다린 뒤 503 |
| 사용자 증상 | 워크플로 95% 가 5분 안에 시작 못 함, 10% 실패 | 정적 첫 화면을 뺀 포털 요청 거의 모두 503 |
| 탐지된 경로 | 적혀 있지 않음 | 재구성에서는 web01 Apache 오류 로그(잘못된 대상 주소), 접근 로그 503, 운영자 sudo 줄 |
| 완화와 복구 | 로드밸런서 설정을 바로잡음 | 운영자가 백업을 되돌리고 apache2 재시작 |

원본과 다른 점(재구성이 고른 것):

1. 원본의 로드밸런서는 Redis 앞이고 재구성은 웹 요청 앞이다. 둘 다 "트래픽을 나누는 앞단의 설정이 대상을 잘못된 호스트로 바꿈" 이라는 고리가 같다.
2. 원본의 잘못된 호스트는 공개되지 않았다. 재구성은 응답할 서버가 없는 주소로 골랐다. 연결 실패가 3초 안에 끝나 부하기 시간 제한과 러너 필수 중단 조건에 닿지 않고(§9-2), 엉뚱한 서버가 다른 응답을 내서 생길 추측(4xx, 다른 앱)이 없다.
3. 원본은 자동 롤아웃이고 재구성은 운영자 손 변경이다. 이 테스트베드의 변경 경로가 운영자 경로뿐이고(설계 §6-2), 원인 흔적(sudo 줄)이 같은 층위로 남는다.

## 3. 숫자 근거 (2026-12-08, `scenario-stats.py`, 정식 + 후보)

- 서비스: civil-petition(민원, T 와 S 합) 11 → 12, commerce 40, core-banking 39, food-delivery 39. 지휘 세션 요청이 민원 두 도메인 20개이고 이번 반복은 `civil-petition`.
- 묶음: G(설정 오배포) 15(12%) → 16. 20% 상한(약 26) 아래. 가장 큰 묶음은 J 21(16%), D 18(14%).
- 정답 위치: §2-1 에 새로 더한 **민원 웹 서버** 0 → 1. 민원 정식 + 후보 11 가운데 정답 위치가 노드, 디스크 여섯(F72-P, F80-P, F72-H, F82-R, F83-R, F85-R), DB 인스턴스 둘(F80-H, F87-R), DB 테이블(민원) F81-R, 민원 포털 앱 F84-R, 내부 배치 작업 F86-R 이고 웹 서버는 0 이었다. 결제 경로 합계 14(10%)와 무관.
- 부품: 민원 테스트베드의 웹 서버(Apache)는 정답으로 쓰인 적이 없다(0).
- 단순 규칙 적중률(§3-1): 통과.
- 장부와 catalog 대조: 어긋난 id 없음(장부 맞출 것 없음).

이 후보를 고른 이유: 민원 몫이 가장 적고(12 대 39~40), 그 안에서 웹 서버가 0 인 부품이고, 정답 위치도 0 이며, 현실에서 가장 흔한 계기(설정 배포, Google 31%)다. 겉 증상(포털 전면 503, 500)은 F72-P, F80-H, F84-R, F72-H 와 같고 정답이 다르다(관계 H 성격): 관제 AI 가 "오류가 어디서 났고(web01 인가 WAS 인가), 오류가 가리키는 주소가 무엇이며, 그 앞에 누가 무엇을 바꿨나" 를 읽어야 맞힌다.

### 3-1. 단순 규칙 적중률

`python3 scenario-stats.py <WT> --candidate F39-P`(정답지와 장부 행을 쓴 뒤):

- 판정 **통과**. 세트 구성 변경 원인 10/22(45.5%) → 11/23(47.8%), 하한 30% 위.
- 규칙 1, 2, 6: 적중률 13.6% → 13.0%, 정밀 100% → 100%(미끼와 함께 75.0%). 규칙 5: 36.4% → 34.8%. 규칙 3, 4: 0.
- 상한(정밀 75%)을 넘는 규칙 1, 2, 6 은 이 후보가 들어오기 전부터 넘어 있고 이 후보가 적중률을 더 올리지 않는다. 조건이나 권고 없음.

### 3-2. 후보 목록과 버린 이유 (3단계 넓게 뽑기)

출발은 부품 지도와 기전(M1~M23)이다. T 부품은 웹(Apache 프록시, 균형기), WAS(Tomcat, JVM, 풀), DB(PostgreSQL 설정, 표, 프로세스), 라우터(ACL, 큐, CPU, 연결 추적), 서버 자원, 링크다. 민원 후보의 정답 위치는 노드, 디스크와 DB 쪽에 몰려 있고 웹 서버는 0 이다.

| # | 후보(기전 × 부품) | 원본 | 결과 |
|---|---|---|---|
| 1 | web01 Apache 프록시 대상 줄을 서버 없는 주소로 바꾸고 재시작 (G, 민원 웹 서버 0) | GitHub 2026-03-05 공식 | **선택**. F39-R 의 P 변형, 차이는 §2 |
| 2 | db01 점검 중 VACUUM FULL 이 민원 처리 이력 표를 ACCESS EXCLUSIVE 로 잠금 (D, DB 테이블) | Coveralls 2025-04-06 공식 | 순위 뒤로: D 18(14%)로 두 번째로 큰 묶음이고 같은 표 묶음을 잠그는 F86-R(후보)과 가깝다. 재작성 시간이 표 크기와 캐시에 따라 1~수 분이라 강도 고정이 어렵다(F87-R 시트 §3-2 후보 11 과 같은 벽) |
| 3 | db01 업무 NIC 무작위 손실 (K, 노드, 디스크) | Magic Pages 2026-10-20(Hetzner 사설망이 연결을 버림, DB 서버가 먼저 끊김) | 버림 원칙 4: 같은 수단(`vmlink.qdisc` 손실 20%)의 T4 실측(흔적 표 r18-vqloss)에서 계기 흔적이 약함(ICMP 상태와 RTT 평시 안, 카운터와 로그 감시 흔적 없음) |
| 4 | 라우터에 값비싼 필터 규칙 묶음을 넣어 CPU 포화 (G+A, 노드, 디스크) | Cloudflare 2019-07-02 WAF 정규식 CPU 100% | 순위 뒤로: 정답 위치 노드, 디스크가 민원에서 이미 여섯이고, 라우터 VM 의 패킷당 비용을 재려면 녹화 창 밖 66 쪽 실측과 새 모드가 필요하다 |
| 5 | db01 `ALTER SYSTEM default_transaction_read_only` 와 reload (G, DB 인스턴스) | Vapi 2025-01-21 공식 | 버림 카탈로그 §1: F38-R(food MySQL read_only)과 원본, 실패 꼴(쓰기만 거절)이 같고 은행판이 같은 사유로 버려짐(rejected 177행) |
| 6 | db01 max_connections 하향과 재시작 (G, DB 인스턴스) | Google 2020-12-14(쿼터가 실사용 아래로 줄어 정상 요청 차단) | 버림 원칙 9: 재시작 뒤 풀은 WAS 당 약 2 만 다시 여는데 한도를 그 아래로 내려야 피해가 나고 어느 WAS 가 굶을지 무작위(rejected 의 food 판과 같은 벽), F87-R(설정 + 재시작 + FATAL 거부)과 근접 |
| 7 | 라우터 연결 추적 표 가득 (K, 노드, 디스크) | 없음 | 버림 원칙 1: rejected 2026-10-09(공식 사후 보고 없음)와 같은 기전 |
| 8 | 라우터 상향에 출발 주소별 요청 한도(nft meter) (G, 노드, 디스크) | PostHog 2025-10-24(리미터가 모든 트래픽을 LB 주소 하나로 봄) | 버림 원칙 3, 9: 버린 SYN 은 web01 에 닿지 않아 사용자 피해의 흔적(5xx 줄)이 119 에 없고 라우터 기록 줄만 남음 |
| 9 | WAS 두 대 JVM 힙(-Xmx) 축소 배포 (G, 민원 포털 앱) | 없음 | 버림 원칙 1: 공식 사후 보고 없음(F87-R 시트 후보 4 와 같음) |
| 10 | web01 Apache MaxRequestWorkers 하향 (E, 민원 웹 서버) | Nebius S3(스레드 풀 최소값) | 버림 원칙 9: 동시 요청이 1 미만이라 피해 계산이 서지 않음(rejected 30행 gateway 판과 같은 벽) |

## 4. 인과 사슬 (코드와 인프라 위치)

1. 계약: `scripts/scenarios/profiles/vm_service_executor.py:323-329`(CONTRACTS F39-P, action config, 파일 `/etc/apache2/sites-available/petition.conf`, 옛 줄 → 새 줄, 유닛 `apache2`).
2. 운영자 줄: `vm_service_executor.py:158-166`(op_apply_script config: `sudo cp -p`, `sudo awk -v m=... -v r=... > ~/petition.conf.new`, `sudo cp`, `sudo systemctl restart`), 되돌리기 `:174-183`(op_remove_script config).
3. 바뀌는 줄: `civil-petition/deploy/templates/web/petition-site.conf:11-17`(Proxy balancer://wascluster, 16행 ProxyPass), 배치 `civil-petition/deploy/steps/web.sh:2-6`(a2enmod proxy proxy_http proxy_balancer, a2ensite petition).
4. 균형기 구성원: `civil-petition/deploy/render.py:459-466`(BalancerMember, connectiontimeout=3 retry=30, was01, was02 업무 주소 8080).
5. 길: `civil-petition/deploy/render.py:377-381`(_acl_rules: 웹망 → WAS 망 TCP 8080 을 망 단위로 accept): 라우터는 서버 없는 주소로 가는 SYN 도 WAS 망으로 넘기고, 답할 서버가 없다.
6. 흔적 통로: `civil-petition/deploy/monitoring/log-monitors.json:37-42`(apache-error `:error]` → ERROR), `:32-35`(apache-access 5xx), `:22-26`(auth.log sudo COMMAND → WARN), syslog 전달(rsyslog → 119).
7. 미끼: `scripts/scenarios/profiles/operator_session.py:130-136`(WEB_CONF, PROXY_LINE, PROXY_TIMEOUTS, config_reapply): 웹 서버 미끼는 같은 ProxyPass 줄의 timeout 만 25~60 으로 바꾸는 무해한 변경이다.

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): web01 서버 대상 `c5f7161d-74ea-431d-90a7-09a9d534098f`, target_kind config(그 서버 Apache 의 프록시 대상 설정). 고쳐야 재발이 막히는 곳이다.
- 계기(`trigger_target_id`): 비움(근본과 같은 곳, 운영자 변경이 곧 계기).
- 정답 인정(accept): web01 이름과 대상 번호, Apache 오류 로그 감시(`66b554a1-...`, 잘못된 대상 주소 줄이 나오는 곳), auth.log 감시(`84be1294-...`, 운영자 변경 줄), syslog 감시(`0155d826-...`, web01 의 하위 감시 대상). apache2 재시작 줄('Stopping', 'Started', 'Reloading apache2.service', AH00558)은 syslog 감시 패턴(error, failed, warn 낱말, kernel panic 등, log-monitors.json:14-20)에 맞지 않아 그 감시에는 실리지 않고 `syslog_local`(전달된 syslog, hostname web01)에 남는다.
- 부분(partial): was01, was02(요청이 오지 않게 된 곳), rt-core01(요청이 사라진 길목).
- 원칙 6: 사용자 요청은 정당했고, Apache 는 설정이 시키는 대로 그 주소로 보냈을 뿐이며, 라우터는 규칙대로 넘겼다. 잘못된 것은 운영자가 바꾼 프록시 대상이다(원본 GitHub 의 "로드밸런서의 잘못된 설정" 과 같은 층위).
- 원칙 5: 관제 데이터만으로 낼 수 있다. Apache 오류 줄이 잘못된 대상 주소를 직접 말하고, auth.log 의 awk 줄이 옛 줄과 새 줄을 그대로 보인다. 왜 그 주소를 적었는지는 beyond_data.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 기대 |
|---|---|---|
| 감지 | web01 Apache 오류 로그 ERROR 급증(평시 0), 접근 로그 5xx 급증, WAS CPU 하락, web01 → WAS 연결 사라짐 | 이벤트, 군집, 인시던트는 기대로만 적는다(합격 조건 아님) |
| 피해 판정 | 러너: 상주 부하 접수번호 조회 비정상 비율(설계 1.0, 문턱 0.5) | 평시 창 최대 약 0.055(F80-H 모의) |
| RCA | web01 auth.log 운영자 줄(awk 값의 새 대상), 같은 분 apache2 재시작과 주 pid 바뀜, Apache 오류의 192.168.125.10:8080, 아래 계층 무사 | §7 |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

평시 값은 2026-12-08 KST 119 조회(읽기 전용, 날짜 분할과 시각 범위를 건 질의).

| 단계 | 읽는 곳(표, 칸, 대상) | 평시 | 장애 때(설계 예상, 첫 실행에서 확인) |
|---|---|---|---|
| 1. 사용자 피해 | `lucida_logs_local`, `event_source=log_monitor`, web01 접근 로그 감시 `d510390b-...`(ERROR = 5xx 줄) | 7일 5xx 는 12-08 12:35 ~ 13:49 KST WAS 재시작 작업 때 47줄과 F80-H 실행(12-08 20:47 ~ 20:58 KST) 14,661줄뿐 | /petition/ 요청의 503 이 cleanup 까지 이어짐(새 평시 초당 약 15~90, 옛 평시 5~30) |
| 2. 어디서 실패하나 | 같은 표, web01 Apache 오류 로그 감시 `66b554a1-...`, was01, was02 Tomcat 접근 로그 감시(`69ebf84f-...`, `63de5bcc-...`), 앱 로그 감시(`5aad9fbb-...`, `e466fa3e-...`) | web01 오류 로그 7일 62줄 모두 위 WAS 재시작 작업 때(AH01102, AH00898, AH00957, 대상은 192.168.125.11, .12 뿐) | web01 오류 로그에만 :error] 줄이 쌓이고 WAS 로그에는 새 오류가 없다: 실패가 web01 에서 난다 |
| 3. 무엇이 실패하나 | web01 오류 줄 본문 | 없음 | 요청마다 192.168.125.10:8080 연결 시도 실패와 그 backend 연결 실패 같은 꼴(첫 녹화: '(70007 시간 초과나 113 경로 없음) AH00957: http: attempt to connect to 192.168.125.10:8080 ... failed' 와 'AH01114: HTTP: failed to make connection to backend: 192.168.125.10' 한 쌍, 설계 예상 AH00959 대상 끄기와 AH00940 'disabled connection' 은 0줄). 양이 많아 로그 감시가 늦게 보내 장애 뒤나 녹화 끝 뒤에 들어올 수 있다. 192.168.125.10 은 관제 대상 서버 어디에도 없는 주소(was01 .11, was02 .12) |
| 4. 누가 무엇을 바꿨나 | web01 auth.log 감시 `84be1294-...`(WARN, 'COMMAND='), `syslog_local` hostname web01 | sudo COMMAND 줄은 날마다 'systemctl status apache2 --no-pager' 와 'tail -n 20 /var/log/apache2/error.log' 몇 쌍(3일 조회, 설정 파일 cp, awk, restart 줄 없음) | 운영자 sysop 의 ssh 로그인, cp -p petition.conf .bak, 옛 줄(balancer://wascluster)과 새 줄(http://192.168.125.10:8080/petition/)을 값으로 가진 awk, cp, systemctl restart apache2 |
| 5. 재시작 확인 | `syslog_local`(web01, app systemd), `process_snapshot`(web01 `c5f7161d-...`, name apache2, user root) | 날마다 09:00 KST 무렵 logrotate 의 'Reloading apache2.service', 'Reloaded' 뿐. apache2 주 프로세스 7일 pid 1개 | 운영자 restart 줄 시각에 apache2 멈춤과 시작 줄, 주 프로세스 새 pid |
| 6. 아래 계층 무사 | `host_connections`(web01, remote_port 8080), `process_snapshot`(was01 `bda0dfa8-...`, was02 `ebdf15e2-...`, name java), VM `sms.cpu.utilization`(두 WAS), `sms.server.icmp_status` | web01 → 192.168.125.11:8080, 192.168.125.12:8080 ESTABLISHED 1시간 표본 120 모두. java pid 1개씩, CPU 사용률 1시간 평균 약 1.7%(12-08), 새 평시(12-09 14:40~16:15 KST, 77bb1be 뒤 5분 평균) 약 4.2%(3.4~4.7), ICMP 24시간 최솟값 1(네 서버) | web01 → 두 WAS 8080 연결이 표본에서 사라짐. java pid 그대로, CPU 가 녹화 앞 구간보다 낮아짐. ICMP 1 |
| 7. 다른 원인 배제 | db01 PostgreSQL 로그 감시 `17a5d386-...`, rt-core01 syslog(nft, tc 줄), NMS 포트 상태, trap | 평시 꼴 | 그대로(DB, 라우터, 링크 아님) |

조회 예(평시 web01 → WAS 연결):
```
SELECT remote_addr, remote_port, direction, process, state, count() c, uniqExact(timestamp) snaps
FROM lucida.host_connections WHERE timestamp > now() - INTERVAL 1 HOUR
  AND target_id='c5f7161d-74ea-431d-90a7-09a9d534098f' AND remote_port=8080 GROUP BY 1,2,3,4,5
→ 192.168.125.11 8080 out apache2 ESTABLISHED 120 120 / 192.168.125.12 8080 out apache2 ESTABLISHED 120 120
```
조회 예(web01 sudo 줄 3일): `SELECT ... FROM lucida.syslog_local WHERE received_at > now() - INTERVAL 3 DAY AND hostname='web01' AND app_name='sudo' AND message LIKE '%COMMAND%'` → 'systemctl status apache2 --no-pager', 'tail -n 20 /var/log/apache2/error.log' 만(12-06, 12-07, 12-08 몇 쌍). 같은 3일 syslog 의 apache2 줄은 날마다 한 번의 'Reloading apache2.service', 'Reloaded apache2.service', AH00558(ServerName 경고).

핵심 증거가 표본 데이터가 아니다: 로그 감시와 syslog 는 패턴에 맞는 줄 전수, 연결과 프로세스는 30초, 60초 전체 표본이다. 트레이스, APM, DPM 은 이 도메인에 없다.

## 8. 감별

### 8-1. 같은 증상의 다른 원인과 가르기

| 비교 | 공통 | 가르는 관측 |
|---|---|---|
| F39-R(은행, 같은 원본, 같은 기전) | 트래픽을 보내는 쪽 설정이 대상을 잘못된 호스트로 바꿈 | F39-R 은 서비스 하나의 하류 호출(이체)만, 연결 시간 초과 뒤 재시도와 차단기, 502, KCM 롤아웃과 서비스 로그로 보인다. F39-P 는 앞단 균형기 자리라 포털 전체, Apache 가 요청마다 잘못된 주소로 연결에 실패한 뒤의 503, 운영자 sudo 줄과 Apache 오류 로그로 보인다 |
| F72-P(같은 포털, 라우터 ACL 이 WAS → DB 를 막음) | 포털 전면 503, 500 과 운영자 sudo 줄 | F72-P 는 WAS 앱 로그에 DB 연결 거부가 쌓이고 운영자 줄이 라우터에 있다. F39-P 는 WAS 가 요청을 받지 않아 조용하고 운영자 줄이 web01 에 있다 |
| F80-H(같은 포털, 운영자가 db01 PostgreSQL 멈춤) | 포털 전면 5xx, 운영자 systemctl 줄 | F80-H 는 PostgreSQL FATAL, postgres 사라짐, WAS 의 연결 거부. F39-P 는 DB 쪽 흔적이 없다 |
| F84-R(SMS 전용 포털, 운영자가 WAS 두 대에 낡은 DB 설정 배포) | 운영자 설정 파일 변경과 재시작, 포털 전면 503, 500 | F84-R 은 운영자 줄과 오류가 WAS 에 있다. F39-P 는 web01 이고 WAS 는 무사하다 |
| F72-H(같은 포털, 라우터 DB 쪽 링크 끊김) | 포털 전면 503, 500 | F72-H 는 누구의 변경도 없고 trap, 포트 DOWN, db01 이 관제에서 사라진다 |
| 웹 서버 설정 재적용 미끼(다른 녹화) | web01 운영자의 cp, awk, cp, restart apache2 줄 | 미끼는 같은 ProxyPass 줄의 timeout 만 바꿔 오류가 없다. F39-P 는 awk 값의 대상이 바뀌고 바로 그 주소의 오류가 난다 |

### 8-2. 정답지 감별(must_support, must_rule_out, contrast_with)

정답지 `scenario-metadata.json` F39-P 에 적었다. must_rule_out 다섯: WAS 장애나 배포 아님, DB 장애 아님, 라우터나 망 경로 아님, 부하 몰림이나 Apache 처리 한도 아님, 날마다의 무해한 설정 다시 읽기 아님.

**근거 칸 정정(2026-12-09, 사용자 결정, 스킬 `references/files-and-checks.md` 의 "정답지 근거 항목 쓰기")**: 정답지의 근거 칸(must_support, must_rule_out, distinguishing_evidence, user_impact, 원인의 관측 도달 경로)에서 숫자, 상태코드 글자, 정확한 순서와 시각을 녹화마다 확인할 수 있는 방향과 문턱으로 바꿨다. 상태코드는 5xx 로, '직전', '같은 초', '같은 분', '같은 때' 는 빼거나 '장애 시작 무렵', '장애 동안' 으로, 주입이 덜어 내거나 더하는 자원의 '평시와 같다' 는 '포화되지 않는다, 바닥나지 않는다, 오르지 않는다(내려갈 수 있다)' 로, 부하기 원천(초당 실패 건수, 실패 비율)은 119 에 없어 근거에서 뺐다. db01, dbsvr01, WAS CPU 절대값은 평시 부하를 올리는 작업이 진행 중이라 근거에 쓰지 않는다. 뺀 설계 수치는 이 시트의 다른 절과 정답지 story_ko.design_notes 마지막 항목에 기록으로 남는다. 이 시나리오에서 뺀 것: AH00957, AH00959, AH00940 코드 단정(지금은 '연결 시도 실패, 대상 끄기, disabled connection 같은 꼴'), 대상 끔 30초, 연결 3초, 실패 요청 초당 약 28건, 503, ICMP 상태 1, trap 없음(라우터 평시 잡음과 겹침). 두 WAS catalina.out 감시는 11-30 뒤 119 에 0줄이라(12-09 재조회) '오류 없음' 근거에서 뺐다. 2차 정정(1차 평가 반영): 원인 본문의 '30초씩', '503' 도 'retry 시간', '5xx' 로 맞췄다. 3차 정정(2차 평가 반영): ICMP 는 '내려간 채로 있지 않다(평시처럼 한 표본씩 0 이 날 수 있다)' 로 적었다.

### 8-3. 미끼와 "운영자 변경 줄 = 정답" 지름길

러너 미끼(U7)는 웹 서버 설정 재적용(같은 ProxyPass 줄의 timeout 만 바꿈)과 WAS WAR 재배포다. 정답지에 이름이 나온 대상(web01, was01, was02, rt-core01)은 같은 도메인 VM 미끼에서 빠진다(러너 decoys.py, decoy-deployments.json relation_weights.on_path 0). 그래서 이 녹화에는 web01 미끼가 없고, 다른 녹화에는 web01 의 같은 꼴 운영자 줄(cp, awk, cp, restart apache2)이 무해하게 들어간다. 데이터 세트 전체에서 "web01 의 Apache 설정 변경 줄 = 범인" 은 지름길이 되지 못하고, awk 값(바뀐 것이 timeout 인가 대상 주소인가)과 그 뒤의 오류 주소를 읽어야 한다.

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유: 앞단이 길을 잃는다

- 평시 부하(2026-12-09 부터, 77bb1be): baseline 저점 5 ~ 피크 30 rps 에 로그인 없는 조회 흐름 browse 저점 10 ~ 피크 60 rps 가 더해져 합계 저점 15 ~ 피크 90 rps(옛 평시 약 26~28 rps). 정적 첫 화면을 뺀 모든 요청이 `/petition/` 이다(browse 도 /petition/api 만 부른다).
- 바뀐 ProxyPass 는 균형기를 거치지 않고 대상 하나로 보낸다. 균형기의 "연결 실패 구성원만 빼고 다른 구성원으로 넘김" 이 없다(구성원 하나만 틀어졌다면 흡수됐을 피해, F87-R 시트 후보 2 의 벽이 여기서는 없다).
- 192.168.125.10 은 WAS 망(192.168.125.0/24)에서 아무도 쓰지 않는다(인벤토리 `t.json` 의 주소에 없음, 실행기 시험이 확인). 라우터 ACL 이 웹망 → WAS 망 TCP 8080 을 망 단위로 허용해 SYN 은 넘어가지만 이웃 찾기(ARP)에 답이 없다. 연결은 경로 없음(라우터의 ICMP, 비율 제한이 걸리면 일부만)이나 `connectiontimeout=3` 으로 3초 안에 실패한다.
- (설계 가정) Apache(mod_proxy)는 실패한 단일 대상을 `retry=30` 동안 오류 상태로 둔다. 그 사이 요청은 연결을 시도하지 않고 바로 503(AH00940)이다. 30초가 지나면 다음 요청들이 다시 시도해 3초 안에 실패하고 다시 30초 꺼진다.
- (첫 녹화 case-f39-p-v4-53d3dd7b 관측, 2026-12-11) 위 가정과 달리 대상 끄기 줄(AH00959, AH00940)이 0줄이었다. 요청마다 연결을 시도해 약 3초 뒤 AH00957 과 AH01114 를 남기고 503 이었다(왜 꺼 두지 않았는지는 미확인). 그래도 기다림은 3초 상한 안이라 entry_status 0 은 없었고, 요청마다 작업자를 3초씩 붙잡아 처리량이 평시 약 89 rps 에서 약 50 rps 로 묶였다(작업자 150 ÷ 3초, 추정). 정답지의 설명 칸과 근거 칸을 이 관측대로 고쳤다(장부 §6).
- "별도 작업이 CPU 를 쓴다" 꼴이 아니라 "길이 막힌다" 꼴이라 테스트베드가 한가해도 피해가 난다. 요청이 WAS 에 닿지 않아 WAS 풀, DB 와 무관하다.

### 9-2. 러너 필수 중단 조건(entry_status 0)에 걸리지 않는 이유

- entry_status 는 부하기의 마지막 민원 신청 상태다. 0(응답 없음, 10초 시간 초과)이 되려면 요청이 10초 넘게 붙잡혀야 한다. 새 줄의 `connectiontimeout=3` 이라 가장 오래 기다리는 요청도 3초 안에 503 이다(모의 `sim_wait.py`: 최대 기다림 3.0초, 3초 기다리는 요청 몫 약 10%, 나머지는 즉시).
- 옛 평시: 시도 창의 동시 요청은 피크 30 rps × 3초 = 90 으로 Apache event MPM 의 기본 작업자 상한 150 아래였다.
- 새 평시(2026-12-09): 합계가 약 50 rps 를 넘는 시각(KST 약 10~22시)에는 다시 시도하는 3초 동안 들어온 요청이 모두 3초를 쥐어 작업자 150 이 잠깐 찬다(피크 90 × 3 = 270). 그래도 기다림은 늘지 않는다: 찬 동안 줄에 선 요청은 앞선 시도가 3초에 실패해 대상이 다시 꺼진 뒤에 작업자를 얻으므로 바로 503 이다. 모의(`/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/fix02/sim-F39-P/sim.py`, 결과 `sim.out`: k6 두 흐름, 가상 사용자 시나리오마다 150, 작업자 150 FIFO, 시각마다 600초 30회): 최대 기다림 3.0초(저점 4시, 10시, 13시, 16시 모두), 3초 넘게 기다린 요청 0, 신청 0(10초 시간 초과) 0건. 줄에 선 요청 수 최대 10시 10, 13시 88, 16시 114. 작업자가 차면 Apache 가 재시작 뒤 한 번 MaxRequestWorkers 도달 줄(AH00484, `[mpm_event:error]`)을 오류 로그에 남길 수 있다(웹 오류 로그 감시 `:error]` 패턴에 걸린다). 대상 주소가 없는 줄이라 정답지의 Apache 한도 배제 문장은 '연결 실패와 대상 끔 줄이 같은 대상 주소를 담는다, 작업자 한도 줄이 섞일 수 있다' 로 썼다.
- apache2 재시작(1초 남짓) 동안의 요청은 연결 거부로 바로 끝난다. 그 1초의 신청이 0 을 남겨도 다음 신청(초당 약 0.4~2.4)이 503 으로 덮어 2틱(30초) 내내 0 일 수 없다. 운영자 미끼의 같은 restart 와 같은 꼴이다.

### 9-3. 판정과 강도

- 강도: 계약 하나(ProxyPass 옛 줄 → 192.168.125.10:8080 줄), 10분 유지(min_hold 10m, settle 60s, timeout 15m, max_injection_duration 20m). 강도 찾기 사다리 없음.
- 성공: `lookup_nonok_rate`(loadgen.read_step_status_rate, 접수번호 조회 단계, 쿠키 없는 공개 경로) ≥ 0.5, 3틱. 설계 예상 1.0(모든 조회가 503).
- 배제: achieved_rps < 2.0(2틱), 중단: entry_status = 0(2틱), 회복: target_health 200, entry_status 200, lookup_nonok_rate < 0.1(2틱). F80-H 와 같은 관측과 문턱.
- 모의(scratchpad `f39p/sim_wait.py`, 결과 `sim_wait.out`, 보수적으로 연결 시도가 늘 3초를 다 채운다고 둠): 옛 평시 저점 5 rps 에서도 30초 창의 조회가 최소 20건이고 모두 실패해 비율 1.0, 최대 기다림 3.0초. 새 평시는 접수번호 조회가 초당 0.30 x baseline + 0.45 x browse 라 저점(KST 4시)에도 초당 약 6, 30초 창 약 180건이고 피크 약 36/초다(옛 평시의 약 4배). 비율은 그대로 1.0 이다. 평시 창 최댓값 약 0.055(F80-H 모의, 없는 번호 1%)라 문턱 0.5 와 겹치지 않는다. 모의는 평시의 1분짜리 몰림을 넣지 않았다(장애 중 비율이 1.0 이라 영향이 없다).
- 신청 단계는 성공 조건에 쓰지 않는다(장애 중 재로그인이 실패하면 신청 수가 흔들린다, F72-P, F80-H 와 같은 이유).
- 녹화 시각: KST 02~05시(야간 보관 배치, 백업)를 피한다. 피해가 비율이라 그 밖의 시간대는 어디든 선다.

### 9-4. 첫 실행 확인 항목 (첫 녹화 case-f39-p-v4-53d3dd7b 에서 확인, 2026-12-11)

첫 녹화 결과(검증 보고서 `~/dev/testbed-ops/verifications/2026-12-11-1707-F39-P-run-53d3dd7b.md` 3절): 1 AH00957 과 AH01114 는 왔고 AH00959 는 0줄. 2 대상이 꺼진 때가 없었고 요청마다 연결 실패 줄 한 쌍(분당 약 6,000줄)이라 오류 로그 감시가 받아 내지 못했다(장애 동안 0줄, cleanup 뒤 분당 약 1,000줄씩, 녹화본에는 장애 앞 약 4분치만, 같은 에이전트의 auth.log 감시도 약 14분 늦음). 3 entry_status 0 없음(다만 요청마다 3초 뒤 503). 4 web01 에서 두 WAS 8080 연결 사라짐, 192.168.125.10 연결은 잡히지 않음. 5 awk 줄에 새 값, 탭 #011. 6 AH00484 1줄, AH10159 1줄, web01 CPU 포화 아님.

1. web01 Apache 오류 로그 감시에 192.168.125.10:8080 을 담은 :error] 줄이 오는가. 같은 꼴 연결 실패의 실측(12-08 04:38 UTC was01 192.168.125.11 연결 거부)에 찍힌 코드는 AH00957(연결 시도 실패), AH00959(대상 끄기), AH01114('HTTP: failed to make connection to backend: ...')였다. 대상이 꺼진 30초 동안 요청마다 남는 줄의 코드와 양은 첫 실행에서 본다. 연결 실패의 이유 문구가 경로 없음인가 시간 초과인가(정답지에 한 문구를 단정하지 않았다).
2. 그 줄 양(초당 수십 줄, 10분에 수만 줄)을 로그 감시가 받아 내는가(라우터 링크 끊김 시험 r21-vlrt 에서 200초에 6,728줄을 받았다).
3. 연결 실패가 3초 안에 끝나 entry_status 0 이 없는가.
4. 연결 표본에서 web01 → was01, was02 8080 연결이 사라지는가, web01 쪽에 192.168.125.10 연결이 잡히는가(맺어지지 않으므로 잡히지 않는 것이 기대).
5. auth.log 와 syslog 의 awk 줄에 새 ProxyPass 값이 보이는가(줄 앞 탭이 #011 로 바뀌어 보일 수 있다).
6. (새 평시) 바쁜 시간에 다시 시도하는 3초 동안 웹 서버 작업자가 차는지: web01 오류 로그 감시의 AH00484(MaxRequestWorkers 도달) 줄, 그때의 요청 기다림이 3초 안인지, web01 CPU.
   주입이 전체 재시작이라 새 부모가 뜨므로 확인 항목 6 은 부모 하나당 한 번만 찍히는 AH00484 표시 문제를 겪지 않는다(2026-12-31 확인: 12-11 녹화의 AH00484 는 16:08:00 KST 에 뜬 새 부모 358547 이 4초 뒤 찍은 첫 줄. 한 부모 안에서도 AH00484 는 처음 한 번만 찍히므로 그 줄로는 적어도 한 번 찼다만 알 수 있다).

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(GitHub 2026-03-05, 공식 월간 가용성 보고)와 요소별 대응표, 기전 동일(트래픽을 나누는 앞단의 설정 변경이 대상을 잘못된 호스트로 바꿔 그 트래픽이 실패) (§2)
- [x] 장부 갱신(§2-1 정답 위치 '민원 웹 서버' 한 줄, §4-1 행, §6 기록), 묶음 G 15→16(12%), 정답 위치 민원 웹 서버 0→1, 결제 경로 14(10%) 무관, 서비스 민원 11→12, 고른 이유, 20% 상한 아래, 단순 규칙 판정 통과 (§3)
- [x] 근본 원인 위치: `/etc/apache2/sites-available/petition.conf` 의 ProxyPass(templates/web/petition-site.conf:16, render.py:459-466), 계약 vm_service_executor.py:323-329 (§4)
- [x] 근본 원인의 흔적이 119 에서 조회됨: web01 auth.log 감시와 syslog 의 운영자 sudo 줄 평시 꼴, Apache 오류 로그 감시 평시 꼴, apache2 주 pid 평시 1개, web01 → WAS 연결 평시 표본 (§7)
- [x] 핵심 증거가 표본 데이터(트레이스, APM)에만 있지 않다: 이 도메인은 트레이스, APM 이 없고 증거는 로그 감시와 syslog 전수, 전체 표본 (§7)
- [x] 계기 흔적: auth.log 감시와 syslog 의 운영자 cp, awk(옛 줄, 새 줄), cp, restart 줄과 같은 분 apache2 재시작 줄, 주 pid 바뀜. 인공 지연 없음(연결 실패는 서버 없는 주소의 실제 결과) (§7)
- [x] 정답이 관제 데이터로 낼 수 있는 결론(오류 줄이 잘못된 대상 주소를, 변경 줄이 바뀐 값을 직접 말함), 코드 설계 결함 추론 불필요 (§5)
- [x] 정답지 세 칸이 원칙 6대로(근본 web01 Apache 프록시 대상 설정, 계기 비움, 부분 was01, was02, rt-core01) (§5)
- [x] 감지, 피해 판정, RCA 증거 각각 (§6)
- [x] 주입 도구가 데이터에 시나리오 id 를 남기지 않음: 운영자 줄의 값은 ProxyPass 줄 그대로이고, 실행기 배관 줄은 첫 rsyslog 규칙이 거른다(흔적 표 §3, vm.service 설정 변경 줄). 고친 사본 이름 `petition.conf.new` 와 대상 주소는 중립
- [x] 피해 계산(§9-1)과 필수 중단 조건 회피(§9-2), 모의(§9-3)

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

- 이 판의 change-detect 는 같은 이름 프로세스 재시작을 변경으로 잡지 않는다(원칙 3 S 표, T 도 같은 판). apache2 재시작은 change-detect 이벤트로 서지 않고 syslog 줄과 프로세스 표본 pid 로만 선다.
- 설정 파일 내용 변경은 수집하지 않는다. 바뀐 프록시 대상은 운영자 awk 줄의 값과 Apache 오류 줄의 주소로만 보인다(운영자가 편집기로 고쳤다면 줄 내용이 남지 않았을 것이다. 재구성은 awk 로 고치는 운영자를 가정, 미끼와 같은 경로).
- 연결 표본은 맺어진 연결만 담아 web01 의 192.168.125.10 연결 시도(SYN_SENT)는 남지 않는다. 시도 흔적은 Apache 오류 줄뿐이다.

## 12. 이번에 바꾼 공용 부분

- `vm_service_executor.py`: 계약 `CONTRACTS["F39-P"]` 과 설명 주석만 더함(기존 동작, 파라미터, 줄 위치 그대로).
- 실행기 계약 시험 `test_ready_profile_executors.py` `CivilPetitionVmExecutorTests.test_f39p_contract_points_the_web_proxy_at_a_host_with_no_server_and_puts_it_back`: 계약 그대로 run(운영자 sudo 줄 넷), 중복 run 거절, cleanup(운영자 되돌리기 셋, 고친 사본 지움), 운영자 세션 실패 때 root 되돌리기, recovery, 가드 되돌리기, 다른 주소와 다른 동작 거절, render.py 가 T 인벤토리로 그 줄을 정확히 한 번 쓰는지와 미끼의 PROXY_LINE 과 같은지, 192.168.125.10 이 인벤토리의 어떤 VM 주소도 아닌지.
- 장부 §2-1 에 정답 위치 '민원 웹 서버' 한 줄.
- 러너 코드 변경 없음(기존 관측 쿼리 재사용).

## 13. 검사 기록

`files-and-checks.md` 의 검사 5개(전용 워크트리, 2026-12-08):

- `python3 -m unittest discover -s scripts/scenarios/tests -q`: 1062 통과(첫 실행에서 `test_registry_contracts` 의 live 끝 5개 핀 하나가 실패해 새 id 를 덧붙인 뒤)
- `bash scripts/scenarios/test-scenarios.sh`: 통과
- `python3 scripts/scenarios/generate-manifests.py --check`: 155 통과
- `python3 scripts/scenarios/compile-plan.py --scenario f39-p-petition-web-proxy-target-wrong-host`: 통과
- 러너 `uv run pytest tests -q`(옆 폴더 testbed-services 교차 검사 포함): 838 통과, 건너뜀 0
