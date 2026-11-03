"""메인 AI 채팅의 개인정보 가명화(`shared/privacy` 게이트웨이 연결).

외부 모델로 나가는 글(질문·앞 대화·도구 결과)의 이름·전화·주소를 `[PERSON_1]` 같은 이름표로 바꾸고, 모델이 도구에 넘긴 인자와
최종 답은 같은 세션의 대응표로 되돌린다. 대응표는 요청 하나의 메모리에만 있고 요청이 끝나면 지운다(저장·로그·캐시 없음).

- 되돌리는 종류는 `ASSISTANT` 정책을 따른다: 이름·주소만 복원하고 전화·이메일은 "(연락처)"·"(이메일)" 로 가린 채 답한다.
- 도구 결과는 **모르는 글자 값은 모두 가린다**(새 필드가 생겨도 새지 않게). 구조 값(`KEEP_KEYS`, 글자·숫자 하나일 때만)은 그대로 두고
  저장 경로(`DROP_KEYS`)는 뺀다. 가명화는 결과 전체를 한 번에 해서 NER 이 묶음으로 돈다.
- 탭 에이전트(`ask_*`)에 넘기는 질문은 되돌린 뒤에도 이름표·일반화 문구가 남으면 그 호출을 거부한다
  (자리표시가 가계·일정·돌봄에 저장되는 것을 막는다).
- 조사 보정(`수진가` → `수진이`)은 **이름표 바로 뒤에서만** 한다(모델이 쓴 `하나은행` 같은 일반 글은 건드리지 않는다).
- 가족 이름 사전은 가족 채팅 AI 와 같은 것(`family_chat.ai_repository.member_names`)을 쓴다.
- 이 방식은 종단간 암호화가 아니다. 서버는 원문을 읽고, 외부로 나가는 글자에서 개인정보를 줄일 뿐이다(docs/security/PRIVACY_PIPELINE_MODULE.md).
- 한계: 탭 에이전트(가계·돌봄·가족채팅)는 자기 모델을 따로 부르고 이 세션을 거치지 않는다. 메인이 그쪽에 넘기는 질문은 되돌린
  실제 글이라, 그 에이전트들의 가리기(규칙 위주)가 막지 못하는 이름은 나간다(탭 에이전트 통합 단계에서 다룬다)."""

import re
from typing import Any

from sqlalchemy.orm import Session

from app.features.family_chat.agent import fix_particles
from app.features.family_chat.ai_repository import member_names
from app.shared.privacy import ASSISTANT, PrivacySession, contains_placeholders, new_session

# 구조·식별 값이라 그대로 두는 키(값이 글자·숫자 하나일 때만). item_id 는 기록을 다시 부를 때 쓰고(`get_item`), 가려 버리면 도구가 동작하지 않는다
# `page` 는 뺀다: 쪽 번호(p.2)뿐 아니라 본문의 `## 제목` 글이 그대로 들어가므로 일반 글처럼 가린다(가려도 p.2 는 그대로 남는다)
KEEP_KEYS = frozenset(
    {"item_id", "ref", "date", "score", "sensitive", "has_unread_parts", "can_answer"}
)
# 모델에 보여 줄 필요가 없는 값(서버 안의 원본 파일 위치)
DROP_KEYS = frozenset({"source_path"})

PRIVACY_NOTE = (
    " 개인정보 보호를 위해 이름·주소·전화번호·이메일은 [PERSON_1] 같은 이름표로 바뀌어 전달돼요. "
    "이름표는 글자 그대로 복사해서 쓰고 새 이름표를 만들거나 풀어 쓰지 마세요. "
    "이 처리 방식(이름표, 가려짐, 개인정보 보호 처리)은 사용자에게 설명하거나 언급하지 마세요. "
    "사용자는 이름표를 볼 수 없으니 평소처럼 자연스럽게 대답하고, 전화번호·이메일 이름표는 답에 쓰지 말고 "
    "'연락처'·'메일'처럼 돌려 말하세요. 번호나 메일 값 자체는 모르니 추측하거나 모른다고 해명하지 마세요. "
    "담당 에이전트에게 물을 때도 이름표를 그대로 넘기세요."
)

# 이름표 바로 뒤의 조사(받침에 맞게 고칠 수 있는 것)
_TOKEN_PARTICLE = re.compile(r"(\[[A-Z]+_\d+\])(이랑|가|는|를|와|랑|은|을|과)")
# 복원하지 못하고 남은 이름표 모양(괄호 변형·괄호 없는 `PERSON_1` 등). 사용자에게 그대로 보이지 않게 한다
_LEFTOVER = re.compile(
    r"[\[(<‹]?\b(?:PERSON|ADDRESS|PHONE|EMAIL|ACCOUNT|CARD|RRN|SECRET|NAME)_\d+\b[\])>›]?",
    re.IGNORECASE,
)
UNKNOWN_ITEM = "(알 수 없는 항목)"


