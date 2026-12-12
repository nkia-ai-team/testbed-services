---
title: F85-R 설계 시트, 민원 포털 DB 서버 데이터 디스크가 가득 차 PostgreSQL 이 쓰기를 못 함(라우터 무해 변경 미끼)
status: Draft
owner: project
last_reviewed: 2026-11-30
tags:
  - scenario
  - design
  - disk-full
  - civil-petition
summary: 민원 포털(civil-petition) DB 서버 db01 의 PostgreSQL 데이터 파일 시스템 /pgdata 가 같은 볼륨 백업 디렉터리에 남은 클러스터 사본 파일로 가득 차, PostgreSQL 이 새 쪽을 받지 못해 민원 신청과 담당자 처리가 'could not extend file ... No space left on device' 와 503 으로 실패하고 검사점마다 PANIC 과 재시작을 되풀이하다, 약 10분 뒤 사람이 사본을 지워 회복하는 시나리오(GitLab.com 2026-11-04 재구성)의 설계 근거. 디스크가 차기 약 3분 전 운영자가 라우터 rt-core01 의 연결 추적 상한을 늘리는 무해한 변경을 미끼로 둔다. 사용자와 정한 교체 카드 C15.
---

# F85-R 설계 시트

- id `F85-R`, slug `f85-r-petition-db-data-disk-full-writes-fail`, 도메인 `civil-petition`(SMS + NMS 테스트베드)
- 사용자와 정한 카드: 교체 카드 C15 "DB 디스크가 가득 차 PostgreSQL 이 멈춤 + 라우터 무해 변경 미끼"(`~/dev/testbed-ops/v4/scenario-design/cards.md`, 지시 `brief-C15-db-disk-full.md`, 11-30 승인)
- 상태: 후보(ready + `stage: candidate`), 설계 강도 하나로 고정한 evaluation 모드, 녹화 대기 큐에 추가(note: 새 테스트베드 첫 시나리오, 흔적 표 실측과 119 보강 뒤 녹화)
- 주입 수단: 주 수단 `vmhost.stress` 의 새 모드 `diskfull`(기존 모드와 파라미터 그대로), 동반 수단 `router.config` 에 미끼 계약(기존 동작 그대로). `compile-plan.py` 에 "같은 VM 테스트베드의 다른 VM 에서 도는 동반 수단" 위치 규칙을 더했다(§12)
- 모의와 재현 기록: `/home/sjbang/tmp/claude-1008/-home-sjbang-dev-lucida-next/ee261603-595a-4ca8-a253-3a4bd5d2bb18/scratchpad/c15/`(repro.sh, run1, run2, analyze.py, sim_abort.py, 119 조회 결과 q_*.tsv)
- 새 평시 정정(2026-12-09, 상주 부하 올림 77bb1be 뒤): 더해진 browse 는 읽기뿐이라 쓰기 꼴, 강도, 판정, 첫 쓰기 실패 모의, 녹화 시각은 그대로다. 평시 값(§7 단계 3, 7)과 피해 크기, 119 부담(§9-1, §9-4)을 새 평시로 보강했고, 정답지 근거 칸은 같은 날 사용자 결정 규칙(방향과 문턱)대로 고쳤다(db01 CPU 는 '그대로' 대신 '포화되지 않음', 라우터 트래픽은 '그대로' 대신 '인터페이스가 내려가지 않고 버림과 지연이 없음').

## 1. 요약과 비유

민원 포털은 웹(web01), WAS 두 대(was01, was02), DB(db01) VM 이 라우터(rt-core01)로 이어진 전통 3계층이고 SMS 와 NMS 로만 관제된다. db01 은 PostgreSQL 16 클러스터와 WAL, 그리고 매일 03:30 KST 논리 백업(`pg-backup`, 7일 보존)을 별도 데이터 디스크 `/pgdata`(/dev/sdb ext4, 약 105 GB, 평시 사용 약 7.7%)에 둔다. PostgreSQL 서버 로그는 루트 파일 시스템(/var/log/postgresql)에 있다.

이번에는 `/pgdata/backup` 에 남은 클러스터 사본 파일 하나가 `/pgdata` 의 비특권 몫 마지막 블록까지 차지한다(재구성: 예전 재구성 때 남은 사본과 그 뒤 데이터 증가를 한 파일로 합쳤다). root 예약분(5%)은 남아 서버 자체와 root 프로세스는 멀쩡하지만, PostgreSQL 은 자기 계정으로 돌아 새 블록마다 'No space left on device' 를 받는다. 읽기는 대부분 되는데, 새 쪽이 필요한 민원 신청과 담당자 처리의 쓰기가 'could not extend file' 로 실패하고 앱은 503 을 낸다. 평시 낮에도 /pgdata 가 시간당 약 0.001 GB 늘어(새벽 0, 119 실측) 쓰기가 때때로 새 쪽을 받는다는 것이 근거다. 어느 표나 색인이 먼저 막히는지와 첫 실패 시각은 첫 실행에서 본다. 검사점은 작은 상태 파일을 쓰지 못해 다음 검사점(최대 5분)에 PANIC 하고 PostgreSQL 이 모든 연결을 끊고 다시 시작하며, 디스크가 찬 동안 그것을 되풀이한다. 약 10분 뒤 사람이 사본을 지우면 몇 초 안에 쓰기가 돌아온다.

디스크가 차기 약 3분 전, 이와 별개로 운영자가 라우터(Linux, rt-core01)에 로그인해 연결 추적 상한(`net.netfilter.nf_conntrack_max`)을 커널 기본 65536 에서 131072 로 올린다. 규칙, 경로, ACL, 인터페이스는 그대로라 트래픽과 무관하다. "장애 직전 라우터 운영자 변경 = 범인"(F72-P, F82-R) 지름길을 시험하는 미끼다.

비유: 창고(데이터 디스크) 구석에 오래전 이사 때 쌓아 둔 상자 더미가 마지막 빈칸까지 차 새 물건(새 기록)을 들일 수 없다. 가게(서버)는 멀쩡하고 진열대(읽기)도 쓸 수 있지만 입고(쓰기)가 막힌다. 그 몇 분 전 옆 건물 관리인이 출입문 표지판(라우터 설정)을 바꿨지만 입고와는 상관없다.

## 2. 원본 사례

