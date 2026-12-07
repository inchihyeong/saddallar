import { useState, type FormEvent } from "react";
import type { CompanyCredentials } from "../api/companyApi";
import style from "../css/company.module.css";

type CredentialFormProps = {
  credentials: CompanyCredentials;
  message: string;
  isSubmitting: boolean;
  isConnected: boolean;
  onChange: <K extends keyof CompanyCredentials>(field: K, value: CompanyCredentials[K]) => void;
  onSubmit: () => Promise<void>;
};

export default function CredentialForm({ credentials, message, isSubmitting, isConnected, onChange, onSubmit }: CredentialFormProps) {
  const [showSecret, setShowSecret] = useState(false);
  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void onSubmit();
  };

  return (
    <form className={style.form} onSubmit={handleSubmit} aria-busy={isSubmitting}>
      <fieldset className={style.credentialFields} disabled={isSubmitting || isConnected}>
      <p className={style.environmentNote}>실전 투자 계좌에서 발급받은 App Key와 App Secret을 입력해 주세요.</p>
      <label className={style.field}>
        <span>App Key</span>
        <input type="password" value={credentials.appKey} onChange={(e) => onChange("appKey", e.target.value)} placeholder="발급받은 App Key를 입력해 주세요" autoComplete="off" maxLength={4096} required />
      </label>
      <label className={style.field}>
        <span>App Secret</span>
        <span className={style.secretField}>
          <input type={showSecret ? "text" : "password"} value={credentials.appSecret} onChange={(e) => onChange("appSecret", e.target.value)} placeholder="발급받은 App Secret을 입력해 주세요" autoComplete="new-password" maxLength={4096} required />
          <button type="button" className={style.visibilityButton} onClick={() => setShowSecret((visible) => !visible)} aria-label={showSecret ? "App Secret 숨기기" : "App Secret 보기"}>
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2.5 12s3.5-6 9.5-6 9.5 6 9.5 6-3.5 6-9.5 6-9.5-6-9.5-6Z" /><circle cx="12" cy="12" r="2.5" /></svg>
          </button>
        </span>
      </label>
      <label className={style.field}>
        <span>계좌번호</span>
        <input value={credentials.accountNumber} onChange={(e) => {
          const digits = e.target.value.replace(/\D/g, "").slice(0, 10);
          onChange("accountNumber", digits.length > 8 ? `${digits.slice(0, 8)}-${digits.slice(8)}` : digits);
        }} placeholder="12345678-01" inputMode="numeric" autoComplete="off" pattern="[0-9]{8}-[0-9]{2}" title="계좌번호 8자리와 상품 코드 2자리를 입력해 주세요." required />
      </label>
      </fieldset>
      <a className={style.helpLink} href="https://apiportal.koreainvestment.com" target="_blank" rel="noreferrer">
        App Key 발급 방법 보기 <svg viewBox="0 0 20 20" aria-hidden="true"><path d="m8 5 5 5-5 5" /></svg>
      </a>
      <p className={style.securityNote}>
        <svg viewBox="0 0 20 20" aria-hidden="true"><rect x="4" y="8" width="12" height="9" rx="2" /><path d="M7 8V6a3 3 0 0 1 6 0v2" /></svg>
        입력한 인증 정보는 안전하게 암호화해 보관해요.
      </p>
      <button className={style.primaryButton} type="submit" disabled={isSubmitting || isConnected}>{isSubmitting ? "계좌 연결 중…" : isConnected ? "계좌 연결 완료" : "한국투자증권 연결하기"}</button>
      {message && <p className={style.formMessage} role="status">{message}</p>}
    </form>
  );
}
