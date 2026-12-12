---
title: F98-R 설계 시트, SMS 전용 민원 포털에서 운영자가 DB 서버 PostgreSQL 의 TLS 인증서를 바꾸며 새 개인 키를 PostgreSQL 이 못 읽게 두어 PostgreSQL 이 다시 뜨지 못함
status: Draft
owner: project
last_reviewed: 2026-12-11
tags:
  - scenario
  - design
  - operator-change
  - civil-petition-sms
summary: SMS 전용 민원 포털(civil-petition-sms) DB 서버 dbsvr01 에서 운영자 sysop 이 PostgreSQL 의 기본 자체 서명(snakeoil) TLS 인증서를 서버 이름이 든 새 쌍으로 손으로 바꾸며 sudo openssl req 가 만든 개인 키를 root 소유 0600 그대로 두고 재시작하자, PostgreSQL 이 기동 중 개인 키를 읽지 못해 FATAL 로 멈추고 systemd 가 유닛을 실패로 두어 두 WAS 의 DB 연결이 모두 거부되고 포털 요청 거의 모두가 5xx 가 되는 시나리오(Open Build Service 2023-02-23 재구성)의 설계 근거.
---

# F98-R 설계 시트

- id `F98-R`, slug `f98-r-petition-sms-db-cert-swap-key-unreadable`, 도메인 `civil-petition-sms`(SMS 테스트베드)
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드, 녹화 대기 큐에 추가
- 주입 수단: 기존 실행기 `vm.service` 에 새 동작 `certificate` 를 파일 끝에 더하고 첫 계약(기존 동작, 파라미터, 줄 위치 그대로). 동반 부하 없음(상주 부하가 피해를 낸다)
- 반복 14(이번 실행 목표: VM 테스트베드 두 도메인 20개, 이번 반복 도메인 `civil-petition-sms`)

## 1. 요약과 비유

SMS 전용 민원 포털은 웹 서버(Apache, websvr01, 192.168.131.11), WAS 두 대(Tomcat, wassvr01, 192.168.131.21 과 wassvr02, 192.168.131.22), DB 서버(PostgreSQL, dbsvr01, 192.168.131.31)가 한 업무망에 있는 전통 3계층이고 SMS 에이전트로만 관제된다(syslog 전달, 라우터, NMS 없음). dbsvr01 의 PostgreSQL 16 은 클러스터를 만들 때(postgresql-common pg_createcluster) 적힌 기본 자체 서명 쌍으로 TLS 를 낸다: `/etc/postgresql/16/main/postgresql.conf` 에 `ssl = on`, `ssl_cert_file = '/etc/ssl/certs/ssl-cert-snakeoil.pem'`, `ssl_key_file = '/etc/ssl/private/ssl-cert-snakeoil.key'`(키는 root 소유, ssl-cert 무리, postgres 계정은 그 무리). PostgreSQL 은 이 파일을 기동할 때 읽는다.

운영자 sysop 이 기본 인증서를 서버 이름이 든 인증서로 바꾼다. dbsvr01 에서 `sudo openssl req -x509 -newkey rsa:2048 -nodes -days 825 -subj /CN=dbsvr01 -keyout /etc/postgresql/16/main/server.key -out /etc/postgresql/16/main/server.crt` 로 새 쌍을 만들고, postgresql.conf 를 백업한 뒤(`sudo cp -p`) 두 경로를 새 쌍으로 바꾸고(`sudo sed -i`), `sudo systemctl restart postgresql@16-main` 으로 적용한다. openssl 은 개인 키를 만든 계정만 읽는 0600 으로 쓰고 sudo 아래 그 계정은 root 라 postgres 계정은 키를 읽을 수 없다. 재시작의 멈춤 단계가 열린 풀 연결을 끊고, 시작 단계가 키를 읽지 못해 `FATAL: could not load private key file ... Permission denied` 로 끝나며 systemd 가 유닛을 실패로 둔다(Restart=no). 5432 에 듣는 쪽이 없어 두 WAS 의 새 연결이 모두 바로 거부되고 포털 요청 거의 모두가 503, 500 이 된다. 약 10분 뒤 운영자가 백업을 되돌리고 새 쌍을 지운 뒤 재시작하면 PostgreSQL 이 옛 인증서로 떠 돌아온다.

비유: 금고 열쇠를 새로 깎아 걸어 두었는데 열쇠함을 관리인만 열 수 있게 잠가 두었다. 담당 직원이 아침에 출근해 열쇠를 꺼내지 못하니 금고 문을 열지 못하고, 창구 손님은 모두 돌아간다. 열쇠를 깎고 열쇠함을 잠근 기록은 관리 대장에 남는다.

## 2. 원본 사례

