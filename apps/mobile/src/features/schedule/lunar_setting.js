import AsyncStorage from "@react-native-async-storage/async-storage";
import { useSyncExternalStore } from "react";

// "달력에 음력 표시" 켜고 끄기. 이 폰에만 저장하고(서버에는 보내지 않는다) 달력과 등록 화면이 같은 값을 쓴다.
// 읽기·쓰기가 실패해도 화면은 그대로 동작한다(못 읽으면 꺼진 상태).
const KEY = "gabee.schedule.lunarOn.v1";

let on = false;
let started = false;
const listeners = new Set();

const emit = () => listeners.forEach((fn) => fn());
const subscribe = (fn) => {
  listeners.add(fn);
  start();
  return () => listeners.delete(fn);
};

function start() {
  if (started) return;
  started = true;
  AsyncStorage.getItem(KEY).then(
    (raw) => {
      const saved = raw === "1";
      if (saved !== on) {
        on = saved;
        emit();
      }
    },
    () => {},
  );
}

/** 음력 표시를 켜거나 끈다. */
export function setLunarOn(next) {
  on = Boolean(next);
  emit();
  AsyncStorage.setItem(KEY, on ? "1" : "0").catch(() => {
    // 저장이 안 돼도 이번 화면에서는 계속 쓸 수 있다
  });
}

/** @returns {boolean} 음력 표시가 켜져 있는지 */
export function useLunarOn() {
  return useSyncExternalStore(subscribe, () => on);
}
