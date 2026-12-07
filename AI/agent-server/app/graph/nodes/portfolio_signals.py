"""검증된 analyze_portfolio 집계에서 정성 설명용 구성 신호를 뽑는다.

MCP가 계산해 둔 수치 하나를 임계값과 비교하거나 개수를 세기만 한다. 비중·손익·
수익률을 더하거나 빼서 만든 값은 없으므로, 표시 계약의 "합산·차감·곱셈·나눗셈·
반올림을 하지 않는다"를 그대로 지킨다.

임계값은 제품 판단이므로 상수로 모아 두고 노드에서 계산식을 숨기지 않는다.
"""

from collections.abc import Mapping, Sequence
from typing import Any

from app.graph.state import (
    PortfolioBand,
    PortfolioResultDirection,
    PortfolioSignals,
    PortfolioSpread,
)

# 보유 종목 수: 적을수록 한 종목의 변동이 전체에 그대로 드러난다.
FEW_POSITIONS = 5
MANY_POSITIONS = 15

# 최대 비중 한 종목이 전체에서 차지하는 정도.
HIGH_TOP_WEIGHT = 40.0
MODERATE_TOP_WEIGHT = 20.0

# 비중이 이 값 이상인 종목을 "비중이 큰 종목"으로 세어 쏠림 정도를 본다.
# 비중을 더하지 않고 개수만 세므로 집계값을 재계산하지 않는다.
HEAVY_POSITION_WEIGHT = 20.0
MANY_HEAVY_POSITIONS = 3

# 현금 비중.
LOW_CASH_RATIO = 10.0
HIGH_CASH_RATIO = 30.0


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _name(position: Any) -> str | None:
    if not isinstance(position, Mapping):
        return None
    name = position.get("name")
    return name if isinstance(name, str) and name else None


def _position_count_band(count: int) -> PortfolioBand:
    if count <= FEW_POSITIONS:
        return "LOW"
    if count <= MANY_POSITIONS:
        return "MODERATE"
    return "HIGH"


def _top_weight_band(weight: float | None) -> PortfolioBand:
    if weight is None or weight < MODERATE_TOP_WEIGHT:
        return "LOW"
    if weight < HIGH_TOP_WEIGHT:
        return "MODERATE"
    return "HIGH"


def _heavy_position_band(heavy_count: int) -> PortfolioBand:
    if heavy_count <= 1:
        return "LOW"
    if heavy_count < MANY_HEAVY_POSITIONS:
        return "MODERATE"
    return "HIGH"


def _cash_band(cash_ratio: float | None) -> PortfolioBand:
    if cash_ratio is None or cash_ratio < LOW_CASH_RATIO:
        return "LOW"
    if cash_ratio <= HIGH_CASH_RATIO:
        return "MODERATE"
    return "HIGH"


def _overall_result(total_profit_loss: float | None) -> PortfolioResultDirection:
    if total_profit_loss is None or total_profit_loss == 0:
        return "FLAT"
    return "PROFIT" if total_profit_loss > 0 else "LOSS"


def _spread(top_gainer: Any, top_loser: Any) -> PortfolioSpread:
    """최고·최저 수익 종목의 부호만 보고 성과 분포를 판정한다.

    두 수익률의 격차로 판정하면 뺄셈이 필요하므로 부호 비교만 쓴다.
    """
    gainer_rate = _number(top_gainer.get("profitLossRate")) if isinstance(
        top_gainer, Mapping
    ) else None
    loser_rate = _number(top_loser.get("profitLossRate")) if isinstance(
        top_loser, Mapping
    ) else None
    if gainer_rate is None or loser_rate is None:
        return "NONE"
    if gainer_rate >= 0 and loser_rate >= 0:
        return "ALL_PROFIT"
    if gainer_rate < 0 and loser_rate < 0:
        return "ALL_LOSS"
    return "MIXED"


def extract_portfolio_signals(data: Mapping[str, Any]) -> PortfolioSignals | None:
    """검증을 통과한 analyze_portfolio data에서 구성 신호를 만든다.

    보유 종목이 없으면 설명할 구성 자체가 없으므로 None을 돌려 정성 설명 단계를
    건너뛰게 한다.
    """
    positions = data.get("positions")
    if not isinstance(positions, Sequence) or isinstance(positions, (str, bytes)):
        return None
    entries = [item for item in positions if isinstance(item, Mapping)]
    if not entries:
        return None

    weights = [(item, _number(item.get("weight"))) for item in entries]
    rated = [(item, weight) for item, weight in weights if weight is not None]
    top_position, top_weight = (
        max(rated, key=lambda pair: pair[1]) if rated else (None, None)
    )
    heavy_count = sum(1 for _, weight in rated if weight >= HEAVY_POSITION_WEIGHT)

    top_gainer = data.get("topGainer")
    top_loser = data.get("topLoser")
    return PortfolioSignals(
        position_count_band=_position_count_band(len(entries)),
        top_weight_band=_top_weight_band(top_weight),
        heavy_position_band=_heavy_position_band(heavy_count),
        cash_band=_cash_band(_number(data.get("cashRatio"))),
        overall_result=_overall_result(_number(data.get("totalProfitLoss"))),
        spread=_spread(top_gainer, top_loser),
        top_weight_name=_name(top_position),
        top_gainer_name=_name(top_gainer),
        top_loser_name=_name(top_loser),
    )
