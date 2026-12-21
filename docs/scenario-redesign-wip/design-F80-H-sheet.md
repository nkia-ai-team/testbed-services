---
title: F80-H 설계 시트, 민원 포털 DB 서버에서 운영자가 점검 중 PostgreSQL 서비스를 실수로 멈춤
status: Draft
owner: project
last_reviewed: 2026-11-30
tags:
  - scenario
  - design
  - operator-change
  - civil-petition
summary: 민원 포털(civil-petition) DB 서버 db01 에서 운영자 sysop 이 점검 작업 중 로그인해 같은 서버의 다른 작업 유닛(표 통계 작업 pg-table-stats, 재구성의 가정)을 멈추려다 `sudo systemctl stop postgresql@16-main` 을 쳐 포털이 쓰는 유일한 PostgreSQL 서비스를 멈추고, 열린 연결이 관리자 명령으로 끝나고 5432 에 듣는 쪽이 없어 포털 거의 모든 요청이 몇 ms 안에 503, 500 이 되며, 약 10분 뒤 운영자가 다시 켜는 시나리오(GitLab.com 2024-09-03 재구성)의 설계 근거. 사용자와 정한 교체 카드 C12.
---

# F80-H 설계 시트

- id `F80-H`, slug `f80-h-petition-operator-stops-db-service`, 도메인 `civil-petition`(SMS + NMS 테스트베드)
- 사용자와 정한 카드: 교체 카드 C12 "운영자가 DB 서비스를 멈춤"(`~/dev/testbed-ops/v4/scenario-design/cards.md`, 지시 `brief-C12-db-stop.md`, 11-30 승인)
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드, 녹화 대기 큐에 추가(note: 새 테스트베드 첫 시나리오, 흔적 표 실측과 119 보강 뒤 녹화)
- 2026-12-09 새 평시(상주 부하 15~90 rps, db01 CPU 약 20~30%) 정정: §9-6. 재녹화 전 강도, 문턱, 시각 조건은 그대로, 평시 값과 근거 칸의 옛 평시 대조 문장만 고쳤다
- 주입 수단: 기존 실행기 `vm.service` 의 기존 동작 `stop` 에 첫 계약. 실행기 코드의 동작은 바꾸지 않았다(계약과 머리 설명만). 동반 부하 없음(상주 부하가 피해를 낸다)

## 1. 요약과 비유

민원 포털은 웹(web01), WAS 두 대(was01, was02), DB(db01) VM 이 라우터(rt-core01)로 이어진 전통 3계층이고 SMS 와 NMS 로만 관제된다. db01 의 PostgreSQL 16(유닛 `postgresql@16-main`)이 포털의 유일한 DB 다. 운영자 계정 sysop 은 평시에도 하루 몇 번 db01 에 로그인해 `sudo systemctl status postgresql@16-main` 과 PostgreSQL 로그 `sudo tail` 로 읽기만 하는 점검을 한다.

이번에는 점검 작업 중 운영자가 db01 의 작업 유닛 하나를 멈추려다 대상을 DB 유닛으로 적어 `sudo systemctl stop postgresql@16-main` 을 친다. 재구성은 원래 대상을 db01 에서 30분마다 실제로 도는 표 통계 작업 `pg-table-stats`(유닛 설명 'PostgreSQL table statistics snapshot', `templates/db/pg-table-stats.timer:5` `*:05,35`, 119 syslog 3일 144회 실행)로 가정한다. 의도는 데이터 밖이다. systemd 는 Ubuntu 유닛대로 fast 종료를 해 열린 연결(WAS 마다 풀 연결 약 5)을 'terminating connection due to administrator command' 로 끝내고, postmaster 가 끝나면 5432 에 듣는 쪽이 없어 새 연결은 커널이 TCP 재설정으로 바로 거부한다. 포털의 모든 API 가 DB 를 쓰므로 정적 첫 화면을 뺀 거의 모든 요청이 몇 ms 안에 503(신청과 담당자 처리는 500)이 된다. db01 서버 자체(핑, SMS 보고, 메모리, CPU)는 멀쩡하다. 약 10분 뒤 운영자가 알아채고 다시 로그인해 서비스를 켜면 몇 초 안에 돌아온다.

비유: 정비하러 들어간 사람이 옆 창고 전등을 끄려다 손에 익은 스위치를 눌러 매장 전체 전기를 내렸다. 건물(서버)은 멀쩡하고, 스위치를 내린 기록(출입 기록과 스위치 일지)이 남는다.

## 2. 원본 사례

