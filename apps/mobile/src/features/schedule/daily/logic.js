// 데일리 체크의 순수 로직. 화면·저장소와 떨어져 있어 node:test 로 시험한다(tests/schedule_daily.test.js).
// 요일 키는 월요일부터 시작한다(화면의 월~일 순서와 같다). 날짜 키는 "YYYY-MM-DD", 시각은 "HH:MM"(24시간)이다.

export const WEEK_DAYS = [
  { key: "mon", label: "월" },
  { key: "tue", label: "화" },
  { key: "wed", label: "수" },
  { key: "thu", label: "목" },
  { key: "fri", label: "금" },
  { key: "sat", label: "토" },
  { key: "sun", label: "일" },
];

const DAY_KEYS = WEEK_DAYS.map((d) => d.key);
export const ALL_DAYS = [...DAY_KEYS];
export const WEEKDAYS = ["mon", "tue", "wed", "thu", "fri"];
export const WEEKEND = ["sat", "sun"];

// 줄 높이는 고정이다. 끌기(드래그)의 위치 계산이 이 값에 기대므로 화면에서 이 값으로만 그린다.
export const ROW_HEIGHT = 72;
export const ROW_GAP = 10;
export const TAB_ROW_HEIGHT = 64;
export const TAB_ROW_GAP = 12;

const pad = (n) => String(n).padStart(2, "0");

/** "YYYY-MM-DD" 의 요일 키(mon~sun). */
export function weekdayKeyOf(dateKey) {
  const [y, m, d] = dateKey.split("-").map(Number);
  const jsDay = new Date(y, m - 1, d).getDay(); // 일요일이 0
  return DAY_KEYS[(jsDay + 6) % 7];
}

/** "11월 2일 월요일" 같은 머리글 글자. */
export function formatDayLabel(dateKey) {
  const [, m, d] = dateKey.split("-").map(Number);
  const weekLabel = WEEK_DAYS.find((x) => x.key === weekdayKeyOf(dateKey)).label;
  return `${m}월 ${d}일 ${weekLabel}요일`;
}

/** 항목의 반복 요일에 이 날짜가 들어 있는가. */
export function isScheduledOn(item, dateKey) {
  return Array.isArray(item.days) && item.days.includes(weekdayKeyOf(dateKey));
}

/** 오늘(이 날짜) 목록에 나올 항목만 거른다. 순서는 그대로다. */
export function todayItemsOf(items, dateKey) {
  return items.filter((item) => isScheduledOn(item, dateKey));
}

export const isCount = (item) => item.type === "count";

/**
 * 완료 판정. 한 번 체크는 done 이 켜졌는지, 횟수 세기는 횟수가 하루 목표에 닿았는지로 본다.
 * @param {{ type: string, goal: number }} item
 * @param {{ done?: boolean, count?: number } | undefined} entry
 */
export function isDone(item, entry) {
  if (!entry) return false;
  if (isCount(item)) return (entry.count ?? 0) >= item.goal;
  return Boolean(entry.done);
}

/** 한 번 체크를 누른다(켜져 있으면 끈다). now 는 "HH:MM". */
export function applyCheck(entry, now) {
  const done = !entry?.done;
  return { done, count: 0, doneAt: done ? now : null };
}

/** 횟수를 delta 만큼 바꾼다. 0 과 목표 사이에 머문다. 목표에 처음 닿은 시각을 기록한다. */
export function applyStep(item, entry, delta, now) {
  const next = Math.max(0, Math.min(item.goal, (entry?.count ?? 0) + delta));
  const done = next >= item.goal;
  return { done, count: next, doneAt: done ? (entry?.doneAt ?? now) : null };
}

/**
 * 완료 수 / 전체 수 와 퍼센트.
 * @param {object[]} items
 * @param {(item: object) => object | undefined} entryOf 항목의 오늘 기록
 */
export function progressOf(items, entryOf) {
  const total = items.length;
  const done = items.filter((item) => isDone(item, entryOf(item))).length;
  return { done, total, pct: total ? Math.round((done / total) * 100) : 0 };
}

/** 가족에게 보이기가 켜진 항목 중 오늘 해당하는 것. 각 항목에 entry(오늘 기록)가 들어 있다고 본다. */
export function familyRowsOf(items, dateKey) {
  return items.filter((item) => item.shareWithFamily && isScheduledOn(item, dateKey));
}

/** 오늘 완료된 항목 중 가장 늦은 완료 시각("HH:MM"), 없으면 null. */
export function lastRecordOf(rows) {
  const times = rows
    .filter((row) => isDone(row, row.entry) && row.entry?.doneAt)
    .map((row) => row.entry.doneAt)
    .sort();
  return times.length ? times[times.length - 1] : null;
}

/** 탭 라벨. "엄마 3/3" 형식. */
export const tabLabel = (name, done, total) => `${name} ${done}/${total}`;

