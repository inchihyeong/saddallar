import { useEffect } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router-dom";
import {
  useNotificationStore,
  type AppNotification,
} from "../../store/notificationStore";
import style from "./Notifications.module.css";

/** 알림이 화면 위에 머무는 시간. */
const VISIBLE_MS = 2000;

function Toast({ notification }: { notification: AppNotification }) {
  const dismiss = useNotificationStore((state) => state.dismissPending);
  const navigate = useNavigate();

  useEffect(() => {
    const timer = setTimeout(() => dismiss(notification.id), VISIBLE_MS);
    return () => clearTimeout(timer);
  }, [dismiss, notification.id]);

  return (
    <button
      type="button"
      className={`${style.toast} ${style[notification.tone]}`}
      onClick={() => {
        dismiss(notification.id);
        if (notification.path !== null) {
          navigate(notification.path);
        }
      }}
    >
      <span className={style.toastTitle}>{notification.title}</span>
      {notification.body && (
        <span className={style.toastBody}>{notification.body}</span>
      )}
    </button>
  );
}

/**
 * 방금 온 알림을 오른쪽 위에 잠깐 띄운다.
 *
 * <p>포커스를 가져가지 않는다. 주문을 기다리는 동안 다른 일을 하고 있어도
 * 흐름을 끊지 않기 위해서다.</p>
 */
export default function NotificationToasts() {
  const pending = useNotificationStore((state) => state.pending);
  const panelOpen = useNotificationStore((state) => state.panelOpen);

  // 목록이 펼쳐져 있으면 같은 자리를 두고 겹친다. 목록 쪽을 남긴다.
  if (panelOpen || pending.length === 0) {
    return null;
  }

  return createPortal(
    <div className={style.toastViewport} role="status" aria-live="polite">
      {pending.map((notification) => (
        <Toast key={notification.id} notification={notification} />
      ))}
    </div>,
    document.body,
  );
}
