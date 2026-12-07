/**
 * 랜딩과 채팅 화면이 함께 쓰는 예시 질문.
 *
 * <p>같은 목록이 네 파일에 따로 박혀 있다가 서로 다르게 고쳐져 어긋났다.
 * 여기 한 곳만 바꾸면 랜딩(데스크톱·모바일)과 채팅 추천 질문(데스크톱·모바일)이
 * 같이 따라온다.</p>
 */

/** 예시에 쓰는 삼성전자 1주 가격. 실제 시세가 아니라 화면 설명용 고정값이다. */
export const SAMSUNG_UNIT_PRICE = 375_000;

/** 예시 주문 수량 */
export const DEMO_ORDER_QTY = 5;

/**
 * 예시 주문의 예상 금액. 단가 × 수량으로 계산한다.
 *
 * <p>손으로 적으면 단가를 바꿀 때 금액을 같이 고치는 걸 잊어 서로 어긋난다.
 * 실제로 그렇게 어긋난 값(1,375,000)이 있었다.</p>
 */
export const DEMO_ORDER_AMOUNT = SAMSUNG_UNIT_PRICE * DEMO_ORDER_QTY;

export const formatWon = (value: number) => `${value.toLocaleString("ko-KR")}원`;

export interface ExampleQuestion {
  /** 사용자가 입력창에 넣을 문장 */
  question: string;
  category: "차트" | "포트폴리오" | "시장" | "주문";
  /** 답변 미리보기 제목 */
  title: string;
  /** 답변 미리보기 본문 */
  description: string;
}

export const EXAMPLE_QUESTIONS: readonly ExampleQuestion[] = [
  {
    question: "삼성전자 시장동향 분석해줘",
    category: "차트",
    title: "삼성전자의 흐름을 살펴봤어요",
    description:
      "최근 가격 흐름과 거래량을 함께 확인하고, 투자 판단에 필요한 정보를 살펴보세요.",
  },
  {
    question: "내 포트폴리오 알려줘",
    category: "포트폴리오",
    title: "내 투자를 한눈에 확인해요",
    description:
      "계좌 연결 후 보유 종목의 비중과 분산 정도를 바탕으로 포트폴리오를 확인할 수 있어요.",
  },
  {
    question: "오늘 국내 시장 분위기 어때?",
    category: "시장",
    title: "오늘 시장은 이렇게 움직이고 있어요",
    description: "반도체와 자동차 업종 중심으로 매수세가 이어지고 있어요.",
  },
  {
    question: `삼성전자 ${DEMO_ORDER_QTY}주 시장가로 매수 준비해줘`,
    category: "주문",
    title: "주문 전에 내용을 먼저 확인해요",
    description: `삼성전자 · ${DEMO_ORDER_QTY}주 매수 · 예상 ${formatWon(DEMO_ORDER_AMOUNT)}. 실제 주문은 최종 확인 후에만 진행돼요.`,
  },
];

/**
 * "시장" 예시의 위치. 랜딩이 이 항목에만 지수 줄을 덧붙여 그린다.
 *
 * <p>배열 순서를 바꿔도 index 를 손으로 따라 고칠 필요가 없도록 category 로 찾는다.</p>
 */
export const MARKET_EXAMPLE_INDEX = EXAMPLE_QUESTIONS.findIndex(
  (example) => example.category === "시장",
);

/** 채팅 추천 질문·서랍의 "오늘의 시장" 카드가 쓰는 질문 문장 */
export const MARKET_QUESTION = EXAMPLE_QUESTIONS[MARKET_EXAMPLE_INDEX].question;

export interface MarketQuestion {
  /** 목록에 보이는 짧은 이름 */
  label: string;
  /** 입력창에 들어갈 문장 */
  question: string;
  /** 무엇을 받아볼 수 있는지 한 줄 설명 */
  hint: string;
}

/**
 * "오늘의 시장"에서 고를 수 있는 질문.
 *
 * <p>AI 가 실제로 쓸 수 있는 도구(지수·등락률·뉴스)에 맞춰 골랐다. 도구가 없는
 * 질문을 넣으면 답을 못 만들고 시간만 쓴다.</p>
 *
 * <p>모두 사실을 묻는다. 무엇을 사고팔지 묻는 문장은 두지 않는다 — 그 판단은
 * 자격을 갖춘 곳의 몫이고, AI 프롬프트도 권유를 막고 있다.</p>
 *
 * <p>오른 종목과 내린 종목을 함께 둔다. 오른 쪽만 있으면 목록이 "살 만한 종목"처럼
 * 읽힌다. 둘 다 움직임이 큰 종목일 뿐이다.</p>
 */
export const MARKET_QUESTIONS: readonly MarketQuestion[] = [
  {
    label: "오늘 시장 분위기",
    question: MARKET_QUESTION,
    hint: "지수와 업종 흐름을 한 번에 정리해요",
  },
  {
    label: "코스피·코스닥 지수",
    question: "코스피와 코스닥 지수 알려줘",
    hint: "지금 지수와 전일 대비 등락을 확인해요",
  },
  {
    label: "많이 오른 종목",
    question: "오늘 많이 오른 종목 알려줘",
    hint: "등락률 상위 종목을 확인해요",
  },
  {
    label: "많이 내린 종목",
    question: "오늘 많이 내린 종목 알려줘",
    hint: "등락률 하위 종목을 확인해요",
  },
  {
    label: "시장 뉴스",
    question: "오늘 시장 주요 뉴스 정리해줘",
    hint: "최근 뉴스를 모아서 정리해요",
  },
];

/** 채팅 화면의 추천 질문 줄. 문장만 뽑아 쓴다. */
export const SUGGESTED_QUESTIONS: readonly string[] = EXAMPLE_QUESTIONS.map(
  (example) => example.question,
);