class UnresolvedPlaceholders(ValueError):
    """도구 인자에 되돌릴 수 없는 이름표가 남았다. 모델에게 오류로 돌려줘 사용자에게 다시 묻게 한다."""


def _is_scalar(value: Any) -> bool:
    return not isinstance(value, (dict, list, tuple, set, frozenset))


def _strip(data: Any) -> Any:
    """가명화에 넘길 모양: 그대로 둘 구조 값은 None 으로 비우고 저장 경로는 뺀다(나머지 구조는 같다)."""
    if isinstance(data, dict):
        return {
            key: None if key in KEEP_KEYS and _is_scalar(value) else _strip(value)
            for key, value in data.items()
            if key not in DROP_KEYS
        }
    if isinstance(data, (list, tuple)):
        return [_strip(item) for item in data]
    return data


def _merge(original: Any, prepared: Any) -> Any:
    """가명화한 결과에 그대로 둘 구조 값을 원래 값으로 되돌려 넣는다(`_strip` 과 같은 구조를 따라간다)."""
    if isinstance(prepared, dict):
        return {
            key: original[key]
            if key in KEEP_KEYS and _is_scalar(original[key])
            else _merge(original[key], value)
            for key, value in prepared.items()
        }
    if isinstance(prepared, list):
        return [_merge(o, p) for o, p in zip(original, prepared, strict=True)]
    return prepared


def _map_strings(node: Any, fn) -> Any:
    if isinstance(node, str):
        return fn(node)
    if isinstance(node, dict):
        return {key: _map_strings(value, fn) for key, value in node.items()}
    if isinstance(node, (list, tuple)):
        return [_map_strings(item, fn) for item in node]
    return node


class ChatPrivacy:
    """요청 하나의 가명화 상태. `with ChatPrivacy.open(...)` 로 쓰고 끝나면 대응표가 지워진다."""

    def __init__(self, session: PrivacySession, members: list[tuple[str, ...]]) -> None:
        self.session = session
        self._members = members

    @classmethod
    def open(cls, db: Session, group_id: str) -> "ChatPrivacy":
        members = member_names(db, group_id)
        return cls(new_session(ASSISTANT, members), members)

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> "ChatPrivacy":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.close()
        return False

    # ----- 모델로 가는 길 -----
    def mask_text(self, text: str) -> str:
        return self.session.prepare_text(text)

    def to_model(self, data: Any) -> Any:
        """도구 결과를 모델에 줄 모양으로 바꾼다: 구조 값은 그대로, 저장 경로는 빼고, 그 밖의 글자 값은 모두 가명화한다.
        결과 전체를 `prepare_json` 한 번에 넘겨 NER 이 값마다가 아니라 묶음으로 돈다."""
        return _merge(data, self.session.prepare_json(_strip(data)))

    # ----- 모델에서 오는 길 -----
    def _fix_particles_at_tokens(self, text: str) -> str:
        """`[PERSON_1]가` 처럼 이름표 바로 뒤에 붙은 조사를, 복원될 이름의 받침에 맞게 고쳐 둔다(이름표 자리만, 다른 글은 그대로)."""

        def fix(match: re.Match) -> str:
            name = self.session.restore_text(
                match.group(1), generalize_unknown=True, scrub=True
            ).value
            return fix_particles(name + match.group(2), [name])

        return _TOKEN_PARTICLE.sub(fix, text)

    def restore_args(self, args: dict, *, strict: bool) -> dict:
        """모델이 도구에 넘긴 인자의 이름표를 원래 값으로 되돌린다. strict 면 남은 이름표·일반화 문구가 있을 때 거부한다."""
        fixed = _map_strings(args, self._fix_particles_at_tokens)
        restored = self.session.restore_json(fixed, generalize_unknown=True).value
        if strict and contains_placeholders(restored):
            raise UnresolvedPlaceholders(
                "질문에 가려진 정보(이름표)가 남아 있어서 담당 에이전트에게 넘기지 않았어요. 사용자에게 다시 물어보세요"
            )
        return restored

    def restore_answer(self, text: str) -> str:
        """최종 답의 이름표를 되돌린다(이름·주소만 복원하고 전화·이메일은 일반화 문구로). 이름표 뒤 조사는 받침에 맞게 고치고,
        복원하지 못한 이름표 변형은 사용자에게 그대로 보이지 않게 일반 문구로 바꾼다."""
        restored = self.session.restore_text(
            self._fix_particles_at_tokens(text), generalize_unknown=True, scrub=True
        ).value
        return _LEFTOVER.sub(UNKNOWN_ITEM, restored)
