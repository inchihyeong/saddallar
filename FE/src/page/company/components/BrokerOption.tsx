import style from "../css/company.module.css";

export type Broker = {
  name: string;
  description: string;
  logo: string;
  wideLogo?: boolean;
  available?: boolean;
};

type BrokerOptionProps = { broker: Broker; selected: boolean; onSelect: () => void };

export default function BrokerOption({ broker, selected, onSelect }: BrokerOptionProps) {
  return (
    <button
      type="button"
      className={`${style.brokerOption} ${selected ? style.selectedBroker : ""}`}
      onClick={onSelect}
      aria-pressed={selected}
      disabled={broker.available === false}
    >
      <span className={`${style.brokerMark} ${broker.wideLogo ? style.wideBrokerLogo : ""}`} aria-hidden="true">
        <img src={broker.logo} alt="" />
      </span>
      <span className={style.brokerCopy}><strong>{broker.name}</strong><small>{broker.description}</small></span>
      {broker.available === false ? (
        <span className={style.comingSoon}>준비 중</span>
      ) : selected ? (
        <span className={style.selectedIcon} aria-label="선택됨"><svg viewBox="0 0 20 20" aria-hidden="true"><path d="m5 10 3 3 7-7" /></svg></span>
      ) : (
        <svg className={style.chevron} viewBox="0 0 20 20" aria-hidden="true"><path d="m8 5 5 5-5 5" /></svg>
      )}
    </button>
  );
}
