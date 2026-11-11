"""주간 가족 뉴스 생성(`POST /report/news`) 시험. LLM 은 가짜로 바꾸고 외부 네트워크는 부르지 않는다(부르면 실패).

재료 제공자는 시험이 `weekly_sources._providers` 를 바꿔 끼운다(실제 일정·문서 DB 대신). 시간은 `current_time` 으로 고정한다.
"""

import uuid
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.features.weekly_news import generate
from app.features.weekly_news import router as news_router
from app.features.weekly_news.models import MemberWeeklyNews
from app.main import app
from app.shared import ai_guard, weekly_sources
from app.shared.ai_usage import AiUsageLog
from app.shared.config import settings
from app.shared.db import SessionLocal
from app.shared.llm import client as llm
from app.shared.weekly_sources import SourceRecord

URL = "/report/news"
LAST_MON = date(2026, 11, 2)
WED = datetime(2026, 11, 11, 3, 0, tzinfo=UTC)  # 수요일 12:00 KST
SUN_1759 = datetime(2026, 11, 15, 8, 59, tzinfo=UTC)
THIS_MON = date(2026, 11, 9)


class FakeLLM:
    """llm.complete_json 대신 쓰는 가짜. 호출 수와 프롬프트를 센다."""

    def __init__(self):
        self.calls = []
        self.data = None
        self.error = None

    def __call__(self, prompt, schema, system=None, max_tokens=None, **kw):
        self.calls.append({"prompt": prompt, "schema": schema, "system": system, **kw})
        if self.error is not None:
            raise self.error
        data = self.data if self.data is not None else good()
        return llm.JsonResult(data=data, input_tokens=120, output_tokens=40, model="fake-model")


def good():
    return {
        "title": "치과와 생일이 있던 주",
        "items": [
            {"text": "화요일 오후 2시 30분에 치과에 다녀왔어요", "source_ids": ["e1"]},
            {"text": "[PERSON_1] 생일 파티가 있었어요", "source_ids": ["e2"]},
        ],
    }


RECORDS = [
    SourceRecord("event", "ev-1", "치과 진료", date(2026, 11, 3), "14:30"),
    SourceRecord("event", "ev-2", "지민 생일 파티", date(2026, 11, 7), "18:00"),
]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(settings, "ai_day_utc_offset_hours", 9)
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")
    monkeypatch.setattr(settings, "ai_request_cooldown_seconds", 0)
    monkeypatch.setattr(settings, "ai_news_cooldown_seconds", 0)
    generate.register()

    def no_http(*a, **k):
        raise AssertionError("httpx 가 불렸다")

    monkeypatch.setattr(httpx, "post", no_http)
    monkeypatch.setattr(httpx.Client, "post", no_http)
    monkeypatch.setattr(httpx.Client, "send", no_http)
    yield
    monkeypatch.undo()
    generate.register()


@pytest.fixture
def fake(monkeypatch):
    f = FakeLLM()
    monkeypatch.setattr(llm, "complete_json", f)
    return f


@pytest.fixture
def at():
    def set_now(now: datetime) -> None:
        app.dependency_overrides[news_router.current_time] = lambda: now

    set_now(WED)
    yield set_now
    app.dependency_overrides.pop(news_router.current_time, None)


@pytest.fixture
def records(monkeypatch):
    """재료 제공자를 가짜로 바꾼다. `records.items` 를 바꾸면 다음 수집부터 반영된다."""

    class Box:
        items = list(RECORDS)
        fail = False
        reads = 0

    def provider(db, group_id, user_id, start, end):
        Box.reads += 1
        if Box.fail:
            raise RuntimeError("provider down")
        return list(Box.items)

    monkeypatch.setitem(weekly_sources._providers, "schedule", ("schedule", provider))
    monkeypatch.setitem(weekly_sources._providers, "documents", ("documents", lambda *a: []))
    return Box


def _ids(client, headers) -> tuple[str, str]:
    me = client.get("/family-group/me", headers=headers).json()
    return me["id"], me["active_group_id"]


def _enable(group_id: str, user_id: str, value: bool = True) -> None:
    with SessionLocal() as db:
        ai_guard.set_enabled(db, group_id, user_id, value)


@pytest.fixture
def ready(client, family, fake, at, records):
    a, b, _ = family
    uid, gid = _ids(client, a)
    _enable(gid, uid)
    return a, b


def post(client, headers, week=LAST_MON):
    return client.post(URL, params={"week_start": week.isoformat()}, headers=headers)


def rows(**where):
    with SessionLocal() as db:
        q = select(MemberWeeklyNews)
        for k, v in where.items():
            q = q.where(getattr(MemberWeeklyNews, k) == v)
        return list(db.scalars(q))


