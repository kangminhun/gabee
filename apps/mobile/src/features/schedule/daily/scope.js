import { useMeUserId } from "../store";

/**
 * 데일리 체크 저장 키에 쓰는 사용자 구분 글자. 로그인한 사람(서버 사용자 id)마다 따로 저장하고,
 * 아직 id 를 못 읽었으면(mock 모드 등) "local" 을 쓴다. favorites_hook.js 와 같은 규칙이다.
 * @returns {string}
 */
export function useDailyScope() {
  const meUserId = useMeUserId();
  return meUserId || "local";
}
