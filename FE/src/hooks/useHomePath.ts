import { useAuthStore } from "../store/authStore";

/**
 * 로고를 눌렀을 때 갈 곳.
 *
 * <p>로그인한 사용자에게 홈은 랜딩이 아니라 대화 화면이다. 랜딩은 서비스를
 * 소개하는 자리라, 이미 쓰고 있는 사람을 거기로 돌려보낼 이유가 없다.</p>
 *
 * <p>토큰 만료 여부가 아니라 저장된 사용자 유무로 판단한다. 토큰이 잠깐 만료된
 * 사이에 로고의 목적지가 흔들리면 안 되고, 실제 접근 권한은 /chat 앞의
 * RequireAuth 가 다시 확인한다.</p>
 */
export const useHomePath = () =>
  useAuthStore((state) => (state.user === null ? "/" : "/chat"));
