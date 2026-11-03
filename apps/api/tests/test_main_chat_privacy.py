"""메인 AI 채팅의 개인정보 가명화 시험: 가짜 모델이 받은 모든 요청 본문에 가족 실명·전화·주소·이메일·계좌가 없어야 한다.

가짜 데이터는 `tests/privacy_fixtures.py`(전부 가상). 모델은 가짜 `post` 로 대신하고 외부 서비스는 부르지 않는다.
탐지기가 원래 놓치는 값(010 없는 8자리 번호, 한글 숫자 전화, 낯선 이름 등)은 맨 아래 "알려진 한계" 표(xfail)에 모았다."""

import copy
import json
import re

import pytest

from app.features.ai_assistant import agents
from app.features.ai_assistant.knowledge import rag_chat, tools
from app.features.ai_assistant.knowledge.rag_privacy import PRIVACY_NOTE
from app.features.family_group.models import User
from app.shared.config import settings
from app.shared.db import SessionLocal
from app.shared.privacy import PrivacyUnavailable
from tests import privacy_fixtures as fx

PERSON = re.compile(r"\[PERSON_\d+\]")


# ---------- 도구
class FakeModel:
    """차례대로 응답을 돌려주는 가짜 모델. 받은 요청 본문을 모두 모아 둔다(복사본)."""

    def __init__(self, *steps):
        self.steps = list(steps)
        self.bodies: list[dict] = []

    def __call__(self, body):
        self.bodies.append(copy.deepcopy(body))
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        return step(body) if callable(step) else step


def text(answer: str) -> dict:
    return {"content": [{"type": "text", "text": answer}]}


def use(name: str, args: dict, call_id: str = "t1") -> dict:
    return {"type": "tool_use", "id": call_id, "name": name, "input": args}


def calls(*blocks: dict) -> dict:
    return {"content": list(blocks)}


