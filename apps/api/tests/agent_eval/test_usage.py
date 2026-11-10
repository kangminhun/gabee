"""모델 호출 측정기 시험(L0). 가짜 응답을 `transport.post_messages` 자리에 끼우고 실제 네트워크·모델은 쓰지 않는다."""

import json
from decimal import Decimal as D

import httpx
import pytest
from sqlalchemy import select

from app.features.billing import agent as billing_agent
from app.features.family_group.models import User
from app.features.schedule.agent import handler
from app.features.schedule.agent.schemas import AgentRequest
from app.shared.config import settings
from app.shared.db import SessionLocal
from app.shared.llm import eval_hook, transport
from evals.agent_eval.cost import BudgetExceeded, Ledger, Scope, call_cost
from evals.agent_eval.usage import ledger_guard, meter_llm_calls

MODEL = "claude-haiku-5-5"


def _usage(i=100, o=20):
    return {"input_tokens": i, "output_tokens": o}


def _json_payload(data, i=100, o=20):
    return {
        "content": [{"type": "text", "text": json.dumps(data)}],
        "usage": _usage(i, o),
        "model": MODEL,
    }


def _install(monkeypatch, *payloads):
    queue = iter(payloads)
    calls = []

    def fake(body, **kwargs):
        calls.append(body)
        reply = next(queue)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(transport, "post_messages", fake)
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")
    return calls


@pytest.fixture
def me(client, family):
    a, _, group = family
    with SessionLocal() as db:
        user = db.scalars(select(User).where(User.name == "지민")).first()
    return user, group["id"]


def test_the_schedule_classification_call_is_counted_without_touching_app_code(me, monkeypatch):
    user, gid = me
    data = {
        "intent": "register",
        "reply": "",
        "event_ids": [],
        "register": {"title": "치과", "date": "2099-01-01"},
    }
    _install(monkeypatch, _json_payload(data, 321, 45))
    with meter_llm_calls() as meter, SessionLocal() as db:
        handler.handle(
            db, user.id, gid, AgentRequest(text="치과 등록", channel="personal"), guarded=False
        )
    assert [(c.model, c.tokens_in, c.tokens_out, c.ok) for c in meter.calls] == [
        (MODEL, 321, 45, True)
    ]


def test_tool_loop_calls_are_counted_and_agree_with_the_hook(me, monkeypatch):
    user, gid = me
    tool = {
        "content": [
            {
                "type": "tool_use",
                "id": "t1",
                "name": "get_month_summary",
                "input": {"month": "2026-10"},
            }
        ],
        "usage": _usage(50, 10),
        "model": MODEL,
    }
    done = {"content": [{"type": "text", "text": "합계"}], "usage": _usage(70, 5), "model": MODEL}
    _install(monkeypatch, tool, done)
    with eval_hook.recording() as rec, meter_llm_calls() as meter, SessionLocal() as db:
        billing_agent.ask(
            db, gid, user, "얼마 썼어?", guarded=False
        )  # post 를 주지 않아 transport 를 지난다
    assert [(c.tokens_in, c.tokens_out) for c in meter.calls] == [(50, 10), (70, 5)]
    assert (meter.tokens_in, meter.tokens_out) == (rec.tokens_in, rec.tokens_out) == (120, 15)
    assert len(meter.calls) == rec.llm_calls == 2


def test_a_before_hook_that_raises_stops_the_call_before_it_is_made(monkeypatch):
    calls = _install(monkeypatch, _json_payload({}))

    def stop(body):
        raise BudgetExceeded(Scope.RUN, D(3), D(2))

    with meter_llm_calls(before=stop) as meter, pytest.raises(BudgetExceeded):
        transport.post_messages({"model": MODEL, "max_tokens": 10})
    assert calls == [] and meter.calls == []  # 실제 호출도 기록도 없다


def test_a_failed_call_is_recorded_with_zero_tokens_and_the_error_still_propagates(monkeypatch):
    _install(monkeypatch, httpx.ConnectError("끊김"))
    with meter_llm_calls() as meter, pytest.raises(httpx.ConnectError):
        transport.post_messages({"model": MODEL, "max_tokens": 10})
    assert [(c.tokens_in, c.tokens_out, c.ok) for c in meter.calls] == [(0, 0, False)]


def test_counted_calls_go_into_the_cost_ledger_and_unknown_models_are_refused(monkeypatch):
    _install(monkeypatch, _json_payload({}, 1000, 200), _json_payload({}, 500, 100))
    with meter_llm_calls() as meter:
        transport.post_messages({"model": MODEL, "max_tokens": 10})
        transport.post_messages({"model": MODEL, "max_tokens": 10})
    ledger = Ledger((Scope.RUN,))
    meter.record_into(ledger, "c1", 0)
    assert ledger.total == call_cost(MODEL, 1000, 200) + call_cost(MODEL, 500, 100)
    assert [u.call_index for u in ledger.usages] == [0, 1]
    _install(monkeypatch, {**_json_payload({}), "model": "mystery-model"})
    with meter_llm_calls() as meter:
        transport.post_messages({"model": "mystery-model", "max_tokens": 10})
    with pytest.raises(ValueError):
        meter.record_into(Ledger((Scope.RUN,)), "c1", 0)


def test_the_ledger_guard_blocks_calls_that_could_exceed_the_cap(monkeypatch):
    calls = _install(monkeypatch, _json_payload({}))
    tiny = Ledger((Scope.RUN,), caps={Scope.RUN: D("0.0001")})
    guard = ledger_guard(tiny)
    body = {"model": MODEL, "max_tokens": 4000, "messages": [{"role": "user", "content": "안녕"}]}
    with meter_llm_calls(before=guard), pytest.raises(BudgetExceeded):
        transport.post_messages(body)
    assert calls == []
    small = {**body, "max_tokens": 10}
    with meter_llm_calls(before=guard) as meter:
        transport.post_messages(small)  # 상한 안이면 통과한다
    assert len(meter.calls) == 1


def test_the_original_function_is_restored_even_after_an_error(monkeypatch):
    _install(monkeypatch, _json_payload({}))
    before = transport.post_messages
    with pytest.raises(ZeroDivisionError), meter_llm_calls():
        assert transport.post_messages is not before
        raise ZeroDivisionError
    assert transport.post_messages is before
