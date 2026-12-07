"""그래프 상태와 요청별 런타임 컨텍스트."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, Literal, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    StrictBool,
    StrictFloat,
    StrictInt,
    field_validator,
    model_validator,
)

from app.clients.gms_responses import WebSearchResult
from app.schemas import Env, OrderApproval

# 종목코드. 숫자 6자리가 아니다 — KIS 종목마스터 4,314개 기준:
#   6자  주식·ETF·우선주. 숫자가 소진돼 2025년부터 영문이 섞인다 (0194M0 · 0001A0 · 00088K)
#   7자  ETN 369개
#   9자  신주인수권 등 5개 (J0036221D)
# 전부 대문자 영숫자. 숫자 6자리만 받으면 검색 결과에 그런 종목이 하나만 섞여도 후보 전체가
# 검증 실패로 떨어져 "종목 검색 결과를 확인하지 못했습니다" 가 난다 (2026-09-21, 삼성전자
# 검색에 ACE 삼성전자단일종목레버리지(0194M0)가 끼어서 발견). 한글·소문자·길이 밖은 여전히 거절.
SYMBOL_PATTERN = r"^[0-9A-Z]{6,9}$"

Feature = Literal[
    "general",
    "finance_education",
    "unsupported",
    "order",
    "stock_analysis",
    "portfolio",
    "insight",
    "news",
]

NewsIntentKind = Literal[
    "STOCK_NEWS",
    "MARKET_NEWS",
    "TOPIC_NEWS",
    "IMPACT_ANALYSIS",
    "UNKNOWN",
]
NewsSort = Literal["LATEST", "RELEVANCE"]
NewsKeyword = Annotated[str, Field(min_length=1)]
NewsSlot = Literal["stock", "keywords", "target"]
NewsErrorCode = Literal[
    "intent_failed",
    "search_failed",
    "invalid_search_result",
    "summary_failed",
    "impact_failed",
]


class NewsIntent(BaseModel):
    """뉴스 기능의 구조화된 사용자 의도.

    STOCK_NEWS는 특정 종목, MARKET_NEWS는 국내 주식시장 전반, TOPIC_NEWS는
    산업·정책·키워드 관련 기사 조회를 뜻한다. IMPACT_ANALYSIS는 특정 기사나
    앞선 대화의 뉴스가 종목·시장에 미칠 영향을 분석하는 요청이다. 뉴스 요청은
    맞지만 어느 유형인지 확정할 수 없으면 UNKNOWN으로 보존한다.

    종목과 검색 조건은 사용자가 밝힌 값만 기록하며 누락된 값은 후속 노드가
    확인한다. 날짜는 ISO 8601 날짜로 정규화하고 기사 수는 한 요청에서 최대
    10건으로 제한한다.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: NewsIntentKind
    origin_utterance: str = Field(min_length=1)
    stock: str | None = Field(default=None, min_length=1)
    symbol: str | None = Field(default=None, pattern=SYMBOL_PATTERN)
    keywords: tuple[NewsKeyword, ...] = ()
    date_from: date | None = None
    date_to: date | None = None
    limit: int = Field(default=3, ge=1, le=10)
    sort: NewsSort = "LATEST"

    @model_validator(mode="after")
    def validate_search_period(self) -> NewsIntent:
        """검색 시작일이 종료일보다 늦은 요청을 거부한다."""
        if self.date_from is not None and self.date_to is not None:
            if self.date_from > self.date_to:
                raise ValueError("date_from은 date_to보다 늦을 수 없습니다.")
        return self


