"""최종 답변이 LLM 문장인지 코드가 만든 문장인지 표시한다.

최종 가드레일은 코드가 만든 답변에 LLM 판정을 하지 않는다. 표시는 State가 아니라
메시지에 붙인다. State 키는 체크포인터에 남아 다음 턴으로 넘어가므로, 어떤 노드가 표시를
빠뜨리면 이전 턴의 값이 그대로 쓰인다. 표시가 없으면 LLM 답변으로 보고 검사한다.
"""

from langchain_core.messages import AIMessage, BaseMessage

REPLY_SOURCE_KEY = "reply_source"
FIXED_REPLY_SOURCE = "fixed"


def fixed_reply(content: str, *, id: str | None = None) -> AIMessage:
    """고정 문구나 Tool 결과만으로 코드가 만든 답변 메시지를 만든다."""
    return AIMessage(
        content=content,
        id=id,
        response_metadata={REPLY_SOURCE_KEY: FIXED_REPLY_SOURCE},
    )


def is_fixed_reply(message: BaseMessage) -> bool:
    return message.response_metadata.get(REPLY_SOURCE_KEY) == FIXED_REPLY_SOURCE
