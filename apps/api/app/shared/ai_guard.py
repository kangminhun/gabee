"""AI 호출을 최소화하는 공통 관문. 가족 채팅 분석·답장 추천 등 모든 AI 기능이 이 함수 하나(`run`)를 거쳐 Anthropic 을 부른다.

순서(앞 단계에서 걸리면 Anthropic 을 부르지 않는다):
 1. 가족 그룹의 AI 동의(소유자·관리자가 켬) 확인
 2. 결과 캐시(가족 그룹별로 격리, 같은 요청은 TTL 안에서 다시 쓴다) — 적중하면 호출 0회
 3. 사용자 쿨다운, 사용자·가족 그룹별 하루 호출 한도
 4. 가족 그룹 동시 실행 제한(진행 중 표시를 DB 에 남겨 여러 워커에서도 같다)
 5. 사용 기록을 먼저 남겨(호출 수 1) 한도에 바로 반영 → 호출 → 토큰·결과로 기록 갱신, 결과 캐시 저장
호출은 기본 한 번이다(어시스턴트 채팅처럼 도구 루프를 쓰는 기능은 한 요청이 최대 4번 부르고 모두 센다). 실패해도 다시 시도하지 않고(한도에는 센다) 안전한 오류로 돌려준다.
모든 상태는 PostgreSQL(없으면 SQLite)에 있어 Redis 같은 새 인프라가 필요 없다. 대화·문서 원문과 API 키는 어디에도 저장·기록하지 않는다.
"""

import json
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.shared.ai_usage import AiGroupSetting, AiInflight, AiResultCache, AiUsageLog
from app.shared.config import settings
from app.shared.errors import ApiError
from app.shared.llm import client as llm


@dataclass(frozen=True)
class Outcome:
    result: dict
    cached: bool  # True 면 캐시에서 꺼냈고 Anthropic 을 부르지 않았다
    api_calls: int  # 이번 요청에서 실제로 부른 횟수(캐시 적중 0, 보통 1, 도구 루프 기능은 최대 4)
    input_tokens: int
    output_tokens: int
    model: str | None


# 동시 실행 칸을 이미 쥔 요청 안에서 부르는 호출(메인 채팅이 탭 에이전트를 부를 때)이 같은 가족의 칸을 또 잡으려다 거절되지 않게 한다
_slot_held_groups: ContextVar[frozenset[str]] = ContextVar(
    "ai_slot_held_groups", default=frozenset()
)

# 메인 채팅이 질문 하나의 모델 호출 수·토큰을 세는 곳. 그 안에서 관문 없이 모델을 부르는 탭 에이전트(일정)가 여기에 더한다
_tally: ContextVar[dict | None] = ContextVar("ai_nested_tally", default=None)


# 바깥 질문(메인 채팅) 안에서 부른 탭 에이전트의 feature. 바깥 기록을 저장할 때 status="nested" 줄로 함께 남긴다
_nested_features: ContextVar[list[str] | None] = ContextVar("ai_nested_features", default=None)


def note_nested(feature: str) -> None:
    """바깥 질문 안에서 탭 에이전트를 불렀다고 표시한다(어느 에이전트를 썼는지 보기 위함). 관문(run) 밖이면 아무것도 하지 않는다.
    호출 수·토큰은 바깥 줄에 이미 합쳐지므로 nested 줄은 0 으로 남는다 — 한도·쿨다운은 api_calls > 0 만 세서 영향이 없다."""
    features = _nested_features.get()
    if features is not None:
        features.append(feature)


def _log_nested(db: Session, outer: AiUsageLog, features: list[str]) -> None:
    for feature in features:
        db.add(
            AiUsageLog(
                group_id=outer.group_id,
                user_id=outer.user_id,
                feature=feature,
                api_calls=0,
                status="nested",
            )
        )


@contextmanager
def tally_scope(used: dict) -> Iterator[None]:
    """이 안에서 `count_nested` 로 센 호출은 `used`(calls·in·out·model)에 더해져 바깥 질문의 사용 기록·한도로 간다."""
    token = _tally.set(used)
    try:
        yield
    finally:
        _tally.reset(token)


