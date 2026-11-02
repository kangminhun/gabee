"""메인 AI 채팅의 가명화 도우미(`knowledge/rag_privacy.py`): 도구 결과 가리기, 답 되돌리기, 도구 인자 되돌리기, 실패 경로.
이름·번호는 모두 가짜 값이다."""

import pytest
from sqlalchemy import select

from app.features.ai_assistant.knowledge import rag_chat, rag_privacy
from app.features.ai_assistant.knowledge.rag_privacy import (
    ChatPrivacy,
    UnresolvedPlaceholders,
)
from app.shared.ai_usage import AiUsageLog
from app.shared.config import settings
from app.shared.db import SessionLocal
from app.shared.privacy import ASSISTANT, PrivacyUnavailable, new_session
from tests.helpers import allow_ai

MEMBERS = [("지민",), ("수진", "수진이"), ("하나",)]  # 하나: 일반 낱말(하나은행)과 겹치는 이름


@pytest.fixture
def privacy():
    with ChatPrivacy(new_session(ASSISTANT, MEMBERS), MEMBERS) as p:
        yield p


# ---------- 모델로 가는 길
def test_to_model_keeps_structure_values_drops_paths_and_masks_text(privacy):
    data = {
        "results": [
            {
                "item_id": "ab12cd34",
                "ref": 1,
                "page": "p.2",
                "date": "2026-10-01",
                "score": 0.81,
                "sensitive": False,
                "title": "지민 병원 영수증",
                "text": "수진 방문, 문의 010-5550-0101",
                "source_path": "grp/ab/hash.jpg",
            }
        ],
        "note": "참고",
    }
    shown = privacy.to_model(data)
    row = shown["results"][0]
    assert (row["item_id"], row["ref"], row["date"], row["score"]) == (
        "ab12cd34",
        1,
        "2026-10-01",
        0.81,
    )
    assert row["page"] == "p.2"  # 쪽 번호는 가려도 그대로다
    assert "source_path" not in row
    for secret in ("지민", "수진", "010-5550-0101"):
        assert secret not in str(shown)
    assert "[PERSON_" in row["title"]
    assert data["results"][0]["title"] == "지민 병원 영수증"  # 원본은 건드리지 않는다


def test_page_label_headings_are_masked_because_they_are_free_text(privacy):
    """`## 제목` 구역 이름이 page 로 들어오므로 이름·전화가 있을 수 있다."""
    shown = privacy.to_model(
        {"results": [{"item_id": "x", "page": "지민 수진 일정 010-5550-0101"}]}
    )
    assert "지민" not in str(shown) and "010-5550-0101" not in str(shown)


def test_structure_keys_are_kept_only_when_the_value_is_a_scalar(privacy):
    shown = privacy.to_model({"date": {"사람": "지민"}, "item_id": "x1"})
    assert "지민" not in str(shown) and shown["item_id"] == "x1"


def test_to_model_masks_with_one_batch_call(privacy, monkeypatch):
    """결과 전체를 prepare_json 한 번에 넘겨 NER 이 값마다가 아니라 묶음으로 돈다."""
    from app.shared.privacy import freetext

    calls = []
    original = freetext.PrivacySession.prepare_json

    def spy(self, obj, **kwargs):
        calls.append(1)
        return original(self, obj, **kwargs)

    monkeypatch.setattr(freetext.PrivacySession, "prepare_json", spy)
    privacy.to_model({"results": [{"title": f"지민 {i}", "text": "수진"} for i in range(20)]})
    assert len(calls) == 1


def test_error_messages_are_masked_too(privacy):
    assert "지민" not in str(privacy.to_model({"error": "가족 구성원에 '지민' 이(가) 없어요"}))


def test_same_person_in_all_spellings_gets_the_same_token(privacy):
    a, b = privacy.mask_text("수진 왔어"), privacy.mask_text("수진이 갔어")
    token = a.split()[0]
    assert token.startswith("[PERSON_") and b.startswith(token)


# ---------- 답 되돌리기
def test_restore_answer_restores_names_and_fixes_particles_only_at_tokens(privacy):
    privacy.mask_text("지민 수진 하나")  # 세 이름이 [PERSON_1..3]
    out = privacy.restore_answer(
        "[PERSON_1]가 [PERSON_2]를 만났고, 하나은행 계좌는 [PERSON_3]는 몰라요"
    )
    assert "하나은행 계좌" in out  # 모델이 쓴 일반 글은 그대로(예전에는 '하나는행' 이 됐다)
    assert out.startswith("지민이 수진을 만났고")
    assert "하나는 몰라요" in out


