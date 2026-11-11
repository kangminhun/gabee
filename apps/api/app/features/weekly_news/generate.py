"""주간 가족 뉴스 생성(POST /report/news). 재료 수집 → 가명화 → ai_guard → LLM 1회 → 검증 → 저장.

흐름(구성원 한 명의 한 주):
1. 주·시각을 확인한다(`validate_week`·`ready_to_generate`), 가족 AI 동의가 꺼져 있으면 아무것도 하지 않고 403.
2. 이미 저장된 `ok` 뉴스가 있으면 AI 를 부르지 않고 그대로 돌려준다(주 1회). 만드는 중(`pending`, 오래되지 않음)이면 그 상태를 돌려준다.
3. 재료를 모은다(`collect`, **쓰기 전에**: 제공자 실패는 `db.rollback()` 을 부른다). 재료가 없으면 LLM 없이 `empty` 로 저장한다.
4. `pending` 줄을 먼저 차지한다(유일 키 + 조건부 UPDATE 라 같은 사람이 동시에 두 번 눌러도 LLM 은 한 번).
5. 재료 제목을 가명화한다(구성원 이름 → `[PERSON_n]`). LLM 은 가명화된 제목과 근거 id 만 본다.
6. `ai_guard.run` 아래에서 LLM 을 한 번 부른다(가족 AI 동의·하루 한도·사용 기록은 가드가 맡는다. 결과 캐시는 쓰지 않고 DB 에 저장한다).
7. 응답을 **가명 상태에서 먼저** 검증하고(모르는 토큰·근거 없는 숫자·이름), 이름을 되돌린 뒤 **되돌린 문장을 실제 근거로 한 번 더** 검증한다.
   저장되는 문장은 되돌린 이름이 들어 있는 형태다(읽기 API 가 대응표 없이 돌려주므로). 이 사람의 가족만 읽는 본인 줄이다.
8. 남는 문장이 없거나 LLM 이 실패하면 `failed` 로 저장하고 고정 오류 코드만 남긴다(앱이 규칙 기반 리포트로 대신 보여 준다).
   한도 초과·동의 꺼짐·키 없음은 줄을 지우고 그 오류를 그대로 낸다(나중에 다시 눌러 볼 수 있게).

외부로 나가는 것: 가명화된 재료 제목(일정·할 일·문서 제목)·날짜·시각·근거 id 뿐이다. 메모·장소·본문·담당자는 재료에 없다.
"""

import dataclasses
import json
import logging
import re
from datetime import date, datetime, timedelta

from sqlalchemy.orm import Session

from app.shared import ai_guard, weekly_sources
from app.shared.config import settings
from app.shared.errors import ApiError
from app.shared.llm import client as llm
from app.shared.privacy import ASSISTANT, new_session, restore_value

from . import evidence, repository
from .models import MemberWeeklyNews
from .schemas import NewsOut
from .service import _from_row
from .week import ready_to_generate, validate_week, week_end_of, week_start_of

logger = logging.getLogger(__name__)

FEATURE = "weekly_news"
PROMPT_VERSION = "v1"
MAX_OUTPUT_TOKENS = 1024
# 만드는 중으로 이만큼 지나면 서버가 죽은 것으로 보고 다시 만들 수 있다
PENDING_STALE = timedelta(minutes=5)

ERR_LLM = "llm_failed"
ERR_INVALID = "invalid_output"

_TOKEN = re.compile(r"\[PERSON_\d+\]")


def register() -> None:
    ai_guard.register_bucket(
        FEATURE,
        ai_guard.Limits(
            settings.ai_news_cooldown_seconds,
            settings.ai_news_max_calls_per_user_per_day,
            settings.ai_news_max_calls_per_group_per_day,
        ),
        (FEATURE,),
    )


register()

