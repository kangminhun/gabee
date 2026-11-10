"""일정 Agent 응답으로 등록·부탁 요청의 결과를 가려 관찰 기록에 반영한다. 평가 쪽 판정이고 운영 코드는 바꾸지 않는다.

E3 훅은 구조화 출력의 의도(`schedule.register` 등)를 호출로 기록하지만, 그 뒤 코드가 실제로 무엇을 했는지(등록했는가, 되물었는가)는
응답에만 있다. 정상적인 되묻기(모호한 요청에 필요한 정보를 묻는 것)는 실패가 아니므로 오류 표시를 하지 않고, 실제 실행 오류와
따로 다룬다. 채점기는 `is_error` 호출을 "아무것도 하지 못한 호출"로 보고 기대 호출에 대응시키지 않으며 금지 도구·필수 도구 검사는 원본
호출 목록을 보기 때문에, 되묻기에 오류 표시를 달면 `tools.forbidden` 에 쓴 `schedule.register` 가 정상 되묻기에도 걸린다.

결과 상태와 관찰 기록에 반영하는 방식
- `done`: 등록 완료·확인 카드가 생겼다(또는 등록·부탁이 아닌 의도). 호출을 그대로 둔다.
- `clarified`: 제목·날짜 같은 필수 정보를 되물었다(응답에 `draft` 만 있다). 한 일이 없으므로 호출을 기록에서 뺀다. 질문은 답(`answer`)에
  남는다. 그래서 되물어야 하는 사례는 `schedule.register` 를 금지하고 답을 확인하면 통과하고, 정보가 다 있는데 되물은 잘못된 되묻기는 기대한
  호출이 없어 `missing_tool` 로 실패한다.
- `gave_up`: 되묻는 횟수 한도를 넘겨 포기했다(`draft`·카드 모두 없다). 사용자 요청을 풀지 못한 것이라 호출을 `is_error` 로 표시한다.
- `error`: 실행 중 예외(모델 호출 실패 등). 호출을 `is_error` 로 표시한다.
"""

from collections.abc import Sequence
from typing import Any, Literal

Outcome = Literal["done", "clarified", "gave_up", "error"]
ASKING_INTENTS = (
    "register",
    "request",
)  # 필수 정보가 빠지면 되묻는 의도(둘 다 응답의 draft 에 초안을 싣는다)


def outcome_of(response: Any | None, error: BaseException | None = None) -> Outcome:
    """일정 Agent 응답(`AgentResponse`)과 실행 중 예외로 결과 상태를 가린다."""
    if error is not None:
        return "error"
    if response is None:
        raise ValueError("응답도 예외도 없다")
    if response.intent not in ASKING_INTENTS:
        return "done"
    if response.cards or response.pending_action is not None:
        return "done"
    return "clarified" if response.draft is not None else "gave_up"


def apply_outcome(calls: Sequence[dict], outcome: Outcome, intent: str) -> list[dict]:
    """`schedule.<intent>` 의 마지막 유효 호출에 결과를 반영한 새 목록을 돌려준다(입력은 바꾸지 않는다).

    기록에 그 호출이 없으면 훅이 꺼졌거나 단계가 빠진 것이라 `ValueError` 로 알린다(조용히 넘어가지 않는다).
    """
    name = f"schedule.{intent}"
    index = next(
        (
            i
            for i in range(len(calls) - 1, -1, -1)
            if calls[i].get("stage") == "schedule"
            and calls[i].get("name") == name
            and not calls[i].get("superseded")
        ),
        None,
    )
    if index is None:
        raise ValueError(f"{name} 호출이 기록에 없다(훅이 꺼졌거나 단계가 비었다)")
    out = [dict(c) for c in calls]
    if outcome == "clarified":
        del out[index]
    elif outcome in ("gave_up", "error"):
        out[index]["is_error"] = True
    return out