- **Open Build Service(SUSE 의 공개 빌드 서비스), 2023-02-23**, OBS 팀 공식 블로그 사후 보고 "Post-mortem: Downtime on February 23, 2023"(by the OBS Team, 2023-02-24 게시), [https://openbuildservice.org/2023/02/24/post-mortem/](https://openbuildservice.org/2023/02/24/post-mortem/). 자료 문서 `ref-real-world-incidents.md` M7 에 이번에 한 줄 더했다(출처가 말한 사실만). 원문 문장:
  - 영향: "providing an wrong/ outdated certificate for around 20 minutes", "no one was able to work with the API or web interface during that time"
  - 계기: "Changing the dehydrated configuration from a manual deployed configuration to a setup that is completely generated and deployed via Salt"(앞선 디버깅에서 되돌리지 않은 설정도 겹침)
  - 탐지: "the post-run hook of dehydrated went wrong and the webserver was unable to start afterward". 예비 기계는 keepalived 가 켜져 있지 않아 넘겨받지 못함
  - 시간표(UTC): 10:00 새 Salt 설정 배포 시작, 10:05 주 login-proxy 웹 서버 문제를 알아챔, 10:10 예비 기계 keepalived 다시 켬, 10:20 주 기계의 스크립트와 파일 시스템 ACL 을 고침, 10:25 최종 롤아웃
  - 복구: "Fixing the missing/wrong parts in the post-run hook script of dehydrated and also adjust some filesystem ACLs fixed the problem with the certificates."
  - 원문이 말하지 않은 것: 어떤 파일의 ACL 인지, 웹 서버 이름, 기동 실패 오류 문구.
- 참고(원본으로 쓰지 않음): Square 2025-02-26 공식 사후 보고("routine update to a security certificate bundle", 수동 절차, "a security certificate validation problem that temporarily prevented our payment systems from communicating properly with our databases", "We rolled back the problematic certificate deployment at 20:42")는 DB 통신 경로의 인증서 배포라는 점이 가깝지만 기전(검증 문제의 정체)을 말하지 않아 원본으로 두지 않았다(rejected 278행은 그 원본을 '서비스 사이 TLS 신설 필요' 로 버렸다. 이 테스트베드의 PostgreSQL 은 이미 TLS 를 켜 두었다: §7 의 F87-R 녹화 FATAL 'SSL encryption').
- 같은 원본을 쓴 기존 시나리오 없음(새 사례군 F98). 장부와 rejected 에 인증서 교체가 서버 기동을 막는 후보 없음(rejected 32, 73, 154, 278행은 만료, 서비스 사이 TLS 신설, 검사 변경이라 다르다).

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | 인증서 갱신 도구 설정의 배포 방식을 바꾼 운영 배포(Salt) | 기본 자체 서명 인증서를 서버 이름이 든 새 쌍으로 바꾼 운영자 손 변경 |
| 원인이 된 결함 | post-run hook 의 빠진, 잘못된 부분과 파일 시스템 ACL | 새 개인 키를 root 소유 0600 으로 두어 서버 프로세스(postgres 계정)가 읽지 못함(소유, 권한을 맞추는 단계 빠짐) |
| 전파 경로 | 웹 서버가 다시 뜨지 못함, 예비 기계도 넘겨받지 못함 | 재시작의 시작 단계가 개인 키를 읽지 못해 PostgreSQL 이 FATAL 로 멈추고 유닛이 실패로 남음(이 포털은 DB 예비가 없다) |
| 사용자 증상 | 약 20분 API 와 웹 화면을 아무도 못 씀 | DB 를 쓰는 포털 요청 거의 모두 5xx(정적 첫 화면만 뜸) |
| 탐지된 경로 | 팀이 hook 실패와 웹 서버 기동 실패를 바로 알아챔 | dbsvr01 auth.log 감시의 운영자 줄, syslog 감시의 유닛 시작 실패 줄, PostgreSQL 로그 감시의 개인 키 FATAL, 프로세스 표본의 postgres 사라짐, 두 WAS 앱 ERROR, 접근 로그 5xx |
| 완화와 복구 | hook 스크립트와 파일 시스템 ACL 을 고침, 예비 기계 keepalived 다시 켬 | 운영자가 postgresql.conf 백업을 되돌리고 새 쌍을 지운 뒤 재시작(옛 인증서로 뜸) |

원본과 다른 점(재구성이 고른 것):

1. 원본은 웹 서버(login-proxy)이고 재구성은 DB 서버다. 둘 다 "인증서를 바꾼 변경이 서버 프로세스가 그 파일을 쓸 수 없게 남겨 서버가 다시 뜨지 못한다" 는 고리가 같다. 이 테스트베드의 웹 서버는 TLS 를 쓰지 않고(80 만) 웹이 떠 있지 않으면 부하기 진입이 0 이 되어 필수 중단에 걸리므로 TLS 를 켠 DB 서버에 두었다.
2. 원문은 hook 스크립트와 파일 시스템 ACL 을 함께 고쳐 풀렸다고만 말한다(어느 파일의 ACL 인지, 웹 서버가 그 파일을 못 읽었는지, 기동 실패 문구는 말하지 않는다). 재구성은 그 가운데 파일 접근(ACL) 쪽을 서버 계정(postgres)이 새 키를 못 읽는 것으로 해석했고, 수단은 ACL 대신 소유와 권한 비트다(평가 14a 권고 반영).
3. 원본은 도구(Salt, dehydrated hook) 배포이고 재구성은 운영자가 손으로 친 명령이다. 이 테스트베드의 변경 원인 꼴(운영자 경로, 원인 흔적은 auth.log sudo 줄)에 맞췄다.
4. 원본의 복구는 ACL 을 고쳐 새 인증서를 살린 것이고 재구성은 옛 설정으로 되돌린다(테스트베드를 설치 때 상태로 되돌려야 다음 녹화가 같다). 키 소유를 고치는 것도 같은 효과지만 새 인증서가 남는다.
5. 원본의 예비 기계 넘겨받기 실패(keepalived)는 재구성에 없다(DB 예비 없음).
6. 왜 키 소유를 맞추지 않았는지는 데이터 밖이다(beyond_data).

## 3. 숫자 근거 (2026-12-11, `scenario-stats.py`, 정식 + 후보)

- 서비스: civil-petition(민원, T 와 S 합) 22, commerce 40, core-banking 39, food-delivery 39(합 140). 지휘 세션 요청이 민원 두 도메인이고 이번 반복은 `civil-petition-sms`.
- 묶음: 주 묶음 G(설정 오배포) 19(13%) → 20(14%), 보조 O. 20% 상한(약 28) 아래. 가장 큰 묶음 J 21(15%), D 19.
- 정답 위치: DB 인스턴스 6(4%) → 7. 결제 경로 합계 14(10%)와 무관.
- 장부와 catalog 대조: 어긋난 id 없음(장부 맞출 것 없음).
- S 의 기존 후보, 정식(10개)의 정답 위치: 노드, 디스크 1(F80-P), DB 테이블(민원) 3(F81-R, F90-R, F92-R), DB 테이블(민원 이력) 1(F88-R), DB 테이블(부서) 1(F96-R), 민원 포털 앱 1(F84-R), DB 인스턴스 1(F87-R), 민원 웹 서버 1(F94-R). S 의 묶음: A+B, F, G 셋, Q, L, D, P+L. **S 에 O 묶음(주, 보조 모두)이 없다.**

묶음 G+O 로 둔 까닭(평가 14a 권고로 처음 배정 O+G 를 바꿈): 장부 §2 의 O 는 "접속에 쓰는 자격 증명(DB 계정, 비밀번호, 키, 인증서)이 만료되거나 회전, 비활성화되어 그것을 쓰던 쪽이 인증에 실패함" 이다. 이 후보에는 인증에 실패하는 쪽이 없고, 서버가 자기 키를 못 읽어 뜨지 못한다. 그래서 O 정의를 넓히지 않고, 장애를 낸 직접 변경(postgresql.conf 의 두 경로가 서버가 읽을 수 없는 키를 가리키게 된 설정 변경)을 주 묶음 G 로, 계기의 성격(서버 TLS 자격 증명 교체 실수, Ghosh 의 "배포 오류의 55%가 인증서 만료나 회전 실수")을 보조 묶음 O 로 적었다. 둘 다 변경 계기 '예' 라 원인 구성 판정은 같고, G 20(14%)도 상한 아래다.

이 후보를 고른 이유: 원본 기전이 새 사례군이고 S 에 없는 자격 증명 교체 실수(보조 묶음 O)를 계기로 담는다. 겉 증상(dbsvr01 의 PostgreSQL 이 사라져 두 WAS 모두 연결 거부, 포털 5xx)이 F80-P(OOM)와 같고 정답이 다른 관계 H 라, 관제 AI 가 "PostgreSQL 이 왜 사라졌는가" 를 메모리, 운영자 줄, 유닛 줄로 추론해야 맞힌다. 정답 위치 DB 인스턴스는 4% 로 적다.

### 3-1. 단순 규칙 적중률

`python3 scenario-stats.py <WT> --candidate F98-R`(정답지와 장부 행을 쓴 뒤): 판정 **통과**. 세트 구성 변경 원인 21/36(58.3%) → 22/37(59.5%), 하한 30% 위. 규칙 1, 2, 6 적중률 8.3% → 8.1%, 정밀 33.3% → 33.3%(미끼와 함께 30.0%). 규칙 5 41.7% → 43.2%. 규칙 3, 4 는 0. 조건이나 권고 없음.

### 3-2. 후보 목록과 버린 이유 (3단계 넓게 뽑기)

출발은 S 부품(웹 Apache, WAS Tomcat 과 JVM 과 풀, DB PostgreSQL 설정과 계정과 TLS, 서버 자원, 망)과 기전 M1 ~ M23 이다. S 에서 쓸 수 있는 실행기는 `vmload.north_south`, `vmhost.stress`, `vmhost.job`, `vmhost.firewall`, `vm.service`, `vmdb.lock`, `vmdb.workload` 다(`vmlink.*` 은 66 도우미 표 HV_LINKS 에 S VM 이 없다). 새 평시에서 응답 없음 꼴(풀 고갈, 잠금, 멈춤, 느려짐)은 바쁜 시간 웹 작업자 150 을 채워 필수 중단(entry_status 0)에 걸리기 쉬워(지휘 메모 9), 즉시 실패 꼴을 우선했다.

| # | 후보(기전 × 부품) | 원본 | 결과 |
|---|---|---|---|
| 1 | dbsvr01 PostgreSQL TLS 인증서 교체, 새 개인 키를 root 0600 으로 두고 재시작해 기동 실패 (G+O, DB 인스턴스) | Open Build Service 2023-02-23 공식 | **선택**. 새 사례군, 차이는 §2 |
| 2 | 두 WAS Tomcat 커넥터 maxThreads 축소 배포 (E+G, 민원 포털 앱) | Nebius S3 2025-05-05(rejected 30, 36행) | 버림 필수 중단 조건: 새 평시 피크 WAS 동시 요청 약 2 라 스레드를 1 ~ 2 로 줄이면 큐가 쌓이는 응답 없음 꼴로 웹 작업자를 채운다. 저점에서는 피해가 없어 강도를 고정할 수 없다 |
| 3 | 외부 제휴 기관이 공개 구절 검색 폴링을 늘려 DB CPU 포화 (E, DB 인스턴스) | Fly.io 2026-04-23 공식 | 버림 필수 중단 조건: DB 포화 뒤 풀 대기 3초가 바쁜 시간 웹 동시 요청을 150 넘게 만든다. 같은 원본의 F74-R(은행)이 있다 |
| 4 | dbsvr01 statement_timeout 인스턴스 하향 (G, DB 인스턴스) | 없음 | 버림 원칙 1: 공식 사후 보고를 못 찾음(웹 검색 1회, GitLab 은 낮추자는 제안 이슈뿐). F87-R 목록 10행과 같은 벽 |
| 5 | 앱 계정 비밀번호 회전 실수 (O, DB 계정) | Harness 2026-01-08 공식 | 버림 원칙 9: 풀이 minIdle 5 를 maxAge 없이 쥐어 재연결 계기 없이는 피해가 나지 않고, 계기를 넣으면 F89-R(옛 계정 퇴역과 세션 끊기)과 같은 꼴, WAS 쪽에 두면 F84-R(petition.xml 배포)과 같은 파일과 같은 배포 |
| 6 | 두 WAS JVM 힙 설정(/etc/default/tomcat10) 배포 (G, 민원 포털 앱) | 없음 | 버림 원칙 1: 공식 사후 보고 없음(rejected 336행 'JVM 설정 OOMKill 은 공식 사후 보고 없음') |
| 7 | websvr01 호스트 방화벽이 WAS 8080 을 거절 (K, 노드) | Harness 2024-09-01 공식 | 버림 원칙 4: `vmhost.firewall` 은 root 경로라 S 에 운영자 줄이 안 남고 커널 기록 줄도 syslog 감시 패턴 밖(흔적 표 §4). 같은 원본이 F87-R, F72-P, F72-R 에 이미 셋 |
| 8 | dbsvr01 업무 NIC 패킷 손실 (K, 노드) | Magic Pages 2026-10-20 | 버림 수단 없음: `vmlink.qdisc` 의 66 도우미 표에 S VM tap 이 없어 도우미 수정(안전 코드, 사람 검토 필요) |
| 9 | WAS 시계 점프로 로그인 세션 일괄 만료 (M17, 민원 포털 앱) | SchemeServe 2025-03-30 | 버림 원칙 1, 7: 원본은 시간대 혼용의 JWT 기한이고 재구성은 시계 점프라 기전이 다르며, 피해가 401(4xx)이라 접근 로그 감시(5xx 만)에 남지 않는다 |
| 10 | websvr01 재작성 규칙의 정규식이 CPU 포화 (G, 민원 웹 서버) | Cloudflare 2019-07-02 공식 | 버림 필수 중단 조건: 느려지는 꼴이라 웹 작업자를 채운다. S 민원 웹 서버에 F94-R 이 이미 있다 |
| 11 | WAS 디스크 가득(로그 폭주) (A, 노드) | M18(대형 공식 사례 드묾) | 버림 원칙 9: 앱이 파일을 쓰지 않아(PetitionRepository, 업로드 없음) 로그 쓰기만 실패하고 사용자 피해가 없다 |
| 12 | 병렬 덤프 작업이 PostgreSQL max_connections 를 차지 (E, DB 인스턴스) | GitHub 2026-05-04 공식 | 버림 원칙 9: 두 풀이 이미 연 연결(WAS 마다 5 ~ 8)을 쥐어 새 연결이 필요한 몰림 순간에만 실패해 피해가 들쭉날쭉하다 |

## 4. 인과 사슬 (코드와 인프라 위치)

1. 계약: `scripts/scenarios/profiles/vm_service_executor.py:646-652`(CONTRACTS F98-R, action certificate, 파일 `/etc/postgresql/16/main/postgresql.conf`, 옛 두 경로 → 새 두 경로, 유닛 `postgresql@16-main`).
2. 운영자 줄: `vm_service_executor.py:622-629`(op_apply_script certificate: `sudo openssl req ...`, `sudo cp -p`, `sudo sed -i -e ... -e ...`, `sudo systemctl restart ... || true`, `systemctl status`), 되돌리기 `:630-641`(op_remove_script, remove). 동작 본문 `:596-643`(CERT_BODY), 검사 `:657-680`(check_parameters, 새 쌍은 /etc/postgresql/16/main/ 의 .crt, .key, DB VM 의 postgresql@16-main 만).
3. TLS 설정이 생긴 곳: `civil-petition/deploy/steps/db.sh:28`(pg_createcluster). postgresql-common 의 pg_createcluster 는 snakeoil 쌍이 있고 클러스터 계정이 키를 읽을 수 있으면 `ssl = on`, `ssl_cert_file`, `ssl_key_file` 을 postgresql.conf 에 적는다(postgresql-common 238 원문 `pg_createcluster:448-516`, 2026-12-11 데비안 꾸러미 읽음). postgresql.conf 는 render.py 가 놓지 않는다(`render.py:156-159` 는 conf.d 세 파일과 pg_hba.conf 만).
4. 기동 실패 재현(2026-12-11 20:26 KST, 104 로컬 `postgres:16` 컨테이너, PostgreSQL 16.14, 망 없음, 결과 scratchpad `f98/pgkey-test.out`, 스크립트 `f98/pgkey-test.sh`): root 로 `openssl req -x509 -newkey rsa:2048 -nodes ... -keyout server.key` → `server.key root:root 600`, `server.crt root:root 644`. 경로를 바꾸고 reload 하면 `LOG: could not load private key file ".../server.key": Permission denied` 와 `LOG: SSL configuration was not reloaded` 로 옛 설정이 남고 질의가 된다. restart 는 `FATAL: could not load private key file ".../server.key": Permission denied` 와 `database system is shut down` 으로 멈추고 pg_ctl 이 실패(rc 1), 이후 연결이 안 된다. VM 의 OpenSSL 은 3.0.13 이라 경로 뒤 문구는 다를 수 있어 정답지에 단정하지 않았다.
5. 풀: `civil-petition/deploy/templates/was/petition-context.xml:9-15`(minIdle 5, maxActive 40, maxWait 3000, connectTimeout, loginTimeout 3): 듣는 쪽이 없는 5432 로의 새 연결은 TCP 단계에서 바로 거부된다.
6. 앱 응답: `ApiExceptionHandler.java:23-26`(DataAccessException → ERROR 'database access failed' 와 503), `PetitionRepository.java:29`(@Transactional, 신청과 처리는 500).
7. 균형기: `render.py:463-464`(BalancerMember connectiontimeout=3 retry=30): 연결 실패한 WAS 만 빼고, 응답한 5xx 는 빼지 않는다.
8. 흔적 통로: `civil-petition/deploy/monitoring/log-monitors.json:26`(auth.log sudo COMMAND WARN), `:17`(syslog failed ERROR), `:77`(PostgreSQL FATAL), `:56`(앱 ERROR), `:35`(웹 접근 로그 5xx).

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): dbsvr01 서버 대상 `ef2e9ef9-936c-4a8e-afc8-b4e1a19b715d`, target_kind config(그 서버 PostgreSQL 의 TLS 설정과 그것이 가리키는 새 키).
- 계기(`trigger_target_id`): 비움(근본과 같은 곳, 운영자 변경이 곧 계기).
- 정답 인정(accept): dbsvr01 이름과 대상 번호, auth.log 감시(`fb2b26aa-...`, 운영자 변경 줄), PostgreSQL 로그 감시(`0fb375aa-...`, 개인 키 FATAL), syslog 감시(`4127c038-...`, 유닛 시작 실패 줄).
- 부분(partial): wassvr01, wassvr02(증상을 낸 WAS)와 그 앱 로그 감시, websvr01(5xx 를 돌려준 곳).
- 원칙 6: 요청은 정당했고 두 WAS 앱은 거부된 연결을 그대로 5xx 로 냈을 뿐이다. PostgreSQL 은 받은 설정(읽을 수 없는 키)으로는 TLS 를 켤 수 없어 멈췄다. 잘못된 것은 운영자가 바꾼 인증서 설정과 키 소유다(원본의 "인증서 변경이 남긴 파일 접근 문제로 서버가 뜨지 못함" 과 같은 층위).
- 원칙 5: 관제 데이터만으로 낼 수 있다. auth.log 감시의 openssl, sed, restart 줄이 무엇을 바꿨는지 보이고, syslog 감시의 유닛 실패 줄과 PostgreSQL 로그 감시의 개인 키 FATAL 이 왜 멈췄는지 말하며, 프로세스 표본과 listen_count 가 PostgreSQL 이 없음을 보인다. 키 파일의 소유와 권한 자체는 SMS 가 수집하지 않아 beyond_data 다(정답은 "인증서 교체가 PostgreSQL 기동을 막음" 까지로 충분하다).

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 기대 |
|---|---|---|
| 감지 | 두 WAS 앱 로그 ERROR 급증, websvr01 접근 로그 5xx, dbsvr01 syslog 유닛 실패 줄, PostgreSQL 로그 FATAL, postgres 프로세스 사라짐, listen_count 줄어듦(모두 평시 0 이거나 평시 일정) | 이벤트, 군집, 인시던트는 기대로만 적는다(합격 조건 아님) |
| 피해 판정 | 러너: 상주 부하 접수번호 조회 비정상 비율(설계 약 1.0, 문턱 0.6) | 평시 창 최대 약 0.04(모의) |
| RCA | dbsvr01 auth.log 운영자 줄(openssl, cp -p, sed, restart), syslog 의 postgresql@16-main 시작 실패 줄, PostgreSQL 로그의 개인 키 FATAL, postgres 프로세스 없음, 메모리 멀쩡, OOM 줄 없음 | §7 |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

