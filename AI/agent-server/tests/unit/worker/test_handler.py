"""handler — 명세 §40 의 요청·실행·deadline·진행 시나리오.

브로커 없이 돈다. runner 를 가짜로 바꿔 LLM·MCP 없이 분기를 전부 밟는다.
"""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import openai
import pytest

from app.clients.mcp import MCPUnavailableError
from app.schemas import AgentResult, OrderApproval
from app.worker import handler
from app.worker.handler import Outcome
from app.worker.publisher import AiEventPublisher
from tests.unit.worker.conftest import FakeSink, request_json


class Runner:
    """호출 인자를 기록하고 정해진 결과/예외를 돌려주는 가짜 오케스트레이터."""

    def __init__(self, result: AgentResult | None = None, raises: Exception | None = None):
        self.result = result or AgentResult(reply="답변입니다.", thread_id="t")
        self.raises = raises
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, snapshot, **kwargs):  # type: ignore[no-untyped-def]
        self.calls.append({"snapshot": snapshot, **kwargs})
        if self.raises is not None:
            raise self.raises
        return self.result


# --- 요청 (§40 1–4) ---------------------------------------------------------


async def test_정상_요청은_STARTED_와_COMPLETED_를_낸다(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    runner = Runner()
    outcome = await handler.handle(request_json(), publisher, runner=runner)

    assert outcome.outcome is Outcome.COMPLETED
    assert sink.types() == ["AI_JOB_STARTED", "AI_JOB_COMPLETED"]
    completed = sink.last("AI_JOB_COMPLETED").body
    assert completed["payload"] == {"finalAnswer": "답변입니다."}
    assert completed["chatId"] == 100 and completed["aiJobId"] == 500
    assert [s.body["sequenceNo"] for s in sink.sent] == [1, 2]


async def test_깨진_JSON_은_이벤트_없이_SKIPPED(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    """aiJobId 를 모르니 FAILED 도 못 낸다. 커밋해서 넘어가야 파티션이 막히지 않는다."""
    runner = Runner()
    result = await handler.handle(b"{not json", publisher, runner=runner)
    assert result.outcome is Outcome.SKIPPED
    assert sink.sent == [] and runner.calls == []


async def test_지원하지_않는_eventVersion_은_SKIPPED(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    outcome = await handler.handle(request_json(eventVersion=2), publisher, runner=Runner())
    assert outcome.outcome is Outcome.SKIPPED
    assert sink.sent == []


async def test_다른_eventType_은_SKIPPED(publisher: AiEventPublisher, sink: FakeSink) -> None:
    outcome = await handler.handle(
        request_json(eventType="AI_JOB_STARTED"), publisher, runner=Runner()
    )
    assert outcome.outcome is Outcome.SKIPPED


async def test_이미_지난_deadline_은_LLM_없이_TIMEOUT(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    """💰 §7.1. 의미 없어진 Job 에 LLM 비용을 쓰지 않는다."""
    runner = Runner()
    outcome = await handler.handle(
        request_json(deadline_in=timedelta(seconds=-1)), publisher, runner=runner
    )

    assert outcome.outcome is Outcome.FAILED
    assert runner.calls == []
    assert sink.types() == ["AI_JOB_FAILED"]
    assert sink.sent[0].body["payload"]["terminalCode"] == "AI_JOB_TIMEOUT"


async def test_남은_시간이_너무_적어도_시작하지_않는다(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    runner = Runner()
    await handler.handle(request_json(deadline_in=timedelta(seconds=1)), publisher, runner=runner)
    assert runner.calls == []


# --- 실행 (§40 5–10) -------------------------------------------------------


async def test_runner_에_env_real_과_문자열_userId_를_넘긴다(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    """2026-09-20 결정: X-Env real 고정. MCP 헤더는 문자열이다."""
    runner = Runner()
    await handler.handle(request_json(user_id=42), publisher, runner=runner)

    call = runner.calls[0]
    assert call["env"] == "real"
    assert call["user_id"] == "42"
    assert call["snapshot"].current_message.content == "삼성전자 분석해줘"
    # timeout 은 deadline 잔여다. 5분에서 몇 ms 빠진 값.
    assert 290 < call["timeout_seconds"] <= 300


async def test_traceId_는_요청_eventId_다(publisher: AiEventPublisher, sink: FakeSink) -> None:
    """Java 로그와 MCP 로그가 한 키로 묶이게."""
    runner = Runner()
    raw = request_json()
    await handler.handle(raw, publisher, runner=runner)
    assert runner.calls[0]["trace_id"] == json.loads(raw)["eventId"]


async def test_승인안은_COMPLETED_payload_에_camelCase_로_실린다(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    approval = OrderApproval.model_validate(
        {
            "approvalId": "ap-1", "env": "real", "symbol": "012800", "name": "대창",
            "side": "BUY", "qty": 1, "orderType": "LIMIT", "price": 1187,
            "estimatedAmount": 1187, "expiresAt": "2026-09-18T11:33:00+09:00",
        }
    )
    runner = Runner(
        AgentResult(reply="대창 1주 매수 승인안입니다.", thread_id="t", approval=approval)
    )
    await handler.handle(request_json(), publisher, runner=runner)

    payload = sink.last("AI_JOB_COMPLETED").body["payload"]
    assert payload["approval"]["approvalId"] == "ap-1"
    assert payload["approval"]["orderType"] == "LIMIT"
    assert payload["approval"]["qty"] == 1


@pytest.mark.parametrize(
    ("raises", "code"),
    [
        (TimeoutError(), "AI_JOB_TIMEOUT"),
        (MCPUnavailableError("mcp down"), "TOOL_REQUIRED_FAILED"),
        (
            openai.APIConnectionError(request=httpx.Request("POST", "https://gms.test")),
            "AI_PROVIDER_UNAVAILABLE",
        ),
        (RuntimeError("boom"), "INTERNAL_AI_ERROR"),
    ],
)
async def test_실패_종류별_terminalCode(
    publisher: AiEventPublisher, sink: FakeSink, raises: Exception, code: str
) -> None:
    outcome = await handler.handle(request_json(), publisher, runner=Runner(raises=raises))

    assert outcome.outcome is Outcome.FAILED
    assert sink.types() == ["AI_JOB_STARTED", "AI_JOB_FAILED"]
    failed = sink.last("AI_JOB_FAILED").body["payload"]
    assert failed["terminalCode"] == code
    # 🔒 예외 메시지가 사용자 문구로 새지 않는다.
    assert "boom" not in failed["publicMessage"] and "mcp down" not in failed["publicMessage"]


async def test_빈_답변은_COMPLETED_대신_FAILED(publisher: AiEventPublisher, sink: FakeSink) -> None:
    """Java 파서가 빈 finalAnswer 를 거절한다 — 보내면 무한 재시도."""
    runner = Runner(AgentResult(reply="   ", thread_id="t"))
    outcome = await handler.handle(request_json(), publisher, runner=runner)
    assert outcome.outcome is Outcome.FAILED
    assert sink.last("AI_JOB_FAILED").body["payload"]["terminalCode"] == "INTERNAL_AI_ERROR"


async def test_실행_중_deadline_이_지나면_성공을_보내지_않는다(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    """§38. Java 는 어차피 버린다. 성공 이벤트를 보내면 상태가 어긋난다."""
    clock_values = iter(
        [
            datetime.now(UTC),                        # 시작 시 remaining 계산
            datetime.now(UTC),                        # started
            datetime.now(UTC) + timedelta(minutes=6), # 실행 후 확인 → 지남
        ]
    )
    outcome = await handler.handle(
        request_json(), publisher, runner=Runner(), clock=lambda: next(clock_values)
    )
    assert outcome.outcome is Outcome.FAILED
    assert sink.last("AI_JOB_FAILED").body["payload"]["terminalCode"] == "AI_JOB_TIMEOUT"


# --- Kafka / 재전달 (§40 11–14) ----------------------------------------------


async def test_terminal_publish_실패는_PUBLISH_FAILED_다(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    """💰 컨슈머가 이걸 보고 커밋하지 않는다. 커밋하면 Java 는 영원히 PROCESSING."""
    sink.fail_types = {"AI_JOB_COMPLETED"}
    result = await handler.handle(request_json(), publisher, runner=Runner())

    assert result.outcome is Outcome.PUBLISH_FAILED
    assert result.commit is False
    # 컨슈머가 재전송할 이벤트를 그대로 들려준다 — 다시 만들면 eventId 가 바뀐다.
    assert result.terminal_event is not None
    assert result.terminal_event.event_type == "AI_JOB_COMPLETED"
    assert result.terminal_event.payload["finalAnswer"] == "답변입니다."


async def test_실패_terminal_도_못_보내면_그_이벤트를_돌려준다(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    sink.fail_types = {"AI_JOB_FAILED"}
    result = await handler.handle(
        request_json(deadline_in=timedelta(seconds=-1)), publisher, runner=Runner()
    )
    assert result.outcome is Outcome.PUBLISH_FAILED
    assert result.terminal_event is not None
    assert result.terminal_event.payload["terminalCode"] == "AI_JOB_TIMEOUT"


async def test_STARTED_publish_실패는_실행을_막지_않는다(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    sink.fail_types = {"AI_JOB_STARTED"}
    runner = Runner()
    result = await handler.handle(request_json(), publisher, runner=runner)
    assert result.outcome is Outcome.COMPLETED
    assert result.commit is True
    assert runner.calls
    assert sink.types() == ["AI_JOB_COMPLETED"]


async def test_같은_요청을_다시_처리하면_executionId_가_새롭다(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    """§9·§13. 재전달 = 새 execution. aiJobId 는 같다."""
    raw = request_json()
    await handler.handle(raw, publisher, runner=Runner())
    await handler.handle(raw, publisher, runner=Runner())

    executions = {s.body["executionId"] for s in sink.sent}
    jobs = {s.body["aiJobId"] for s in sink.sent}
    assert len(executions) == 2 and jobs == {500}
    # 각 execution 은 1부터 다시 센다.
    assert [s.body["sequenceNo"] for s in sink.sent] == [1, 2, 1, 2]


# --- 진행 (§40 18–20) ------------------------------------------------------


async def test_tool_이벤트는_STARTED_와_COMPLETED_사이에_끼고_순서가_이어진다(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    """runner 안에서 tool 진행이 보고되면 같은 execution·연속 sequenceNo 로 나간다."""
    from app.worker import progress

    async def runner(snapshot, **kwargs):  # type: ignore[no-untyped-def]
        p = progress.current()
        assert p is not None, "bind() 가 runner 전에 걸려야 한다"
        call = await p.started("get_stock_quote")
        await p.completed("get_stock_quote", call)
        return AgentResult(reply="답", thread_id="t")

    await handler.handle(request_json(), publisher, runner=runner)

    assert sink.types() == [
        "AI_JOB_STARTED", "AI_TOOL_STARTED", "AI_TOOL_COMPLETED", "AI_JOB_COMPLETED",
    ]
    assert [s.body["sequenceNo"] for s in sink.sent] == [1, 2, 3, 4]
    assert len({s.body["executionId"] for s in sink.sent}) == 1


async def test_summary_가_오면_WARNING_을_남기고_본문은_싣지_않는다(
    publisher: AiEventPublisher, caplog: pytest.LogCaptureFixture
) -> None:
    """Java 가 요약을 채우기 시작하면 이 로그로 알아챈다. 지금은 null 이라 안 찍힌다."""
    runner = Runner()
    with caplog.at_level("WARNING", logger="app.worker.handler"):
        await handler.handle(
            request_json(summary="사용자는 삼성전자만 관심 있다"), publisher, runner=runner
        )

    records = [r for r in caplog.records if r.event == "ai_context_summary_ignored"]  # type: ignore[attr-defined]
    assert len(records) == 1
    assert records[0].summaryChars == len("사용자는 삼성전자만 관심 있다")  # type: ignore[attr-defined]
    assert "삼성전자" not in caplog.text, "요약 본문이 로그에 나가면 안 된다"
    assert runner.calls, "요약이 있어도 실행은 그대로 간다"


async def test_summary_가_없으면_로그도_없다(
    publisher: AiEventPublisher, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level("WARNING", logger="app.worker.handler"):
        await handler.handle(request_json(), publisher, runner=Runner())
    assert not [r for r in caplog.records if r.event == "ai_context_summary_ignored"]  # type: ignore[attr-defined]


async def test_바인딩은_handle_이_끝나면_풀린다(publisher: AiEventPublisher) -> None:
    from app.worker import progress

    await handler.handle(request_json(), publisher, runner=Runner())
    assert progress.current() is None


async def test_취소는_삼키지_않는다(publisher: AiEventPublisher) -> None:
    """SIGTERM 으로 task 가 취소되면 위로 올라가야 컨슈머가 정리한다."""
    with pytest.raises(asyncio.CancelledError):
        await handler.handle(
            request_json(), publisher, runner=Runner(raises=asyncio.CancelledError())
        )
