import logoUrl from "../../../assets/logo.svg";
import BackgroundGlow from "../../../components/BackgroundGlow/BackgroundGlow";
import style from "../css/Login.module.css";
import { useSocialLogin } from "../hooks/useSocialLogin";

export default function LoginDesktop() {
  const { isLoading, error, loginWithGoogle } = useSocialLogin();

  return (
    <main className={style.page}>
      <BackgroundGlow />
      <div className={style.intro}>
        <img className={style.logo} src={logoUrl} alt="사달라" />
        <h1 className={style.headline}>투자를 더 쉽게 시작하세요</h1>
        <p className={style.subCopy}>
          한 번의 로그인으로, 말로 시작하는 투자를 만나보세요.
        </p>
      </div>

      <div className={style.actions}>
        <button
          type="button"
          className={style.googleButton}
          onClick={loginWithGoogle}
          disabled={isLoading}
        >
          {isLoading ? (
            <span className={style.spinner} aria-hidden="true" />
          ) : (
            <svg
              className={style.googleIcon}
              viewBox="0 0 24 24"
              aria-hidden="true"
            >
              <path
                fill="#4285F4"
                d="M23.52 12.27c0-.85-.08-1.67-.22-2.45H12v4.64h6.46a5.52 5.52 0 0 1-2.4 3.62v3.01h3.88c2.27-2.09 3.58-5.17 3.58-8.82Z"
              />
              <path
                fill="#34A853"
                d="M12 24c3.24 0 5.96-1.08 7.94-2.91l-3.88-3.01c-1.08.72-2.45 1.15-4.06 1.15-3.13 0-5.78-2.11-6.73-4.95H1.26v3.11A12 12 0 0 0 12 24Z"
              />
              <path
                fill="#FBBC05"
                d="M5.27 14.28a7.2 7.2 0 0 1 0-4.56V6.61H1.26a12 12 0 0 0 0 10.78l4.01-3.11Z"
              />
              <path
                fill="#EA4335"
                d="M12 4.77c1.76 0 3.35.61 4.6 1.8l3.44-3.44C17.95 1.2 15.24 0 12 0A12 12 0 0 0 1.26 6.61l4.01 3.11C6.22 6.88 8.87 4.77 12 4.77Z"
              />
            </svg>
          )}
          <span className={style.googleLabel}>Google로 계속하기</span>
        </button>

        {error && (
          <p className={style.errorMessage} role="alert">
            {error}
          </p>
        )}
      </div>

      <div className={style.notice}>
        <p className={style.terms}>
          계속하면{" "}
          <a className={style.termsLink} href="/terms">
            이용약관
          </a>{" "}
          및{" "}
          <a className={style.privacyLink} href="/privacy">
            개인정보 처리방침
          </a>
          에 동의하게 됩니다.
        </p>

        <p className={style.security}>
          <svg
            className={style.shieldIcon}
            viewBox="0 0 24 24"
            aria-hidden="true"
          >
            <path
              d="M12 2.5 4.5 5.6v5.7c0 4.6 3.2 8.9 7.5 10.2 4.3-1.3 7.5-5.6 7.5-10.2V5.6L12 2.5Z"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinejoin="round"
            />
            <path
              d="m8.9 12 2.2 2.2 4-4.4"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
          내 계정과 연결 정보는 안전하게 보호됩니다.
        </p>
      </div>
    </main>
  );
}