평시 값은 2026-12-11 KST 119 조회(읽기 전용, 날짜 분할과 시각 범위를 건 질의). 평시 창은 녹화가 없던 2026-12-11 11:00 ~ 17:00 KST(02:00 ~ 08:00 UTC)로 잡았다(그 뒤 F88-R 녹화가 S 에서 돌았다).

| 단계 | 읽는 곳(표, 칸, 대상) | 평시 | 장애 때(설계 예상, 첫 실행에서 확인) |
|---|---|---|---|
| 1. 사용자 피해 | `lucida_logs_local`, `event_source='log_monitor'`, websvr01 접근 로그 감시 `d4394f56-...`(ERROR = 5xx 줄) | 녹화 사이(12-10 17:00 ~ 12-11 11:00 UTC) 0줄. 12-08 뒤 5만여 줄은 모두 녹화 중(F94-R, F87-R, F88-R) | /petition/api 요청의 5xx 가 cleanup 까지 이어짐 |
| 2. 어느 WAS 인가 | 같은 표, wassvr01 앱 로그 `d2063720-...`, wassvr02 앱 로그 `c97d51e4-...` | 녹화 사이 ERROR 0줄(둘 다 12-10 부터 전달 확인) | 두 WAS 모두 'database access failed' ERROR, 원인 줄이 192.168.131.31:5432 연결 거부(맞는 포트, 인증 FATAL 아님) |
| 3. DB 서버에 무엇이 있나 | `process_snapshot`, dbsvr01(`ef2e9ef9-...`), name postgres | 표본마다 약 16, 주 프로세스(ppid 1) pid 하나(478944, F87-R cleanup 재시작 뒤) | 재시작 뒤 cleanup 까지 postgres 가 없다. cleanup 뒤 새 pid |
| 4. 듣는 쪽 | VictoriaMetrics `sms.netstat.listen_count{host_target_id=dbsvr01}`, `host_connections`(host_name 192.168.131.31, local_port 5432) | listen_count 6시간 361표본 모두 7. 5432 들어온 ESTABLISHED 연결 WAS 주소마다 5 ~ 6(2시간 240표본) | listen_count 가 녹화 앞 구간보다 줄고 cleanup 뒤 돌아옴. 5432 에 이어지는 연결 없음 |
| 5. 왜 PostgreSQL 이 없나 | dbsvr01 syslog 감시 `4127c038-...`(ERROR), PostgreSQL 로그 감시 `0fb375aa-...`(FATAL) | syslog 14일 ERROR 560(fwupd 'failed to add device' 536, update-notifier 'failed at package install' 24, postgresql 줄 없음). PostgreSQL 로그 감시는 12-11 01:17 KST F87-R 녹화에서 처음 전달(FATAL 21,212줄, 'SSL encryption' 과 'no encryption' 두 꼴 = 서버 TLS 켜짐) | syslog 에 postgresql@16-main 시작 실패 systemd 줄. PostgreSQL 로그에 재시작의 'terminating connection due to administrator command' 와 개인 키 /etc/postgresql/16/main/server.key 를 읽지 못했다는 FATAL |
| 6. 누가 무엇을 바꿨나 | dbsvr01 auth.log 감시 `fb2b26aa-...`(WARN, 'COMMAND=') | 14일 sudo COMMAND 줄: 운영자의 `systemctl status postgresql@16-main --no-pager` 71, `tail -n N .../postgresql-16-main.log` 71, psql 조회와 표본 COPY 몇 줄, F87-R 녹화의 pg_hba 변경 줄. openssl, postgresql.conf 를 바꾼 줄 없음 | 운영자 sysop 의 `openssl req -x509 ... -keyout /etc/postgresql/16/main/server.key -out .../server.crt`, `cp -p .../postgresql.conf .../postgresql.conf.bak`, `sed -i -e s|...snakeoil.pem|...server.crt| -e s|...snakeoil.key|...server.key| ...`, `systemctl restart postgresql@16-main`, `systemctl status ...` |
| 7. 다른 원인 배제 | VM `sms.cpu.utilization`, `sms.memory.*`, `sms.file_system.utilization{/pgdata}`, `sms.server.icmp_status`(dbsvr01), syslog 감시의 OOM 패턴, 두 WAS 와 websvr01 auth.log 감시 | dbsvr01 CPU 5분 평균 361표본 13.7 ~ 28.4%(중앙 22.5%. 오후 창 값이고 녹화 시각에 따라 다르다: 첫 녹화의 아침 평시는 이보다 훨씬 낮았다, 검증 보고서 `~/dev/testbed-ops/verifications/2026-12-12-0956-F98-R-run-fcaa01c8.md` 3단계 7), /pgdata 9.0%, ICMP 361표본 모두 1, syslog 감시 OOM 줄 14일 0 | 메모리 바닥나지 않음, OOM 줄 없음(F80-P 아님), ICMP 와 SMS 보고 이어짐(망, 서버 단절 아님), 두 WAS, websvr01 변경 줄 없음(F84-R 아님), 실패가 인증 FATAL 이 아니라 TCP 거부(F87-R, F89-R 아님). CPU 는 PostgreSQL 이 없어 내려갈 수 있다 |