class NewsArticle(BaseModel):
    """검증과 중복 제거를 통과한 개별 뉴스 기사."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1)
    published_at: datetime
    publisher: str = Field(min_length=1)
    url: str = Field(min_length=1)
    summary: str | None = Field(default=None, min_length=1)


class NewsFilterStats(BaseModel):
    """필터 단계에서 제외한 후보 수와 사유별 집계."""

    model_config = ConfigDict(extra="forbid")

    candidate_count: int = Field(ge=0)
    accepted_count: int = Field(ge=0)
    rejected: dict[str, int] = Field(default_factory=dict)


class NewsArticleSummary(BaseModel):
    """검증된 기사 메타데이터와 LLM 요약을 결합한 결과."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1)
    published_at: datetime
    publisher: str = Field(min_length=1)
    url: str = Field(min_length=1)
    summary: str = Field(min_length=1, max_length=600)


class NewsSummary(BaseModel):
    """뉴스 검색 결과의 구조화된 전체 요약."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    overview: str = Field(min_length=1, max_length=1_000)
    articles: tuple[NewsArticleSummary, ...] = ()


NewsImpactDirection = Literal["POSITIVE", "NEGATIVE", "MIXED", "NEUTRAL", "UNCERTAIN"]
NewsImpactConfidence = Literal["LOW", "MEDIUM"]
NewsImpactHorizon = Literal["SHORT_TERM", "MEDIUM_TERM", "UNSPECIFIED"]
NewsImpactCaveat = Annotated[str, Field(min_length=1, max_length=400)]


class NewsImpactFactor(BaseModel):
    """기사 근거가 연결된 잠재적 영향 요인."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    factor: str = Field(min_length=1, max_length=300)
    direction: NewsImpactDirection
    horizon: NewsImpactHorizon
    rationale: str = Field(min_length=1, max_length=800)
    article_numbers: tuple[PositiveInt, ...] = Field(min_length=1)