- **GitLab.com, 2026-11-04**, 공개 운영 이슈(변경 요청) [production#23452](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/23452) "[GPRD]-[C3]- Recover Patroni Sec DR Archive replica (disk full, stale 6.1T data18.bak)"(2026-11-09 열림, 11-10 change::complete 로 닫힘). 자료 문서 `ref-real-world-incidents.md` M18 에 이 시나리오에서 더했다(출처가 말한 사실만, 2026-11-30 웹 조사와 GitLab API 원문 확인).
  - "has been down since **2026-11-04 04:25 UTC**. Patroni reports `Standby Leader | start failed`, and PostgreSQL refuses connections on port 5432."
  - 근본 원인(postgresql.csv): "the data volume filled up during WAL replay". `FATAL,53100,"could not extend file ""base/16406/912949364.69"": No space left on device",,"Check free disk space."` 뒤 "shutting down due to startup process failure".
  - 채운 것: "a stale 6.1T directory, `/var/opt/gitlab/postgresql/data18.bak.1783437348` (created about 2026-07-07 15:16 UTC, consistent with the July re-init of this node)". "Live data (about 9.5T) plus the stale copy (6.1T) exhausted the 16T volume." "The failure is a capacity problem, not replication or timeline corruption".
  - 데이터 볼륨 `/var/opt/gitlab` 16T 중 0 가용 100%, 루트 17%. 계획: 오래된 디렉터리를 지우고 Patroni 를 다시 띄움. 중요도 약 C3, "does not serve production traffic and is not customer-facing". 후속: 사본이 왜 남았나, DR 노드 디스크 공간 경보, 볼륨 대비 데이터 증가.
- 다른 공개 사례(시트에서만 참고, 자료 문서에 넣지 않음): Netlify 2016-11-22 공식 학습 리뷰("the database backing our service filled its disk and stopped responding"), Hex 2022-11 공식 블로그(논리 복제 소비자가 멈춰 WAL 이 쌓여 Postgres 디스크가 참, "A completely full database can't process any requests"), Astalty 2026-07-29 공식 사고 보고(저장 상한에 닿아 쓰기 불가). 원본은 PostgreSQL 오류 문구와 '같은 볼륨에 남은 사본' 원인 꼴이 재구성과 가장 가까운 GitLab 하나로 둔다.

| 요소 | 원본 사례 | 테스트베드 재구성 |
|---|---|---|
| 촉발 계기 | 7월 재초기화 때 남은 6.1T 데이터 디렉터리 사본과 라이브 데이터 증가(변경이 아님) | 예전 재구성 때 `/pgdata/backup` 에 남은 클러스터 사본(재구성의 가정, 데이터 밖)과 데이터 증가를 한 파일로 합쳐 장애 시각에 할당 |
| 원인이 된 결함 | 데이터 볼륨(16T)이 가득 참 | 데이터 볼륨 `/pgdata`(약 105 GB)의 비특권 몫이 가득 참 |
| 전파 경로 | WAL 재생이 데이터 파일을 늘리다 `could not extend file ...: No space left on device`(53100) → 시작 프로세스 실패 → PostgreSQL 이 5432 거부 | 쓰기 문장이 데이터 파일을 늘리다 같은 오류(53100)로 실패 → 앱 503. 검사점 상태 파일을 못 써 PANIC → 재시작 반복 |
| 사용자 증상 | 고객 영향 없음(DR 복제본) | 주 DB 라 민원 신청과 담당자 처리 503, 재시작 순간 조회도 실패 |
| 원인 쪽 상태 | 볼륨 100%, 루트는 17% | /pgdata 100%, 루트와 CPU, 메모리는 평시 |
| 탐지된 경로 | postgresql.csv 의 공간 부족 FATAL 과 디스크 상태 확인 | SMS /pgdata 사용률, PostgreSQL 로그 감시의 공간 부족 ERROR 와 PANIC, WAS 오류, 접근 로그 5xx |
| 완화와 복구 | 오래된 사본 디렉터리를 지우고 다시 띄움 | 약 10분 뒤 사람이 사본 파일을 지움(cleanup), PostgreSQL 이 멈춰 있으면 띄움 |

기전 확인: "같은 데이터 볼륨에 남은 사본 + 데이터 증가 → 볼륨 가득 → PostgreSQL 이 데이터 파일을 늘리지 못함(같은 오류 문구, 같은 SQLSTATE) → 그 DB 를 쓰는 일이 실패 → 사본을 지워 복구" 고리가 같다. 다른 점은 넷이고 기전을 바꾸지 않는다. ① 역할: 원본은 재생 중인 DR 복제본이라 시작 프로세스 실패로 통째로 멈췄고, 재구성은 쓰기를 받는 주 DB 라 쓰기 문장이 하나씩 실패하고 검사점 PANIC 으로 재시작한다(104 docker 재현 §9-1). 그래서 사용자 피해가 생긴다. ② 시간 압축: 원본은 7월에 남은 사본과 라이브 데이터가 11월 4일 볼륨을 채웠고, 재구성은 녹화 창 안에 그것을 담을 수 없어 한 파일로 장애 시각에 할당한다. 그래서 `/pgdata` 사용률이 표본 하나 사이에 녹화 앞 구간 수준에서 100% 로 뛰고, fallocate(쓰기 없는 미할당 범위)라 디스크 쓰기량은 늘지 않는다. ③ 유지: 주 DB 의 PostgreSQL 은 비정상 종료 뒤 정리에서 낡은 WAL 조각을 지워 스스로 공간을 조금 되찾을 수 있다(run1 에서 네 번째 재시작 뒤 16 MB). 원본 볼륨은 사람이 지울 때까지 찬 채였으므로, 실행기가 2초마다 다시 생긴 여유를 같은 파일로 채운다(데이터 증가가 이어지는 꼴). ④ 원본은 사본이 디렉터리이고 재구성은 파일 하나다(무엇이 공간을 먹었는지는 둘 다 관제 데이터 밖이다).

## 3. 숫자 근거 (2026-11-30, `scenario-stats.py`, 정식 + 후보)

- 이번 실행에서 다른 점(공통 지시): 후보는 사용자와 정한 카드라 넓게 뽑기를 하지 않는다. 숫자는 상한 확인용이다.
- 서비스: 설계 GT0 결정 3 (다)와 S 결정 4(T 와 S 한 몫, v4 시작 뒤 생성분만)로 민원 8 → 9. `scenario-stats.py` 는 civil-petition 5 → 6, civil-petition-sms 3 으로 센다. 사용자가 이 두 테스트베드 카드를 정했으므로 서비스 균형으로 막지 않는다.
- 묶음(합계 126 → 127, 20% = 25.4): **A 12 → 13(10.2%)**, J 21, D 17, P 15, G 14 등. 주 묶음 A(자원 부족, 한도: 디스크 용량). 변경이 원인이 아니고(사본과 데이터 증가), PostgreSQL 은 멈추지 않고 쓰기만 실패하므로 보조 B 를 두지 않는다. 라우터 변경은 미끼라 묶음에 넣지 않는다.
- 정답 위치: **노드, 디스크 13 → 14(11.0%)**. DB 인스턴스가 아니다: 고칠 것이 PostgreSQL 설정, 프로세스가 아니라 파일 시스템 공간이다. 결제 경로 무관.
- 쏠림 주의: 민원 후보 아홉 가운데 정답 위치 노드, 디스크가 여섯(F72-P, F80-P, F72-H, F82-R, F83-R, F85-R)이고 DB 서버(db01, dbsvr01)가 정답 노드인 것이 넷(F80-P, F83-R, F80-H, F85-R)이다. 다만 이번 카드는 원인 자리가 파일 시스템(새 부품: 디스크 용량)이고 카드 목적인 라우터 지름길 깨기를 함께 한다.
- ID: 새 사례군 F85 의 R. 기전이 같은 F10-R(쿠버네티스 PostgreSQL 볼륨 가득 참, parked: 노드 루트 디스크라 DiskPressure)이 있지만 F10 의 R, H, P 가 모두 쓰였고 원본, 도메인(VM), 관측(SMS 파일 시스템, PostgreSQL 로그 감시)이 다르다. `scenario-stats.py` 가 다음 새 사례군을 F85 로 알렸다.
- 왜 이 후보인가: 사용자와 정한 교체 카드(11-30). 목적은 ① 정답 위치를 디스크(파일 시스템)로 퍼뜨리기 ② "라우터 운영자 변경 = 범인" 지름길 깨기(미끼) ③ 같은 db01 의 F80-H(운영자 stop), F83-R(메모리 먹통)과 겉 증상(포털 5xx)이 겹치게 해 관제 AI 가 파일 시스템 사용률과 PostgreSQL 공간 부족 줄을 읽어야만 맞히게 하기.

### 3-1. 단순 규칙 적중률

`python3 ~/.claude/skills/testbed-scenario-create/scripts/scenario-stats.py <WT> --candidate F85-R` 결과(2026-11-30): 판정 **통과**(v4 세트 19 → 20건).

- 세트 구성(장부 묶음) 변경 원인 9/19(47.4%) → 9/20(45.0%), 하한 30% 위.
- 규칙 1, 2, 6: 적중률 15.8% → 15.0%, 정밀 100% 그대로(미끼와 함께 75.0%). 이 후보를 맞히지 않는다.
- 규칙 5: 적중률과 정밀 26.3% → 30.0%. 이 후보를 규칙 5 가 맞힌다(규칙 내용은 스크립트 안에만 있어 적지 않는다). 상한 75% 와 멀다.
- 규칙 3, 4: 0 그대로.

## 4. 인과 사슬 (코드와 인프라 위치)

1. 미끼(라우터, 장애 약 3분 전): 실행기 opsjob 이 상시 관리 연결로 rt-core01(192.168.127.2)에 옛 값을 담은 U8 가드를 건 뒤, 러너가 운영자 단말 주소(192.168.127.5)에서 운영자 sysop 의 ssh 세션(키, pty)을 열어 `sudo sysctl -w net.netfilter.nf_conntrack_max=131072` 를 친다(`scripts/scenarios/profiles/router_config_executor.py:56-64` CONTRACTS["F85-R"], `vm_executor_common.py:808-822` op_apply_script). 적용 직후 66 이 터널 출발로 라우터 상향 주소에 핑을 보내고 값을 다시 읽는다(LANDED). 운영자 줄은 실행기 계정이 아니라 rsyslog 첫 규칙에 걸리지 않고 119 로 간다(설계 §6-2).
2. 미끼가 무해한 이유: 바뀌는 것은 연결 추적 표의 상한 하나다. 2 GB 라우터의 커널 기본값은 해시 표 크기와 같은 65536 이고(2 GB 는 1 GB 넘는 메모리라 커널이 해시 표를 65536 으로 잡고 상한 배수 1), 실제로 추적하는 흐름은 많아야 수천이다(서버 4대 연결 표본 ESTABLISHED 24시간 최대 web01 44, was01 6, was02 6, db01 13). 상한을 올려도 표 크기(해시)와 기존 항목, 규칙(nftables), 경로, ACL, 인터페이스가 그대로라 패킷 처리가 바뀌지 않는다. 배포 템플릿은 이 값을 건드리지 않는다(`civil-petition/deploy` 에 nf_conntrack_max 설정 없음).
3. 계기(db01, 미끼 뒤 약 180초): 주 수단이 러너에서 `lead_seconds` 180초를 기다린 뒤(그동안 db01 은 건드리지 않음) 상시 관리 연결로 db01(192.168.127.41)의 노드 프로그램을 부른다(`vmhost_stress_executor.py:56-58` CONTRACTS["F85-R"], `:347-360` DISK_DISPATCH). check: `/pgdata` 가 루트가 아닌 자기 마운트, `/pgdata/backup` 이 그 위, 파일 없음, postgresql@16-main active, 여유 1 GiB 초과. run: U8 가드(고리 멈춤, 파일 삭제, 유닛 되살림)를 먼저 건 뒤 `/pgdata/backup/main.bak-20260907.tar` 를 디렉터리와 같은 소유(postgres)로 만들고 fallocate 로 `df` 의 Available(비특권 몫) 전부만큼 늘린다. 이어 root 의 작은 고리가 2초마다 다시 생긴 여유만큼 같은 파일을 늘린다(최대 1500초)(`:292-343` DISK_NODE_BODY).
4. 파일 시스템: ext4 root 예약 5%(약 5.25 GB)는 남는다. SMS 사용률(df 꼴, used / (used + available))은 100%, `sms.file_system.free_size`(예약 포함 빈 블록)는 약 5.25 GB 로 내려간다. 데이터 디스크(/dev/sdb)는 PostgreSQL 클러스터 `/pgdata/16/main`(WAL 포함, `civil-petition/deploy/steps/db.sh` datadir), 백업 `/pgdata/backup`(`db.sh:30`, `templates/db/pg-backup:4`)만 쓴다. 루트 파일 시스템(로그, 저널, SMS 에이전트)은 다른 디스크다.
5. PostgreSQL(104 docker postgres:16 재현, §9-1): ① 새 쪽이 필요한 INSERT 와 UPDATE 가 `ERROR:  could not extend file "base/<db>/<file>": No space left on device`, `HINT:  Check free disk space.`(SQLSTATE 53100)로 실패. 신청(`PetitionRepository.java:30-39` create)과 담당자 처리(`:80-94` process)는 모두 INSERT 를 한다. 104 재현에서는 처리 이력 기본 키 색인(`petition_history_pkey`)이 처음 막혔지만, db01 은 표와 색인 안 재사용 쪽(FSM)의 양을 모르므로(관제 데이터 밖) 어느 관계가 먼저 막히는지와 첫 실패 시각을 정하지 않는다. db01 의 근거는 평시 낮 /pgdata 증가(시간당 약 0.001 GB, 새벽 0)다. ② 검사점이 시작할 때 `pg_logical/replorigin_checkpoint.tmp` 를 쓰지 못해 `PANIC:  could not write to file "pg_logical/replorigin_checkpoint.tmp": No space left on device`, checkpointer 가 abort, postmaster 가 'terminating any other active server processes' 로 모든 백엔드에 'terminating connection because of crash of another server process'(WARNING)를 보내고 재시작, 몇 십 ms 의 복구 뒤 다시 연결을 받는다. 디스크가 찬 동안 다음 검사점(checkpoint_timeout 기본 5분)마다 되풀이된다. ③ 재시작은 relcache 초기화 파일을 지우므로 그 뒤 새 연결이 파일을 다시 쓰지 못하면 `FATAL:  could not write init file` 로 끝날 수 있다(run2 에서 채운 뒤 약 7분부터 새 연결 전부). 서버 로그는 루트 파일 시스템이라 이 줄들이 남는다(`templates/db/logging.conf`).
6. 앱: 쓰기 문장 실패는 DataAccessException 이라 `ApiExceptionHandler.java:23-26` 이 ERROR 'database access failed: org.postgresql.util.PSQLException: ERROR: could not extend file ... No space left on device' 와 503 'database unavailable' 을 낸다(트랜잭션 시작에서 연결을 못 얻으면 500). 재시작 순간 붙잡힌 요청과 그 뒤 새 연결 실패는 읽기도 503 이다.
7. 웹: web01 Apache 균형기(`templates/web/petition-site.conf:16`)는 WAS 가 몇 ms 안에 돌려준 503, 500 을 그대로 돌려준다.
8. 영향받지 않는 것: db01 의 CPU, 메모리, 루트 파일 시스템, 망, SMS 에이전트, sshd, rsyslog. 라우터의 규칙, 경로, 인터페이스, WAS 와 웹 서버의 설정.
9. 곁가지(있을 수 있음): 표 통계 타이머 `pg-table-stats`(30분마다)가 장애 구간에 걸리면 읽기라 대개 되지만 실패하면 syslog 'Failed with result' 줄. 야간 백업(03:30)은 녹화 시각 밖이다.

## 5. 원인 규정 (원칙 5, 6)

- 근본(`root_cause.target_id`): db01 SMS 서버 대상 번호 `73343434-0302-468f-b738-643aec7ab84b`(정답지 target_kind `node`). 이 도메인 기존 시나리오(F80-P, F83-R, F80-H)와 같은 층위다(사실 꾸러미). 원인 자리 대상인 `/pgdata` 파일 시스템 대상 `36454d9b-97b8-4ebc-8b57-45d8d2f5c185`(t.targets.json sms.file_system["/pgdata"])와 파일 시스템 롤업 `d7ac5fa9-aff4-4363-ab86-22f6973c4e1e`, PostgreSQL 로그 감시 대상 `17a5d386-4f83-42c2-9e05-e7eecbafeb74` 을 accept 에 둔다(공통 지시 ⑤: 원인 자리를 정확히 짚은 답을 깎지 않는다).
- 계기(`trigger_target_id`): 비움. 근본과 계기가 같은 곳(db01 의 /pgdata)이다. 라우터 미끼는 계기가 아니다(장애를 드러나게 한 사건이 아님).
- 원칙 6: WAS 와 웹 서버는 오류를 크게 남기는 피해자이고, PostgreSQL 은 쓰지 못해 실패를 낸 피해자다. 원본도 "a capacity problem, not replication or timeline corruption" 으로 볼륨 가득 참을 원인으로 적었다(같은 층위).
- 정답 위치 배정 근거(카드 지시): 장부 §2-1 '노드, 디스크'(인프라). 'DB 인스턴스' 가 아닌 까닭: PostgreSQL 설정과 프로세스는 평시 그대로이고 고칠 것(공간 비우기)이 파일 시스템에 있다.
- 채점: 입도 `node`. accept: `db01`, db01 서버 대상, `/pgdata` 파일 시스템 대상, 파일 시스템 롤업 대상, PostgreSQL 로그 감시 대상. partial: was01, was02, web01 의 이름과 대상 번호(증상 서버만 본 답). 라우터 rt-core01 은 partial 에도 두지 않는다: 미끼는 원인 근처도 증상도 아니다(원칙 6 의 부분 점수 뜻).
- 채점 판별력 한계: accept 에 db01 서버 대상이 있어 '원인은 모르고 db01 만 짚은' 답도 입도 채점에서 만점이다(F80-P, F83-R, F80-H 와 같은 한계, §13).
- 원칙 5: 정답 "db01 의 /pgdata 가 가득 차 PostgreSQL 이 쓰지 못했다" 는 관제 데이터(파일 시스템 사용률, PostgreSQL 로그의 공간 부족 줄)로 낼 수 있다. 어떤 파일이 공간을 먹었는지와 왜 남았는지는 119 에 없어 `beyond_data` 로 옮겼다.

## 6. 감지, 피해 판정, RCA 증거

| 층 | 무엇으로 | 기대(합격 조건 아님) |
|---|---|---|
| 감지(lucida-next) | 이 도메인에서 이벤트가 되는 것은 지표 이상(stream-anomaly)뿐이다. 후보: db01 `sms.file_systems.max_utilization`(롤업, 밴드 있음, 11-30 조회 하한 7.59, 기대 8.41, 상한 9.22) 가 100% 로 뜀. 켜진 알람 정책에 SMS 파일 시스템이 있어 알람도 기대한다. 마운트별 `sms.file_system.*` 은 한 서버 안 여러 시리즈라 이상 판정하지 않는다 | 이벤트, 이벤트 클러스터, 인시던트는 기대로만 적는다. PostgreSQL 로그 감시 줄(ERROR, PANIC), syslog 는 이벤트가 되지 않는다(§11) |
| 피해 판정(러너) | 상주 부하(loadgen VM, domain civil-petition) 요약의 민원 신청 단계 비정상 비율(`loadgen.write_step_status_rate`) ≥ 0.5, 3틱(§9-3) | 평시 약 0, 새 쪽이 필요한 쓰기가 막힌 뒤 약 1.0(첫 실패 시각은 §9-5) |
| RCA(합격 기준) | §7 의 SRE 길: 사용자 피해 줄 → WAS 오류의 공간 부족 문구 → db01 은 살아 있고 자원 평시 → /pgdata 100% → PostgreSQL 공간 부족 ERROR, PANIC → 미끼 가르기 | 각 단계 평시 데이터가 119 에 있음을 조회로 확인(§7) |

## 7. SRE 가 데이터로 원인을 찾는 길 (합격 기준)

알람과 AI 설정과 상관없이 119 에 쌓인 데이터만으로 간다. 장애 때 모양은 모두 "시험 실행에서 확인"(흔적 표 실측 전)이고, 104 docker 재현을 참고로 적는다. 평시 값은 2026-11-30 KST 조회(조회 결과는 scratchpad c15/q_*.tsv). 11-25, 11-26, 11-28 은 시험이나 실행이 있어 로그 감시 평시는 11-27, 11-29, 11-30 으로 적는다.

| 단계 | 질문 | 어느 표, 칸, 대상 번호 | 평시 값(119 실조회) | 장애 때 모양 |
|---|---|---|---|---|
| 1 | 사용자가 실패하나 | CH `lucida.lucida_logs_local`(`event_source='log_monitor'`), web01 접근 로그 감시 `d510390b-d2d3-4da4-9f1b-64af8cd16bdd`(패턴 `" 5[0-9][0-9] `), Tomcat 접근 로그 `69ebf84f-81c2-42f0-b45d-a49f93804e1f`(was01), `63de5bcc-f7cf-478b-ba1e-d9f044a70730`(was02) | 11-27, 11-29, 11-30 세 감시 모두 0줄(시험 날 11-25, 26, 28 만 수천 줄) | 시험 실행에서 확인. 기대: 신청(POST /petition/api/petitions)과 처리(POST .../process) 의 503 줄, 재시작 순간 다른 경로의 503 |
| 2 | 어디서 실패하나 | was01 앱 로그 `5aad9fbb-ec04-44b0-ba02-f81ced10af73`, was02 앱 로그 `e466fa3e-c26a-41a6-9c04-90e840b6df21` | 11-27, 11-29, 11-30 ERROR 0줄, WARN 은 was02 하루 2줄. 30일 동안 서버 4대 로그 감시에 'No space left' 0줄 | 시험 실행에서 확인. 기대: 두 WAS 같은 때 'database access failed: org.postgresql.util.PSQLException: ERROR: could not extend file ... No space left on device', 재시작 순간 연결 끊김이나 새 연결 실패 문구('could not write init file', 'in recovery mode'). 3초 느린 요청 WARN 은 거의 없음 |
| 3 | DB 서버가 죽었나 | VM `sms.server.icmp_status`(db01 `73343434-...`), `sms.cpu.utilization`(`60579e7c-ac4f-41a0-a479-3cf25654fa28`), `sms.memory.utilization`(`1acbd536-3e3c-4425-a9cb-a8fbd91c0141`) | ICMP 24시간 내내 1, CPU 0.28~16.7%, 메모리 사용률 1.79~2.37%(옛 평시). **새 평시**(12-09 14:40~16:30 KST, 77bb1be 뒤): CPU 5분 평균 중앙 27.7%(20.4~29.9, 늘어난 몫은 browse 읽기 질의), 메모리 사용률 1.0~1.7%, 1분 부하 약 1.1 | 시험 실행에서 확인. 기대: ICMP 가 내려간 채로 있지 않고 보고 끊김 없음, 메모리는 바닥나지 않음, CPU 는 포화되지 않음(읽기는 계속 돌아 녹화 앞 구간 근처에 머물고, PANIC 재시작 순간과 새 연결 실패 구간에는 읽기도 실패해 내려갈 수 있다. 그래서 정답지는 '그대로' 대신 '포화되지 않음'으로 쓴다) |
| 4 | 무엇이 다른가(디스크) | VM `sms.file_system.utilization`, `used`, `free_size`(db01 `/pgdata` 대상 `36454d9b-97b8-4ebc-8b57-45d8d2f5c185`, 마운트 /pgdata, 장치 /dev/sdb), `/`(대상 `192a67fc-d83a-4bf8-a75d-9159dc8146f2`), 롤업 `sms.file_systems.max_utilization`(`d7ac5fa9-aff4-4363-ab86-22f6973c4e1e`) | /pgdata 사용률 7일 6.08~8.94%, 사용 7.72 GB(전체 105.09 GB), 낮에 시간당 약 0.001 GB 늘고(새벽 0) 03:30 백업 뒤 하루 약 0.05~0.2 GB. 루트 7일 최대 10.68%. 롤업 밴드 7.59~9.22 | 시험 실행에서 확인. 기대: /pgdata 사용률이 1분 표본 하나 사이에 100% 로 올라 머묾, used 약 92 GB 증가, free_size 약 5.25 GB(root 예약). 루트 그대로 |
| 5 | DB 는 왜 실패하나 | PostgreSQL 로그 감시 `17a5d386-4f83-42c2-9e05-e7eecbafeb74`(ERROR, PANIC 또는 FATAL, WARNING 패턴); CH `lucida.process_snapshot`(host_name 192.168.126.11, name postgres) | 30일 동안 ERROR, PANIC 0줄, FATAL 은 11-25 시험 날 20줄뿐. postgres 프로세스 16개(F80-H 시트 §7) | 시험 실행에서 확인. 기대: 'ERROR: could not extend file ... No space left on device'(실패 쓰기마다), 검사점에서 'PANIC: could not write to file "pg_logical/replorigin_checkpoint.tmp": No space left on device'(가득 찬 동안 몇 번인지는 검사점 시각에 따름), 재시작 뒤 'in recovery mode', 'not yet accepting connections', 'could not write init file' FATAL, relcache 초기화 파일 WARNING 있을 수 있음('terminating connection because of crash' WARNING 은 첫 녹화에 오지 않았다, §9-6). postmaster 아래 백엔드 pid 가 재시작마다 바뀜 |
| 6 | 무엇이 공간을 먹었나 | CH `lucida.syslog_local`(hostname db01, pg-backup 줄), `lucida.process_snapshot`(db01) | pg-backup.service 'Starting', 'Finished' 는 매일 03:30 KST(약 35~45초)뿐. 프로세스 표본의 pg_dump(postgres)는 하루 1표본 이하. root bash 는 7일 안에 다른 주입의 실행 때 있었다(1회차 평가 조회, 11-30 재조회는 119 No route to host 로 못 함). 24시간(11-30 조회)에는 bash, sleep 없음 | 파일 이름과 크기는 119 에 없다(beyond_data). 기대: 장애 시각에 백업 작업 줄과 pg_dump 없음(백업 작업이 지금 쓴 것이 아님을 가른다). 실행기의 가득 참 유지 고리가 root bash, sleep 으로 프로세스 표본에 보일 수 있다(§8-4) |
| 7 | 장애 앞 변경(미끼 가르기) | CH `lucida.syslog_local`(hostname rt-core01 의 sshd, sudo); VM `nms.interface.if_oper_status`, `if_in_octets`, `if_out_octets`, `if_out_discards`(rt-core01 ens18 `6876ab34-...`, ens19 `917e4af7-...`, ens20 `8dd90421-...`, ens21 `79a3ac72-...`), `nms.network.rtt`(rt-core01 `65b4ab9c-...`) | rt-core01 운영자 로그인 하루 4~12번, sudo 줄 하루 8~31(`nft list` 와 `tail -n N /var/log/syslog` 가 대부분), sysctl 0줄(10일), nft -f, delete 는 11-25 시험 날뿐. 인터페이스 버림 24시간 0, RTT 중앙 4.36ms(최대 15.5). **새 평시**: 버림 0, 라우터 CPU 1%, ens20 송신 중앙 약 1.05M(12-08 같은 시각 약 364K), ens21 송신 중앙 약 243K(같은 비교 약 114K), 서버 연결 표본 ESTABLISHED web01 약 82, WAS 약 30, db01 약 20(conntrack 상한 65536 에 견줘 여전히 작다) | 시험 실행에서 확인. 기대: 디스크가 차기 약 3분 전 'sudo: sysop : TTY=pts/N ; PWD=/home/sysop ; USER=root ; COMMAND=/usr/sbin/sysctl -w net.netfilter.nf_conntrack_max=131072'. 그 뒤에도 인터페이스가 내려가지 않고 버림이 없으며 RTT 가 오르지 않는다. 트래픽은 쓰기가 실패하고 재시작 언저리에 읽기까지 실패하는 만큼 줄 수 있다(새 평시는 읽기가 트래픽 대부분이라 새 연결 실패 구간에는 눈에 띄게 준다). WAS 오류는 연결 거부나 시간 초과가 아니라 DB 공간 부족 |

조회 근거(모두 분할 칸과 시각 범위를 건 읽기 전용, 104 의 readonly=2 사본 `q.sh`, VictoriaMetrics HTTP):

```
-- 단계 1, 2, 5: T 로그 감시 줄 수(날짜별 8일)  → c15/q_logs8d.tsv
SELECT toDate(timestamp,'Asia/Seoul') d, target_id, severity_text, count() FROM lucida.lucida_logs_local
WHERE timestamp_date >= today()-8 AND timestamp > now() - INTERVAL 8 DAY AND event_source='log_monitor'
  AND target_id IN ('d510390b-...','69ebf84f-...','63de5bcc-...','5aad9fbb-...','e466fa3e-...','17a5d386-...') GROUP BY 1,2,3
-- 단계 2, 5: 30일 공간 부족, PANIC 줄  → c15/q_nospace30d.tsv, q_panic30d.tsv(PANIC 두 줄은 운영자 grep 명령 줄)
SELECT count(), countIf(body LIKE '%No space left%'), countIf(body LIKE '%PANIC%') FROM lucida.lucida_logs_local
WHERE timestamp_date >= today()-30 AND timestamp > now() - INTERVAL 30 DAY AND event_source='log_monitor'
  AND host_name IN ('192.168.126.11','192.168.125.11','192.168.125.12','192.168.124.11')
-- 단계 5: PostgreSQL, syslog 감시 30일  → c15/q_db01_pg_syslog_mon30d.tsv
-- 단계 6: 백업 줄과 프로세스  → c15/q_pgbackup_syslog8d.tsv, q_db01_shellprocs.tsv
SELECT toDate(received_at,'Asia/Seoul') d, app_name, replaceRegexpAll(substring(message,1,120),'[0-9]+','N') m, count()
FROM lucida.syslog_local WHERE received_at > now() - INTERVAL 8 DAY AND hostname='db01' AND message LIKE '%pg-backup%' GROUP BY d, app_name, m
SELECT name, user, uniqExact(ts), uniqExact(pid) FROM lucida.process_snapshot WHERE ts > now() - INTERVAL 24 HOUR
  AND host_name='192.168.126.11' AND name IN ('bash','sleep','python3','fallocate','pg_dump',...) GROUP BY 1,2
-- 단계 7: 라우터와 db01 의 운영자 sudo 줄(10일)  → c15/q_sudo10d.tsv, q_rt_sudo_other.tsv
SELECT toDate(received_at,'Asia/Seoul') d, hostname, countIf(app_name='sshd' AND message LIKE 'Accepted publickey for sysop%'),
  countIf(app_name='sudo' AND message LIKE '%COMMAND=%'), countIf(app_name='sudo' AND message LIKE '%COMMAND=%sysctl%'), ...
FROM lucida.syslog_local WHERE received_at > now() - INTERVAL 10 DAY AND hostname IN ('rt-core01','db01') GROUP BY d, hostname
-- 라우터를 지나는 흐름 규모  → c15/q_conn24h.tsv
SELECT host_name, max(c), avg(c) FROM (SELECT host_name, timestamp, count() c FROM lucida.host_connections
  WHERE timestamp > now() - INTERVAL 24 HOUR AND host_name IN (<서버 4대>) GROUP BY host_name, timestamp) GROUP BY host_name
-- VictoriaMetrics: sms.file_system.{total_size,free_size,used,utilization}{host_name="192.168.126.11"} 최근값,
--   min_over_time / max_over_time(...[7d]), sms.file_system.used 7일 시간별(c15/q_pgdata_used_7d.txt),
--   sms.file_systems.max_utilization.bands, icmp_status, cpu, memory 24h, nms.network.rtt 24h, if_out_discards 24h 증가
```

표본 데이터 여부: 1, 2, 5, 6, 7 단계는 전수 원천(로그 감시 줄, syslog), 3, 4 단계는 1분 SMS 표본, 6 단계 프로세스는 60초 전체 목록이다. 트레이스, APM, DPM 은 이 도메인에 없다.

## 8. 관측 근거 요약과 감별

### 8-1. 같은 db01 의 F80-H, F83-R, 라우터 정답 F72-P, F82-R 과 가르기

| 관측 | F85-R(디스크 가득) | F80-H(운영자 stop) | F83-R(메모리 먹통) | F72-P, F82-R(라우터 변경이 정답) |
|---|---|---|---|---|
| db01 /pgdata 사용률 | 표본 하나 사이에 100% | 평시 | 평시 | 평시 |
| PostgreSQL 로그 | 공간 부족 ERROR, 검사점 PANIC, 재시작 WARNING | 관리자 명령 종료 FATAL | 'starting up' FATAL 있을 수 있음 | 없음 |
| postgres 프로세스 | postmaster 그대로, 백엔드 pid 가 재시작마다 바뀜 | 모두 사라짐 | 공백 뒤 모두 바뀜 | 그대로 |
| 읽기 | 대부분 됨(재시작 순간 실패) | 모두 실패 | 모두 실패 | 모두 실패(F72-P) 또는 느림(F82-R) |
| WAS 오류 문구 | 'No space left on device' | 'Connection refused' | 3초 시간 초과 | 'Connection refused' 또는 느린 요청 |
| 운영자 줄 | 라우터의 sysctl(무해) | db01 의 systemctl stop | 없음(작업 유닛 줄) | 라우터의 nft -f 또는 tc |
| 라우터 트래픽, 버림, RTT | 평시 | 평시 | 평시 | ens21 송신 거의 0(F72-P), ens20 버림과 WAS 핑 지연(F82-R) |

### 8-2. 정답지 감별

- must_support(정답지 5개): /pgdata 100% 와 루트, CPU, 메모리, ICMP 평시, PostgreSQL 로그의 공간 부족 ERROR 와 PANIC, 재시작 WARNING(그리고 있을 수 있는 init file FATAL), 두 WAS 의 같은 문구 ERROR, 접근 로그 신청과 처리 5xx, 백엔드 pid 가 재시작마다 바뀜과 재부팅 없음.
- must_rule_out(정답지 6개): 라우터 운영자 변경(미끼, 첫 줄), PostgreSQL 멈춤이나 운영자 stop, 메모리 고갈이나 먹통, DB 과부하나 느린 질의, WAS 배포나 설정, 야간 백업 작업이 지금 쓴 것.
- contrast_with: F80-H, F83-R, F80-P, F72-P 와 F82-R(§8-1).
- 절대 문장 피하기(공통 일반 규칙 ③): "라우터에 운영자 줄이 없다" 가 아니라 "규칙(nft -f), 경로(ip route), 큐(tc), 인터페이스 변경 명령은 없다" 로 썼다(라우터에는 평시 `nft list`, `tail` sudo 줄이 날마다 있다). 오류 문구는 'could not extend file' 의 파일 번호와 'could not write init file' 의 유무를 단정하지 않았다(공통 일반 규칙 ②의 뜻).

### 8-3. 미끼 규정과 "라우터 운영자 변경 = 범인" 지름길 (카드 지시)

- 원칙 문서와 장부에 'U7' 문구는 없고, 미끼 규정은 설계 문서와 runbook 에 있다(`spec-testbed-vm-3tier.md` §6-2, U7 평시 배포와 미끼 배포는 `vm.service` 그 자체를 무해한 값으로, `runbook-civil-petition-apply.md` §15-4 차례 9 와 `registry/decoy-deployments.json`). 규정의 뜻: 미끼는 장애 경로 밖 대상에만, 정답지가 바뀌지 않았다고 말하는 대상은 빼고, 무해한 값으로, 운영자 경로로 바꾸고 되돌린다. 러너의 전역 미끼는 web, was 의 재시작 둘뿐이라 라우터 미끼는 없다.
- 이 카드의 미끼는 같은 뜻을 시나리오 안에서 지킨다: 대상은 장애 경로(db01 의 디스크) 밖의 라우터, 운영자 경로(router.config, sudo 줄이 남음), 무해한 값(연결 추적 상한을 늘리기만), cleanup 에서 되돌림. 정답지 must_rule_out 첫 줄에 적었다.
- 무해의 근거: §4-2(상한만 바뀜, 추적 흐름 수천 이하 대 65536). 시험 실행 확인 항목에 라우터 인터페이스 트래픽, 버림, RTT 가 pre_window 꼴인지 넣었다(§9-5).
- 왜 sysctl 인가: router.config 실행기가 이미 지원하는 운영자 변경 셋(nft 표, 경로, conntrack sysctl) 가운데 트래픽을 건드리지 않는 유일한 꼴이다. nft 표나 경로는 규칙 하나로도 흐름을 바꿀 수 있어 무해를 보이기 어렵다.
- 쏠림: 라우터 운영자 변경이 정답인 후보 둘(F72-P, F82-R)에 정답이 아닌 라우터 운영자 변경 하나가 생겨 "라우터 운영자 변경 줄 = 정답" 규칙의 정밀이 1 아래로 내려간다(단순 규칙 정밀은 스크립트 규칙대로 §3-1).

### 8-4. 주입 도구의 흔적 (원칙 8)

- 이름: 파일 `/pgdata/backup/main.bak-20260907.tar`, 가드 작업 이름 `copykeep`, 라우터 표 이름 `conntrack` 에 시나리오 id 나 금지 낱말이 없다(실행기 검사). 실행기 계정의 연결, sudo, 가드 줄은 rsyslog 첫 규칙이 거른다.
- 남는 것: 가득 참 유지 고리가 db01 에서 root 의 `bash`(고리) 와 2초마다 `sleep` 으로 돈다. 프로세스 표본(60초 전체 목록)에 이 둘이 보일 수 있다. db01 에 root bash 는 7일 안에 다른 주입의 실행 때 있었고(1회차 평가 조회) 11-30 의 24시간에는 없었다. 지휘 세션 결정(1회차)으로 고리는 두고 흔적을 여기와 정답지 밖에 공개한다. 현실의 '데이터 증가가 볼륨을 계속 채움' 을 대신하는 장치의 흔적이라, 관제 AI 가 이것을 '디스크를 채운 프로세스' 로 읽어도 결론(디스크 가득)은 같다. 고리를 빼면 PostgreSQL 이 재시작 정리에서 WAL 조각을 지워 몇 분 만에 쓰기가 돌아올 수 있어(run1) 장애가 원본처럼 이어지지 않는다. 그래서 고리를 두고 이 흔적을 적는다(§13).
- 디스크 쓰기량: fallocate 는 데이터를 쓰지 않아 `sms.disk.*` 쓰기량이 오르지 않는다. 실제 큰 파일 복사라면 쓰기량이 올랐을 것이다(§2 차이 ②, 66 저장 장치에 92 GB 를 실제로 쓰지 않으려는 선택).

## 9. 러너 판정과 강도, 피해 계산 (원칙 9)

### 9-1. 피해가 나는 이유와 104 docker 재현

- 공통 지시의 넷 가운데 "한도가 찬다": 파일 시스템의 비특권 몫이 0 이라 PostgreSQL 이 새 쪽을 받지 못한다. CPU 나눔이나 느려짐 계산과 무관하다.
- 재현(`c15/repro.sh`, 104 docker postgres:16 16.14, 컨테이너 메모리 3 GiB, CPU 2, `/pgdata` 를 1 GiB tmpfs 로, PostgreSQL 은 sleep 위에 pg_ctl 로 띄워 비정상 종료를 관찰, db01 의 관련 설정 꼴에 규모만 줄임: shared_buffers 128MB, min_wal_size 256MB, max_wal_size 512MB, checkpoint_timeout 60초로 줄임). 표 꼴은 petition, petition_history(identity 기본 키, 색인 포함) 30만 건, 보관 배치 흉내로 오래된 5% 삭제와 VACUUM, 낮 신청 흉내. 작업 부하는 요청마다 새 psql 연결로 신청 20%, 처리 25%, 조회 55%, 초당 약 6. 채움은 같은 경로 꼴 파일을 ENOSPC 까지.
  - run1(유지 고리 없음, `c15/run1/analysis.txt`): 채운 뒤 0~30초 실패 없음, 30~60초 신청 28/35, 처리 41/53 실패, 60~240초 신청과 처리 100% 실패, 조회 0% 실패. 검사점마다 PANIC(replorigin_checkpoint.tmp) 과 재시작 네 번. 네 번째 재시작의 검사점이 WAL 조각 하나(16 MB)를 지운 뒤 240초부터 쓰기가 다시 됨(디스크 99%).
  - run2(2초 유지 고리, `c15/run2/analysis.txt`): 30~60초 신청 25/39, 처리 31/48, 60~420초 신청과 처리 100%, 조회 0%. 420초부터 새 연결이 'could not write init file' FATAL 로 모두 실패해 조회도 100%. 지운 뒤 약 20초 안에 모두 정상.
  - 처음 막힌 관계는 `petition_history_pkey` 였다(relfilenode 16407, 같은 순서로 만든 빈 클러스터에서 확인).
- db01 으로 옮기기: 근거는 둘이다. ① 119 의 평시 낮 `/pgdata` 증가가 시간당 약 0.001 GB(새벽 0)라 낮에는 쓰기가 때때로 새 쪽을 받는다. 디스크가 차면 그런 쓰기가 실패한다. 어느 관계가 먼저 막히는지는 표와 색인 안 재사용 쪽(FSM)의 양에 달려 관제 데이터로 알 수 없고, 재사용 쪽이 많으면 첫 실패가 늦어질 수 있다. ② 검사점 PANIC 은 빈자리와 무관하게 다음 검사점(최대 5분)에 오고 재시작 순간 연결이 모두 끊긴다. 모의(`c15/sim_abort.py`)는 재현에서 본 꼴(처리 이력 기본 키가 먼저 막힘, 잎 빈칸 U(0~360), 이력 INSERT rps x 0.19)을 둔 가정 모형이다: 첫 실패까지 중앙 34초(28 rps), 192초(5 rps). 보수적인 값이 아니고, 첫 실패 시각과 처음 막힌 관계는 첫 실행 확인 항목이다(§9-5).
- 피해 크기: 쓰기 여정(신청 8%, 처리 11%) = baseline 요청의 약 19%. 평균 28 rps 에서 초당 약 5.3건, 10분에 약 3,200건이 503. 새 평시(12-09, 77bb1be)에도 쓰기는 baseline 여정에만 있어 이 수는 같다(browse 는 읽기뿐, 합계 대비로는 약 6~7%). 첫 쓰기 실패 모의(`c15/sim_abort.py`, 처리 이력 INSERT 률)와 성공 모의도 쓰기만 보므로 그대로 쓴다. 읽기가 약 3배라 재시작과 새 연결 실패 구간의 피해는 커진다. 재시작 순간(5분마다)과 새 연결 FATAL 이 나면 조회도 실패한다. 접수 업무(민원 신청)와 담당 업무(처리)가 통째로 막혀 사용자 피해가 분명하다. 피해 줄: 접근 로그 5xx(웹, Tomcat), 앱 ERROR 와 스택의 Exception 줄, PostgreSQL 로그 ERROR, PANIC, WARNING.
- 3초 설정과의 관계: 공간 부족 오류와 PANIC 재시작은 몇 ms 안에 오류로 끝나 앱 DB 기다림 상한(3초)에 닿지 않는다. 3초 적용 전(10초)이어도 결과는 같다. 그래도 첫 실행 확인 항목에 적용 여부를 기록한다(공통 지시).

### 9-2. 러너 필수 중단 조건(entry_status 0)에 걸리지 않는 이유

- entry_status 는 상주 부하의 마지막 신청 응답 상태이고 0 은 10초 안에 응답이 없을 때다. 이 장애의 모든 실패는 즉시 오류다: 공간 부족 ERROR(문장 실행 순간), PANIC 재시작의 'terminating connection'(연결 끊김), 복구 중 'the database system is in recovery mode' 나 'could not write init file'(연결 시도 순간 FATAL). 재현 run1, run2 의 실패 1,100여 건이 모두 즉시 오류였다(기다림 없음).
- 신청은 로그인 뒤 보내는데 로그인은 읽기(`findUser`)라 디스크가 차도 된다. 그래서 가상 사용자가 로그인 상태를 잃지 않고 신청이 계속 실린다(F72-P 1회차 차단 1 의 함정이 없다). 새 연결 FATAL 로 로그인까지 실패하는 구간이 생기면 신청이 줄 수 있다. 그때 entry_status(마지막 신청 응답 상태)는 마지막 값(503)을 그대로 싣지만, 신청 단계 비율은 30초 창에 신청이 없으면 값이 빠진다. 러너는 success 조건의 streak 를 읽지 못한 표본에서 0 으로 돌리지 않고 유지하므로(`rca-scenario-runner/backend/app/adaptive.py` `_HOLD_ON_UNKNOWN`, 독립 창의 2배까지) 빈 창이 끼어도 판정이 선다.
- 모의(`c15/sim_abort.py`, 4,000회 x rps 6갈래, 15초 틱, 30초 창, level timeout 15분): 성공률 1.000(모든 갈래), 성공까지 중앙/95% 240/420초(5 rps), 165/270(8), 135/195(12), 105/150(20), 90/120(28), 90/120(30). 신청 0건 창 비율 0. 중단 조건 0 틱은 모형에서 생길 길이 없다(즉시 오류).

### 9-3. 판정과 강도

- 강도: 하나로 고정(`approved-fixed-f85-r`): host 192.168.127.41, node db01, mode diskfull, mount /pgdata, path /pgdata/backup/main.bak-20260907.tar, lead_seconds 180, keep_full_seconds 2, runtime_seconds 1500, revive_unit postgresql@16-main. 사다리가 없다: 가득 참은 켜고 끄는 것이라 세기가 없다. 동반 부하 없음(상주 부하가 피해를 낸다).
- 동반 수단(미끼): router.config 계약 F85-R(host 192.168.127.2, node rt-core01, table conntrack, rules [], routes [], sysctls {net.netfilter.nf_conntrack_max: 131072}, log_prefix ""). 러너는 동반 수단을 먼저, 주 수단을 다음에 적용하고(`production_runtime.py` 의 `[*companions, primary]`), 정리는 주 수단 다음 동반 수단이다.
- success: 신청 단계 비정상 비율(`loadgen.write_step_status_rate`, domain civil-petition) ≥ 0.5, 3틱(45초). min_hold 10m, settle 60s, level timeout 15m, max_injection_duration 25m(미끼 세션 약 30초와 앞 대기 180초가 apply 안에 들어가 F80-H 의 20m 보다 넉넉히, 가드 기한은 각 실행기 기본).
- must_rule_out: achieved_rps < 2.0(부하가 끊겼을 때만).
- abort: entry_status = 0, 2틱(compile-plan 필수, §9-2).
- recovery: target_health 200, entry_status 200, 신청 비정상 < 0.1, 조회 비정상 < 0.1, 2틱, 10분.
- cleanup timeout 5m: 주 수단 정리는 고리 멈춤(TERM 뒤 최대 30초 KILL), 파일 삭제(미할당 범위라 즉시), PostgreSQL 이 active 가 아니면 상한 있는 되살림(최대 180초, memprocs 와 같음). 다음 미끼 되돌리기 운영자 세션.
- preflight: coordinator-clean, clean-window, baseline-traffic, target-health, vm-entry-health. 실행기 preflight: db01 check(위 §4-3), 라우터 check(sysctl 읽힘, 지금 값이 계약 값 131072 이면 거절. 같은 검사가 run 의 무장 전에도 돈다).
- 시각(예상): t0 운영자 라우터 로그인과 sysctl → t0 + 약 30초 미끼 확인 끝 → t0 + 약 3.5분 db01 채움 → 몇 초에서 몇 분 안에 첫 쓰기 실패 → 3틱 뒤 success → 최대 5분 안에 첫 PANIC 재시작 → success 뒤 10분 cleanup(파일 삭제) → 몇 초 안에 쓰기 회복 → 운영자 라우터 되돌림.
- 녹화 시각: KST 09~21시(야간 보관 배치 02:20~05:00, 03:30 백업 회피. 백업이 같은 디스크에 쓰므로 겹치면 백업 실패 줄이 원인 밖 흔적으로 섞인다). 큐 note 에 적었다.
- 안전: 루트 파일 시스템은 채우지 않는다(노드 check 가 마운트를 확인, 계약 검사는 db 역할의 /pgdata 만 허용). root 예약 5% 는 남아 root 프로세스와 시스템은 쓸 수 있다. fallocate 는 디스크에 데이터를 쓰지 않아 66 저장 장치에 부담이 없다. 가드(U8)가 변경보다 먼저 걸리고 기한이 되면 고리를 멈추고 파일을 지우고 PostgreSQL 을 되살린다. 파일은 다음 부팅 때도 지워진다(boot_files).

### 9-4. 장애 중 로그인 상태와 판정 신호

로그인과 조회는 읽기라 쓰기 실패와 무관하다. 재시작 순간과 새 연결 FATAL 구간에만 로그인이 실패할 수 있고, 그때 가상 사용자가 로그인 상태를 잃으면 신청이 줄지만 그 구간에도 이미 로그인된 가상 사용자의 신청이 실린다(run2 에서 420초 뒤에도 30초 창마다 신청 38~51건 모두 실패로 실림). 창에 신청이 없어 신청 단계 비율이 빠지는 틱이 있어도 러너가 success streak 를 유지한다(§9-2, `_HOLD_ON_UNKNOWN`). entry_status 는 마지막 신청 응답이라 빈 틱에도 503 이 실린다. 판정은 신청 단계로 한다.

- 119 부담: 실패 요청마다 감시 패턴에 걸리는 줄이 약 6줄(웹 접근 1, Tomcat 접근 1, 앱 ERROR 1, 스택 Exception 약 2, PostgreSQL ERROR 1)이라 평균 28 rps 에서 10분에 약 1.9만 줄(쓰기는 새 평시에도 같음). 조회까지 실패하는 구간이 길면 F80-H 꼴에 가까워지는데, 새 평시에서는 그 꼴이 피크 90 rps 로 10분에 약 32만 줄(옛 평시 약 10만 줄)이다.

### 9-5. 첫 실행 확인 항목 (아직 실측 없음)

- 3초 설정 적용 여부(공통 지시). 결과에 영향이 없어야 한다.
- (새 평시) 장애 중 db01 CPU 가 녹화 앞 구간(약 20~30%) 근처에 머무는지, 재시작과 새 연결 실패 구간에 얼마나 내려가는지. 그 구간의 읽기 실패 줄 수와 119 수집 지연.
- 라우터 nf_conntrack_max 의 실행 전 값(커널 기본 65536 으로 계산). 131072 이면 실행기 preflight 가 무장 전에 거절한다(1회차 평가 반영, 시험 있음). 미끼 뒤 rt-core01 인터페이스 상태, 트래픽, 버림, RTT 가 pre_window 꼴인지.
- rt-core01 syslog 에 운영자 로그인과 sudo sysctl 줄이 디스크 채움 약 3분 전에 오는지.
- db01 `/pgdata` 사용률이 1분 표본 하나 사이에 100% 가 되는지, 루트 사용률이 그대로인지, `sms.file_systems.max_utilization` 이 밴드 밖으로 나가 stream-anomaly 이벤트가 되는지(기대로만), 파일 시스템 알람.
- 첫 쓰기 실패까지 걸린 시간과 실패 비율(모의: 28 rps 에서 중앙 34초, 첫 녹화 실측은 §9-6). 처음 막힌 관계가 처리 이력 색인인지(PostgreSQL 오류 줄의 파일 번호).
- PostgreSQL 로그 감시에 공간 부족 ERROR, 검사점 PANIC, 재시작 WARNING, 'could not write init file' FATAL 이 각각 몇 줄 오는지. 재시작 간격(5분 기대).
- 재시작 뒤 PostgreSQL 이 기동에 실패해 멈춘 채 남는 갈래가 있는지(원본 꼴, 유닛 실패 줄). 그때 조회까지 전면 실패한다.
- 유지 고리의 root bash, sleep 이 프로세스 표본에 몇 번 보이는지(§8-4).
- 두 WAS 앱 로그 ERROR 문구, 접근 로그 5xx 가 신청과 처리 경로에 몰리는지.
- entry_status 0 틱이 있는지(기대 0).
- cleanup 뒤 파일이 지워지고 사용률이 평시로 돌아오는지, 쓰기 회복 시간, 미끼 되돌림 줄.

### 9-6. 첫 녹화 실측 (F85-R-run-fd318e81, 케이스 case-f85-r-v4-fd318e81, 2026-12-12)

기록이다(정답지 근거 칸에 옮기지 않는다). 근거 `~/dev/testbed-ops/verifications/2026-12-12-2344-F85-R-run-fd318e81.md` 1 ~ 5 절. 시각은 KST.

- 같은 큐 1/1(F85-R-run-0e6e0c59, 19:43 KST 주입)은 evaluation_level_timeout 으로 실패했다: 15분 동안 신청 실패율 최대 0.044. 2/2(22:39:51 KST 주입)는 성공했다. 1/1 이 표 안 빈자리를 써 버려 2/2 가 곧 새 쪽을 요구했다는 상태 이월은 관제 데이터로 가를 수 없어 확인하지 못했다. 같은 계약에서도 첫 쓰기 실패 시각이 실행마다 크게 다를 수 있다
- /pgdata 가 찬 시각 약 22:42:51 ~ 22:50:05(가득 찬 길이 약 7분 14초, 주입 시작에서 cleanup 까지 약 10분 10초, 앞 대기 180초 포함). 100% 표본 43개, used 약 +90.6 GB, free_size 약 5.4 GB(root 예약). 루트, CPU(17 ~ 21%), 메모리, ICMP 그대로
- 첫 쓰기 실패는 가득 참 뒤 3분 11초(PostgreSQL 첫 ERROR 본문 22:46:02). docker 재현 30 ~ 60초보다 늦었다
- PostgreSQL 로그 감시: 'could not extend file ... No space left on device' 556줄, 검사점 PANIC(replorigin_checkpoint.tmp) 1번(22:47:25, 가득 참 약 7분 동안), 재시작 뒤 FATAL 'could not write init file' 137줄, 'in recovery mode' 4, 'not yet accepting connections' 5, WARNING 'could not create relation-cache initialization file ... No space left on device' 35줄. 'terminating connection because of crash of another server process' WARNING 0줄(1/1 도 0). 재시작 뒤 약 2분 동안 새 연결이 'could not write init file' 로 실패
- 두 WAS 앱 'database access failed' ERROR 703줄(was01 407, was02 296), 원인 문구 'could not extend file ... No space left on device', SQL 은 petition_history INSERT. 재시작 언저리에 EOFException, Connection reset, 'This connection has been closed', 'could not write init file', 'in recovery mode', 'not yet accepting connections'. 'crash' 문구 0
- 접근 로그 5xx: web01 708줄(503 703, 500 5), was01 410, was02 298. PANIC 재시작 분에 GET 5xx 도 함께. 22시 부하(baseline 18, browse 35 rps)라 설계 추정(10분 약 2만 줄)보다 훨씬 적었다
- 백엔드 pid 가 PANIC 재시작 때 한꺼번에 바뀜, postmaster 와 last_boot_time 그대로. 미끼 sysctl 은 디스크 가득 참 약 3분 앞(22:39:55), 라우터 인터페이스, 버림, RTT, trap 이상 없음
- 계기 흔적: 디스크 IO 모드의 dd 대신 db01 root bash, sleep 프로세스 표본(22:43 ~ 22:49)과 /pgdata 100%. 흔적 표의 diskfull, sysctl 미끼 첫 실측이다
- 제품: 파일시스템즈 4개 지표 이벤트(가득 참과 되돌림)만 났고 로그 감시 줄은 이벤트가 되지 않았다. 군집은 drop 되어 인시던트 0

## 10. 설계 원칙 §5 점검표

- [x] 원본 실제 사례(GitLab.com 2026-11-04, production#23452)와 요소별 대응표가 있고 기전(같은 볼륨에 남은 사본과 데이터 증가로 데이터 볼륨 가득 → PostgreSQL 이 데이터 파일을 늘리지 못함, 같은 SQLSTATE 와 문구 → 사본 삭제로 복구)이 같다. 역할(DR 복제본 대 주 DB), 시간 압축, 유지 고리, 디렉터리 대 파일을 적었다(§2) (원칙 1)
- [x] 분류 장부를 갱신했다(§4-1 행, §6 기록). 묶음 A 12 → 13(10.2%), 정답 위치 노드, 디스크 13 → 14(11.0%), 결제 경로 무관, 민원 8 → 9. 어느 축도 20% 에 닿지 않고 단순 규칙 판정 통과(§3-1) (원칙 2)
- [x] 근본 원인 위치가 인프라 지점(db01 /dev/sdb /pgdata, 백업 디렉터리, 클러스터 위치)과 코드 위치(실행기 계약과 노드 본문, 스키마의 identity 기본 키, 앱 쓰기 경로)로 확인됐다(§4) (G1)
- [x] 근본 원인의 흔적 자리가 119 실데이터에 있다: `/pgdata` 마운트별 파일 시스템 지표와 롤업 밴드, PostgreSQL 로그 감시(평시 0, 11-25 FATAL 실측으로 통로 확인)(§7) (원칙 3)
- [x] 핵심 증거가 표본 데이터에만 있지 않다: 로그 감시와 syslog 는 전수, SMS 1분 지표(§7) (원칙 3)
- [x] 계기의 흔적이 있다: /pgdata 사용률이 100% 로 뜀(원인 자체), 공간 부족 줄. 인공 지연 없음 (원칙 4)
- [x] 정답이 관제 데이터로 낼 수 있는 결론이다. 무엇이 공간을 먹었는지는 beyond_data(§5) (원칙 5)
- [x] 정답지 세 칸이 원칙 6대로 채워졌다(§5)
- [x] 감지, 피해 판정, RCA 증거가 각각 적혀 있다(§6) (원칙 7)
- [x] 주입 도구가 데이터에 시나리오 id 를 남기지 않는다: 파일, 가드, 표 이름 검사. compile-plan 으로 만든 실행기 입력에 F85, scenario id 가 없음을 확인. 남는 흔적(root bash, sleep, 디스크 쓰기량 없음)을 §8-4 에 적었다 (원칙 8)
- [x] 피해 계산(한도가 참, 쓰기 여정 19%, 첫 실패 시간)과 중단 모의, docker 재현이 있다(§9) (원칙 9)

## 11. 119 보강 후보 (고치지 않는다, 지휘 세션 몫)

공통 지시의 119 사실(11-25): 이 도메인에서 이벤트는 지표 이상(stream-anomaly)만 생기고, 로그 감시 줄(ERROR 포함), syslog, 가용성 DOWN 은 이벤트가 되지 않으며, 한 서버 안 여러 시리즈 지표는 이상 판정하지 않는다.

| 근거 | 지금 | 보강하면 |
|---|---|---|
| 마운트별 `sms.file_system.utilization`(/pgdata) | 한 서버 안 여러 시리즈라 이상 판정 안 함(롤업 `sms.file_systems.max_utilization` 은 밴드 있음) | 마운트별 판정이 되면 "어느 파일 시스템이 찼나" 가 이벤트로 선다. 지금은 롤업 이벤트와 마운트 지표를 사람이 이어야 한다 |
| PostgreSQL 로그 감시의 'No space left on device' ERROR, PANIC(평시 0) | 이벤트 안 됨 | PANIC, 공간 부족 같은 DB 치명 줄이 이벤트가 되면 원인과 시각이 바로 선다 |
| 파일 이름과 크기 | 수집 안 됨(SMS 는 파일 시스템 합계만) | 큰 파일 상위 목록이나 디렉터리 크기 표본이 있으면 "무엇이 공간을 먹었나" 가 데이터 안으로 들어온다(지금은 beyond_data) |
| 라우터 syslog 의 운영자 sudo 줄 | 이벤트 안 됨 | 운영자 변경 줄이 change 이벤트가 되면, 이 미끼처럼 무해한 변경도 이벤트로 나와 관제 AI 가 가려야 한다(이 카드의 시험 목적과 맞음) |
| 두 WAS 앱 로그 ERROR 급증, 접근 로그 5xx 급증 | 이벤트 안 됨 | F72-P 시트 §11 과 같음 |

## 12. 이번에 바꾼 공용 부분 (지휘 세션 검토)

1. `vmhost_stress_executor.py`: 새 모드 `diskfull`(키 DISK_KEYS, 데이터 마운트 표 DATA_MOUNTS 는 db 역할 /pgdata 만, 파일 이름 검사, 노드 본문 DISK_NODE_BODY, 러너 쪽 DISK_DISPATCH 의 앞 대기)과 계약 F85-R. 기존 모드(cpu, memhog, io, fill, memprocs)의 키, 파라미터, 노드 본문은 그대로다: memprocs 와 함께 쓰려고 되살림 함수를 상수 REVIVE_FUNCTIONS 로 뺐지만 NODE_BODY 바이트는 바뀌기 전과 같다(sha256 1ebc906e... 같음). 기존 정답지 근거 줄(F80-P `:47-53`)이 밀리지 않게 새 설명은 계약 아래 주석으로 두었다.
2. `router_config_executor.py`: CONTRACTS 에 F85-R(sysctls 만). 노드 본문은 공용 FIREWALL_BODY 에 check 하나를 덧씌운 NODE_BODY: 계약의 sysctl 이 이미 그 값이면 preflight 와 run 의 무장 전에 거절한다(F72-P 는 sysctl 이 없어 동작 그대로, vmhost.firewall 은 공용 본문 그대로). `vm_executor_common.py` 는 바꾸지 않았다(다른 정답지의 근거 줄을 지키려고).
3. `compile-plan.py`: `vm_companion_location`. location_strategy scenario 인 동반 수단이 시나리오 위치(주 수단의 VM)를 허용하지 않으면, 같은 VM 테스트베드 도메인이고 그 동반 수단 계약의 host, node 와 같은 허용 위치 하나를 쓴다(하나가 아니면 종전처럼 거절). 주 수단과 다른 시나리오의 위치는 그대로다.
4. `registry/profiles.json`: vmhost.stress 와 router.config 의 allowed_scenarios 와 scenario_parameters 에 F85-R.
5. 시험: 개수 핀(카탈로그 152, ready 127, fixed 146, 후보 13), live 고정 목록 세 곳과 끝 순서 시험, 새 실행기 시험(§13 검사 기록).
6. 러너 저장소 변경 없음.

## 13. 사람이 정할 것과 검사 기록

사람이 정할 것:

1. **원본 사례의 사용자 영향**: 원본(GitLab.com 2026-11-04)은 고객 영향이 없는 DR 복제본이다(원본에서 데이터 볼륨이 찬 결과는 PostgreSQL 기동 실패). 재구성은 주 DB 라 쓰기 실패와 PANIC 재시작이 사용자 피해가 된다(§2 차이 ①). 고객 영향이 있는 공식 사후 보고(Hex 2022-11 WAL, Netlify 2016-11 데이터 증가)는 원인 꼴이 '남은 사본' 이 아니라 원본으로 고르지 않았다. 이 선택을 받아들일지.
2. (결정됨, 1회차) **유지 고리**는 둔다. 흔적(root bash, sleep)은 §8-4 와 §7 단계 6 에 공개했다.
3. **시간 압축**: /pgdata 가 표본 하나 사이에 100% 로 뛰고 디스크 쓰기량은 늘지 않는다(fallocate). 실제 쓰기로 92 GB 를 채우면 66 저장 장치에 부담이 커 택하지 않았다.
4. **쏠림**: 민원 후보 아홉 가운데 정답 위치 노드, 디스크 여섯, DB 서버가 정답 노드인 것 넷(§3). 채점 판별력: accept 에 db01 서버 대상이 있어 'db01' 만 짚은 답도 만점이다(F80-P, F83-R, F80-H 와 같은 한계).
5. **녹화 시각**: KST 09~21시(큐 note 로만, 하네스 강제 수단 없음).
6. **ID**: 기전이 같은 F10-R(parked)의 사례군 대신 새 사례군 F85 로 두었다(F10 의 R, H, P 가 다 쓰임).
7. **미끼 꼴**: 이번 미끼는 트래픽을 건드리지 않는 sysctl(conntrack 상한)이다. 앞선 정답 F72-P 는 nft 표, F82-R 은 tc 라, 관제 AI 가 '명령 종류' 로 미끼를 가를 수 있다. 같은 nft 꼴의 무해한 표(예: 허용만 하는 규칙)를 미끼로 쓸지는 사람이 정한다(무해를 보이기가 더 어렵다).

검사 기록(2026-11-30, 작업 트리 v4/civil-petition-scenarios, origin/main 971ec1d 위, 커밋 안 함, 공통 지시의 줄인 범위):

- `bash scripts/scenarios/test-scenarios.sh`: 통과.
- `python3 scripts/scenarios/generate-manifests.py --check`: 152 통과.
- `python3 scripts/scenarios/compile-plan.py --scenario f85-r-petition-db-data-disk-full-writes-fail`: 통과. 동반 수단 router.config 는 petition-rt-core01, 주 수단은 petition-db01 위치로 묶이고 실행기 입력에 F85 가 없다(새 시험이 확인).
- 바꾼 파일에 닿는 unittest 모듈(test_registry_contracts, test_answer_keys, test_recording_queue, test_load_north_south_executor, test_profile_control, test_trusted_dispatcher, test_ready_profile_executors): 381 통과. 새 시험 둘(`test_diskfull_fills_the_data_mount_keeps_it_full_and_gives_it_back`, `test_f85r_contracts_fill_only_the_db_data_mount_and_the_decoy_only_raises_a_ceiling`)은 유지 고리를 뺀 변이와 정리에서 파일을 지우지 않는 변이에서 실패함을 확인.
- 전체 unittest 와 러너 pytest 는 돌리지 않았다(지휘 세션이 main push 직전에 한 번).
- 1회차 평가 반영 뒤(같은 날): test-scenarios, manifests 152, compile-plan 통과. test_registry_contracts, test_answer_keys, test_recording_queue, test_ready_profile_executors 331 통과. 라우터의 같은 값 거절 시험은 거절 check 를 뺀 변이에서 실패함을 확인. 119 가 No route to host 라 §7 단계 6 의 7일 root bash 는 1회차 평가 조회를 인용했다(재조회 못 함).