SYSTEM = (
    "너는 가족 비서 '가비'다. 아래 JSON 의 기록(약속·할 일·문서)만 근거로 한 주를 정리한 짧은 가족 소식을 쓴다.\n"
    "규칙: 1) 문장마다 source_ids 에 근거로 쓴 기록 id 를 하나 이상 넣는다. 기록에 없는 사실·사람·감정·장소를 지어내지 않는다. "
    "2) 숫자(날짜·시각·건수)는 기록에 있는 것만 쓴다. 3) 사람 이름은 기록에 적힌 그대로(예: [PERSON_1]) 쓴다. "
    "4) 그 주에 있었던 일을 돌아보는 글이므로 과거형으로 쓴다. 한국어 존댓말, 한 문장 100자 이내, 최대 6문장, 제목은 20자 안팎. "
    "5) 기록이 적으면 적게 쓴다."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "source_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["text", "source_ids"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["title", "items"],
    "additionalProperties": False,
}


def _prompt(sources: list[evidence.Source], week_start: date) -> str:
    rows = [
        {
            "id": s.id,
            "kind": s.kind,
            "date": s.date.isoformat(),
            "time": s.time,
            "title": s.label,
        }
        for s in sources
    ]
    head = f"주: {week_start.isoformat()} ~ {week_end_of(week_start).isoformat()}"
    return head + "\n기록:\n" + json.dumps(rows, ensure_ascii=False)


def _flat_names(groups: list[tuple[str, ...]]) -> list[str]:
    return list(dict.fromkeys(n for g in groups for n in g))


class _Failure(Exception):
    """검증을 통과한 문장이 없다(고정 코드만 담는다)."""


def _build_result(
    candidate: dict,
    sess,
    token_sources: list[evidence.Source],
    sources: list[evidence.Source],
    names: list[str],
) -> dict:
    """가명 상태 검증 → 이름 복원 → 복원된 문장을 실제 근거로 재검증. 실패하면 `_Failure`."""
    # 모르는 토큰(이 요청이 만들지 않은 모양)이 든 문장·제목은 버린다
    items = candidate.get("items")
    if isinstance(items, list):
        kept = []
        for it in items[: evidence.MAX_CANDIDATES]:
            text = it.get("text") if isinstance(it, dict) else None
            if isinstance(text, str) and restore_value(sess, text).unknown_tokens:
                continue
            kept.append(it)
        candidate = {**candidate, "items": kept}
    title = candidate.get("title")
    if isinstance(title, str) and restore_value(sess, title).unknown_tokens:
        candidate = {**candidate, "title": ""}

    token_names = sorted({t for s in token_sources for t in _TOKEN.findall(s.label)})
    first = evidence.validate(candidate, token_sources, token_names)
    if isinstance(first, evidence.Failed):
        raise _Failure(first.reason)

    restored = {
        "title": restore_value(sess, first.title, generalize_unknown=True, scrub=True).value,
        "items": [
            {
                "text": restore_value(sess, i.text, generalize_unknown=True, scrub=True).value,
                "source_ids": list(i.source_ids),
            }
            for i in first.items
        ],
    }
    second = evidence.validate(restored, sources, names)
    if isinstance(second, evidence.Failed):
        raise _Failure(second.reason)
    return {
        "title": second.title,
        "items": [{"text": i.text, "source_ids": list(i.source_ids)} for i in second.items],
        "sources": [
            {
                "id": s.id,
                "kind": s.kind,
                "ref": s.ref,
                "label": s.label,
                "date": s.date.isoformat(),
            }
            for s in second.used_sources
        ],
    }