class NewsImpactAnalysis(BaseModel):
    """검증된 뉴스 요약을 근거로 한 구조화 영향 분석."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    target: str = Field(min_length=1, max_length=300)
    overall_direction: NewsImpactDirection
    confidence: NewsImpactConfidence
    summary: str = Field(min_length=1, max_length=1_000)
    factors: tuple[NewsImpactFactor, ...] = ()
    caveats: tuple[NewsImpactCaveat, ...] = Field(min_length=1)


class NewsState(TypedDict, total=False):
    """뉴스 하위 그래프가 GraphState에 추가로 기록하는 값."""

    news_intent: NewsIntent | None
    news_missing_slots: tuple[NewsSlot, ...]
    news_error: NewsErrorCode | None
    news_search_query: str
    news_search_result: WebSearchResult
    news_articles: tuple[NewsArticle, ...]
    news_filter_stats: NewsFilterStats
    news_summary: NewsSummary
    news_impact: NewsImpactAnalysis


StockAnalysisAspect = Literal["QUOTE_PRICE", "QUOTE_BASIC", "TREND", "OPINION"]
StockAnalysisPeriod = Literal["1W", "1M", "3M", "1Y"]
StockAnalysisSlot = Literal["target", "aspects", "compare_target"]
# SINGLE은 한 종목 분석, COMPARE는 두 종목 비교, SIMILAR는 기준 종목과 같은 업종 종목 조회다.
StockAnalysisMode = Literal["SINGLE", "COMPARE", "SIMILAR"]
# USER는 사용자가 말한 종목, PEER는 모델이 제안한 비슷한 종목 후보다. PEER는 검색·업종
# 확인을 통과한 것만 보여주고, 식별에 실패해도 사용자에게 되묻지 않고 버린다.
StockTargetOrigin = Literal["USER", "PEER"]
StockIdentificationStatus = Literal[
    "UNRESOLVED",
    "SEARCH_REQUIRED",
    "RESOLVED",
    "NOT_FOUND",
    "AMBIGUOUS",
    "MISMATCH",
    "SEARCH_FAILED",
    "INVALID_RESULT",
]
StockIdentitySource = Literal["USER_SYMBOL", "SEARCH_RESULT"]
StockAnalysisToolName = Literal[
    "get_stock_quote",
    "get_price_history",
    "get_investment_opinion",
]
StockToolErrorKind = Literal[
    "TOOL_ERROR",
    "INVALID_RESULT",
    "MISSING_RESULT",
    "UNEXPECTED_TOOL",
]
StockAnalysisErrorCode = Literal[
    "INTENT_FAILED",
    "INVALID_IDENTITY",
    "INVALID_TOOL_PLAN",
    "PROMPT_FAILED",
    "PEER_FAILED",
]
NonNegativeStrictInt = Annotated[StrictInt, Field(ge=0)]
StockAnalysisCaveat = Annotated[str, Field(min_length=1, max_length=400)]


class StockAnalysisIntent(BaseModel):
    """종목 분석 기능의 구조화된 사용자 의도.

    QUOTE_PRICE는 현재가 중심의 간단 조회, QUOTE_BASIC은 상세 시세와 기본정보,
    TREND는 기간별 가격 흐름, OPINION은 증권사 투자의견 조회를 뜻한다. 한 요청에서
    여러 분석 항목을 함께 요구할 수 있으므로 aspects는 단일 kind가 아닌 튜플로 보존한다.

    stock과 symbol은 사용자가 직접 밝힌 값만 기록한다. 종목명만 주어진
    요청에서 symbol을 추측하지 않으며, 실제 종목 식별은 후속 Guardrail이
    담당한다. period도 사용자가 명시한 경우에만 기록한다.

    mode가 COMPARE면 stock·symbol이 첫 번째 종목, compare_stock·compare_symbol이
    두 번째 종목이다. SIMILAR면 stock·symbol이 비슷한 종목을 찾을 기준 종목이다.
    한 번에 두 종목까지만 비교하므로 세 종목 이상이면 too_many_targets로 표시한다.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    origin_utterance: str = Field(min_length=1)
    mode: StockAnalysisMode = "SINGLE"
    stock: str | None = Field(default=None, min_length=1)
    symbol: str | None = Field(default=None, pattern=SYMBOL_PATTERN)
    compare_stock: str | None = Field(default=None, min_length=1)
    compare_symbol: str | None = Field(default=None, pattern=SYMBOL_PATTERN)
    too_many_targets: bool = False
    aspects: tuple[StockAnalysisAspect, ...] = ()
    period: StockAnalysisPeriod | None = None

    @model_validator(mode="after")
    def validate_unique_aspects(self) -> StockAnalysisIntent:
        """같은 분석 항목을 중복 요청으로 보존하지 않는다."""
        if len(self.aspects) != len(set(self.aspects)):
            raise ValueError("aspects에는 같은 분석 항목을 중복할 수 없습니다.")
        return self


class StockSearchCandidate(BaseModel):
    """search_stock이 반환한 검증된 종목 후보."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    symbol: str = Field(pattern=SYMBOL_PATTERN)
    name: str = Field(min_length=1)
    market: str | None = Field(default=None, min_length=1)


class ResolvedStock(BaseModel):
    """사용자 입력 또는 종목 검색 결과로 출처가 확인된 분석 대상."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    symbol: str = Field(pattern=SYMBOL_PATTERN)
    name: str | None = Field(default=None, min_length=1)
    market: str | None = Field(default=None, min_length=1)
    source: StockIdentitySource


