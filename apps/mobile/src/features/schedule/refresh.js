/**
 * 일정 탭이 다시 보일 때 서버 일정을 다시 읽을지 정하는 순수 함수와 상수.
 * AI 채팅·가족 채팅·다른 기기에서 서버에 만든 일정이 탭에 반영되게 하려는 것이고, 연달아 전환해도 요청이 몰리지 않게 짧게 쉰다.
 */

/** 이 시간(ms) 안에 이미 읽었으면 다시 읽지 않는다. 채팅에서 등록하고 바로 탭으로 와도 반영될 만큼 짧게 둔다. */
export const REFRESH_MIN_MS = 3000;

/**
 * 마지막으로 읽은 뒤 다시 읽을 때가 됐는지.
 * @param {number} loadedAt 마지막으로 서버에서 읽은 시각(ms). 아직 한 번도 못 읽었으면 0
 * @param {number} now 지금 시각(ms)
 * @param {number} [minMs] 최소 간격(ms)
 * @returns {boolean} 한 번 읽은 적이 있고 최소 간격이 지났을 때만 true
 */
export function isStale(loadedAt, now, minMs = REFRESH_MIN_MS) {
  return loadedAt > 0 && now - loadedAt >= minMs;
}