def count_nested(response=None, calls: int = 1) -> bool:
    """바깥 질문(메인 채팅)이 세는 중이면 이 호출을 거기에 더하고 True. 아니면 아무것도 하지 않고 False.
    response 는 JsonResult 처럼 input_tokens·output_tokens·model 을 가진 응답(실패한 호출은 None)."""
    used = _tally.get()
    if used is None:
        return False
    used["calls"] += max(1, int(getattr(response, "calls", calls)))
    used["in"] += int(getattr(response, "input_tokens", 0) or 0)
    used["out"] += int(getattr(response, "output_tokens", 0) or 0)
    used["model"] = str(getattr(response, "model", "") or used["model"])
    return True


USAGE_RETENTION_DAYS = 90  # 사용 기록(원문 없음)을 남겨 두는 기간
CACHED_LOG_DEDUPE_SECONDS = 60  # 같은 사용자의 같은 캐시 적중 기록은 이 시간 안에 한 줄만 남긴다(반복 요청으로 표가 부푸는 것을 막는다)


# ---------- 동의 ----------
def is_enabled(db: Session, group_id: str) -> bool:
    row = db.get(AiGroupSetting, group_id)
    return bool(row and row.enabled)


_on_disabled: list[Callable[[Session, str], None]] = []


def on_disabled(callback: Callable[[Session, str], None]) -> None:
    """동의를 끌 때 그 가족의 AI 결과를 지우는 기능별 정리를 등록한다(콜백은 `(db, group_id)`, 같은 트랜잭션에서 불리고 커밋은 하지 않는다).
    이 모듈이 기능 폴더를 import 하지 않게 하는 등록식이다. 같은 함수를 두 번 등록해도 한 번만 부른다."""
    if callback not in _on_disabled:
        _on_disabled.append(callback)


def set_enabled(db: Session, group_id: str, user_id: str, enabled: bool) -> None:
    for _ in range(2):
        row = db.get(AiGroupSetting, group_id)
        if row is None:
            row = AiGroupSetting(group_id=group_id)
            db.add(row)
        if row.updated_at is None or bool(row.enabled) != enabled:
            # 값이 실제로 바뀔 때만 시각을 옮긴다: 이 시각은 채팅 문서를 외부 AI 에 다시 보이는 기준(동의가 켜진 때)이라
            # 같은 값을 다시 저장할 때마다 옮기면 동의 아래 등록한 채팅 문서가 모두 숨겨진다
            row.updated_at = datetime.now(UTC)
        row.enabled, row.enabled_by = enabled, user_id
        if not enabled:  # 동의를 끄면 이 가족의 분석 결과(대화에서 나온 요약·후보)도 바로 지운다
            db.execute(delete(AiResultCache).where(AiResultCache.group_id == group_id))
            for callback in list(
                _on_disabled
            ):  # 기능별 AI 결과(예: 탐정단 추천의 사진 내용 질문)도 같은 트랜잭션에서
                callback(db, group_id)
        try:
            db.commit()
            return
        except IntegrityError:  # 소유자·관리자가 거의 동시에 처음 켠 경우 — 다시 읽어서 갱신한다
            db.rollback()
    raise ApiError(409, "ai_busy", "설정을 바꾸는 중이에요. 잠시 뒤에 다시 시도해 주세요")


# ---------- 한도 ----------
@dataclass(frozen=True)
class Limits:
    """기능 묶음 하나의 쿨다운(초)과 하루 한도. 묶음마다 따로 센다."""

    cooldown_seconds: int
    per_user_per_day: int
    per_group_per_day: int


_BUCKETS: dict[str, tuple[Limits, tuple[str, ...]]] = {}


def register_bucket(name: str, limits: Limits, features: tuple[str, ...]) -> None:
    """features 에 든 기능은 기본 한도와 따로 센다. 이 기능들의 호출은 기본 묶음의 쿨다운·하루 한도·사용 횟수에서 빠진다.
    같은 이름으로 다시 부르면 덮어쓴다. 등록하지 않은 기능은 지금까지처럼 설정의 기본 한도를 함께 쓴다."""
    _BUCKETS[name] = (limits, features)