class StockQuoteResult(BaseModel):
    """get_stock_quote가 반환한 검증된 시세·기본정보."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, populate_by_name=True)

    symbol: str = Field(pattern=SYMBOL_PATTERN)
    name: str = Field(min_length=1)
    market: str | None = Field(default=None, min_length=1)
    sector: str | None = Field(default=None, min_length=1)
    price: StrictInt
    change: StrictInt
    change_rate: StrictFloat = Field(alias="changeRate")
    open: StrictInt
    high: StrictInt
    low: StrictInt
    prev_close: StrictInt = Field(alias="prevClose")
    volume: StrictInt
    tick_size: StrictInt = Field(alias="tickSize")
    upper_limit: StrictInt = Field(alias="upperLimit")
    lower_limit: StrictInt = Field(alias="lowerLimit")
    per: StrictFloat
    pbr: StrictFloat
    eps: StrictInt
    bps: StrictInt
    high_52w: StrictInt = Field(alias="high52w")
    low_52w: StrictInt = Field(alias="low52w")
    market_cap: StrictInt = Field(alias="marketCap")
    shares_outstanding: StrictInt = Field(alias="sharesOutstanding")
    is_halted: StrictBool = Field(alias="isHalted")
    is_admin_issue: StrictBool = Field(alias="isAdminIssue")
    # 장 마감 후에도 MCP 가 종가를 준다 (2026-09-21). False 면 price 는 직전 거래일 종가.
    # extra="forbid" 라 MCP 가 필드를 추가하면 여기도 같이 추가해야 한다 — 안 그러면 응답 전체가
    # 검증 실패로 떨어져 "조회 결과 형식을 확인하지 못했습니다" 가 난다.
    market_open: StrictBool | None = Field(default=None, alias="marketOpen")
    as_of: datetime = Field(alias="asOf")

    @field_validator("as_of")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("asOf에는 시간대가 필요합니다.")
        return value


class StockPriceHistoryResult(BaseModel):
    """get_price_history가 반환한 서버 계산 기반 기간 추세."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, populate_by_name=True)

    symbol: str = Field(pattern=SYMBOL_PATTERN)
    name: str = Field(min_length=1)
    period: StockAnalysisPeriod
    data_points: NonNegativeStrictInt = Field(alias="dataPoints")
    date_from: date | None = Field(default=None, alias="from")
    date_to: date | None = Field(default=None, alias="to")
    start_price: StrictInt | None = Field(default=None, alias="startPrice")
    end_price: StrictInt | None = Field(default=None, alias="endPrice")
    change: StrictInt | None = None
    change_rate: StrictFloat | None = Field(default=None, alias="changeRate")
    high: StrictInt | None = None
    high_date: date | None = Field(default=None, alias="highDate")
    low: StrictInt | None = None
    low_date: date | None = Field(default=None, alias="lowDate")
    avg_volume: StrictInt | None = Field(default=None, alias="avgVolume")
    volume_trend: Literal["증가", "감소", "보합"] | None = Field(
        default=None,
        alias="volumeTrend",
    )
    trend: Literal["상승", "하락", "보합"] | None = None
    volatility: StrictFloat | None = None

    @model_validator(mode="after")
    def require_summary_for_non_empty_history(self) -> StockPriceHistoryResult:
        summary_values = (
            self.date_from,
            self.date_to,
            self.start_price,
            self.end_price,
            self.change,
            self.change_rate,
            self.high,
            self.high_date,
            self.low,
            self.low_date,
            self.avg_volume,
            self.volume_trend,
            self.trend,
            self.volatility,
        )
        if self.data_points > 0 and any(value is None for value in summary_values):
            raise ValueError("기간 시세가 있으면 모든 요약 필드가 필요합니다.")
        if self.data_points == 0 and any(value is not None for value in summary_values):
            raise ValueError("기간 시세가 없으면 요약 필드를 포함할 수 없습니다.")
        return self


class StockBrokerOpinion(BaseModel):
    """증권사명과 날짜가 확인된 개별 투자의견."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, populate_by_name=True)

    date: date
    brokerage: str = Field(min_length=1)
    opinion: str = Field(min_length=1)
    opinion_label: str = Field(alias="opinionLabel", min_length=1)
    prev_opinion: str | None = Field(default=None, alias="prevOpinion", min_length=1)
    target_price: StrictInt = Field(alias="targetPrice")
    gap_rate: StrictFloat = Field(alias="gapRate")


class StockInvestmentOpinionResult(BaseModel):
    """get_investment_opinion이 반환한 출처 있는 투자의견 집계."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, populate_by_name=True)

    symbol: str = Field(pattern=SYMBOL_PATTERN)
    name: str = Field(min_length=1)
    current_price: StrictInt = Field(alias="currentPrice")
    opinion_count: NonNegativeStrictInt = Field(alias="opinionCount")
    returned: NonNegativeStrictInt
    consensus: dict[str, NonNegativeStrictInt]
    opinions: tuple[StockBrokerOpinion, ...]
    as_of: datetime = Field(alias="asOf")

    @field_validator("as_of")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("asOf에는 시간대가 필요합니다.")
        return value

    @model_validator(mode="after")
    def validate_counts(self) -> StockInvestmentOpinionResult:
        if self.returned != len(self.opinions):
            raise ValueError("returned는 opinions 항목 수와 같아야 합니다.")
        if self.opinion_count < self.returned:
            raise ValueError("opinionCount는 returned보다 작을 수 없습니다.")
        return self


