# F80-Q 설계 시트: SMS 전용 민원 포털 DB 서버에서 운영자가 점검 중 PostgreSQL 서비스를 실수로 멈춤

> 상태: 후보(ready, stage candidate, 녹화 대기). 반복 20(2026-12-21 재개 실행 마지막, 지휘 세션 지시 'civil-petition-sms 쪽 2' 의 둘째).
> 정답지 `scripts/scenarios/registry/scenario-metadata.json` F80-Q, 진행 대본 `registry/controllers.json` F80-Q,
> 주입 계약 `scripts/scenarios/profiles/vm_service_executor.py:722-725`(CONTRACTS["F80-Q"]), 운영자 줄 `:160`(op_apply_script stop), `:176`(op_remove_script stop).
> 같은 장애의 T 판 [F80-H 설계 시트](design-F80-H-sheet.md)(정식, 녹화 case-f80-h-v4-103a4cc3, case-f80-h-v4-082c9d07)의 인과 사슬(§4), 중단 모의(§9-2), 새 평시 재계산(§9-6)을 그대로 쓴다. 이 시트는 S 에서 달라지는 것과 S 의 119 실측을 적는다.

## 1. 한 문단 요약과 비유

SMS 전용 민원 포털(civil-petition-sms)의 DB 서버(PostgreSQL 16, dbsvr01, 192.168.131.31)는 포털의 유일한 DB 다. 운영자 계정 sysop 은 평시에도 하루 몇 번 dbsvr01 에 로그인해 `sudo systemctl status postgresql@16-main` 과 PostgreSQL 로그 `sudo tail` 로 읽기만 하는 점검을 한다. 이번에는 점검 작업 중 운영자가 dbsvr01 의 작업 유닛 하나(재구성은 30분마다 도는 표 통계 작업 pg-table-stats 로 가정, 의도는 데이터 밖)를 멈추려다 `sudo systemctl stop postgresql@16-main` 을 친다. PostgreSQL 이 fast 종료로 열린 연결을 끝내고 내려가, 두 WAS(Tomcat, wassvr01 192.168.131.21, wassvr02 192.168.131.22)의 새 연결이 바로 거부되고 웹 서버(Apache, websvr01 192.168.131.11)가 포털 요청 거의 모두에 5xx 를 돌려준다. 약 10분 뒤 운영자가 다시 켠다. SMS + NMS 테스트베드의 F80-H 와 같은 명령, 같은 실행기 동작, 같은 인자다. 다른 것은 관제 범위다: S 는 syslog 를 보내지 않아 운영자 로그인과 systemd 의 유닛 멈춤 줄이 119 에 가지 않고, 원인 쪽 흔적은 auth.log 감시의 sudo 줄, PostgreSQL 로그 FATAL, 프로세스 표본과 listen 수다.

비유: F80-H 와 같다(옆 창고 전등을 끄려다 매장 전체 전기를 내림). 다만 이 건물에는 스위치 일지(syslog)가 밖으로 오지 않아, 누가 스위치를 눌렀는지는 출입 기록부의 서명(auth.log 의 sudo 줄)과 꺼진 전등(사라진 postgres 프로세스)으로만 안다.

## 2. 원본 사례

