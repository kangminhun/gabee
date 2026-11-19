"""월드 시험이 함께 쓰는 도우미(가짜 모델·외부 호출 없음, 앱의 공개 API 와 도구만 읽는다)."""

import hashlib
import json

from evals.agent_eval import env
from evals.agent_eval.seeds import inspect_world as look

MONTHS = ("2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11")
USERS = ("지민", "수진", "민수", "남")


def scrub(value, names):
    """다시 만들 때마다 달라지는 값(id·시각)을 뺀 비교용 값. 목록 안의 사용자 id 는 이름으로 바꾼다."""
    drop = {"id", "created_at", "updated_at", "expense_id", "user_id", "paid_by", "payer_id",
            "child_id", "manager_id", "request_id", "invite_code", "token", "decided_by"}  # fmt: skip
    if isinstance(value, dict):
        return {k: scrub(v, names) for k, v in sorted(value.items()) if k not in drop}
    if isinstance(value, list):
        return sorted((scrub(v, names) for v in value), key=repr)
    return names.get(value, value) if isinstance(value, str) else value


def billing_view(client, world) -> dict:
    """모든 사용자가 정산 API 로 읽는 값(id·시각 제외). 월드가 만든 정산 데이터의 비교용 요약."""
    out = {}
    names = {m.user_id: m.name for m in world.members.values()}
    for user in USERS:
        headers = world.headers(user)
        for month in MONTHS:
            for path in ("expenses", "summary", "settlement", "subscriptions/monthly"):
                r = look._get(client, f"/billing/{path}", headers, month=month)
                out[f"{user}|{path}|{month}"] = (
                    scrub(r.json(), names) if r.status_code == 200 else r.status_code
                )
        for path in ("subscriptions", "allowances", "settlement/manager", "settlement/tags"):
            r = look._get(client, f"/billing/{path}", headers)
            out[f"{user}|{path}"] = (
                scrub(r.json(), names) if r.status_code == 200 else r.status_code
            )
    return out


def world_digest(client, world) -> str:
    """월드가 만든 데이터 전체의 해시: 공개 API 로 읽은 스냅샷(`inspect_world.snapshot`)·정산 값·문서 도구 결과·모든 표의 행 수.
    id·시각은 빼서 같은 선언이면 매번 같은 값이다(dev 월드 w1 의 바이트 단위 동일성 시험이 이 값을 고정해 둔다)."""
    from app.shared.db import engine

    payload = {
        "snapshot": look.snapshot(client, world),
        "billing": billing_view(client, world),
        "tools": {u: sorted(look.tool_texts(world, u)) for u in USERS},
        "rows": env.count_rows(engine),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=repr)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
