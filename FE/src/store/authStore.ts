import { create } from "zustand";
import { createJSONStorage, persist, type PersistStorage } from "zustand/middleware";
import type { User } from "../types/User";
import { isTokenExpired } from "../utils/jwt";
import { clearNotificationStore } from "./notificationStore";

export interface AuthSession {
  accessToken: string;
  user: User;
}

interface AuthState {
  accessToken: string | null;
  user: User | null;
  login: (session: AuthSession) => void;
  setAccessToken: (accessToken: string) => void;
  updateUser: (patch: Partial<User>) => void;
  logout: () => void;
}

type PersistedAuth = Pick<AuthState, "accessToken" | "user">;

const json = createJSONStorage<PersistedAuth>(() => localStorage);

/**
 * 비어 있는 세션은 저장하지 않고 키 자체를 지운다.
 *
 * <p>persist 는 <b>set() 이 불릴 때마다</b> 저장소에 쓴다. 그래서 logout() 이
 * clearStorage() 로 키를 지워도, 그 뒤에 set 이 한 번만 더 일어나면
 * {@code {"state":{"user":null,"accessToken":null}}} 로 키가 되살아난다.
 * 실제로 두 경로에서 그렇게 된다 —</p>
 *
 * <ul>
 *   <li>다른 탭에서 로그아웃하면 이 탭의 storage 이벤트 핸들러가 setState 를 부른다</li>
 *   <li>로그아웃 직전에 보낸 토큰 재발급이 뒤늦게 성공해 setAccessToken 을 부른다</li>
 * </ul>
 *
 * <p>호출부마다 막는 대신 저장 길목에서 한 번에 막는다. 남길 게 없으면 지운다는
 * 규칙이라 어느 경로로 들어와도 빈 키가 남지 않는다.</p>
 */
// localStorage 를 쓸 수 없는 환경이면 createJSONStorage 가 undefined 를 준다.
const storage: PersistStorage<PersistedAuth> | undefined = json && {
  getItem: json.getItem,
  removeItem: json.removeItem,
  setItem: (name, value) => {
    if (value.state.accessToken === null && value.state.user === null) {
      json.removeItem(name);
      return;
    }
    json.setItem(name, value);
  },
};

export const useAuthStore = create<AuthState>()(
  persist(
    (set) => ({
      accessToken: null,
      user: null,

      login: ({ accessToken, user }) => set({ accessToken, user }),

      setAccessToken: (accessToken) => set({ accessToken }),

      // 프로필을 고치면 사이드바 등 스토어를 보는 화면이 같이 갱신돼야 한다.
      // role 처럼 응답에 없는 필드는 그대로 두려고 부분 병합한다.
      updateUser: (patch) =>
        set((state) => (state.user ? { user: { ...state.user, ...patch } } : {})),

      logout: () => {
        clearNotificationStore();
        set({ accessToken: null, user: null });
      },
    }),
    {
      name: "auth-storage",
      storage,
      partialize: (state) => ({
        user: state.user,
        accessToken: state.accessToken,
      }),
      onRehydrateStorage: () => (state) => {
        if (state?.accessToken && isTokenExpired(state.accessToken)) {
          state.accessToken = null;
        }
      },
    },
  ),
);
