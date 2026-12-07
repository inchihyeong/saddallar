import { useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { getGoogleAuthUrl, googleLogin } from "../api/authApi";
import { useAuthStore } from "../../../store/authStore";

const STATE_STORAGE_KEY = "google_oauth_state";

/** 계좌가 없으면 대화를 시작해도 할 수 있는 게 없다. 연결 화면을 먼저 거친다. */
export const landingPathFor = (isAccountConnected: boolean) =>
  isAccountConnected ? "/chat" : "/company";
const LOGIN_FAILED_MESSAGE = "로그인에 실패했어요. 다시 시도해주세요.";

export const getGoogleRedirectUri = () =>
  `${window.location.origin}/auth/google/callback`;

export const popGoogleState = () => {
  const state = sessionStorage.getItem(STATE_STORAGE_KEY);
  sessionStorage.removeItem(STATE_STORAGE_KEY);
  return state;
};

export const useSocialLogin = () => {
  const location = useLocation();
  const routedError = (location.state as { loginError?: string } | null)?.loginError;

  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState(routedError ?? "");

  useEffect(() => {
    const handlePageShow = (event: PageTransitionEvent) => {
      if (event.persisted) setIsLoading(false);
    };

    window.addEventListener("pageshow", handlePageShow);
    return () => window.removeEventListener("pageshow", handlePageShow);
  }, []);

  const loginWithGoogle = () => {
    setError("");
    setIsLoading(true);

    try {
      const state = crypto.randomUUID();
      sessionStorage.setItem(STATE_STORAGE_KEY, state);

      window.location.href = getGoogleAuthUrl({
        state,
        redirectUri: getGoogleRedirectUri(),
      });
    } catch (caught) {
      console.error(caught);
      setError(LOGIN_FAILED_MESSAGE);
      setIsLoading(false);
    }
  };

  return { isLoading, error, loginWithGoogle };
};

export const useGoogleCallback = () => {
  const navigate = useNavigate();
  const location = useLocation();
  const login = useAuthStore((state) => state.login);

  const hasRequested = useRef(false);

  useEffect(() => {
    if (hasRequested.current) return;
    hasRequested.current = true;

    const params = new URLSearchParams(location.search);
    const code = params.get("code");
    const state = params.get("state");
    const savedState = popGoogleState();

    const completeLogin = async () => {
      if (!code || !state || state !== savedState) {
        navigate("/login", { replace: true, state: { loginError: LOGIN_FAILED_MESSAGE } });
        return;
      }

      try {
        const data = await googleLogin({ code });
        login(data);
        navigate(landingPathFor(data.user.isAccountConnected), { replace: true });
      } catch (caught) {
        console.error(caught);
        navigate("/login", { replace: true, state: { loginError: LOGIN_FAILED_MESSAGE } });
      }
    };

    completeLogin();
  }, [location.search, navigate, login]);
};