- **GitLab.com, 2024-09-03**, 공개 운영 이슈 [production#18490](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/18490) "2024-09-03: GitLab.com is down" 과 사고 검토 [production#18491](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/18491). 자료 문서 `docs/ref-real-world-incidents.md` M22 에 이미 있다(F80-H 가 2026-11-30 더함). 원문 사실은 F80-H 시트 §2 에 원문 문장 그대로 있다: "GitLab.com was completely inaccessible for several minutes because the Postgres database cluster had been shut down.", 실행된 명령 `knife ssh "role:gprd-base-db-patroni-main-v14" "sudo service patroni stop"` 와 "It should have been to `"role:gprd-base-db-patroni-main-v16"`", "Customers trying to use the site would have seen 503 errors.", "It took us a few minutes to notice the mistake, and re-issue the command to start back the Patroni service in the v14 cluster".
- 같은 원본을 쓴 기존 시나리오: F80-H(T, 정식, 같은 실행기 동작과 인자). 이 후보는 그 S 판이다. S 문서 `docs/spec-testbed-sms-only.md` §2-4 가 정한 "관제 범위만 다른 쌍"의 후보이고, 두 녹화가 쌍 조건을 다 지키면 장부 §3 에 1건으로 센다. F86-H 와 F86-P, F94-R 과 F94-P 가 같은 꼴의 앞선 쌍 후보다.

### 요소별 대응표

| 요소 | 원본(GitLab.com 2024-09-03) | 테스트베드 재구성(F80-Q) |
|---|---|---|
| 촉발 계기 | 사고 대응 통화 중 운영자가 다른 클러스터(v16)를 멈추려던 정지 명령을 운영 클러스터 역할(v14)에 보냄 | 점검 작업 중 운영자 sysop 이 dbsvr01 에 로그인해 같은 서버의 표 통계 작업 유닛 pg-table-stats 를 멈추려다(재구성의 가정, 데이터 밖) `sudo systemctl stop postgresql@16-main` 을 침 |
| 원인이 된 결함 | 운영 DB 서비스(Patroni, 그 아래 Postgres)를 멈춘 운영자 명령 | 같음: 운영 DB 서비스(PostgreSQL 유닛)를 멈춘 운영자 명령 |
| 전파 경로 | Postgres 클러스터가 내려감 → Postgres 에 기대는 서비스 전부가 닿지 못함 | PostgreSQL 이 fast 종료로 열린 연결을 끝내고 내려감 → WAS 두 대가 DB 연결 거부 → 포털 API 전부 실패 |
| 사용자 증상 | 사이트 전체 사용 불가, 503 | 포털 로그인, 신청, 조회, 검색, 담당자 처리 5xx(정적 첫 화면만 뜸) |
| 원인 쪽 상태 | DB 호스트는 살아 있고 서비스만 멈춤 | dbsvr01 은 살아 있고(ICMP, 보고) PostgreSQL 유닛만 멈춤 |
| 원본의 탐지 경로 | 관측 지표와 경보가 서비스 멈춤을 바로 보여 줌 | (재구성, S) 웹, WAS 접근 로그 5xx 와 앱 연결 거부 ERROR, dbsvr01 auth.log 감시의 운영자 sudo stop 줄, PostgreSQL 로그 FATAL, postgres 프로세스와 listen 수 사라짐. 운영자 로그인과 유닛 멈춤 줄은 119 에 없다 |
| 완화와 복구 | 실수를 알아채고 서비스를 다시 켬(20분) | 약 10분 뒤 운영자가 다시 로그인해 `sudo systemctl start postgresql@16-main`(cleanup) |

### 원본과 재구성의 차이(숨기지 않음)

F80-H 시트 §2 의 차이 셋(원본은 여러 서버에 한 번에 보내는 도구, 재구성은 한 서버 직접 로그인 / 원본은 Patroni, 재구성은 PostgreSQL 유닛 / 원본 20분, 재구성 약 10분)이 그대로 있다. 더해서:

4. 원본은 관측 지표와 경보가 바로 보여 주는 서비스다. S 는 SMS 만이고 syslog 를 보내지 않아 systemd 의 유닛 멈춤 줄과 운영자 ssh 로그인 줄이 관제 데이터에 없다. 원인은 auth.log 감시의 sudo 줄, PostgreSQL FATAL, 프로세스 표본으로만 드러난다(관제 범위가 좁은 고객사 꼴, 이 테스트베드의 목적).

## 3. 숫자 근거 (원칙 2)

`python3 ~/.claude/skills/testbed-scenario-create/scripts/scenario-stats.py <WT>`(2026-12-22 03시 KST, worktree origin/main 4aeaf43, 후보 넣기 전 정식 + 후보 146):

- 서비스: civil-petition 28(민원 T 와 S 한 몫), commerce 40, core-banking 39, food-delivery 39 → 민원이 가장 적다(지휘 세션 지시도 민원 S). 넣은 뒤 29.
- 묶음: A 13, B 7, C 6, D 19, E 6, F 5, G 22(15%), H 2, I 2, J 21, K 6, L 10, M 1, O 4, P 18, Q 4. 20% 상한에 닿은 묶음 없음. 이 후보 주 묶음 **P 18 → 19(12.9%)**, 보조 B(7, 4%). 배정 근거는 F80-H 와 같다(명령 내용은 의도대로이고 적용 대상이 운영 DB 서비스였다, 설정값을 잘못 넣은 G 가 아니다).
- 정답 위치: **DB 인스턴스 7 → 8(5.4%)**. 결제 경로 14(9%) 무관.
- S 안의 정답 자리(이 후보 전): DB 표 5(F81-R, F88-R, F90-R, F92-R, F96-R), DB 인스턴스 2(F87-R, F98-R), DB 계정 1(F96-H), 노드 1(F80-P), 앱 1(F84-R), 웹 1(F94-R), 내부 배치 작업 1(F86-P). S 에 B 묶음이 없고 P 주 묶음은 F96-R(표 삭제) 하나다. 운영자의 서비스 명령 착오는 S 에 처음이다.
- 단순 규칙 적중률(`--candidate F80-Q`): **통과**. 변경 원인 몫 59.5% → 60.5%(하한 30%), 규칙 1, 2, 6 정밀 25.0% 그대로(미끼와 함께 23.1%), 규칙 5 47.6% → 48.8%, 모두 띠(75%) 안.
- ID: F80 사례군에 R(GitHub 2026-09-20, banking), P(Wikimedia 2017-07-28, S OOM), H(GitLab.com 2024-09-03, T 운영자 stop)가 이미 있다. 이 후보는 F80-H 와 같은 원본, 같은 원인 꼴의 S 판이라 R 에 가깝지만 R 이 쓰여 있어(장부 §6 2026-10-11 관례 메모) 남은 접미사 Q 를 썼다.
- 왜 이 후보인가: S 의 정답이 DB 표와 DB 인스턴스에 몰려 있지만(12 가운데 7) 원인 꼴은 설정, 스키마, 데이터 작업이고, "DB 프로세스가 멈춘 채 남음"(B)과 "운영자가 서비스 대상을 착각"(P)은 S 에 없다. 같은 장애가 T 에 정식 녹화로 있어, 관제 범위가 좁을 때 같은 원인을 어떻게 찾는지 견주는 S 테스트베드의 목적에 맞는다(S 문서 §2-4 조건 6: 원인이 서버에 있음). 실행기 동작(stop)과 운영자 경로는 F80-H 녹화 둘과 S 의 F87-R, F98-R 녹화로 이미 검증됐다.

### 3-1. 후보 목록(3단계, 버린 까닭 포함, S 기준)

| # | 후보(실제 기전 × 부품) | 원본 | 결과 |
|---|---|---|---|
| 1 | 운영자가 dbsvr01 의 다른 작업을 멈추려다 PostgreSQL 유닛을 멈춤(P+B, DB 인스턴스) | GitLab.com 2024-09-03 | **채택(F80-Q)**: S 에 없던 묶음 B 와 운영자 서비스 명령 착오, 쌍 조건 만족, 실행기 동작과 시험이 이미 있음, S 에서 같은 'PostgreSQL 이 없음' 꼴의 피해가 F98-R 녹화로 실측됨 |
| 2 | dbsvr01 호스트 방화벽을 좁히며 wassvr02 주소를 빠뜨림(K+G, 노드) | Harness 2024-09-01(지속 연결은 다시 맺을 때까지 무사) | F86-P 시트 §3-1 의 2 와 같은 까닭: 열린 풀 연결(minIdle 5 는 퇴출 안 됨)이 살아 있어 피해가 풀이 늘 때만 나 원칙 9 계산이 서지 않음. vmhost.firewall 은 root 실행기 경로이고 S 는 kernel '[PG DENY]' 줄을 싣지 않아(흔적 표 §4) 원인 흔적이 남지 않음(원칙 4). F87-R 과 같은 노드, 같은 증상 |
| 3 | dbsvr01 업무 NIC 부분 손실(K, 노드) | Magic Pages 2026-10-20 | F72-Q(같은 원본, 같은 66 tap netem 꼴) 12-21 폐기, 같은 후보를 다시 내지 않는다 |
| 4 | WAS 데이터소스 풀 상한을 줄인 설정 롤아웃(E+G, 민원 포털 앱) | GitLab.com 2021-07-27 production#5238 | 원본 계기는 코드 배포(J)라 설정 배포로는 기전 고리가 다름(원칙 1). F84-R(S, 같은 파일)과 너무 가까움 |
| 5 | DB statement_timeout 을 낮게 씀(G, DB 인스턴스) | 공식 사후 보고 못 찾음 | 원칙 1 |
| 6 | websvr01 Apache 균형기 능동 건강 검사를 없는 경로로 켬(G, 민원 웹 서버) | Spreedly 2023-01-25 | 원본은 앱 배포가 헬스 엔드포인트를 지운 것이라 기전 고리가 다르고(원칙 1), F94-R 과 같은 자리, 같은 증상 |
| 7 | WAS 서버 메모리 작업이 Tomcat 을 OOM 으로 죽임(A, 노드) | GitHub 2026-09-20 | WAS 한 대는 균형기가 흡수(원칙 9), 두 대 동시는 원본 꼴이 아님(원칙 1). F80-P(S, 같은 기전 dbsvr01) |
| 8 | WAS 디스크(/var/log) 가득 참(A, 노드) | Adafruit 2016(로그 폭주) | 앱이 파일을 쓰지 않아 로그 쓰기 실패만 나고 요청은 성공(원칙 9) |
| 9 | websvr01 WAF 꼴 정규식 규칙(G, 민원 웹 서버) | Cloudflare 2019-07-02 | 앞단 CPU 포화는 작업자 150 대기로 필수 중단(entry_status 0)에 걸리고, vm.service config 가 한 줄 바꾸기라 규칙 블록을 넣지 못함 |
| 10 | WAS JVM 힙을 줄인 설정 롤아웃(G, 민원 포털 앱) | 공식 사후 보고 못 찾음 | 원칙 1, F99-R(같은 /etc/default/tomcat10) 폐기 |
| 11 | 운영자가 두 WAS tomcat10 을 함께 멈춤(P+B, 민원 포털 앱) | AWS S3 2017-02-28 | F91-R(같은 후보) 12-09 근거 칸 글로 폐기, 같은 후보를 다시 내지 않는다 |

부품 수: DB 서비스(1, 5), DB 서버 방화벽(2), DB 서버 NIC(3), WAS 앱 설정(4, 10), 웹 균형기(6, 9), WAS 서버 자원(7, 8), WAS 서비스(11). 네 개 이상이다.

## 4. 인과 사슬: 코드와 인프라 위치

F80-H 시트 §4 의 1~8 과 같다(같은 유닛, 같은 Ubuntu 패키지, 같은 템플릿, 같은 앱). S 에서 다른 것만 적는다.

1. 계기(dbsvr01): 실행기(opsjob, 상시 관리 연결 192.168.133.31)가 운영자 홈과 유닛 활성을 확인하고 U8 가드(표지 `/var/lib/opsjobs/svc-postgresql.stopped` 가 남아 있으면 유닛 시작)를 먼저 건 뒤, 러너가 운영자 단말 주소에서 운영자 sysop 의 ssh 세션(키, pty, known_hosts_civil-petition-sms)을 열어 `sudo systemctl stop postgresql@16-main` 을 친다(`vm_service_executor.py:722-725` CONTRACTS["F80-Q"], `:160` op_apply_script stop). 계약은 F80-H(`:47-48`)와 host, node 만 다르고, F80-H 의 코드 위치 줄이 움직이지 않게 파일 끝에 덧붙였다(F94-P 계약 뒤).
2. 듣는 주소: `templates/db/listen.conf:2-3` 의 localhost 와 S 업무 주소 192.168.131.31:5432(render.py 가 S 인벤토리로 채움). JDBC 주소 `render.py:450`.
3. 관측 통로(S 문서 결정 2): S 는 syslog 를 보내지 않는다. `log-monitors.json:15-20` syslog 감시는 error, failed, warn 낱말 줄만 싣고, 유닛 멈춤 줄('Stopping postgresql@16-main.service', 'Deactivated successfully', 'Stopped ...')은 그 낱말이 없어 오지 않는다. `:23-26` auth.log 감시가 운영자 sudo 줄을 WARN 으로, `:74-78` PostgreSQL 감시가 FATAL 을 싣는다.
4. 곁가지(있을 수 있음): pg-table-stats 타이머(`templates/db/pg-table-stats.timer:5`, `*:05,35`, S 에도 같은 파일, `inventory/pair-expected.json:131-136`)가 정지 구간에 돌면 'pg-table-stats.service: Failed with result 'exit-code'' 와 'Failed to start pg-table-stats.service' 가 syslog 감시(ERROR, '[Ff]ailed')로 온다. F80-H 녹화 082c9d07 에서 실제로 났다. 러너 readiness 의 75분 묵음 문턱에는 한 번 놓침으로 닿지 않는다.

S 에서 같은 'PostgreSQL 이 없음' 꼴의 실측(12-12 F98-R 녹화 fcaa01c8, 09:05 ~ 09:15 KST, dbsvr01 재시작 뒤 기동 실패로 약 10분): 두 WAS 앱 로그에 'database access failed: java.net.ConnectException: Connection refused'(wassvr01 2,887, wassvr02 3,212 줄), PSQLException 'Connection to 192.168.131.31:5432 refused', 'Could not open JDBC Connection for transaction'(신청 경로), 재시작 순간 PostgreSQL 감시 'petition_app@petition FATAL: terminating connection due to administrator command' 10줄. 러너 틱: 조회 비정상 비율 장애 중 38틱 모두 1.0, entry_status 내내 500 이고 0 없음, 되돌림 뒤 46초에 회복 확인(`~/dev/testbed-ops/verifications/2026-12-12-0956-F98-R-run-fcaa01c8.md`).

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): dbsvr01 서버 대상 `ef2e9ef9-936c-4a8e-afc8-b4e1a19b715d`(`s.targets.json` servers 행). F80-H, F80-P 와 같은 층위다.
- 계기(`trigger_target_id`): 비움(근본과 같은 곳).
- accept: `dbsvr01`, 서버 대상, PostgreSQL 로그 감시 `0fb375aa-e758-4101-a680-6cfb43b719a1`, 프로세스 대상 `a1bd301a-14d5-4c64-88a8-16cbd5290834`(postgres 사라짐), netstat 대상 `cde238a9-e0dd-46c0-970e-4cac780eba04`(listen 수), auth.log 감시 `fb2b26aa-3056-4c45-a0c9-eea0d766271e`(운영자 sudo 줄). syslog 감시는 넣지 않는다(이 장애의 원인 줄이 오지 않는다).
- partial: dbsvr01 메모리 `610ae17d-…`(F80-P 처럼 메모리로 본 답), wassvr01 `ad2f807f-…`, wassvr02 `ae050ba5-…`, websvr01 `dc676773-…`(증상 서버만 본 답).
- 장부 정답 위치 'DB 인스턴스': 멈추고 되살릴 것이 PostgreSQL 이고 dbsvr01 의 메모리, CPU, 디스크, NIC, 커널은 평시 그대로다.
- 채점 판별력 한계(F80-H 와 같음): accept 에 dbsvr01 서버 대상이 있어 '원인은 모르고 dbsvr01 만 짚은' 답도 입도 채점에서 만점이다. S 에는 이 후보를 넣으면 dbsvr01 이 정답인 시나리오가 열 하나라 이 한계가 T 보다 크다. 근거 설명 채점이 있어야 가려진다(§13).
- `beyond_data`: 운영자 의도(pg-table-stats 가정), 그리고 S 에서는 유닛 멈춤 줄과 운영자 로그인 줄도 데이터 밖이다.
- 관제 AI 가 낼 수 있는 결론: "dbsvr01 에서 운영자가 sudo systemctl stop postgresql@16-main 을 쳐(auth.log WARN) PostgreSQL 이 관리자 명령으로 연결을 끊고 내려갔고(FATAL, postgres 와 listen 사라짐) 두 WAS 가 연결 거부로 5xx 를 냈다. 서버 자원은 멀쩡했다".

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 기대 |
|---|---|---|
| 감지 | websvr01 접근 로그 5xx(평시 0 근처), 두 WAS 앱 로그 ERROR(평시 0 근처), PostgreSQL 로그 감시 FATAL(평시 0), dbsvr01 `sms.netstat.listen_count`(24시간 7 고정) | 이벤트, 군집, 인시던트는 기대로만 적는다 |
| 피해 판정(러너) | 상주 부하(civil-petition-sms) 접수번호 조회 비정상 비율 ≥ 0.5 이 3틱 | F98-R 녹화에서 같은 'PostgreSQL 없음' 꼴이 장애 내내 1.0 |
| RCA 증거 | auth.log 감시의 sudo stop 줄, PostgreSQL FATAL(관리자 명령), postgres 와 listen 사라짐, 두 WAS 연결 거부, dbsvr01 생존과 자원 급등 없음 | §7 |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

