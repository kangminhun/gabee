import AsyncStorage from "@react-native-async-storage/async-storage";

import { FAMILY_ITEMS_MOCK, SEED_ENTRIES, SEED_ITEMS } from "./mock";

// 데일리 체크의 모든 저장·조회가 모인 자리. 지금은 이 폰(AsyncStorage)에만 저장하고, 가족 기록은 mock 이다.
// 서버가 생기면 이 파일의 함수 본문만 서버 호출로 바꾸면 된다(화면은 여기 함수만 부른다).
// 키에 .v1 을 붙이고, 사용자 id(scope)별로 따로 둔다. 읽기·쓰기가 실패해도 화면은 계속 동작한다.

const keyOf = (name, scope) => `gabee.schedule.daily.${name}.v1.${scope}`;

// 쓰기는 한 줄로 세운다. 빠르게 여러 번 눌러도 읽고-고치고-쓰기가 서로 겹치지 않게 한다.
let queue = Promise.resolve();
function serial(task) {
  const run = queue.then(task, task);
  queue = run.catch(() => {});
  return run;
}

async function readJson(key, fallback) {
  try {
    const raw = await AsyncStorage.getItem(key);
    if (raw == null) return fallback;
    return JSON.parse(raw) ?? fallback;
  } catch {
    return fallback;
  }
}

async function writeJson(key, value) {
  try {
    await AsyncStorage.setItem(key, JSON.stringify(value));
  } catch {
    // 저장이 안 돼도 이번 화면에서는 계속 쓸 수 있다
  }
}

const makeId = () => `d${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`;

const seededKey = (scope) => `gabee.schedule.daily.seeded.v1.${scope}`;

/**
 * 처음 열 때 한 번만 시안의 가상 데이터를 채운다. 시드 플래그가 있으면 아무것도 안 한다.
 * 저장된 항목이 이미 있으면 채우지 않고 플래그만 남긴다. 사용자가 다 지워도 플래그가 있어 다시 채우지 않는다.
 * @param {string} dateKey 시드 기록을 넣을 오늘 날짜
 */
export function ensureSeeded(scope, dateKey) {
  return serial(async () => {
    try {
      if ((await AsyncStorage.getItem(seededKey(scope))) === "1") return;
    } catch {
      return; // 플래그를 못 읽으면 이번에는 아무것도 하지 않는다(여러 번 채우지 않도록)
    }
    const existing = await readJson(keyOf("items", scope), null);
    if (!Array.isArray(existing) || existing.length === 0) {
      await writeJson(
        keyOf("items", scope),
        SEED_ITEMS.map((item) => ({ ...item })),
      );
      await writeJson(keyOf("entries", scope), { [dateKey]: { ...SEED_ENTRIES } });
    }
    try {
      await AsyncStorage.setItem(seededKey(scope), "1");
    } catch {
      // 플래그를 못 쓰면 다음 번에 다시 시도한다(이미 채운 항목이 있으면 그대로 둔다)
    }
  });
}

/** 내 항목 전체(순서 포함). @returns {Promise<object[]>} */
export async function listItems(scope) {
  const list = await readJson(keyOf("items", scope), []);
  return Array.isArray(list) ? list : [];
}

/** 항목 한 개를 저장한다(id 가 있으면 고치고, 없으면 새 id 를 붙여 맨 뒤에 넣는다). @returns {Promise<object>} 저장된 항목 */
export function saveItem(scope, item) {
  return serial(async () => {
    const list = await listItems(scope);
    const saved = item.id ? { ...item } : { ...item, id: makeId() };
    const exists = list.some((x) => x.id === saved.id);
    const next = exists ? list.map((x) => (x.id === saved.id ? saved : x)) : [...list, saved];
    await writeJson(keyOf("items", scope), next);
    return saved;
  });
}

/** 항목 전체 목록을 한 번에 바꾼다(순서 바꾸기에 쓴다). */
export function replaceItems(scope, items) {
  return serial(() => writeJson(keyOf("items", scope), items));
}

/** 항목을 지운다. 그날의 기록은 그대로 둔다. */
export function deleteItem(scope, id) {
  return serial(async () => {
    const list = await listItems(scope);
    await writeJson(
      keyOf("items", scope),
      list.filter((x) => x.id !== id),
    );
  });
}

/** 날짜의 기록 전체. @returns {Promise<Record<string, { done?: boolean, count?: number, doneAt?: string | null }>>} 항목 id → 기록 */
export async function listEntries(scope, dateKey) {
  const all = await readJson(keyOf("entries", scope), {});
  return (all && all[dateKey]) || {};
}

/** 날짜 하나의 항목 기록을 저장한다. */
export function setEntry(scope, dateKey, itemId, entry) {
  return serial(async () => {
    const all = await readJson(keyOf("entries", scope), {});
    const base = all && typeof all === "object" ? all : {};
    const day = { ...(base[dateKey] || {}), [itemId]: entry };
    await writeJson(keyOf("entries", scope), { ...base, [dateKey]: day });
    return entry;
  });
}

/** 가족 탭 순서와 숨긴 탭. @returns {Promise<{ order: string[], hidden: string[] }>} */
export async function loadTabOrder(scope) {
  const tabs = await readJson(keyOf("tabs", scope), null);
  return {
    order: Array.isArray(tabs?.order) ? tabs.order : [],
    hidden: Array.isArray(tabs?.hidden) ? tabs.hidden : [],
  };
}

/** 가족 탭 순서와 숨긴 탭을 저장한다. */
export function saveTabOrder(scope, tabs) {
  return serial(() => writeJson(keyOf("tabs", scope), { order: tabs.order, hidden: tabs.hidden }));
}

/**
 * 가족 구성원 한 사람의 항목(오늘 기록 포함). 지금은 mock 이다. 가족에게 보이기 필터는 호출한 쪽(logic.familyRowsOf)이 한다.
 * @returns {Promise<object[]>}
 */
export async function listFamilyToday(memberId) {
  return (FAMILY_ITEMS_MOCK[memberId] ?? []).map((item) => ({ ...item }));
}
