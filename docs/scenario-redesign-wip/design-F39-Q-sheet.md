---
title: F39-Q 설계 시트, SMS 전용 민원 포털 웹 서버에서 운영자가 Apache 프록시 대상을 서버 없는 업무망 주소로 바꿈
status: Draft
owner: project
last_reviewed: 2026-12-23
tags:
  - scenario
  - design
  - operator-change
  - civil-petition-sms
summary: SMS 전용 민원 포털(civil-petition-sms) 웹 서버 websvr01 에서 운영자 sysop 이 Apache 사이트 설정의 /petition/ 프록시 대상 줄(ProxyPass)을 WAS 두 대 균형기에서 업무망의 서버 없는 주소 하나(192.168.131.10:8080)로 바꾸고 apache2 를 재시작해, 되돌릴 때까지 포털 요청이 모두 websvr01 의 503 으로 실패하고 두 WAS 와 DB 는 멀쩡한 채 요청을 받지 못하는 시나리오(GitHub 2026-03-05 재구성, F39-P 의 S 판)의 설계 근거.
---

# F39-Q 설계 시트

- id `F39-Q`, slug `f39-q-petition-sms-web-proxy-target-wrong-host`, 도메인 `civil-petition-sms`(SMS 테스트베드)
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드, 녹화 대기 큐에 추가
- 주입 수단: 기존 실행기 `vm.service` 의 기존 동작 `config`(한 파일의 한 줄을 다른 한 줄로, 유닛 재시작)에 websvr01 계약. 실행기 코드와 기존 동작은 바꾸지 않았다(계약과 설명 주석만 파일 끝에 더함). 동반 부하 없음
- 반복: 2026-12-08 실행의 추가 반복 "S 대체 1". 사용자 요청(12-23, tb-master 경유): F81-R 을 이번 묶음에서 빼고 같은 S 테스트베드에 대체 시나리오 하나. 테스트베드, VM, 설치 템플릿, 119 설정은 바꾸지 않는다

## 0. 이번 반복의 조건과 F81-R 에서 배운 것

| 조건 | 이 시나리오에서 |
|---|---|
| 테스트베드, VM, 템플릿, 119 설정 그대로 | 바꾸는 것은 시나리오 등록 파일뿐이다(실행기 계약 한 개, 등록부, 시험 핀). 사이트 설정은 주입 동안만 운영자 경로로 바뀌고 cleanup 이 되돌린다(F39-P, F94-R 과 같은 길) |
| (a) 장애 세기의 근거를 실제 S VM 에서 먼저 실측 | 2026-12-23 10:29 ~ 10:30 KST, 녹화 창 밖(`when-outside-recording.sh` 종료 0), 실행기와 같은 길(tb-ops 러너 컨테이너, opsjob, sudo -n bash -s)로 websvr01 에서 읽기만 했다. 실측한 것: 실제 ProxyPass 줄(탭 포함, 템플릿과 같음), MPM 값(MaxRequestWorkers 150), 192.168.131.10 이 비어 있음(ARP 표에 없음, proxy_arp 0, 시도 뒤 FAILED), 그 주소로 연결이 실패하는 시간(아래 §9-1), 시간별 실제 요청 수(접근 로그 12-22 하루). 104 docker 나 비례 추정에 기대는 값이 없다. 결과 원문 `/home/sjbang/tmp/claude-1008/s/308439890501/scratchpad/s-replace-01/measure-websvr01.out`, 스크립트 `measure-websvr01.sh` |
| (b) 시작 창과 preflight 가 하루 중 겹치는지 계산 | §9-4. 이 시나리오만의 preflight 는 시각, 부하와 무관하다(apache2 활성, 줄 하나, 운영자 홈). 시작 창 07:30 ~ 10:05 과 부하기 재실행 게이트를 겹치면 하루 약 88분의 주입 가능 시각이 남는다 |
| 막힌 후보(dbsvr01 CPU 를 색인 없는 훑기로 포화) | 다시 내지 않았다. 이 시나리오의 피해는 CPU 가 아니라 "길이 막힌다" 꼴이라 부하 크기와 무관하게 모든 /petition/ 요청이 실패한다 |
| 참고: S 정답이 dbsvr01 에 몰림(13 중 11) | 정답을 웹 서버 websvr01 로 두었다(S 의 둘째 웹 서버 정답, F94-R 다음) |

## 1. 요약과 비유

SMS 전용 민원 포털은 웹(websvr01), WAS 두 대(wassvr01, wassvr02), DB(dbsvr01)가 한 업무망 192.168.131.0/24 에 있고 SMS 에이전트로만 관제된다(syslog 전달, 라우터, NMS 없음). websvr01 의 Apache 는 `/etc/apache2/sites-available/petition.conf` 의 한 줄 `ProxyPass "/petition/" "balancer://wascluster/petition/" timeout=30` 으로 /petition/ 을 균형기(구성원 192.168.131.21:8080, 192.168.131.22:8080, `connectiontimeout=3 retry=30`)에 넘긴다. 부하기 요청은 모두 /petition/ 이다(접근 로그 12-22 하루 실측, /petition/ 밖 경로 0).

운영자 sysop 이 이 한 줄의 대상을 균형기 대신 대상 하나 `http://192.168.131.10:8080/petition/`(`connectiontimeout=3 retry=30 timeout=30`)로 바꾼다. 192.168.131.10 은 업무망에서 아무도 쓰지 않는 주소다(왜 그 주소인지는 데이터 밖: 예정된 셋째 WAS, 가상 주소, 다른 사이트 설정의 잔재, 오타). 운영자는 파일을 백업하고(`sudo cp -p`), 옛 줄과 새 줄을 값으로 가진 `sudo awk` 로 고친 사본을 만들어 덮어쓰고(`sudo cp`), `sudo systemctl restart apache2` 로 적용한다. 다시 뜬 Apache 는 포털 요청을 모두 그 주소로 보낸다. 그 주소가 websvr01 자신의 망이라 websvr01 이 하드웨어 주소를 묻지만(ARP) 답이 없고, 연결 시도는 길어야 3초 뒤 실패해 요청마다 503 이다. 두 WAS 와 DB 는 손대지 않았고 멀쩡하다. 요청을 받지 못할 뿐이다. 약 10분 뒤 운영자가 백업을 되돌려 재시작하면 균형기가 돌아온다.

비유: 민원실 안내 데스크가 손님을 1번, 2번 창구로 나눠 보내다가 안내판을 "3번 창구로" 로 바꿔 붙였는데 3번 창구는 아직 없다. 창구 직원들은 멀쩡하지만 손님이 오지 않고, 안내 데스크 직원은 3번 창구를 부르다 대답이 없으면 손님을 돌려보낸다. 안내판을 바꾼 기록(sudo 줄)과 "3번 창구가 대답이 없다" 는 기록(오류 로그)이 데스크에 남는다.

## 2. 원본 사례