/**
 * 가족 탭 순서와 숨김 목록을 가족 구성원 목록에 맞춘다. 나(me)는 탭 줄 맨 앞에 고정이라 여기 들어오지 않는다.
 * 새로 생긴 구성원은 뒤에 붙고, 없어진 구성원은 빠진다.
 * @param {{ order?: string[], hidden?: string[] } | null | undefined} saved
 * @param {string[]} familyIds 가족 구성원 id(나 제외)
 * @returns {{ order: string[], hidden: string[] }}
 */
export function normalizeTabs(saved, familyIds) {
  const known = new Set(familyIds);
  const order = [];
  for (const id of [...(saved?.order ?? []), ...familyIds]) {
    if (known.has(id) && !order.includes(id)) order.push(id);
  }
  const hidden = [...new Set(saved?.hidden ?? [])].filter((id) => known.has(id));
  return { order, hidden };
}

/** 탭 줄에 보이는 가족 id(순서대로, 숨긴 것 제외). */
export const visibleTabIds = (tabs) => tabs.order.filter((id) => !tabs.hidden.includes(id));

export function hideTab(tabs, id) {
  return tabs.hidden.includes(id) ? tabs : { ...tabs, hidden: [...tabs.hidden, id] };
}

export function showTab(tabs, id) {
  return { ...tabs, hidden: tabs.hidden.filter((x) => x !== id) };
}

// ── 끌어서 순서 바꾸기 ──────────────────────────────────────────────

/** 목록에서 from 자리의 것을 to 자리로 옮긴 새 배열. 범위 밖이거나 같으면 그대로 돌려준다. */
export function moveIndex(list, from, to) {
  if (from === to || from < 0 || to < 0 || from >= list.length || to >= list.length) return list;
  const next = list.slice();
  const [picked] = next.splice(from, 1);
  next.splice(to, 0, picked);
  return next;
}

/**
 * 전체 순서 중 보이는 id 들의 자리에 nextVisible 을 차례로 채운다. 보이지 않는 id 는 제자리다.
 * 예: order [a,x,b], visible [a,b] → nextVisible [b,a] 이면 [b,x,a].
 */
export function placeVisible(order, visibleIds, nextVisible) {
  const visible = new Set(visibleIds);
  let k = 0;
  return order.map((id) => (visible.has(id) ? nextVisible[k++] : id));
}

/**
 * 내 항목에서 오늘 보이는 것끼리 from 번째를 to 번째로 옮긴다. 요일이 안 맞는 항목은 제자리다.
 * @param {{ id: string }[]} items 전체 항목
 * @param {string[]} visibleIds 오늘 화면에 보이는 항목 id(화면 순서)
 */
export function reorderVisibleItems(items, visibleIds, from, to) {
  const ids = visibleIds.filter((id) => items.some((item) => item.id === id));
  const nextIds = placeVisible(
    items.map((item) => item.id),
    ids,
    moveIndex(ids, from, to),
  );
  return nextIds.map((id) => items.find((item) => item.id === id));
}

/** 가족 탭 순서에서 보이는 탭끼리 from 번째를 to 번째로 옮긴다(숨긴 탭은 제자리). */
export function reorderTabs(tabs, from, to) {
  const visible = visibleTabIds(tabs);
  const order = placeVisible(tabs.order, visible, moveIndex(visible, from, to));
  return { ...tabs, order };
}

/**
 * 끄는 중인 줄이 놓일 자리(인덱스). 처음 자리(from)에서 손가락이 움직인 만큼(dy) 줄 간격(stride)으로 환산해 0~count-1 안에 가둔다.
 */
export function dragTargetIndex(from, dy, stride, count) {
  if (count <= 0 || stride <= 0) return 0;
  const raw = from + Math.round(dy / stride);
  return Math.max(0, Math.min(count - 1, raw));
}

/**
 * 끌지 않는 줄이 자리를 비켜 줄 만큼의 세로 이동(px). 끌던 줄이 from 에서 to 로 가면,
 * 그 사이에 있던 줄들이 한 칸씩 반대쪽으로 밀린다.
 */
export function shiftOffset(index, from, to, stride) {
  if (from === to) return 0;
  if (from < to && index > from && index <= to) return -stride;
  if (to < from && index >= to && index < from) return stride;
  return 0;
}

// ── 반복 요일 빠른 선택 ─────────────────────────────────────────────

export const DAY_PRESETS = [
  { key: "weekdays", label: "평일만" },
  { key: "weekend", label: "주말만" },
  { key: "all", label: "모두 선택" },
  { key: "none", label: "선택 해제" },
];

/** 빠른 선택 칩을 누르면 바뀌는 요일 목록. */
export function presetDays(key) {
  if (key === "weekdays") return [...WEEKDAYS];
  if (key === "weekend") return [...WEEKEND];
  if (key === "all") return [...ALL_DAYS];
  return [];
}

