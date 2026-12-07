import { useCallback, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { CircleAlert, CircleCheck, Info, X } from "lucide-react";
import { ToastContext, type ToastOptions, type ToastTone } from "./ToastContext";
import style from "./Toast.module.css";

const DEFAULT_DURATION = 3200;
/** 화면을 덮지 않도록 동시에 띄우는 개수를 제한한다. */
const MAX_VISIBLE = 3;

interface Toast {
  id: number;
  message: string;
  tone: ToastTone;
  action?: { label: string; onPress: () => void };
}

const ICONS = {
  info: Info,
  success: CircleCheck,
  error: CircleAlert,
} as const;

export default function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const nextId = useRef(1);
  const timers = useRef(new Map<number, ReturnType<typeof setTimeout>>());

  const dismissToast = useCallback((id: number) => {
    const timer = timers.current.get(id);
    if (timer) {
      clearTimeout(timer);
      timers.current.delete(id);
    }
    setToasts((current) => current.filter((toast) => toast.id !== id));
  }, []);

  const showToast = useCallback(
    (message: string, options?: ToastOptions) => {
      const id = nextId.current++;
      const tone = options?.tone ?? "info";
      const duration = options?.duration ?? DEFAULT_DURATION;

      setToasts((current) =>
        [...current, { id, message, tone, action: options?.action }].slice(-MAX_VISIBLE),
      );

      if (duration > 0) {
        timers.current.set(
          id,
          setTimeout(() => dismissToast(id), duration),
        );
      }
    },
    [dismissToast],
  );

  const api = useMemo(() => ({ showToast, dismissToast }), [showToast, dismissToast]);

  return (
    <ToastContext.Provider value={api}>
      {children}
      {createPortal(
        // aria-live 로 읽히되 포커스는 가져가지 않는다. 작업 흐름을 끊지 않기 위해서다.
        <div className={style.viewport} role="status" aria-live="polite">
          {toasts.map((toast) => {
            const Icon = ICONS[toast.tone];
            return (
              <div key={toast.id} className={`${style.toast} ${style[toast.tone]}`}>
                <Icon className={style.icon} size={18} aria-hidden="true" />
                <p className={style.message}>{toast.message}</p>
                {toast.action && (
                  <button
                    type="button"
                    className={style.action}
                    onClick={() => {
                      toast.action?.onPress();
                      dismissToast(toast.id);
                    }}
                  >
                    {toast.action.label}
                  </button>
                )}
                <button
                  type="button"
                  className={style.close}
                  aria-label="알림 닫기"
                  onClick={() => dismissToast(toast.id)}
                >
                  <X size={15} />
                </button>
              </div>
            );
          })}
        </div>,
        document.body,
      )}
    </ToastContext.Provider>
  );
}