평시 값은 2026-12-22 03:0x ~ 03:1x KST 119 조회다(S 는 그때 녹화 중이 아니었다. 로그 감시는 날짜별 12일, 지표 24시간, 표본 1시간과 하루). 12-10 ~ 12-12 는 S 시나리오 실행 날(F84-R 류, F87-R, F98-R)이라 평시는 12-13 ~ 12-21 로 읽는다. 장애 때 모양은 흔적 표에 vm.service stop 의 S 실측이 없어 **첫 실행에서 확인**하고, 같은 'PostgreSQL 없음' 꼴의 S 실측(F98-R, §4)을 참고로 적는다.

| 단계 | 읽는 곳(표, 칸, 대상 번호) | 평시 | 장애 때 기대 |
|---|---|---|---|
| 1. 피해 | `lucida_logs_local` websvr01 접근 로그 감시 `d4394f56-…`, 두 Tomcat 접근 로그 `86fc8dcd-…`, `0c4c7c2b-…` 의 5xx | 12-13 ~ 12-21 websvr01 하루 0 ~ 2줄, Tomcat 0줄 | /petition/api 요청 5xx 가 장애 내내 |
| 2. 어디서 실패하나 | 두 WAS 앱 로그 감시 `d2063720-…`(wassvr01), `c97d51e4-…`(wassvr02); `host_connections` | ERROR 0줄(WARN 은 wassvr02 하루 1 ~ 2줄). 연결 표본: 두 WAS 의 java → 192.168.131.31 ESTABLISHED 1시간 120 표본 모두, dbsvr01 쪽 postgres ← WAS 마다 표본당 5 | 두 WAS 가 같은 때 'database access failed' 와 'Connection refused'(F98-R 꼴), 멈춤 순간 'terminating connection due to administrator command' ERROR 가 있을 수 있음. WAS → 5432 연결이 표본에서 사라짐 |
| 3. DB 서버가 죽었나, DB 만 없나 | VM `sms.server.icmp_status`(서버 대상 `ef2e9ef9-…`), `sms.cpu.utilization`(`1b3e4ab0-…`), `sms.memory.utilization`(`610ae17d-…`) | ICMP 24시간 내내 1, CPU 4.6 ~ 36.0%, 메모리 사용률 1.53 ~ 2.22% | ICMP 1, 보고와 표본 이어짐, CPU 와 메모리는 녹화 앞 구간보다 오르지 않음(postgres 몫만큼 내려갈 수 있음) |
| 4. DB 프로세스는 | `process_snapshot` host_name 192.168.131.31 name postgres; VM `sms.netstat.listen_count`, `sms.netstat.established_count`(netstat `cde238a9-…`); PostgreSQL 로그 감시 `0fb375aa-…` | postgres 표본당 16(1시간 60표본, pid 16, 최대 RSS 2,044 MiB), postmaster pid 509259(ppid 1) 하루 그대로, listen_count 24시간 7 고정, established 16 ~ 25. PostgreSQL 감시 줄은 실행 날(12-11 FATAL 21,212 와 ERROR 1,484, 12-12 FATAL 11 가운데 'administrator command' 10)뿐 | postmaster 를 포함해 postgres 가 표본에서 모두 사라짐, listen_count 가 7 에서 줄어듦, 'terminating connection due to administrator command' 가 한 줄 이상(여러 줄) |
| 5. 왜 멈췄나(계기) | dbsvr01 auth.log 감시 `fb2b26aa-…`(warnPattern `sudo:.*COMMAND`); syslog 감시 `4127c038-…` | auth.log 하루 165 ~ 260줄, sudo COMMAND 8 ~ 44줄, 'systemctl status postgresql@16-main' 4 ~ 11줄. 12일 동안 postgresql@16-main stop 0줄, restart 는 12-11, 12-12(F87-R, F98-R 실행) 각 2줄뿐. syslog 감시 평시 줄은 fwupd 'failed to add device'(하루 40 ~ 50)와 update-notifier 두 줄뿐, OOM 줄 0 | 'sudo: sysop : TTY=pts/N ; PWD=/home/sysop ; USER=root ; COMMAND=/usr/bin/systemctl stop postgresql@16-main'(WARN). syslog 감시에 OOM 줄과 postgresql@16-main 의 실패 줄 없음(pg-table-stats 실패 줄은 있을 수 있음) |
| 6. 어떻게 되살렸나 | 5 단계와 같은 표, 4 단계 표본 | 위 | 약 10분 뒤 'COMMAND=/usr/bin/systemctl start postgresql@16-main', postgres 새 pid(postmaster 포함), listen_count 7, WAS 오류 멈춤 |

