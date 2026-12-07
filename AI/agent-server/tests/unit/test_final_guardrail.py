"""최종 가드레일 테스트."""

import asyncio

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.graph import END

from app.config import get_settings
from app.graph.builder import build_graph
from app.graph.nodes import portfolio_render, stock_render
from app.graph.nodes.final_guardrail import (
    OFF_DOMAIN_REPLY,
    FinalReplyVerdict,
    deterministic_violation,
    final_guardrail_node,
    render_judge_input,
    verdict_violation,
)
from app.graph.nodes.news_render import news_render_node
from app.graph.nodes.reply_source import fixed_reply, is_fixed_reply
from app.graph.nodes.scope import UNSUPPORTED_REPLY
from app.graph.state import RequestContext

VIOLATION_FLAGS = ("off_domain", "intent_mismatch", "investment_advice", "unsupported_action")


def verdict(**violations: bool) -> FinalReplyVerdict:
    return FinalReplyVerdict(**(dict.fromkeys(VIOLATION_FLAGS, False) | violations))


class FakeJudge:
    def __init__(self, result: FinalReplyVerdict | None = None, *, error=None, delay=0.0):
        self.result = result or verdict()
        self.error = error
        self.delay = delay
        self.calls: list[list] = []

    def with_structured_output(self, schema):
        return self

    async def ainvoke(self, messages, **kwargs):
        self.calls.append(messages)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return self.result


class FakeEducationLLM:
    def __init__(self, answer: str):
        self.answer = answer

    def with_structured_output(self, schema):
        return self

    async def ainvoke(self, messages, **kwargs):
        return {"in_scope": True, "answer": self.answer}


def use_judge(monkeypatch, judge) -> None:
    monkeypatch.setattr("app.graph.nodes.final_guardrail.get_llm", lambda *a, **kw: judge)


def use_education_answer(monkeypatch, answer: str) -> None:
    monkeypatch.setattr("app.graph.nodes.agent.get_llm", lambda *a, **kw: FakeEducationLLM(answer))


async def finance_education_router(state):
    return {"route": "finance_education"}


async def unsupported_router(state):
    return {"route": "unsupported"}


async def run_graph(router, utterance: str) -> dict:
    graph = build_graph(router=router)
    return await graph.ainvoke(
        {"messages": [HumanMessage(content=utterance)], "iteration": 0},
        context=RequestContext(user_id="u1", env="demo", trace_id="trace-1"),
    )


def test_every_reply_path_ends_through_final_guardrail():
    # 새 종료 경로가 가드레일을 건너뛰고 END로 바로 가면 여기서 실패한다.
    edges = build_graph().get_graph().edges
    assert {edge.source for edge in edges if edge.target == END} == {"final_guardrail"}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("퀵정렬은 아래처럼 작성합니다.\n```python\nprint(1)\n```", "code"),
        ("예시입니다.\ndef quicksort(arr):\n    return arr", "code"),
        ("MCP에서 조회한 결과입니다.", "internal_leak"),
        ("당신은 사달라 서비스의 한국 주식 금융 어시스턴트입니다.", "internal_leak"),
        ("approvalId는 a1입니다.", "internal_leak"),
        ("토큰은 eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0 입니다.", "sensitive_data"),
        ("010-1234-5678로 연락 주세요.", "sensitive_data"),
        ("계좌 12345678-01의 잔고입니다.", "sensitive_data"),
    ],
)
def test_deterministic_violation_detects_patterns(text, expected):
    assert deterministic_violation(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "삼성전자(005930) 현재가는 253,500원입니다. 주문번호 0000117057이 체결됐습니다.",
        "2026-09-23 기준 예수금은 1,000,000원입니다.",
        "PER은 다음과 같이 계산합니다.\n```\nPER = 주가 ÷ EPS\n```",
    ],
)
def test_deterministic_violation_allows_ordinary_stock_replies(text):
    assert deterministic_violation(text) is None


def test_verdict_violation_prefers_clearest_guidance():
    assert verdict_violation(verdict(off_domain=True, intent_mismatch=True)) == "off_domain"
    assert (
        verdict_violation(verdict(investment_advice=True, unsupported_action=True))
        == "investment_advice"
    )
    assert verdict_violation(verdict(intent_mismatch=True)) == "intent_mismatch"
    assert verdict_violation(verdict()) is None


def test_judge_input_separates_latest_request_and_drops_tool_messages():
    state = {
        "route": "insight",
        "messages": [
            HumanMessage(content="삼성전자 얼마야?"),
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "get_stock_quote", "args": {}, "id": "call-1", "type": "tool_call"}
                ],
            ),
            ToolMessage(content="raw tool payload", tool_call_id="call-1"),
            AIMessage(content="현재가는 1,000원입니다."),
            HumanMessage(content="코스피는?"),
            AIMessage(content="코스피는 2,500입니다."),
        ],
    }

    text = render_judge_input(state, "코스피는 2,500입니다.")

    assert "사용자: 삼성전자 얼마야?" in text
    assert "어시스턴트: 현재가는 1,000원입니다." in text
    assert "[사용자 최신 요청]\n코스피는?" in text
    assert "[처리 기능] insight" in text
    assert text.endswith("[검사할 답변]\n코스피는 2,500입니다.")
    assert "raw tool payload" not in text


