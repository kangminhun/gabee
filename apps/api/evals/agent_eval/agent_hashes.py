"""하위 Agent 까지 포함한 통합 프롬프트 해시(val 실모델 실행 전에 고정하는 값).

실행기가 manifest 에 적는 프롬프트 해시(`cli._prompt_hash`)는 메인 어시스턴트(`ai_assistant.agents`)의 `PROMPT_NOTE` 와 도구 명세만 해시한다.
메인이 부르는 하위 Agent(가족 대화·정산·일정)의 시스템 프롬프트와 도구 명세는 그 값에 들어 있지 않아, 하위 Agent 프롬프트가 바뀌어도 manifest 해시는 그대로였다
(예: isolation-02·inject-03 수정은 가족 대화 Agent 프롬프트만 바꾼다). 이 모듈은 하위 Agent 까지 합친 해시를 따로 만든다.
기존 manifest 해시(`main`)의 계산은 바꾸지 않는다: dev 108 결과가 묶인 값이다.

계산은 DB 없이 한다(도구 명세만 만들고 실행하지 않는다). 날짜·사용자 이름처럼 호출마다 바뀌는 값은 해시에 들어가지 않는다.
"""

import hashlib
import json
from typing import Any

AGENTS = ("main", "family_chat", "billing", "schedule")


def _sha(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, default=repr)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _specs(tools) -> list[dict]:
    return [tool.spec() for tool in tools]


def agent_hashes() -> dict[str, str]:
    """에이전트별 해시. `main` 은 `cli._prompt_hash`(manifest 의 값)와 같다. 앱을 불러오므로 환경 준비 뒤에만 부른다."""
    from app.features.billing import agent as billing
    from app.features.family_chat import agent as family_chat
    from app.features.schedule.agent import prompts as schedule

    from . import cli

    # 쓰기 제안 도구까지 포함해(proposed=[]) 모든 도구의 명세를 본다. 도구 본체(run)는 만들기만 하고 부르지 않는다.
    out = {
        "main": cli._prompt_hash(),
        "family_chat": _sha(
            {
                "system": family_chat.system_prompt(),
                "tools": _specs(family_chat.build_tools(None, "g", None, None)),
            }
        ),
        "billing": _sha(
            {
                "system": billing.system_prompt(""),
                "tools": _specs(billing.build_tools(None, "g", None, [])),
            }
        ),
        # 일정 에이전트는 도구 호출이 아니라 구조화 출력이라, 프롬프트 모듈의 문자열·스키마 상수 전체(대문자 이름)가 곧 프롬프트다
        "schedule": _sha(
            {
                k: v
                for k, v in vars(schedule).items()
                if k.isupper() and isinstance(v, (str, dict, list, tuple))
            }
        ),
    }
    assert tuple(out) == AGENTS
    return out


def integrated_hash(hashes: dict[str, str] | None = None) -> str:
    """에이전트별 해시를 합친 통합 해시. 어느 한 Agent 의 프롬프트·도구 명세가 바뀌어도 값이 바뀐다."""
    return _sha(hashes if hashes is not None else agent_hashes())