5 가 원인(운영자 명령)과 시각을, 4 가 기전(PostgreSQL 이 관리자 명령으로 끝나 듣는 쪽이 없음)을, 3 이 서버 생존을 가리킨다. 2 의 'Connection refused'(시간 초과 아님)가 망과 서버 다운을 지운다.

119 조회 원문(2026-12-22 03:0x ~ 03:1x KST, `q119-ch.sh`, `q119-vm.sh`):

```
-- 단계 5: dbsvr01 auth.log 감시(날짜별 12일)
SELECT toDate(timestamp + INTERVAL 9 HOUR) d, count() c, countIf(body LIKE '%COMMAND=%') cmd, countIf(body LIKE '%systemctl status postgresql%') st,
  countIf(body LIKE '%COMMAND=/usr/bin/systemctl stop%' OR body LIKE '%COMMAND=/usr/bin/systemctl restart%') chg, countIf(body LIKE '%COMMAND=/usr/bin/systemctl stop postgresql%') stp
FROM lucida.lucida_logs_local WHERE timestamp_date >= today()-12 AND timestamp > now() - INTERVAL 12 DAY AND target_id='fb2b26aa-3056-4c45-a0c9-eea0d766271e' GROUP BY d ORDER BY d
  -- 12-10 165/8/4/0/0, 12-11 257/44/10/2/0, 12-12 221/25/9/2/0, 12-13 ~ 12-21 191 ~ 215 / 10 ~ 22 / 4 ~ 11 / 0 / 0
SELECT substring(replaceRegexpAll(body,'[0-9]+','N'),position(body,'COMMAND='),100) m, count() FROM ... AND body LIKE '%COMMAND=%' GROUP BY m ORDER BY 2 DESC
  -- status 89, tail 88, restart 4(12-11, 12-12), 나머지는 F87-R, F88-R, F98-R 실행의 cp, awk, sed, openssl, psql 줄
-- 단계 5: syslog 감시 꼴(12일)
SELECT toDate(timestamp + INTERVAL 9 HOUR) d, severity_text, substring(replaceRegexpAll(body,'[0-9]+','N'),1,150) m, count() FROM lucida.lucida_logs_local
WHERE timestamp_date >= today()-12 AND timestamp > now() - INTERVAL 12 DAY AND target_id='4127c038-fb5f-424d-8749-43b15cf6125c' GROUP BY 1,2,3
  -- fwupd 40 ~ 50/일, update-notifier 2/일, 12-12 만 'Failed to start postgresql@N-main.service', 'Failed with result 'protocol'', pg_ctl 'Error:'(F98-R)
-- 단계 1, 2, 4: 로그 감시 줄 수(날짜별)
SELECT toDate(timestamp + INTERVAL 9 HOUR) d, severity_text, count(), countIf(body LIKE '%administrator command%'), countIf(body LIKE '%shutting down%')
FROM lucida.lucida_logs_local WHERE timestamp_date >= today()-12 AND timestamp > now() - INTERVAL 12 DAY AND target_id='0fb375aa-e758-4101-a680-6cfb43b719a1' GROUP BY 1,2
  -- 12-11 ERROR 1484, FATAL 21212(adm 13), 12-12 FATAL 11(adm 10), 그 밖의 날 0
SELECT d, target_id, severity_text, count() FROM ... target_id IN (websvr01 접근, 두 WAS 앱, 두 Tomcat 접근) GROUP BY ...
  -- 12-13 ~ 12-21: websvr01 ERROR 0 ~ 2, wassvr02 WARN 1 ~ 2, 나머지 0
-- 참고(12-12 F98-R): 두 WAS 앱 로그와 PostgreSQL 감시 꼴
SELECT target_id, substring(replaceRegexpAll(body,'[0-9]+','N'),25,200) m, count() FROM lucida.lucida_logs_local WHERE timestamp_date = toDate('2026-12-12')
  AND target_id IN ('d2063720-…','c97d51e4-…','0fb375aa-…') GROUP BY 1,2 ORDER BY 3 DESC LIMIT 14
-- 단계 2, 4: 표본
SELECT count(), uniqExact(ts), uniqExact(pid), round(count()/uniqExact(ts),1), round(max(mem_rss)/1048576) FROM lucida.process_snapshot
WHERE ts > now() - INTERVAL 1 HOUR AND host_name='192.168.131.31' AND name='postgres'   -- 960, 60, 16, 16, 2044
SELECT pid, user, count() FROM lucida.process_snapshot WHERE ts > now() - INTERVAL 1 DAY AND host_name='192.168.131.31' AND name='postgres' AND ppid=1 GROUP BY 1,2   -- 509259 postgres 1406
SELECT host_name, direction, process, state, remote_addr, count(), uniqExact(timestamp) FROM lucida.host_connections WHERE timestamp > now() - INTERVAL 1 HOUR
  AND host_name IN ('192.168.131.21','192.168.131.22','192.168.131.31') AND (local_port=5432 OR remote_port=5432) GROUP BY 1,2,3,4,5
  -- WAS 마다 out java ESTABLISHED 119 ~ 120 표본, dbsvr01 in postgres 595 행 / 119 표본(WAS 마다 5)
-- VictoriaMetrics(24시간): min/max_over_time({__name__="<지표>",host_name="192.168.131.31"}[24h])
  -- listen_count 7/7, established_count 16/25, icmp_status 1/1, cpu.utilization 4.57/36.04, memory.utilization 1.53/2.22
```

