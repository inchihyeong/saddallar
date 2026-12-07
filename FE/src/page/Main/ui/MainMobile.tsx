import { useEffect, useRef, useState } from "react";
import {
  ArrowRight,
  ChevronDown,
  Lock,
  MessageSquareText,
  Send,
  ShieldCheck,
  Sparkles,
  TrendingUp,
  Wallet,
} from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import Carousel from "../../../mobile/components/Carousel/Carousel";
import logo from "../../../assets/logo.svg";
import style from "../css/Main.mobile.module.css";
import {
  DEMO_ORDER_AMOUNT,
  DEMO_ORDER_QTY,
  EXAMPLE_QUESTIONS,
  MARKET_EXAMPLE_INDEX,
  formatWon,
} from "../../../data/exampleQuestions";

/** 히어로의 말풍선이 차례로 타이핑되는 대화. 서비스가 무엇인지 3초 안에 보여주는 몫이다. */
/** 주문 예시의 위치. 배열 순서가 바뀌어도 index 를 손으로 고치지 않도록 category 로 찾는다. */
const ORDER_EXAMPLE_INDEX = EXAMPLE_QUESTIONS.findIndex((example) => example.category === "주문");

const HERO_THREAD = [
  { role: "user", text: EXAMPLE_QUESTIONS[ORDER_EXAMPLE_INDEX].question },
  {
    role: "ai",
    text: `삼성전자 · ${DEMO_ORDER_QTY}주 매수
예상 ${formatWon(DEMO_ORDER_AMOUNT)}이에요.`,
  },
  { role: "ai", text: "주문 전에 내용을 확인해 주세요." },
] as const;

const FEATURES = [
  {
    Icon: MessageSquareText,
    title: "말로 요청해요",
    body: "원하는 투자 행동을 편하게 말하면 돼요.",
  },
  {
    Icon: TrendingUp,
    title: "정보를 확인해요",
    body: "시장과 계좌 데이터를 차분히 살펴봐요.",
  },
  {
    Icon: Wallet,
    title: "보고 결정해요",
    body: "주문은 마지막 확인 후에만 전송돼요.",
  },
];

const FAQS = [
  {
    question: "계좌는 어떻게 연결하나요?",
    answer:
      "서비스 시작 후 계좌 연결 안내에 따라 진행해 주세요. 이 페이지는 사용 흐름을 보여주는 데모로, 실제 계좌 연결은 진행되지 않아요.",
  },
  {
    question: "주문은 언제 전송되나요?",
    answer:
      "요청만으로 주문이 전송되지는 않아요. 종목, 수량, 예상 금액을 살펴보고 마지막으로 확인하는 단계가 필요해요. 현재 데모에서는 실제 주문이 전송되지 않아요.",
  },
  {
    question: "내 정보는 어떻게 관리되나요?",
    answer:
      "계좌 연결 전 개인정보 처리방침에서 수집 항목과 이용 목적을 확인해 주세요. 이 데모에서는 계좌 정보나 API Key를 입력받거나 저장하지 않아요.",
  },
];

/** 첫 렌더부터 정확한 값이 필요해 상태가 아니라 즉시 읽는다. */
const usePrefersReducedMotion = () =>
  typeof window !== "undefined" &&
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