def generate_news(
    db: Session, group_id: str, user_id: str, week_start: date | None, now: datetime
) -> NewsOut:
    """구성원 본인의 그 주 뉴스를 만든다(이미 있으면 그대로). 호출하는 쪽이 가족 구성원임을 확인했다(`current_group_id`).

    Raises:
        ApiError: 잘못된 주(400 `invalid_week`), 아직 만들 때가 아님(409 `news_not_ready`), 가족 AI 동의 꺼짐(403),
            한도 초과(429)·AI 미설정(503) — 이 경우 저장 줄은 남기지 않는다.
    """
    if week_start is None:
        week_start = week_start_of(now)
    validate_week(week_start, now)
    if not ready_to_generate(week_start, now):
        raise ApiError(409, "news_not_ready", "이번 주 뉴스는 일요일 저녁 6시부터 만들 수 있어요")
    if not ai_guard.is_enabled(db, group_id):
        raise ApiError(
            403,
            "ai_not_enabled",
            "가족 그룹에서 AI 기능을 아직 켜지 않았어요. 가족 소유자나 관리자가 켤 수 있어요",
        )

    existing = repository.get_for_member(db, group_id, user_id, week_start)
    if existing is not None and (
        existing.status == "ok"
        or (existing.status == "pending" and not repository.is_stale(existing, now, PENDING_STALE))
    ):
        return _from_row(existing, week_start)

    # 재료는 쓰기 전에 모은다(제공자가 실패하면 collect 가 db.rollback() 을 부른다)
    collected = weekly_sources.collect(db, group_id, user_id, week_start, week_end_of(week_start))
    if not collected.records:
        row = repository.save_status(db, group_id, user_id, week_start, "empty", None, now)
        return _from_row(row, week_start)

    previous = repository.snapshot(existing)
    claimed = repository.claim(db, group_id, user_id, week_start, now, PENDING_STALE)
    if claimed is None:  # 다른 요청이 먼저 만들고 있거나 만들었다
        row = repository.get_for_member(db, group_id, user_id, week_start)
        return (
            _from_row(row, week_start)
            if row
            else NewsOut(status="pending", week_start=week_start, week_end=week_end_of(week_start))
        )

    groups = repository.member_names(db, group_id)
    names = _flat_names(groups)
    sources = evidence.build_sources(collected.records)
    sess = new_session(ASSISTANT, groups)
    outcome: dict = {}
    try:
        token_sources = [dataclasses.replace(s, label=sess.prepare_text(s.label)) for s in sources]
        candidate_holder: dict = {}

        def call() -> tuple[dict, llm.JsonResult]:
            res = llm.complete_json(
                _prompt(token_sources, week_start),
                SCHEMA,
                system=SYSTEM,
                max_tokens=MAX_OUTPUT_TOKENS,
                model=settings.weekly_news_model or None,
            )
            candidate_holder["res"] = res
            try:
                outcome.update(_build_result(res.data, sess, token_sources, sources, names))
            except _Failure as exc:
                candidate_holder["reason"] = str(exc)
                raise ValueError(ERR_INVALID) from None
            return dict(outcome), res

        try:
            ai_guard.run(
                db,
                user_id=user_id,
                group_id=group_id,
                feature=FEATURE,
                cache_key=None,
                call=call,
            )
        except ApiError as exc:
            if exc.code != "llm_failed":
                repository.release_claim(db, group_id, user_id, week_start, previous)
                raise
            res = candidate_holder.get("res")
            code = ERR_INVALID if "reason" in candidate_holder else ERR_LLM
            row = repository.save_status(
                db,
                group_id,
                user_id,
                week_start,
                "failed",
                code,
                now,
                model=res.model if res else None,
                input_tokens=res.input_tokens if res else None,
                output_tokens=res.output_tokens if res else None,
            )
            return _from_row(row, week_start)
    finally:
        sess.close()

    res = candidate_holder["res"]
    row = repository.save_ok(
        db,
        group_id,
        user_id,
        week_start,
        body={"title": outcome["title"], "items": outcome["items"]},
        sources=outcome["sources"],
        model=res.model,
        prompt_version=PROMPT_VERSION,
        input_tokens=res.input_tokens,
        output_tokens=res.output_tokens,
        now=now,
    )
    return _from_row(row, week_start)


__all__ = ["generate_news", "register", "FEATURE", "MemberWeeklyNews"]