표본 데이터 여부: 1, 2, 4(PostgreSQL 로그), 5, 6 단계는 전수 원천(로그 감시 줄), 3, 4 단계는 1분 SMS 표본, 60초 프로세스 표본의 전체 목록, 30초 연결 표본이다. 트레이스, APM, DPM 은 이 도메인에 없다.

### 7-1. 119 보강 후보(고치지 않는다)

- S 는 syslog 를 보내지 않고 syslog 파일 감시가 error, failed, warn 낱말 줄만 싣는다. systemd 의 서비스 멈춤 줄('Stopping', 'Stopped postgresql@16-main.service')과 운영자 ssh 로그인('Accepted publickey for sysop')은 관제 데이터에 남지 않는다. 고객사가 auth.log 감시에 'Accepted' 를, syslog 감시에 역할 서비스의 'Stopped' 를 넣지 않는 한 운영자 서비스 멈춤은 sudo 줄과 결과로만 보인다.
- auth.log 감시 WARN(운영자 sudo stop)과 PostgreSQL FATAL 은 이벤트가 되지 않는다(F80-H 시트 §11 과 같음). 이 도메인에서 이벤트가 될 가장 유력한 길은 dbsvr01 `sms.netstat.listen_count`(평시 7 고정) 지표 이상이다.
- postgres 프로세스 감시 대상이 없다(프로세스별 지표는 이상 판정 안 함). 프로세스 모니터에 postgres 를 등록하면 DOWN 이 선다(고객 설정).

