"""검증된 종목 분석 결과를 결정적 Markdown 응답으로 렌더링."""

from collections.abc import Callable, Sequence
from datetime import date, datetime, timedelta, timezone

from langchain_core.messages import AIMessage

from app.graph.nodes.reply_source import fixed_reply
from app.graph.nodes.stock_comparison import (
    comparison_tools,
    duplicate_user_target,
    is_comparison_mode,
    unresolved_user_targets,
    user_targets,
)
from app.graph.nodes.stock_error import STOCK_ANALYSIS_ERROR_REPLIES
from app.graph.nodes.stock_guardrail import DEFAULT_OPINION_DAYS, DEFAULT_TREND_PERIOD
from app.graph.state import (
    GraphState,
    StockAnalysisNarrative,
    StockBrokerOpinion,
    StockComparisonEntry,
    StockComparisonTarget,
    StockInvestmentOpinionResult,
    StockPriceHistoryResult,
    StockQuoteResult,
    StockSearchCandidate,
    StockToolError,
)

KOREA_TIMEZONE = timezone(timedelta(hours=9), name="Asia/Seoul")
PERIOD_LABELS = {
    "1W": "일주일",
    "1M": "한 달",
    "3M": "세 달",
    "1Y": "일 년",
}
TOOL_LABELS = {
    "get_stock_quote": "현재 시세·기본정보",
    "get_price_history": "기간 추세",
    "get_investment_opinion": "증권사 투자의견",
    "stock_identity": "종목 식별",
    "stock_analysis": "종목 분석",
}
FALLBACK_CAVEAT = (
    "이 응답은 조회 시점의 정보이며 투자 판단을 대신하지 않습니다."
)
# 되묻는 문구의 목적어. 조사가 앞 단어 받침에 따라 달라 함께 둔다.
MODE_PURPOSES = {
    "SINGLE": "종목 분석을",
    "COMPARE": "종목 비교를",
    "SIMILAR": "비슷한 종목 조회를",
}
UNAVAILABLE = "확인 불가"
COMPARISON_CAVEAT = "조회한 값을 나란히 보여 드린 것이며, 어느 종목이 더 낫다는 판단이 아닙니다."
SIMILAR_SOURCE_NOTE = (
    "비교 후보는 AI가 제안했고, 종목 검색과 시세 조회로 업종이 같다고 확인된 종목만 "
    "보여 드립니다."
)
SIMILAR_CAVEAT = "업종 분류가 같다는 뜻이며, 사업 구조나 주가 흐름까지 같다는 뜻은 아닙니다."
TOO_MANY_TARGETS_REPLY = "한 번에 두 종목까지 비교할 수 있습니다. 비교할 두 종목을 말씀해 주세요."
NO_SIMILAR_STOCKS = "같은 업종으로 확인된 종목을 찾지 못했습니다."


class StockAnalysisRenderError(ValueError):
    """종목 분석 결과를 안전하게 렌더링할 수 없음."""


def _single_line(value: str) -> str:
    return " ".join(value.split())


def _number(value: int | float) -> str:
    return f"{value:,}"


def _money(value: int) -> str:
    return f"{_number(value)}원"


def _signed_money(value: int) -> str:
    prefix = "+" if value > 0 else ""
    return f"{prefix}{_number(value)}원"


def _rate(value: float, *, signed: bool = False) -> str:
    prefix = "+" if signed and value > 0 else ""
    return f"{prefix}{value}%"


def _date(value: date) -> str:
    return value.isoformat()


def _datetime(value: datetime) -> str:
    return value.astimezone(KOREA_TIMEZONE).strftime("%Y-%m-%d %H:%M KST")


def _target_label(state: GraphState) -> str:
    resolved = state.get("resolved_stock")
    if resolved is None:
        raise StockAnalysisRenderError("종목 분석 응답에는 확정된 종목이 필요합니다.")
    results = (
        state.get("stock_quote_result"),
        state.get("stock_price_history_result"),
        state.get("stock_investment_opinion_result"),
    )
    name = resolved.name or next(
        (result.name for result in results if result is not None),
        None,
    )
    if name is None:
        return resolved.symbol
    return f"{_single_line(name)}({resolved.symbol})"


