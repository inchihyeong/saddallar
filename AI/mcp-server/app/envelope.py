"""공통 응답 봉투와 에러 코드.

**tool은 예외를 던지지 않는다.** 항상 아래 둘 중 하나를 반환한다.

    {"ok": True,  "data": {...}}
    {"ok": False, "error": {"code": ..., "message": ..., "retryable": ...}}

LLM이 에러를 읽고 사용자에게 설명해야 하므로, 실패도 tool의 정상 반환값으로
내려보낸다. MCP 프로토콜의 isError 플래그는 쓰지 않는다 — 그건 "tool 실행이
깨졌다"는 신호라 클라이언트가 예외로 처리할 수 있다.

검증 코드는 `ToolError` 를 던지고, `@tool_envelope` 가 경계에서 봉투로 바꾼다.
"""

from __future__ import annotations

import functools
import logging
import time
from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import Any

logger = logging.getLogger(__name__)


class ErrorCode(StrEnum):
    # 인증·컨텍스트
    MISSING_CONTEXT = "MISSING_CONTEXT"
    AUTH_EXPIRED = "AUTH_EXPIRED"
    AUTH_FAILED = "AUTH_FAILED"
    # 종목 상태
    INVALID_SYMBOL = "INVALID_SYMBOL"
    TRADING_HALTED = "TRADING_HALTED"
    MARKET_CLOSED = "MARKET_CLOSED"
    # 주문 검증
    ORDER_TYPE_NOT_ALLOWED = "ORDER_TYPE_NOT_ALLOWED"
    INVALID_PRICE = "INVALID_PRICE"
    INVALID_QTY = "INVALID_QTY"
    INVALID_HOLDING = "INVALID_HOLDING"
    INSUFFICIENT_QTY = "INSUFFICIENT_QTY"
    INSUFFICIENT_FUNDS = "INSUFFICIENT_FUNDS"
    # 개발 가드
    SYMBOL_NOT_ALLOWED = "SYMBOL_NOT_ALLOWED"
    LIMIT_EXCEEDED = "LIMIT_EXCEEDED"
    TRADING_DISABLED = "TRADING_DISABLED"
    # 업스트림
    RATE_LIMITED = "RATE_LIMITED"
    UPSTREAM_TIMEOUT = "UPSTREAM_TIMEOUT"
    UPSTREAM_ERROR = "UPSTREAM_ERROR"
    INTERNAL = "INTERNAL"


# Java가 자동 재시도하는 코드. AUTH_EXPIRED 하나가 핵심이다 —
# MCP는 토큰을 갱신할 수 없으므로 Java가 갱신 후 1회 재시도한다.
# UPSTREAM_TIMEOUT 은 조회는 재시도해도 되지만 주문 경로는 금지라 여기 넣지 않는다.
RETRYABLE: frozenset[ErrorCode] = frozenset({ErrorCode.AUTH_EXPIRED, ErrorCode.RATE_LIMITED})

