import { useCallback, useEffect, useRef } from "react";
import { AppState } from "react-native";

import { fetchNudges } from "../api";

const MIN_GAP_MS = 5 * 60 * 1000; // 앱을 오가며 열 때마다 서버를 부르지 않게 최소 간격을 둔다

/**
 * 앱을 열 때(그리고 다른 앱에서 돌아올 때) 가비가 먼저 챙겨 줄 말을 받아 채팅에 넣는다.
 * 서버가 한 번 준 말은 다시 주지 않으므로 같은 말이 반복되지 않는다. 먼저 말하기가 꺼져 있으면 서버가 빈 목록을 준다.
 *
 * @param {{ enabled: boolean, onNudges: (texts: string[]) => void }} options enabled 는 로그인이 끝났는지, onNudges 는 말 목록을 채팅에 넣는 함수
 */
export default function useNudges({ enabled, onNudges }) {
  const lastRun = useRef(0);
  const running = useRef(false);

  const run = useCallback(async () => {
    if (!enabled || running.current || Date.now() - lastRun.current < MIN_GAP_MS) return;
    running.current = true;
    lastRun.current = Date.now();
    try {
      const list = await fetchNudges();
      if (list.length > 0) onNudges(list.map((n) => n.text));
    } finally {
      running.current = false;
    }
  }, [enabled, onNudges]);

  useEffect(() => {
    run();
    const sub = AppState.addEventListener("change", (state) => {
      if (state === "active") run();
    });
    return () => sub.remove();
  }, [run]);
}