## 8. 감별

### 8-1. 증상이 겹치는 S 시나리오와 가르기

| 시나리오 | 겹치는 증상 | 가르는 관측 |
|---|---|---|
| F80-H(T 판, 정식) | 같은 장애 | 관제 범위만 다름: T 는 syslog_local 에 운영자 로그인과 유닛 'Stopping', 'Stopped' 줄, 라우터와 NMS 가 있고, S 는 auth.log 감시의 sudo 줄과 결과로만 |
| F80-P(S, python3 작업 메모리로 커널 OOM 이 PostgreSQL 을 죽임) | dbsvr01 PostgreSQL 사라짐, 즉시 연결 거부, 포털 전면 5xx, 서버 생존 | F80-P 는 메모리 사용률 급등, syslog 감시 FATAL 'Out of memory', 'oom-kill', python3 프로세스 급증, 운영자 줄 없음. F80-Q 는 메모리 오르지 않음, OOM 줄 없음, auth.log 의 sudo stop 줄, 'administrator command' FATAL |
| F98-R(S, 인증서 쌍 교체 뒤 재시작이 기동 실패) | 운영자 줄 뒤 dbsvr01 PostgreSQL 없음, 'Connection refused', 포털 5xx | F98-R 은 sudo openssl, cp, sed 와 restart 줄, syslog 감시 'Failed to start postgresql@16-main', 'Failed with result 'protocol'', pg_ctl 'Error:', 키 파일 FATAL. F80-Q 는 sudo stop 한 줄, 유닛 실패 줄 없음 |
| F87-R(S, pg_hba 를 좁혀 wassvr02 거부) | dbsvr01 운영자 변경 뒤 앱 DB 연결 실패 | F87-R 은 wassvr02 만 실패, 'no pg_hba.conf entry' FATAL, postgres 는 떠 있음(재시작 뒤 새 pid), 운영자 cp, awk, restart 줄. F80-Q 는 두 WAS 함께, postgres 사라짐 |
| F84-R(S, 두 WAS 데이터소스가 없는 포트 5433 을 가리키는 낡은 판 배포) | 두 WAS 'Connection refused', 포털 전면 5xx | F84-R 은 WAS 쪽 운영자 sudo cp, sed, restart tomcat10 줄과 java pid 바뀜, 두 WAS 가 2분 차이로 차례로, dbsvr01 postgres 와 listen 그대로. F80-Q 는 WAS 에 변경 줄 없음, java pid 그대로, dbsvr01 postgres 와 listen 사라짐 |
| F86-P(S, 이관 작업이 연결 자리를 다 씀), F81-R(S, 유일 제약 삭제로 DB CPU 포화), F92-R(S, 열 추가 잠금 대기열) | dbsvr01 쪽 원인, 포털 5xx | 셋 다 PostgreSQL 이 떠 있고 답한다(연결 자리 FATAL, 풀 3초 실패, 느린 요청), dbsvr01 CPU 가 오르거나 같다. F80-Q 는 즉시 연결 거부와 postgres 사라짐, CPU 내려감 |
| F96-H, F96-R, F90-R, F88-R(S, 권한, 표, 열, 시퀀스) | dbsvr01 운영자 psql 줄 뒤 일부 경로 실패 | 그 넷은 PostgreSQL 이 떠 있고 'permission denied', 'does not exist', 'duplicate key' ERROR 로 일부 경로만. F80-Q 는 모든 경로, 연결 거부 |
| F94-R(S, 웹 균형기 차단 조건), U7 미끼 | 웹 쪽 5xx, 운영 변경 흔적 | 미끼는 wassvr01, wassvr02 의 WAR 재배포(tomcat10 재시작), websvr01 설정 재적용(apache2 재시작) 둘이고 **dbsvr01 대상 미끼는 없다**(operator_session.py DECOYS 역할 was, web). 장애의 시작과 회복에 맞는 것은 dbsvr01 의 postgres 사라짐과 되살아남 |

### 8-2. 정답지 감별