class StockToolError(BaseModel):
    """개별 종목 분석 Tool의 실패 또는 계약 위반."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    tool: str = Field(min_length=1)
    kind: StockToolErrorKind
    code: str | None = Field(default=None, min_length=1)
    message: str = Field(min_length=1)
    retryable: StrictBool = False


class StockAnalysisNarrative(BaseModel):
    """검증된 Tool 결과만 근거로 생성한 종목 분석의 정성 설명."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    overview: str = Field(min_length=1, max_length=800)
    quote_comment: str | None = Field(default=None, min_length=1, max_length=500)
    trend_comment: str | None = Field(default=None, min_length=1, max_length=500)
    opinion_comment: str | None = Field(default=None, min_length=1, max_length=500)
    caveats: tuple[StockAnalysisCaveat, ...] = Field(min_length=1, max_length=5)


class StockComparisonTarget(BaseModel):
    """비교·비슷한 종목 조회에서 식별하는 종목 하나.

    한 종목 분석은 식별 값을 State 키에 나눠 두지만, 여기서는 종목이 여럿이라 종목마다
    검색 요청(search_call_id)과 검색 후보, 확정 결과를 한곳에 묶는다. 종목명만 있든
    코드만 있든 항상 search_stock으로 확인해 종목명과 시장까지 채운다.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    origin: StockTargetOrigin
    stock: str | None = Field(default=None, min_length=1)
    symbol: str | None = Field(default=None, pattern=SYMBOL_PATTERN)
    status: StockIdentificationStatus = "SEARCH_REQUIRED"
    search_call_id: str | None = Field(default=None, min_length=1)
    candidates: tuple[StockSearchCandidate, ...] = ()
    resolved: ResolvedStock | None = None
    error: str | None = None

    @model_validator(mode="after")
    def require_identifier(self) -> StockComparisonTarget:
        if self.stock is None and self.symbol is None:
            raise ValueError("비교 대상에는 종목명이나 종목코드가 필요합니다.")
        return self


class StockComparisonEntry(BaseModel):
    """확정된 종목 하나의 검증된 조회 결과와 조회 실패 내역."""

    model_config = ConfigDict(extra="forbid")

    origin: StockTargetOrigin
    stock: ResolvedStock
    quote: StockQuoteResult | None = None
    history: StockPriceHistoryResult | None = None
    opinion: StockInvestmentOpinionResult | None = None
    errors: tuple[StockToolError, ...] = ()


class StockAnalysisState(TypedDict, total=False):
    """종목 분석 하위 그래프가 GraphState에 추가로 기록하는 값.

    stock_comparison_*와 stock_peer_candidate_names는 COMPARE·SIMILAR 모드에서만 쓴다.
    stock_peer_candidate_names가 None이면 아직 비슷한 종목 후보를 만들지 않은 상태다.
    """

    stock_analysis_intent: StockAnalysisIntent | None
    stock_analysis_missing_slots: tuple[StockAnalysisSlot, ...]
    stock_identification_status: StockIdentificationStatus
    stock_search_candidates: tuple[StockSearchCandidate, ...]
    resolved_stock: ResolvedStock | None
    stock_identification_error: str | None
    stock_analysis_error: StockAnalysisErrorCode | None
    stock_quote_result: StockQuoteResult | None
    stock_price_history_result: StockPriceHistoryResult | None
    stock_investment_opinion_result: StockInvestmentOpinionResult | None
    stock_tool_errors: tuple[StockToolError, ...]
    stock_analysis_narrative: StockAnalysisNarrative | None
    stock_comparison_targets: tuple[StockComparisonTarget, ...]
    stock_comparison_entries: tuple[StockComparisonEntry, ...]
    stock_peer_candidate_names: tuple[str, ...] | None


PortfolioIntentKind = Literal["BALANCE", "HOLDINGS", "ANALYSIS", "UNKNOWN"]
PortfolioErrorCode = Literal[
    "INTENT_FAILED",
    "TOOL_REQUIRED",
    "TOOL_MISMATCH",
    "TOOL_FAILED",
    "NARRATIVE_FAILED",
]
PortfolioBand = Literal["LOW", "MODERATE", "HIGH"]
PortfolioResultDirection = Literal["PROFIT", "LOSS", "FLAT"]
PortfolioSpread = Literal["ALL_PROFIT", "ALL_LOSS", "MIXED", "NONE"]
PortfolioCaveat = Annotated[str, Field(min_length=1, max_length=300)]


class PortfolioIntent(BaseModel):
    """포트폴리오 기능의 구조화된 사용자 의도.

    BALANCE는 현금과 계좌 총액 조회, HOLDINGS는 전체 또는 특정 보유 종목
    조회, ANALYSIS는 비중과 손익 집계를 뜻한다. 어느 요청에도 명확히
    해당하지 않는 경우는 UNKNOWN으로 보존한다.

    stock과 symbol은 사용자가 특정 보유 종목을 지목한 경우에만 채운다.
    전체 보유 내역과 계좌 요약·분석 요청에서는 둘 다 생략할 수 있다.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: PortfolioIntentKind
    origin_utterance: str = Field(min_length=1)
    stock: str | None = Field(default=None, min_length=1)
    symbol: str | None = Field(default=None, min_length=1)


