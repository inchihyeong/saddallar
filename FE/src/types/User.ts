export type UserRole = "USER" | "ADMIN";

export interface User {
  id: number;
  name: string;
  email: string;
  profileImg: string;
  role: UserRole;
  /**
   * 증권 계좌 연결 여부.
   *
   * <p>로그인 응답에 담겨 오므로 로그인 직후 어디로 보낼지 정하는 데 쓴다.
   * 계좌를 연결하거나 해제해도 이 값은 저절로 갱신되지 않는다 — 지금 상태가
   * 필요하면 {@code useConnectedAccount} 로 서버에 물어야 한다.</p>
   */
  isAccountConnected: boolean;
}