- **GitHub, 2026-03-05**, 공식 월간 가용성 보고, [https://github.blog/news-insights/company-news/github-availability-report-march-2026/](https://github.blog/news-insights/company-news/github-availability-report-march-2026/). 자료 문서 `ref-real-world-incidents.md` M1 에 이미 있다(F39-R 설계 때 더함). 이번에 자료 문서에 더한 것은 없다. 자료 문서가 옮긴 출처 사실:
  - 16:24 ~ 19:30 UTC GitHub Actions 저하. 워크플로 실행의 95% 가 5분 안에 시작하지 못했고 10% 는 인프라 오류로 실패.
  - 복원력을 높이려고 운영에 롤아웃한 Redis 인프라 갱신이 **Redis 로드밸런서에 잘못된 설정 변경**을 넣었고, 그 설정이 **내부 트래픽을 잘못된 호스트로 보냄**. 잘못된 호스트가 무엇인지, 어떻게 탐지했는지는 적혀 있지 않음.
  - 로드밸런서 설정을 바로잡아 17:24 UTC 부터 정상 실행, 나머지 시간은 밀린 작업 큐 처리.
- **F39-P(T, 정식, 녹화 case-f39-p-v4-53d3dd7b)의 S 판이다.** 같은 원본, 같은 실행기 동작(vm.service config), 같은 꼴의 줄과 인자다. 다른 것은 자리(websvr01)와 서버 없는 주소(T 는 WAS 망 192.168.125.10, S 는 업무망 192.168.131.10)뿐이다. 그래도 S 문서 §2-4 의 쌍으로는 세지 않는다: 조건 6(원인이 서버 위 설정 파일)과 7(S 정답지가 원칙 5 를 만족, §5)은 서지만, F39-P 녹화(case-f39-p-v4-53d3dd7b)는 16:07 KST 에 주입했고 F39-Q 시작 창은 07:30 ~ 10:05 라 조건 3(같은 KST 시간대)이 서지 않는다. 창을 아침으로 둔 까닭은 §9-4 끝(작업자 한도와 오류 로그 꼬리)이다. 장부에는 따로 1건으로 센다(1차 평가 권고 반영). F39 의 R, H, P 칸이 차 있어 S 판 접미사로 Q 를 썼다(F80-Q 가 F80-H 의 S 판인 선례).
- 쌍이 아니고 따로 세는 S 녹화가 값어치가 있는 까닭: 같은 장애를 더 적은 데이터로 푼다(S 문서 §8). S 에는 syslog 전달이 없어 T 에서 근거였던 운영자 ssh 로그인 줄과 systemd 의 apache2 멈춤, 시작 줄이 119 에 가지 않는다. 변경 흔적은 auth.log 감시의 sudo 줄과 프로세스 표본의 pid 뿐이다. 그리고 S 에는 같은 웹 서버, 같은 줄에서 원인이 다른 F94-R 이 정식으로 있어, 관제 AI 는 "websvr01 의 ProxyPass 변경" 까지는 같고 awk 값과 오류 줄 꼴이 다른 두 장애를 가려야 한다.

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | 운영에 롤아웃한 Redis 인프라 갱신(로드밸런서 설정 변경) | 운영자가 웹 서버 Apache 사이트 설정의 프록시 대상 줄을 바꾸고 재시작 |
| 원인이 된 결함 | 로드밸런서의 잘못된 설정이 트래픽 대상을 잘못된 호스트로 바꿈 | 프록시 대상이 WAS 두 대의 균형기에서 서버 없는 주소 192.168.131.10:8080 으로 바뀜 |
| 전파 경로 | 내부 트래픽이 잘못된 호스트로 가서 Actions 작업이 시작하지 못하거나 인프라 오류 | 포털 요청이 모두 그 주소로 가서 이웃 찾기 실패로 연결 실패, Apache 가 요청마다 실패를 기다린 뒤 503 |
| 사용자 증상 | 워크플로 95% 가 5분 안에 시작 못 함, 10% 실패 | 포털 요청 거의 모두 503(부하 요청은 모두 /petition/) |
| 탐지된 경로 | 적혀 있지 않음 | 재구성에서는 websvr01 Apache 오류 로그(잘못된 대상 주소), 접근 로그 5xx, 운영자 sudo 줄(auth.log 감시) |
| 완화와 복구 | 로드밸런서 설정을 바로잡음 | 운영자가 백업을 되돌리고 apache2 재시작 |

원본과 다른 점(재구성이 고른 것): F39-P 시트 §2 의 세 가지(Redis 앞이 아니라 웹 요청 앞, 잘못된 호스트를 응답할 서버가 없는 주소로 고름, 자동 롤아웃이 아니라 운영자 손 변경)와 같다. S 에서 더한 차이는 없다.

## 3. 숫자 근거 (2026-12-23, `scenario-stats.py`, 정식 + 후보)

- 서비스: civil-petition(민원, T 와 S 합) 29 → 30, commerce 40, core-banking 39, food-delivery 39(합 147 → 148). 이번 반복은 지시로 S 에 하나다.
- 묶음: G(설정 오배포) 22(14%) → 23(16%). 20% 상한(약 29) 아래. 가장 큰 묶음은 G, J 21(14%), D 19, P 19.
- 정답 위치: **민원 웹 서버** 3(F39-P, F94-R, F94-P) → 4(3%). 결제 경로 합계 14(9%)와 무관.
- S 안의 정답 쏠림: S 정식 + 후보 13 가운데 dbsvr01 이 11(F80-P, F81-R, F87-R, F88-R, F90-R, F92-R, F96-R, F98-R, F96-H, F86-P, F80-Q), websvr01 1(F94-R), WAS 1(F84-R). F81-R 을 빼고 이 후보가 들어오면 dbsvr01 10, websvr01 2, WAS 1 이다.
- 단순 규칙 적중률(§3-1): **통과**.
- 장부와 catalog 대조: 어긋난 id 없음(장부 맞출 것 없음).

이 후보를 고른 이유: 사용자 참고대로 dbsvr01 밖의 S 노드를 범인으로 하는 자연스러운 실제 장애를 먼저 찾았고, 후보 목록(§3-2)에서 S 의 비 DB 노드 가운데 피해가 실제로 나고(웹 서버는 포털의 한 점, WAS 는 두 대라 한 대 고장은 균형기가 흡수) 공신력 있는 원본이 있으며 테스트베드를 바꾸지 않는 것이 이것이었다. 피해의 세기가 CPU 나 부하에 기대지 않아 F81-R 의 실패(설계 강도 추정이 실측과 다름)가 되풀이될 자리가 없다.

### 3-1. 단순 규칙 적중률

`python3 scenario-stats.py <WT> --candidate F39-Q`(정답지와 장부 행을 쓴 뒤):

- 판정 **통과**. 세트 구성 변경 원인 26/43(60.5%) → 27/44(61.4%), 하한 30% 위.
- 규칙 1, 2, 6: 적중률 7.0% → 6.8%, 정밀 21.4% → 21.4%(미끼와 함께 20.0%). 규칙 5: 48.8% → 47.7%. 규칙 3, 4: 0.
- 상한(정밀 75%)을 넘는 규칙 없음. 조건이나 권고 없음.

### 3-2. 후보 목록과 버린 이유 (3단계 넓게 뽑기)

출발은 S 부품(websvr01 Apache, wassvr01, wassvr02 의 Tomcat 과 JVM, 풀, dbsvr01 PostgreSQL, 서버 자원, 업무망)과 기전(M1 ~ M23)이다. 이번 실행에서 막힌 후보(dbsvr01 CPU 를 색인 없는 훑기로 포화, F81-R)와 같은 원본, 같은 주입은 처음부터 뺐다.

| # | 후보(기전 × 부품) | 원본 | 결과 |
|---|---|---|---|
| 1 | websvr01 Apache 프록시 대상 줄을 서버 없는 업무망 주소로 바꾸고 재시작 (G, 민원 웹 서버 3) | GitHub 2026-03-05 공식 | **선택**. F39-P 의 S 판(§2) |
| 2 | 두 WAS JVM 힙(-Xmx) 축소 배포 (G, 민원 포털 앱) | 없음 | 버림 원칙 1: 공식 사후 보고 없음(웹 검색 2회, 이번 반복. 포럼 글과 길잡이 문서뿐). F39-P 시트 후보 9, F87-R 시트 후보 4 와 같은 벽 |
| 3 | websvr01 Apache 작업자 한도 하향 (E, 민원 웹 서버) | 없음 | 버림 원칙 1, 9: 공식 사후 보고 없음(웹 검색 1회), 평시 동시 요청(요청률 x 응답 시간)이 작업자 한도보다 훨씬 작아 피해 계산이 서지 않음(F39-P 시트 후보 10 과 같은 벽) |
| 4 | 두 WAS 앱 로그 수준을 DEBUG 로 배포 (G+A, 민원 포털 앱) | 없음(Asana 2023-12-20 은 rejected 326행에서 로컬 실측으로 피해 없음) | 버림 원칙 1, 9: 공식 사후 보고 없음(웹 검색 1회), WAS CPU 평시 약 2.5% 라 로그 늘림으로 포화가 서지 않음 |
| 5 | wassvr01 업무 NIC 손실이나 속도 제한 (K, 노드, 디스크) | GCE 2015-03-07(F82-R 이 씀) | 보류(사람 검토 필요): `vmlink.qdisc` 의 허가 링크(HV_LINKS)에 S 서버 탭이 없고 66 호스트 도우미를 고쳐야 한다(안전 코드, vm-testbeds.md). 서버 안 tc 는 라우터 실행기만 있다 |
| 6 | wassvr02 일회성 작업이 메모리를 다 씀 (A, 노드, 디스크) | Wikimedia 2017-07-28(F80-P 가 씀) | 버림 원칙 9: 커널 OOM 이 java 를 죽여도 tomcat10 이 다시 뜨고 균형기가 다른 WAS 로 넘겨(세션 복제) 피해가 거의 흡수됨(vm-testbeds.md 균형기 항목) |
| 7 | websvr01 디스크 가득 (A, 노드, 디스크) | GitLab.com 2026-11-04 | 버림 원칙 9: Apache 는 로그 쓰기가 실패해도 요청을 계속 처리하고 앱은 웹 서버 디스크를 쓰지 않아 사용자 피해가 없음 |
| 8 | websvr01 송신 방화벽을 좁히며 한 WAS 를 빠뜨림 (G, 민원 웹 서버) | Harness 2024-09-01(F87-R 이 씀) | 버림 원칙 9: 한 WAS 연결 실패는 균형기가 빼고 다른 WAS 로 넘겨 흡수된다(F39-P 시트 §2 의 F87-R 후보 2 와 같은 벽). 두 WAS 를 다 막으면 이 후보 1 과 같은 증상이고 `vmhost.firewall` 은 운영자 경로 모드가 없어 계기 흔적이 없다(원칙 4) |
| 9 | 두 WAS Tomcat 요청 한도 필터의 S 판 (G, 민원 포털 앱) | PostHog 2025-10-24 | 보류: T 판 F55-P 가 사용자 결정 대기(429 변경, 큐 hold 12-10)라 그 결정 전에 S 판을 만들지 않는다 |
| 10 | wassvr02 이관 작업이 DB 연결 자리를 다 씀 (E+A, 내부 배치 작업) | GitHub 2026-10-06(F86-P 가 씀) | 버림 같은 주입 중복: F86-P 와 같은 작업, 같은 강도에 작업이 도는 서버만 다르다 |
| 11 | dbsvr01 /pgdata 가득의 S 판 (A, 노드, 디스크) | F85-R 원본 | 순위 뒤로: 정답이 다시 dbsvr01(사용자 참고). 피해가 이진(쓰기 실패)이라 강도 위험은 작다. 1 이 막히면 다음 후보 |
| 12 | dbsvr01 자격 증명 회전의 S 판 (O, DB 계정) | F89-R 원본 | 순위 뒤로: 11 과 같은 이유 |

## 4. 인과 사슬 (코드와 인프라 위치)

1. 계약: `scripts/scenarios/profiles/vm_service_executor.py:741-747`(CONTRACTS F39-Q, action config, 파일 `/etc/apache2/sites-available/petition.conf`, 옛 줄 → 새 줄, 유닛 `apache2`, 관리 주소 192.168.133.11).
2. 운영자 줄: `vm_service_executor.py:158-166`(op_apply_script config: `sudo cp -p`, `sudo awk -v m=... -v r=... > ~/petition.conf.new`, `sudo cp`, `sudo systemctl restart`), 되돌리기 `:174-183`(op_remove_script config).
3. 바뀌는 줄: `civil-petition/deploy/templates/web/petition-site.conf:11-17`(Proxy balancer://wascluster, 16행 ProxyPass). websvr01 의 실제 파일 17행이 같은 줄이다(2026-12-23 실측, `^I^IBalancerMember "http://192.168.131.21:8080" route=wassvr01 connectiontimeout=3 retry=30` 등).
4. 균형기 구성원: `civil-petition/deploy/render.py:458-466`(BalancerMember, connectiontimeout=3 retry=30, wassvr01, wassvr02 업무 주소 8080).
5. 주소: `civil-petition/deploy/inventory/s.json`(networks.biz 192.168.131.0/24, 66 호스트 .1, 서버 .11 .21 .22 .31). .10 은 아무도 쓰지 않는다(실행기 시험이 인벤토리로 확인, websvr01 실측으로 확인).
6. 흔적 통로: `civil-petition/deploy/monitoring/log-monitors.json:37-42`(apache-error `:error]` → ERROR), `:32-35`(apache-access 5xx), `:22-26`(auth.log sudo COMMAND → WARN). S 는 syslog 를 보내지 않는다(인벤토리 features.syslog_forward false).
7. 실행기 배관 줄 걸름: `civil-petition/deploy/templates/common/rsyslog-00-opsjobs.conf`(실행기 계정 opsjob 의 sudo, sshd 줄을 /var/log/opsjobs.log 로 돌림, 감시 안 함). 운영자 sysop 줄은 걸리지 않는다(원인 흔적).
8. 미끼: `scripts/scenarios/profiles/operator_session.py:130-136`(WEB_CONF, PROXY_LINE, PROXY_TIMEOUTS, config_reapply): 웹 서버 미끼는 같은 ProxyPass 줄의 timeout 만 25 ~ 60 으로 바꾸는 무해한 변경이다. 12-22 S 에서 실제로 나왔다(§7 단계 4).

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): websvr01 서버 대상 `dc676773-1fe4-4aae-899f-966f6677d37a`, target_kind config(그 서버 Apache 의 프록시 대상 설정). 고쳐야 재발이 막히는 곳이다.
- 계기(`trigger_target_id`): 비움(근본과 같은 곳, 운영자 변경이 곧 계기).
- 정답 인정(accept): websvr01 이름과 대상 번호, Apache 오류 로그 감시(`b5d1b809-...`, 잘못된 대상 주소 줄이 나오는 곳), 접근 로그 감시(`d4394f56-...`, 5xx), auth.log 감시(`fe9ee207-...`, 운영자 변경 줄). F94-R 과 같은 칸 구성이다.
- 부분(partial): wassvr01(`ad2f807f-...`), wassvr02(`ae050ba5-...`): 요청이 오지 않게 된 곳.
- 원칙 6: 사용자 요청은 정당했고, Apache 는 설정이 시키는 대로 그 주소로 보냈을 뿐이다. 잘못된 것은 운영자가 바꾼 프록시 대상이다(원본의 "로드밸런서의 잘못된 설정" 과 같은 층위).
- 원칙 5: SMS 데이터만으로 낼 수 있다. Apache 오류 줄이 잘못된 대상 주소를 직접 말하고, auth.log 의 awk 줄이 옛 줄과 새 줄을 그대로 보인다. 왜 그 주소를 적었는지는 beyond_data.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 기대 |
|---|---|---|
| 감지 | websvr01 Apache 접근 로그 5xx 급증(평시 0 근처), 오류 로그 ERROR 급증(평시 하루 0 ~ 4), 두 WAS 와 dbsvr01 CPU 하락, websvr01 → WAS 연결 사라짐 | 이벤트, 군집, 인시던트는 기대로만 적는다(합격 조건 아님). S 의 로그 감시 줄은 이벤트 원천이 아니었다(F94-R 녹화, 세 감시 이벤트 14일 0) |
| 피해 판정 | 러너: 상주 부하 접수번호 조회 비정상 비율(설계 약 1.0, 문턱 0.5) | 평시 창 최대 약 0.03 |
| RCA | websvr01 auth.log 운영자 줄(awk 새 값), apache2 주 pid 바뀜, Apache 오류의 192.168.131.10:8080, 아래 계층 무사 | §7 |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

평시 값은 2026-12-23 10:3x ~ 10:4x KST 119 조회(읽기 전용, 날짜 분할과 시각 범위를 건 질의). 결과 원문은 scratchpad `s-replace-01/q119-base1.out`, `q119-base2.out`, `q119-base3.out`.

| 단계 | 읽는 곳(표, 칸, 대상) | 평시 | 장애 때(설계 예상, 첫 실행에서 확인) |
|---|---|---|---|
| 1. 사용자 피해 | `lucida_logs_local`, `event_source=log_monitor`, websvr01 접근 로그 감시 `d4394f56-...`(ERROR = 5xx 줄) | 12-16 ~ 12-21 하루 0 ~ 2줄. 12-22 38,819줄과 12-23 6,864줄은 F80-P, F90-R 녹화(다른 시나리오의 장애 구간) | /petition/ 요청의 5xx 가 cleanup 까지 이어짐. S F94-R 녹화에서 이 감시는 분당 4,000 ~ 4,800줄을 1분 안에 보냈다(이 창의 예상은 분당 약 1,300 ~ 2,600) |
| 2. 어디서 실패하나 | 같은 표, websvr01 Apache 오류 로그 감시 `b5d1b809-...`, 두 WAS 앱 로그(`d2063720-...`, `c97d51e4-...`), Tomcat 접근 로그(`86fc8dcd-...`, `0c4c7c2b-...`) | websvr01 오류 로그 하루 0 ~ 4줄, 14일 동안 192.168.131.10 을 담은 줄 0 | websvr01 오류 로그에만 :error] 줄이 쌓이고 WAS 로그에는 새 오류가 없다: 실패가 websvr01 에서 난다 |
| 3. 무엇이 실패하나 | websvr01 오류 줄 본문 | 없음 | 요청마다 192.168.131.10:8080 연결 시도 실패와 그 backend 연결 실패(T 녹화 꼴: AH00957 과 AH01114 한 쌍). 이유 문구는 S 실측으로 경로 없음('No route to host')이 대부분, 주기 첫 시도는 시간 초과. 양이 많아 감시가 묶음으로 늦게 보내 장애 뒤나 녹화 끝 뒤에 들어올 수 있다(S F94-R 녹화: 분당 약 954줄, 시작 뒤 13분 0줄). 192.168.131.10 은 관제 대상 서버 어디에도 없는 주소 |
| 4. 누가 무엇을 바꿨나 | websvr01 auth.log 감시 `fe9ee207-...`(WARN, 'COMMAND=') | 3일 동안 sudo 줄은 'systemctl status apache2 --no-pager', 'tail -n 20 /var/log/apache2/error.log' 각 21번과, 12-22 18:47 UTC 한 번의 미끼 재적용(cp -p, awk 새 값 'timeout=25', cp, restart apache2, 7분 뒤 cp, restart, rm). 대상 주소를 바꾸는 awk 줄 0 | 운영자 sysop 의 cp -p petition.conf .bak, 옛 줄(balancer://wascluster)과 새 줄(http://192.168.131.10:8080/petition/)을 값으로 가진 awk, cp, systemctl restart apache2. 같은 네 명령이 미끼에도 있으므로 awk 의 둘째 값이 근거다 |
| 5. 재시작 확인 | `process_snapshot`(target_id websvr01 `dc676773-...`, name apache2, user root) | 7일 주 pid 3개: 301114(12-16 ~ 12-22 18:46 UTC), 미끼 재시작 465363, 465601. 미끼도 pid 를 바꾼다 | 운영자 restart 무렵 주 pid 바뀜. pid 바뀜만으로는 미끼와 가를 수 없다(단계 4 의 값과 단계 3 이 가른다) |
| 6. 아래 계층 무사 | `host_connections`(websvr01, remote_port 8080), `process_snapshot`(wassvr01, wassvr02 name java), VM `sms.cpu.utilization`(네 서버) | websvr01 → 192.168.131.21:8080, .22:8080 ESTABLISHED 1시간 표본 118 모두. 7일 동안 어느 서버의 연결 표본에도 192.168.131.10 0. java pid 1개씩(329848, 335860, 24시간 내내). CPU 1시간 평균 websvr01 2.4%, wassvr01 2.5%, wassvr02 2.6%, dbsvr01 12.2%(24시간 최대 37.4) | websvr01 → 두 WAS 8080 연결이 표본에서 사라짐(192.168.131.10 연결은 맺어지지 않아 잡히지 않음). java pid 그대로, 두 WAS 와 dbsvr01 CPU 가 녹화 앞 구간보다 낮아짐(구절 검색이 오지 않음) |
| 7. 다른 원인 배제 | dbsvr01 PostgreSQL 로그 감시 `0fb375aa-...`, dbsvr01 auth.log `fb2b26aa-...`, 네 서버 VM `sms.server.icmp_status` | ICMP 24시간 최솟값 네 서버 모두 0(한 표본씩 나는 평시 잡음, 내려간 채로 있지 않음) | 그대로(DB, 망 아님). ICMP 는 내려간 채로 있지 않다 |

조회 예(평시 websvr01 → WAS 연결):
```
SELECT remote_addr, remote_port, direction, process, state, count() c, uniqExact(timestamp) snaps FROM lucida.host_connections
WHERE timestamp > now() - INTERVAL 1 HOUR AND target_id='dc676773-1fe4-4aae-899f-966f6677d37a' AND remote_port=8080 GROUP BY 1,2,3,4,5
→ 192.168.131.21 8080 out apache2 ESTABLISHED 118 118 / 192.168.131.22 8080 out apache2 ESTABLISHED 118 118
```
조회 예(websvr01 sudo 줄 3일): `SELECT substring(extract(body,'COMMAND=(.*)'),1,90) cmd, count() FROM lucida.lucida_logs_local WHERE timestamp_date >= today()-3 AND timestamp > now()-INTERVAL 3 DAY AND target_id='fe9ee207-aa64-439a-aa4c-4716fb45fd88' GROUP BY 1` → status 21, tail 21, 미끼 cp -p 1, awk 1(timeout=25), cp 1, restart 2, cp(되돌림) 1, rm 1, COMMAND 없는 줄(cron 의 root 세션 열림) 572.
조회 예(apache2 주 pid 7일): `SELECT pid, min(ts), max(ts), count() FROM lucida.process_snapshot WHERE ts > now()-INTERVAL 7 DAY AND target_id='dc676773-...' AND name='apache2' AND user='root' GROUP BY pid` → 301114, 465363, 465601.

핵심 증거가 표본 데이터가 아니다: 로그 감시는 패턴에 맞는 줄 전수, 연결과 프로세스는 30초, 60초 전체 표본이다. 트레이스, APM, DPM 은 이 도메인에 없다.

## 8. 감별

### 8-1. 같은 증상의 다른 원인과 가르기

| 비교 | 공통 | 가르는 관측 |
|---|---|---|
| F94-R(같은 S, 같은 websvr01 의 같은 ProxyPass 줄, 정식) | 운영자 cp, awk, cp, restart apache2 줄, 주 pid 바뀜, /petition/ 5xx, WAS 와 DB 무사 | F94-R 은 awk 새 값이 균형기 그대로에 failonstatus=404 forcerecovery=Off 이고, 오류 줄이 실제 WAS 주소(.21, .22)를 오류 상태로 빼는 줄과 'All workers are in error state' 이며, 두 WAS 가 번갈아 빠지는 동안만 실패한다. F39-Q 는 awk 새 값이 다른 대상 주소이고 오류 줄이 그 주소(.10)의 연결 실패이며 거의 모든 요청이 실패한다 |
| F39-P(T, 같은 원본, 같은 꼴) | 같다 | 테스트베드와 녹화 시간대만 다르다(쌍으로 세지 않음, §2). T 에는 syslog 의 ssh 로그인, systemd 줄, 라우터 지표가 더 있다 |
| F84-R(같은 S, 운영자가 두 WAS 에 낡은 DB 설정 배포, 정식) | 운영자 설정 파일 변경과 재시작, 포털 전면 5xx | F84-R 은 운영자 줄과 DB 연결 실패 ERROR 가 WAS 에 있다. F39-Q 는 websvr01 이고 WAS 는 조용하다 |
| F80-Q(같은 S, 운영자가 dbsvr01 PostgreSQL 멈춤, 후보) | 포털 전면 5xx, 운영자 systemctl 줄 | F80-Q 는 PostgreSQL FATAL, postgres 사라짐, WAS 의 연결 거부. F39-Q 는 DB 쪽 흔적이 없다 |
| 웹 서버 설정 재적용 미끼(다른 녹화) | websvr01 운영자의 cp, awk, cp, restart apache2 줄, 주 pid 바뀜 | 미끼는 같은 ProxyPass 줄의 timeout 만 바꿔 오류가 없다. F39-Q 는 awk 값의 대상이 바뀌고 바로 그 주소의 오류가 난다 |

### 8-2. 정답지 감별(must_support, must_rule_out, contrast_with)

정답지 `scenario-metadata.json` F39-Q 에 적었다. must_support 여섯: 운영자 sudo 줄(awk 새 값이 근거), apache2 주 pid, 오류 로그의 .10 줄(늦게 올 수 있음), 접근 로그 5xx, WAS 쪽 조용함, dbsvr01 과 ICMP 무사. must_rule_out 여섯: WAS 장애나 배포 아님, DB 장애 아님, 균형기 차단 조건 장애(F94-R) 아님, 망 장애 아님, 부하 몰림이나 Apache 한도 아님, 무해한 재적용 아님.

근거 칸은 `files-and-checks.md` "정답지 근거 항목 쓰기" 대로 방향과 조건으로 썼다: 상태코드는 5xx, 오류 코드(AH00957, AH01114)는 근거 칸에 단정하지 않고 '연결 시도 실패와 backend 연결 실패 같은 꼴', 이유 문구는 '경로 없음이나 시간 초과', CPU 는 '오르지 않는다(내려갈 수 있다)', ICMP 는 '내려간 채로 있지 않다(평시처럼 한 표본씩 0 이 날 수 있다)', 오류 로그 줄은 '본문 시각이 재시작 뒤인 그 주소 줄이 녹화 안에 있으면 선다'. 부하기 원천(요청률, 실패 건수)은 119 에 없어 근거에서 뺐다. 1차 평가(review-f39q-a)가 짚은 대로 must_rule_out 다섯째의 '요청률이 오르지 않으며' 는 F39-P(T) 문장을 옮긴 것이라 지웠다: S 의 접근 로그 감시와 Tomcat 접근 로그 감시는 5xx 줄만 싣고(log-monitors.json:35, :69), S 에는 라우터 NMS 가 없으며, websvr01 의 VM 지표는 cpu, disk, file_system, netstat 뿐이다. 같은 꼴(T 에만 있는 관측: syslog 전달 줄, 라우터 지표와 설정 줄, trap, 요청률, 처리량)이 정답지 근거 칸(must_support, must_rule_out, distinguishing_evidence, user_impact, root_cause.mechanism)과 story_ko 에 더 있는지 낱말로 훑었다. 나머지 syslog, 라우터 낱말은 모두 'S 에는 없다' 는 설명이고, 요청률은 beyond_data 의 '데이터에 없는 것' 칸뿐이다. F39-P 의 근거 칸 정정 세 차례(장부 §6, 12-09 ~ 12-11)와 F91-R, F72-Q 의 폐기 사유(근거 칸의 순서, 수치 단정, 평시 잡음과 겹치는 절대 문장)를 처음부터 피했다: '운영자 줄이 없다' 대신 '대상 주소를 바꾸는 awk 줄이 없다', '같은 때' 대신 '장애 시작 무렵', 미끼와 같은 명령은 '명령이 아니라 값이 근거'.

### 8-3. 미끼와 "운영자 변경 줄 = 정답" 지름길

러너 미끼(U7)의 지금 규칙(`scripts/scenarios/registry/decoy-deployments.json` _note, 사용자 결정 2026-12-22, S 한정, 0fdb2e1, 러너 f67e4a4): S 는 장애 경로를 정답지 root_cause 대상, 계기, scoring.accept 로만 좁혀 보고, S WAS 미끼는 뺐다. 그래서 S 의 미끼 대상은 websvr01 의 웹 서버 설정 재적용(같은 ProxyPass 줄의 timeout 만 바꿈) 하나다. 이 시나리오는 websvr01 이 root_cause 대상이라 그 미끼가 장애 경로 안이어서 붙지 않고, 두 WAS 는 partial 이어서가 아니라 S WAS 미끼가 아예 없어서 붙지 않는다. 결과로 이 녹화에는 미끼가 없고, 다른 S 녹화에는 websvr01 의 같은 꼴 운영자 줄과 apache2 재시작이 무해하게 들어간다(12-22 18:47 UTC 실측). 데이터 세트 전체에서 "websvr01 의 Apache 설정 변경 줄 = 범인" 은 지름길이 되지 못하고, awk 값(바뀐 것이 timeout 인가, 균형기 인자인가, 대상 주소인가)과 그 뒤의 오류 줄 꼴을 읽어야 한다. S 에 같은 자리 같은 줄의 F94-R 이 이미 있어 "websvr01 ProxyPass 변경이면 차단기" 같은 지름길도 서지 않는다.

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유와 세기의 실측: 앞단이 길을 잃는다

- 바뀐 ProxyPass 는 균형기를 거치지 않고 대상 하나로 보낸다. 균형기의 "연결 실패 구성원만 빼고 다른 구성원으로 넘김" 이 없다(구성원 하나만 틀어졌다면 흡수됐을 피해).
- 피해 몫: 부하 요청은 모두 /petition/ 이다. websvr01 접근 로그 12-22 하루(UTC 0 ~ 23시) 모든 줄이 /petition/ 이고 /petition/ 밖 경로가 0 이다. 그래서 설계 예상 조회 비정상 비율은 약 1.0 이다(T F39-P 녹화 실측 1.0). 피해는 CPU 나 부하 크기에 기대지 않는다("길이 막힌다" 꼴).
- 연결 실패 시간(websvr01 실측, 2026-12-23 10:29 KST, `measure-websvr01.out`): 192.168.131.10 은 ARP 표에 없고(neigh_before 빈칸), proxy_arp 0, 이웃 찾기 mcast_solicit 3, retrans_time 1000ms.
  - 4초 간격으로 세 번 연결을 시도하자 세 번 모두 3,015 ~ 3,022ms 에 curl 연결 상한(3초)으로 끝났다(rc 28). 끝난 직후 이웃 상태는 INCOMPLETE.
  - 0.5초 간격으로 여섯 번 시도하자 첫 시도는 3,016ms(상한), 나머지 다섯은 첫 시도 시작 약 3.05초 뒤 한꺼번에 'Couldn't connect'(rc 7, 경로 없음)로 끝났다(2,572, 2,075, 1,577, 1,075, 569ms). 그 뒤 이웃 상태 FAILED.
  - 그래서 Apache(`connectiontimeout=3`)의 연결 시도도 길어야 3초, 고르게 오는 요청이면 평균 약 1.5초 작업자를 쥔다. 다음 주기는 앞 주기가 끝난 뒤 온 첫 연결이 다시 시작한다.
- Apache 의 실패 꼴: T 녹화(같은 Apache 2.4.58, 같은 설정 꼴)에서 Apache 는 단일 대상을 꺼 두지 않고 요청마다 연결을 시도해 AH00957 과 AH01114 한 쌍을 남기고 503 이었다. S 도 같다고 본다(첫 실행에서 확인).
- T 와 다른 점: T 는 라우터가 WAS 망으로 넘겨 요청마다 3초를 다 기다렸다(처리량이 작업자 150 ÷ 3초 = 50 rps 로 묶임, T 녹화). S 는 웹 서버 자신의 이웃 찾기가 한 주기에 온 연결을 함께 끝내 평균 기다림이 절반쯤이다.

### 9-2. 러너 필수 중단 조건(entry_status 0)에 걸리지 않는 이유

- entry_status 는 부하기의 마지막 민원 신청 상태다. 0(응답 없음, 10초 시간 초과나 연결 거부)이 되려면 요청이 10초 넘게 붙잡히거나 웹 서버가 죽어야 한다. 장애 동안 Apache 는 살아 있고 모든 요청이 길어야 3초 연결 실패 뒤 503 을 받는다.
- 작업자 한도: 모의(`/home/sjbang/tmp/claude-1008/s/308439890501/scratchpad/s-replace-01/sim_f39q.py`, 결과 `sim_f39q.out`; 입력은 위 실측 이웃 찾기 주기와 websvr01 접근 로그 시간별 요청 수, 작업자 150 FIFO, 시각마다 645초 5회): 시작 시각 창의 장애는 부하 반복 06:41 ~ 09:41 위에서 돈다(entrypoint.sh 명목 21, 27, 34, 43 rps). 반복 값으로 다시 돌린 모의(`sim_f39q_iter.py`, 결과 `sim_f39q_iter.out`, 반복마다 645초 20회): 06:41 ~ 08:41 반복은 작업자를 기다린 요청 몫 0, 대기 포함 최대 3.00초, 최대 동시 94 ~ 141. 09:41 반복(43 rps)은 최대 동시 150 에 닿아 작업자를 기다린 몫 최대 0.4%, 대기 포함 최대 약 3.5초다(AH00484 가 섞일 수 있다, 1차 평가 권고 반영). 바쁜 시간(13 ~ 19시, 77 ~ 93 rps)이면 작업자가 차 대기 포함 최대 약 4.5 ~ 5.1초다(10초 아래). 부하기는 constant-arrival-rate 에 가상 사용자 상한이 있어(script.js) 대기열이 끝없이 자라지 않는다(T 녹화 16시 KST 에도 entry_status 0 없음).
- apache2 재시작(1초 남짓) 동안의 요청은 연결 거부로 바로 끝난다. 그 순간 틱이 0 일 수 있지만(F94-R 녹화: 되돌림 순간 한 틱) 다음 신청이 503 으로 덮어 2틱 내내 0 일 수 없다.

### 9-3. 판정과 강도

- 강도: 계약 하나(ProxyPass 옛 줄 → 192.168.131.10:8080 줄), 10분 유지(min_hold 10m, settle 60s, timeout 15m, max_injection_duration 20m). 강도 찾기 사다리 없음.
- 성공: `lookup_nonok_rate`(loadgen.read_step_status_rate, 접수번호 조회 단계, 쿠키 없는 공개 경로) ≥ 0.5, 3틱. 설계 예상 약 1.0. 30초 창의 조회 수는 창에서 가장 한가한 07시에도 약 270(접근 로그 실측 x 조회 몫 0.386).
- 배제: achieved_rps < 2.0(2틱), 중단: entry_status = 0(2틱), 회복: target_health 200, entry_status 200, lookup_nonok_rate < 0.1(2틱). F94-R 과 같은 관측과 문턱(F39-P 의 0.5 성공 문턱).
- 신청 단계는 성공 조건에 쓰지 않는다(장애 중 재로그인이 실패하면 신청 수가 흔들린다).
- 로그 꼬리: 오류 로그 감시(b5d1b809)가 요청마다 두 줄을 받는다. 창 안 부하(반복 명목 21 ~ 43 rps)로 분당 약 2,500 ~ 5,200줄, 10분 남짓에 약 2만 7천 ~ 5만 5천 줄이다. S F94-R 녹화 실측(분당 약 954줄 묶음, 시작 뒤 13분 0줄)으로 보수 계산하면 cleanup 뒤 약 25 ~ 55분 밀릴 수 있어 30분을 넘을 수 있다. 그래서 `receive_tail_log_monitors` 에 b5d1b809 를 둔다(F94-R 과 같은 감시). 접근 로그 감시는 S 에서 분당 4,800줄까지 제때 보내 표시하지 않았다.

### 9-4. 시작 시각 창과 preflight 가 하루 중 겹치는가 (F81-R 교훈 b)

F81-R 은 시작 창(05:40 ~ 06:40)의 부하로는 scenario preflight 의 하한(코어 x 120%)을 넘을 수 없어 하루 어느 시각에도 통과 띠가 없었다. 이 시나리오에서 같은 계산을 한다.

1. 이 시나리오만의 preflight(vm.service config 의 check): 운영자 홈 있음, apache2 활성, 옛 ProxyPass 줄이 파일에 꼭 하나, 백업 파일 없음. **시각, 부하, 측정값 문턱이 없다.** 평시에는 언제나 참이다(websvr01 실측: 줄 17행에 하나, apache2 활성).
2. 러너의 S 도메인 공통 preflight(`preflight.py` `_vm_domain_checks`): 달성 rps ≥ 그 시각의 일주기 바닥, 사용자 5xx 비율, 진입 p95, 활성 알람 0, 열린 인시던트 0, 앞 실행 잔여 0, 터널, SMS 표본 신선도, ICMP, 관리 연결, 시계. 모두 평시 상태를 보는 것이고 시각에 따라 통과 여부가 갈리는 문턱이 없다(일주기 바닥은 그 시각의 부하 자체를 따른다. websvr01 접근 로그 실측 요청 수가 명목의 95 ~ 103% 다).
3. 시작 시각 창(controller `start_not_before_kst` 07:30, `start_not_after_kst` 10:05): 실행기가 preflight 와 run 에서 창 밖이면 거절한다. 07:30 은 야간 작업(01:10, 02:20 ~ 05:00, 03:30)과 다른 시나리오의 새벽 녹화 창(05:10 ~ 07:20) 뒤, 10:05 는 10:41:16 부하 반복(일주기 50%, 약 53 rps) 앞에 장애 20분 + 회복 확인 10분 + 여유 2분이 끝나는 값(10:41 − 32분, 내림)이다.
4. 부하기 재실행 게이트(운영 하네스 `loadgen-rerun-gate.py`): 예상 구간 [주입 − 2분, 주입 + 고정 단(settle 60s + 성공 3틱 45s + min_hold 10m + 1분 = 12.75분) + 회복 10분 + 2분] 이 S 반복 시작 xx:41:16 을 품으면 미룬다. 구간 길이 26.75분이라 주입은 [xx:43:16, (xx+1):16:31] 안이어야 한다(시간마다 33.25분).
5. 로그 꼬리 게이트: 앞 S 녹화의 감시 꼬리가 다 왔는지 본다. 시각 조건이 아니라 순서 조건이다.

겹침(3 ∩ 4, 1 과 2 는 늘 참):

| 시간대 | 게이트 통과 구간 | 창과 겹친 구간 | 분 |
|---|---|---|---|
| 06시 반복 뒤 | 06:43:16 ~ 07:16:31 | 없음(창 시작 07:30 전) | 0 |
| 07시 | 07:43:16 ~ 08:16:31 | 07:43:16 ~ 08:16:31 | 33.25 |
| 08시 | 08:43:16 ~ 09:16:31 | 08:43:16 ~ 09:16:31 | 33.25 |
| 09시 | 09:43:16 ~ 10:16:31 | 09:43:16 ~ 10:05 | 21.7 |
| 합 | | | **약 88분/일** |

- 창 07:30 ~ 07:43:16 은 07시 게이트가 막는다(07:41:16 반복 시작이 구간 안). 그래서 실제 주입 가능 시각은 07:43:16 부터다.
- 러너는 예상 주입 시각(평시 시작 + 약 2시간 10분 40초)이 하한보다 1시간 안쪽으로 이르면 평시 시작을 그만큼 미루고, 상한을 넘으면 평시를 시작하지 않는다. 그러므로 이 시나리오의 평시를 시작할 수 있는 때는 KST 약 05:32:36 ~ 06:05:51, 06:32:36 ~ 07:05:51, 07:32:36 ~ 07:54:20 세 구간이다(주입 가능 구간에서 2시간 10분 40초를 뺀 값. 06:05:51 ~ 06:32:36 과 07:05:51 ~ 07:32:36 에 시작하면 예상 주입이 게이트가 막는 xx:16:31 ~ xx:43:16 에 든다).
- 결론: preflight 가 시각과 부하에 걸리지 않아 창 안 모든 게이트 통과 시각이 곧 주입 가능 시각이다. 겹침은 비어 있지 않다(하루 약 88분, 매일). 피해 크기도 시각에 따라 달라지지 않는다(비율 약 1.0).
- 창을 아침으로 좁힌 까닭은 피해가 아니라 녹화 품질이다: 바쁜 시간이면 작업자 한도가 차 대기 포함 기다림이 약 5초까지 늘고(작업자 한도 줄이 섞임) 오류 로그 꼬리가 약 2시간으로 늘어 다음 S 녹화를 그만큼 막는다(§9-3, 모의 표).

### 9-5. 첫 실행 확인 항목 (아직 실측 없음)

1. websvr01 auth.log 감시에 awk 줄이 새 값(http://192.168.131.10:8080/petition/ connectiontimeout=3 retry=30 timeout=30)과 함께 한 줄로 오는지(탭 #011).
2. Apache 오류 로그 감시의 192.168.131.10 줄 꼴: AH00957 의 이유 문구가 '(113)No route to host' 가 대부분인지, AH01114, 대상 끄기 줄(AH00959, AH00940) 유무, 전달 꼬리 길이.
3. 접근 로그 감시 5xx 가 제때 오는지, 줄 수가 요청 전수인지.
4. apache2 주 pid 바뀜(주입과 cleanup 두 번).
5. websvr01 → 두 WAS 8080 연결 사라짐, 두 WAS java pid 그대로, 두 WAS 와 dbsvr01 CPU 하락.
6. entry_status 0 틱 없음(되돌림 restart 순간 한 틱은 허용), achieved_rps 가 평시와 비슷한지(S 는 T 처럼 50 rps 로 묶이지 않을 것으로 봄), AH00484 줄 유무.
7. cleanup 뒤 회복 시간과 lookups-recovered.

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(GitHub 2026-03-05, 공식 월간 가용성 보고)와 요소별 대응표, 기전 동일(트래픽을 나누는 앞단의 설정 변경이 대상을 잘못된 호스트로 바꿔 그 트래픽이 실패) (§2)
- [x] 장부 갱신(§4-1 행, §6 기록), 묶음 G 22→23(16%), 정답 위치 민원 웹 서버 3→4(3%), 결제 경로 14(9%) 무관, 서비스 민원 29→30, 고른 이유(S 비 DB 노드, F81-R 교훈), 20% 상한 아래, 단순 규칙 판정 통과 (§3)
- [x] 근본 원인 위치: `/etc/apache2/sites-available/petition.conf` 의 ProxyPass(templates/web/petition-site.conf:16, websvr01 실측 17행, render.py:458-466), 계약 vm_service_executor.py:741-747 (§4)
- [x] 근본 원인의 흔적이 119 에서 조회됨: websvr01 auth.log 감시의 운영자 sudo 줄 평시 꼴과 미끼 꼴, Apache 오류 로그 감시 평시 꼴(.10 0줄), apache2 주 pid, websvr01 → WAS 연결 평시 표본 (§7)
- [x] 핵심 증거가 표본 데이터(트레이스, APM)에만 있지 않다: 이 도메인은 트레이스, APM 이 없고 증거는 로그 감시 전수와 전체 표본 (§7)
- [x] 계기 흔적: auth.log 감시의 운영자 cp, awk(옛 줄, 새 줄), cp, restart 줄과 apache2 주 pid 바뀜. 인공 지연 없음(연결 실패는 서버 없는 주소의 실제 결과, 실측) (§7, §9-1)
- [x] 정답이 관제 데이터로 낼 수 있는 결론(오류 줄이 잘못된 대상 주소를, 변경 줄이 바뀐 값을 직접 말함), 코드 설계 결함 추론 불필요 (§5)
- [x] 정답지 세 칸이 원칙 6대로(근본 websvr01 Apache 프록시 대상 설정, 계기 비움, 부분 wassvr01, wassvr02) (§5)
- [x] 감지, 피해 판정, RCA 증거 각각 (§6)
- [x] 주입 도구가 데이터에 시나리오 id 를 남기지 않음: 운영자 줄의 값은 ProxyPass 줄 그대로이고, 실행기 배관 줄은 rsyslog 첫 규칙이 /var/log/opsjobs.log 로 돌린다. 고친 사본 이름 `petition.conf.new` 와 대상 주소는 중립. 설계 실측도 실행기 계정 길이라 119 에 줄을 남기지 않았다
- [x] 피해 계산(§9-1)과 필수 중단 조건 회피(§9-2), 모의(§9-2, §9-3), 시작 창과 preflight 겹침(§9-4)

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

- S 는 syslog 를 보내지 않아 apache2 재시작의 systemd 줄이 119 에 없다. 재시작은 프로세스 표본 pid 로만 선다(F94-R 과 같음).
- 이 판의 change-detect 는 같은 이름 프로세스 재시작을 변경으로 잡지 않는다(원칙 3 S 표).
- 설정 파일 내용 변경은 수집하지 않는다. 바뀐 프록시 대상은 운영자 awk 줄의 값과 Apache 오류 줄의 주소로만 보인다.
- 연결 표본은 맺어진 연결만 담아 websvr01 의 192.168.131.10 연결 시도(SYN_SENT)는 남지 않는다. 시도 흔적은 Apache 오류 줄뿐이다.
- 오류 로그 감시가 요청마다 생기는 줄을 제때 보내지 못한다(S F94-R 녹화 분당 약 954줄). 녹화본에 장애 앞쪽 몫만 담길 수 있다.

## 12. 이번에 바꾼 공용 부분

- `vm_service_executor.py`: 계약 `CONTRACTS["F39-Q"]` 과 설명 주석만 파일 끝에 더함(기존 동작, 파라미터, 줄 위치 그대로).
- 실행기 계약 시험 `test_ready_profile_executors.py` `SmsVmExecutorTests.test_f39q_contract_points_the_s_web_proxy_at_a_host_with_no_server_and_puts_it_back`: 계약 그대로 run(운영자 sudo 줄 넷), 중복 run 거절, cleanup(운영자 되돌리기 셋, 고친 사본 지움), 남은 백업 거절, 가드 되돌리기, 운영자 세션 실패 때 root 되돌리기, 다른 주소와 web01 계약, 다른 동작 거절, render.py 가 S 인벤토리로 그 줄을 정확히 한 번 쓰는지와 미끼의 PROXY_LINE 과 같은지, 192.168.131.10 이 S 업무망 안이고 어떤 VM 주소도 아닌지, F39-P 계약과 주소만 다른지.
- 러너 코드 변경 없음(기존 관측 쿼리 재사용). 장부 §2-1 변경 없음(기존 '민원 웹 서버').
- 테스트베드(VM, 템플릿, 인벤토리, 119 설정) 변경 없음.

## 13. 검사 기록 (2026-12-23)

녹화 창(큐 cycle-1-540bd968 cycle_normal, 10:4x KST)이라 무거운 두 검사 전체는 `heavy.sh` 가 거절하는 때였다. 바뀐 시험 파일 단위로 돌렸다.

- `bash scripts/scenarios/test-scenarios.sh`: 통과
- `python3 scripts/scenarios/generate-manifests.py --check`: 173 통과
- `python3 scripts/scenarios/compile-plan.py --scenario f39-q-petition-sms-web-proxy-target-wrong-host`: 통과
- (1차 평가 뒤) `test_answer_keys` 가 정답지 code_anchor 의 s.json 항목에 줄 범위가 없어 실패했다(처음 검사 기록에서 이 파일을 빠뜨림). s.json:47-52, 116-117 꼴로 고친 뒤 파일 단위로 다시 돌렸다(아래 §13-1)
- 파일 단위(heavy.sh): `test_registry_contracts`, `test_recording_queue`, `test_timing_contracts`, `test_data_network_executor_foundations` 113 통과, `test_ready_profile_executors.SmsVmExecutorTests` 51 통과, `ReadyProfileExecutorTests.test_live_matrix_matches_the_governed_ready_set` 와 `CivilPetitionVmExecutorTests.test_f80h_...` 2 통과
- 러너 교차 검사 일부(heavy.sh): `tests/test_catalog.py tests/test_external_live_manifests.py tests/test_live_catalog.py tests/test_decoys.py` 139 통과, 건너뜀 0
- 창 밖 대기: `python3 -m unittest discover -s scripts/scenarios/tests -q`, 러너 `uv run pytest tests -q`

### 13-1. 1차 평가(review-f39q-a, FAIL) 뒤 고친 것과 다시 돌린 검사 (2026-12-23 11:4x KST)

- 차단 1: 정답지 code_anchor 의 s.json 항목을 `s.json:47-52 (networks, biz, cidr, host_addr ...)` 와 `s.json:116-117 (net, addr ...)` 둘로 나눠 줄 범위를 넣었다.
- 차단 2: must_rule_out 다섯째의 '요청률이 오르지 않으며' 를 지웠다(S 에 그 관측이 없다, §8-2). 다른 칸에 T 에만 있는 관측을 옮긴 곳은 없었다(§8-2 훑기).
- 권고: '쌍 후보' 를 '조건 3 이 서지 않아 쌍이 아니고 따로 센다' 로(§2, 장부 §4-1 행과 §6, 큐 note, 정답지 contrast_with, design_notes), 큐 note 의 게이트 통과 첫 구간을 07:43:16 부터로, 작업자 한도 문구를 반복별 21 ~ 43 rps 와 09:41 반복에서 잠깐 닿음으로(controller entry_status `_note`, 큐 note, §9-2, §9-3, design_notes), §8-3 미끼 근거를 지금 규칙(S 한정 경로 좁힘, S WAS 미끼 제외)으로.
- 다시 돌림: generate-manifests --write 와 --check 173, test-scenarios.sh, compile-plan 통과. 파일 단위(heavy.sh) `test_answer_keys`, `test_leakscan`, `test_registry_contracts`, `test_recording_queue`, `test_timing_contracts`, `test_data_network_executor_foundations` 154 통과. 실행기와 실행기 시험은 이번에 바꾸지 않았다(앞의 SmsVmExecutorTests 51 통과 그대로).

### 13-2. 2차 평가(review-f39q-b, PASS) 권고 반영 (2026-12-23)

- 글만 고쳤다(판정, 문턱, 강도, 창 값 그대로): controller must_rule_out `_note` 와 test_timing_contracts 주석의 작업자 문구를 "09:41 반복에서는 작업자 한도에 잠깐 닿을 수 있다" 로, design_notes 여섯째 미끼 근거를 지금 규칙으로, §2 "쌍이라도" 를 "쌍이 아니고 따로 세는" 으로, must_rule_out 다섯째의 "모두" 삭제, must_support 다섯째 "표본마다 있다" → "있다", §9-4 평시 시작 가능 때를 세 구간으로. 반복별 모의 스크립트 `sim_f39q_iter.py` 를 scratchpad 에 남기고 결과 머리 줄을 20회로 고쳤다.