def render_stock_quote(
    quote: StockQuoteResult,
    comment: str | None = None,
) -> str:
    """시세·기본정보의 서버 제공 값을 계산 없이 표시한다."""
    market_sector = " · ".join(
        _single_line(value) for value in (quote.market, quote.sector) if value
    )
    status = "거래 정지" if quote.is_halted else "정상 거래"
    admin = "관리종목" if quote.is_admin_issue else "관리종목 아님"
    # marketOpen 이 False 면 price 는 종가다. "현재가"라고 쓰면 사용자가 지금 값으로 오해한다.
    closed = quote.market_open is False
    lines = ["**현재 시세·기본정보**" + (" (장 마감 · 종가 기준)" if closed else "")]
    if market_sector:
        lines.append(f"- 시장·업종: {market_sector}")
    lines.extend(
        [
            f"- {'종가' if closed else '현재가'}: {_money(quote.price)} "
            f"(전일 대비 {_signed_money(quote.change)}, {_rate(quote.change_rate, signed=True)})",
            f"- 시가·고가·저가·전일 종가: {_money(quote.open)} · {_money(quote.high)} · "
            f"{_money(quote.low)} · {_money(quote.prev_close)}",
            f"- 거래량: {_number(quote.volume)}주",
            f"- 호가단위·상한가·하한가: {_money(quote.tick_size)} · "
            f"{_money(quote.upper_limit)} · {_money(quote.lower_limit)}",
            f"- PER·PBR: {quote.per}배 · {quote.pbr}배",
            f"- EPS·BPS: {_money(quote.eps)} · {_money(quote.bps)}",
            f"- 52주 최고·최저: {_money(quote.high_52w)} · {_money(quote.low_52w)}",
            f"- 시가총액·상장주식수: {_number(quote.market_cap)}억원 · "
            f"{_number(quote.shares_outstanding)}주",
            f"- 종목 상태: {status} · {admin}",
            f"- 기준 시각: {_datetime(quote.as_of)}",
        ]
    )
    if comment is not None:
        lines.append(f"- 정성 설명: {_single_line(comment)}")
    return "\n".join(lines)


def render_stock_price(state: GraphState, quote: StockQuoteResult) -> str:
    """단순 현재가 요청에 필요한 값만 결정적으로 표시한다."""
    target = _target_label(state)
    if quote.market_open is False:
        head = f"{target}의 종가는 {_money(quote.price)}입니다. (장 마감)"
    else:
        head = f"{target}의 현재가는 {_money(quote.price)}입니다."
    return "\n".join(
        [
            head,
            f"전일 대비 {_signed_money(quote.change)} "
            f"({_rate(quote.change_rate, signed=True)})입니다.",
            f"기준 시각: {_datetime(quote.as_of)}",
        ]
    )


def render_stock_history(
    history: StockPriceHistoryResult,
    comment: str | None = None,
) -> str:
    """서버가 계산한 기간 요약을 그대로 표시한다."""
    period = PERIOD_LABELS[history.period]
    lines = [f"**기간 추세 ({period})**"]
    if history.data_points == 0:
        lines.append("- 해당 기간에 확인할 수 있는 시세 데이터가 없습니다.")
    else:
        required_values = (
            history.date_from,
            history.date_to,
            history.start_price,
            history.end_price,
            history.change,
            history.change_rate,
            history.high,
            history.high_date,
            history.low,
            history.low_date,
            history.avg_volume,
            history.volume_trend,
            history.trend,
            history.volatility,
        )
        if any(value is None for value in required_values):
            raise StockAnalysisRenderError("기간 추세 요약 필드가 누락되었습니다.")
        assert history.date_from is not None
        assert history.date_to is not None
        assert history.start_price is not None
        assert history.end_price is not None
        assert history.change is not None
        assert history.change_rate is not None
        assert history.high is not None
        assert history.high_date is not None
        assert history.low is not None
        assert history.low_date is not None
        assert history.avg_volume is not None
        assert history.volume_trend is not None
        assert history.trend is not None
        assert history.volatility is not None
        lines.extend(
            [
                f"- 조회 기간: {_date(history.date_from)} ~ {_date(history.date_to)} "
                f"({history.data_points}개 데이터)",
                f"- 시작가·종료가: {_money(history.start_price)} · "
                f"{_money(history.end_price)}",
                f"- 기간 등락: {_signed_money(history.change)} "
                f"({_rate(history.change_rate, signed=True)})",
                f"- 기간 최고가: {_money(history.high)} ({_date(history.high_date)})",
                f"- 기간 최저가: {_money(history.low)} ({_date(history.low_date)})",
                f"- 평균 거래량: {_number(history.avg_volume)}주",
                f"- 서버 판정: 가격 {history.trend} · 거래량 {history.volume_trend}",
                f"- 일간 등락률 변동성: {_rate(history.volatility)}",
            ]
        )
    if comment is not None:
        lines.append(f"- 정성 설명: {_single_line(comment)}")
    return "\n".join(lines)