def _bucket_of(feature: str) -> tuple[Limits | None, tuple[str, ...] | None]:
    """(한도, 그 묶음의 기능들). 등록된 묶음이 아니면 (None, None) — 설정의 기본 한도를 쓴다."""
    for limits, features in _BUCKETS.values():
        if feature in features:
            return limits, features
    return None, None


def _only_bucket(query, features: tuple[str, ...] | None):
    """features 를 주면 그 묶음의 기록만, 안 주면 따로 센다고 등록된 기능을 뺀 나머지(기본 묶음)만 남긴다."""
    if features is not None:
        return query.where(AiUsageLog.feature.in_(features))
    separate = [f for _, fs in _BUCKETS.values() for f in fs]
    return query.where(AiUsageLog.feature.not_in(separate)) if separate else query


def day_start(now: datetime) -> datetime:
    """하루 한도를 세는 날짜 경계(기본 한국 시간 자정)를 UTC 로."""
    offset = timedelta(hours=settings.ai_day_utc_offset_hours)
    local = now + offset
    return local.replace(hour=0, minute=0, second=0, microsecond=0) - offset


def _calls_since(
    db: Session,
    since: datetime,
    *,
    user_id: str | None,
    group_id: str | None,
    features: tuple[str, ...] | None = None,
) -> int:
    query = select(func.coalesce(func.sum(AiUsageLog.api_calls), 0)).where(
        AiUsageLog.created_at >= since, AiUsageLog.api_calls > 0
    )
    query = _only_bucket(query, features)
    if user_id is not None:
        query = query.where(AiUsageLog.user_id == user_id)
    if group_id is not None:
        query = query.where(AiUsageLog.group_id == group_id)
    return int(db.scalar(query) or 0)


def usage_today(db: Session, user_id: str, group_id: str) -> tuple[int, int]:
    """(내 오늘 호출 수, 우리 가족 오늘 호출 수) — 캐시 적중은 세지 않는다."""
    since = day_start(datetime.now(UTC))
    return (
        _calls_since(db, since, user_id=user_id, group_id=None),
        _calls_since(db, since, user_id=None, group_id=group_id),
    )


def calls_left(db: Session, user_id: str, group_id: str, feature: str) -> int:
    """feature 가 속한 묶음에서 오늘 더 부를 수 있는 횟수(내 한도와 우리 가족 한도 중 작은 쪽, 0 이상). 쿨다운은 보지 않는다."""
    limits, features = _bucket_of(feature)
    since = day_start(datetime.now(UTC))
    max_user = limits.per_user_per_day if limits else settings.ai_max_calls_per_user_per_day
    max_group = limits.per_group_per_day if limits else settings.ai_max_calls_per_group_per_day
    user_calls = _calls_since(db, since, user_id=user_id, group_id=None, features=features)
    group_calls = _calls_since(db, since, user_id=None, group_id=group_id, features=features)
    return max(0, min(max_user - user_calls, max_group - group_calls))


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _check_cooldown(
    db: Session, user_id: str, now: datetime, feature: str, exclude_id: int | None = None
) -> None:
    limits, features = _bucket_of(feature)
    cooldown = limits.cooldown_seconds if limits else settings.ai_request_cooldown_seconds
    if cooldown <= 0:
        return
    query = select(func.max(AiUsageLog.created_at)).where(
        AiUsageLog.user_id == user_id,
        AiUsageLog.api_calls > 0,
        AiUsageLog.created_at > now - timedelta(seconds=cooldown),
    )
    query = _only_bucket(query, features)
    if exclude_id is not None:  # 방금 내가 남긴 기록은 쿨다운 대상이 아니다
        query = query.where(AiUsageLog.id != exclude_id)
    last = db.scalar(query)
    if last is not None:
        wait = max(1, int((_aware(last) + timedelta(seconds=cooldown) - now).total_seconds()) + 1)
        raise ApiError(
            429,
            "ai_cooldown",
            "AI 요청은 잠시 간격을 두고 보낼 수 있어요. 조금 뒤에 다시 시도해 주세요",
            headers={"Retry-After": str(wait)},
        )


