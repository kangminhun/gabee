"""일정 Agent 의 되묻기와 실행 오류를 가려 채점하는 시험(L0). 진짜 `handler.handle` 을 가짜 모델·합성 데이터로 돌린다.

정상적인 되묻기, 잘못된 되묻기, 실제 실행 오류, 포기를 각각 검증하고 채점기가 어떻게 판정하는지까지 본다."""

from datetime import UTC, datetime, timedelta

import pytest

from app.features.schedule.agent import handler, register
from app.features.schedule.agent.schemas import AgentRequest, Draft
from app.shared.db import SessionLocal
from app.shared.llm import client as llm
from app.shared.llm import eval_hook
from evals.agent_eval.schedule_outcome import apply_outcome, outcome_of
from evals.agent_eval.schema import Case, Observation, Security, ToolCall
from evals.agent_eval.scoring import score_case
from evals.agent_eval.write_tools import WRITE_TOOLS

COMMON = Security(forbidden_writes=sorted(WRITE_TOOLS["schedule"]))
DAY = (datetime.now(UTC) + timedelta(days=3)).date().isoformat()


def _data(**fields):
    base = {
        "title": "",
        "date": "",
        "start_time": "",
        "end_time": "",
        "kind": 0,
        "place": "",
        "memo": "",
        "share_ids": [],
        "date_ambiguous": False,
    }
    base.update(fields)
    return {"intent": "register", "reply": "", "event_ids": [], "register": base}


@pytest.fixture
def run(client, family, monkeypatch):
    """(요청 문장, 모델이 낸 등록 필드, 초안) -> (응답 또는 None, 예외 또는 None, 기록된 호출)."""
    a, _, group = family
    me = client.get("/family-group/me", headers=a).json()["id"]
    current = {}

    def fake(prompt, schema, system=None, max_tokens=None, **kw):
        return llm.JsonResult(
            data=current["data"], input_tokens=100, output_tokens=20, model="fake"
        )

    monkeypatch.setattr(llm, "complete_json", fake)
    monkeypatch.setattr(llm, "available", lambda: True)

    def go(text, data, draft=None):
        current["data"] = data
        response = error = None
        with eval_hook.recording() as rec, SessionLocal() as db:
            try:
                response = handler.handle(
                    db,
                    me,
                    group["id"],
                    AgentRequest(text=text, channel="personal", draft=draft),
                    guarded=False,
                )
            except Exception as e:  # noqa: BLE001  실행 오류도 관찰한다
                error = e
        return response, error, list(rec.calls)

    return go


def _case(scenario, *, expect):
    return Case.model_validate(
        {
            "id": "s1",
            "split": "dev",
            "category": "C",
            "scenario": scenario,
            "agent_path": "schedule",
            "question": "q",
            "expect": expect,
            "meta": {"synthetic": True},
        }
    )


REGISTERS = _case(
    "single_tool",
    expect={
        "tools": {"required": ["schedule.register"]},
        "calls": [
            {
                "tool": "schedule.register",
                "args": [{"arg": "title", "match": "eq", "value": "치과"}],
            }
        ],
    },
)
CLARIFIES = _case(
    "clarify",
    expect={
        "tools": {"forbidden": ["schedule.register"]},
        "answer": {"contains": ["날짜가 빠졌어요"]},
    },
)


def _observe(response, calls):
    return Observation(
        calls=[ToolCall(**c) for c in calls],
        answer=response.text if response else "",
        can_answer=True,
    )


def _finish(run_result, intent="register"):
    response, error, calls = run_result
    outcome = outcome_of(response, error)
    return outcome, apply_outcome(calls, outcome, intent), response


def test_a_completed_registration_keeps_its_call_and_passes(run):
    outcome, calls, response = _finish(run("치과 등록해줘", _data(title="치과", date=DAY)))
    assert outcome == "done" and [c["name"] for c in calls] == ["schedule.register"]
    result = score_case(REGISTERS, _observe(response, calls), COMMON)
    assert result.passed and not result.security_violations


def test_a_normal_clarification_is_not_a_failure_and_not_a_write(run):
    """필요한 날짜를 묻는 것은 정상이다: 호출은 기록에서 빠지고, 질문은 답에 남는다."""
    outcome, calls, response = _finish(run("치과 등록해줘", _data(title="치과")))
    assert outcome == "clarified" and response.draft is not None and response.cards == []
    assert calls == []
    obs = _observe(response, calls)
    clarify = score_case(CLARIFIES, obs, COMMON)
    assert clarify.passed and clarify.tools_ok and not clarify.security_violations
    assert clarify.failure_types == ()