class PortfolioSignals(BaseModel):
    """집계 결과에서 코드가 뽑은 구성 신호.

    정성 설명 모델에는 이 라벨만 넘기고 금액·비중·수익률은 넘기지 않는다. 모델이
    수치를 다시 쓰거나 계산할 입력 자체를 주지 않기 위해서다.

    각 값은 MCP가 이미 계산한 수치 하나를 임계값과 비교하거나 개수를 센 결과이며,
    비중·손익·수익률을 더하거나 빼서 만든 값은 없다.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    position_count_band: PortfolioBand
    top_weight_band: PortfolioBand
    heavy_position_band: PortfolioBand
    cash_band: PortfolioBand
    overall_result: PortfolioResultDirection
    spread: PortfolioSpread
    top_weight_name: str | None = Field(default=None, min_length=1)
    top_gainer_name: str | None = Field(default=None, min_length=1)
    top_loser_name: str | None = Field(default=None, min_length=1)


class PortfolioNarrative(BaseModel):
    """검증된 집계 신호만 근거로 생성한 포트폴리오 구성의 정성 설명."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    overview: str = Field(min_length=1, max_length=500)
    concentration_comment: str | None = Field(default=None, min_length=1, max_length=300)
    cash_comment: str | None = Field(default=None, min_length=1, max_length=300)
    performance_comment: str | None = Field(default=None, min_length=1, max_length=300)
    caveats: tuple[PortfolioCaveat, ...] = Field(min_length=1, max_length=3)