조회 예:
```
-- 1, 2 녹화 사이 0줄 (시간별)
SELECT toStartOfHour(timestamp) h, countIf(target_id='d4394f56-01ae-48fe-a0e5-25d6c308db36') web5xx,
  countIf(target_id='c97d51e4-d004-407c-bc55-31b3aaf45c92' AND severity_text='ERROR') w2err,
  countIf(target_id='d2063720-6a36-4452-b3d5-64a2d2167207' AND severity_text='ERROR') w1err,
  countIf(target_id='0fb375aa-e758-4101-a680-6cfb43b719a1') pgfatal
FROM lucida.lucida_logs_local WHERE timestamp_date >= '2026-12-10' AND timestamp >= '2026-12-10 12:00:00' AND target_id IN (...) GROUP BY h
→ 12-10 12시 41291/16593/27275/0, 16시 10632/10086/62/21212, 17시 0/0/0/0, (그 사이 행 없음), 12-11 11시 F88-R 녹화 시작
-- 3 postgres 프로세스
SELECT toStartOfHour(ts) h, uniqExact(ts), count()/uniqExact(ts), uniqExactIf(pid, ppid=1), anyIf(pid,ppid=1)
FROM lucida.process_snapshot WHERE ts > now() - INTERVAL 3 HOUR AND target_id='ef2e9ef9-...' AND name='postgres' GROUP BY h
→ 시간마다 60표본, 표본당 16.2 ~ 16.5, 주 프로세스 478944 하나
-- 4 5432 연결
SELECT remote_addr, min(c), quantile(0.5)(c), max(c), count() FROM (SELECT timestamp, remote_addr, count() c FROM lucida.host_connections
 WHERE timestamp > now() - INTERVAL 2 HOUR AND host_name='192.168.131.31' AND direction='in' AND local_port=5432 AND state='ESTABLISHED' GROUP BY 1,2) GROUP BY 1
→ 192.168.131.21 5 5 6 240 / 192.168.131.22 5 5 8 240
-- 5 syslog 감시 14일
SELECT substring(replaceRegexpAll(body,'[0-9]+','N'),1,140) b, count() FROM lucida.lucida_logs_local WHERE timestamp_date >= today()-14
 AND target_id='4127c038-fb5f-424d-8749-43b15cf6125c' GROUP BY 1 ORDER BY 2 DESC
-- 4, 7 VictoriaMetrics (q119-vm 길, 2026-12-11 02:00 ~ 08:00 UTC, 60초 간격)
avg_over_time(sms.cpu.utilization{host_target_id="ef2e9ef9-..."}[5m]) → 13.74 / 22.49 / 28.42
sms.netstat.listen_count{host_target_id="ef2e9ef9-..."} → 7 / 7 / 7
sms.server.icmp_status{target_id="ef2e9ef9-..."} → 1 / 1 / 1
sms.file_system.utilization{target_id="4cde88d8-..."}(/pgdata) → 8.96 / 8.97 / 8.97
```