def _opinion_lines(number: int, opinion: StockBrokerOpinion) -> list[str]:
    previous = (
        f" · 이전 의견: {_single_line(opinion.prev_opinion)}"
        if opinion.prev_opinion is not None
        else ""
    )
    return [
        f"{number}. {_date(opinion.date)} · {_single_line(opinion.brokerage)}",
        f"   - 증권사 의견: {_single_line(opinion.opinion_label)} "
        f"(원문: {_single_line(opinion.opinion)}){previous}",
        f"   - 목표주가: {_money(opinion.target_price)} · "
        f"괴리율: {_rate(opinion.gap_rate, signed=True)}",
    ]


def render_stock_opinion(
    result: StockInvestmentOpinionResult,
    comment: str | None = None,
) -> str:
    """날짜·증권사 출처와 함께 투자의견 원본을 표시한다."""
    lines = [
        "**증권사 투자의견**",
        f"- 조회 시점 현재가: {_money(result.current_price)}",
        f"- 기간 전체 의견·표시 의견: {result.opinion_count}건 · {result.returned}건",
    ]
    if result.consensus:
        consensus = " · ".join(
            f"{_single_line(label)} {count}건" for label, count in result.consensus.items()
        )
        lines.append(f"- 기간 전체 컨센서스: {consensus}")
    if result.opinions:
        lines.append("")
        for number, opinion in enumerate(result.opinions, start=1):
            if number > 1:
                lines.append("")
            lines.extend(_opinion_lines(number, opinion))
    else:
        message = (
            "조회 기간 내 증권사 의견을 찾지 못했습니다."
            if result.opinion_count == 0
            else "표시할 수 있는 상세 증권사 의견이 없습니다."
        )
        lines.append(f"- {message}")
    lines.append(f"- 기준 시각: {_datetime(result.as_of)}")
    if comment is not None:
        lines.append(f"- 정성 설명: {_single_line(comment)}")
    return "\n".join(lines)


def _candidate_reply(candidates: tuple[StockSearchCandidate, ...]) -> str:
    lines = [
        "검색 결과에서 종목을 하나로 확정하지 못했습니다. "
        "아래 후보의 정확한 종목명이나 종목코드를 말씀해 주세요."
    ]
    for candidate in candidates:
        market = f" · {_single_line(candidate.market)}" if candidate.market else ""
        lines.append(
            f"- {_single_line(candidate.name)} ({candidate.symbol}{market})"
        )
    return "\n".join(lines)