export default function MainMobile() {
  const pageRef = useRef<HTMLElement>(null);
  const heroRef = useRef<HTMLElement>(null);
  const closingRef = useRef<HTMLElement>(null);
  /* 모션을 줄이는 설정이면 처음부터 다 보여 준다 — 렌더 후 고치면 한 번 깜빡인다. */
  const prefersReducedMotion = usePrefersReducedMotion();
  const [visibleBubbles, setVisibleBubbles] = useState(() =>
    prefersReducedMotion ? HERO_THREAD.length : 0,
  );
  const [activeExample, setActiveExample] = useState(MARKET_EXAMPLE_INDEX);
  const [showStickyCta, setShowStickyCta] = useState(false);
  const navigate = useNavigate();

  // 말풍선을 하나씩 띄운다. 정지 화면보다 "대화로 쓰는 앱"이라는 게 빨리 읽힌다.
  useEffect(() => {
    if (prefersReducedMotion) return;

    const timers = HERO_THREAD.map((_, index) =>
      setTimeout(() => setVisibleBubbles(index + 1), 350 + index * 620),
    );
    return () => timers.forEach(clearTimeout);
  }, [prefersReducedMotion]);

  // 스크롤에 맞춰 섹션을 띄운다. 모바일은 한 화면에 한 덩어리씩 들어와 효과가 크다.
  useEffect(() => {
    const elements =
      pageRef.current?.querySelectorAll<HTMLElement>("[data-reveal]");
    if (!elements || !window.IntersectionObserver || prefersReducedMotion)
      return;

    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.remove(style.pending);
            observer.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.12 },
    );

    elements.forEach((element) => {
      element.classList.add(style.pending);
      observer.observe(element);
    });

    return () => {
      observer.disconnect();
      elements.forEach((element) => element.classList.remove(style.pending));
    };
  }, [prefersReducedMotion]);

  /*
   * 히어로를 지나면 하단 고정 CTA 를 띄워 "시작하기"가 늘 엄지 근처에 있게 한다.
   * 마무리 섹션에는 같은 버튼이 이미 있으므로, 그게 들어오면 고정 CTA 는 거둔다.
   */
  useEffect(() => {
    const hero = heroRef.current;
    const closing = closingRef.current;
    if (!hero || !closing || !window.IntersectionObserver) return;

    const visible = new Map<Element, boolean>();
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) =>
          visible.set(entry.target, entry.isIntersecting),
        );
        setShowStickyCta(!visible.get(hero) && !visible.get(closing));
      },
      { threshold: 0 },
    );

    observer.observe(hero);
    observer.observe(closing);
    return () => observer.disconnect();
  }, []);

  const goToLogin = () => navigate("/login");

  return (
    <main ref={pageRef} className={style.main}>
      {/* 상단 바 — 앱을 열었을 때 첫 줄이 로고여야 "앱을 켰다"는 감각이 생긴다. */}
      <header className={style.topBar}>
        <Link to="/chat" className={style.brand} aria-label="사달라 대화로 이동">
          <img src={logo} alt="" />
          사달라
        </Link>
      </header>

      <section
        ref={heroRef}
        className={style.hero}
        aria-labelledby="hero-title"
      >
        <span className={style.eyebrow}>
          <Sparkles size={13} aria-hidden="true" />
          AI 투자 비서
        </span>
        <h1 id="hero-title">
          한마디로
          <br />
          투자해보세요
        </h1>
        <p className={style.heroCopy}>
          시장 분석부터 포트폴리오 확인, 주문 준비까지 자연어 하나로.
        </p>

        {/* 설명 대신 실제 화면을 보여준다. 이 앱이 어떻게 생겼는지가 곧 설명이다. */}
        <div className={style.phone} aria-hidden="true">
          <div className={style.phoneBar}>
            <span className={style.phoneDot} />
            사달라
          </div>
          <div className={style.thread}>
            {HERO_THREAD.map((bubble, index) => (
              <p
                key={bubble.text}
                className={`${style.bubble} ${bubble.role === "user" ? style.bubbleUser : style.bubbleAi} ${
                  index < visibleBubbles ? style.bubbleIn : ""
                }`}
              >
                {bubble.text}
              </p>
            ))}
            {visibleBubbles < HERO_THREAD.length && (
              <span
                className={`${style.bubble} ${style.bubbleAi} ${style.bubbleIn} ${style.typing}`}
              >
                <i />
                <i />
                <i />
              </span>
            )}
          </div>
          <div className={style.phoneComposer}>
            <span>사달라에게 말해보세요</span>
            <Send size={15} />
          </div>
        </div>

        <button
          type="button"
          className={style.primaryButton}
          onClick={goToLogin}
        >
          지금 시작하기
        </button>
        <p className={style.heroNote}>
          복잡한 화면 대신, 익숙한 대화로 시작하세요.
        </p>
      </section>

      <section
        className={style.section}
        data-reveal
        aria-labelledby="how-title"
      >
        <p className={style.eyebrowText}>간단한 세 단계</p>
        <h2 id="how-title">이렇게 사용해요</h2>

        {/* 단계는 세로로 쌓되 줄로 잇는다 — 캐러셀로 넘기면 "순서"라는 게 약해진다. */}
        <ol className={style.steps}>
          {FEATURES.map(({ Icon, title, body }, index) => (
            <li key={title}>
              <span className={style.stepIcon}>
                <Icon size={18} aria-hidden="true" />
              </span>
              <div>
                <h3>
                  <b>0{index + 1}</b>
                  {title}
                </h3>
                <p>{body}</p>
              </div>
            </li>
          ))}
        </ol>
      </section>

      <section
        className={style.section}
        data-reveal
        aria-labelledby="ask-title"
      >
        <p className={style.eyebrowText}>나에게 필요한 질문</p>
        <h2 id="ask-title">이렇게 물어보세요</h2>

        <Carousel label="질문 예시" itemWidth="78%">
          {EXAMPLE_QUESTIONS.map((example, index) => (
            <button
              type="button"
              key={example.category}
              className={`${style.askCard} ${activeExample === index ? style.askActive : ""}`}
              aria-pressed={activeExample === index}
              onClick={() => setActiveExample(index)}
            >
              <small>{example.category}</small>
              <span className={style.askQuestion}>{example.question}</span>
              <span className={style.askArrow}>
                답변 보기
                <ArrowRight size={14} aria-hidden="true" />
              </span>
            </button>
          ))}
        </Carousel>

        {/* 카드를 누르면 아래 답변만 바뀐다 — 화면이 튀지 않아 한 손으로 훑기 좋다. */}
        <div className={style.answer} aria-live="polite" aria-atomic="true">
          <span className={style.answerFrom}>
            <img src={logo} alt="" />
            사달라 AI
          </span>
          <h3>{EXAMPLE_QUESTIONS[activeExample].title}</h3>
          {activeExample === MARKET_EXAMPLE_INDEX && (
            <div className={style.indices}>
              <span>
                KOSPI <b>2,812.41</b> <em>+1.21%</em>
              </span>
              <span>
                KOSDAQ <b>894.23</b> <em>+0.64%</em>
              </span>
            </div>
          )}
          <p>{EXAMPLE_QUESTIONS[activeExample].description}</p>
          <small className={style.demoNote}>
            서비스 이해를 위한 예시이며, 실시간 투자 정보가 아니에요.
          </small>
        </div>
      </section>

      <section
        className={style.section}
        data-reveal
        aria-labelledby="faq-title"
      >
        <p className={style.eyebrowText}>시작하기 전에</p>
        <h2 id="faq-title">자주 묻는 질문</h2>
        <div className={style.faqs}>
          {FAQS.map((faq) => (
            <details key={faq.question}>
              <summary>
                {faq.question}
                <ChevronDown size={18} aria-hidden="true" />
              </summary>
              <p>{faq.answer}</p>
            </details>
          ))}
        </div>
      </section>

      <section
        ref={closingRef}
        className={style.closing}
        data-reveal
        aria-labelledby="closing-title"
      >
        <span className={style.eyebrow}>
          <ShieldCheck size={13} aria-hidden="true" />
          나만의 AI 투자 비서
        </span>
        <h2 id="closing-title">
          시작은 가볍게,
          <br />
          결정은 신중하게
        </h2>
        <ul className={style.assurances}>
          <li>계좌 연결 후 이용</li>
          <li>주문 전 최종 확인</li>
          <li>내 정보와 API Key 안전 관리</li>
        </ul>
        <button
          type="button"
          className={style.primaryButton}
          onClick={goToLogin}
        >
          사달라 시작하기
        </button>
        <p className={style.disclaimer}>
          <Lock size={13} aria-hidden="true" />
          투자에는 원금 손실의 가능성이 있으며, 최종 결정과 책임은 사용자에게
          있어요.
        </p>
      </section>

      <footer className={style.footer}>
        <span>사달라</span>
        <span>투자를, 말 한마디로.</span>
      </footer>

      <div
        className={`${style.stickyCta} ${showStickyCta ? style.stickyVisible : ""}`}
        aria-hidden={!showStickyCta}
      >
        <button
          type="button"
          className={style.primaryButton}
          onClick={goToLogin}
          tabIndex={showStickyCta ? 0 : -1}
        >
          지금 시작하기
        </button>
      </div>
    </main>
  );
}