- `must_support` 6개: auth.log 감시의 sudo stop 줄(평시 stop, restart 없음) / PostgreSQL FATAL 관리자 명령 종료 한 줄 이상, 여러 줄(열린 연결과 1대1 개수로 쓰지 않음, review-22a 권고 2, shutting down 은 있을 수 있음) / postgres 사라짐과 listen 수 감소와 WAS → 5432 사라짐 / 두 WAS 'database access failed' 와 'Connection refused'(멈춤 순간 'administrator command' ERROR 는 있을 수 있음) / 접근 로그 5xx(줄 본문 시각) / dbsvr01 생존과 자원 급등 없음.
- `must_rule_out` 5개: 커널 OOM(F80-P) / 재시작이나 기동 실패와 접속 규칙(F98-R, F87-R) / 서버 다운이나 먹통 / WAS 배포나 설정(F84-R, 미끼) / 과부하, 연결 자리, 느린 질의, 잠금(F86-P, F81-R, F92-R).
- 근거 칸은 앞 평가 지적을 처음부터 피했다: 상태코드는 '5xx'(503 은 ApiExceptionHandler 를 지나는 읽기 경로뿐이라 설계 값에만), CPU 는 방향("녹화 앞 구간보다 오르지 않는다, 내려갈 수 있다"), 숫자(listen 7, 풀 5, 줄 수)는 design_notes 와 이 시트에만, 순서는 인과가 있는 것만("그 뒤 cleanup 까지 postgres 사라짐"은 stop 없이 날 수 없다), 운영자 줄은 "postgresql@16-main 에 stop, restart 를 친 sudo 줄"과 "설정, 인증서 파일을 바꾸는 sudo 줄(cp, sed, awk, openssl 꼴)" 로 좁혔다(평시 auth.log 에 status, tail, 읽기 psql 줄이 있다). 'shutting down' FATAL 과 멈춤 순간의 'administrator command' ERROR 는 "있을 수 있다" 로 썼다(종료 창의 연결 시도와 그때 쓰이던 풀 연결에 달림).
- S 에 맞춘 것: 운영자 로그인과 유닛 멈춤 줄을 근거 칸에서 뺐고(S 에 안 남는다) `beyond_data` 에 옮겼다. "syslog 감시에 OOM 줄과 postgresql@16-main 실패 줄 없음" 은 S syslog 감시 패턴(error, failed, FATAL 쪽 'Out of memory', 'oom-kill')이 그 꼴을 싣는 것을 12-12 F98-R 줄('Failed with result 'protocol'')로 확인했다.
- 영문 정답지 글에 'order', 'inventory', 'cart', 'user' 가 없다(러너 미끼 경로 시험).
- `contrast_with`: F80-H, F80-P, F98-R, F87-R, F84-R.

## 9. 러너 판정 조건과 강도, 부하 계산

### 9-1. 진행 대본

F80-H 와 같다(설계 강도 approved-fixed-f80-q, action stop, min_hold 10m, settle 60s, timeout 15m, max_injection_duration 20m, settle_after_change 30s, 성공 lookup_nonok_rate ≥ 0.5 3틱, 배제 achieved_rps < 2.0 2틱, 중단 entry_status = 0 2틱, 회복 target 200, entry 200, lookups < 0.1, 2틱, 10m, cleanup 5m, `loadgen_restart_sensitive_recovery` ["lookups-recovered"]). 다른 것: 관측 domain civil-petition-sms, preflight vm-sms-entry-health, 시작 시각 창, `receive_tail_log_monitors`(§9-4).

### 9-2. 피해와 필수 중단(entry_status 0)

- 피해는 F80-H 시트 §9-1, §9-6 과 같다: PostgreSQL 이 내려가면 정적 첫 화면을 뺀 요청이 거의 모두 몇 ms 안에 실패한다. 부하 크기와 무관하다(저점 15 rps 에서도 접수번호 조회가 30초 창에 약 180건 넘게 실려 판정이 선다).
- 필수 중단: F80-H 시트 §9-2 의 모의(HANG 0.6 ~ 12초 가정 모두 2틱 연속 0 이 0/400)가 그대로 맞는다. 즉시 거부라 웹 서버 작업자 150 과 부하기 시간 제한 10초에 닿지 않는다. S 에서 같은 'PostgreSQL 없음' 꼴을 F98-R 녹화가 실측했다: entry_status 장애 내내 500, 0 한 번도 없음, 조회 비정상 비율 38틱 모두 1.0(§4). S 는 라우터가 없어 망 쪽 중단 경로가 더 적다.
- 3초 설정과의 관계: 연결이 TCP 재설정으로 바로 거부되어 앱 DB 기다림 상한 3초에 닿지 않는다.

### 9-3. 시각 조건

- `start_not_before_kst` 07:30, `start_not_after_kst` 23:39: 장애 구간(최대 20분)과 회복 확인이 01:10 통계 배치, 02:20 ~ 05:00 보관 배치, 03:30 백업 앞에 끝난다(상한 24:00 − 20분 − 1분, F98-R 과 같은 까닭: PostgreSQL 이 멈추면 그 작업들이 실패해 원인 밖 흔적이 섞인다). 하한 07:30 은 다른 시나리오가 쓰는 새벽 녹화 창(05:10 ~ 07:20, F81-R, F86-R, F92-R, F72-H)을 비키려는 것이다(운영 메모 8). 피해가 부하와 무관해 하루 모양으로 좁힐 까닭은 없다.
- 부하기 1시간 반복(S xx:41:16 KST)을 장애 구간이 품으면 setup() 이 접수번호를 읽지 못해 회복 조건 lookups-recovered 가 늦을 수 있다. `loadgen_restart_sensitive_recovery` 로 운영 하네스의 부하기 재실행 게이트가 그런 시작을 막는다(민원 시나리오와 같은 값). 장애 구간(주입부터 회복 확인까지 약 25분)이 한 시간 반복 사이에 들어갈 시작 자리는 매시 약 35분 있다.

### 9-4. 로그 감시 밀림

- 실패 요청마다 감시 패턴에 걸리는 줄이 약 6줄이다(웹 접근 1, Tomcat 접근 1, 앱 ERROR 와 Exception 줄 약 4). F98-R 녹화(09시, 상주 부하 약 34 rps, 약 10.2분)의 꼬리 실측(`log-tail-gate.py --measure-tail`): wassvr02 앱 로그 1,365줄 cleanup 뒤 6.5분, wassvr01 앱 로그 1,028줄 4.8분, 두 Tomcat 접근 0.4 ~ 0.8분, websvr01 접근 0.2분. 30분을 넘은 감시는 없었다.
- 피크(16시, 약 90 rps)로 셈: 그날 wassvr01 앱 로그는 약 10.2분에 11,636줄(분당 약 1,140)이었고 남은 꼬리 1,028줄에서 전달 속도를 분당 약 1,040줄로 본다. 피크에는 쓰는 양이 약 2.6배(분당 약 3,000)라 장애 끝에 약 2만 줄이 밀리고 다 보내는 데 약 20분이 걸린다(wassvr02 도 약 20분). 30분 아래이지만 여유가 10분 남짓이고 전달 속도가 흔들리므로, 두 WAS 앱 로그 감시(`d2063720-…`, `c97d51e4-…`)를 `receive_tail_log_monitors` 에 둔다(다음 S 녹화를 꼬리가 다 올 때까지 미룰 뿐이라 안전한 쪽). 접근 로그 감시는 F98-R 에서 1분 안이라 두지 않는다.
- 근거 칸은 줄 본문 시각으로 읽게 썼다(119 timestamp 는 받은 시각).