핵심 증거가 표본 데이터가 아니다: 로그 감시는 패턴에 맞는 줄 전수, 프로세스와 연결은 60초, 30초 전체 표본, 지표는 서버 단위다. 트레이스, APM, DPM 은 이 도메인에 없다.

## 8. 감별

### 8-1. 같은 증상의 다른 원인과 가르기

| 비교 | 공통 | 가르는 관측 |
|---|---|---|
| F80-P(같은 S, dbsvr01 커널 OOM 이 PostgreSQL 을 죽임) | dbsvr01 의 postgres 가 사라지고 유닛이 실패로 남아 두 WAS 모두 연결 거부, 포털 5xx | F80-P 는 메모리 급등, syslog 감시 OOM 줄('Out of memory', 'oom-kill'), 큰 python3 작업 프로세스, 운영자 변경 줄 없음. F98-R 은 메모리 멀쩡, OOM 줄 없음, dbsvr01 auth.log 에 openssl, sed, restart 줄, PostgreSQL 로그에 개인 키 FATAL |
| F84-R(같은 S, 두 WAS petition.xml 을 5433 으로 배포) | 두 WAS 의 DB 연결이 바로 거부, 포털 503, 500 | F84-R 은 원인 줄이 ':5433 refused', 운영자 줄이 두 WAS, dbsvr01 의 postgres 와 listen 그대로. F98-R 은 ':5432 refused', 운영자 줄이 dbsvr01, postgres 없음 |
| F87-R(같은 S dbsvr01, 운영자 pg_hba.conf 변경과 restart) | dbsvr01 운영자 설정 변경과 restart 줄 | F87-R 은 PostgreSQL 이 다시 떠 wassvr01 은 정상, wassvr02 만 인증 단계 FATAL 'no pg_hba.conf entry'. F98-R 은 PostgreSQL 이 뜨지 못해 두 WAS 모두 TCP 거부 |
| F80-H(T, 운영자 systemctl stop) | 운영자의 PostgreSQL 유닛 줄, 두 WAS 즉시 거부 | F80-H 는 stop 줄이고 유닛 실패 줄과 FATAL 이 없다. F98-R 은 restart 줄 뒤 시작 실패 줄과 개인 키 FATAL |
| F89-R(T, 앱 계정 로그인 불가) | 운영자의 자격 증명 회전 작업 | F89-R 은 PostgreSQL 이 떠 있고 인증 단계 거절 'not permitted to log in'. F98-R 은 서버 쪽 TLS 자격 증명 교체가 서버 기동을 막아 TCP 거부 |

