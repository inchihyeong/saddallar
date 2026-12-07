"""단위 테스트 공용 설정."""

import pytest

from app.graph.nodes.final_guardrail import FinalReplyVerdict

PASSING_VERDICT = FinalReplyVerdict(
    off_domain=False,
    intent_mismatch=False,
    investment_advice=False,
    unsupported_action=False,
)


class PassingJudgeLLM:
    def with_structured_output(self, schema):
        return self

    async def ainvoke(self, messages, **kwargs):
        return PASSING_VERDICT


@pytest.fixture(autouse=True)
def pass_final_guardrail_judge(monkeypatch: pytest.MonkeyPatch) -> None:
    """그래프 테스트가 최종 가드레일 판정으로 실제 GMS를 부르지 않게 한다.

    판정 결과별 동작은 test_final_guardrail.py가 이 가짜를 덮어써서 검증한다.
    """
    monkeypatch.setattr(
        "app.graph.nodes.final_guardrail.get_llm", lambda *a, **kw: PassingJudgeLLM()
    )