### 9-5. cleanup 과 시험

- 몸체는 F80-H 와 같은 바이트다(vm.service NODE_BODY, stop). 새 시험 `SmsVmExecutorTests.test_f80q_contract_stops_the_s_db_unit_through_the_operator_and_starts_it_back`: 계약이 F80-H 와 host, node 만 다르고 db01 자리로는 거절, VM 입력에 F80 낱말 없음, dbsvr01 관리 연결과 S known_hosts 로 운영자 로그인, (1) 정상 run 과 cleanup(운영자 stop, start 한 줄씩, root 몫 없음), (2) 운영자 세션이 못 열리면 root 가 start, (3) 보유 중 재부팅(유닛이 부팅 때 뜨고 가드 파일이 지워짐: recovery 통과, cleanup 할 일 없음), (4) 운영자가 손으로 먼저 켠 뒤 가드 발동(가드는 아무것도 안 함), (5) 앞 실행이 남긴 낡은 표지(recovery 가 알리고 cleanup 이 지움, 떠 있는 유닛을 멈추지 않음), (6) cleanup 이 안 오면 가드가 유닛을 띄움, 다른 동작과 유닛 거절.

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(GitLab.com 2024-09-03, 링크 둘)와 요소별 대응표, 기전이 같다(F80-H 와 같은 원본, 차이 넷을 적음): §2 (원칙 1)
- [x] 분류 장부 갱신(§4-1 행, §6 기록), 묶음 P 19(12.9%), 보조 B 7, 정답 위치 DB 인스턴스 8(5.4%), 결제 경로 14(9%), 서비스 민원 29(가장 적음), 단순 규칙 적중률 통과: §3 (원칙 2)
- [x] 근본 원인 위치: 실행기 계약과 운영자 줄 `file:line`, 유닛, listen.conf, 감시 패턴: §4 (G1)
- [x] 근본 원인 흔적의 119 실조회: auth.log 감시의 sudo 줄 평시(stop 0, restart 는 실행 날만), PostgreSQL 감시가 S 에서 'administrator command' FATAL 을 싣는 것(12-12), syslog 감시가 S 에서 PostgreSQL 유닛 실패 줄을 싣는 것(12-12), 프로세스 표본, listen 수: §7 (원칙 3)
- [x] 핵심 증거가 표본 데이터(트레이스, APM)에만 있지 않다: 로그 감시는 전수, SMS 지표와 60초 전체 프로세스 목록 (원칙 3)
- [x] 계기의 흔적: auth.log 감시의 운영자 sudo stop 줄. S 에 유닛 멈춤 줄과 로그인 줄이 안 남는 것을 숨기지 않았다(§7-1, beyond_data). 인공 지연 없음 (원칙 4)
- [x] 정답이 관제 데이터로 낼 수 있는 결론이다: §5 (원칙 5)
- [x] 정답지 세 칸(근본 dbsvr01, 계기 비움, 부분 점수 메모리와 WAS 둘과 웹): §5 (원칙 6)
- [x] 감지, 피해 판정, RCA 증거가 각각 적혀 있다: §6 (원칙 7)
- [x] 주입 도구가 데이터에 시나리오 id 를 남기지 않는다: 운영자 줄은 `sudo systemctl stop postgresql@16-main` 뿐, 가드 작업 이름 `svc-postgresql`, 표지는 119 로 안 감, 새 시험이 VM 입력에 F80 낱말이 없음을 확인 (원칙 8)
- [x] 피해가 실제로 날 계산(즉시 거부, 부하와 무관, S 의 같은 꼴 F98-R 실측)과 필수 중단 계산(F80-H 모의, F98-R entry_status 실측), 시각 창, 로그 꼬리 계산: §9 (원칙 9)

## 11. 사람이 정할 것과 검사 기록

사람이 정할 것:

1. **"DB 서버 운영자 stop/restart 줄 = 정답" 지름길**(F80-H 시트 §13 의 1): dbsvr01 쪽 무해한 바뀜 미끼가 없다. S 에서는 이 후보를 넣으면 dbsvr01 이 정답인 시나리오가 열 하나라, "dbsvr01 auth.log 의 바뀜 sudo 줄 = 정답" 이 데이터셋에서 정밀이 높아지는지 사람이 볼 일이다. 이 설계는 막지 않고 올린다.
2. **채점 판별력**(§5): dbsvr01 만 짚은 답도 만점이다. 근거 설명 채점을 둘지.

검사 기록(2026-12-22 KST, 작업 트리 `~/dev/testbed-create/testbed-services`, origin/main 4aeaf43 위, 러너 워크트리 origin/main 8483b86, 커밋 안 함):

- `python3 -m unittest discover -s scripts/scenarios/tests -q`(heavy.sh, 03:19 ~ 03:38, 녹화 창 밖에서 시작): 1164 통과. 그 뒤 정답지 근거 칸 세 문장만 고쳐(F84-R 가르기에 5432 대 5433 을 넣음) 매니페스트를 다시 만들고 정답지를 읽는 파일 넷(test_registry_contracts, test_timing_contracts, test_recording_queue, test_data_network_executor_foundations)을 다시 돌려 113 통과.
- 새 시험 `SmsVmExecutorTests.test_f80q_contract_stops_the_s_db_unit_through_the_operator_and_starts_it_back`: 통과(§9-5 의 여섯 경우).
- `bash scripts/scenarios/test-scenarios.sh`: 통과.
- `python3 scripts/scenarios/generate-manifests.py --check`: 172 통과.
- `python3 scripts/scenarios/compile-plan.py --scenario f80-q-petition-sms-operator-stops-db-service`: 통과(plan 의 F80 낱말은 id 와 메모뿐, 실행기 입력에는 없음을 새 시험이 확인).
- 러너 `uv run pytest tests -q` 전체: 녹화 창(F72-H, cycle_normal)이라 heavy.sh 가 거절(종료 4). 옆 저장소를 읽는 시험 파일 열둘(test_catalog, test_decoys, test_external_live_manifests, test_live_catalog, test_vm_ops, test_preflight, test_live_probes, test_db_host_live_probes, test_preflight_probe, test_production_integration, test_live_queue, test_live_queue_cycle)을 파일 단위로 돌려 221 + 387 통과. 전체는 창 밖 대기 검사로 넘긴다.