### 8-2. 정답지 감별(must_support, must_rule_out, contrast_with)

정답지 `scenario-metadata.json` F98-R 에 적었다. must_support 일곱(운영자 줄, postgres 사라짐과 새 pid, listen_count 와 5432 연결, syslog 유닛 실패 줄, PostgreSQL 개인 키 FATAL, 두 WAS ERROR 와 접근 로그 5xx, 자원과 도달성 멀쩡). must_rule_out 다섯: 자원 탓 아님(F80-P), WAS 설정 배포 아님(F84-R), 접속 규칙이나 계정 아님(F87-R, F89-R), 운영자가 일부러 멈춘 것 아님(F80-H 꼴), 망이나 서버 전체 장애 아님.

근거 칸 규칙(2026-12-09 사용자 결정) 점검: 숫자는 방향과 문턱으로만('녹화 앞 구간보다 준다', '이어진다'), 상태코드는 5xx, 순서는 '장애 시작 무렵', 'cleanup 까지' 만 쓰고 서버가 다른 로그 사이의 앞뒤를 정하지 않았다. 주입이 덜어 내는 자원(dbsvr01 CPU, 메모리, 연결 수)은 '포화되지 않는다, 바닥나지 않는다(내려갈 수 있다)' 로 썼다. 전달 실측이 적은 PostgreSQL 로그 감시는 '전달이 확인되면' 조건을 달고, 같은 원인을 보이는 syslog 감시와 auth.log 감시, 프로세스 표본을 함께 두었다. syslog 감시의 유닛 실패 줄 꼴은 실측이 없어 '첫 실행에서 줄 꼴을 확인' 을 달았다가, 첫 녹화(case-f98-r-v4-fcaa01c8)에서 꼴이 정해져 systemd 'Failed with result' 꼴과 'Failed to start' 꼴(pg_ctlcluster 'Error:' 줄이 함께 옴)로 고쳤다(장부 §6). 두 WAS 앱 로그 줄은 첫 녹화에서 전달 상한에 밀려 본문 시각 일부 구간이 빠져, must_support 6 의 '앱 로그 줄이 cleanup 까지 이어진다' 를 '받은 시각으로 이어지고 밀리면 본문 시각 일부 구간이 빠질 수 있다' 로 고쳤다(장부 §6). 119 에 없는 부하기 원천(도착률, 단계 결과)은 쓰지 않았다. 평시 잡음: dbsvr01 auth.log 의 운영자 systemctl status 줄(평시 71)과 syslog 의 다른 프로그램 failed 줄은 '내용이 근거' 로 좁혔다.

### 8-3. 미끼와 "운영자 변경 줄 = 정답" 지름길

러너 미끼(U7)는 웹 서버 설정 재적용과 WAS WAR 재배포라 WAS, 웹 쪽 운영자 줄과 재시작이 섞일 수 있다. 정답지에 이름이 나온 websvr01, wassvr01, wassvr02 는 같은 도메인 VM 미끼에서 빠진다(decoy-deployments.json relation_weights.on_path 0, path_scope mentioned). 정답은 운영자 줄이 있다는 것이 아니라 dbsvr01 의 인증서 교체가 PostgreSQL 기동을 막았다는 것이고, 가르는 근거는 postgres 가 없음, 유닛 시작 실패 줄, 개인 키 FATAL 이다. 평시에도 dbsvr01 에는 운영자의 systemctl status, 로그 읽기 sudo 줄이 있어 "DB 서버 운영자 줄이 있다" 만으로는 정답이 서지 않는다.

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유: DB 가 없다

- 평시 부하(새 평시, 77bb1be 뒤): baseline 저점 5 ~ 피크 30 rps, browse 저점 10 ~ 피크 60 rps, 합계 15 ~ 90 rps. 정적 첫 화면을 빼면 모두 DB 를 쓴다.
- PostgreSQL 이 다시 뜨지 못하면 5432 에 듣는 소켓이 없어 두 WAS 의 새 연결이 TCP 단계에서 바로 거부된다(RST, ms). 멈춤 단계가 열린 풀 연결을 모두 끊었으므로 풀에 쓸 연결이 없고, 요청마다 새 연결을 맺으려다 곧바로 예외가 나 503(신청, 처리 500)이 된다.
- websvr01 균형기는 연결 실패만 구성원을 빼고 응답한 5xx 는 빼지 않는다. 두 WAS 가 같은 꼴이라 어느 쪽으로 가도 실패한다. 피해 몫은 DB 를 쓰는 요청 거의 전부이고 부하 크기와 무관하다(새 평시 실패 요청 초당 약 15 ~ 90, 부하기 기준).
- "별도 작업이 CPU 를 쓴다" 꼴이 아니라 "프로세스가 죽는다(뜨지 못한다)" 꼴이라 테스트베드가 한가해도 피해가 난다.

### 9-2. 러너 필수 중단 조건(entry_status 0)과 웹 작업자

- entry_status 는 부하기의 마지막 민원 신청 상태다. 신청은 몇 ms 안에 500 이고, 0(응답 없음, 10초 시간 초과)이 되려면 요청이 10초 넘게 붙잡혀야 하는데 거부가 즉시다.
- 재시작 몇 초 동안: 멈춤(fast shutdown) 중 새 연결은 'the database system is shutting down' 으로 바로 끝나고, 시작 시도는 키를 읽는 단계에서 1초 안에 실패한다(§4 재현에서 restart 전체 약 1초). 열린 풀 연결에 걸린 요청은 멈춤이 연결을 끊어 바로 오류가 난다. PgJDBC 연결, 로그인 상한 3초라 어떤 경우에도 10초에 닿지 않는다.
- 웹 작업자(mpm_event MaxRequestWorkers 150, WAS 응답 읽기 상한 300초, 지휘 메모 9): 실패 응답이 수 ms ~ 수십 ms 라 웹 동시 요청은 피크 90 rps × 0.05초 ≈ 4.5 로 150 에 한참 못 미친다. 응답 없음 꼴이 아니어서 작업자가 쌓이지 않는다. 구성원이 Err 가 되는 일도 없다(WAS 는 연결을 받고 응답한다).

### 9-3. 판정과 강도