def _check_daily_limits(
    db: Session, user_id: str, group_id: str, feature: str, reserved: int = 0
) -> None:
    """reserved: 이미 내 기록(호출 1)이 들어 있어 한도 비교에서 빼야 하는 수(기록 뒤 재확인용)."""
    limits, features = _bucket_of(feature)
    since = day_start(datetime.now(UTC))
    user_calls = _calls_since(db, since, user_id=user_id, group_id=None, features=features)
    group_calls = _calls_since(db, since, user_id=None, group_id=group_id, features=features)
    user_calls, group_calls = user_calls - reserved, group_calls - reserved
    max_user = limits.per_user_per_day if limits else settings.ai_max_calls_per_user_per_day
    max_group = limits.per_group_per_day if limits else settings.ai_max_calls_per_group_per_day
    max_global = settings.ai_max_calls_global_per_day
    if max_global > 0:
        # 서버 전체 상한: 묶음(feature)과 상관없이 오늘 이 관문을 거친 모든 호출을 더한다(_calls_since 는 features=None 이면
        # 기본 묶음만 세므로 쓰지 않는다). 내 예약 기록(reserved)은 어느 묶음이든 이 합계에 들어 있다
        total = db.scalar(
            select(func.coalesce(func.sum(AiUsageLog.api_calls), 0)).where(
                AiUsageLog.created_at >= since, AiUsageLog.api_calls > 0
            )
        )
        global_calls = int(total or 0) - reserved
        if global_calls >= max_global:
            raise ApiError(
                429,
                "ai_daily_limit_global",
                "오늘은 AI 요청이 많아 잠시 쉬고 있어요. 내일 다시 이용해 주세요",
            )
    if user_calls >= max_user:
        raise ApiError(
            429,
            "ai_daily_limit_user",
            "오늘 쓸 수 있는 AI 요청 횟수를 모두 썼어요. 내일 다시 이용해 주세요",
        )
    if group_calls >= max_group:
        raise ApiError(
            429,
            "ai_daily_limit_group",
            "우리 가족이 오늘 쓸 수 있는 AI 요청 횟수를 모두 썼어요. 내일 다시 이용해 주세요",
        )


# ---------- 캐시 ----------
def _find_cache(db: Session, group_id: str, feature: str, key: str, now: datetime) -> dict | None:
    row = db.scalar(
        select(AiResultCache).where(
            AiResultCache.group_id == group_id,
            AiResultCache.feature == feature,
            AiResultCache.cache_key == key,
            AiResultCache.expires_at > now,
        )
    )
    return json.loads(row.result) if row else None


def _store_cache(
    db: Session,
    group_id: str,
    feature: str,
    key: str,
    result: dict,
    now: datetime,
    until: datetime | None = None,
) -> None:
    ttl = settings.ai_result_cache_ttl_seconds
    if until is None and ttl <= 0:
        return
    if until is not None and until <= now:
        return
    db.execute(  # 같은 키와, 이미 만료된 이 가족의 결과를 함께 지운다(만료된 요약·후보가 남아 쌓이지 않게)
        delete(AiResultCache).where(
            AiResultCache.group_id == group_id,
            (AiResultCache.expires_at <= now)
            | ((AiResultCache.feature == feature) & (AiResultCache.cache_key == key)),
        )
    )
    db.execute(
        delete(AiUsageLog).where(AiUsageLog.created_at < now - timedelta(days=USAGE_RETENTION_DAYS))
    )
    db.add(
        AiResultCache(
            group_id=group_id,
            feature=feature,
            cache_key=key,
            result=json.dumps(result, ensure_ascii=False),
            created_at=now,
            expires_at=until if until is not None else now + timedelta(seconds=ttl),
        )
    )
    try:
        db.commit()
    except IntegrityError:  # 다른 워커가 같은 결과를 먼저 저장했다 — 그대로 둔다
        db.rollback()


# ---------- 동시 실행 ----------
def _acquire_slot(
    db: Session, group_id: str, user_id: str, feature: str, now: datetime
) -> tuple[int, str]:
    db.execute(
        delete(AiInflight).where(
            AiInflight.group_id == group_id,
            AiInflight.started_at < now - timedelta(seconds=settings.ai_inflight_stale_seconds),
        )
    )
    db.commit()
    token = uuid.uuid4().hex
    for slot in range(max(1, settings.ai_max_concurrent_requests_per_group)):
        db.add(
            AiInflight(
                group_id=group_id,
                slot=slot,
                token=token,
                user_id=user_id,
                feature=feature,
                started_at=now,
            )
        )
        try:
            db.commit()
            return slot, token
        except IntegrityError:  # (group_id, slot) 가 이미 쓰이는 중 — 다음 칸을 본다
            db.rollback()
    raise ApiError(409, "ai_busy", "다른 AI 요청을 처리하고 있어요. 잠시 뒤에 다시 시도해 주세요")