def strings_of(node):
    """요청 본문 안의 모든 글자(딕셔너리 키 포함)."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for k, v in node.items():
            yield from strings_of(k)
            yield from strings_of(v)
    elif isinstance(node, (list, tuple)):
        for v in node:
            yield from strings_of(v)


def all_text(bodies: list[dict]) -> str:
    return "\n".join(s for body in bodies for s in strings_of(body))


def leaks(bodies: list[dict], kinds=fx.KINDS, with_known_bugs=False) -> list[fx.Planted]:
    blob = all_text(bodies)
    return [
        p
        for p in fx.PLANTED
        if p.kind in kinds and (with_known_bugs or not p.bug) and fx.leaked(p, blob)
    ]


def assert_clean(bodies: list[dict], kinds=fx.KINDS) -> None:
    found = leaks(bodies, kinds)
    blob = all_text(bodies)
    hints = [
        (p.kind, p.value, blob[max(0, blob.find(p.key) - 25) : blob.find(p.key) + 30])
        for p in found
    ]
    assert not found, f"모델로 간 요청에 그대로 나간 값: {hints}"


def last_tool_results(body: dict) -> list[dict]:
    last = body["messages"][-1]
    return last["content"] if isinstance(last["content"], list) else []


@pytest.fixture
def world(client, monkeypatch):
    return fx.build_world(client, monkeypatch)


@pytest.fixture
def ask(world):
    """(질문, 모델, 옵션) -> AskResult. 에이전트를 부를 수 있게 user 를 넘기려면 with_user=True."""

    def run(question, model, *, history=None, with_user=False):
        with SessionLocal() as db:
            user = db.get(User, world.user_id) if with_user else None
            return rag_chat.ask(
                db, world.group_id, question, post=model, history=history, user=user
            )

    return run


# ---------- 데이터 세트 자체
def test_fixture_plants_every_kind_and_the_raw_search_would_leak():
    """전제 확인: 기록 안에 심은 값이 실제로 있고, 가리지 않은 도구 결과에는 그대로 들어 있다."""
    found = fx.planted_in_records()
    assert {p.kind for p in found} == set(fx.KINDS)
    assert len(fx.RECORDS) >= 20 and len(fx.MEMBERS) == 5


def test_raw_tool_result_contains_the_planted_values(client, world):
    with SessionLocal() as db:
        raw = json.dumps(
            tools.search_knowledge(db, world.group_id, "박지후 소아과 진료 보호자 연락처", top_k=5),
            ensure_ascii=False,
        )
    assert (
        "박지후" in raw and "5550" in raw
    )  # 가리지 않으면 샌다는 뜻이므로 아래 시험이 의미가 있다


# ---------- (a) 질문과 앞 대화
def test_a_question_and_history_names_and_phones_are_masked(ask):
    model = FakeModel(text("알겠어요"))
    history = [
        {"role": "user", "text": "하늘이 엄마 번호가 010 5550 0102 맞아?"},
        {
            "role": "assistant",
            "text": "이하늘님 연락처는 010-5550-0103 이고 박지후 담임 메일은 haneul.lee.fake@example.org 예요.",
        },
        {"role": "user", "text": "훈이 계좌는 110-555-012345 야"},
        {"role": "assistant", "text": "알겠어요 박지훈님."},
    ]
    ask("박지훈 휴대폰 010-5550-0101 하고 강바다 연락처 01055500104 알려줘", model, history=history)
    assert len(model.bodies) == 1
    assert_clean(model.bodies, ("name", "phone", "email", "account"))
    first = model.bodies[0]["messages"][0]["content"]
    assert PERSON.search(first) or "[PERSON" in all_text(model.bodies)


# ---------- (b) search_knowledge 결과
def test_b_search_result_with_names_and_addresses_is_masked(ask):
    model = FakeModel(
        calls(use("search_knowledge", {"query": "소아과 진료"})),
        lambda body: text("진료는 12,000원이었어요 [1]"),
    )
    ask("지후 소아과 진료비 알려줘", model)
    assert len(model.bodies) == 2
    (result,) = last_tool_results(model.bodies[1])
    assert result["type"] == "tool_result" and PERSON.search(
        result["content"]
    )  # 결과에 이름표가 실제로 있다
    assert_clean(model.bodies)


def test_b_search_over_every_kind_of_record_is_masked(ask):
    queries = [
        "임대차 계약서 임대료 계좌",
        "보험 증권 보험료",
        "학원 안내 수강료",
        "택배 도착",
        "관리비",
        "통신요금",
        "항공권",
        "카드 명세서",
    ]
    steps = [
        calls(use("search_knowledge", {"query": q, "top_k": 5}, f"t{i}"))
        for i, q in enumerate(queries[:3])
    ]
    model = FakeModel(*steps, text("찾았어요"))
    ask("정리해줘", model)
    assert_clean(model.bodies)


# ---------- (c) get_item / list_items
def test_c_get_item_and_list_items_are_masked(ask, world):
    def then_get_all(body):
        (result,) = last_tool_results(body)
        items = json.loads(result["content"])["items"]
        ids = [i["item_id"] for i in items]  # item_id 는 구조 값이라 그대로 와야 한다
        assert ids and all(len(i) > 8 for i in ids)
        return calls(*[use("get_item", {"item_id": i}, f"g{n}") for n, i in enumerate(ids[:8])])

    model = FakeModel(
        calls(use("list_items", {"limit": 30})), then_get_all, lambda b: text("확인했어요")
    )
    result = ask("올려 둔 기록 다 보여줘", model)
    assert result.answer == "확인했어요"
    assert len(model.bodies) == 3
    blob = all_text(model.bodies)
    assert PERSON.search(blob)
    assert_clean(model.bodies)


# ---------- (d) 이름표 인자는 서버가 되돌려 실행한다
def test_d_placeholder_args_are_restored_before_the_tool_runs(ask, monkeypatch):
    seen: list[dict] = []
    real = tools.search_knowledge

    def spy(db, group_id, query, **kw):
        seen.append({"query": query, **kw})
        return real(db, group_id, query, **kw)

    monkeypatch.setattr(tools, "search_knowledge", spy)

    def use_the_token(body):
        token = PERSON.search(body["messages"][0]["content"]).group(0)
        return calls(use("search_knowledge", {"query": f"{token} 영수증", "top_k": 3}))

    model = FakeModel(use_the_token, text("찾았어요"))
    ask("박지훈 영수증 찾아줘", model)
    assert seen and seen[0]["query"] == "박지훈 영수증" and seen[0]["top_k"] == 3
    assert "[PERSON" not in seen[0]["query"]
    assert_clean(model.bodies)


def test_d_unknown_placeholder_in_search_args_does_not_crash(ask, monkeypatch):
    seen = []
    real = tools.search_knowledge
    monkeypatch.setattr(
        tools,
        "search_knowledge",
        lambda db, g, **kw: seen.append(kw["query"]) or real(db, g, **kw),
    )
    model = FakeModel(
        calls(use("search_knowledge", {"query": "[PERSON_9] 영수증"})), text("못 찾았어요")
    )
    result = ask("영수증 찾아줘", model)
    assert result.answer and len(seen) == 1
    assert_clean(model.bodies)


# ---------- (e) 탭 에이전트 질문에 이름표가 남으면 거부
@pytest.fixture
def agent_spy(monkeypatch):
    spy = {"calls": []}

    def fake_call(db, group_id, user, name, args, post, audience="me"):
        spy["calls"].append((name, args))
        return {"answer": "처리했어요", "can_answer": True}, [], [], []

    monkeypatch.setattr(agents, "call", fake_call)
    return spy


def test_e_resolvable_placeholder_is_restored_for_the_agent(ask, agent_spy):
    def use_the_token(body):
        token = PERSON.search(body["messages"][0]["content"]).group(0)
        return calls(use("ask_billing", {"question": f"{token}이 이번 달 쓴 지출 알려줘"}))

    model = FakeModel(use_the_token, text("끝"))
    ask("박지훈 이번 달 지출", model, with_user=True)
    assert agent_spy["calls"] == [("ask_billing", {"question": "박지훈이 이번 달 쓴 지출 알려줘"})]
    assert_clean(model.bodies)


@pytest.mark.parametrize(
    "question",
    [
        "[PERSON_9]이 쓴 지출 알려줘",  # 되돌릴 수 없는 이름표
        "[PERSON_9]",
        "(연락처) 로 보낸 문자 정리해줘",  # 일반화 문구
        "(이메일) 로 온 영수증 정리해줘",
        "(주소) 근처 지출 알려줘",
    ],
)
@pytest.mark.parametrize("agent", ["ask_billing", "ask_care", "ask_family_chat", "ask_schedule"])
def test_e_unresolved_placeholder_rejects_the_agent_call(ask, agent_spy, agent, question):
    model = FakeModel(calls(use(agent, {"question": question})), text("다시 물어볼게요"))
    result = ask("질문", model, with_user=True)
    assert agent_spy["calls"] == []  # 에이전트는 불리지 않았다
    (tool_result,) = last_tool_results(model.bodies[1])
    assert tool_result["is_error"] is True
    assert result.answer == "다시 물어볼게요"


def test_e_phone_token_in_agent_question_is_rejected(ask, agent_spy):
    def use_the_phone_token(body):
        token = re.search(r"\[PHONE_\d+\]", body["messages"][0]["content"]).group(0)
        return calls(use("ask_family_chat", {"question": f"{token} 로 온 문자 알려줘"}))

    model = FakeModel(use_the_phone_token, text("전화번호는 알 수 없어요"))
    ask("010-5550-0101 로 온 문자 알려줘", model, with_user=True)
    assert agent_spy["calls"] == []
    assert_clean(model.bodies)


# ---------- (f) 직통 응답은 사용자가 보는 실제 글
def test_f_direct_reply_is_real_text_and_not_restored(ask, agent_spy, monkeypatch):
    real_text = "박지훈님이 10월에 쓴 돈은 48,200원이에요."

    def fake_call(db, group_id, user, name, args, post, audience="me"):
        return {"answer": real_text, "can_answer": True}, [], [], []

    monkeypatch.setattr(agents, "call", fake_call)
    model = FakeModel(calls(use("ask_billing", {"question": "이번 달 지출"})))
    result = ask("이번 달 지출 알려줘", model, with_user=True)
    assert result.answer == real_text  # 이름표가 아니라 실제 글
    assert len(model.bodies) == 1  # 메인 모델 호출 1번 절약(직통)


def test_f_direct_reply_text_never_goes_to_the_main_model(ask, monkeypatch):
    """직통이 아닌 경우(can_answer 가 false) 에이전트의 답은 모델로 가므로 가려져야 한다."""

    def fake_call(db, group_id, user, name, args, post, audience="me"):
        return {"answer": "박지훈 010-5550-0101 확인 불가", "can_answer": False}, [], [], []

    monkeypatch.setattr(agents, "call", fake_call)
    model = FakeModel(calls(use("ask_care", {"question": "돌봄"})), text("확인하지 못했어요"))
    result = ask("돌봄 알려줘", model, with_user=True)
    assert result.answer == "확인하지 못했어요"
    assert_clean(model.bodies)


# ---------- (g) 최종 답 복원, 출처 번호
def test_g_final_answer_is_restored_and_citation_numbers_survive(ask):
    def answer(body):
        blob = all_text([body])
        name = PERSON.search(blob).group(0)
        return text(f"{name}의 소아과 진료비는 12,000원이었어요 [1]. 연락처는 [PHONE_1] 이에요.")

    model = FakeModel(calls(use("search_knowledge", {"query": "소아과 진료비"})), answer)
    result = ask("박지후 소아과 진료비 알려줘", model)
    assert "[1]" in result.answer
    assert not re.search(r"\[(PERSON|PHONE|EMAIL|ADDRESS)_\d+\]", result.answer)
    assert result.sources and result.sources[0]["n"] == 1


def test_g_phone_and_email_in_the_answer_are_generalized(ask):
    def answer(body):
        blob = all_text([body])
        phone = re.search(r"\[PHONE_\d+\]", blob).group(0)
        email = re.search(r"\[EMAIL_\d+\]", blob).group(0)
        return text(f"전화는 {phone}, 메일은 {email} 예요.")

    model = FakeModel(answer)
    result = ask("박지훈 번호 010-5550-0101 메일 jihun.park.fake@example.com", model)
    assert "(연락처)" in result.answer and "(이메일)" in result.answer
    assert "5550" not in result.answer and "example.com" not in result.answer


def test_g_names_in_answer_come_back_with_the_right_person(ask):
    def answer(body):
        tokens = PERSON.findall(body["messages"][0]["content"])
        return text(f"{tokens[0]}와 {tokens[1]}는 다른 사람이에요.")

    result = ask("박지훈 그리고 박지후 구분해줘", FakeModel(answer))
    assert result.answer.startswith("박지훈") and "박지후" in result.answer


# ---------- (h) 출처 제목은 실제 값
def test_h_sources_carry_real_titles(ask):
    model = FakeModel(
        calls(use("search_knowledge", {"query": "소아과 진료"})),
        lambda body: text("진료비는 12,000원이에요 [1]"),
    )
    result = ask("소아과 진료비", model)
    titles = [s["title"] for s in result.sources]
    assert "박지후 소아과 진료" in titles
    assert all(
        not PERSON.search(s["title"]) and not PERSON.search(s["kind_label"]) for s in result.sources
    )
    assert_clean(model.bodies)


# ---------- (i) 개인정보 보호를 쓸 수 없으면 모델을 한 번도 부르지 않고 503
def _unavailable(monkeypatch):
    from app.shared.privacy import ner

    def boom():
        raise PrivacyUnavailable

    monkeypatch.setattr(ner, "ensure_ready", boom)


def test_i_privacy_unavailable_never_calls_the_model(ask, monkeypatch):
    _unavailable(monkeypatch)
    model = FakeModel(text("호출되면 안 돼요"))
    with pytest.raises(PrivacyUnavailable):
        ask("박지훈 영수증", model)
    assert model.bodies == []


def test_i_privacy_unavailable_is_503_over_http(client, world, monkeypatch):
    _unavailable(monkeypatch)
    model = FakeModel(text("호출되면 안 돼요"))
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key-not-real")
    monkeypatch.setattr(rag_chat, "_post", model)
    r = client.post(
        "/ai-assistant/knowledge/ask", json={"question": "박지훈 영수증"}, headers=world.owner
    )
    assert r.status_code == 503, r.text
    assert "privacy_unavailable" in r.text
    assert model.bodies == []


# ---------- (j) 같은 사람은 여러 표기로 나와도 같은 이름표
def test_j_same_person_gets_the_same_placeholder(ask):
    model = FakeModel(text("네"))
    ask("박지훈 하고 훈이 그리고 박지후 그리고 박지훈이 말했어", model)
    tokens = PERSON.findall(model.bodies[0]["messages"][0]["content"])
    assert len(tokens) == 4, model.bodies[0]["messages"][0]["content"]
    assert tokens[0] == tokens[1] == tokens[3] != tokens[2]  # 지훈=훈이, 지후는 다른 사람


def test_j_same_person_in_question_and_in_a_record_share_the_placeholder(ask):
    seen = {}

    def second(body):
        (result,) = last_tool_results(body)
        seen["result"] = result["content"]
        seen["q"] = body["messages"][0]["content"]
        return text("네")

    model = FakeModel(calls(use("search_knowledge", {"query": "소아과 진료"})), second)
    ask("박지후 진료 알려줘", model)
    token = PERSON.search(seen["q"]).group(0)
    assert token in seen["result"]  # 질문의 지후와 기록의 환자 지후가 같은 이름표


# ---------- (k) 두 요청의 이름표 대응표는 섞이지 않는다
def test_k_two_requests_do_not_share_placeholders(ask):
    def echo_first_person(body):
        return text(f"{PERSON.search(body['messages'][0]['content']).group(0)} 입니다")

    a = ask("박지훈 알려줘", FakeModel(echo_first_person))
    b = ask("이하늘 알려줘", FakeModel(echo_first_person))
    assert a.answer.startswith("박지훈") and b.answer.startswith("이하늘")


def test_k_nested_request_does_not_leak_into_the_outer_one(ask, world):
    inner = {}

    def outer_step(body):
        inner["result"] = ask(
            "이하늘 알려줘",
            FakeModel(
                lambda b: text(f"{PERSON.search(b['messages'][0]['content']).group(0)} 예요")
            ),
        )
        return text(f"{PERSON.search(body['messages'][0]['content']).group(0)} 입니다")

    outer = ask("박지훈 알려줘", FakeModel(outer_step))
    assert outer.answer.startswith("박지훈") and inner["result"].answer.startswith("이하늘")


# ---------- (l) 모델로 가는 요청 본문 구성은 그대로
def test_l_request_body_shape_is_unchanged(ask):
    model = FakeModel(calls(use("list_items", {})), text("끝"))
    ask("기록 보여줘", model)
    for body in model.bodies:
        assert set(body) == {"model", "max_tokens", "system", "tools", "messages"}
        assert body["model"] == settings.llm_model and body["max_tokens"] == 1024
        assert body["tools"] == tools.TOOL_SPECS
        assert body["system"].startswith(rag_chat.SYSTEM_PROMPT) and body["system"].endswith(
            PRIVACY_NOTE
        )
        assert body["messages"][0]["role"] == "user"
    second = model.bodies[1]["messages"]
    assert [m["role"] for m in second] == ["user", "assistant", "user"]
    assert set(second[2]["content"][0]) == {"type", "tool_use_id", "content", "is_error"}


def test_l_privacy_note_tells_the_model_not_to_explain_the_masking():
    # 모델이 "이름표로만 받을 수 있어서 확인할 수 없다"고 사용자에게 설명하던 문제(2026-11-03 폰 시험)
    assert "설명하거나 언급하지" in PRIVACY_NOTE
    assert "알 수 없다고 안내" not in PRIVACY_NOTE
    for must in ("[PERSON_1]", "글자 그대로 복사", "이름표를 그대로 넘기세요"):
        assert must in PRIVACY_NOTE  # 기존 지침(이름표 복사·에이전트에 그대로 넘김)은 그대로


def test_l_tools_include_agents_only_when_a_user_is_given(ask):
    plain, with_agents = FakeModel(text("a")), FakeModel(text("b"))
    ask("질문", plain)
    ask("질문", with_agents, with_user=True)
    assert plain.bodies[0]["tools"] == tools.TOOL_SPECS
    assert with_agents.bodies[0]["tools"] == tools.TOOL_SPECS + agents.tool_specs()


# ---------- 측정: 가짜 세트 전체를 한 번 돌려 종류별 노출 수를 센다
def test_measure_exposure_over_the_whole_fake_set(ask, world, capsys):
    ids = world.item_ids
    queries = [
        "영수증 합계",
        "병원 진료",
        "학교 가정통신문",
        "임대차 계약서",
        "보험 증권",
        "학원 안내",
        "택배",
        "일상 메모",
        "관리비",
        "전기요금",
        "통신요금",
        "항공권",
        "자동차 보험",
        "세금 환급",
        "도서관",
        "카드 명세서",
        "중고 거래",
    ]
    steps = [
        calls(
            *[
                use("search_knowledge", {"query": q, "top_k": 20}, f"s{n}")
                for n, q in enumerate(queries[:6])
            ]
        ),
        calls(
            *[
                use("search_knowledge", {"query": q, "top_k": 20}, f"s{n}")
                for n, q in enumerate(queries[6:12])
            ]
        ),
        calls(*[use("get_item", {"item_id": i}, f"g{n}") for n, i in enumerate(ids)]),
        text("정리했어요"),
    ]
    model = FakeModel(*steps)
    history = [
        {"role": "user", "text": "박지훈 010-5550-0101 하고 이하늘 02-5550-0107 번호 기억해"},
        {
            "role": "assistant",
            "text": "한가을, 강바다, 박지후 모두 기억할게요. jihun.park.fake@example.com",
        },
    ]
    ask("박지훈 가족 기록을 모두 정리해줘 (훈이 계좌 110-555-012345)", model, history=history)
    planted = fx.planted_in_records()
    blob = all_text(model.bodies)
    rows = []
    for kind in fx.KINDS:
        mine = [p for p in planted if p.kind == kind]
        exposed = [p for p in mine if fx.leaked(p, blob)]
        rows.append((kind, len(exposed), len(mine), [p.value for p in exposed]))
    with capsys.disabled():
        print("\n종류 | 노출 / 심은 수 | 샌 값")
        for kind, n_out, n_all, values in rows:
            print(f"{kind} | {n_out} / {n_all} | {values}")


# ---------- 도구 오류 글에도 실제 값이 섞이지 않는다
def test_tool_error_text_is_masked_too(ask):
    """모델이 이름표를 날짜 인자로 넘기면 서버가 되돌려 실행하다 오류가 나고, 그 오류 글(실제 값 포함 가능)도 가려서 돌려준다."""

    def bad_date(body):
        token = PERSON.search(body["messages"][0]["content"]).group(0)
        return calls(use("search_knowledge", {"query": "영수증", "date_from": token}))

    model = FakeModel(bad_date, text("날짜를 다시 알려 주세요"))
    ask("박지훈 영수증", model)
    (tool_result,) = last_tool_results(model.bodies[1])
    assert tool_result["is_error"] is True
    assert_clean(model.bodies)


# ---------- 실제 탭 에이전트까지 부르는 경로
@pytest.mark.xfail(
    strict=False,
    reason="[확인 필요/설계 경계] 메인이 이름표를 되돌려 탭 에이전트(billing 등)에 넘기면, 에이전트가 같은 post 로 부르는 모델 요청에 "
    "실제 이름(되돌린 질문, system_prompt(user.name))이 그대로 실린다. 탭 에이전트는 agent_guard.mask_text(이름 사전 없음)만 쓴다",
)
def test_real_tab_agent_requests_do_not_carry_family_names(ask):
    def use_the_token(body):
        token = PERSON.search(body["messages"][0]["content"]).group(0)
        return calls(use("ask_billing", {"question": f"{token}이 이번 달 쓴 지출 알려줘"}))

    model = FakeModel(use_the_token, text("확인하지 못했어요"))
    ask("박지훈 이번 달 지출", model, with_user=True)
    assert len(model.bodies) >= 2  # 두 번째 이후가 탭 에이전트의 모델 호출
    assert_clean(model.bodies[1:], ("name",))


# ---------- 재현: 실제 코드 문제
def test_page_label_heading_is_masked_in_search_results(world, ask):
    from app.features.ai_assistant.knowledge import service

    kind, title, body, day = fx.SLIDE_RECORD
    with SessionLocal() as db:
        service.ingest(
            db,
            world.group_id,
            world.user_id,
            kind_label=kind,
            title=title,
            body_md=body,
            occurred_on=day,
        )
    model = FakeModel(calls(use("search_knowledge", {"query": "제주 가족 여행 일정"})), text("끝"))
    ask("제주 여행 일정", model)
    blob = all_text(model.bodies)
    assert "박지훈 이하늘 제주 일정" not in blob and "55500101" not in re.sub(r"[\s\-.]", "", blob)


@pytest.mark.parametrize(
    "raw",
    ["서울 강남구 소나무로 152번길 9, 3층 301호", "마포구 다람쥐로 77 301호"],
)
def test_floor_or_unit_number_after_an_address_is_masked(ask, raw):
    model = FakeModel(text("네"))
    ask(f"우리 집은 {raw} 야", model)
    assert "301호" not in all_text(model.bodies)


# 질문의 이름 오타 안내(비슷한 가족 이름)가 모델로 갈 때도 실명이 이름표로 바뀐다
def test_member_typo_hint_names_are_masked_before_reaching_the_model(ask):
    model = FakeModel(
        calls(use("search_knowledge", {"query": "진료", "member": "박지혼"})), text("끝")
    )
    ask("지혼이 진료 언제였지", model)
    second = json.dumps(model.bodies[1], ensure_ascii=False)
    assert "비슷한 이름의 가족" in second  # 후보 안내는 모델에 간다
    assert "박지훈" not in second and "박지후" not in second  # 실명은 안 간다


# 2026-11 전화번호 변형 보강으로 해결된 것(옛 "알려진 한계")
@pytest.mark.parametrize(
    ("question", "needle"),
    [
        ("연락처가 5550-0111 이에요", "55500111"),
        ("전화는 공일공 오오오공 공일일이 입니다", "공일공오오오공공일일이"),
    ],
    ids=["phone_8digits_with_context", "phone_hangul_digits"],
)
def test_phone_variants_are_masked(ask, question, needle):
    model = FakeModel(text("네"))
    ask(question, model)
    assert needle not in re.sub(r"\s", "", all_text(model.bodies)).replace("-", "").replace(".", "")


# ---------- 알려진 한계 표(탐지기가 원래 놓치는 것). 통과(XPASS)하면 알림이 되도록 strict=False
def _limit(case_id, reason, question, needle):
    return pytest.param(
        question,
        needle,
        marks=pytest.mark.xfail(strict=False, reason=f"[한계] {reason}"),
        id=case_id,
    )


KNOWN_LIMITS = [
    _limit(
        "phone_spaced_digits",
        "숫자 중간 공백",
        "번호는 0 1 0 5 5 5 0 0 1 1 3 이에요",
        "01055500113",
    ),
    _limit(
        "name_unknown_without_honorific",
        "호칭 없는 낯선 이름(NER off)",
        "윤재석이 중고 책상을 팔았어",
        "윤재석",
    ),
    _limit("name_nickname", "별명(사전에 없음)", "꼬북이 데리러 가야 해", "꼬북이"),
    _limit("name_english", "영문 표기 이름", "항공권에 PARK JIHUN 으로 적혀 있어", "PARKJIHUN"),
    _limit(
        "address_building_name",
        "건물 이름·약식 주소",
        "만나는 곳은 강남역 3번 출구 앞 빌라",
        "강남역3번출구앞빌라",
    ),
    _limit("name_spaced_letters", "글자 사이 공백이 있는 이름", "박 지 훈 이 왔어", "박지훈"),
    _limit(
        "account_without_context_word",
        "'계좌' 같은 문맥 낱말이 없는 계좌번호",
        "메모: 110-555-012345 이거야",
        "110555012345",
    ),
    _limit(
        "email_spelled_out",
        "(at) 처럼 풀어 쓴 이메일",
        "메일은 jihun.park (at) example.com 으로",
        "jihunpark(at)examplecom",
    ),
    _limit("name_concatenated", "붙여 쓴 두 이름", "박지훈박지후 둘이 갔어", "박지훈박지후"),
]


@pytest.mark.parametrize("question,needle", KNOWN_LIMITS)
def test_known_limits_table(ask, question, needle):
    model = FakeModel(text("네"))
    ask(question, model)
    assert needle not in re.sub(r"\s", "", all_text(model.bodies)).replace("-", "").replace(".", "")
