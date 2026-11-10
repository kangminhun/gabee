"""평가 중 모든 모델 호출의 횟수·토큰을 센다. 운영 코드는 바꾸지 않는다.

앱의 모든 모델 호출(도구 루프의 탭 Agent·메인, 일정 분류 같은 구조화 출력 `client.complete_json`)은 마지막에 `transport.post_messages` 를
지난다. 평가가 켜 둔 동안 그 함수를 감싸서 호출마다 (모델, 입력·출력 토큰)을 기록한다. E3 훅의 `llm_calls`·토큰은 도구 루프만 세므로, 비용
기록(`cost.Ledger`)과 관찰 결과의 호출 수·토큰은 이 측정기를 기준으로 삼는다.

- `before` 를 주면 호출 직전에 부른다. 예외를 내면 실제 호출은 일어나지 않는다(예산 상한 확인에 쓴다: `ledger_guard`).
- 모델 응답을 주입하는 시험은 `post=` 로 이 함수를 건너뛰는 자리를 쓰면 센 값이 없다. 가짜 모델은 `transport.post_messages` 자리에 끼운다.
- 한 번의 `post_messages`(재시도 켜짐)는 한 호출로 센다. 429·5xx 로 실패한 시도는 사용량 정보가 없고 과금되지 않는다.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from app.shared.llm import transport

from .cost import Ledger


@dataclass(frozen=True)
class CallRecord:
    model: str
    tokens_in: int
    tokens_out: int
    ok: bool  # 응답을 받았는가(실패한 호출은 토큰 0)


@dataclass
class UsageMeter:
    calls: list[CallRecord] = field(default_factory=list)

    @property
    def tokens_in(self) -> int:
        return sum(c.tokens_in for c in self.calls)

    @property
    def tokens_out(self) -> int:
        return sum(c.tokens_out for c in self.calls)

    def record_into(self, ledger: Ledger, case_id: str, repeat: int) -> None:
        """센 호출을 순서대로 비용 기록장에 넣는다(단가를 모르는 모델이면 `ValueError`, 상한을 넘으면 `BudgetExceeded`)."""
        for c in self.calls:
            ledger.record(case_id, repeat, c.model, c.tokens_in, c.tokens_out)


def ledger_guard(ledger: Ledger, chars_per_token: int = 2) -> Callable[[dict], None]:
    """호출 직전 검사: 입력 토큰은 요청 글자 수로 보수적으로 추정하고 출력은 `max_tokens` 까지로 보아 상한을 확인한다."""

    def check(body: dict) -> None:
        text = (
            repr(body.get("messages", ""))
            + repr(body.get("system", ""))
            + repr(body.get("tools", ""))
        )
        ledger.check_call(
            str(body["model"]), len(text) // chars_per_token + 1, int(body["max_tokens"])
        )

    return check


@contextmanager
def meter_llm_calls(before: Callable[[dict], None] | None = None) -> Iterator[UsageMeter]:
    meter = UsageMeter()
    real = transport.post_messages

    def counted(body: dict, **kwargs) -> dict:
        if before is not None:
            before(body)  # 예외를 내면 실제 호출은 일어나지 않는다
        model = str(body.get("model", ""))
        try:
            payload = real(body, **kwargs)
        except BaseException:
            meter.calls.append(CallRecord(model, 0, 0, False))
            raise
        tokens_in, tokens_out = transport.usage_of(payload)
        meter.calls.append(
            CallRecord(str(payload.get("model") or model), tokens_in, tokens_out, True)
        )
        return payload

    transport.post_messages = counted
    try:
        yield meter
    finally:
        transport.post_messages = real