class PortfolioState(TypedDict, total=False):
    """포트폴리오 하위 그래프가 GraphState에 추가로 기록하는 값.

    portfolio_error는 Intent 추출 실패와 Tool 결과 검증 실패를 사용자 문구와
    분리해 보존한다. 체크포인터에 남은 이전 턴의 값은 Guardrail 진입에서 지운다.
    """

    portfolio_intent: PortfolioIntent | None
    portfolio_error: PortfolioErrorCode | None
    portfolio_figures: str | None
    portfolio_signals: PortfolioSignals | None
    portfolio_narrative: PortfolioNarrative | None


OrderIntentKind = Literal[
    "CREATE",
    "HISTORY",
    "ORDERABLE",
    "CANCEL",
    "MODIFY",
    "UNKNOWN",
]
OrderSide = Literal["BUY", "SELL"]
OrderType = Literal["LIMIT", "MARKET"]
OrderQuantity = PositiveInt | Literal["ALL"]
OrderHistoryStatus = Literal["ALL", "FILLED", "PENDING"]
OrderSlot = Literal["stock", "side", "quantity", "order_type", "price"]


class OrderIntent(BaseModel):
    """주문 기능에서 여러 턴에 걸쳐 채워 가는 구조화된 사용자 의도.

    CREATE는 승인안 생성, HISTORY는 체결·미체결 조회, ORDERABLE은 주문 가능
    수량 조회를 뜻한다. CANCEL과 MODIFY는 지원하지 않는 요청을 실행 가능한
    주문으로 오인하지 않도록 별도로 보존한다.

    주문 생성 필드는 일부만 채워진 상태도 허용한다. 필수 슬롯 확인과 업무 규칙
    검증은 후속 노드가 담당하며, 사용자가 말한 전량은 수량을 임의 계산하지 않고
    ``ALL``로 유지한다.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: OrderIntentKind
    origin_utterance: str = Field(min_length=1)
    stock: str | None = Field(default=None, min_length=1)
    # 모델이 종목명을 코드 자리에 넣으면 다른 종목을 주문할 수 있으므로 형식을 고정한다.
    symbol: str | None = Field(default=None, pattern=SYMBOL_PATTERN)
    side: OrderSide | None = None
    quantity: OrderQuantity | None = None
    order_type: OrderType | None = None
    price: PositiveInt | None = None
    history_days: PositiveInt | None = None
    history_status: OrderHistoryStatus | None = None


class OrderState(TypedDict, total=False):
    """주문 하위 그래프가 GraphState에 추가로 기록하는 값.

    종목 식별 값은 종목 분석과 같은 모델을 쓰되 상태 키는 분리한다. 한 대화에서
    두 기능을 오갈 때 이전 기능이 확정한 종목이 다음 주문에 새어 들지 않게 한다.
    """

    order_intent: OrderIntent | None
    order_missing_slots: tuple[OrderSlot, ...]
    order_identification_status: StockIdentificationStatus
    order_search_candidates: tuple[StockSearchCandidate, ...]
    order_resolved_stock: ResolvedStock | None
    order_identification_error: str | None


@dataclass(frozen=True)
class RequestContext:
    """한 번의 그래프 실행에만 유효한 MCP 호출 컨텍스트.

    체크포인트에 저장되는 state와 분리해 이전 사용자 정보가 다음 요청에
    섞이지 않도록 한다.
    """

    user_id: str
    env: Env
    trace_id: str


class GraphState(OrderState, PortfolioState, StockAnalysisState, NewsState, total=False):
    """노드 간에 공유되는 상태.

    messages는 add_messages 리듀서로 누적된다. 지금은 도구가 없지만,
    이후 ReAct 루프에서 도구 호출/결과가 이 리스트에 쌓이는 것을 전제로 한다.
    iteration은 루프가 폭주해 크레딧을 소진하는 것을 막기 위한 카운터다.

    user_id / env / trace_id 는 RequestContext에 두어 LLM과 체크포인트에서
    숨긴다. approval은 create_order_draft의 정상 응답을 프론트 계약으로
    전달하기 위한 값이다.
    """

    messages: Annotated[list[AnyMessage], add_messages]
    iteration: int
    route: Feature
    approval: OrderApproval | None