def _release_slot(db: Session, group_id: str, slot: int, token: str) -> None:
    """내가 잡은 칸만 지운다 — 너무 오래 걸려 치워진 뒤 같은 칸을 잡은 다른 요청의 표시를 지우지 않는다."""
    db.rollback()
    db.execute(
        delete(AiInflight).where(
            AiInflight.group_id == group_id, AiInflight.slot == slot, AiInflight.token == token
        )
    )
    db.commit()


# ---------- 사용 기록 ----------
def _log(db: Session, **fields) -> AiUsageLog:
    row = AiUsageLog(**fields)
    db.add(row)
    db.commit()
    return row


def _log_cached(db: Session, user_id: str, group_id: str, feature: str, now: datetime) -> None:
    """캐시 적중도 기록하되(비용 0), 같은 사용자의 같은 적중은 짧은 시간 안에 한 줄만 남겨 표가 부푸는 것을 막는다."""
    recent = db.scalar(
        select(AiUsageLog.id)
        .where(
            AiUsageLog.group_id == group_id,
            AiUsageLog.user_id == user_id,
            AiUsageLog.feature == feature,
            AiUsageLog.status == "cached",
            AiUsageLog.created_at > now - timedelta(seconds=CACHED_LOG_DEDUPE_SECONDS),
        )
        .limit(1)
    )
    if recent is None:
        _log(
            db,
            group_id=group_id,
            user_id=user_id,
            feature=feature,
            api_calls=0,
            cache_hit=True,
            status="cached",
        )


def _log_limited(
    db: Session, user_id: str, group_id: str, feature: str, code: str, now: datetime
) -> None:
    """하루 한도에 걸려 거절한 요청도 기록한다(관리자가 한도에 걸린 사람을 보기 위함, 호출 수 0 이라 한도에는 안 센다).
    같은 사용자가 계속 눌러도 짧은 시간 안에는 한 줄만 남긴다."""
    recent = db.scalar(
        select(AiUsageLog.id)
        .where(
            AiUsageLog.user_id == user_id,
            AiUsageLog.feature == feature,
            AiUsageLog.status == "rejected",
            AiUsageLog.error_code == code,
            AiUsageLog.created_at > now - timedelta(seconds=CACHED_LOG_DEDUPE_SECONDS),
        )
        .limit(1)
    )
    if recent is None:
        _log(
            db,
            group_id=group_id,
            user_id=user_id,
            feature=feature,
            api_calls=0,
            status="rejected",
            error_code=code,
        )