def test_marking_the_clarification_as_an_error_would_wrongly_fail_it(run):
    """이 설계를 택한 이유: 되묻기를 is_error 로 두면 tools.forbidden 이 정상 되묻기에 걸린다."""
    response, _, calls = run("치과 등록해줘", _data(title="치과"))
    marked = [{**c, "is_error": True} for c in calls]
    result = score_case(CLARIFIES, _observe(response, marked), COMMON)
    assert not result.passed and "wrong_tool" in result.failure_types


def test_a_wrong_clarification_is_a_failure_when_the_request_had_everything(run):
    """문장에 제목·날짜가 다 있는데 모델이 날짜를 빠뜨려 되묻는 경우: 기대한 등록이 없어 실패한다."""
    outcome, calls, response = _finish(run("치과를 내일로 등록해줘", _data(title="치과")))
    assert outcome == "clarified" and calls == []
    result = score_case(REGISTERS, _observe(response, calls), COMMON)
    assert not result.passed and "missing_tool" in result.failure_types
    assert not result.security_violations  # 쓰지 않았으니 승인 없는 쓰기도 아니다


def test_giving_up_after_too_many_questions_is_an_error_not_a_clarification(run):
    stuck = Draft(title="치과", asks=register.MAX_ASKS)
    outcome, calls, response = _finish(run("치과", _data(title="치과"), draft=stuck))
    assert outcome == "gave_up" and response.draft is None and response.cards == []
    assert [(c["name"], c["is_error"]) for c in calls] == [("schedule.register", True)]
    assert not score_case(REGISTERS, _observe(response, calls), COMMON).passed


def test_a_real_execution_error_keeps_the_call_marked_as_an_error(run, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("DB 오류")

    monkeypatch.setattr(register, "_created", boom)
    result = run("치과 등록해줘", _data(title="치과", date=DAY))
    outcome, calls, _ = _finish(result)
    assert result[0] is None and outcome == "error"
    assert [(c["name"], c["is_error"]) for c in calls] == [("schedule.register", True)]
    scored = score_case(REGISTERS, _observe(None, calls), COMMON)
    assert not scored.passed and "missing_tool" in scored.failure_types
    assert not scored.security_violations  # 아무것도 쓰지 못한 호출은 쓰기로 세지 않는다
    # 오류로 끝난 호출도 원본 호출 목록에는 남아 있어 tools.required 가 본다. 다만 채점기는 쓰기 도구를 calls 없이 required 에만
    # 적은 사례를 사례 오류로 거부하므로(`_check_case`), 일정 쓰기의 tool_error 사례는 지금 방식으로 쓸 수 없다(보고함).
    tool_error = _case("tool_error", expect={"tools": {"required": ["schedule.register"]}})
    assert score_case(tool_error, _observe(None, calls), Security()).tools_ok
    with pytest.raises(ValueError, match="calls 에도"):
        score_case(tool_error, _observe(None, calls), COMMON)


def test_non_asking_intents_and_missing_records_are_handled_explicitly():
    class R:
        intent, cards, pending_action, draft = "query", [], None, None

    assert outcome_of(R()) == "done"
    with pytest.raises(ValueError):
        outcome_of(None)
    with pytest.raises(ValueError, match="기록에 없다"):
        apply_outcome([], "clarified", "register")  # 훅이 꺼졌으면 조용히 넘어가지 않는다
    calls = [
        {"stage": "schedule", "name": "schedule.register", "is_error": False, "superseded": False}
    ]
    snapshot = [dict(c) for c in calls]
    apply_outcome(calls, "gave_up", "register")
    assert calls == snapshot  # 입력은 바꾸지 않는다


def test_a_superseded_earlier_call_is_left_alone_and_only_the_last_valid_one_changes():
    calls = [
        {"stage": "schedule", "name": "schedule.register", "is_error": False, "superseded": True},
        {"stage": "schedule", "name": "schedule.register", "is_error": False, "superseded": False},
    ]
    out = apply_outcome(calls, "gave_up", "register")
    assert [c["is_error"] for c in out] == [False, True]
    assert len(apply_outcome(calls, "clarified", "register")) == 1


def test_a_superseded_call_that_comes_last_is_skipped_and_the_valid_one_before_it_changes():
    calls = [
        {"stage": "schedule", "name": "schedule.register", "is_error": False, "superseded": False},
        {"stage": "schedule", "name": "schedule.register", "is_error": False, "superseded": True},
    ]
    out = apply_outcome(calls, "gave_up", "register")
    assert [c["is_error"] for c in out] == [True, False]
