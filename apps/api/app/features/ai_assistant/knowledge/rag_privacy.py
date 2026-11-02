"""메인 AI 채팅의 개인정보 가명화(`shared/privacy` 게이트웨이 연결).

외부 모델로 나가는 글(질문·앞 대화·도구 결과)의 이름·전화·주소를 `[PERSON_1]` 같은 이름표로 바꾸고, 모델이 도구에 넘긴 인자와
최종 답은 같은 세션의 대응표로 되돌린다. 대응표는 요청 하나의 메모리에만 있고 요청이 끝나면 지운다(저장·로그·캐시 없음).

- 되돌리는 종류는 `ASSISTANT` 정책을 따른다: 이름·주소만 복원하고 전화·이메일은 "(연락처)"·"(이메일)" 로 가린 채 답한다.
- 도구 결과는 **모르는 글자 값은 모두 가린다**(새 필드가 생겨도 새지 않게). 구조 값(`KEEP_KEYS`)만 그대로 두고 저장 경로(`DROP_KEYS`)는 뺀다.
- 탭 에이전트(`ask_*`)에 넘기는 질문은 되돌린 뒤에도 이름표·일반화 문구가 남으면 그 호출을 거부한다
  (자리표시가 가계·일정·돌봄에 저장되는 것을 막는다).
- 가족 이름 사전은 가족 채팅 AI 와 같은 것(`family_chat.ai_repository.member_names`)을 쓴다.
- 이 방식은 종단간 암호화가 아니다. 서버는 원문을 읽고, 외부로 나가는 글자에서 개인정보를 줄일 뿐이다(docs/security/PRIVACY_PIPELINE_MODULE.md)."""

from typing import Any

from sqlalchemy.orm import Session

from app.features.family_chat.agent import fix_particles
from app.features.family_chat.ai_repository import member_names
from app.shared.privacy import ASSISTANT, PrivacySession, contains_placeholders, new_session

# 구조·식별 값이라 그대로 두는 키. item_id 는 기록을 다시 부를 때 쓰고(`get_item`), 가려 버리면 도구가 동작하지 않는다
KEEP_KEYS = frozenset(
    {"item_id", "ref", "page", "date", "score", "sensitive", "has_unread_parts", "can_answer"}
)
# 모델에 보여 줄 필요가 없는 값(서버 안의 원본 파일 위치)
DROP_KEYS = frozenset({"source_path"})

PRIVACY_NOTE = (
    " 개인정보 보호를 위해 이름·주소·전화번호·이메일은 [PERSON_1] 같은 이름표로 바뀌어 전달돼요. "
    "이름표는 글자 그대로 복사해서 쓰고 새 이름표를 만들거나 풀어 쓰지 마세요. 전화번호·이메일은 알 수 없다고 안내하세요. "
    "담당 에이전트에게 물을 때도 이름표를 그대로 넘기세요."
)


class UnresolvedPlaceholders(ValueError):
    """도구 인자에 되돌릴 수 없는 이름표가 남았다. 모델에게 오류로 돌려줘 사용자에게 다시 묻게 한다."""


class ChatPrivacy:
    """요청 하나의 가명화 상태. `with ChatPrivacy.open(...)` 로 쓰고 끝나면 대응표가 지워진다."""

    def __init__(self, session: PrivacySession, members: list[tuple[str, ...]]) -> None:
        self.session = session
        self._names = [name for group in members for name in group]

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
        """도구 결과를 모델에 줄 모양으로 바꾼다: 구조 값은 그대로, 저장 경로는 빼고, 그 밖의 글자 값은 모두 가명화한다."""
        if isinstance(data, dict):
            out: dict = {}
            for key, value in data.items():
                if key in DROP_KEYS:
                    continue
                out[key] = value if key in KEEP_KEYS else self.to_model(value)
            return out
        if isinstance(data, (list, tuple)):
            return [self.to_model(item) for item in data]
        return self.session.prepare_json(data)  # 글자 하나·숫자·불리언·None

    # ----- 모델에서 오는 길 -----
    def restore_args(self, args: dict, *, strict: bool) -> dict:
        """모델이 도구에 넘긴 인자의 이름표를 원래 값으로 되돌린다. strict 면 남은 이름표·일반화 문구가 있을 때 거부한다."""
        restored = self.session.restore_json(args, generalize_unknown=True).value
        if strict and contains_placeholders(restored):
            raise UnresolvedPlaceholders(
                "질문에 가려진 정보(이름표)가 남아 있어서 담당 에이전트에게 넘기지 않았어요. 사용자에게 다시 물어보세요"
            )
        return restored

    def restore_answer(self, text: str) -> str:
        """최종 답의 이름표를 되돌린다(이름·주소만 복원하고 전화·이메일은 일반화 문구로). 받침에 맞게 조사도 고친다."""
        restored = self.session.restore_text(text, generalize_unknown=True, scrub=True).value
        return fix_particles(restored, self._names)
