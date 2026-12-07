import { useAuthStore } from "../store/authStore";
import { isTokenExpired } from "../utils/jwt";

const BASE_URL = import.meta.env.VITE_BASE_URL;

const DEFAULT_ERROR_MESSAGE = "요청을 처리하지 못했습니다.";
const LOGIN_REQUIRED_MESSAGE = "로그인이 필요합니다.";
const SESSION_EXPIRED_MESSAGE = "세션이 만료되었습니다. 다시 로그인해주세요.";

interface ApiErrorBody {
  code: string;
  message: string;
}

interface ApiResponse<T> {
  success: boolean;
  data: T;
  error: ApiErrorBody | null;
}

interface RefreshResponse {
  accessToken: string;
}

export class ApiError extends Error {
  status: number;
  code?: string;

  constructor(message: string, status: number, code?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

let refreshPromise: Promise<string> | null = null;

const requestTokenRefresh = async (): Promise<string> => {
  const previousToken = useAuthStore.getState().accessToken;

  const response = await fetch(`${BASE_URL}/v1/auth/refresh`, {
    method: "POST",
    credentials: "include",
  });

  if (response.ok) {
    const { accessToken } = (await response.json()) as RefreshResponse;
    useAuthStore.getState().setAccessToken(accessToken);
    return accessToken;
  }

  await useAuthStore.persist.rehydrate();
  const { accessToken } = useAuthStore.getState();
  if (
    accessToken &&
    accessToken !== previousToken &&
    !isTokenExpired(accessToken)
  ) {
    return accessToken;
  }

  throw new ApiError(SESSION_EXPIRED_MESSAGE, response.status);
};

export const refreshSession = (): Promise<string> => {
  if (!refreshPromise) {
    refreshPromise = requestTokenRefresh().finally(() => {
      refreshPromise = null;
    });
  }

  return refreshPromise;
};

const forceLogin = () => {
  useAuthStore.getState().logout();
  window.location.replace("/login");
};

const getUsableAccessToken = async (): Promise<string> => {
  const { accessToken, user } = useAuthStore.getState();

  if (accessToken && !isTokenExpired(accessToken)) {
    return accessToken;
  }

  if (!user) {
    throw new ApiError(LOGIN_REQUIRED_MESSAGE, 401);
  }

  return refreshSession();
};

const sendWithToken = (path: string, init: RequestInit, accessToken: string) =>
  fetch(`${BASE_URL}${path}`, {
    credentials: "include",
    ...init,
    headers: {
      ...(init.body ? { "Content-Type": "application/json" } : {}),
      Authorization: `Bearer ${accessToken}`,
      ...init.headers,
    },
  });

export const authorizedFetch = async (
  path: string,
  init: RequestInit = {},
): Promise<Response> => {
  let accessToken: string;

  try {
    accessToken = await getUsableAccessToken();
  } catch (caught) {
    forceLogin();
    throw caught instanceof ApiError
      ? caught
      : new ApiError(SESSION_EXPIRED_MESSAGE, 401);
  }

  let response = await sendWithToken(path, init, accessToken);

  if (response.status === 401) {
    try {
      accessToken = await refreshSession();
    } catch {
      forceLogin();
      throw new ApiError(SESSION_EXPIRED_MESSAGE, 401);
    }

    response = await sendWithToken(path, init, accessToken);

    if (response.status === 401) {
      forceLogin();
      throw new ApiError(SESSION_EXPIRED_MESSAGE, 401);
    }
  }

  return response;
};

export const authorizedRequest = async <T>(
  path: string,
  init: RequestInit = {},
): Promise<T> => {
  const response = await authorizedFetch(path, init);

  if (response.status === 204) {
    return undefined as T;
  }

  const body = (await response
    .json()
    .catch(() => null)) as ApiResponse<T> | null;

  if (!response.ok || !body?.success) {
    throw new ApiError(
      body?.error?.message ?? DEFAULT_ERROR_MESSAGE,
      response.status,
      body?.error?.code,
    );
  }

  return body.data;
};
