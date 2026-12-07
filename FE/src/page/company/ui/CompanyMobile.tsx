import { useEffect, useRef, useState } from "react";
import { Check, ChevronRight, Eye, EyeOff, Lock } from "lucide-react";
import { useNavigate } from "react-router-dom";
import AppBar from "../../../mobile/components/AppBar/AppBar";
import Carousel from "../../../mobile/components/Carousel/Carousel";
import { useToast } from "../../../mobile/components/Toast/ToastContext";
import useCompanySetup from "../hook/useCompanySetup";
import koreaInvestmentLogo from "../../../assets/company/korea-investment.png";
import tossSecuritiesLogo from "../../../assets/company/toss-securities.png";
import kbSecuritiesLogo from "../../../assets/company/kb-securities.png";
import samsungSecuritiesLogo from "../../../assets/company/samsung-securities.png";
import style from "../css/company.mobile.module.css";

const BROKERS = [
  { name: "한국투자증권", description: "Open API로 국내·해외 주식 계좌 연결", logo: koreaInvestmentLogo, available: true },
  { name: "토스증권", description: "간편한 계좌 연결", logo: tossSecuritiesLogo, available: false },
  { name: "KB증권", description: "계좌 연결 서비스 준비 중", logo: kbSecuritiesLogo, available: false },
  { name: "삼성증권", description: "계좌 연결 서비스 준비 중", logo: samsungSecuritiesLogo, available: false },
];