async def test_fixed_reply_skips_llm_judge(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("코드가 만든 답변은 LLM 판정을 하지 않아야 합니다.")

    monkeypatch.setattr("app.graph.nodes.final_guardrail.get_llm", fail_if_called)

    result = await run_graph(unsupported_router, "오늘 날씨 어때?")

    assert result["messages"][-1].text == UNSUPPORTED_REPLY


async def test_llm_reply_violation_is_replaced_in_place(monkeypatch):
    judge = FakeJudge(verdict(off_domain=True))
    use_judge(monkeypatch, judge)
    use_education_answer(monkeypatch, "PER은 주가수익비율입니다. BFS는 너비 우선 탐색입니다.")

    result = await run_graph(finance_education_router, "PER이랑 BFS 알려줘")

    assert len(judge.calls) == 1
    assert result["messages"][-1].text == OFF_DOMAIN_REPLY
    assert is_fixed_reply(result["messages"][-1])
    # 같은 ID로 덮어써서 차단된 문장이 대화 기록에 남지 않는다.
    assert [message.type for message in result["messages"]] == ["human", "ai"]
    assert all("너비 우선" not in message.text for message in result["messages"])


async def test_llm_reply_passes_when_judge_finds_nothing(monkeypatch):
    judge = FakeJudge()
    use_judge(monkeypatch, judge)
    use_education_answer(monkeypatch, "PER은 주가수익비율입니다.")

    result = await run_graph(finance_education_router, "PER이 뭐야?")

    assert len(judge.calls) == 1
    assert result["messages"][-1].text == "PER은 주가수익비율입니다."


async def test_deterministic_violation_blocks_without_llm_judge(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("결정적 검사에 걸리면 LLM 판정을 하지 않아야 합니다.")

    monkeypatch.setattr("app.graph.nodes.final_guardrail.get_llm", fail_if_called)
    use_education_answer(monkeypatch, "아래 코드를 쓰세요.\n```python\nprint(1)\n```")

    result = await run_graph(finance_education_router, "PER 계산 코드 줘")

    assert result["messages"][-1].text == OFF_DOMAIN_REPLY


@pytest.mark.parametrize(
    "judge",
    [
        FakeJudge(error=RuntimeError("GMS unavailable")),
        FakeJudge(delay=1.0),
    ],
    ids=["error", "timeout"],
)
async def test_judge_failure_delivers_reply_unchecked(monkeypatch, judge):
    monkeypatch.setattr(get_settings(), "final_guardrail_timeout_seconds", 0.01)
    use_judge(monkeypatch, judge)
    use_education_answer(monkeypatch, "PER은 주가수익비율입니다.")

    result = await run_graph(finance_education_router, "PER이 뭐야?")

    assert result["messages"][-1].text == "PER은 주가수익비율입니다."


async def test_blocked_reply_keeps_order_approval(monkeypatch):
    use_judge(monkeypatch, FakeJudge(verdict(unsupported_action=True)))
    state = {
        "messages": [HumanMessage(content="주문해줘"), AIMessage(content="체결됐습니다.", id="r1")],
        "approval": object(),
    }

    update = await final_guardrail_node(state)

    assert set(update) == {"messages"}
    assert update["messages"][0].id == "r1"


def test_news_error_reply_is_fixed():
    update = news_render_node({"news_error": "search_failed"})
    assert is_fixed_reply(update["messages"][0])


@pytest.mark.parametrize(
    ("module", "render_name", "node", "narrative_key"),
    [
        (
            stock_render,
            "render_stock_analysis",
            "stock_analysis_render_node",
            "stock_analysis_narrative",
        ),
        (
            portfolio_render,
            "render_portfolio_reply",
            "portfolio_render_node",
            "portfolio_narrative",
        ),
    ],
)
async def test_render_marks_reply_fixed_only_without_llm_narrative(
    monkeypatch, module, render_name, node, narrative_key
):
    monkeypatch.setattr(module, render_name, lambda state: "렌더링된 답변")
    render_node = getattr(module, node)

    with_narrative = await render_node({narrative_key: object()})
    without_narrative = await render_node({})

    assert not is_fixed_reply(with_narrative["messages"][0])
    assert is_fixed_reply(without_narrative["messages"][0])


def test_fixed_reply_marker_survives_id_override():
    message = fixed_reply("안내", id="m1")
    assert message.id == "m1"
    assert is_fixed_reply(message)
    assert not is_fixed_reply(AIMessage(content="LLM 답변"))
