import BrokerOption, { type Broker } from "../components/BrokerOption";
import CredentialForm from "../components/CredentialForm";
import SetupProgress from "../components/SetupProgress";
import useCompanySetup from "../hook/useCompanySetup";
import style from "../css/company.module.css";
import koreaInvestmentLogo from "../../../assets/company/korea-investment.png";
import tossSecuritiesLogo from "../../../assets/company/toss-securities.png";
import kbSecuritiesLogo from "../../../assets/company/kb-securities.png";
import samsungSecuritiesLogo from "../../../assets/company/samsung-securities.png";

const brokers: Broker[] = [
  {
    name: "한국투자증권",
    description: "Open API로 국내·해외 주식 계좌 연결",
    logo: koreaInvestmentLogo,
  },
  {
    name: "토스증권",
    description: "간편한 계좌 연결",
    logo: tossSecuritiesLogo,
    available: false,
  },
  {
    name: "KB증권",
    description: "계좌 연결 서비스 준비 중",
    logo: kbSecuritiesLogo,
    available: false,
  },
  {
    name: "삼성증권",
    description: "계좌 연결 서비스 준비 중",
    logo: samsungSecuritiesLogo,
    available: false,
  },
];

export default function CompanyDesktop() {
  const setup = useCompanySetup();
  const credentialsStep = setup.step === "credentials";

  return (
    <main className={style.page}>
      <section className={style.setup}>
        <SetupProgress currentStep={credentialsStep ? 3 : 2} />
        {credentialsStep ? (
          <div className={style.content}>
            <div className={style.titleBlock}>
              <p className={style.eyebrow}>한국투자증권</p>
              <h1>연동 정보를 입력해 주세요</h1>
              <p>한국투자증권에서 발급받은 정보로 계좌를 안전하게 연결해요.</p>
            </div>
            <div className={style.selectedCompanyCard}>
              <span className={style.brokerMark} aria-hidden="true">
                <img src={koreaInvestmentLogo} alt="" />
              </span>
              <span className={style.brokerCopy}>
                <strong>한국투자증권</strong>
                <small>연결할 증권사</small>
              </span>
              <span className={style.completeBadge}>선택 완료</span>
            </div>
            <CredentialForm
              credentials={setup.credentials}
              message={setup.message}
              isSubmitting={setup.isSubmitting}
              isConnected={setup.isConnected}
              onChange={setup.updateCredential}
              onSubmit={setup.submit}
            />
            <button
              className={style.textButton}
              type="button"
              onClick={() => setup.setStep("select")}
              disabled={setup.isSubmitting || setup.isConnected}
            >
              증권사 다시 선택하기
            </button>
          </div>
        ) : (
          <div className={style.content}>
            <div className={style.titleBlock}>
              <p className={style.eyebrow}>계좌 연결</p>
              <h1>어느 증권사를 이용하시나요?</h1>
              <p>
                처음 한 번만 연결하면 사달라에서 투자 정보를 확인할 수 있어요.
              </p>
            </div>
            <div className={style.brokerList}>
              {brokers.map((broker) => (
                <BrokerOption
                  key={broker.name}
                  broker={broker}
                  selected={setup.selectedCompany === broker.name}
                  onSelect={() => setup.setSelectedCompany(broker.name)}
                />
              ))}
            </div>
            <button
              className={style.primaryButton}
              type="button"
              onClick={() => setup.setStep("credentials")}
            >
              다음
            </button>
            <p className={style.footnote}>
              <svg viewBox="0 0 20 20" aria-hidden="true">
                <rect x="4" y="8" width="12" height="9" rx="2" />
                <path d="M7 8V6a3 3 0 0 1 6 0v2" />
              </svg>
              계좌 정보는 연결 과정에서 안전하게 보호돼요.
            </p>
          </div>
        )}
      </section>
    </main>
  );
}