export default function CompanyMobile() {
  const navigate = useNavigate();
  const setup = useCompanySetup();
  const { showToast } = useToast();
  const [showSecret, setShowSecret] = useState(false);
  const credentialsStep = setup.step === "credentials";

  // 검증·연결 실패는 폼 아래 글자 대신 토스트로 띄운다. 키보드가 올라와 있으면 폼 아래는 안 보인다.
  const notified = useRef("");
  useEffect(() => {
    if (!setup.message || notified.current === setup.message) return;
    notified.current = setup.message;
    showToast(setup.message, { tone: "error" });
  }, [setup.message, showToast]);

  return (
    <div className={style.page}>
      <AppBar
        title={credentialsStep ? "연동 정보 입력" : "증권사 선택"}
        /*
         * 이 화면에는 탭바가 없어 뒤로 가기가 유일한 퇴로다.
         *
         * navigate(-1) 을 쓰면 히스토리가 [.., /login, /company] 라 /login 으로 가고,
         * 거기서 RedirectIfAuthenticated 가 로그인된 사용자를 /chat 으로 다시 튕긴다.
         * 목적지를 못박아 그 굴절을 없앤다. replace 로 /company 를 히스토리에서 빼서
         * 메인에서 다시 뒤로 갔을 때 연결 화면으로 되돌아오지 않게 한다.
         */
        onBack={credentialsStep ? () => setup.setStep("select") : () => navigate("/", { replace: true })}
      />

      <ol className={style.steps} aria-label="첫 설정 진행 단계">
        {["로그인", "증권사", "연동 정보"].map((label, index) => {
          const number = index + 1;
          const current = credentialsStep ? 3 : 2;
          return (
            <li
              key={label}
              className={number === current ? style.stepActive : number < current ? style.stepDone : undefined}
            >
              <span className={style.stepDot} aria-current={number === current ? "step" : undefined}>
                {number < current ? <Check size={12} strokeWidth={3} /> : number}
              </span>
              <span>{label}</span>
            </li>
          );
        })}
      </ol>

      {credentialsStep ? (
        <form
          className={style.content}
          onSubmit={(event) => {
            event.preventDefault();
            void setup.submit();
          }}
          aria-busy={setup.isSubmitting}
        >
          <div className={style.titleBlock}>
            <h1>연동 정보를 입력해 주세요</h1>
            <p>한국투자증권에서 발급받은 정보로 계좌를 안전하게 연결해요.</p>
          </div>

          <div className={style.selectedBroker}>
            <img src={koreaInvestmentLogo} alt="" />
            <span className={style.selectedBrokerCopy}>
              <strong>한국투자증권</strong>
              <small>연결할 증권사</small>
            </span>
            <span className={style.doneBadge}>선택 완료</span>
          </div>

          <fieldset className={style.fields} disabled={setup.isSubmitting || setup.isConnected}>
            <label className={style.field}>
              <span>App Key</span>
              <input
                type="password"
                value={setup.credentials.appKey}
                onChange={(event) => setup.updateCredential("appKey", event.target.value)}
                placeholder="발급받은 App Key"
                autoComplete="off"
                autoCapitalize="off"
                autoCorrect="off"
                enterKeyHint="next"
                maxLength={4096}
                required
              />
            </label>

            <label className={style.field}>
              <span>App Secret</span>
              <span className={style.secretField}>
                <input
                  type={showSecret ? "text" : "password"}
                  value={setup.credentials.appSecret}
                  onChange={(event) => setup.updateCredential("appSecret", event.target.value)}
                  placeholder="발급받은 App Secret"
                  autoComplete="new-password"
                  autoCapitalize="off"
                  autoCorrect="off"
                  enterKeyHint="next"
                  maxLength={4096}
                  required
                />
                <button
                  type="button"
                  className={style.visibilityButton}
                  onClick={() => setShowSecret((visible) => !visible)}
                  aria-label={showSecret ? "App Secret 숨기기" : "App Secret 보기"}
                >
                  {showSecret ? <EyeOff size={19} /> : <Eye size={19} />}
                </button>
              </span>
            </label>

            <label className={style.field}>
              <span>계좌번호</span>
              <input
                value={setup.credentials.accountNumber}
                onChange={(event) => {
                  const digits = event.target.value.replace(/\D/g, "").slice(0, 10);
                  setup.updateCredential(
                    "accountNumber",
                    digits.length > 8 ? `${digits.slice(0, 8)}-${digits.slice(8)}` : digits,
                  );
                }}
                placeholder="12345678-01"
                inputMode="numeric"
                autoComplete="off"
                enterKeyHint="done"
                pattern="[0-9]{8}-[0-9]{2}"
                required
              />
            </label>
          </fieldset>

          <a className={style.helpLink} href="https://apiportal.koreainvestment.com" target="_blank" rel="noreferrer">
            App Key 발급 방법 보기<ChevronRight size={16} />
          </a>

          <p className={style.securityNote}>
            <Lock size={14} aria-hidden="true" />
            입력한 인증 정보는 안전하게 암호화해 보관해요.
          </p>

          <div className={style.stickyBar}>
            <button className={style.primaryButton} type="submit" disabled={setup.isSubmitting || setup.isConnected}>
              {setup.isSubmitting ? "계좌 연결 중…" : setup.isConnected ? "계좌 연결 완료" : "한국투자증권 연결하기"}
            </button>
          </div>
        </form>
      ) : (
        <div className={style.content}>
          <div className={style.titleBlock}>
            <h1>
              어느 증권사를
              <br />
              이용하시나요?
            </h1>
            <p>처음 한 번만 연결하면 사달라에서 투자 정보를 확인할 수 있어요.</p>
          </div>

          <Carousel label="증권사 선택" itemWidth="76%">
            {BROKERS.map((broker) => {
              const selected = setup.selectedCompany === broker.name;
              return (
                <button
                  key={broker.name}
                  type="button"
                  className={`${style.brokerCard} ${selected ? style.brokerSelected : ""}`}
                  onClick={() => setup.setSelectedCompany(broker.name)}
                  aria-pressed={selected}
                  disabled={!broker.available}
                >
                  <span className={style.brokerMark}>
                    <img src={broker.logo} alt="" />
                  </span>
                  <strong>{broker.name}</strong>
                  <small>{broker.description}</small>
                  {!broker.available ? (
                    <span className={style.comingSoon}>준비 중</span>
                  ) : selected ? (
                    <span className={style.selectedMark}>
                      <Check size={14} strokeWidth={3} />
                      선택됨
                    </span>
                  ) : (
                    <span className={style.selectHint}>탭해서 선택</span>
                  )}
                </button>
              );
            })}
          </Carousel>

          <p className={style.securityNote}>
            <Lock size={14} aria-hidden="true" />
            계좌 정보는 연결 과정에서 안전하게 보호돼요.
          </p>

          <div className={style.stickyBar}>
            <button className={style.primaryButton} type="button" onClick={() => setup.setStep("credentials")}>
              다음
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