# 사용자에게 그대로 보여도 되는 한국어. LLM이 이 문장을 읽고 설명한다.
DEFAULT_MESSAGES: dict[ErrorCode, str] = {
    ErrorCode.MISSING_CONTEXT: "요청에 사용자 정보가 없습니다.",
    ErrorCode.AUTH_EXPIRED: "인증이 만료되었습니다. 잠시 후 다시 시도해 주세요.",
    ErrorCode.AUTH_FAILED: "증권사 계정 인증에 실패했습니다. 앱키 등록을 확인해 주세요.",
    ErrorCode.INVALID_SYMBOL: "존재하지 않는 종목입니다.",
    ErrorCode.TRADING_HALTED: "거래가 정지된 종목입니다.",
    ErrorCode.MARKET_CLOSED: "장 운영 시간이 아닙니다.",
    ErrorCode.ORDER_TYPE_NOT_ALLOWED: "허용되지 않은 주문 유형입니다.",
    ErrorCode.INVALID_PRICE: "주문 가격이 올바르지 않습니다.",
    ErrorCode.INVALID_QTY: "주문 수량이 올바르지 않습니다.",
    ErrorCode.INVALID_HOLDING: "보유하지 않은 종목입니다.",
    ErrorCode.INSUFFICIENT_QTY: "매도 가능 수량을 초과했습니다.",
    ErrorCode.INSUFFICIENT_FUNDS: "주문 가능 금액이 부족합니다.",
    ErrorCode.SYMBOL_NOT_ALLOWED: "현재 거래할 수 없는 종목입니다.",
    ErrorCode.LIMIT_EXCEEDED: "주문 한도를 초과했습니다.",
    ErrorCode.TRADING_DISABLED: "현재 주문 기능이 중지되어 있습니다.",
    ErrorCode.RATE_LIMITED: "요청이 많아 잠시 지연되고 있습니다. 다시 시도해 주세요.",
    ErrorCode.UPSTREAM_TIMEOUT: "증권사 응답이 지연되고 있습니다.",
    ErrorCode.UPSTREAM_ERROR: "증권사 시스템에 일시적인 문제가 있습니다.",
    ErrorCode.INTERNAL: "처리 중 오류가 발생했습니다.",
}


class ToolError(Exception):
    """tool 내부에서 던지고 `@tool_envelope` 가 봉투로 바꾼다.

    이 예외는 tool 경계 밖으로 나가지 않는다.
    """

    def __init__(
        self,
        code: ErrorCode,
        message: str | None = None,
        **extra: Any,
    ) -> None:
        self.code = code
        self.message = message or DEFAULT_MESSAGES[code]
        self.extra = extra
        super().__init__(f"{code}: {self.message}")


def ok(data: Any = None) -> dict[str, Any]:
    return {"ok": True, "data": data if data is not None else {}}


def err(
    code: ErrorCode,
    message: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    error: dict[str, Any] = {
        "code": str(code),
        "message": message or DEFAULT_MESSAGES[code],
        "retryable": code in RETRYABLE,
    }
    error.update(extra)
    return {"ok": False, "error": error}


def tool_envelope[**P](
    fn: Callable[P, Awaitable[Any]],
) -> Callable[P, Awaitable[dict[str, Any]]]:
    """tool 함수를 감싸 항상 봉투를 반환하게 만든다.

    예외가 tool 밖으로 새는 경로를 구조적으로 막는다. 호출 기록도 여기서
    남긴다 — 성공이든 실패든 **모든 tool 이 이 데코레이터를 지나간다.**
    """

    @functools.wraps(fn)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            result = ok(await fn(*args, **kwargs))
        except ToolError as e:
            result = err(e.code, e.message, **e.extra)
        except Exception:
            # 예외 원문을 사용자 메시지에 넣지 않는다. httpx 예외에는 요청 헤더가
            # 딸려 나오는 경로가 있어 앱키·토큰이 샐 수 있다.
            logger.exception("tool 처리 중 예외", extra={"tool": fn.__name__})
            result = err(ErrorCode.INTERNAL)
        _log_call(fn.__name__, result, started)
        return result

    return wrapper


def _log_call(tool: str, result: dict[str, Any], started: float) -> None:
    """tool 한 번에 한 줄.

    🔒 **인자와 응답 데이터는 싣지 않는다.** 인자에는 종목·수량이, 응답에는 잔고와
    보유내역이 들어 있다. 남길 값은 "무엇이 얼마나 걸려 어떻게 끝났나" 뿐이다.

    실패를 WARNING 으로 올리는 건 대부분의 실패가 정상 흐름(장 마감·한도 초과)이라
    ERROR 로 두면 알림이 무의미해지기 때문이다. 진짜 예외는 위에서 이미 ERROR 다.
    """
    extra: dict[str, Any] = {
        "tool": tool,
        "durationMs": round((time.perf_counter() - started) * 1000, 1),
        "ok": result["ok"],
    }
    if not result["ok"]:
        extra["errorCode"] = result["error"]["code"]
        logger.warning("tool 실패", extra=extra)
    else:
        logger.info("tool 완료", extra=extra)