/** 지금 고른 요일이 어느 빠른 선택과 같은지(같지 않으면 null). 칩의 눌린 표시에 쓴다. */
export function matchDayPreset(days) {
  const set = new Set(days);
  for (const preset of DAY_PRESETS) {
    const want = presetDays(preset.key);
    if (want.length === set.size && want.every((d) => set.has(d))) return preset.key;
  }
  return null;
}

/** "2" "8잔" "30분" → { goal, unit }. 1 이상 4자리 이하의 숫자가 앞에 와야 한다. 안 맞으면 null. */
export function parseGoal(text) {
  const m = String(text ?? "").trim().match(/^(\d{1,4})\s*(.*)$/);
  if (!m) return null;
  const goal = Number(m[1]);
  if (goal < 1) return null;
  return { goal, unit: m[2].trim() };
}

export const formatGoal = (goal, unit = "") => `${goal}${unit}`;

/** 하루 목표 글자를 delta 만큼 바꾼 글자. 단위는 그대로 둔다. 1 아래로는 내려가지 않는다. */
export function stepGoalText(text, delta) {
  const parsed = parseGoal(text) ?? { goal: 1, unit: "" };
  return formatGoal(Math.max(1, Math.min(9999, parsed.goal + delta)), parsed.unit);
}

/** 항목 저장 전 검사. 첫 번째 잘못된 점 하나만 알려 준다. */
export function validateItem(draft) {
  if (!draft.name?.trim()) return { ok: false, error: "이름을 적어 주세요" };
  if (!draft.days?.length) return { ok: false, error: "반복할 요일을 하나 이상 골라 주세요" };
  if (draft.type === "count" && !parseGoal(draft.goalText)) {
    return { ok: false, error: "하루 목표는 1 이상의 숫자로 적어 주세요" };
  }
  return { ok: true, error: "" };
}

/**
 * 화면 입력을 저장할 항목 모양으로 바꾼다. 요일은 월~일 순서로 정리하고, 한 번 체크는 목표 1·단위 없음이다.
 * @param {{ id?: string, name: string, type: "check" | "count", goalText?: string, days: string[], alarm?: boolean, shareWithFamily?: boolean }} draft
 */
export function buildItem(draft) {
  const count = draft.type === "count";
  const parsed = count ? parseGoal(draft.goalText) : null;
  return {
    id: draft.id,
    name: draft.name.trim(),
    type: count ? "count" : "check",
    goal: count ? parsed.goal : 1,
    unit: count ? parsed.unit : "",
    days: DAY_KEYS.filter((k) => draft.days.includes(k)),
    alarm: Boolean(draft.alarm),
    shareWithFamily: Boolean(draft.shareWithFamily),
  };
}

/** 반복 요일 줄 글자: 매일 / 평일만 / "월·수·금". */
export function daysLabel(days) {
  const set = new Set(days);
  if (ALL_DAYS.every((d) => set.has(d))) return "매일";
  if (set.size === WEEKDAYS.length && WEEKDAYS.every((d) => set.has(d))) return "평일만";
  return WEEK_DAYS.filter((d) => set.has(d.key))
    .map((d) => d.label)
    .join("·");
}

/** 내 항목 편집 줄의 설명. "체크 · 매일", "횟수 · 하루 8잔 · 평일만". */
export function itemDescription(item) {
  if (isCount(item)) return `횟수 · 하루 ${formatGoal(item.goal, item.unit)} · ${daysLabel(item.days)}`;
  return `체크 · ${daysLabel(item.days)}`;
}

/**
 * 항목 줄 아래 한 줄 글자.
 * @param {{ type: string, goal: number, unit: string }} item
 * @param {{ done?: boolean, count?: number, doneAt?: string | null } | undefined} entry
 * @param {{ family?: boolean }} [options] family 면 가족 탭 문구를 쓴다
 */
export function itemSubText(item, entry, { family = false } = {}) {
  if (isCount(item)) return `하루 ${formatGoal(item.goal, item.unit)} 목표`;
  if (isDone(item, entry)) return entry.doneAt ? `${formatClock(entry.doneAt)} 완료` : "완료";
  return family ? "아직 기록이 없어요" : "아직이에요";
}

/** "08:10" → "오전 8:10". 없으면 빈 글자. */
export function formatClock(hhmm) {
  if (!hhmm) return "";
  const [h, m] = hhmm.split(":").map(Number);
  const ampm = h < 12 ? "오전" : "오후";
  const h12 = h % 12 === 0 ? 12 : h % 12;
  return `${ampm} ${h12}:${pad(m)}`;
}

/** 지금 시각을 "HH:MM" 으로. */
export function nowClock(date = new Date()) {
  return `${pad(date.getHours())}:${pad(date.getMinutes())}`;
}