- 강도: 계약 하나(옛 두 경로 → 새 쌍), 10분 유지(min_hold 10m, settle 60s, timeout 15m, max_injection_duration 20m). 강도 찾기 사다리 없음.
- 성공: `lookup_nonok_rate`(loadgen.read_step_status_rate, 접수번호 조회 단계, 쿠키 없는 공개 경로) ≥ 0.6, 3틱. 설계 예상 약 1.0.
- 배제: achieved_rps < 2.0(2틱), 중단: entry_status = 0(2틱), 회복: target_health 200, entry_status 200, lookup_nonok_rate < 0.1(2틱).
- 모의(scratchpad `f98/sim/sim_lookup.py`, 결과 `sim_lookup.out`, HTTP 요청 단위, 조회 초당 저점 6.0, 9시 17.2, 11시 25.2, 피크 36.0, 30초 창): 실패 몫 1.0(설계)과 비관 0.9 모두 임의의 연속 3틱이 0.6 이상일 확률 1.0000(3틱 최솟값 하위 1% 0.833 ~ 1.000). 평시 창 최댓값 저점 0.043, 피크 0.021 이라 문턱과 겹치지 않는다. 회복 문턱 0.1 도 평시 창 최댓값 위다. 모의는 평시의 튐(1분짜리 몰림)을 넣지 않았지만 피해 몫이 1.0 근처라 성공 쪽 영향이 없다.
- 신청 단계는 성공 조건에 쓰지 않는다(장애 중 로그인이 실패해 신청 수가 흔들린다, F87-R, F84-R 과 같은 이유).
- 녹화 시각: controller `start_not_before_kst` 05:00, `start_not_after_kst` 23:39 로 강제(F97-R 과 같은 창). 장애 구간이 01:10 통계 배치, 02:20 ~ 05:00 야간 보관 배치, 03:30 백업과 겹치면 그 작업이 PostgreSQL 이 없는 동안 실패해 원인 흔적이 섞인다. dbsvr01 의 30분 주기 표 통계 작업(pg-table-stats, `templates/db/pg-table-stats.timer:5` `*:05,35`)은 하루 내내 돌아 피할 수 없다: 장애 구간(약 12분)이 매시 5분, 35분을 지나면(약 40%) 그 작업도 PostgreSQL 이 없어 실패하고 syslog 감시에 그 실패 줄이 함께 올 수 있다(PostgreSQL 이 없어서 나는 결과, 평가 14a 권고 반영). 정답지는 postgresql@16-main 을 가리키는 줄만 근거로 쓴다. 23:39 + 20분 + 1분 = 24:00. 피해가 비율이라 그 밖의 시각은 어디든 선다(k6 시각 위상 약 37분 어긋남과 무관).
- 잠금: 이 변경은 DDL 이 아니라 잠금을 잡지 않는다(lock_timeout 문제 없음). 재시작의 fast shutdown 은 열린 트랜잭션을 끊고 기다리지 않는다.

### 9-4. 첫 실행 확인 항목 (첫 녹화 case-f98-r-v4-fcaa01c8 에서 확인, 2026-12-12)

첫 녹화 결과(검증 보고서 `~/dev/testbed-ops/verifications/2026-12-12-0956-F98-R-run-fcaa01c8.md` 4절): 1 ~ 4, 7, 8 은 설계대로 왔다. 3 의 줄 꼴은 systemd 'Failed with result' 줄과 'Failed to start postgresql@16-main.service' 줄이고 pg_ctlcluster 'Error:' 줄도 왔다. 5 는 아래 고친 대로 PostgreSQL 이 듣는 소켓이 셋이었다. 6 은 두 감시 모두 전달 상한에 밀려 건너뛰었다는 안내 줄과 함께 본문 시각 일부 구간이 빠졌다(설계 때 가정한 상한 값은 관측과 달랐다). 정답지 문장은 장부 §6 대로 고쳤다.

1. dbsvr01 auth.log 감시의 sudo 줄 꼴(openssl req 줄의 -keyout, -out 경로, sed 줄의 두 식, restart, status)과 cleanup 의 네 줄.
2. 운영자 restart 가 실패해도 세션이 이어져 run 이 성공하는지(run 은 백업이 있는지로 선다), 실제로 기동이 실패해 postgres 가 표본에서 사라지는지.
3. dbsvr01 syslog 감시(4127c038)에 postgresql@16-main 시작 실패 systemd 줄(Failed 를 담은 줄)이 오는지와 그 꼴, pg_ctlcluster 의 'Error:' 줄이 오는지. 30분 주기 표 통계 작업(pg-table-stats, *:05, *:35)의 실패 줄이 함께 오는지(PostgreSQL 이 없어서 나는 결과).
4. dbsvr01 PostgreSQL 로그 감시(0fb375aa)에 개인 키 FATAL 이 오는지와 OpenSSL 3.0.13 의 문구. 안 오면 정답지 accept 의 0fb375aa 와 must_support 5 를 사람이 다시 본다(원인 추적 길은 auth.log, syslog, 프로세스 표본으로도 이어진다).
5. listen_count 가 7 에서 얼마나 줄어드는지(설계 때는 PostgreSQL 이 localhost 와 업무 주소 둘로 듣는다고 보았으나 첫 녹화에서 셋이 함께 빠졌다. 주소는 SMS 가 나누지 않아 미확인), 연결 표본에 5432 연결이 남지 않는지.
6. 두 WAS 앱 로그 감시의 'database access failed' ERROR 와 원인 줄 문구(PgJDBC 'Connection to 192.168.131.31:5432 refused'), 분당 전달 상한으로 밀리는지(설계 때 가정한 상한 약 1,450줄은 관측과 달랐다. 상한에 밀리면 받은 시각이 본문 시각보다 늦어지고, 밀림이 커지면 건너뛰었다는 안내 줄과 함께 본문 시각 일부 구간의 줄이 빠질 수 있다).
7. 조회 비정상 비율이 장애 중 1.0 근처인지, 재시작 순간에 entry_status 0 이 없는지.
8. cleanup 뒤 postgresql.conf 가 설치 때 내용으로 돌아오고 server.key, server.crt, postgresql.conf.bak 이 없으며(state default) PostgreSQL 이 snakeoil 인증서로 다시 떠 두 풀이 다시 붙는지.

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(Open Build Service 2023-02-23, 공식 블로그 사후 보고)와 요소별 대응표, 기전 동일(인증서를 바꾼 변경이 서버 프로세스가 그 파일을 쓸 수 없게 남겨 서버가 다시 뜨지 못함, 사용자는 그동안 서비스를 못 씀). 원본과 다른 점 6개를 적음 (§2)
- [x] 장부 갱신(§4-1 행, §6 기록), 묶음 G+O(G 19 → 20, 14%), 정답 위치 DB 인스턴스 6 → 7(4%), 결제 경로 14(10%) 무관, 서비스 민원 22, 고른 이유, 20% 상한 아래, 단순 규칙 판정 통과 (§3)
- [x] 근본 원인 위치: dbsvr01 `/etc/postgresql/16/main/postgresql.conf` 108 ~ 113행(녹화 창 밖 읽기 확인 §13), `steps/db.sh:28`(pg_createcluster), 계약 vm_service_executor.py:646-652, 운영자 줄 :622-629 (§4)
- [x] 근본 원인의 흔적이 119 에서 조회됨: auth.log 감시의 운영자 줄 평시 꼴, syslog 감시 평시 꼴, PostgreSQL 로그 감시 전달 실측(12-11), postgres 프로세스 표본, listen_count 7, 5432 연결 (§7)
- [x] 핵심 증거가 표본 데이터(트레이스, APM)에만 있지 않다: 이 도메인은 트레이스, APM 이 없고 증거는 로그 감시 전수와 전체 표본 (§7)
- [x] 계기 흔적: auth.log 감시의 운영자 openssl, cp -p, sed, restart 줄. 인공 지연 없음. 서버가 뜨지 못하는 것은 PostgreSQL 자신의 기동 검사다 (§4, §7)
- [x] 정답이 관제 데이터로 낼 수 있는 결론(변경 줄, 유닛 실패 줄, 개인 키 FATAL, 프로세스 없음이 직접 말함), 코드 설계 결함 추론 불필요 (§5)
- [x] 정답지 세 칸이 원칙 6대로(근본 dbsvr01 TLS 설정, 계기 비움, 부분 두 WAS 와 websvr01) (§5)
- [x] 감지, 피해 판정, RCA 증거 각각 (§6)
- [x] 주입 도구가 데이터에 시나리오 id 를 남기지 않음: 운영자 줄의 값은 경로와 서버 이름뿐이고(CN=dbsvr01), 새 파일 이름 server.crt, server.key 는 PostgreSQL 기본 이름이다. 실행기 배관 줄은 첫 rsyslog 규칙이 거른다(S 흔적 표 §4-1). 동작 이름 certificate 는 데이터에 남지 않는다
- [x] 피해 계산(§9-1)과 필수 중단 조건 회피(§9-2), 모의(§9-3)

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