def logs():
    with SessionLocal() as db:
        return list(db.scalars(select(AiUsageLog).where(AiUsageLog.feature == generate.FEATURE)))


# ── 정상 흐름 ─────────────────────────────────────────────────


def test_generates_validates_restores_names_and_saves(client, ready, fake):
    a, _ = ready
    r = post(client, a)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ready" and body["ai_generated"] is True
    assert body["title"] == "치과와 생일이 있던 주"
    texts = [i["text"] for i in body["items"]]
    assert "지민 생일 파티가 있었어요" in texts  # 토큰이 실제 이름으로 되돌아왔다
    assert not any("[PERSON" in t for t in texts)
    assert {s["id"] for s in body["sources"]} == {"e1", "e2"}
    assert body["model"] == "fake-model"
    assert len(fake.calls) == 1
    saved = rows()
    assert len(saved) == 1 and saved[0].status == "ok" and saved[0].prompt_version == "v1"
    assert saved[0].input_tokens == 120 and saved[0].output_tokens == 40
    assert [lg.status for lg in logs()] == ["ok"]


def test_real_names_never_reach_the_llm_prompt(client, ready, fake):
    a, _ = ready
    assert post(client, a).status_code == 200
    sent = fake.calls[0]["prompt"] + (fake.calls[0]["system"] or "")
    assert "지민" not in sent and "수진" not in sent
    assert "[PERSON_1]" in sent
    assert "치과 진료" in sent  # 이름이 아닌 제목은 그대로
    # 메모·장소·본문 같은 필드는 프롬프트에 없다: 기록은 id·종류·날짜·시각·제목만
    assert set(__import__("json").loads(fake.calls[0]["prompt"].split("기록:\n")[1])[0]) == {
        "id",
        "kind",
        "date",
        "time",
        "title",
    }


def test_second_call_returns_saved_news_without_calling_the_llm(client, ready, fake):
    a, _ = ready
    first = post(client, a).json()
    second = post(client, a).json()
    assert len(fake.calls) == 1
    assert second == first
    assert len(rows()) == 1 and len(logs()) == 1


def test_get_returns_what_post_saved(client, ready):
    a, _ = ready
    made = post(client, a).json()
    got = client.get(URL, params={"week_start": LAST_MON.isoformat()}, headers=a).json()
    assert got == made


def test_each_member_gets_their_own_news(client, ready, fake):
    a, b = ready
    assert post(client, a).status_code == 200
    assert post(client, b).status_code == 200
    assert len(fake.calls) == 2
    assert len(rows()) == 2


def test_model_setting_is_passed_when_set(client, ready, fake, monkeypatch):
    a, _ = ready
    monkeypatch.setattr(settings, "weekly_news_model", "claude-test-model")
    post(client, a)
    assert fake.calls[0]["model"] == "claude-test-model"


# ── 막히는 경우 ───────────────────────────────────────────────


def test_ai_not_enabled_is_403_and_leaves_nothing(client, family, fake, at, records):
    a, _, _ = family
    r = post(client, a)
    assert r.status_code == 403 and r.json()["code"] == "ai_not_enabled"
    assert fake.calls == [] and rows() == [] and logs() == []


def test_this_week_before_sunday_1800_is_409(client, ready, fake, at):
    a, _ = ready
    at(SUN_1759)
    r = post(client, a, week=THIS_MON)
    assert r.status_code == 409 and r.json()["code"] == "news_not_ready"
    assert fake.calls == [] and rows() == []


@pytest.mark.parametrize("week", [date(2026, 11, 3), date(2026, 11, 16), date(2025, 1, 6)])
def test_invalid_week_is_400(client, ready, week):
    a, _ = ready
    r = post(client, a, week=week)
    assert r.status_code == 400 and r.json()["code"] == "invalid_week"


def test_no_materials_is_empty_without_calling_the_llm(client, ready, fake, records):
    a, _ = ready
    records.items = []
    r = post(client, a)
    assert r.status_code == 200 and r.json()["status"] == "empty"
    assert fake.calls == [] and [x.status for x in rows()] == ["empty"]
    assert logs() == []


def test_empty_week_can_be_generated_later_when_materials_appear(client, ready, fake, records):
    a, _ = ready
    records.items = []
    assert post(client, a).json()["status"] == "empty"
    records.items = list(RECORDS)
    assert post(client, a).json()["status"] == "ready"
    assert len(fake.calls) == 1 and [x.status for x in rows()] == ["ok"]


def test_all_providers_failing_is_empty_not_500(client, ready, fake, records):
    a, _ = ready
    records.fail = True
    r = post(client, a)
    assert r.status_code == 200 and r.json()["status"] == "empty"
    assert fake.calls == []


# ── 실패·검증 ─────────────────────────────────────────────────


