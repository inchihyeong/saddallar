import { authorizedRequest } from "../../../api/apiClient";

/**
 * GET /v1/users/me 응답.
 *
 * 서버가 내려주는 값만 그대로 담는다. role·providerUserId 같은 내부 식별 정보는
 * 응답에 없으므로 authStore 의 User 와는 별개의 타입으로 둔다.
 */
export interface UserProfile {
  userId: number;
  name: string;
  email: string;
  profileImg: string;
  provider: string;
}

export const getMyProfile = (): Promise<UserProfile> =>
  authorizedRequest<UserProfile>("/v1/users/me");

/**
 * PATCH /v1/users/me 요청.
 *
 * 두 필드 모두 선택이고, 보내지 않은(undefined) 필드는 서버가 건드리지 않는다.
 * 이메일은 OAuth 제공자 값이라 수정 대상이 아니다.
 */
export interface UserProfileUpdateRequest {
  name?: string;
  profileImg?: string;
}

export const updateMyProfile = (
  request: UserProfileUpdateRequest,
): Promise<UserProfile> =>
  authorizedRequest<UserProfile>("/v1/users/me", {
    method: "PATCH",
    body: JSON.stringify(request),
  });

/**
 * DELETE /v1/users/me — 회원 탈퇴(soft delete).
 *
 * <p>서버는 증권 계좌 연결을 먼저 끊고 사용자 행과 리프레시 토큰을 폐기한다.
 * 성공하면 204 와 함께 리프레시 쿠키를 지우는 Set-Cookie 가 온다.</p>
 *
 * <p>계좌 해제 단계에서 실패하면(409·503) <b>탈퇴되지 않은 채로</b> 에러가 올라온다.
 * 이때는 세션을 지우면 안 된다 — 사용자가 다시 시도할 수 있어야 한다.</p>
 */
export const withdrawMe = (): Promise<void> =>
  authorizedRequest<void>("/v1/users/me", { method: "DELETE" });