- S 는 파일 소유와 권한, 설정 파일 내용을 수집하지 않는다. 새 키가 root 0600 이라는 사실은 데이터 밖이고(beyond_data), 바뀐 설정은 운영자 sed 줄의 두 식으로만 보인다(편집기로 고쳤다면 남지 않는다).
- 이 판의 change-detect 는 프로세스 재시작을 변경으로 잡지 않고 프로세스가 사라진 것도 이벤트로 서는지 알 수 없다(제품 쪽 관찰). 원인은 프로세스 표본과 로그 감시 줄로 선다.
- 개인 키 FATAL 이 "설정 오류로 DB 기동 실패" 라는 범주로 이벤트화되는지는 제품 쪽 관찰이다.

## 12. 이번에 바꾼 공용 부분

- `vm_service_executor.py`: 새 동작 `certificate`(CERT_BODY, CERT_DIR, CERT_NAME, check_parameters 와 build_invocation 덧씌움)와 계약 `CONTRACTS["F98-R"]` 을 파일 끝 `if __name__` 앞에 더함. 기존 동작, 파라미터, 줄 위치는 그대로다(다른 시나리오 code_anchor 줄 범위 대조 §13).
- 실행기 계약 시험 `test_ready_profile_executors.py` `SmsVmExecutorTests.test_f98r_contract_swaps_the_db_certificate_with_an_unreadable_key_and_puts_it_back`: 계약 그대로 run(운영자 sudo 줄 다섯, 실제 openssl 이 키를 0600 으로 씀), 중복 run 거절, cleanup 네 줄, recovery, cleanup 네 경우(정상, 재부팅으로 가드 파일이 지워진 뒤, 운영자가 먼저 되돌린 뒤 가드 발동, 낡은 백업과 남은 키 파일), run 중 restart 실패, 가드 되돌리기, 운영자 세션 불가 때 root 되돌리기, 다른 경로, 다른 VM, 다른 파일 거절.
- 러너 코드 변경 없음(기존 관측 쿼리 재사용).

## 13. 접속 기록과 검사 기록

- **VM 읽기 접속(지휘 메모 7)**: 2026-12-11 20:26:12 ~ 20:26:15 KST, 러너 live-queue phase `paused`(녹화 창 밖), `when-outside-recording.sh` 감쌈, 104 → 66 경유 `sysop@192.168.133.31`(dbsvr01 관리 주소) ssh, sudo 없음, DB 접속 없음. 명령 전문: `grep -n -E '^[[:space:]]*#?[[:space:]]*ssl' /etc/postgresql/16/main/postgresql.conf | head -20; ls -l /etc/postgresql/16/main/; id postgres; command -v openssl; openssl version; ls -ld /etc/ssl/private; hostname -s; systemctl show -p Restart,Type postgresql@16-main`. 결과: 108행 `ssl = on`, 110행 `ssl_cert_file = '/etc/ssl/certs/ssl-cert-snakeoil.pem'`, 113행 `ssl_key_file = '/etc/ssl/private/ssl-cert-snakeoil.key'`(각 한 번), `/etc/postgresql/16/main/` 에 conf.d, environment, pg_ctl.conf, pg_hba.conf(postgres 0640), pg_ident.conf, postgresql.conf(postgres 0644, 30211 바이트), start.conf(server.crt, server.key 없음), `uid=109(postgres) gid=113(postgres) groups=113(postgres),112(ssl-cert)`, `/usr/bin/openssl`, `OpenSSL 3.0.13 30 Jan 2024`, `/etc/ssl/private` `drwx--x--- root ssl-cert`, `dbsvr01`, `Type=forking`, `Restart=no`. 이 접속은 운영자 sysop 로그인으로 dbsvr01 auth.log 에 남을 수 있다(sudo 줄은 없다). **어긋남 기록**: 12-11 공통 운영 메모 5번은 민원 VM 에 배포 스크립트 말고 ssh 하지 않는다고 정한다. 이 접속은 지시서 메모 7번(녹화 창 밖, 감싸기, 시트 기록)을 따른 것이지만 운영 메모 5번과 어긋난다. 한 번뿐이고 읽기만 했으며 그 뒤로는 접속하지 않았다.
- **code_anchor 대조**: 바꾼 파일에 걸린 다른 시나리오 code_anchor 17개를 HEAD 와 작업 트리에서 같은 줄 범위로 비교해 모두 같다(2026-12-11 20:36 KST).
- **로컬 재현**: §4-4(2026-12-11 20:26 KST, 104 docker `postgres:16` 이미지 f40a5645a21f, `--network none --memory 512m`).
- **postgresql-common 원문**: 2026-12-11 104 의 apt 캐시에서 `postgresql-common_238_all.deb` 를 scratchpad `pgc.WA6N/` 에 받아 `usr/bin/pg_createcluster:448-516` 을 읽음.
- **검사 5개**(2026-12-11, 모두 heavy.sh 감싸기, 녹화 창 밖 phase paused, completed): (1) `python3 -m unittest discover -s scripts/scenarios/tests -q` 1127건 OK(20:34 ~ 20:51 KST), (2) `bash scripts/scenarios/test-scenarios.sh` 통과, (3) `generate-manifests.py --check` 166 PASS, (4) `compile-plan.py --scenario f98-r-petition-sms-db-cert-swap-key-unreadable` 통과, (5) 러너 `uv run pytest tests -q` 853 passed, 건너뜀 없음(20:54 ~ 20:57 KST). 새 실행기 시험 하나만 먼저 돌린 것도 OK(20:24 KST, 14초).
