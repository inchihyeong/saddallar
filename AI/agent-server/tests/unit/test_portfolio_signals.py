"""집계 결과에서 구성 신호를 뽑는 규칙 테스트."""

import pytest

from app.graph.nodes.portfolio_signals import extract_portfolio_signals


def position(name: str, weight: float, rate: float = 1.0) -> dict:
    return {
        "symbol": "005930",
        "name": name,
        "weight": weight,
        "evalAmount": 1000,
        "profitLoss": 10,
        "profitLossRate": rate,
    }


def data(**overrides) -> dict:
    base = {
        "totalEvalAmount": 1000000,
        "cash": 200000,
        "cashRatio": 20.0,
        "totalProfitLoss": 50000,
        "totalProfitLossRate": 5.26,
        "positions": [position("삼성전자", 42.0, 20.0), position("SK하이닉스", 30.0, -16.67)],
        "topGainer": position("삼성전자", 42.0, 20.0),
        "topLoser": position("SK하이닉스", 30.0, -16.67),
        "positionCount": 2,
    }
    base.update(overrides)
    return base


def test_signals_describe_the_sample_portfolio():
    signals = extract_portfolio_signals(data())

    assert signals is not None
    assert signals.position_count_band == "LOW"
    assert signals.top_weight_band == "HIGH"
    assert signals.heavy_position_band == "MODERATE"
    assert signals.cash_band == "MODERATE"
    assert signals.overall_result == "PROFIT"
    assert signals.spread == "MIXED"
    assert signals.top_weight_name == "삼성전자"
    assert signals.top_gainer_name == "삼성전자"
    assert signals.top_loser_name == "SK하이닉스"


def test_no_holdings_skips_the_narrative_step():
    assert extract_portfolio_signals(data(positions=[], positionCount=0)) is None
    assert extract_portfolio_signals(data(positions=None)) is None
    assert extract_portfolio_signals(data(positions=["삼성전자"])) is None


@pytest.mark.parametrize(
    ("count", "band"),
    [(1, "LOW"), (5, "LOW"), (6, "MODERATE"), (15, "MODERATE"), (16, "HIGH")],
)
def test_position_count_band_thresholds(count, band):
    positions = [position(f"종목{index}", 1.0) for index in range(count)]

    signals = extract_portfolio_signals(data(positions=positions, positionCount=count))

    assert signals is not None
    assert signals.position_count_band == band


@pytest.mark.parametrize(
    ("weight", "band"),
    [(19.9, "LOW"), (20.0, "MODERATE"), (39.9, "MODERATE"), (40.0, "HIGH"), (95.0, "HIGH")],
)
def test_top_weight_band_thresholds(weight, band):
    signals = extract_portfolio_signals(data(positions=[position("삼성전자", weight)]))

    assert signals is not None
    assert signals.top_weight_band == band


@pytest.mark.parametrize(
    ("weights", "band"),
    [
        ([50.0, 1.0], "LOW"),
        ([30.0, 25.0], "MODERATE"),
        ([30.0, 25.0, 20.0], "HIGH"),
    ],
)
def test_heavy_position_band_counts_without_adding_weights(weights, band):
    positions = [position(f"종목{index}", weight) for index, weight in enumerate(weights)]

    signals = extract_portfolio_signals(data(positions=positions))

    assert signals is not None
    assert signals.heavy_position_band == band


@pytest.mark.parametrize(
    ("cash_ratio", "band"),
    [(0.0, "LOW"), (9.9, "LOW"), (10.0, "MODERATE"), (30.0, "MODERATE"), (30.1, "HIGH")],
)
def test_cash_band_thresholds(cash_ratio, band):
    signals = extract_portfolio_signals(data(cashRatio=cash_ratio))

    assert signals is not None
    assert signals.cash_band == band


@pytest.mark.parametrize(
    ("profit_loss", "result"),
    [(1, "PROFIT"), (0, "FLAT"), (-1, "LOSS")],
)
def test_overall_result_uses_the_sign_only(profit_loss, result):
    signals = extract_portfolio_signals(data(totalProfitLoss=profit_loss))

    assert signals is not None
    assert signals.overall_result == result


@pytest.mark.parametrize(
    ("gainer_rate", "loser_rate", "spread"),
    [
        (20.0, 5.0, "ALL_PROFIT"),
        (0.0, 0.0, "ALL_PROFIT"),
        (-1.0, -16.0, "ALL_LOSS"),
        (20.0, -16.0, "MIXED"),
    ],
)
def test_spread_is_derived_from_signs_without_subtraction(gainer_rate, loser_rate, spread):
    signals = extract_portfolio_signals(
        data(
            topGainer=position("삼성전자", 42.0, gainer_rate),
            topLoser=position("SK하이닉스", 30.0, loser_rate),
        )
    )

    assert signals is not None
    assert signals.spread == spread


def test_missing_ranked_positions_leave_the_spread_unjudged():
    signals = extract_portfolio_signals(data(topGainer=None, topLoser=None))

    assert signals is not None
    assert signals.spread == "NONE"
    assert signals.top_gainer_name is None
    assert signals.top_loser_name is None


def test_non_numeric_aggregates_do_not_raise():
    signals = extract_portfolio_signals(
        data(cashRatio=None, totalProfitLoss=True, positions=[position("삼성전자", 42.0)])
    )

    assert signals is not None
    assert signals.cash_band == "LOW"
    assert signals.overall_result == "FLAT"
