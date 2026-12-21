// ============================================================
// 민원 포털 상주 부하(설계 docs/spec-testbed-vm-3tier.md §5, §2-3 여정 비중)
// ============================================================
// 진입은 웹 앞단 하나(ENTRY_URL = http://<웹>/<앱 경로>). 바깥 사용자처럼 라우터 상향으로 들어온다.
// 여정 비중(§2-3): 민원 신청 8 / 접수번호 조회 30 / 내 민원 목록 25 / 공개 민원 검색 15 /
// 담당자 처리 11 / 통계 화면 6 / 로그인 5. 쓰기 여정은 신청과 처리 19%. 담당자 처리 11 은 처리 능력을 수요
// (신청 8 x 민원당 처리 1.25 번 = 10)의 약 110% 로 둔 값이다(검토 세션 Q23 답 (가)). 그 1 은 통계 화면에서 옮겼다.
// 여정마다 step 태그를 단다. 모니터는 submit(사업 단계)과 lookup(조회 단계)을 따로 센다.
// 모든 요청에 check() 를 달아 기대 상태를 적는다(모니터의 check 필드가 단계 밖 비정상도 센다).
// http_5xx, http_no_response 카운터는 규모 축 판정(scale_verdict.py)이 --summary-export 에서 읽는다.
import http from 'k6/http';
import { check } from 'k6';
import { Counter } from 'k6/metrics';

const ENTRY_URL = __ENV.ENTRY_URL || 'http://127.0.0.1/petition';
const TARGET_RPS = Number(__ENV.TARGET_RPS || 5);
const DURATION = __ENV.DURATION || '1h';
const PRE_ALLOCATED_VUS = Number(__ENV.PRE_ALLOCATED_VUS || 40);
const MAX_VUS = Number(__ENV.MAX_VUS || 150);
const BASE_SEED = Number(__ENV.LOADGEN_SEED || 42);

// 읽기 부하(설계 §5 읽기 부하, 2026-12-09 사용자 결정 "db01 CPU 가 눈에 보이게 일하는 수준"). 로그인 없는 바깥 방문자의
// 조회만 더한다(접수번호 조회, 공개 민원 검색, 통계 화면). 쓰기(신청, 담당자 처리)와 로그인은 baseline 그대로라 하루 신청 수,
// 처리 능력 110%, 시드의 정상 상태 꼴, 보관 배치 양이 바뀌지 않는다. READ_TARGET_RPS 가 0 이면(기본, 동반 부하 실행기의
// 두 번째 k6 실행) 이 시나리오는 없고 예전과 같다.
const READ_TARGET_RPS = Number(__ENV.READ_TARGET_RPS || 0);
const READ_PRE_ALLOCATED_VUS = Number(__ENV.READ_PRE_ALLOCATED_VUS || 20);

const scenarios = {
    baseline: {
        executor: 'constant-arrival-rate',
        rate: TARGET_RPS,
        timeUnit: '1s',
        duration: DURATION,
        preAllocatedVUs: PRE_ALLOCATED_VUS,
        maxVUs: MAX_VUS,
    },
};
if (READ_TARGET_RPS > 0) {
    scenarios.browse = {
        executor: 'constant-arrival-rate',
        exec: 'browse',
        rate: READ_TARGET_RPS,
        timeUnit: '1s',
        duration: DURATION,
        preAllocatedVUs: READ_PRE_ALLOCATED_VUS,
        maxVUs: MAX_VUS,
    };
}

export const options = {
    scenarios,
    // 배경 부하라 개별 요청 실패로 실행을 실패시키지 않는다. 시스템 태그는 k6 v0.57.0 기본값에서 url, name 만 뺀다(줄 수를 지키려 한 줄에 둠): 접수번호, 검색어로 요청마다 값이 달라 태그 조합마다 시계열이 생기고 1시간 실행 안에 반복 수만큼 메모리가 쌓였다(12-12 T 부하기 k6 1.6G OOM). loadgen_monitor.py 가 읽는 status, error_code, scenario, check 와 사용자 태그 step 은 그대로다.
    thresholds: {}, systemTags: ['proto', 'subproto', 'status', 'method', 'group', 'check', 'error', 'error_code', 'tls_version', 'scenario', 'service', 'expected_response'],
    // 접근 로그에 부하 도구 이름(k6 기본 User-Agent)이 남지 않게 흔한 브라우저 값을 쓴다(리뷰 지적 8).
    userAgent: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36',
    summaryTrendStats: ['avg', 'p(50)', 'p(95)', 'p(99)', 'max'],
};