def render_stock_identification_reply(state: GraphState) -> str | None:
    """미완성 Intent와 종목 검색 실패를 Tool 호출 없는 안내로 변환한다."""
    missing = state.get("stock_analysis_missing_slots", ())
    if missing:
        labels = {
            "target": "종목명 또는 육 자리 종목코드",
            "aspects": "확인할 항목(현재 시세·기본정보, 기간 추세, 증권사 의견)",
            "compare_target": "비교할 두 번째 종목명 또는 종목코드",
        }
        intent = state.get("stock_analysis_intent")
        purpose = MODE_PURPOSES[intent.mode if intent is not None else "SINGLE"]
        return f"{purpose} 위해 다음 정보를 말씀해 주세요: " + ", ".join(
            labels[slot] for slot in missing
        )

    status = state.get("stock_identification_status")
    if status == "RESOLVED":
        return None
    if status == "NOT_FOUND":
        return "입력하신 이름과 정확히 일치하는 종목을 찾지 못했습니다."
    if status == "AMBIGUOUS":
        return _candidate_reply(state.get("stock_search_candidates", ()))
    if status == "MISMATCH":
        return "입력하신 종목명과 종목코드가 서로 일치하지 않습니다. 다시 확인해 주세요."
    if status == "SEARCH_FAILED":
        return "종목 검색에 실패했습니다. 잠시 후 다시 시도해 주세요."
    if status == "INVALID_RESULT":
        return "종목 검색 결과를 확인하지 못했습니다. 잠시 후 다시 시도해 주세요."
    return "분석할 종목을 확인하지 못했습니다. 종목명이나 육 자리 종목코드를 말씀해 주세요."


def _tool_error_lines(
    errors: tuple[StockToolError, ...],
    *,
    stock_name: str | None = None,
) -> list[str]:
    lines: list[str] = []
    for error in errors:
        label = TOOL_LABELS.get(error.tool, _single_line(error.tool))
        if stock_name is not None:
            label = f"{stock_name} · {label}"
        if error.kind == "TOOL_ERROR":
            detail = _single_line(error.message)
        elif error.kind == "MISSING_RESULT":
            detail = "조회 결과를 받지 못했습니다."
        elif error.kind == "UNEXPECTED_TOOL":
            detail = "요청과 다른 Tool 결과가 감지되었습니다."
        else:
            detail = "조회 결과 형식을 확인하지 못했습니다."
        lines.append(f"- {label}: {detail}")
    return lines


# --- 두 종목 비교·비슷한 종목 ---------------------------------------------------

EntryValue = Callable[[StockComparisonEntry], str | None]


def _entry_name(entry: StockComparisonEntry) -> str:
    return _single_line(entry.stock.name or entry.stock.symbol)


def _entry_label(entry: StockComparisonEntry) -> str:
    return f"{_entry_name(entry)}({entry.stock.symbol})"


def _pair_line(label: str, entries: Sequence[StockComparisonEntry], value: EntryValue) -> str:
    """한 항목을 종목별로 나란히 적는다. 조회하지 못한 값은 확인 불가로 둔다."""
    values = " / ".join(
        f"{_entry_name(entry)} {value(entry) or UNAVAILABLE}" for entry in entries
    )
    return f"- {label}: {values}"


def _quote_value(read: Callable[[StockQuoteResult], str]) -> EntryValue:
    return lambda entry: read(entry.quote) if entry.quote is not None else None


def _market_sector(quote: StockQuoteResult) -> str:
    return " · ".join(
        _single_line(value) for value in (quote.market, quote.sector) if value
    ) or UNAVAILABLE


def _trading_status(quote: StockQuoteResult) -> str:
    status = "거래 정지" if quote.is_halted else "정상 거래"
    admin = "관리종목" if quote.is_admin_issue else "관리종목 아님"
    return f"{status} · {admin}"


def _is_closed(quotes: Sequence[StockQuoteResult]) -> bool:
    # marketOpen 이 False 면 price 는 종가다. "현재가"라고 쓰면 지금 값으로 오해한다.
    return any(quote.market_open is False for quote in quotes)


