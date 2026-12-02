import re
from collections.abc import Callable

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool


class ApiError(Exception):
    """에러 응답은 항상 {"code": ..., "message": ...} 형식이다."""

    def __init__(
        self, status: int, code: str, message: str, headers: dict[str, str] | None = None
    ) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message
        self.headers = headers


def not_found(what: str = "대상") -> ApiError:
    return ApiError(404, "not_found", f"{what}을(를) 찾을 수 없어요")


def bad_request(code: str, message: str) -> ApiError:
    return ApiError(400, code, message)


# 오류 관찰자: (요청, 상태코드, 오류 code, 메시지, 처리되지 않은 예외 또는 None). 기능 코드를 import 하지 않으려고
# shared 는 함수 자리만 두고 main.py 가 운영 관리자 기록 함수를 연결한다. 관찰자는 응답을 보내기 전에 요청 처리 안에서 불린다
# (Cloud Run 요청 기반 CPU 에서는 응답 뒤 작업이 멈추거나 유실될 수 있다). 어떤 예외가 나도 응답에는 영향이 없다.
ErrorObserver = Callable[[Request, int, str, str, BaseException | None], None]
_observer: ErrorObserver | None = None
OBSERVED_STATUSES = frozenset({401, 403})  # 5xx 에 더해 관찰자에게 알리는 상태코드


def set_error_observer(observer: ErrorObserver | None) -> None:
    global _observer
    _observer = observer


async def _observe(
    request: Request, status: int, code: str, message: str, exc: BaseException | None
) -> None:
    if _observer is None or not (status >= 500 or status in OBSERVED_STATUSES):
        return
    await run_in_threadpool(_notify, _observer, request, status, code, message, exc)


def _notify(
    observer: ErrorObserver,
    request: Request,
    status: int,
    code: str,
    message: str,
    exc: BaseException | None,
) -> None:
    try:
        observer(request, status, code, message, exc)
    except Exception:  # 관찰 실패가 응답이나 서버에 영향을 주면 안 된다
        pass


_FIELD_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{0,59}")


def _validation_message(e: RequestValidationError) -> str:
    """어느 항목이 틀렸는지만 알려 준다(항목 이름은 API 명세에 공개된 값이다). 보낸 값은 담지 않는다."""
    fields: list[str] = []
    for err in e.errors():
        loc = [str(p) for p in err.get("loc", ()) if p not in ("body", "query", "path", "header")]
        name = ".".join(loc)
        if _FIELD_NAME.fullmatch(name) and name not in fields:
            fields.append(name)
    if not fields:
        return "입력값을 확인해 주세요"
    return "입력값을 확인해 주세요: " + ", ".join(fields[:5])


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(request: Request, e: ApiError) -> JSONResponse:
        await _observe(request, e.status, e.code, e.message, None)
        return JSONResponse(
            {"code": e.code, "message": e.message},
            status_code=e.status,
            headers=e.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, e: RequestValidationError) -> JSONResponse:
        # 검증 오류도 공통 형식으로. 보낸 값(input)은 되돌려 주지 않는다 — 개인정보·큰 본문이 응답으로 새지 않게,
        # 그리고 NaN 같은 값이 응답 직렬화에서 500 이 되지 않게
        return JSONResponse(
            {"code": "validation_error", "message": _validation_message(e)}, status_code=422
        )

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, e: Exception) -> JSONResponse:
        # 처리되지 않은 예외도 앱 공통 형식으로 돌려준다. 예외 내용은 응답에 담지 않는다.
        # 이 응답은 계측 미들웨어 바깥에서 만들어져 X-Trace-Id 가 자동으로 붙지 않으므로 여기서 붙인다(계측이 켜졌을 때만 있다)
        await _observe(request, 500, "internal_error", str(e), e)
        state = request.scope.get("state")
        trace_id = state.get("trace_id") if isinstance(state, dict) else None
        return JSONResponse(
            {"code": "internal_error", "message": "서버에 문제가 생겼어요"},
            status_code=500,
            headers={"X-Trace-Id": trace_id} if trace_id else None,
        )
