import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { REFRESH_MIN_MS, isStale } from "../src/features/schedule/refresh.js";

describe("일정 탭 다시 읽기 판단(isStale)", () => {
  test("한 번도 못 읽었으면(0) 다시 읽지 않는다 — 첫 읽기는 화면이 처음 열릴 때 따로 한다", () => {
    assert.equal(isStale(0, 1_000_000), false);
  });

  test("최소 간격 안에는 다시 읽지 않고, 간격이 지나면 읽는다", () => {
    const loadedAt = 1_000_000;
    assert.equal(isStale(loadedAt, loadedAt), false);
    assert.equal(isStale(loadedAt, loadedAt + REFRESH_MIN_MS - 1), false);
    assert.equal(isStale(loadedAt, loadedAt + REFRESH_MIN_MS), true);
    assert.equal(isStale(loadedAt, loadedAt + 60_000), true);
  });

  test("간격을 직접 줄 수 있다", () => {
    assert.equal(isStale(100, 150, 50), true);
    assert.equal(isStale(100, 149, 50), false);
  });

  test("채팅에서 일정을 등록하고 곧바로 탭으로 와도 반영될 만큼 간격이 짧다", () => {
    assert.ok(REFRESH_MIN_MS <= 5000);
  });
});