def _comparison_quote_section(
    entries: Sequence[StockComparisonEntry],
    *,
    basic: bool,
) -> str:
    closed = _is_closed([entry.quote for entry in entries if entry.quote is not None])
    lines = ["**현재 시세·기본정보**" + (" (장 마감 · 종가 기준)" if closed else "")]
    if basic:
        lines.append(_pair_line("시장·업종", entries, _quote_value(_market_sector)))
    lines.extend(
        [
            _pair_line(
                "종가" if closed else "현재가",
                entries,
                _quote_value(lambda quote: _money(quote.price)),
            ),
            _pair_line(
                "전일 대비",
                entries,
                _quote_value(
                    lambda quote: f"{_signed_money(quote.change)}"
                    f"({_rate(quote.change_rate, signed=True)})"
                ),
            ),
        ]
    )
    if basic:
        lines.extend(
            [
                _pair_line(
                    "거래량",
                    entries,
                    _quote_value(lambda quote: f"{_number(quote.volume)}주"),
                ),
                _pair_line(
                    "PER·PBR",
                    entries,
                    _quote_value(lambda quote: f"{quote.per}배 · {quote.pbr}배"),
                ),
                _pair_line(
                    "EPS·BPS",
                    entries,
                    _quote_value(lambda quote: f"{_money(quote.eps)} · {_money(quote.bps)}"),
                ),
                _pair_line(
                    "52주 최고·최저",
                    entries,
                    _quote_value(
                        lambda quote: f"{_money(quote.high_52w)} · {_money(quote.low_52w)}"
                    ),
                ),
                _pair_line(
                    "시가총액",
                    entries,
                    _quote_value(lambda quote: f"{_number(quote.market_cap)}억원"),
                ),
                _pair_line("종목 상태", entries, _quote_value(_trading_status)),
            ]
        )
    lines.append(
        _pair_line("기준 시각", entries, _quote_value(lambda quote: _datetime(quote.as_of)))
    )
    return "\n".join(lines)


def _history_value(read: Callable[[StockPriceHistoryResult], str | None]) -> EntryValue:
    def value(entry: StockComparisonEntry) -> str | None:
        history = entry.history
        if history is None:
            return None
        if history.data_points == 0:
            return "시세 데이터 없음"
        return read(history)

    return value


def _history_period(history: StockPriceHistoryResult) -> str | None:
    if history.date_from is None or history.date_to is None:
        return None
    return f"{_date(history.date_from)} ~ {_date(history.date_to)}"


def _history_change(history: StockPriceHistoryResult) -> str | None:
    if history.change is None or history.change_rate is None:
        return None
    return f"{_signed_money(history.change)}({_rate(history.change_rate, signed=True)})"


def _history_range(history: StockPriceHistoryResult) -> str | None:
    if history.high is None or history.low is None:
        return None
    return f"{_money(history.high)} · {_money(history.low)}"


def _history_verdict(history: StockPriceHistoryResult) -> str | None:
    if history.trend is None or history.volume_trend is None:
        return None
    return f"가격 {history.trend} · 거래량 {history.volume_trend}"


def _history_volatility(history: StockPriceHistoryResult) -> str | None:
    return _rate(history.volatility) if history.volatility is not None else None


def _comparison_history_section(
    entries: Sequence[StockComparisonEntry],
    *,
    period: str,
) -> str:
    return "\n".join(
        [
            f"**기간 추세 ({PERIOD_LABELS[period]})**",
            _pair_line("조회 기간", entries, _history_value(_history_period)),
            _pair_line("기간 등락", entries, _history_value(_history_change)),
            _pair_line("기간 최고·최저", entries, _history_value(_history_range)),
            _pair_line("서버 판정", entries, _history_value(_history_verdict)),
            _pair_line("일간 등락률 변동성", entries, _history_value(_history_volatility)),
        ]
    )


def _opinion_value(read: Callable[[StockInvestmentOpinionResult], str]) -> EntryValue:
    return lambda entry: read(entry.opinion) if entry.opinion is not None else None


def _consensus_text(result: StockInvestmentOpinionResult) -> str:
    if not result.consensus:
        return "의견 없음"
    return " · ".join(
        f"{_single_line(label)} {count}건" for label, count in result.consensus.items()
    )


def _latest_opinion_text(result: StockInvestmentOpinionResult) -> str:
    if not result.opinions:
        return "없음"
    # MCP가 최신순으로 주지만 순서에 기대지 않는다. 오래된 목표주가가 최신처럼 보이면 안 된다.
    latest = max(result.opinions, key=lambda opinion: opinion.date)
    return (
        f"{_date(latest.date)} {_single_line(latest.brokerage)} "
        f"{_single_line(latest.opinion_label)}, 목표주가 {_money(latest.target_price)}"
    )


