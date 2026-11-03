// 날짜별 기록·메모의 화면 쪽 저장 자리. 화면은 이 훅의 함수만 부른다(커밋 ②: 서버 연동 전).
// - 오늘의 기록은 기존 저장 보조(entrySync: 누르는 즉시 반영·디바운스·롤백)를 그대로 쓴다. 오늘 화면의 동작은 바뀌지 않는다.
// - 지난 날 기록과 모든 메모는 지금은 화면 메모리에만 둔다. 커밋 ③에서 아래 checkItem·stepItem·saveMemo 안만 api.js 호출로 바꾼다.
// 읽기(entryOf·memoOf)와 쓰기(checkItem·stepItem·saveMemo)가 이 한 곳에 모여 있다.
import { useReducer, useRef } from "react";

import { applyCheck, applyStep, nowClock } from "./logic";

/**
 * @param {object} deps
 * @param {string} deps.today 오늘(한국 날짜 키)
 * @param {Record<string, object | undefined>} deps.entries 오늘 기록(화면 값, 항목 id → entry)
 * @param {{ valueOf: (id: string) => object | undefined, change: Function }} deps.sync entrySync 객체
 */
export function useDayRecords({ today, entries, sync }) {
  const pastRef = useRef({}); // 지난 날 기록: 날짜 → { 항목 id: entry }
  const memoRef = useRef({}); // 메모: 날짜 → { 항목 id: { note, noteShared } }
  const [, rerender] = useReducer((n) => n + 1, 0);

  /** 화면에 보일 기록. */
  const entryOf = (itemId, date) => (date === today ? entries[itemId] : pastRef.current[date]?.[itemId]);
  /** 바꾸기 전에 읽는 최신 기록(연타에도 최신 값). 오늘은 저장 보조의 값을 쓴다. */
  const latestOf = (itemId, date) => (date === today ? sync.valueOf(itemId) : pastRef.current[date]?.[itemId]);
  /** 메모({ note, noteShared }) 또는 없음(undefined). */
  const memoOf = (itemId, date) => memoRef.current[date]?.[itemId];

  // 기록 쓰기: 오늘은 저장 보조(낙관 갱신·디바운스·롤백), 지난 날은 화면 메모리에 바로 둔다.
  const writeEntry = (item, date, entry, options) => {
    if (date === today) {
      sync.change(item, entry, options);
      return;
    }
    pastRef.current = { ...pastRef.current, [date]: { ...pastRef.current[date], [item.id]: entry } };
    rerender();
  };

  /** 한 번 체크를 누른다(켜져 있으면 끈다). */
  const checkItem = (item, date) => writeEntry(item, date, applyCheck(latestOf(item.id, date), nowClock()));

  /** 횟수를 delta 만큼 바꾼다. 오늘은 디바운스로 마지막 값만 보낸다. */
  const stepItem = (item, date, delta) =>
    writeEntry(item, date, applyStep(item, latestOf(item.id, date), delta, nowClock()), { debounced: true });

  /** 메모를 저장한다. memo 가 null 이면 지운다. 기록(체크)과 따로 둔다(기록 저장 응답이 메모를 지우지 않게). */
  const saveMemo = (itemId, date, memo) => {
    const day = { ...memoRef.current[date] };
    if (memo) day[itemId] = memo;
    else delete day[itemId];
    memoRef.current = { ...memoRef.current, [date]: day };
    rerender();
  };

  return { entryOf, memoOf, checkItem, stepItem, saveMemo };
}