- **GitLab.com, 2024-09-03**, 공개 운영 이슈 [production#18490](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/18490) "2024-09-03: GitLab.com is down" 과 사고 검토 [production#18491](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/18491) "Incident Review: GitLab.com is down"(심각도 1). 자료 문서 `ref-real-world-incidents.md` M22 에 이 시나리오에서 더했다(출처가 말한 사실만, 2026-11-30 웹 조사).
  - "GitLab.com was completely inaccessible for several minutes because the Postgres database cluster had been shut down." 영향 5:00~5:20 UTC(20분), 영향받은 고객과 요청 "All".
  - 다른 사고(production#18489)의 대응 통화 중 "The database was mistakenly shutdown": 실행된 명령은 `knife ssh "role:gprd-base-db-patroni-main-v14" "sudo service patroni stop"` 였고 "It should have been to `"role:gprd-base-db-patroni-main-v16"`"(새 v16 대기 클러스터를 멈추기로 한 참이었다).
  - "Customers trying to use the site would have seen 503 errors." 탐지 "Our observation metrics and alerts quickly showed that the service was shutdown", 복구 "It took us a few minutes to notice the mistake, and re-issue the command to start back the Patroni service in the v14 cluster". 개선: 확인과 동료 검토가 있는 도구로 `knife ssh` 를 바꾸기.

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | 사고 대응 통화 중 운영자가 다른 클러스터(v16)를 멈추려던 정지 명령을 운영 클러스터 역할(v14)에 보냄 | 점검 작업 중 운영자 sysop 이 db01 에 로그인해 같은 서버의 표 통계 작업 유닛 `pg-table-stats` 를 멈추려다(재구성의 가정, 데이터 밖) 대상을 `postgresql@16-main` 으로 적어 `sudo systemctl stop postgresql@16-main` 을 침 |
| 원인이 된 결함 | 운영 DB 서비스(Patroni, 그 아래 Postgres)를 멈춘 운영자 명령 | 같음: 운영 DB 서비스(PostgreSQL 유닛)를 멈춘 운영자 명령 |
| 전파 경로 | Postgres 클러스터가 내려감 → Postgres 에 기대는 GitLab.com 서비스 전부가 닿지 못함 | PostgreSQL 이 fast 종료로 열린 연결을 끝내고 내려감 → WAS 두 대가 DB 연결 거부 → 포털 API 전부 실패 |
| 사용자 증상 | 사이트 전체 사용 불가, 503 | 포털 로그인, 신청, 조회, 검색, 담당자 처리 503, 500(정적 첫 화면만 뜸) |
| 원인 쪽 상태 | DB 호스트는 살아 있고 서비스만 멈춤(다시 켜서 복구) | db01 은 살아 있고(ICMP, 보고) PostgreSQL 유닛만 멈춤 |
| 탐지된 경로 | 관측 지표와 경보가 서비스 멈춤을 바로 보여 줌, 통화 중 팀이 서비스 멈춤으로 파악 | 웹, WAS 접근 로그 5xx 와 앱 연결 거부 ERROR, db01 auth.log 와 syslog 의 운영자 sudo stop 줄과 유닛 정상 종료 줄, PostgreSQL 로그 FATAL, postgres 프로세스와 listen 수 사라짐 |
| 완화와 복구 | 실수를 알아채고 서비스를 다시 켬(20분) | 약 10분 뒤 운영자가 다시 로그인해 `sudo systemctl start postgresql@16-main`(cleanup) |

기전 확인: "운영자가 의도하지 않은 운영 DB 서비스에 정지 명령 → DB 서비스만 내려감 → 그 DB 를 쓰는 서비스 전부 실패 → 다시 켜서 복구" 고리가 같다. 다른 점은 셋이고 기전을 바꾸지 않는다. ① 원본은 여러 서버에 한 번에 명령을 보내는 도구(knife ssh, 역할 지정)였고 재구성은 운영자가 한 서버에 직접 로그인해 친다(이 테스트베드에는 DB 서버가 하나라 역할 지정 실수의 꼴을 그대로 만들 수 없다). 대상 착오의 꼴은 같다: 원본은 멈출 대상(v16 역할) 대신 운영 대상(v14 역할)을 적었고, 재구성은 같은 서버의 작업 유닛(pg-table-stats) 대신 운영 DB 유닛(postgresql@16-main)을 적는다. 명령 동작(멈춤) 자체는 둘 다 의도대로다. 원래 대상이 무엇이었는지는 둘 다 명령 줄에 없어 `beyond_data` 다. ② 원본은 Patroni(고가용 관리자)를 멈췄고 재구성은 PostgreSQL 유닛을 바로 멈춘다(둘 다 그 아래 Postgres 가 내려간다). ③ 원본은 20분, 재구성은 약 10분(실행기 min_hold, F80-P, F72-P 와 같은 길이).

## 3. 숫자 근거 (2026-11-30, `scenario-stats.py`, 정식 + 후보)

- 이번 실행에서 다른 점(공통 지시): 후보는 사용자와 정한 카드라 넓게 뽑기를 하지 않는다. 숫자는 상한 확인용이다.
- 서비스: 설계 GT0 결정 3 (다)와 S 결정 4(T 와 S 한 몫, v4 시작 뒤 생성분만 세어 1:1:1:1)로 민원 6 → 7(F72-P, F80-P, F72-H, F81-R, F82-R, F83-R 다음). `scenario-stats.py` 는 정답지 domain 으로 civil-petition 을 4 → 5, civil-petition-sms 를 2 로 센다(결정 4 의 한 몫과 'v4 시작 뒤' 구간은 모른다). 사용자가 이 두 테스트베드 카드를 정했으므로 서비스 균형으로 막지 않는다.
- 묶음(합계 124 → 125, 20% = 25): **P 14 → 15(12.0%)**, J 21(16.8%), D 17(13.6%), G 13, A 12 등. 주 묶음 P(운영 작업의 대상 착오), 보조 B(DB 프로세스가 멈춘 채 남음). 배정 근거는 장부 §6 기록(원본도 재구성도 명령 내용은 의도대로이고 적용 대상이 운영 DB 서비스였다, 설정값을 잘못 넣은 G 가 아니다). P 는 변경 계기 '예' 라 v4 세트의 변경 원인 몫을 올린다(카드 목적).
- 정답 위치: **DB 인스턴스 3 → 4(3.2%)**. 노드, 디스크(13, 10.5%)가 아니다: 멈춘 것과 되살릴 것이 db01 의 PostgreSQL 서비스이고 서버(커널, 망)는 바뀌지 않는다(메모리, CPU 는 오르지 않고 postgres 가 쓰던 만큼 내려간다, 12-09 새 평시에서는 CPU 가 눈에 띄게 내려간다, §9-6)(카드 지시 "정답 위치는 노드가 아니라 DB 서비스 쪽"). 민원 후보 여섯 가운데 다섯(F72-P, F80-P, F72-H, F82-R, F83-R)이 노드, 디스크라 그 몰림을 덜어 준다. 결제 경로 14/125(11.2%, 이 후보는 무관).
- 단순 규칙 적중률(`--candidate F80-H`): §3-1.
- ID: F80 사례군(서버 위 작업이 메모리를 다 써 DB 가 빠짐)의 **H**(같은 증상, 다른 원인, 카탈로그 §1). F80-P 와 겉 증상(PostgreSQL 이 멈춘 채 남음, 5432 즉시 거부, 포털 전면 5xx, DB 서버는 살아 있음)이 같고 원인이 운영자 명령이다. 원본도 다르다(F80-R GitHub 2026-09-20, F80-P Wikimedia 2017-07-28, F80-H GitLab.com 2024-09-03). 가르는 근거는 §8-1.
- 왜 이 후보인가: 사용자와 정한 교체 카드(11-30). 목적은 ① 변경 원인 몫 올리기 ② 정답 위치를 노드 한쪽에서 서비스로 퍼뜨리기 ③ 겉 증상이 같은 F80-P, F83-R, F72-P 와 갈라 관제 AI 가 db01 의 운영자 줄, 유닛 종료 줄, 메모리와 보고를 읽어야만 맞히게 하기.

### 3-1. 단순 규칙 적중률

`python3 ~/.claude/skills/testbed-scenario-create/scripts/scenario-stats.py <WT> --candidate F80-H` 결과(2026-11-30): 판정 **보류**(v4 세트 18건 < 20건, 통과로 본다).

- 세트 구성(장부 묶음) 변경 원인 7/17(41.2%) → 8/18(44.4%), 하한 30% 위.
- 규칙 1, 2, 6: 적중률 17.6% → 16.7%, 정밀 100% 그대로(미끼와 함께 75.0%).
- 규칙 5: 적중률과 정밀 17.6% → 22.2%. 이 후보를 규칙 5 가 맞힌다(규칙 내용은 스크립트 안에만 있어 적지 않는다). 상한 75% 와 멀다.
- 규칙 3, 4: 0 그대로.
- 정식 + 후보 숫자(추가 뒤): P 15(12%), B 7, DB 인스턴스 4(3%), 노드, 디스크 13(10%), 결제 경로 14(11%), civil-petition 5, civil-petition-sms 2(합 125).

## 4. 인과 사슬 (코드와 인프라 위치)

1. 계기(db01): 실행기(opsjob, 상시 관리 연결 192.168.127.41)가 운영자 홈과 유닛 활성을 확인하고 U8 가드(표지 `/var/lib/opsjobs/svc-postgresql.stopped` 가 남아 있으면 유닛 시작)를 먼저 건 뒤, 러너가 운영자 단말 주소(192.168.127.5 로 SNAT)에서 운영자 sysop 의 ssh 세션(키, pty)을 열어 `sudo systemctl stop postgresql@16-main` 을 친다(`scripts/scenarios/profiles/vm_service_executor.py:46-49` CONTRACTS["F80-H"], `:160` op_apply_script stop). 운영자 줄은 실행기 계정이 아니라 rsyslog 첫 규칙에 걸리지 않고 119 로 간다(설계 §6-2).
2. systemd: 유닛 `postgresql@16-main`(`civil-petition/deploy/steps/db.sh:32`, Ubuntu 패키지 유닛 그대로)의 ExecStop 은 `pg_ctlcluster --skip-systemctl-redirect -m fast %i stop` 이다. fast 종료는 진행 중 트랜잭션을 되돌리고 모든 백엔드를 끝낸다. 실측(2026-11-25 12:56:02 UTC, 같은 db01 의 운영자 `sudo systemctl restart postgresql@16-main`, T4 기간): syslog 'Stopping postgresql@16-main.service' 12:56:02.145, 'Deactivated successfully', 'Stopped ...', 'Consumed 4h 42min ... CPU time, 7.1G memory peak' 12:56:02.711(0.57초), 이어 'Starting', 'Started' 12:56:05.094(2.4초).
3. PostgreSQL: 백엔드마다 'FATAL: terminating connection due to administrator command' 를 서버 로그(`templates/db/logging.conf:7-8`, stderr → `/var/log/postgresql/postgresql-16-main.log`)에 남기고, 종료 중(약 0.6초) 연결 시도가 있으면 'FATAL: the database system is shutting down' 도 남을 수 있다. 같은 실측에서 PostgreSQL 로그 감시(`log-monitors.json:74-78`, FATAL 패턴)가 petition_app 백엔드 10줄('terminating connection ...')과 2줄('shutting down')을 약 60초 뒤(12:57:02) 119 에 실었다.
4. 듣기 사라짐: postmaster 가 끝나면 `listen.conf:2-3` 의 localhost 와 192.168.126.11:5432 에 듣는 소켓이 없어 커널이 새 SYN 에 RST 로 답한다(같은 서버에서 F80-P 의 S 판이 같은 꼴로 'Connection ... refused' 를 냈다, 11-27 dbsvr01).
5. 앱 쪽: JDBC 주소 db01 업무 주소 192.168.126.11:5432(`civil-petition/deploy/render.py:450`). 풀 `civil-petition/deploy/templates/was/petition-context.xml:9-15`(minIdle 5, maxActive 40, maxWait 3초, testOnBorrow, validationInterval 30초, PgJDBC connectTimeout 3초, loginTimeout 3초). 멈춤 순간 쓰이던 풀 연결은 'terminating connection due to administrator command' 오류로 끝나고, 그 뒤 빌리는 연결은 검증이 바로 실패해 새 연결을 맺으려다 'Connection refused'(즉시). 읽기 경로 `ApiExceptionHandler.java:23-26`(DataAccessException → ERROR 'database access failed' 와 503), 신청과 담당자 처리 `PetitionRepository.java:29`(@Transactional, 500). 11-25 restart 실측에서 was01, was02 앱 로그 ERROR 'database access failed: org.postgresql.util.PSQLException: FATAL: terminating connection due to administrator command' 가 2.4초 사이에 56줄, Tomcat 접근 로그 503 15줄이 들어왔다.
6. 웹: web01 Apache 균형기(`templates/web/petition-site.conf:16`)가 WAS 가 몇 ms 안에 돌려준 503, 500 을 그대로 돌려준다. 응답 상태로 WAS 를 빼지 않는다(F72-P 시트 §4 와 같은 설정).
7. 영향받지 않는 것: db01 의 커널, 메모리, CPU, 망, 디스크, 다른 서비스(SMS 에이전트, sshd, rsyslog). 라우터와 WAS, 웹 서버의 설정.
8. 곁가지(있을 수 있음): db01 의 표 통계 타이머 `pg-table-stats`(`*:05,35`, 30분)가 정지 구간(약 10분)에 걸리면(확률 약 1/3) 첫 읽기가 실패해 systemd 'pg-table-stats.service: ... Failed with result' 줄이 syslog 와 syslog 감시(ERROR, '[Ff]ailed')에 남는다. 멈춤 줄보다 뒤에 오는 결과 흔적이다. 러너의 75분 묵음 문턱에는 한 번 놓침으로 닿지 않는다.

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): db01 SMS 서버 대상 번호 `73343434-0302-468f-b738-643aec7ab84b`(정답지 target_kind `node`, `t.targets.json` 의 servers 행). F80-P, F83-R 과 같은 층위다(1회차 평가 권고 2). 이 도메인에는 DB 대상(DPM)이 없고, PostgreSQL 에 가장 가까운 119 대상은 db01 아래 PostgreSQL 로그 감시 대상 `17a5d386-4f83-42c2-9e05-e7eecbafeb74`(`t.targets.json` 의 sms.log_monitor 자식 `postgresql-db01`)라 원인 자리 대상으로 accept 에 둔다. 결함은 운영 DB 서비스를 멈춘 운영자 명령이고, 고쳐야(다시 켜야) 회복된다.
- 계기(`trigger_target_id`): 비움. 계기도 같은 곳(db01 의 PostgreSQL 유닛을 멈춘 명령)이다.
- 원칙 6: WAS 와 웹 서버는 오류를 크게 남기는 피해자이고, PostgreSQL 은 스스로 죽은 것이 아니라 명령으로 멈췄다. 원본도 "운영자가 의도하지 않은 운영 DB 클러스터를 멈춤" 을 원인으로 적었다(같은 층위).
- 정답 위치 배정 근거(카드 지시): 장부 §2-1 'DB 인스턴스'(DB 서버 하나 전체 = 그 DB 엔진 인스턴스). '노드, 디스크'(서버의 자원, 망)가 아닌 까닭: db01 의 메모리, CPU, 디스크, NIC, 커널은 평시 그대로이고 멈추고 되살린 대상이 PostgreSQL 유닛이다. 'DB 계정'(한 계정만 막힘)도 아니다(모든 연결이 거부).
- 채점: 입도 `node`(F80-P, F83-R 과 같음). accept: `db01`, db01 서버 대상 `73343434-0302-468f-b738-643aec7ab84b`, PostgreSQL 로그 감시 대상 `17a5d386-...`(원인 자리), db01 프로세스 대상 `57c91d56-a180-4991-8d46-02cb13afb50c`(postgres 사라짐), netstat 대상 `91b3f2aa-b537-47fc-ae62-3015fbf5f4c8`(listen 수), auth.log 감시 대상 `0f14cf70-f160-46e8-be14-f050ee3b4de9`(운영자 sudo 줄). 장부 정답 위치는 그대로 'DB 인스턴스' 다(정답지의 대상 번호는 관제 대상 단위, 장부의 정답 위치는 고장 난 부품의 역할이라 둘이 다를 수 있다). partial: db01 메모리 대상 `1acbd536-...`(F80-P, F83-R 처럼 메모리를 원인으로 본 답), was01, was02, web01 의 이름과 대상 번호(증상 서버만 본 답), rt-core01(F72-P 처럼 라우터 규칙으로 본 답).
- 채점 판별력 한계: accept 에 db01 서버 대상이 있어 '원인은 모르고 db01 만 짚은' 답도 입도 채점에서 만점이다(F80-P, F83-R 과 같은 한계). 원인 설명(운영자 stop 대 OOM 대 먹통)까지 가르려면 근거 설명을 보는 채점이 필요하다.
- 원칙 5: 정답 "db01 에서 운영자가 PostgreSQL 서비스를 멈췄다" 는 관제 데이터(auth.log 감시와 syslog 의 sudo stop 줄, 같은 초 유닛 정상 종료 줄, PostgreSQL 로그 FATAL, postgres 사라짐, WAS 연결 거부)로 낼 수 있다. 운영자가 무엇을 멈추려 했는지(재구성의 가정은 pg-table-stats)는 119 에 없어 `beyond_data` 로 옮겼다.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 기대(합격 조건 아님) |
|---|---|---|
| 감지(lucida-next) | 이 도메인에서 이벤트가 되는 것은 지표 이상(stream-anomaly)뿐이다(공통 지시의 119 사실). 후보: db01 `sms.netstat.listen_count`(롤업, 24시간 7 고정, 밴드 하한 6.99999 상한 7.00001, 11-30 조회), `sms.netstat.established_count`(롤업, 평시 16~20, 풀 연결 10개가 빠짐), web01, was01, was02 쪽 롤업(연결, CLOSE_WAIT 등, F72-P 흔적 표 꼴) | 이벤트, 이벤트 클러스터, 인시던트는 기대로만 적는다. 로그 감시 줄(WARN 운영자 sudo, FATAL, ERROR), syslog, 프로세스 사라짐은 이벤트가 되지 않는다(§11). 메모리와 CPU 는 오르지 않는다 |
| 피해 판정(러너) | 상주 부하(loadgen VM, domain civil-petition) 요약의 접수번호 조회 비정상 비율 ≥ 0.5, 3틱(§9-3) | 평시 약 0.01, 멈춘 동안 약 1.0 |
| RCA(합격 기준) | §7 의 SRE 길: 사용자 피해 줄 → WAS 연결 거부 줄 → db01 은 살아 있고 자원 평시 → postgres 와 listen 사라짐 → 운영자 sudo stop 줄과 유닛 정상 종료 줄 | 각 단계 평시 데이터가 119 에 있음을 조회로 확인(§7) |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

알람과 AI 설정과 상관없이 119 에 쌓인 데이터만으로 간다. 장애 때 모양은 모두 "시험 실행에서 확인"(흔적 표 실측 전)이고, 같은 db01 의 11-25 운영자 restart(2.4초 멈춤) 실측을 참고로 적는다. 평시 값은 2026-11-30 KST 조회(로그 감시는 날짜별 8일, 지표 24시간, 표본 1~24시간). 11-25, 11-26 은 T4 시험, 11-28 은 F72-H 실행이 있어 로그 감시 평시는 11-27, 11-29 로 적는다.

| 단계 | 질문 | 어느 표, 칸, 대상 번호 | 평시 값(119 실조회) | 장애 때 모양 |
|---|---|---|---|---|
| 1 | 사용자가 실패하나 | CH `lucida.lucida_logs_local`(`event_source='log_monitor'`), web01 접근 로그 감시 `d510390b-d2d3-4da4-9f1b-64af8cd16bdd`(패턴 `" 5[0-9][0-9] `), Tomcat 접근 로그 `69ebf84f-81c2-42f0-b45d-a49f93804e1f`(was01), `63de5bcc-f7cf-478b-ba1e-d9f044a70730`(was02) | 11-27, 11-29 세 감시 모두 0줄(시험 날만 수천 줄). 11-25 restart 2.4초 동안 web01 503 15줄, Tomcat 503 7, 8줄 | 시험 실행에서 확인. 기대: /petition/api 요청마다 503, 500 줄(초당 5~30) 약 10분 |
| 2 | 어디서 실패하나 | was01 앱 로그 `5aad9fbb-ec04-44b0-ba02-f81ced10af73`, was02 앱 로그 `e466fa3e-c26a-41a6-9c04-90e840b6df21`; CH `lucida.host_connections`(remote_port 5432) | 11-27, 11-29 ERROR 0줄, WARN 은 was02 2줄(밤 배치 느린 요청). 연결 표본: was01, was02 마다 java → 192.168.126.11 ESTABLISHED 가 1시간 120표본 모두, db01 쪽 postgres ← WAS 마다 5. 같은 앱의 'Connection refused' 줄 꼴은 11-25(T4) 와 11-27(S, F80-P 실행)에 감시로 실림을 확인 | 시험 실행에서 확인. 기대: 두 WAS 같은 때 'database access failed: ... FATAL: terminating connection due to administrator command'(멈춤 순간, 11-25 실측 꼴), 이어 'database access failed: java.net.ConnectException: Connection refused' 와 'Connection to 192.168.126.11:5432 refused' Exception 줄. WAS → 5432 연결이 표본에서 사라짐. 3초 느린 요청 WARN 은 거의 없음 |
| 3 | DB 서버가 죽었나, DB 만 없나 | VM `sms.server.icmp_status`, `sms.server.rtt`(db01 `73343434-...`), `sms.cpu.utilization`(`60579e7c-ac4f-41a0-a479-3cf25654fa28`) 표본 수, `sms.memory.utilization`(`1acbd536-3e3c-4425-a9cb-a8fbd91c0141`); NMS `nms.interface.if_oper_status`(rt-core01 ens21 `79a3ac72-fde1-400a-89ca-bcbf414a4b92`) | ICMP 24시간 내내 1(RTT 4.07~16.8ms), CPU 표본 1시간 60개, CPU 0.28~16.7%(중앙 0.74), 메모리 사용률 24시간 1.79~2.37%(7일 최대 4.94%)(옛 평시. 12-09 새 평시: CPU 20.4~29.9%(중앙 27.7), 메모리 사용률 1.03~1.68%, §9-6), ens21 if_oper_status 24시간 최소 1 | 시험 실행에서 확인. 기대: ICMP 1, 보고와 표본이 끊기지 않음, 재부팅 흔적 없음, CPU 와 메모리는 녹화 앞 구간(pre_window)보다 오르지 않음(postgres 가 빠진 만큼 내려갈 수 있음, 2026-12-09 녹화 관측) |
| 4 | DB 프로세스는 | CH `lucida.process_snapshot`(host_name 192.168.126.11, name postgres); VM `sms.netstat.listen_count`, `sms.netstat.established_count`(db01 netstat `91b3f2aa-b537-47fc-ae62-3015fbf5f4c8`); PostgreSQL 로그 감시 `17a5d386-4f83-42c2-9e05-e7eecbafeb74`(패턴 ERROR, FATAL\|PANIC, WARNING) | postgres 16개(1시간 표본 60회, pid 16, 최대 RSS 1,995 MiB)(옛 평시. 12-09 새 평시: 표본당 16~20개(평균 16.4), 1.7시간 pid 45개, 풀 다시 맺기와 병렬 작업자로 pid 가 바뀜, §9-6), listen_count 24시간 7 고정(밴드 7), established_count 16~20. PostgreSQL 로그 감시 30일 20줄 모두 11-25 시험 날(12:16:58 UTC 'terminating connection due to administrator command' 8줄, 12:56:02 restart 때 같은 줄 10과 'the database system is shutting down' 2) | 시험 실행에서 확인. 기대: postgres 가 표본에서 모두 사라짐(cleanup 까지), listen_count 가 7 에서 PostgreSQL 이 듣던 소켓 수만큼 줄고 established_count 가 풀 연결 10개만큼 줄어듦, PostgreSQL 로그 감시에 'terminating connection due to administrator command'(열린 연결 수만큼)가 약 60초 늦게 몰려 들어오고 'the database system is shutting down' 도 들어올 수 있음 |
| 5 | 왜 멈췄나(계기) | db01 auth.log 감시 `0f14cf70-f160-46e8-be14-f050ee3b4de9`(warnPattern `sudo:.*COMMAND`); CH `lucida.syslog_local`(hostname db01, app_name sshd, sudo, systemd) | auth.log 감시 WARN 하루 약 190~210줄(대부분 CRON 세션 줄), 그 가운데 sudo COMMAND 4~20줄, 'systemctl status postgresql@16-main' 2~9줄, stop 0줄(8일 중 restart 1줄은 11-25 12:56 시험). syslog: 운영자 로그인(Accepted publickey for sysop) 하루 3~9번, sudo COMMAND 6~20줄, 커널 OOM 줄 0, 부팅 줄 0. systemd 'Stopping'/'Stopped' 는 운영자 세션이 닫힐 때의 user@ 줄만, postgresql 유닛 줄은 11-25 restart 때뿐 | 시험 실행에서 확인. 기대: 'sudo: sysop : TTY=pts/N ; PWD=/home/sysop ; USER=root ; COMMAND=/usr/bin/systemctl stop postgresql@16-main' 이 auth.log 감시(WARN)와 syslog 에, 같은 초 systemd 'Stopping postgresql@16-main.service', 'Deactivated successfully', 'Stopped ...', 'Consumed ...' 이 syslog 에. 앞에 운영자 ssh 로그인. OOM 줄과 postgresql@16-main 유닛의 'Failed with result' 없음(정지 구간에 표 통계 작업이 돌면 그 유닛의 실패 줄은 결과로 남을 수 있다, §4 곁가지 8) |
| 6 | 어떻게 되살렸나 | 5 단계와 같은 표 | 위 | 시험 실행에서 확인. 기대: 약 10분 뒤 운영자 로그인과 'COMMAND=/usr/bin/systemctl start postgresql@16-main', 'Starting', 'Started postgresql@16-main.service', postgres 새 pid 16개(postmaster 포함), listen_count 7, WAS 오류 멈춤 |

조회 근거(모두 분할 칸과 시각 범위를 건 읽기 전용, 104 의 readonly=2 사본 `q.sh`):

```
-- 단계 1, 2, 4: T 로그 감시 줄 수(날짜별 8일)
SELECT toDate(timestamp,'Asia/Seoul') d, target_id, severity_text, count() FROM lucida.lucida_logs_local
WHERE timestamp_date >= today()-8 AND timestamp > now() - INTERVAL 8 DAY AND event_source='log_monitor'
  AND target_id IN ('d510390b-...','69ebf84f-...','63de5bcc-...','5aad9fbb-...','e466fa3e-...','17a5d386-...') GROUP BY 1,2,3
-- 참고 실측: 11-25 restart 때 모든 감시 줄
SELECT host_name, target_id, severity_text, min(timestamp), count(), any(substring(body,1,260)) FROM lucida.lucida_logs_local
WHERE timestamp_date = toDate('2026-11-25') AND timestamp > toDateTime64('2026-11-25 12:55:30',3)
  AND timestamp < toDateTime64('2026-11-25 13:00:00',3) AND event_source='log_monitor' GROUP BY 1,2,3
-- 단계 2: 연결 거부 줄 꼴(30일)
SELECT toDate(timestamp) d, host_name, replaceRegexpAll(substring(body,25,230),'[0-9]+','N') b, count() FROM lucida.lucida_logs_local
WHERE timestamp_date >= today()-30 AND timestamp > now() - INTERVAL 30 DAY AND event_source='log_monitor' AND body LIKE '%refused%' GROUP BY 1,2,3
-- 단계 5: db01 auth.log 감시의 sudo 줄(날짜별)
SELECT toDate(timestamp,'Asia/Seoul') d, severity_text, countIf(body LIKE '%COMMAND=%'),
  countIf(body LIKE '%COMMAND=/usr/bin/systemctl status postgresql%'),
  countIf(body LIKE '%COMMAND=/usr/bin/systemctl stop%' OR body LIKE '%COMMAND=/usr/bin/systemctl restart%'), count()
FROM lucida.lucida_logs_local WHERE timestamp_date >= today()-10 AND timestamp > now() - INTERVAL 10 DAY
  AND event_source='log_monitor' AND target_id='0f14cf70-f160-46e8-be14-f050ee3b4de9' GROUP BY 1,2
-- 단계 5, 6: syslog
SELECT toDate(received_at,'Asia/Seoul') d, app_name, replaceRegexpAll(substring(message,1,150),'[0-9]+','N') m, count() FROM lucida.syslog_local
WHERE received_at > now() - INTERVAL 10 DAY AND hostname='db01' AND (message LIKE '%postgresql%' OR app_name='sudo') GROUP BY d, app_name, m
SELECT toDate(received_at,'Asia/Seoul') d, countIf(app_name='sshd' AND message LIKE 'Accepted publickey for sysop%'),
  countIf(app_name='sudo' AND message LIKE '%COMMAND=%'), countIf(message LIKE '%Out of memory%' OR message LIKE '%oom-kill%'),
  countIf(message LIKE '%Linux version%'), count() FROM lucida.syslog_local WHERE received_at > now() - INTERVAL 8 DAY AND hostname='db01' GROUP BY d
-- 단계 2, 4: 표본
SELECT host_name, direction, process, state, remote_addr, count(), uniqExact(timestamp) FROM lucida.host_connections
WHERE timestamp > now() - INTERVAL 1 HOUR AND host_name IN ('192.168.125.11','192.168.125.12','192.168.126.11') AND (local_port=5432 OR remote_port=5432) GROUP BY 1,2,3,4,5
SELECT name, user, uniqExact(pid), uniqExact(ts), count(), round(max(mem_rss)/1048576) FROM lucida.process_snapshot
WHERE ts > now() - INTERVAL 1 HOUR AND host_name='192.168.126.11' AND name='postgres' GROUP BY 1,2
-- VictoriaMetrics: min_over_time / max_over_time(<지표>{host_name="192.168.126.11"}[24h]) 로 listen_count, established_count,
--   icmp_status, rtt, cpu.utilization, memory.utilization, sms.netstat.listen_count.bands, nms.interface.if_oper_status{target_id=ens21}
```

표본 데이터 여부: 1, 2, 4(PostgreSQL 로그), 5, 6 단계는 전수 원천(로그 감시 줄, syslog), 3, 4 단계는 1분 SMS 표본, 60초 프로세스 표본의 전체 목록, 30초 연결 표본이다. 트레이스, APM, DPM 은 이 도메인에 없다.

## 8. 관측 근거 요약과 감별

### 8-1. F80-P, F83-R, F72-P 와 가르기 (카드 지시 1, 관계 H)

| 관측 | F80-H(T db01, 운영자 stop) | F80-P(S dbsvr01, 커널 OOM 이 PostgreSQL 을 죽임) | F83-R(T db01, 메모리 바닥 먹통) | F72-P(T 라우터 규칙) |
|---|---|---|---|---|
| DB 서버 메모리 사용률 | 오르지 않음(postgres 몫만큼 내려갈 수 있음) | 표본 하나 사이에 약 1.4% → 약 74%(11-27 실행) | 약 4분 경사로 약 70% 뒤 공백 | 평시 그대로 |
| DB 서버 CPU(12-09 새 평시 약 20~30%) | postgres 몫만큼 크게 내려감 | PostgreSQL 이 죽은 뒤 내려감 | 공백(보고 끊김) | 평시 꼴 |
| 커널 OOM 줄, 유닛 실패 줄 | 없음(postgresql@16-main 유닛 기준. 정지 동안 돈 pg-table-stats 의 'exit-code' 실패 줄은 결과로 남을 수 있다) | 있음('Out of memory: Killed process (postgres)', 'Failed with result 'oom-kill'') | OOM 줄 기대 안 함 | 없음 |
| 운영자 줄 | db01 의 sudo `systemctl stop postgresql@16-main`(WARN) 과 운영자 로그인 | 없음(작업은 root, 운영자 줄 아님) | 없음(작업 유닛 시작 줄) | 라우터의 sudo `nft -f` |
| systemd 유닛 줄 | 'Stopping', 'Deactivated successfully', 'Stopped'(정상 종료) | 'A process of this unit has been killed by the OOM killer', 'Failed with result 'oom-kill'' | 부팅 뒤 'Started' | 없음 |
| PostgreSQL 로그 FATAL | 'terminating connection due to administrator command', 'shutting down' | 'in recovery mode', 'not yet accepting connections', 'shutting down' | 'the database system is starting up'(남을 수 있음) | 없음 |
| postgres 프로세스 | 사라져 cleanup 까지 없음 | 사라져 cleanup 까지 없음 | 공백 뒤 모든 pid 바뀜(postmaster 포함) | postmaster pid 그대로(새 평시에는 백엔드와 병렬 작업자 pid 는 평시에도 바뀐다) |
| DB 서버 보고, ICMP | 이어짐 | 이어짐 | 몇 분 끊김 | 이어짐 |
| WAS 오류 | 즉시 'Connection refused'(멈춤 순간 'administrator command') | 즉시 'Connection refused' | 3초 시간 초과 | 즉시 'Connection refused'(라우터 재설정) |
| 회복 | 운영자 `systemctl start` 줄 | 작업 멈춤과 PostgreSQL 시작 | 하이퍼바이저 리셋 | 운영자 `nft delete table` |

관계 H 의 근거: 겉 증상(PostgreSQL 이 멈춘 채 남아 5432 즉시 거부, 포털 전면 5xx, DB 서버 생존)이 F80-P 와 같고, 원인이 메모리를 다 쓴 작업이 아니라 운영자 명령이다. 둘을 가르는 것은 메모리 계열, 커널 OOM 줄, 유닛 종료 꼴(정상 종료 대 oom-kill 실패), 운영자 sudo 줄이다.

### 8-2. 정답지 감별

- must_support(정답지 7개): 운영자 sudo stop 줄(auth.log 감시와 syslog), 같은 초 유닛 정상 종료 줄(OOM, 실패 줄 없음), PostgreSQL 로그 FATAL(관리자 명령 종료, shutting down), postgres 사라짐과 listen 수 감소와 WAS → 5432 연결 사라짐, 두 WAS 연결 거부 ERROR, 접근 로그 5xx, db01 생존과 자원 급등 없음.
- must_rule_out(정답지 5개): 커널 OOM(메모리 급등과 OOM 줄 없음, 정상 종료 줄), DB 서버 다운이나 먹통(ICMP, 보고, 재부팅 흔적 없음, 3초 시간 초과 아님), 망 경로나 라우터 규칙(ens21 올라감, 라우터 설정 명령 없음, 거부 원천이 db01), WAS 배포나 설정(java pid 그대로, 24시간 was01, was02 각 pid 1), DB 과부하나 느린 질의(즉시 거부, CPU 안 오름).
- contrast_with: F80-P, F83-R, F72-P, F72-H(§8-1).
- 절대 문장 피하기(공통 일반 규칙 ③): '운영자 줄이 없다' 같은 말을 쓰지 않았다. db01 에는 평시에도 운영자 로그인과 sudo 줄(status, tail, psql, tar, install-host.sh, systemctl start pg-table-stats 등)이 날마다 있어, 가르는 말은 "postgresql@16-main 에 stop, restart 를 친 sudo 줄은 평시에 없다", "postgresql 유닛 종료 줄", "OOM 줄 없음" 으로 썼다. ICMP 는 '1 이 이어진다'(서버 생존)만 쓰고 라우터 핑은 쓰지 않았다(라우터 ICMP 짧은 거짓 DOWN 이 평시에 있다).
- 미끼와의 관계(카드 지시 5): §8-3.

### 8-3. 미끼 규정과 "db01 운영자 sudo 줄 = 정답" 지름길 (카드 지시 5)

- 장부와 원칙의 미끼: U7 평시 배포와 미끼 배포는 `vm.service` 그 자체를 무해한 값으로 부르는 `war_redeploy`(was, tomcat10 재시작)와 `config_reapply`(web, apache2 재시작) 둘이다(`operator_session.py` DECOYS, 설계 §6-2). **db01 대상 미끼는 없다**(`test_vm_targets_are_the_operator_decoys_of_the_inventory`: 미끼 대상은 was01, was02, web01). 평시 운영자 세션(30~90분 무작위, 서버 4대와 라우터 가운데 하나)은 db01 에서 `uptime`, `df`, `sudo systemctl status postgresql@16-main`, `sudo tail -n 20` PostgreSQL 로그만 친다(`operator_session.py:57-65`).
- 119 실측(10일): db01 auth.log 감시 sudo COMMAND 하루 4~20줄, 그 가운데 `systemctl status postgresql@16-main` 2~9줄, 나머지는 psql, tar, install-host.sh, `systemctl start pg-table-stats` 같은 설치와 점검 줄. postgresql@16-main 에 `stop` 0줄, `restart` 1줄(11-25 12:56 UTC, T4 기간의 운영자 restart).
- 그래서: "db01 에 운영자 sudo 줄이 있다" 만으로는 지름길이 되지 않는다(평시에 날마다 있고, 장애 근처에도 status, tail 줄이 우연히 낄 수 있다). 그러나 **"db01 에서 postgresql 유닛에 바뀜 동사(stop, restart)를 친 sudo 줄" 은 평시에 없고 이 시나리오에서만 생긴다.** 이것은 원인 흔적 그 자체라 막을 것이 아니지만, 앞으로 "DB 서버 운영자 stop/restart 줄 = 정답" 이라는 규칙이 데이터셋에서 정밀 100% 가 되는지는 사람이 정할 일이다(§13). 원칙 2 의 단순 규칙 적중률 띠가 이 꼴을 세는지는 스크립트 안 규칙이라 번호로만 §3-1 에 옮긴다.

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유: DB 프로세스가 멈춰 길이 막힌다

- 평시(근거 `~/dev/testbed-ops/v4/agent-out/APT2-facts/`): 평균 약 28 rps(한가할 때 5, 바쁠 때 30), 피크 p95 약 8ms, db01 CPU 약 1%(옛 평시, 12-09 이전. 새 평시 합계 15~90 rps, db01 CPU 약 20~30% 로 다시 계산한 것은 §9-6).
- 부하기의 모든 요청은 `/petition/api/...` 이고 모든 경로가 DB 를 쓴다. 피해는 "자원 경쟁으로 느려짐"(앞선 막힌 카드의 함정)이 아니라 **DB 프로세스가 멈춤**에서 난다: 공통 지시의 넷 가운데 "프로세스가 죽는다(멈춘다)" 와 "길이 막힌다" 다. PostgreSQL 이 내려가면 정적 첫 화면을 뺀 요청이 100% 실패한다. CPU 계산과 무관하다.
- 지속: min_hold 10분(주입부터) + 성공 3틱(45초) 뒤 cleanup, 다시 켜면 약 2.4초 안에 연결을 받는다(11-25 실측). 사용자 피해 약 10.5~11분. 원본은 20분.
- 피해 건수: 멈춘 동안 들어오는 요청 수 = rps × 약 650초. 저점 5 rps 약 3,200건, 평균 28 rps 약 18,000건, 피크 30 rps 약 19,500건(옛 평시. 새 평시는 저점 15 rps 약 9,800건, 피크 90 rps 약 58,500건, §9-6). 그 가운데 로그인이 필요한 여정(신청 8%, 내 민원 25%, 담당자 처리 11%)은 재로그인이 실패한 뒤 요청 자체가 사라질 수 있어 실제 5xx 줄 수는 이보다 적을 수 있다(F72-P 시트 §9-4).
- 문턱: 설계 §6-3 피해 판정 "사용자 비정상 비율 5% 이상 2분 지속" 에 대해 약 100% 가 약 10분. 감시 패턴에 걸리는 피해 줄은 웹 접근 로그 5xx, Tomcat 접근 로그 5xx, 앱 ERROR 와 `Exception` 줄이다. 3초 이상 느린 요청 WARN 은 거의 생기지 않는다(빨리 실패한다).
- 3초 설정과의 관계: 연결이 TCP 재설정으로 바로 거부되고 열린 연결은 서버가 끝내므로 앱 DB 기다림 상한 3초(PgJDBC connectTimeout, loginTimeout, 풀 maxWait)에 닿지 않는다. 3초 설정이 적용 전이어도(10초) 결과는 같다. 그래도 첫 실행 확인 항목에 "3초 설정 적용 여부"를 기록한다(공통 지시).
- 한가한 시간: 피해는 부하와 상관없이 난다(저점 5 rps 에서도 조회 30초 창마다 27건 이상 모두 실패, §9-4 모의). 녹화 시각 제한은 피해가 아니라 밤 작업 회피 때문이다(§9-3).

### 9-2. 러너 필수 중단 조건(entry_status 0)에 걸리지 않는 이유

- entry_status 는 상주 부하의 마지막 신청 응답 상태다. 0 은 10초 안에 응답이 없을 때다.
- 멈춤 순간: fast 종료는 백엔드에 SIGTERM 을 보내 진행 중 질의를 바로 끝낸다(11-25 실측에서 Stopping 부터 Stopped 까지 0.57초, 그 사이 들어온 요청은 'shutting down' FATAL 로 즉시 실패, WAS 오류 줄이 같은 초에 찍힘). 붙잡히는 요청이 없다.
- 멈춘 뒤: 5432 에 듣는 쪽이 없어 RST 로 바로 거부, 앱이 몇 ms 안에 500(신청)을 돌려준다. 장애 중 로그인이 실패해 신청 요청이 사라져도 모니터는 마지막 값(500)을 그대로 싣는다.
- 모의(`/home/sjbang/tmp/claude-1008/-home-sjbang-dev-lucida-next/ee261603-595a-4ca8-a253-3a4bd5d2bb18/scratchpad/c12/c12_abort_sim.py`, f72p_lookup_sim.py 와 같은 꼴: 도착률 고정, VU 40 순환, 부하기 여정 비중표, 재로그인 실패로 로그인 상태 소실, 15초 틱마다 마지막 신청 상태): 멈춤 직후 HANG 초 동안 들어온 요청이 HANG 끝까지 붙잡힌다는 나쁜 가정을 둔 갈래까지 400회씩.

| HANG(초) | 5 rps | 10 rps | 19 rps | 30 rps |
|---|---|---|---|---|
| 0.6(실측 꼴) | 0 틱 0, 2틱 연속 0 | 0, 0 | 0, 0 | 0, 0 |
| 3.0 | 0, 0 | 0, 0 | 0, 0 | 0, 0 |
| 9.0 | 0, 0 | 0, 0 | 0, 0 | 0, 0 |
| 12.0(10초를 넘는 가정) | 0 틱 1/400, 2틱 연속 0 | 0, 0 | 0, 0 | 0, 0 |

  2틱 연속 0 은 모든 갈래에서 0/400 이다. 0 이 나는 길은 웹 서버나 라우터 상향이 죽었을 때뿐이고 이 주입은 그것을 건드리지 않는다.

### 9-3. 판정과 강도

- 강도: 하나로 고정(`approved-fixed-f80-h`): host 192.168.127.41, node db01, unit postgresql@16-main, action stop(나머지 칸 '-'). 사다리가 없다: 멈춤은 켜고 끄는 것이라 세기가 없다. 동반 부하 없음: 저점(5 rps)에서도 조회가 30초 창마다 27건 넘게 실려 판정이 선다.
- success: 상주 부하(domain civil-petition) 접수번호 조회 비정상 비율 ≥ 0.5, 3틱(45초). min_hold 10m, settle 60s, level timeout 15m, max_injection_duration 20m(가드 기한 30분). 신청 단계 비율은 쓰지 않는다(F72-P 평가 지적: 장애 중 로그인 상태가 풀려 신청이 사라진다).
- must_rule_out: achieved_rps < 2.0(부하가 끊겼을 때만).
- abort: entry_status = 0, 2틱(compile-plan 필수, §9-2).
- recovery: target_health 200, entry_status 200(로그인이 풀렸던 가상 사용자가 다시 로그인한 뒤의 첫 신청), 조회 비정상 비율 < 0.1, 2틱, 10분. VM 도메인 회복 규칙(F72-P 가 compile-plan 에 더한 규칙)을 따른다.
- cleanup timeout 5m(운영자 세션 상한 300초 안에 start 한 줄, 실패하면 root 가 start).
- preflight: coordinator-clean, clean-window, baseline-traffic, target-health, vm-entry-health. 실행기 preflight(check): 운영자 홈 있음, postgresql@16-main 활성, 표지 없음(state default).
- 시각(예상): t0 운영자 로그인과 stop → t0 + 0.6초 유닛 멈춤, 첫 실패 → 약 60초 뒤 PostgreSQL 로그 감시 FATAL 도착 → 3틱 뒤 success → t0 + 10분 cleanup(운영자 start) → 2.4초 안에 연결 받음, 다음 요청부터 회복.
- 녹화 시각: db01 밤 작업(보관 배치 02:20~05:00, 논리 백업 `pg-backup.timer` 03:30 KST)을 피한다. 이 시간에 멈추면 배치와 백업이 실패해 원인 밖 흔적(배치 실패 줄)이 섞인다. 큐 note 에 적었다.
- 안전: 실행기 가드(U8)가 변경보다 먼저 걸리고, 기한(30분)이 되면 표지가 남아 있을 때 유닛을 띄운다. 운영자 세션이 실패하면 run 이 실패하고 실행기가 되돌린다. 멈춤이 디스크나 데이터를 바꾸지 않는다(fast 종료는 깨끗한 체크포인트로 끝난다).

### 9-4. 장애 중 로그인 상태 소실과 판정 신호

F72-P 시트 §9-4 와 같다(같은 앱, 같은 부하 스크립트, 같은 즉시 실패 꼴). 같은 모의를 이 카드에서 다시 돌린 결과(`/home/sjbang/tmp/claude-1008/-home-sjbang-dev-lucida-next/ee261603-595a-4ca8-a253-3a4bd5d2bb18/scratchpad/f72p_lookup_sim.py`, 장애 0~15분, 30초 창 30개 x 20회, 2026-11-30): 조회 0건 창은 5, 10, 19, 30 rps 모두 0개, 창당 조회 최소 27, 70, 143, 230건, 장애 중 비정상 비율 최소 1.00, 평시 창별 최대 0.055, 0.044, 0.031, 0.023. 문턱 0.5 는 넉넉히 가르고 회복 문턱은 0.1 이다.

- 119 부담: 실패 요청마다 감시 패턴에 걸리는 줄이 약 6줄(웹 접근 1, Tomcat 접근 1, 앱 ERROR 1, 스택의 Exception 줄 약 3)이라 약 10.5분에 약 1.9만~11.7만 줄(저점~피크, 옛 평시). 12-09 새 평시(15~90 rps)에서는 약 5.9만~35만 줄이다(§9-6). F72-P, F80-P 와 같은 양이다.

### 9-5. 첫 실행 확인 항목 (아직 실측 없음)

- 3초 설정 적용 여부(공통 지시). 이 시나리오는 즉시 거부라 결과에 영향이 없어야 한다.
- auth.log 감시에 운영자 sudo stop 줄이 WARN 으로 오는지, syslog 에 운영자 로그인, sudo 줄, systemd 'Stopping', 'Deactivated successfully', 'Stopped' 가 같은 초에 오는지(11-25 restart 꼴).
- PostgreSQL 로그 감시에 'terminating connection due to administrator command' 가 몇 줄 오는지(평시 풀 연결 WAS 마다 5, 그 순간 배치나 운영자 세션이 있으면 더). 'shutting down' 은 종료 0.6초 창의 연결 시도 수에 달려 들어올 수도, 없을 수도 있다.
- WAS 오류 문구: 멈춤 순간 'terminating connection due to administrator command', 그 뒤 'Connection refused'(java.net.ConnectException 이나 PSQLException 'Connection to 192.168.126.11:5432 refused'). 둘 다 정답지에 한 문구로 단정하지 않았다.
- db01 `sms.netstat.listen_count` 가 몇으로 내려가는지(localhost 가 IPv4, IPv6 둘이면 3개), 밴드 밖으로 나가 stream-anomaly 이벤트가 되는지(기대로만).
- 프로세스 표본(60초)이 postgres 사라짐을 담는지, 연결 표본(30초)에서 WAS → 5432 가 사라지는지.
- 정지 구간에 `pg-table-stats`(:05, :35)가 걸렸는지와 그 실패 줄(syslog 감시 ERROR)이 남는지(§4 곁가지).
- entry_status 0 틱이 있는지(기대 0).
- cleanup 의 운영자 start 줄과 'Started' 줄, 회복 시간(다음 요청부터 정상, 재로그인 뒤 신청 200).

### 9-6. 새 평시(2026-12-09, testbed-services 77bb1be)로 다시 계산 (재녹화 전)

조회: 119, 12-09 14:40 ~ 16:20 KST(VictoriaMetrics query_range `avg_over_time(...[5m])` step 300, CH `process_snapshot`, `host_connections`). 원자료와 조회 스크립트 `/home/sjbang/tmp/claude-1008/s/481730496879/scratchpad/fix02/`(baseline-summary.md, vmstat.py, baseline-vm.txt, mem-extra.txt, pg-rss.txt, pg-count.txt, conn.txt, hours.txt). 녹화본 case-f80-h-v4-103a4cc3 은 옛 평시에서 녹화됐고 손대지 않는다.

| 값 | 옛 평시(11-30) | 새 평시(12-09) | 이 시나리오에 주는 영향 |
|---|---|---|---|
| db01 CPU | 0.28~16.7%(중앙 0.74) | 20.4~29.9%(중앙 27.7, user 27.0, 1분 부하 약 1.1) | 멈춘 동안 CPU 가 postgres 몫만큼 눈에 띄게 내려간다(옛 평시에는 거의 안 보였다). 근거 칸은 이미 "오르지 않는다(내려갈 수 있다)" 꼴이라 그대로 맞다 |
| postgres 프로세스와 pid | 16개, pid 16 | 표본당 16~20(평균 16.4), 1.7시간 pid 45개 | "pid 그대로" 는 평시 사실이 아니다. 근거 칸의 "(평시 16개)" 를 "늘 있던 postmaster 를 포함해 모두 사라진다"로 바꿨다 |
| 5432 연결(WAS 주소별) | 5 | 약 5.1 | 같다. 멈춤 순간 'terminating connection due to administrator command' 는 열린 연결 수만큼(진행 중 구절 검색이 있으면 그 연결 포함) |
| listen_count, established | 7, 16~20 | 7, 19~20 | 같다 |
| 메모리 사용률 | 1.79~2.37% | 1.03~1.68%(db01 PostgreSQL 이 12-08 다시 떠 공유 버퍼가 아직 덜 참) | 영향 없음(근거는 "오르지 않는다") |
| 상주 부하 | baseline 5~30 rps | baseline 5~30 + browse 10~60 = 15~90 rps | 아래 |

- 피해: 연결 거부로 몇 ms 안에 실패하는 꼴은 그대로다. 멈춘 동안(약 650초) 실패 요청은 저점 약 9,800건, 피크 약 58,500건(옛 3,200~19,500). 즉시 실패라 웹 서버 작업자(기본 150)와 부하기 가상 사용자(시나리오당 150)에 닿지 않는다.
- 판정 신호: 접수번호 조회 초당 = 0.30R + 0.45B, 저점 약 6.0, 피크 36.0(옛 1.5~9.0, hours.txt). 30초 창 조회 최소 약 180건(옛 27건)이라 성공 조건과 회복 조건이 더 안정하다. 즉시 실패라 장애 중 비율은 1.00 으로 정해져 모의는 다시 돌리지 않았다.
- entry_status: 신청은 baseline 만 내고(5~30 rps 그대로), 실패는 몇 ms 라 §9-2 모의 그대로다. 멈춤 순간 진행 중이던 질의(구절 검색 약 0.1초 포함)는 fast 종료가 바로 끊는다.
- 녹화 시각: 피해가 부하와 무관해 밤 작업 회피만 남는다(그대로).
- 119 부담: 약 10.5분에 약 5.9만~35만 줄(옛 1.9만~11.7만). 재녹화 때 로그 감시 수집 지연과 119 ClickHouse 메모리를 본다.
- 회복: 운영자 start 뒤 PostgreSQL 은 몇 초 안에 연결을 받는다. 공유 버퍼가 비어 첫 몇 분 구절 검색이 파일 캐시(남아 있음)에서 다시 채운다. 회복 조건은 조회 비정상 비율이라 영향이 작다.
- 결론: 강도(action stop), preflight, 러너 문턱, 시각 조건은 바꾸지 않는다. 시트 평시 값, 근거 칸의 옛 평시 대조 문장(평균 초당 약 28건, postgres 16개, "CPU 평시 그대로"), design_notes 와 infra_anchor 를 고쳤다.

### 9-7. 녹화 082c9d07 관측으로 고친 근거 문장 (2026-12-11)

- 관측(녹화 case-f80-h-v4-082c9d07, 검증 `~/dev/testbed-ops/verifications/2026-12-10-1756-F80-H-run-082c9d07.md` 3단계 2번과 6절): 정지 구간(07:55:28 ~ 08:05:38 UTC) 안 08:05:01 UTC 에 표 통계 타이머(`*:05,35`)가 돌아 멈춘 PG 소켓에 붙지 못했다(`psql: error: connection to server on socket ... No such file or directory`). syslog(db01)에 `pg-table-stats.service: Failed with result 'exit-code'` 와 `Failed to start pg-table-stats.service` 가 남았고 syslog 감시(`66d5e86a`) ERROR 3줄이 들어왔다. postgresql@16-main 유닛의 실패 줄은 없었다. §4 곁가지 8 이 예상한 그대로다(정지 약 10분이 :05, :35 가운데 하나를 지날 확률 약 1/3).
- 고친 칸: 정답지 must_support 2, distinguishing_evidence(영문과 _ko), root_cause.mechanism 의 관측 도달 경로 ②, 이 시트 §7 단계 5 기대 칸과 §8-1 표. "유닛 실패 줄 없음" 을 "postgresql@16-main 유닛 자신의 실패 줄 없음, 정지 동안 돈 다른 작업 유닛(pg-table-stats 같은)의 실패 줄은 결과로 남을 수 있음" 으로 바꿨다. must_rule_out 1 의 "'Failed with result 'oom-kill'' 줄이 없다" 는 OOM 꼴만 가리키므로 그대로 맞다. 기록은 story_ko.design_notes 마지막 항목.

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(GitLab.com 2024-09-03, 두 링크)와 요소별 대응표가 있고 기전이 같다. 명령 도구(역할 지정 일괄 명령 대 직접 로그인), 멈춘 것(Patroni 대 PostgreSQL 유닛), 시간 차이를 적었다(§2) (원칙 1)
- [x] 분류 장부를 갱신했다(§4-1 행, §6 기록). 묶음 P 14 → 15(12.0%), 정답 위치 DB 인스턴스 3 → 4(3.2%), 결제 경로 14/125(11.2%, 무관), 민원 6 → 7. 어느 축도 20% 에 닿지 않고 단순 규칙 판정은 §3-1(§13 기록) (원칙 2)
- [x] 근본 원인 위치가 인프라 지점(db01 유닛 postgresql@16-main, Ubuntu 유닛 ExecStop fast, listen.conf)과 코드 위치(실행기 계약, 운영자 줄)로 확인됐다(§4) (G1)
- [x] 근본 원인의 흔적 자리가 119 실데이터에 있다: db01 auth.log 감시(평시 sudo 줄 날마다 수집, 11-25 restart 줄 실측), syslog(같은 실측의 systemd 유닛 줄), PostgreSQL 로그 감시(같은 실측의 FATAL 12줄), 프로세스 표본, netstat 롤업(§7) (원칙 3)
- [x] 핵심 증거가 표본 데이터에만 있지 않다: 로그 감시와 syslog 는 전수, SMS 지표와 60초 전체 프로세스 목록(§7) (원칙 3)
- [x] 계기의 흔적이 있다: 운영자 로그인과 sudo stop 줄, 같은 초 유닛 종료 줄. 인공 지연 없음 (원칙 4)
- [x] 정답이 관제 데이터로 낼 수 있는 결론이다(§5) (원칙 5)
- [x] 정답지 세 칸이 원칙 6대로 채워졌다(§5)
- [x] 감지, 피해 판정, RCA 증거가 각각 적혀 있다(§6) (원칙 7)
- [x] 주입 도구가 데이터에 시나리오 id 를 남기지 않는다: 운영자 줄은 `sudo systemctl stop postgresql@16-main` 뿐, 가드 작업 이름 `svc-postgresql`, 표지 `/var/lib/opsjobs/svc-postgresql.stopped`(119 로 안 감), 실행기 계정 줄은 rsyslog 첫 규칙이 거른다. compile-plan 으로 만든 실행기 입력(preflight, run, cleanup)에 F80, scenario id 가 없음을 확인 (원칙 8)
- [x] 부하 상한과 타임아웃 사슬(즉시 거부, 풀 3초, 부하기 10초, 웹 30초)을 넣은 피해 계산과 중단 모의가 있다(§9) (원칙 9)

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

공통 지시의 119 사실(11-25): 이 도메인에서 이벤트는 지표 이상(stream-anomaly)만 생기고, 로그 감시 줄(ERROR 포함), syslog, 가용성 DOWN 은 이벤트가 되지 않으며, 한 서버 안 여러 시리즈 지표(프로세스별)는 이상 판정하지 않는다.

| 근거 | 지금 | 보강하면 |
|---|---|---|
| db01 auth.log 감시의 운영자 sudo `systemctl stop` 줄(WARN) | 이벤트 안 됨 | 운영자 변경(서비스 멈춤, 재시작) 줄이 change 이벤트가 되면 원인과 시각이 바로 선다. 평시 status, tail 줄과 가르려면 동사(stop, restart, kill)로 가린다 |
| syslog 의 systemd 'Stopped postgresql@16-main.service' | 이벤트 안 됨(syslog 는 이벤트 원천 아님). S 문서 원칙 3 의 change-detect 행: 같은 이름 프로세스 재시작은 변경 원천에 없음 | 역할 서비스 유닛의 멈춤이 이벤트가 되면 "DB 서비스가 내려감" 이 선다 |
| PostgreSQL 로그 감시 FATAL(평시 0) | 이벤트 안 됨 | F80-P 시트 §11 과 같음 |
| postgres 프로세스 16개 사라짐 | 프로세스별 지표는 이상 판정 안 함, postgres 프로세스 감시 대상 없음 | 프로세스 모니터(켜진 알람 정책 '프로세스 모니터 상태')에 postgres 를 등록하면 DOWN 이 선다. 등록은 고객 설정이라 테스트베드 평시 속성으로 정할 일 |
| db01 `sms.netstat.listen_count`(롤업, 평시 7 고정, 밴드 있음) | 판정 대상. 이 시나리오에서 이벤트가 생길 가장 유력한 길 | 첫 실행에서 실제로 이벤트가 되는지 본다 |
| 두 WAS 앱 로그 ERROR 급증, 접근 로그 5xx 급증 | 이벤트 안 됨 | F72-P 시트 §11 과 같음 |

## 12. 이번에 바꾼 공용 부분 (지휘 세션 검토)

1. `vm_service_executor.py`: CONTRACTS 에 F80-H(첫 계약)와 머리 설명. 동작(stop, restart, config, war), 파라미터, 노드 프로그램은 그대로(기존 시험이 증거).
2. `registry/profiles.json` vm.service: live_supported true, parameter_contract allowed_scenarios [F80-H], scenario_parameters 같은 값, scenario_levels {}.
3. `generate-manifests.py` PROFILE_PREFLIGHTS 에 vm.service(host-placement-and-oob-recovery: 되돌림은 운영자나 root 가 관리 NIC 로 같은 유닛을 다시 켜는 것).
4. 시험: 개수 핀(카탈로그, ready, fixed, 후보 수)과 live 고정 목록, 끝 순서 시험, 노드 실행기 견본(`USED_NODE_SAMPLES` 로 vm.service 옮김), 라이브 프로파일 목록에 vm.service. 새 실행기 시험(`test_f80h_contract_stops_the_db_unit_through_the_operator_and_starts_it_back`)이 계약 그대로 run 의 운영자 줄, 표지, cleanup 의 운영자 start 줄, 운영자 세션이 못 했을 때 root 의 start 를 본다.
5. 러너 저장소 변경 없음(러너 시험 838 통과, 옆 저장소 교차 검사 포함).

## 13. 사람이 정할 것과 검사 기록

사람이 정할 것:

1. **"DB 서버 운영자 stop/restart 줄 = 정답" 지름길**(§8-3, 1회차 평가: db01 미끼는 사람이 정할 것으로 유지): db01 에는 평시 운영자 sudo 줄(status, tail, psql, tar, install-host.sh, systemctl start pg-table-stats 등)이 날마다 있어 "운영자 줄 = 정답" 은 지름길이 아니지만, postgresql 유닛에 바뀜 동사를 친 줄은 이 시나리오에만 있다. db01 쪽에 무해한 바뀜 미끼(예: 한가한 시간 `sudo systemctl reload postgresql@16-main`, 연결을 끊지 않음)를 U7 미끼 종류로 더할지. 이 설계는 막지 않고 올린다.
2. **채점 판별력**: accept 에 db01 서버 대상을 둬 'db01' 만 짚은 답도 만점이다(§5). F80-P, F83-R 과 같은 대상 번호로 가려지지 않는다. 근거 설명 채점을 둘지.
3. **녹화 시각**: 피해는 시각과 무관하나 db01 밤 작업(02:20~05:00, 03:30 백업)과 겹치면 배치, 백업 실패 줄이 섞인다. 큐 note 로만 있다(하네스 강제 수단 없음, F81-R, F82-R, F83-R 과 같은 공용 결정 거리).
4. (해소) 정답 대상 번호: 1회차 평가 권고 2 로 db01 서버 대상, 입도 node 로 바꿨다(F80-P, F83-R 과 같은 층위). 장부 정답 위치는 'DB 인스턴스' 그대로, PostgreSQL 로그 감시 대상은 accept 에 남김.

검사 기록(2026-11-30, 작업 트리 v4/civil-petition-scenarios, origin/main 01355e5 위, 커밋 안 함):

- (1회차 평가 권고 반영 뒤 다시 돌림, 결과 같음) `python3 -m unittest discover -s scripts/scenarios/tests -q`: 1053 통과(새 시험 하나 포함). 새 시험은 root 되돌리기(remove 의 stop 갈래)를 지운 변이에서 실패함을 확인.
- `bash scripts/scenarios/test-scenarios.sh`: 통과.
- `python3 scripts/scenarios/generate-manifests.py --check`: 150 통과.
- `python3 scripts/scenarios/compile-plan.py --scenario f80-h-petition-operator-stops-db-service`: 통과. 실행기 입력(preflight, run, cleanup)에 F80, scenario id 없음.
- `uv run pytest tests -q`(러너): 838 통과.
