"""LLM 호출 없이 처리하는 일반 안내와 서비스 범위 밖 응답."""

from langchain_core.messages import HumanMessage

from app.graph.nodes.reply_source import fixed_reply
from app.graph.state import GraphState

GENERAL_REPLY = (
    "안녕하세요! 국내 주식의 종목 조회, 주문 준비, 계좌·포트폴리오, "
    "시장 동향과 뉴스를 도와드릴 수 있어요. 궁금한 내용을 말씀해 주세요."
)

THANKS_REPLY = (
    "감사합니다. 종목 조회, 주문 준비, 포트폴리오, 시장 동향이나 뉴스가 궁금하면 "
    "언제든 말씀해 주세요."
)

UNSUPPORTED_REPLY = (
    "주식과 관련 없는 질문은 답변하지 않습니다. 국내 주식의 종목 조회, 주문, "
    "포트폴리오, 시장 동향과 뉴스에 관해 질문해 주세요."
)


async def general_reply_node(state: GraphState) -> dict:
    """인사와 서비스 사용법을 생성 모델 없이 안내한다."""
    latest_user_text = next(
        (
            message.text.lower()
            for message in reversed(state["messages"])
            if isinstance(message, HumanMessage)
        ),
        "",
    )
    reply = (
        THANKS_REPLY
        if any(keyword in latest_user_text for keyword in ("고마워", "감사", "thank"))
        else GENERAL_REPLY
    )
    return {"messages": [fixed_reply(reply)], "route": "general"}


async def unsupported_reply_node(state: GraphState) -> dict:
    """서비스 범위 밖 요청을 생성 모델과 Tool 호출 없이 종료한다."""
    return {"messages": [fixed_reply(UNSUPPORTED_REPLY)], "route": "unsupported"}