const serverErrors = new Counter('http_5xx');
const noResponse = new Counter('http_no_response');

// 시드 값과 맞춘 상수(db/seed.sql).
const SEED_PETITIONS = 2000000;
const CITIZENS = 49700;
const STAFF = 300;
const DEPARTMENTS = 300;
const SEED_PASSWORD = 'Passw0rd!';
const CATEGORIES = ['road', 'traffic', 'environment', 'building', 'welfare', 'tax', 'sanitation', 'etc'];
const KEYWORDS = ['보도블록', '가로등', '주정차', '소음', '쓰레기', '악취', '포트홀', '정류장', '공원', '하수구',
    '현수막', '누수', '횡단보도', '자전거', '체납', '방역', '노점', '먼지', '주차장', '가지치기'];
const TIMEOUT = '10s';

// 접수번호 조회 번호 고르기(설계 docs/spec-testbed-vm-3tier.md §5, 검토 세션 Q22 답 (가)).
// 원표는 가장 최근 번호부터 보존 건수 상한(200만)만큼을 담는다(보관 배치가 가장 오래된 것부터 옮긴다).
// 그래서 가장 최근 번호에서 뒤로 거리를 재어, 지금 원표에 있는 범위 안에서 최근 쪽에 무게를 두고 고른다.
// 가장 최근 번호는 실행(1시간)마다 setup() 이 공개 민원 검색 한 번으로 읽고, 가상 사용자가 자기 신청 응답의
// 번호로 올린다. 없는 번호 조회(오타, 오래된 번호)는 첫날부터 고정 1% 다(가정, 고정. 바꾸지 않는다).
const LOOKUP_NOT_FOUND_RATE = 0.01;
const LOOKUP_RECENT_MEAN = 200000;     // 가장 최근 번호에서 거리의 평균(기본 부하의 하루 신청 약 12만의 1.6일치)
const LOOKUP_LIVE_SPAN = 1500000;      // 거리 상한. 원표 200만보다 작게 두어 번호 틈과 한 시간 묵은 최근 번호를 덮는다
const LOOKUP_MISSING_BASE = 90000000;  // 이 테스트베드가 닿지 않는 번호대(하루 약 12만이면 약 2년 뒤)

