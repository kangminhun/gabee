import { ALL_DAYS, WEEKDAYS } from "./logic";

// 데일리 체크 화면 확인용 임시 데이터. 가족 기록은 서버가 없어 여기서 주고, 서버 연결 때 api.js 의 listFamilyToday 만 바꾼다.
// 각 항목의 entry 는 "오늘" 기록이다(done, count, doneAt "HH:MM").

/**
 * 처음 열 때 한 번만 채우는 내 항목(시안 Main.dc.html 의 데이터). 저장된 게 없고 시드 플래그가 없을 때만 들어간다.
 * 사용자가 다 지워도 플래그가 있어 다시 채우지 않는다.
 */
export const SEED_ITEMS = [
  { id: "seed-water", name: "물 마시기", type: "count", goal: 8, unit: "잔", days: ALL_DAYS, alarm: false, shareWithFamily: true },
  { id: "seed-vit", name: "영양제 먹기", type: "check", goal: 1, unit: "", days: ALL_DAYS, alarm: false, shareWithFamily: true },
  { id: "seed-call", name: "부모님께 안부 전화", type: "check", goal: 1, unit: "", days: ALL_DAYS, alarm: false, shareWithFamily: false },
  { id: "seed-note", name: "알림장 확인", type: "check", goal: 1, unit: "", days: WEEKDAYS, alarm: false, shareWithFamily: true },
];

/** 시드 항목의 오늘 기록: 물 5/8, 영양제 8:10 완료, 알림장 4:30 완료(오후), 안부 전화는 미완료. */
export const SEED_ENTRIES = {
  "seed-water": { done: false, count: 5, doneAt: null },
  "seed-vit": { done: true, count: 0, doneAt: "08:10" },
  "seed-note": { done: true, count: 0, doneAt: "16:30" },
};

/** 가족 구성원 id → 그 사람의 항목(가족에게 보이기 꺼진 것도 섞어 두어 가족 탭에서 빠지는지 볼 수 있다). */
export const FAMILY_ITEMS_MOCK = {
  mom: [
    { id: "m-bp", name: "혈압약 먹기", type: "check", goal: 1, unit: "", days: ALL_DAYS, alarm: true, shareWithFamily: true, entry: { done: true, count: 0, doneAt: "08:30" } },
    { id: "m-walk", name: "산책 30분", type: "check", goal: 1, unit: "", days: ALL_DAYS, alarm: false, shareWithFamily: true, entry: { done: true, count: 0, doneAt: "10:12" } },
    { id: "m-water", name: "물 마시기", type: "count", goal: 8, unit: "잔", days: ALL_DAYS, alarm: false, shareWithFamily: true, entry: { done: false, count: 7, doneAt: null } },
  ],
  dad: [
    { id: "d-vit", name: "영양제 먹기", type: "check", goal: 1, unit: "", days: ALL_DAYS, alarm: true, shareWithFamily: true, entry: { done: true, count: 0, doneAt: "07:50" } },
    { id: "d-walk", name: "산책 30분", type: "check", goal: 1, unit: "", days: ALL_DAYS, alarm: false, shareWithFamily: true, entry: { done: false, count: 0, doneAt: null } },
    { id: "d-water", name: "물 마시기", type: "count", goal: 8, unit: "잔", days: ALL_DAYS, alarm: false, shareWithFamily: true, entry: { done: false, count: 3, doneAt: null } },
    { id: "d-private", name: "비밀 메모 체크", type: "check", goal: 1, unit: "", days: ALL_DAYS, alarm: false, shareWithFamily: false, entry: { done: false, count: 0, doneAt: null } },
  ],
};

/** "추천 항목 · 눌러서 바로 추가" 에 나오는 이름. 누르면 한 번 체크, 매일, 가족에게 보이기로 추가된다. */
export const RECOMMENDED_NAMES = ["산책하기", "약 먹기", "혈압 재기", "스트레칭", "일기 쓰기"];
