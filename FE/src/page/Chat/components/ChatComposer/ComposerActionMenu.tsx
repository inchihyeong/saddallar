import { Plus } from "lucide-react";
import {
  useEffect,
  useId,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import { getAccountBalance, type BalancePosition } from "../../../../api/accountApi";
import { MARKET_QUESTIONS } from "../../../../data/exampleQuestions";
import { ApiError } from "../../../../api/apiClient";
import style from "./ComposerActionMenu.module.css";

type MenuView =
  | "menu"
  | "holdings"
  | "compare"
  | "order"
  | "market";
type OrderSide = "BUY" | "SELL";
type OrderType = "MARKET" | "LIMIT";
type HoldingsState = "idle" | "loading" | "ready" | "disconnected" | "error";
/**
 * 고른 종목으로 무엇을 물어볼지.
 *
 * <p>사실을 묻는 것만 둔다. 사고팔지, 계속 들고 갈지 같은 판단은 자격을 갖춘
 * 곳만 할 수 있고, 이 서비스의 AI 프롬프트도 그런 권유를 막고 있다.</p>
 *
 * <p>투자의견도 같은 원칙이다. 서비스의 판단이 아니라 증권사가 낸 의견을 출처와
 * 함께 전하는 것이고, AI 도 "증권사 의견"임을 밝히도록 묶여 있다.</p>
 */
type HoldingIntent = "STATUS" | "TREND" | "NEWS" | "OPINION";
/** 두 종목을 나란히 볼지, 한 종목과 비슷한 종목을 찾을지. */
type CompareMode = "PAIR" | "SIMILAR";
type PanelPlacement = "below" | "above";

const ACCOUNT_NOT_FOUND_STATUS = 404;
/** 종목코드는 여섯 자리 숫자다. 이보다 짧게 치는 실수가 잦다. */
const SYMBOL_PATTERN = /^\d{6}$/;
/** 이름·코드에 쓰일 수 있는 글자. 이모지나 기호만 남은 입력을 거른다. */
const NAME_PATTERN = /[가-힣a-zA-Z0-9]/;
const PANEL_GAP = 14;
const PANEL_ESTIMATED_HEIGHT = 330;
/**
 * 서버가 막는 1 회 주문 금액. 넘으면 수락 단계에서 거절된다.
 *
 * <p>서버 설정(ORDER_MAX_AMOUNT)을 여기 옮겨 적은 값이라 서로 어긋날 수 있다.
 * 그래서 막지 않고 알려만 준다. 서버가 한도를 올렸는데 이 값이 그대로여도
 * 사용자가 주문을 못 내는 일은 없다.</p>
 */
const ORDER_AMOUNT_LIMIT = 1_000_000;

interface ComposerActionMenuProps {
  value: string;
  onChange: (value: string) => void;
  disabled: boolean;
  triggerClassName: string;
  maxLength?: number;
}

const HOLDING_INTENTS: { value: HoldingIntent; label: string }[] = [
  { value: "STATUS", label: "현황" },
  { value: "TREND", label: "가격 추세" },
  { value: "NEWS", label: "뉴스" },
  // "증권사 의견"은 모바일에서 네 칸에 들어가지 않아 짧게 쓴다.
  { value: "OPINION", label: "투자의견" },
];

/**
 * 고른 보유종목을 질문 문장으로 옮긴다.
 *
 * <p>확인할 수 있는 사실만 묻는다. 사고팔지를 묻는 문장은 두지 않는다 —
 * 투자 판단을 권하는 일은 자격을 갖춘 곳의 몫이고, AI 프롬프트도 이를 막고 있다.</p>
 *
 * <p>현황은 계좌에서 답하도록 "내 보유종목"·"평가금액과 손익"이라고 묻는다. "현재가"를
 * 넣으면 AI 가 종목 시세 조회로 보내는데, 그쪽은 숫자를 새로 계산하지 않아 손익이
 * 빠진다. 계좌 조회는 수량·평균단가·현재가·평가손익을 증권사 값 그대로 보여 준다.
 * 같은 이유로 수량·평균단가도 문장에 넣지 않는다 — 계좌 값과 어긋날 수 있다.</p>
 */
const holdingQuestion = (holding: BalancePosition, intent: HoldingIntent): string => {
  const stock = `${holding.name}(${holding.symbol})`;

  switch (intent) {
    case "TREND":
      return `${stock}의 최근 가격 흐름을 알려줘`;
    case "NEWS":
      return `${stock} 관련 최근 뉴스를 정리해줘`;
    case "OPINION":
      return `${stock} 증권사 투자의견 알려줘`;
    case "STATUS":
      return `내 보유종목 중 ${stock}의 평가금액과 손익을 알려줘`;
  }
};

/**
 * 종목명을 견줄 때 쓰는 형태. 띄어쓰기와 대소문자를 없앤다.
 *
 * <p>"sk 하이닉스"와 "SK하이닉스"는 같은 종목이지만, AI 쪽 종목 검색은 글자가 똑같아야
 * 확정한다. 보유 목록과 견줄 때만 쓰고, 문장에는 계좌에 적힌 이름을 그대로 넣는다.</p>
 */
const compactStockName = (value: string) => value.replace(/\s+/g, "").toLowerCase();

/**
 * 종목 입력이 형태에 맞는지. 맞으면 null, 아니면 알려 줄 말.
 *
 * <p>그 종목이 정말 있는지는 AI 가 찾아봐야 안다. 여기서는 오타로 보이는 것만
 * 거른다.</p>
 */
const stockInputError = (name: string): string | null => {
  if (/^\d+$/.test(name) && !SYMBOL_PATTERN.test(name)) {
    return "종목코드는 여섯 자리 숫자예요. 이름으로 입력해도 괜찮아요.";
  }
  if (!NAME_PATTERN.test(name) || name.length < 2) {
    return "종목 이름이나 여섯 자리 종목코드를 입력해 주세요.";
  }
  return null;
};

/**
 * 마지막 글자에 받침이 있는지. 뒤에 붙일 조사를 고르는 데 쓴다.
 *
 * <p>한글은 글자에서 바로 알 수 있고, 숫자는 읽는 소리를 따른다(0 영, 1 일, 3 삼,
 * 6 육, 7 칠, 8 팔에 받침이 있다) — 종목코드를 그대로 넣는 경우다. 알파벳은 읽는
 * 법이 갈려 받침이 없는 쪽으로 둔다.</p>
 */
const hasFinalConsonant = (word: string): boolean => {
  const last = word.slice(-1);
  const code = last.charCodeAt(0);

  if (code >= 0xac00 && code <= 0xd7a3) {
    return (code - 0xac00) % 28 !== 0;
  }
  if (/\d/.test(last)) {
    return "013678".includes(last);
  }
  return false;
};

/**
 * 두 종목을 비교해 달라는 문장을 만든다.
 *
 * <p>무엇이 더 나은지는 묻지 않는다. 그 판단은 자격을 갖춘 곳의 몫이고, AI
 * 프롬프트도 권유를 막고 있다. 여기서는 나란히 놓고 보여 달라고만 한다.</p>
 */
const compareQuestion = (left: string, right: string): string =>
  `${left}${hasFinalConsonant(left) ? "과" : "와"} ` +
  `${right}${hasFinalConsonant(right) ? "을" : "를"} 비교해줘`;

/**
 * 한 종목과 비슷한 종목을 찾아 달라는 문장을 만든다.
 *
 * <p>AI 가 후보 이름을 내면 코드가 검색하고 시세를 조회해 같은 업종으로 확인된 것만
 * 보여 준다. 지어낸 종목은 나오지 않는다. 살 만한 종목이 아니라 같은 업종의 다른
 * 종목을 보여 줄 뿐이다.</p>
 */
const similarQuestion = (name: string): string =>
  `${name}${hasFinalConsonant(name) ? "과" : "와"} 비슷한 종목 알려줘`;

const joinDraft = (current: string, addition: string, maxLength?: number) => {
  const next = current.trim() === "" ? addition : `${current.trim()} ${addition}`;
  return maxLength === undefined ? next : next.slice(0, maxLength);
};

export default function ComposerActionMenu({
  value,
  onChange,
  disabled,
  triggerClassName,
  maxLength,
}: ComposerActionMenuProps) {
  const panelId = useId();
  const rootRef = useRef<HTMLDivElement>(null);
  const orderInputRef = useRef<HTMLInputElement>(null);
  const compareInputRef = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [placement, setPlacement] = useState<PanelPlacement>("below");
  const [view, setView] = useState<MenuView>("menu");
  const [holdingsState, setHoldingsState] = useState<HoldingsState>("idle");
  const [holdings, setHoldings] = useState<BalancePosition[]>([]);
  const [holdingsError, setHoldingsError] = useState("");
  /** 목록을 마지막으로 받아 온 시각. 언제 기준인지 알려 주려고 들고 있는다. */
  const [holdingsLoadedAt, setHoldingsLoadedAt] = useState<Date | null>(null);
  /** 주문에 쓸 수 있는 현금. 매수 금액이 이보다 크면 증권사가 거절한다. */
  const [orderableCash, setOrderableCash] = useState<number | null>(null);
  const [holdingIntent, setHoldingIntent] = useState<HoldingIntent>("STATUS");
  const [orderStock, setOrderStock] = useState("");
  const [side, setSide] = useState<OrderSide>("BUY");
  const [quantity, setQuantity] = useState("1");
  const [orderType, setOrderType] = useState<OrderType>("MARKET");
  const [price, setPrice] = useState("");
  const [compareMode, setCompareMode] = useState<CompareMode>("PAIR");
  const [compareLeft, setCompareLeft] = useState("");
  const [compareRight, setCompareRight] = useState("");
  /** 매도할 때 보유 전량을 팔지. 수량은 서버가 매도 가능 수량으로 정한다. */
  const [fullSell, setFullSell] = useState(false);
  const [error, setError] = useState("");
  /** 방금 이 메뉴로 넣은 문장. 이어서 또 고르면 뒤에 붙이지 않고 이 부분만 바꾼다. */
  const lastAdditionRef = useRef("");
  const panelRef = useRef<HTMLElement>(null);

  const close = () => {
    setOpen(false);
    setView("menu");
    setError("");
  };

  useEffect(() => {
    if (!open) return;

    const handlePointerDown = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) close();
    };
    const handleKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") close();
    };

    document.addEventListener("pointerdown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    if (view === "order") orderInputRef.current?.focus();
    if (view === "compare") compareInputRef.current?.focus();
  }, [open, view]);

  /*
   * 패널 높이는 화면마다 다르다 — 메뉴는 짧고 지정가 주문 폼은 길다.
   * 실제 높이를 재서 아래에 안 들어가면 위로 올린다. 모바일에서 키보드가
   * 올라와 창이 줄어드는 경우도 같은 방식으로 따라간다.
   */
  useEffect(() => {
    const panel = panelRef.current;
    if (!open || panel === null) {
      return;
    }

    const fit = () => {
      const trigger = rootRef.current?.getBoundingClientRect();
      if (trigger === undefined) {
        return;
      }

      /*
       * 좁은 화면에서는 패널이 화면 아래에 붙는다(position: fixed). 이때는 입력줄
       * 높이를 CSS 에 적어 둔 값으로 짐작하지 않고, 버튼 위치에서 직접 잰다.
       * 탭바·키보드·안전영역에 따라 입력줄 높이가 달라져 겹치기 때문이다.
       */
      if (getComputedStyle(panel).position === "fixed") {
        panel.style.bottom = `${window.innerHeight - trigger.top + PANEL_GAP}px`;
        panel.style.maxHeight = `${Math.max(trigger.top - PANEL_GAP * 2, 200)}px`;
        return;
      }

      // 좁은 화면에서 넓은 화면으로 바뀌면(창 크기 조절, 휴대폰 가로 회전) 위에서 넣은
      // bottom 이 남아 CSS 의 top 과 함께 걸린다. 그러면 패널 높이가 0 으로 접혀 안 보인다.
      panel.style.bottom = "";

      const height = panel.getBoundingClientRect().height;
      const below = window.innerHeight - trigger.bottom - PANEL_GAP;
      const above = trigger.top - PANEL_GAP;
      const next = below >= height || above < height ? "below" : "above";

      setPlacement(next);
      // 어느 쪽에도 다 들어가지 않으면 그만큼만 쓰고 안에서 스크롤한다.
      // 이 처리가 없으면 화면이 낮을 때 패널 아래쪽이 잘려 버튼이 안 보인다.
      panel.style.maxHeight = `${Math.max(next === "below" ? below : above, 200)}px`;
    };

    fit();
    const observer = new ResizeObserver(fit);
    observer.observe(panel);
    window.addEventListener("resize", fit);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", fit);
    };
  }, [open, view, orderType]);

  const loadHoldings = async () => {
    if (holdingsState === "loading") return;

    // 이미 받아 둔 목록이 있으면 지우지 않는다. 갱신하는 동안 화면이 비지 않게 한다.
    setHoldingsState("loading");
    setHoldingsError("");
    try {
      const balance = await getAccountBalance();
      setHoldings(balance.positions);
      setOrderableCash(balance.summary.cash);
      setHoldingsLoadedAt(new Date());
      setHoldingsState("ready");
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === ACCOUNT_NOT_FOUND_STATUS) {
        setHoldingsState("disconnected");
        return;
      }
      setHoldingsError(
        caught instanceof ApiError
          ? caught.message
          : "보유종목을 불러오지 못했어요.",
      );
      setHoldingsState("error");
    }
  };

  // 체결이 일어나면 수량이 바뀐다. 열 때마다 새로 받아 오래된 값을 보여 주지 않는다.
  const openHoldings = () => {
    setView("holdings");
    setError("");
    void loadHoldings();
  };

  const addDraft = (addition: string) => {
    const previous = lastAdditionRef.current;
    // 실수로 두 번 고르면 문장이 쌓여 한 질문에 두 요청이 섞인다. 마지막 것만 바꾼다.
    const base =
      previous !== "" && value.trimEnd().endsWith(previous)
        ? value.trimEnd().slice(0, -previous.length)
        : value;

    lastAdditionRef.current = addition;
    onChange(joinDraft(base, addition, maxLength));
    close();
  };

  const addHolding = (holding: BalancePosition) => {
    addDraft(holdingQuestion(holding, holdingIntent));
  };

  /**
   * 고른 종목으로 주문 폼을 연다.
   *
   * <p>이름만 채우고 매수·매도는 건드리지 않는다. 보유 종목이라고 파는 쪽을
   * 미리 골라 주면 그쪽으로 미는 셈이 된다.</p>
   */
  const openOrderWith = (holding: BalancePosition) => {
    setOrderStock(holding.name);
    setQuantity("1");
    setPrice("");
    setFullSell(false);
    setError("");
    setView("order");
  };

  const addOrder = () => {
    const name = orderStock.trim();

    if (!name) {
      setError("주문할 종목을 입력해 주세요.");
      return;
    }
    const invalidName = stockInputError(name);
    if (invalidName !== null) {
      setError(invalidName);
      return;
    }
    // 전량이면 수량은 서버가 정한다. 칸에 남은 값은 보지 않는다.
    if (!sellsAll && (!Number.isInteger(parsedQuantity) || parsedQuantity < 1)) {
      setError("수량은 1 이상의 정수로 입력해 주세요.");
      return;
    }
    if (orderType === "LIMIT" && (!Number.isInteger(parsedPrice) || parsedPrice < 1)) {
      setError("지정가 주문 가격을 입력해 주세요.");
      return;
    }
    // 보유 수량보다 많이 팔 수는 없다. 여기서 막으면 증권사까지 가지 않는다.
    if (
      side === "SELL" &&
      !sellsAll &&
      matchedHolding !== null &&
      parsedQuantity > matchedHolding.qty
    ) {
      setError(
        `매도할 수 있는 수량은 ${matchedHolding.qty.toLocaleString("ko-KR")}주예요.`,
      );
      return;
    }
    if (side === "SELL" && SYMBOL_PATTERN.test(name) && sellsUnownedStock) {
      setError("보유하지 않은 종목이에요. 종목코드를 확인해 주세요.");
      return;
    }

    const sideLabel = side === "BUY" ? "매수" : "매도";
    const condition =
      orderType === "MARKET"
        ? "시장가로"
        : `${parsedPrice.toLocaleString("ko-KR")}원 지정가로`;
    // 보유 종목과 이름이 맞으면 계좌에 적힌 이름을 쓴다. AI 는 종목명이 글자까지 같아야
    // 확정하므로 "sk 하이닉스"로 보내면 되묻고 끝난다. 종목코드는 그대로 둬도 확정된다.
    const stock =
      matchedHolding !== null && !SYMBOL_PATTERN.test(name) ? matchedHolding.name : name;

    // "전량"이라고 쓰면 AI 가 수량을 ALL 로 받아 매도 가능 수량(결제 전 수량 제외)으로
    // 채운다. 보유 수량을 그대로 적으면 결제 전 몫까지 섞여 증권사가 거절할 수 있다.
    const amount = sellsAll ? "보유 전량을" : `${parsedQuantity.toLocaleString("ko-KR")}주를`;

    addDraft(`${stock} ${amount} ${condition} ${sideLabel}할 주문 승인안을 만들어줘`);
    setOrderStock("");
    setQuantity("1");
    setPrice("");
    setFullSell(false);
  };

  const addCompare = () => {
    const left = compareLeft.trim();
    const right = compareRight.trim();

    if (compareMode === "SIMILAR") {
      if (left === "") {
        setError("기준 종목을 입력해 주세요.");
        return;
      }
      const invalidBase = stockInputError(left);
      if (invalidBase !== null) {
        setError(invalidBase);
        return;
      }
      addDraft(similarQuestion(left));
      setCompareLeft("");
      return;
    }

    if (left === "" || right === "") {
      setError("비교할 종목을 둘 다 입력해 주세요.");
      return;
    }

    const invalidName = stockInputError(left) ?? stockInputError(right);
    if (invalidName !== null) {
      setError(invalidName);
      return;
    }
    // 이름과 종목코드로 같은 종목을 적은 경우까지는 알 수 없다. 적은 그대로만 본다.
    if (left.toLowerCase() === right.toLowerCase()) {
      setError("서로 다른 종목을 입력해 주세요.");
      return;
    }

    addDraft(compareQuestion(left, right));
    setCompareLeft("");
    setCompareRight("");
  };

  /** 지금 입력으로 만들어질 문장. 넣기 전에 무엇이 들어갈지 보여 준다. */
  const comparePreview = (() => {
    const left = compareLeft.trim();
    const right = compareRight.trim();
    if (compareMode === "SIMILAR") {
      return left !== "" ? similarQuestion(left) : null;
    }
    return left !== "" && right !== "" ? compareQuestion(left, right) : null;
  })();

  const chooseCompareMode = (next: CompareMode) => {
    setCompareMode(next);
    setError("");
  };

  const parsedQuantity = Number(quantity);
  const parsedPrice = Number(price);
  /** 보유 전량을 파는 주문인지. 매수에는 전량이 없다. */
  const sellsAll = side === "SELL" && fullSell;

  /**
   * 입력한 종목이 보유 목록에 있는지.
   *
   * <p>띄어쓰기와 대소문자만 무시한다. 줄임말까지 맞춰 주면 다른 보유 종목을 고를 수
   * 있어, 그 밖에는 이름이나 종목코드가 같아야 찾는다.</p>
   */
  const matchedHolding = (() => {
    const name = compactStockName(orderStock);
    if (name === "") {
      return null;
    }
    return (
      holdings.find(
        (holding) => holding.symbol === name || compactStockName(holding.name) === name,
      ) ?? null
    );
  })();

  /**
   * 매도인데 보유 목록에서 찾지 못한 경우.
   *
   * <p>이름을 줄여 쓰거나 다르게 적었을 수도 있어 막지는 않는다. 다만 종목코드는
   * 표기가 하나뿐이라, 못 찾았으면 정말 없는 것이다.</p>
   */
  const sellsUnownedStock =
    side === "SELL" &&
    holdingsState === "ready" &&
    orderStock.trim() !== "" &&
    matchedHolding === null;
  /**
   * 금액 안내에 쓸 수량.
   *
   * <p>전량 매도는 보유 수량으로 본다. 서버는 결제 전 몫을 뺀 매도 가능 수량을 쓰므로
   * 실제 수량은 이보다 적을 수 있다 — 한도를 넘는지 볼 때는 큰 쪽이 안전하다.
   * 보유 목록에서 못 찾으면 알 수 없어 null 이다.</p>
   */
  const orderQuantity = sellsAll ? (matchedHolding?.qty ?? null) : parsedQuantity;

  /**
   * 지정가 주문에 들어갈 금액.
   *
   * <p>시장가는 체결가를 알 수 없어 계산하지 않는다. 짐작한 값을 보여 주면
   * 사용자가 그 금액을 믿고 수락하게 된다.</p>
   */
  const limitAmount =
    orderType === "LIMIT" &&
    orderQuantity !== null &&
    Number.isInteger(orderQuantity) &&
    orderQuantity > 0 &&
    Number.isInteger(parsedPrice) &&
    parsedPrice > 0
      ? orderQuantity * parsedPrice
      : null;

  /**
   * 주문이 1 회 한도에 걸릴 수 있는지.
   *
   * <p>지정가는 주문금액으로 정확히 안다. 시장가 전량 매도는 서버가 하한가 × 수량으로
   * 재는데, 하한가는 여기서 알 수 없어 지금 평가금액으로 본다. 평가금액이 한도를 넘으면
   * 걸릴 수 있다고만 알린다 — 금액을 짐작해 보여 주지는 않는다.</p>
   *
   * <p>한도는 매수·매도를 가리지 않는다. 잘못 판 것도 손실이라 같은 선을 둔다.</p>
   */
  const mayExceedOrderLimit =
    (limitAmount !== null && limitAmount > ORDER_AMOUNT_LIMIT) ||
    (orderType === "MARKET" &&
      sellsAll &&
      matchedHolding !== null &&
      matchedHolding.evalAmount > ORDER_AMOUNT_LIMIT);

  /**
   * 매수 금액이 주문 가능 금액을 넘는지.
   *
   * <p>지정가만 본다. 시장가는 체결가를 몰라 금액을 정할 수 없다.</p>
   */
  const exceedsCash =
    side === "BUY" &&
    limitAmount !== null &&
    orderableCash !== null &&
    limitAmount > orderableCash;

  const chooseSide = (next: OrderSide) => {
    setSide(next);
    // 전량 매수는 없다. 매수로 바꾸면 전량 선택을 푼다.
    if (next === "BUY") {
      setFullSell(false);
    }
    setError("");
  };

  /**
   * 주문 화면을 연다.
   *
   * <p>계좌를 한 번 확인해 둔다. 매수는 주문 가능 금액을, 매도는 보유 수량을
   * 알아야 거절될 주문을 미리 알려 줄 수 있다.</p>
   */
  const openOrderView = () => {
    setView("order");
    setError("");
    if (holdingsState === "idle" || holdingsState === "error") {
      void loadHoldings();
    }
  };

  /** 지정가로 바꾸면 아는 현재가를 채워 둔다. 시세를 찾으러 나가지 않아도 되게 한다. */
  const chooseOrderType = (next: OrderType) => {
    setOrderType(next);
    setError("");
    if (next === "LIMIT" && price.trim() === "" && matchedHolding !== null) {
      setPrice(String(matchedHolding.currentPrice));
    }
  };

  const handleEnter = (
    event: KeyboardEvent<HTMLInputElement>,
    submit: () => void,
  ) => {
    if (event.key !== "Enter" || event.nativeEvent.isComposing) return;
    event.preventDefault();
    submit();
  };

  const toggleMenu = () => {
    if (open) {
      close();
      return;
    }

    const trigger = rootRef.current?.getBoundingClientRect();
    const availableBelow = trigger
      ? window.innerHeight - trigger.bottom - PANEL_GAP
      : PANEL_ESTIMATED_HEIGHT;
    setPlacement(
      availableBelow >= PANEL_ESTIMATED_HEIGHT ? "below" : "above",
    );
    setView("menu");
    setError("");
    setOpen(true);
  };

  return (
    <div className={style.root} ref={rootRef}>
      <button
        type="button"
        className={triggerClassName}
        aria-label="대화에 기능 추가"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        disabled={disabled}
        onClick={toggleMenu}
      >
        <Plus className={open ? style.rotated : ""} size={22} />
      </button>

      {open && (
        <section
          ref={panelRef}
          id={panelId}
          className={`${style.panel} ${
            placement === "below" ? style.panelBelow : style.panelAbove
          }`}
          role="dialog"
          aria-label="대화에 추가"
        >
          {view === "menu" && (
            <>
              <div className={style.header}>
                <div>
                  <strong>대화에 추가</strong>
                  <span>필요한 정보를 초안에 먼저 담아드려요</span>
                </div>
              </div>
              <div className={style.actionList}>
                <button type="button" onClick={() => { setView("market"); setError(""); }}>
                  <span className={style.actionCopy}>
                    <strong>오늘의 시장</strong>
                    <small>지수와 업종 흐름을 물어봐요</small>
                  </span>
                </button>
                <button type="button" onClick={openHoldings}>
                  <span className={style.actionCopy}>
                    <strong>보유종목 선택</strong>
                    <small>현재 대화에서 살펴볼 종목을 골라요</small>
                  </span>
                </button>
                <button
                  type="button"
                  onClick={() => {
                    // 메뉴 이름이 "종목 비교"라 열 때는 두 종목 비교부터 보여 준다.
                    setCompareMode("PAIR");
                    setView("compare");
                    setError("");
                  }}
                >
                  <span className={style.actionCopy}>
                    <strong>종목 비교</strong>
                    <small>두 종목을 견주거나 비슷한 종목을 찾아요</small>
                  </span>
                </button>
                <button type="button" onClick={openOrderView}>
                  <span className={style.actionCopy}>
                    <strong>주문 요청 만들기</strong>
                    <small>매수·매도 조건을 빠짐없이 작성해요</small>
                  </span>
                </button>
              </div>
            </>
          )}

          {view === "holdings" && (
            <div className={style.detail}>
              <button
                type="button"
                className={style.backButton}
                aria-label="기능 목록으로 돌아가기"
                onClick={() => {
                  setView("menu");
                  setError("");
                }}
              >
                기능 목록
              </button>
              <h2>보유종목 선택</h2>
              <p>무엇을 물어볼지 고르고, 종목을 누르면 문장이 만들어져요.</p>

              <div className={style.segmentGroup} aria-label="무엇을 물어볼지">
                {HOLDING_INTENTS.map((intent) => (
                  <button
                    key={intent.value}
                    type="button"
                    className={holdingIntent === intent.value ? style.selected : ""}
                    aria-pressed={holdingIntent === intent.value}
                    onClick={() => setHoldingIntent(intent.value)}
                  >
                    {intent.label}
                  </button>
                ))}
              </div>

              {holdingsState === "loading" && holdings.length === 0 && (
                <div className={style.stateBox} role="status">
                  보유종목을 불러오고 있어요…
                </div>
              )}

              {holdingsState === "disconnected" && (
                <div className={style.stateBox}>
                  <strong>연결된 계좌가 없어요.</strong>
                  <span>왼쪽의 내 투자 현황에서 먼저 계좌를 연결해 주세요.</span>
                </div>
              )}

              {holdingsState === "error" && (
                <div className={style.stateBox} role="alert">
                  <strong>{holdingsError}</strong>
                  <button type="button" onClick={() => void loadHoldings()}>
                    다시 불러오기
                  </button>
                </div>
              )}

              {holdingsState === "ready" && holdings.length === 0 && (
                <div className={style.stateBox}>
                  <strong>현재 보유 중인 종목이 없어요.</strong>
                  <span>주문 요청 만들기를 이용해 보세요.</span>
                </div>
              )}

              {holdings.length > 0 && (
                <div className={style.listMeta}>
                  <span>
                    {holdingsState === "loading"
                      ? "최신 수량을 확인하고 있어요…"
                      : holdingsLoadedAt !== null &&
                        `${holdingsLoadedAt.toLocaleTimeString("ko-KR", {
                          hour: "2-digit",
                          minute: "2-digit",
                        })} 기준`}
                  </span>
                  <button
                    type="button"
                    onClick={() => void loadHoldings()}
                    disabled={holdingsState === "loading"}
                  >
                    새로고침
                  </button>
                </div>
              )}

              {holdings.length > 0 && (
                <div className={style.holdingList}>
                  {holdings.map((holding) => (
                    <div className={style.holdingRow} key={holding.symbol}>
                      <button type="button" onClick={() => addHolding(holding)}>
                        <span className={style.holdingMain}>
                          <strong>{holding.name}</strong>
                          <small>{holding.symbol} · {holding.qty.toLocaleString("ko-KR")}주</small>
                        </span>
                        <span
                          className={
                            holding.profitLossRate < 0
                              ? style.negative
                              : style.positive
                          }
                        >
                          {holding.profitLossRate > 0 ? "+" : ""}
                          {holding.profitLossRate.toFixed(2)}%
                        </span>
                      </button>
                      <button
                        type="button"
                        className={style.holdingOrder}
                        onClick={() => openOrderWith(holding)}
                      >
                        주문 만들기
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {view === "order" && (
            <div className={style.detail}>
              <button
                type="button"
                className={style.backButton}
                aria-label="기능 목록으로 돌아가기"
                onClick={() => {
                  setView("menu");
                  setError("");
                }}
              >
                기능 목록
              </button>
              <h2>주문 요청 만들기</h2>
              <p>여기서는 주문을 실행하지 않아요. 확인할 수 있는 초안만 만들어요.</p>

              <label className={style.field}>
                <span>종목</span>
                <input
                  ref={orderInputRef}
                  type="text"
                  value={orderStock}
                  maxLength={30}
                  placeholder="예: 삼성전자 또는 005930"
                  onChange={(event) => {
                    setOrderStock(event.target.value);
                    setError("");
                  }}
                />
              </label>

              <div className={style.segmentGroup} aria-label="매수 또는 매도">
                <button
                  type="button"
                  className={side === "BUY" ? style.selected : ""}
                  aria-pressed={side === "BUY"}
                  onClick={() => chooseSide("BUY")}
                >
                  매수
                </button>
                <button
                  type="button"
                  className={side === "SELL" ? style.selected : ""}
                  aria-pressed={side === "SELL"}
                  onClick={() => chooseSide("SELL")}
                >
                  매도
                </button>
              </div>

              {side === "SELL" && (
                <label className={style.checkRow}>
                  <input
                    type="checkbox"
                    checked={fullSell}
                    onChange={(event) => {
                      setFullSell(event.target.checked);
                      setError("");
                    }}
                  />
                  <span>보유 전량 매도</span>
                </label>
              )}

              <div className={style.fieldRow}>
                <label className={style.field}>
                  <span>수량</span>
                  <div className={style.inputWithUnit}>
                    <input
                      type="number"
                      inputMode="numeric"
                      min="1"
                      step="1"
                      value={sellsAll ? "" : quantity}
                      placeholder={sellsAll ? "전량" : undefined}
                      disabled={sellsAll}
                      onChange={(event) => {
                        setQuantity(event.target.value);
                        setError("");
                      }}
                    />
                    <span>주</span>
                  </div>
                </label>
                <label className={style.field}>
                  <span>주문 유형</span>
                  <select
                    value={orderType}
                    onChange={(event) => chooseOrderType(event.target.value as OrderType)}
                  >
                    <option value="MARKET">시장가</option>
                    <option value="LIMIT">지정가</option>
                  </select>
                </label>
              </div>

              {orderType === "LIMIT" && (
                <label className={style.field}>
                  <span>주문 가격</span>
                  <div className={style.inputWithUnit}>
                    <input
                      type="number"
                      inputMode="numeric"
                      min="1"
                      step="1"
                      value={price}
                      placeholder="70000"
                      onChange={(event) => {
                        setPrice(event.target.value);
                        setError("");
                      }}
                      onKeyDown={(event) => handleEnter(event, addOrder)}
                    />
                    <span>원</span>
                  </div>
                </label>
              )}

              {holdingsState === "disconnected" && (
                <p className={style.warnNote}>
                  연결된 계좌가 없어요. 내 투자 현황에서 계좌를 먼저 연결해 주세요.
                </p>
              )}

              {matchedHolding !== null && (
                <p className={style.amountNote}>
                  {/* 입력과 표기가 달라도 이 이름으로 문장이 만들어진다. 무엇으로 바뀌는지 보여 준다. */}
                  <small>
                    {matchedHolding.name} · 현재가{" "}
                    {matchedHolding.currentPrice.toLocaleString("ko-KR")}원
                    {side === "SELL" &&
                      ` · 보유 ${matchedHolding.qty.toLocaleString("ko-KR")}주 · 평균 ${matchedHolding.avgPrice.toLocaleString("ko-KR")}원`}
                  </small>
                </p>
              )}

              {side === "BUY" && orderableCash !== null && (
                <p className={style.amountNote}>
                  <small>
                    주문 가능 금액 {orderableCash.toLocaleString("ko-KR")}원
                  </small>
                </p>
              )}

              {sellsUnownedStock && (
                <p className={style.warnNote}>
                  보유 목록에서 찾지 못했어요. 종목명을 확인해 주세요.
                </p>
              )}

              {sellsAll && (
                <p className={style.amountNote}>
                  <small>
                    수량은 증권사 기준 매도 가능 수량으로 정해져요. 결제되지 않은 수량은
                    빠질 수 있어요.
                  </small>
                </p>
              )}

              {limitAmount !== null && (
                <p className={style.amountNote}>
                  주문금액 {limitAmount.toLocaleString("ko-KR")}원
                  <small>수량 × 주문 가격이에요. 수수료는 포함하지 않아요.</small>
                </p>
              )}

              {exceedsCash && (
                <p className={style.warnNote}>
                  주문 가능 금액보다 커서 주문이 거절될 수 있어요.
                </p>
              )}

              {mayExceedOrderLimit && (
                <p className={style.warnNote}>
                  1회 주문 한도({ORDER_AMOUNT_LIMIT.toLocaleString("ko-KR")}원)를 넘어
                  주문이 거절될 수 있어요.
                  {sellsAll && " 전량 대신 수량을 나눠 매도해 주세요."}
                </p>
              )}
              {orderType === "MARKET" && (
                <p className={style.amountNote}>
                  <small>시장가는 체결가가 정해지지 않아 금액을 미리 알 수 없어요.</small>
                </p>
              )}

              {error && <p className={style.error}>{error}</p>}
              <button type="button" className={style.primaryButton} onClick={addOrder}>
                주문 초안 추가
              </button>
            </div>
          )}

          {view === "compare" && (
            <div className={style.detail}>
              <button
                type="button"
                className={style.backButton}
                aria-label="기능 목록으로 돌아가기"
                onClick={() => {
                  setView("menu");
                  setError("");
                }}
              >
                기능 목록
              </button>
              <h2>종목 비교</h2>
              <p>
                {compareMode === "PAIR"
                  ? "두 종목을 적으면 비교 질문이 입력창에 채워져요."
                  : "기준 종목을 적으면 같은 업종의 종목을 찾는 질문이 채워져요."}
              </p>

              <div className={style.segmentGroup} aria-label="비교 방식">
                <button
                  type="button"
                  className={compareMode === "PAIR" ? style.selected : ""}
                  aria-pressed={compareMode === "PAIR"}
                  onClick={() => chooseCompareMode("PAIR")}
                >
                  두 종목 비교
                </button>
                <button
                  type="button"
                  className={compareMode === "SIMILAR" ? style.selected : ""}
                  aria-pressed={compareMode === "SIMILAR"}
                  onClick={() => chooseCompareMode("SIMILAR")}
                >
                  비슷한 종목
                </button>
              </div>

              <div className={style.fieldRow}>
                <label className={style.field}>
                  <span>기준 종목</span>
                  <input
                    ref={compareInputRef}
                    type="text"
                    value={compareLeft}
                    maxLength={30}
                    placeholder="예: 삼성전자"
                    onChange={(event) => {
                      setCompareLeft(event.target.value);
                      setError("");
                    }}
                    onKeyDown={(event) => handleEnter(event, addCompare)}
                  />
                </label>
                {compareMode === "PAIR" && (
                  <>
                    <span className={style.compareJoin} aria-hidden="true">
                      와
                    </span>
                    <label className={style.field}>
                      <span>비교할 종목</span>
                      <input
                        type="text"
                        value={compareRight}
                        maxLength={30}
                        placeholder="예: 삼성전기"
                        onChange={(event) => {
                          setCompareRight(event.target.value);
                          setError("");
                        }}
                        onKeyDown={(event) => handleEnter(event, addCompare)}
                      />
                    </label>
                  </>
                )}
              </div>

              {comparePreview !== null && (
                <p className={style.amountNote}>
                  <small>“{comparePreview}”</small>
                </p>
              )}

              {error && <p className={style.error}>{error}</p>}
              <button type="button" className={style.primaryButton} onClick={addCompare}>
                {compareMode === "PAIR" ? "비교 질문 추가" : "비슷한 종목 질문 추가"}
              </button>
            </div>
          )}

          {view === "market" && (
            <div className={style.detail}>
              <button
                type="button"
                className={style.backButton}
                aria-label="기능 목록으로 돌아가기"
                onClick={() => {
                  setView("menu");
                  setError("");
                }}
              >
                기능 목록
              </button>
              <h2>오늘의 시장</h2>
              <p>궁금한 것을 고르면 질문이 입력창에 채워져요.</p>

              <div className={style.questionList}>
                {MARKET_QUESTIONS.map((item) => (
                  <button
                    type="button"
                    key={item.question}
                    onClick={() => addDraft(item.question)}
                  >
                    <strong>{item.label}</strong>
                    <small>{item.hint}</small>
                  </button>
                ))}
              </div>
            </div>
          )}

        </section>
      )}
    </div>
  );
}