def _comparison_opinion_section(entries: Sequence[StockComparisonEntry]) -> str:
    return "\n".join(
        [
            f"**증권사 투자의견 (최근 {DEFAULT_OPINION_DAYS}일)**",
            _pair_line(
                "의견 수",
                entries,
                _opinion_value(lambda result: f"{result.opinion_count}건"),
            ),
            _pair_line("컨센서스", entries, _opinion_value(_consensus_text)),
            _pair_line("최근 의견", entries, _opinion_value(_latest_opinion_text)),
        ]
    )


def _entry_error_lines(entries: Sequence[StockComparisonEntry]) -> list[str]:
    lines: list[str] = []
    for entry in entries:
        lines.extend(_tool_error_lines(entry.errors, stock_name=_entry_name(entry)))
    return lines


def _caveat_lines(caveats: Sequence[str]) -> list[str]:
    return ["", "**유의사항**", *(f"- {caveat}" for caveat in caveats)]


def render_two_stock_comparison(state: GraphState) -> str:
    """두 종목의 검증된 조회 값을 항목별로 나란히 표시한다. 우열은 판단하지 않는다."""
    intent = state.get("stock_analysis_intent")
    entries = [
        entry for entry in state.get("stock_comparison_entries", ()) if entry.origin == "USER"
    ]
    if intent is None or len(entries) != 2:
        raise StockAnalysisRenderError("종목 비교 응답에는 두 종목의 조회 결과가 필요합니다.")

    tools = comparison_tools(intent)
    sections: list[str] = []
    if "get_stock_quote" in tools and any(entry.quote is not None for entry in entries):
        sections.append(
            _comparison_quote_section(entries, basic="QUOTE_BASIC" in intent.aspects)
        )
    if "get_price_history" in tools and any(entry.history is not None for entry in entries):
        sections.append(
            _comparison_history_section(
                entries,
                period=intent.period or DEFAULT_TREND_PERIOD,
            )
        )
    if "get_investment_opinion" in tools and any(
        entry.opinion is not None for entry in entries
    ):
        sections.append(_comparison_opinion_section(entries))

    lines = [f"**{_entry_label(entries[0])} vs {_entry_label(entries[1])} 비교**"]
    for section in sections:
        lines.extend(["", section])
    errors = _entry_error_lines(entries)
    if errors:
        lines.extend(["", "**조회하지 못한 항목**", *errors])
    if not sections and not errors:
        lines.extend(["", "검증된 비교 결과를 받지 못했습니다."])
    lines.extend(_caveat_lines((COMPARISON_CAVEAT, FALLBACK_CAVEAT)))
    return "\n".join(lines)


def _similar_stock_lines(
    entry: StockComparisonEntry,
    quote: StockQuoteResult,
    *,
    number: int | None = None,
) -> list[str]:
    tags = [_single_line(quote.market)] if quote.market else []
    if quote.is_halted:
        tags.append("거래 정지")
    if quote.is_admin_issue:
        tags.append("관리종목")
    head = " · ".join([_entry_label(entry), *tags])
    indent = "   " if number is not None else "  "
    price_label = "종가" if quote.market_open is False else "현재가"
    return [
        f"{number}. {head}" if number is not None else f"- {head}",
        f"{indent}- {price_label}: {_money(quote.price)} "
        f"(전일 대비 {_signed_money(quote.change)}, {_rate(quote.change_rate, signed=True)})",
        f"{indent}- PER·PBR: {quote.per}배 · {quote.pbr}배",
        f"{indent}- 시가총액: {_number(quote.market_cap)}억원",
    ]