// 재현성: VU 마다 갈라진 고정 시드(commerce/loadgen/script.js 와 같은 mulberry32).
function mulberry32(seed) {
    let s = seed >>> 0;
    return function () {
        s = (s + 0x6d2b79f5) | 0;
        let t = Math.imul(s ^ (s >>> 15), 1 | s);
        t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
}
const rand = mulberry32(BASE_SEED + (__VU || 0) * 7919);
function randInt(min, max) { return Math.floor(rand() * (max - min + 1)) + min; }
function pick(items) { return items[randInt(0, items.length - 1)]; }
function pad(n, width) { return String(n).padStart(width, '0'); }
function day(offsetDays) {
    const d = new Date(Date.now() - offsetDays * 86400000);
    return d.toISOString().slice(0, 10);
}

// 이 가상 사용자가 본 가장 최근 접수번호(자기 신청 응답, setup() 이 못 읽은 실행에서는 공개 민원 검색 응답도). setup() 값과 큰 쪽을 쓴다.
let ownNewest = 0;

function receiptNumber(text) {
    const match = /^CP([0-9]{8})$/.exec(String(text || ''));
    return match ? Number(match[1]) : 0;
}

// 위 상수의 규칙 하나. 거리는 평균 LOOKUP_RECENT_MEAN 의 지수 분포이고 상한을 넘으면 다시 뽑는다.
function pickReceiptNumber(newest) {
    if (rand() < LOOKUP_NOT_FOUND_RATE) return LOOKUP_MISSING_BASE + randInt(0, 9999999);
    let distance = LOOKUP_LIVE_SPAN;
    while (distance >= LOOKUP_LIVE_SPAN) distance = Math.floor(-Math.log(1 - rand()) * LOOKUP_RECENT_MEAN);
    return Math.max(1, newest - distance);
}

// 실행 시작에 한 번: 오늘과 어제의 공개 민원을 "민원"(부하기 신청 제목의 낱말)으로 찾아 가장 최근 번호를 읽는다. 성공했지만
// 빈 목록이면 시드 하한을 쓴다(새 설치 경로. 장애가 빈 목록을 만들면 씨앗 번호 조회가 날 수 있다). 읽지 못하면 0(모름, 파일 끝 setupFailed).
export function setup() {
    let newest = SEED_PETITIONS;
    const res = http.get(`${ENTRY_URL}/api/public/petitions?keyword=${encodeURIComponent('민원')}&from=${day(1)}&to=${day(0)}&page=0`,
        { tags: { step: 'setup' }, timeout: TIMEOUT });
    const rows = res.status === 200 ? receiptRows(res) : null;
    if (rows === null) return setupFailed(res);
    for (const row of rows) newest = Math.max(newest, receiptNumber(row.receipt_no));
    return { newest };
}

// VU 마다 시민 하나, 담당자 하나의 세션을 따로 둔다(쿠키 단지 둘).
const citizenJar = new http.CookieJar();
const staffJar = new http.CookieJar();
// 로그인 여정(5%)마다 시민 또는 담당자 가운데 하나를 다른 사람으로 바꾼다(설계 §5). 가상 사용자 수(40~150)만큼의
// 사람만 쓰면 신청이 그 몇십 명에게 몰리고 그 몇십 부서만 처리되어, 나머지 부서의 열린 건이 끝없이 쌓인다.
let citizenId = randInt(1, CITIZENS);
let staffIndex = randInt(1, STAFF);
let citizenLoggedIn = false;
let staffLoggedIn = false;

function record(res, step, expected) {
    if (res.status >= 500) serverErrors.add(1, { step });
    if (res.status === 0) noResponse.add(1, { step });
    check(res, { [`${step} status`]: (r) => expected.includes(r.status) });
    return res;
}

function jsonParams(step, jar) {
    return { headers: { 'Content-Type': 'application/json' }, tags: { step }, jar, timeout: TIMEOUT };
}

function login(jar, loginId, step) {
    const res = http.post(`${ENTRY_URL}/api/login`, JSON.stringify({ loginId, password: SEED_PASSWORD }),
        jsonParams(step, jar));
    record(res, step, [200]);
    return res.status === 200;
}

function ensureCitizen() {
    if (!citizenLoggedIn) citizenLoggedIn = login(citizenJar, `citizen${pad(citizenId, 5)}`, 'login');
    return citizenLoggedIn;
}

function ensureStaff() {
    if (!staffLoggedIn) staffLoggedIn = login(staffJar, `staff${pad(staffIndex, 3)}`, 'login');
    return staffLoggedIn;
}

function submit() {
    if (!ensureCitizen()) return;
    const attachments = rand() < 0.3 ? [{ fileName: `photo_${randInt(1, 999999)}.jpg`, sizeBytes: randInt(50000, 900000) }] : [];
    const keyword = pick(KEYWORDS);
    const res = http.post(`${ENTRY_URL}/api/petitions`, JSON.stringify({
        deptId: randInt(1, DEPARTMENTS),
        category: pick(CATEGORIES),
        title: `${keyword} 관련 민원`,
        body: `${keyword} 문제로 불편합니다. 현장 확인 후 조치하여 주시기 바랍니다.`,
        isPublic: rand() < 0.6,
        attachments,
    }), jsonParams('submit', citizenJar));
    if (res.status === 401) citizenLoggedIn = false;
    record(res, 'submit', [200]);
    if (res.status === 200) ownNewest = Math.max(ownNewest, receiptNumber(res.json('receipt_no')));
}

function lookup(data) {
    if (!knowsNewest(data)) return skipLookup(); // 원표 범위의 최근 쪽으로, 1% 는 없는 번호(404 는 정상 결과다).
    const newest = Math.max((data && data.newest) || SEED_PETITIONS, ownNewest);
    const receipt = `CP${pad(pickReceiptNumber(newest), 8)}`;
    const res = http.get(`${ENTRY_URL}/api/petitions/${receipt}`, { tags: { step: 'lookup' }, timeout: TIMEOUT });
    record(res, 'lookup', [200, 404]);
}

function myList() {
    if (!ensureCitizen()) return;
    const span = randInt(30, 90);
    const res = http.get(`${ENTRY_URL}/api/my/petitions?from=${day(span)}&to=${day(0)}&page=0`,
        { tags: { step: 'my-list' }, jar: citizenJar, timeout: TIMEOUT });
    if (res.status === 401) citizenLoggedIn = false;
    record(res, 'my-list', [200]);
}

function publicSearch(data) {
    const span = randInt(7, 30);
    const res = http.get(
        `${ENTRY_URL}/api/public/petitions?keyword=${encodeURIComponent(pick(KEYWORDS))}&from=${day(span)}&to=${day(0)}&page=0`,
        { tags: { step: 'search' }, timeout: TIMEOUT });
    learnNewest(data, record(res, 'search', [200]));
}

function staffProcess() {
    if (!ensureStaff()) return;
    const inbox = http.get(`${ENTRY_URL}/api/staff/petitions?size=10`, { tags: { step: 'inbox' }, jar: staffJar, timeout: TIMEOUT });
    if (inbox.status === 401) staffLoggedIn = false;
    record(inbox, 'inbox', [200]);
    if (inbox.status !== 200) return;
    const items = inbox.json();
    if (!items.length) {
        // 자기 부서 함이 비었으면 다음 처리 여정은 다른 부서 담당자로 한다. 가상 사용자 하나가 한 부서 담당자로 오래
        // 머물면 비운 부서에서 처리 여정을 헛쓰고(12-07 하루 함 조회의 약 29% 가 빈 함) 다른 부서의 열린 건이 쌓여,
        // 처리 능력 110%(Q23)가 실제로는 수요보다 작아졌다. 열린 건이 하루 약 2만 3천씩 늘어 담당자 함 질의가
        // 1.5초까지 느려졌다(v4 SESREP 2026-12-08). 시드 모의(처리 여정마다 부서가 고르게 돈다)와 같은 꼴로 맞춘다.
        staffIndex = randInt(1, STAFF);
        staffLoggedIn = false;
        return;
    }
    const target = pick(items);
    // 열린 민원 하나를 처리한다. 접수 상태면 25% 는 처리 중으로, 나머지는 바로 답변 완료. 민원당 처리가 평균 1.25 번
    // 들어 처리 수요는 여정의 10%, 처리 여정 11% 는 그 약 110% 다(Q23 답 (가)). 열린 건이 없으면 함 조회만 하고 끝난다.
    const action = target.status === 'RECEIVED' && rand() < 0.25 ? 'ACCEPT' : 'ANSWER';
    const res = http.post(`${ENTRY_URL}/api/staff/petitions/${target.petition_id}/process`,
        JSON.stringify({ action, note: '현장 확인 후 조치하였습니다.' }), jsonParams('process', staffJar));
    // 다른 담당자가 먼저 처리한 경우(409)는 정상 결과다.
    record(res, 'process', [200, 409]);
}

// 구절 검색(읽기 부하 전용): 낱말 하나가 아니라 몇 낱말을 붙인 구체적인 구절로 찾는다. 실제 포털에서 흔한 꼴이고, 이 앱은
// 전문 색인 없이 제목 LIKE 와 기간 색인으로 찾으므로(§2-3) 맞는 행이 적은 구절은 기간 안의 공개 민원을 거의 다 읽는다.
// 구절은 시드 제목("<낱말> <뜻> (<동네>)")에도 부하기 제목("<낱말> 관련 민원")에도 없는 꼴로 골라(시험이 묶는다), 골든 복원
// 뒤 원표가 시드 행에서 부하기 행으로 바뀌는 16일 동안에도 한 번에 읽는 행 수가 기간 안 공개 행 수(하루 약 7만 3천)로
// 같다. 기간은 최근 1~4일이다. 원표 크기가 보존 상한으로 묶여 있어(§2-3) 이 질의의 비용이 날마다 같다. 로컬 PostgreSQL 16
// (200만 시드, 4 vCPU) 실측 실행 시간: 1일 45ms(색인 역순 훑기), 3일 68ms, 7일 157ms(병렬 작업자 2), 30일 381ms.
const PHRASE_SUFFIXES = ['개선 요청', '재발 신고', '보수 일정', '처리 기한', '담당 부서 문의'];
const PHRASE_SPAN_MIN_DAYS = 1;
const PHRASE_SPAN_MAX_DAYS = 4;

function phraseSearch() {
    const span = randInt(PHRASE_SPAN_MIN_DAYS, PHRASE_SPAN_MAX_DAYS);
    const phrase = `${pick(KEYWORDS)} ${pick(PHRASE_SUFFIXES)}`;
    const res = http.get(
        `${ENTRY_URL}/api/public/petitions?keyword=${encodeURIComponent(phrase)}&from=${day(span)}&to=${day(0)}&page=0`,
        { tags: { step: 'search' }, timeout: TIMEOUT });
    record(res, 'search', [200]);
}

function stats() {
    const month = day(randInt(0, 60)).slice(0, 7);
    const res = http.get(`${ENTRY_URL}/api/stats/departments?month=${month}`, { tags: { step: 'stats' }, timeout: TIMEOUT });
    record(res, 'stats', [200]);
}

function relogin() {
    // 요청 수는 그대로 로그인 하나다. 반은 다른 시민으로, 반은 다른 담당자(다른 부서)로 다시 로그인한다.
    if (rand() < 0.5) {
        citizenId = randInt(1, CITIZENS);
        citizenLoggedIn = login(citizenJar, `citizen${pad(citizenId, 5)}`, 'login');
    } else {
        staffIndex = randInt(1, STAFF);
        staffLoggedIn = login(staffJar, `staff${pad(staffIndex, 3)}`, 'login');
    }
}

// 누적 비중표(합 100).
const JOURNEYS = [
    [8, submit],
    [38, lookup],
    [63, myList],
    [78, publicSearch],
    [89, staffProcess],
    [95, stats],
    [100, relogin],
];

export default function (data) {
    const roll = rand() * 100;
    for (const [limit, journey] of JOURNEYS) {
        if (roll < limit) {
            journey(data);
            return;
        }
    }
}

// 읽기 부하 여정의 누적 비중표(합 100). 로그인이 없는 조회만이다. 같은 꼴의 줄을 JOURNEYS 와 나눠 읽도록 표 이름으로
// 구역을 가른다(design_load.py, 시험).
// 구절 검색 15 는 baseline 과 합친 전체 요청의 약 10% 다(읽기 60 x 15% = 9, 전체 90 의 10%, 시각마다 같은 비). 5% 근처면
// 전체 p95 가 구절 검색과 나머지 사이를 오가 창마다 흔들리므로 그 위로 둔다(설계 §5 읽기 부하).
const READ_JOURNEYS = [
    [45, lookup],
    [80, publicSearch],
    [95, phraseSearch],
    [100, stats],
];

export function browse(data) {
    const roll = rand() * 100;
    for (const [limit, journey] of READ_JOURNEYS) {
        if (roll < limit) {
            journey(data);
            return;
        }
    }
}

// setup() 이 가장 최근 번호를 못 읽은 실행(2026-12-12 사용자 결정).
// 장애 중에 k6 실행(1시간)이 새로 시작해 setup() 의 공개 검색이 실패하거나 응답 없음이면, 예전에는 시드의 가장 최근 번호
// (200만)를 그대로 썼다. 원표는 가장 최근 번호에서 200만 건만 담으므로(보관 배치) 그 번호대는 이미 옮겨져, 신청하지 않는
// 가상 사용자(browse 전부)의 조회가 그 한 시간 내내 404 가 되어 조회 비정상 비율(404 도 셈)이 장애와 상관없이 높게 남았다.
// 이제는 setup() 이 실패를 0(모름)으로 넘기고, 가장 최근 번호를 모르는 가상 사용자는 그 반복의 조회를 보내지 않는다(조회
// 여정의 반복은 그대로 돌고 HTTP 요청만 없다). 200 이지만 빈 목록은 실패로 보지 않고 예전처럼 시드 하한을 쓴다: 원표가 시드만
// 있는 새 설치의 첫 실행 경로다. 남은 경로: 장애가 공개 검색을 200 빈 목록으로 만들면 그 실행은 씨앗 번호 조회가 날 수 있다.
// 번호는 가상 사용자가 어차피 받는 응답에서 다시 얻는다: 자기 신청 응답(예전과 같음)과, 이 실행에서만 공개 민원 검색 응답(최근
// 접수부터 정렬)의 가장 큰 접수번호. 구절 검색은 맞는 행이 거의 없어(위 구절 검색 설명) 쓰지 않는다. 새 요청은 없다.
// setup() 안에서 다시 묻지 않는 까닭: 실행은 setup() 이 끝나야 도착률 시나리오를 시작하고 entrypoint 가 실행을 쉼 없이
// 잇는다. 기다리며 다시 묻는 만큼 이 실행과 뒤의 모든 실행 시작이 늦어져(반복 시작 위상이 옮겨 감) 장애가 그보다 길면
// 어차피 대체 값이 필요하며, 다시 묻는 요청은 장애 중인 경로에 요청을 더한다.
// 대가: 장애가 공개 검색까지 막는 동안 실행이 새로 시작하면, 첫 검색이나 신청이 성공할 때까지 그 가상 사용자의 조회 요청이
// 없다(장애 중 조회 경로의 실패 표본이 그만큼 빠진다). 그래서 장애 구간이 실행 시작을 품지 않게 하는 운영 쪽 점검은 그대로 둔다.
// 셀 수: loadgen_setup_failed(실행마다 0 또는 1), lookup_skipped(건너뛴 조회 반복 수). k6 끝 요약과 --out 흐름에 남고,
// setup() 실패는 부하기 유닛 로그에 한 줄 남는다. setup() 이 읽은 평시 실행은 이 칸들이 0 이고 요청, 난수 순서가 예전과 같다.
const setupFailures = new Counter('loadgen_setup_failed');
const lookupsSkipped = new Counter('lookup_skipped');

// 공개 검색 응답의 행 목록. 본문이 목록이 아니면 null(못 읽음).
function receiptRows(res) {
    try {
        const rows = res.json();
        return Array.isArray(rows) ? rows : null;
    } catch (e) {
        return null;
    }
}

function setupFailed(res) {
    setupFailures.add(1);
    console.warn(`[loadgen] setup newest receipt unknown (status=${res.status}${res.error ? ` error=${res.error}` : ''}), lookups wait for a known number`);
    return { newest: 0 };
}

function knowsNewest(data) {
    return Boolean(data && data.newest) || ownNewest > 0;
}

function skipLookup() {
    lookupsSkipped.add(1);
}

// setup() 이 못 읽은 실행에서만 공개 민원 검색 응답의 가장 큰 접수번호로 ownNewest 를 올린다(평시 실행은 손대지 않는다).
function learnNewest(data, res) {
    if (data && data.newest) return;
    if (res.status !== 200) return;
    for (const row of receiptRows(res) || []) ownNewest = Math.max(ownNewest, receiptNumber(row.receipt_no));
}
