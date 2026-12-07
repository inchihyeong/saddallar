import { createContext, useContext } from "react";

export type ToastTone = "info" | "success" | "error";

export interface ToastOptions {
  tone?: ToastTone;
  /** ms. 0 이면 직접 닫기 전까지 남는다. */
  duration?: number;
  action?: { label: string; onPress: () => void };
}

export interface ToastApi {
  showToast: (message: string, options?: ToastOptions) => void;
  dismissToast: (id: number) => void;
}

export const ToastContext = createContext<ToastApi | null>(null);

/**
 * 토스트는 모바일 셸 밖(데스크톱)에서도 호출될 수 있다.
 * 프로바이더가 없으면 조용히 무시한다 — 알림 하나 때문에 화면이 죽으면 안 된다.
 */
export const useToast = (): ToastApi => {
  const context = useContext(ToastContext);
  if (context) return context;
  return { showToast: () => {}, dismissToast: () => {} };
};