def render_similar_stocks(state: GraphState) -> str:
    """기준 종목과 업종이 같다고 확인된 후보만 표시한다.

    후보 이름은 모델이 제안했으므로, 시세 조회에서 업종을 확인하지 못한 후보는 보여주지
    않는다. 기준 종목의 업종을 확인하지 못하면 후보를 하나도 보여주지 않는다.
    """
    if state.get("stock_analysis_error") == "PEER_FAILED":
        return STOCK_ANALYSIS_ERROR_REPLIES["PEER_FAILED"]
    base_targets = user_targets(state)
    base_resolved = base_targets[0].resolved if base_targets else None
    if base_resolved is None:
        raise StockAnalysisRenderError("비슷한 종목 응답에는 확정된 기준 종목이 필요합니다.")

    base_name = _single_line(base_resolved.name or base_resolved.symbol)
    lines = [f"**{base_name}({base_resolved.symbol}) 기준 같은 업종 종목**", ""]
    entries = state.get("stock_comparison_entries", ())
    base_entry = next((entry for entry in entries if entry.origin == "USER"), None)
    if base_entry is None:
        # 검색으로 확정된 후보가 없어 시세 조회를 건너뛴 경우다.
        lines.append(NO_SIMILAR_STOCKS)
        lines.extend(_caveat_lines((FALLBACK_CAVEAT,)))
        return "\n".join(lines)

    base_quote = base_entry.quote
    if base_quote is None or base_quote.sector is None:
        lines.append(
            "기준 종목의 시세를 조회하지 못해 업종을 확인할 수 없습니다."
            if base_quote is None
            else "기준 종목의 업종 정보가 없어 같은 업종 종목을 확인할 수 없습니다."
        )
        errors = _entry_error_lines([base_entry])
        if errors:
            lines.extend(["", "**조회하지 못한 항목**", *errors])
        lines.extend(_caveat_lines((FALLBACK_CAVEAT,)))
        return "\n".join(lines)

    peer_entries = [entry for entry in entries if entry.origin == "PEER"]
    matched = sorted(
        (
            (entry, entry.quote)
            for entry in peer_entries
            if entry.quote is not None and entry.quote.sector == base_quote.sector
        ),
        key=lambda pair: pair[1].market_cap,
        reverse=True,
    )
    unverified = sum(1 for entry in peer_entries if entry.quote is None)

    lines.extend(
        [
            f"- 기준 업종: {_single_line(base_quote.sector)}",
            f"- {SIMILAR_SOURCE_NOTE}",
            "",
            "**기준 종목**",
            *_similar_stock_lines(base_entry, base_quote),
            f"  - 기준 시각: {_datetime(base_quote.as_of)}",
            "",
            "**같은 업종으로 확인된 종목 (시가총액 큰 순)**",
        ]
    )
    if matched:
        for number, (entry, quote) in enumerate(matched, start=1):
            if number > 1:
                lines.append("")
            lines.extend(_similar_stock_lines(entry, quote, number=number))
    else:
        lines.append(f"- {NO_SIMILAR_STOCKS}")
    if unverified:
        lines.extend(
            [
                "",
                f"- 시세를 조회하지 못한 후보 {unverified}개는 업종을 확인할 수 없어 "
                "제외했습니다.",
            ]
        )
    lines.extend(_caveat_lines((SIMILAR_CAVEAT, FALLBACK_CAVEAT)))
    return "\n".join(lines)


def _comparison_identification_reply(
    state: GraphState,
    targets: Sequence[StockComparisonTarget],
) -> str:
    intent = state.get("stock_analysis_intent")
    subject = (
        "비슷한 종목을 찾을 기준 종목을"
        if intent is not None and intent.mode == "SIMILAR"
        else "비교할 종목을"
    )
    lines = [f"{subject} 확정하지 못했습니다."]
    for target in targets:
        query = _single_line(target.stock or target.symbol or "")
        if target.status == "AMBIGUOUS":
            lines.append(
                f"- '{query}': 여러 종목이 검색되었습니다. 아래 후보의 정확한 종목명이나 "
                "종목코드를 말씀해 주세요."
            )
            for candidate in target.candidates:
                market = f" · {_single_line(candidate.market)}" if candidate.market else ""
                lines.append(
                    f"  - {_single_line(candidate.name)} ({candidate.symbol}{market})"
                )
        elif target.status == "NOT_FOUND":
            lines.append(f"- '{query}': 정확히 일치하는 종목을 찾지 못했습니다.")
        elif target.status == "MISMATCH":
            lines.append(f"- '{query}': 종목명과 종목코드가 서로 일치하지 않습니다.")
        elif target.status == "SEARCH_FAILED":
            lines.append(f"- '{query}': 종목 검색에 실패했습니다. 잠시 후 다시 시도해 주세요.")
        else:
            lines.append(
                f"- '{query}': 종목 검색 결과를 확인하지 못했습니다. 잠시 후 다시 시도해 주세요."
            )
    return "\n".join(lines)


