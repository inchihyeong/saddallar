import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";

export type NotificationTone = "success" | "info" | "warning" | "error";

export interface AppNotification {
  /** 같은 사건이 두 번 들어와도 한 줄만 남도록 내용에서 만든다. */
  id: string;
  title: string;
  body: string | null;
  tone: NotificationTone;
  /** 클릭하면 이동할 경로. 없으면 이동하지 않는다. */
  path: string | null;
  createdAt: number;
  read: boolean;
}

/** 목록이 끝없이 길어지지 않도록 최근 것만 남긴다. */
const MAX_ITEMS = 50;

interface NotificationState {
  items: AppNotification[];
  /** 방금 도착해 화면 위에 잠깐 떠야 할 알림. */
  pending: AppNotification[];
  /** 목록 패널이 열려 있는지. 열려 있으면 같은 자리에 겹치는 알림을 띄우지 않는다. */
  panelOpen: boolean;
  add: (notification: Omit<AppNotification, "createdAt" | "read">) => void;
  dismissPending: (id: string) => void;
  setPanelOpen: (open: boolean) => void;
  markAllRead: () => void;
  remove: (id: string) => void;
  clear: () => void;
}

type PersistedNotifications = Pick<NotificationState, "items">;

export const useNotificationStore = create<NotificationState>()(
  persist(
    (set) => ({
      items: [],
      pending: [],
      panelOpen: false,

      add: (notification) =>
        set((state) => {
          // 서버가 같은 알림을 다시 보내도 목록이 늘어나지 않게 한다.
          if (state.items.some((item) => item.id === notification.id)) {
            return state;
          }
          const created: AppNotification = {
            ...notification,
            createdAt: Date.now(),
            read: false,
          };
          return {
            items: [created, ...state.items].slice(0, MAX_ITEMS),
            pending: [...state.pending, created],
          };
        }),

      dismissPending: (id) =>
        set((state) => ({
          pending: state.pending.filter((item) => item.id !== id),
        })),

      // 목록을 펼치면 떠 있던 알림은 치운다. 같은 내용이 두 겹으로 보이지 않게 한다.
      setPanelOpen: (open) =>
        set((state) => ({ panelOpen: open, pending: open ? [] : state.pending })),

      markAllRead: () =>
        set((state) => ({
          items: state.items.map((item) =>
            item.read ? item : { ...item, read: true },
          ),
        })),

      remove: (id) =>
        set((state) => ({
          items: state.items.filter((item) => item.id !== id),
          pending: state.pending.filter((item) => item.id !== id),
        })),

      clear: () => set({ items: [], pending: [] }),
    }),
    {
      name: "sadalla-notifications",
      storage: createJSONStorage<PersistedNotifications>(() => localStorage),
      // pending 은 화면에 잠깐 떴다 사라지는 값이라 저장하지 않는다.
      // 저장하면 새로고침할 때마다 지난 알림이 다시 떠오른다.
      partialize: (state) => ({ items: state.items }),
    },
  ),
);

export const selectUnreadCount = (state: NotificationState): number =>
  state.items.reduce((count, item) => (item.read ? count : count + 1), 0);

/** 인증 세션이 끝날 때 persisted 알림까지 함께 비운다. */
export const clearNotificationStore = () => {
  useNotificationStore.getState().clear();
};