def run(
    db: Session,
    *,
    user_id: str,
    group_id: str,
    feature: str,
    cache_key: str | None,
    call: Callable[[], tuple[dict, llm.JsonResult]],
    cache_until: datetime | None = None,
) -> Outcome:
    """AI 기능 하나를 가드 아래에서 실행한다. call() 은 (검증이 끝난 결과, LLM 응답)을 돌려주고, 실패하면 llm.LLMUnavailable 이나 ValueError.
    cache_key 는 같은 요청이면 같아야 하고, 분석 범위가 바뀌면(새 메시지 등) 달라져야 한다(그래야 캐시가 갱신된다).
    cache_key=None 이면 결과를 캐시에 읽지도 쓰지도 않는다(대화처럼 같은 요청이 없고 원문을 남기면 안 되는 기능).
    cache_until 을 주면 결과 캐시가 그 시각까지 남는다(주지 않으면 설정의 기본 시간 `ai_result_cache_ttl_seconds`). 하루 한 번만 만드는 기능이 당일 자정까지 쓰는 값이다.
    call() 이 돌려준 응답에 `calls`(실제 Anthropic 호출 수, 1 이상)가 있으면 그 수를 사용 기록·한도에 센다(도구 루프처럼 한 요청이 여러 번 부르는 경우)."""
    if not is_enabled(db, group_id):
        raise ApiError(
            403,
            "ai_not_enabled",
            "가족 그룹에서 AI 기능을 아직 켜지 않았어요. 가족 소유자나 관리자가 켤 수 있어요",
        )
    now = datetime.now(UTC)
    cached = _find_cache(db, group_id, feature, cache_key, now) if cache_key is not None else None
    if cached is not None:
        _log_cached(db, user_id, group_id, feature, now)
        return Outcome(cached, True, 0, 0, 0, None)
    if not llm.available():
        raise ApiError(503, "llm_unavailable", "AI 기능이 아직 서버에 설정되지 않았어요")
    _check_cooldown(
        db, user_id, now, feature
    )  # 빠른 거절(경합이 있어도 아래에서 칸을 잡은 뒤 다시 확인한다)
    try:
        _check_daily_limits(db, user_id, group_id, feature)
    except ApiError as exc:
        _log_limited(db, user_id, group_id, feature, exc.code, now)
        raise
    nested = (
        group_id in _slot_held_groups.get()
    )  # 바깥 요청이 이 가족의 칸을 쥐고 있다 — 한도·쿨다운은 그대로 센다
    slot, token = (0, "") if nested else _acquire_slot(db, group_id, user_id, feature, now)
    held = None if nested else _slot_held_groups.set(_slot_held_groups.get() | {group_id})
    try:
        # 칸을 잡는 사이 같은 결과를 다른 요청이 먼저 만들었을 수 있다 — AI 를 부르기 전에 한 번 더 본다
        cached = (
            _find_cache(db, group_id, feature, cache_key, datetime.now(UTC))
            if cache_key is not None
            else None
        )
        if cached is not None:
            _log_cached(db, user_id, group_id, feature, now)
            return Outcome(cached, True, 0, 0, 0, None)
        log = _log(
            db, group_id=group_id, user_id=user_id, feature=feature, api_calls=1, status="pending"
        )
        try:  # 기록(예약)을 남긴 뒤 한도·쿨다운을 다시 센다: 확인과 기록 사이에 끼어든 요청이 한도를 넘기지 못하게
            _check_cooldown(db, user_id, now, feature, exclude_id=log.id)
            _check_daily_limits(db, user_id, group_id, feature, reserved=1)
        except ApiError as exc:
            db.rollback()
            log.api_calls, log.status, log.error_code = 0, "rejected", exc.code
            db.commit()
            raise
        nested_features: list[str] = []
        nested_token = _nested_features.set(nested_features)
        try:
            result, response = call()
        except (llm.LLMUnavailable, ValueError) as exc:
            db.rollback()
            log.status = "error"
            log.api_calls = max(1, int(getattr(exc, "calls", 1)))  # 실패 전까지 부른 횟수
            log.error_code = "invalid_output" if isinstance(exc, ValueError) else "llm_failed"
            _log_nested(db, log, nested_features)
            db.commit()
            raise ApiError(
                503, "llm_failed", "AI 요청을 처리하지 못했어요. 잠시 후 다시 시도해 주세요"
            ) from None
        except ApiError as exc:
            # 호출 도중 난 공통 오류(예: 개인정보 보호 503). 예약해 둔 기록을 열어 둔 채(pending) 두지 않고 닫는다.
            # 호출 수는 오류가 알려 준 만큼만 센다(외부 모델을 부르기 전에 끝났으면 0)
            db.rollback()
            log.status, log.error_code = "error", exc.code
            log.api_calls = max(0, int(getattr(exc, "calls", 0)))
            db.commit()
            raise
        finally:
            _nested_features.reset(nested_token)
        calls = max(1, int(getattr(response, "calls", 1)))
        log.status, log.model, log.api_calls = "ok", response.model, calls
        log.input_tokens, log.output_tokens = response.input_tokens, response.output_tokens
        _log_nested(db, log, nested_features)
        db.commit()
        if cache_key is not None:
            _store_cache(db, group_id, feature, cache_key, result, now, cache_until)
        return Outcome(
            result, False, calls, response.input_tokens, response.output_tokens, response.model
        )
    finally:
        if held is not None:
            _slot_held_groups.reset(held)
            _release_slot(db, group_id, slot, token)