def test_restore_answer_leaves_citations_and_markers_alone(privacy):
    privacy.mask_text("지민")
    text = "**지민 기록** [1] [불확실] (참고) 첫 번째 [PERSON_1]의 병원[2]"
    out = privacy.restore_answer(text)
    assert "[1]" in out and "[2]" in out and "[불확실]" in out and "(참고)" in out and "**" in out
    assert "지민의 병원" in out


def test_restore_answer_hides_leftover_token_shapes(privacy):
    privacy.mask_text("지민")
    out = privacy.restore_answer("(PERSON_1)와 PERSON_2 와 [PERSON_9] 와 [person_1]")
    assert "PERSON" not in out.upper()
    assert out.count(rag_privacy.UNKNOWN_ITEM) >= 3


def test_phone_and_email_stay_generalized_in_the_answer(privacy):
    masked = privacy.mask_text("연락처 010-5550-0101 메일 someone@example.com")
    out = privacy.restore_answer(masked)
    assert "010-5550-0101" not in out and "someone@example.com" not in out
    assert "(연락처)" in out and "(이메일)" in out


# ---------- 도구 인자 되돌리기
def test_restore_args_brings_back_real_names_for_lookups(privacy):
    privacy.mask_text("지민")
    assert privacy.restore_args({"query": "[PERSON_1] 병원", "top_k": 5}, strict=False) == {
        "query": "지민 병원",
        "top_k": 5,
    }


def test_restore_args_refuses_unresolvable_placeholders_for_tab_agents(privacy):
    masked = privacy.mask_text("지민 번호 010-5550-0101")
    assert "[PHONE_" in masked
    with pytest.raises(UnresolvedPlaceholders):
        privacy.restore_args({"question": "지민 번호 [PHONE_1] 저장"}, strict=True)
    with pytest.raises(UnresolvedPlaceholders):
        privacy.restore_args({"question": "[PERSON_9] 일정"}, strict=True)  # 지어낸 이름표
    # 되돌릴 수 있는 이름표만 있으면 통과한다
    assert privacy.restore_args({"question": "[PERSON_1] 일정"}, strict=True) == {
        "question": "지민 일정"
    }


def test_restore_args_fixes_particles_only_at_tokens(privacy):
    privacy.mask_text("지민 수진")
    assert privacy.restore_args(
        {"question": "[PERSON_2]을 [PERSON_1]가 만난 하나은행"}, strict=False
    ) == {"question": "수진을 지민이 만난 하나은행"}


# ---------- 실패 경로: 개인정보 보호를 쓸 수 없으면 외부 모델을 부르지 않고 503, 사용 기록은 닫는다
def _usage():
    with SessionLocal() as db:
        return list(db.scalars(select(AiUsageLog).where(AiUsageLog.feature == "assistant_chat")))


def _ready(client, family, monkeypatch):
    a, _, _ = family
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")
    allow_ai(client, a, monkeypatch)
    return a


def test_unavailable_privacy_stops_before_any_model_call(client, family, monkeypatch):
    a = _ready(client, family, monkeypatch)
    sent = []
    monkeypatch.setattr(rag_chat, "_post", lambda body: sent.append(body) or {"content": []})

    def refuse(cls, db, group_id):
        raise PrivacyUnavailable()

    monkeypatch.setattr(ChatPrivacy, "open", classmethod(refuse))
    r = client.post("/ai-assistant/chat", json={"message": "안녕"}, headers=a)
    assert r.status_code == 503 and r.json()["code"] == "privacy_unavailable"
    assert sent == []  # 외부 모델을 한 번도 부르지 않았다
    (row,) = _usage()
    assert (row.status, row.api_calls, row.error_code) == ("error", 0, "privacy_unavailable")


def test_unmaskable_tool_result_is_a_503_not_a_fallback_and_not_sent(client, family, monkeypatch):
    a = _ready(client, family, monkeypatch)
    bodies = []
    replies = [
        {"content": [{"type": "tool_use", "id": "t1", "name": "list_items", "input": {}}]},
        {"content": [{"type": "text", "text": "끝"}]},
    ]

    def post(body):
        bodies.append(body)
        return replies[len(bodies) - 1]

    monkeypatch.setattr(rag_chat, "_post", post)

    def broken(self, data):
        raise ValueError("JSON 이 너무 깊다")

    monkeypatch.setattr(ChatPrivacy, "to_model", broken)
    r = client.post("/ai-assistant/chat", json={"message": "기록 보여줘"}, headers=a)
    assert r.status_code == 503 and r.json()["code"] == "privacy_unavailable"
    assert len(bodies) == 1  # 가리지 못한 결과를 들고 두 번째 호출을 하지 않았다
    (row,) = _usage()
    assert (row.status, row.api_calls) == ("error", 1)  # 첫 호출은 이미 나갔으니 센다