def render_stock_comparison(state: GraphState) -> str:
    """두 종목 비교와 비슷한 종목 요청의 최종 응답을 만든다."""
    intent = state.get("stock_analysis_intent")
    if intent is None:
        raise StockAnalysisRenderError("종목 비교 응답에는 분석 Intent가 필요합니다.")
    if intent.too_many_targets:
        return TOO_MANY_TARGETS_REPLY

    unresolved = unresolved_user_targets(state)
    if unresolved:
        return _comparison_identification_reply(state, unresolved)
    duplicate = duplicate_user_target(state)
    if duplicate is not None:
        name = _single_line(duplicate.name or duplicate.symbol)
        return (
            f"두 종목이 같은 종목({name} · {duplicate.symbol})입니다. "
            "서로 다른 두 종목을 말씀해 주세요."
        )
    if intent.mode == "SIMILAR":
        return render_similar_stocks(state)
    return render_two_stock_comparison(state)


def _narrative_comment(
    narrative: StockAnalysisNarrative | None,
    field: str,
) -> str | None:
    return getattr(narrative, field) if narrative is not None else None


def render_stock_analysis(state: GraphState) -> str:
    """State의 검증된 수치와 출처만 사용해 최종 응답을 만든다."""
    error = state.get("stock_analysis_error")
    if error in {"INTENT_FAILED", "INVALID_IDENTITY", "INVALID_TOOL_PLAN"}:
        return STOCK_ANALYSIS_ERROR_REPLIES[error]
    if is_comparison_mode(state) and not state.get("stock_analysis_missing_slots"):
        return render_stock_comparison(state)

    identification_reply = render_stock_identification_reply(state)
    if identification_reply is not None:
        return identification_reply

    quote = state.get("stock_quote_result")
    history = state.get("stock_price_history_result")
    opinion = state.get("stock_investment_opinion_result")
    narrative = state.get("stock_analysis_narrative")
    errors = state.get("stock_tool_errors", ())

    intent = state.get("stock_analysis_intent")
    if (
        intent is not None
        and set(intent.aspects) == {"QUOTE_PRICE"}
        and quote is not None
        and not errors
    ):
        return render_stock_price(state, quote)

    lines = [f"**{_target_label(state)} 종목 분석**"]
    if narrative is not None:
        lines.extend(["", _single_line(narrative.overview)])
    if error == "PROMPT_FAILED":
        lines.extend(["", STOCK_ANALYSIS_ERROR_REPLIES[error]])

    sections: list[str] = []
    if quote is not None:
        sections.append(
            render_stock_quote(
                quote,
                _narrative_comment(narrative, "quote_comment"),
            )
        )
    if history is not None:
        sections.append(
            render_stock_history(
                history,
                _narrative_comment(narrative, "trend_comment"),
            )
        )
    if opinion is not None:
        sections.append(
            render_stock_opinion(
                opinion,
                _narrative_comment(narrative, "opinion_comment"),
            )
        )
    for section in sections:
        lines.extend(["", section])

    if errors:
        lines.extend(["", "**조회하지 못한 항목**"])
        lines.extend(_tool_error_lines(errors))
    if not sections and not errors:
        lines.extend(["", "검증된 종목 분석 결과를 받지 못했습니다."])

    caveats = narrative.caveats if narrative is not None else (FALLBACK_CAVEAT,)
    lines.extend(["", "**유의사항**"])
    lines.extend(f"- {_single_line(caveat)}" for caveat in caveats)
    return "\n".join(lines)


async def stock_analysis_render_node(
    state: GraphState,
) -> dict[str, list[AIMessage]]:
    """LLM 재호출 없이 최종 종목 분석 응답을 메시지에 추가한다."""
    reply = render_stock_analysis(state)
    # 정성 설명은 LLM이 썼으므로 최종 가드레일 판정을 받는다. 수치만 있으면 코드가 만든 답변이다.
    if state.get("stock_analysis_narrative") is not None:
        return {"messages": [AIMessage(content=reply)]}
    return {"messages": [fixed_reply(reply)]}