def test_llm_failure_is_failed_status_and_can_be_retried(client, ready, fake):
    a, _ = ready
    fake.error = llm.LLMUnavailable("down")
    r = post(client, a)
    assert r.status_code == 200 and r.json()["status"] == "failed"
    assert r.json()["items"] == []
    row = rows()[0]
    assert row.status == "failed" and row.error_code == "llm_failed" and row.body is None
    fake.error = None
    again = post(client, a).json()
    assert again["status"] == "ready" and len(fake.calls) == 2
    assert [x.status for x in rows()] == ["ok"]


def test_hallucinated_sentences_are_dropped_and_good_ones_kept(client, ready, fake):
    a, _ = ready
    fake.data = {
        "title": "한 주",
        "items": [
            {"text": "화요일 오후 2시 30분에 치과에 다녀왔어요", "source_ids": ["e1"]},
            {"text": "없는 기록을 인용한 문장이에요", "source_ids": ["e9"]},
            {"text": "치과에 99명이 모였어요", "source_ids": ["e1"]},
            {"text": "근거를 안 댄 문장이에요", "source_ids": []},
        ],
    }
    body = post(client, a).json()
    assert body["status"] == "ready"
    assert [i["source_ids"] for i in body["items"]] == [["e1"]]
    assert [s["id"] for s in body["sources"]] == ["e1"]


def test_unknown_pseudonym_token_sentence_is_dropped(client, ready, fake):
    a, _ = ready
    fake.data = {
        "title": "한 주",
        "items": [
            {"text": "[PERSON_2] 생일 파티가 있었어요", "source_ids": ["e2"]},
            {"text": "화요일 오후 2시 30분에 치과에 다녀왔어요", "source_ids": ["e1"]},
        ],
    }
    body = post(client, a).json()
    assert [i["source_ids"] for i in body["items"]] == [["e1"]]
    assert "PERSON" not in str(body)


def test_token_not_in_the_cited_source_is_dropped(client, ready, fake):
    # [PERSON_1] 은 e2 의 제목에만 있다. e1 을 인용하면서 그 사람 이름을 쓰면 버린다
    a, _ = ready
    fake.data = {
        "title": "한 주",
        "items": [
            {"text": "[PERSON_1] 와 치과에 갔어요", "source_ids": ["e1"]},
            {"text": "화요일 오후 2시 30분에 치과에 다녀왔어요", "source_ids": ["e1"]},
        ],
    }
    body = post(client, a).json()
    assert len(body["items"]) == 1 and "지민" not in str(body)


def test_no_valid_sentence_is_failed_with_invalid_output(client, ready, fake):
    a, _ = ready
    fake.data = {"title": "x", "items": [{"text": "근거 없음", "source_ids": ["e9"]}]}
    r = post(client, a)
    assert r.status_code == 200 and r.json()["status"] == "failed"
    row = rows()[0]
    assert row.status == "failed" and row.error_code == "invalid_output"
    assert row.model == "fake-model" and row.input_tokens == 120


def test_bad_shape_is_failed(client, ready, fake):
    a, _ = ready
    fake.data = {"title": "x", "items": "문자열"}
    assert post(client, a).json()["status"] == "failed"
    fake.data = {"unexpected": 1}
    assert post(client, a).json()["status"] == "failed"


# ── 한도·동시성 ────────────────────────────────────────────────


def test_per_user_daily_limit_is_429_and_leaves_no_pending_row(client, ready, fake, monkeypatch):
    a, _ = ready
    monkeypatch.setattr(settings, "ai_news_max_calls_per_user_per_day", 1)
    generate.register()
    fake.error = llm.LLMUnavailable("down")
    assert post(client, a).json()["status"] == "failed"  # 1회 사용
    fake.error = None
    r = post(client, a)
    assert r.status_code == 429, r.text
    assert [x.status for x in rows()] == ["failed"]  # pending 이 아니라 직전 실패 줄이 남는다
    assert len(fake.calls) == 1


def test_limit_exceeded_on_first_try_leaves_no_row(client, ready, fake, monkeypatch):
    a, _ = ready
    monkeypatch.setattr(settings, "ai_news_max_calls_per_user_per_day", 0)
    generate.register()
    r = post(client, a)
    assert r.status_code == 429
    assert rows() == [] and fake.calls == []


def test_missing_api_key_is_503_and_leaves_no_row(client, ready, fake, monkeypatch):
    a, _ = ready
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    # complete_json 은 가짜지만 llm.available() 이 키를 본다
    r = post(client, a)
    assert r.status_code == 503 and r.json()["code"] == "llm_unavailable"
    assert rows() == [] and fake.calls == []


