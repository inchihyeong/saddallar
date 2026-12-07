import type { User } from "../../../types/User";

const BASE_URL = import.meta.env.VITE_BASE_URL;
const GOOGLE_CLIENT_ID = import.meta.env.VITE_GOOGLE_CLIENT_ID;

const GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth";

const GOOGLE_SCOPE = "openid email profile";

export interface GoogleAuthUrlParams {
  state: string;
  redirectUri: string;
}

export interface SocialLoginRequest {
  code: string;
}

export interface SocialLoginResponse {
  accessToken: string;
  user: User;
}

export const getGoogleAuthUrl = ({ state, redirectUri }: GoogleAuthUrlParams): string => {
  const params = new URLSearchParams({
    client_id: GOOGLE_CLIENT_ID,
    redirect_uri: redirectUri,
    response_type: "code",
    scope: GOOGLE_SCOPE,
    state,
  });

  return `${GOOGLE_AUTH_URL}?${params.toString()}`;
};

export const googleLogin = async (
  payload: SocialLoginRequest,
): Promise<SocialLoginResponse> => {
  const response = await fetch(`${BASE_URL}/v1/auth/google`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    throw new Error("구글 로그인에 실패했습니다.");
  }

  return response.json();
};

export const logout = async (): Promise<void> => {
  const response = await fetch(`${BASE_URL}/v1/auth/logout`, {
    method: "POST",
    credentials: "include",
  });

  if (!response.ok) {
    throw new Error("로그아웃에 실패했습니다.");
  }
};