def _put_pending(user_id, group_id, updated_at):
    with SessionLocal() as db:
        db.add(
            MemberWeeklyNews(
                id=uuid.uuid4().hex,
                group_id=group_id,
                user_id=user_id,
                week_start=LAST_MON,
                status="pending",
                created_at=updated_at,
                updated_at=updated_at,
            )
        )
        db.commit()


def test_fresh_pending_row_blocks_a_second_generation(client, ready, fake):
    a, _ = ready
    uid, gid = _ids(client, a)
    _put_pending(uid, gid, WED - timedelta(seconds=30))  # 시험의 현재(WED) 기준으로 방금
    r = post(client, a)
    assert r.status_code == 200 and r.json()["status"] == "pending"
    assert fake.calls == []


def test_stale_pending_row_is_taken_over(client, ready, fake, at):
    a, _ = ready
    uid, gid = _ids(client, a)
    _put_pending(uid, gid, WED - timedelta(minutes=30))
    r = post(client, a)
    assert r.json()["status"] == "ready" and len(fake.calls) == 1
    assert [x.status for x in rows()] == ["ok"]


def test_claim_is_exclusive_when_two_requests_race(client, ready):
    from app.features.weekly_news import repository

    a, _ = ready
    uid, gid = _ids(client, a)
    with SessionLocal() as db1, SessionLocal() as db2:
        first = repository.claim(db1, gid, uid, LAST_MON, WED, generate.PENDING_STALE)
        second = repository.claim(db2, gid, uid, LAST_MON, WED, generate.PENDING_STALE)
    assert first is not None and second is None
    assert [x.status for x in rows()] == ["pending"]


def test_failed_row_is_claimable_again_but_ok_row_is_not(client, ready):
    from app.features.weekly_news import repository

    a, _ = ready
    uid, gid = _ids(client, a)
    with SessionLocal() as db:
        repository.save_status(db, gid, uid, LAST_MON, "failed", "llm_failed", WED)
        assert repository.claim(db, gid, uid, LAST_MON, WED, generate.PENDING_STALE) is not None
        repository.save_ok(
            db,
            gid,
            uid,
            LAST_MON,
            body={"title": "t", "items": []},
            sources=[],
            model="m",
            prompt_version="v1",
            input_tokens=1,
            output_tokens=1,
            now=WED,
        )
        assert repository.claim(db, gid, uid, LAST_MON, WED, generate.PENDING_STALE) is None


# ── 권한 ──────────────────────────────────────────────────────


def test_other_family_cannot_see_or_trigger_my_news(client, ready, other_family, fake):
    a, _ = ready
    post(client, a)
    r = client.get(URL, params={"week_start": LAST_MON.isoformat()}, headers=other_family)
    assert r.json()["status"] in ("not_generated", "too_early")
    outsider = post(client, other_family)  # 그 가족은 AI 동의가 꺼져 있다
    assert outsider.status_code == 403
    assert len(fake.calls) == 1


def test_post_requires_login(client):
    r = client.post(URL)
    assert r.status_code in (401, 403)


def test_usage_log_has_no_news_text(client, ready):
    a, _ = ready
    post(client, a)
    for lg in logs():
        dumped = str({c.name: getattr(lg, c.name) for c in lg.__table__.columns})
        assert "치과" not in dumped and "생일" not in dumped


def test_saved_news_is_returned_without_reading_materials_again(client, ready, records):
    a, _ = ready
    post(client, a)
    reads = records.reads
    post(client, a)
    assert records.reads == reads  # 저장된 ok 뉴스는 재료를 다시 모으지도 않는다


def test_ai_off_with_no_materials_does_not_write_an_empty_row(client, family, fake, at, records):
    a, _, _ = family
    records.items = []
    r = post(client, a)
    assert r.status_code == 403 and rows() == []


def test_restored_names_are_validated_again_against_the_real_sources(client, ready, fake, records):
    """가명 상태(토큰 10자)에서는 120자 안인데 실제 이름으로 되돌리면 넘는 문장은 버린다(복원 뒤 재검증)."""
    from app.features.family_group.models import User

    a, _ = ready
    uid, _ = _ids(client, a)
    long_name = "가나다라마바사아자차카타파하거너더러"  # 18자
    with SessionLocal() as db:
        db.get(User, uid).name = long_name
        db.commit()
    records.items = [SourceRecord("event", "ev-9", f"{long_name} 생일", date(2026, 11, 7), None)]
    text = " ".join(["[PERSON_1]"] * 9)  # 89자 → 되돌리면 9*18+8 = 170자
    fake.data = {"title": "x", "items": [{"text": text, "source_ids": ["e1"]}]}
    r = post(client, a)
    assert r.json()["status"] == "failed"
    assert rows()[0].error_code == "invalid_output"
    assert long_name not in fake.calls[0]["prompt"]
