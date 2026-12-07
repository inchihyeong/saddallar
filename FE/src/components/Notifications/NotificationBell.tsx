import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Bell, Check, X } from "lucide-react";
import {
  selectUnreadCount,
  useNotificationStore,
  type AppNotification,
} from "../../store/notificationStore";
import style from "./Notifications.module.css";

/** 배지에 그대로 적는 최대 개수. 그 이상은 99+ 로 줄인다. */
const MAX_BADGE = 99;

const relativeTime = (createdAt: number): string => {
  const seconds = Math.floor((Date.now() - createdAt) / 1000);
  if (seconds < 60) return "방금";
  if (seconds < 3600) return `${Math.floor(seconds / 60)}분 전`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}시간 전`;
  return `${Math.floor(seconds / 86400)}일 전`;
};

interface Props {
  /** 화면 상단 바 안에 놓을 때. 동그란 테두리를 빼고 주변 버튼과 맞춘다. */
  inline?: boolean;
}

export default function NotificationBell({ inline = false }: Props) {
  const items = useNotificationStore((state) => state.items);
  const unreadCount = useNotificationStore(selectUnreadCount);
  const markAllRead = useNotificationStore((state) => state.markAllRead);
  const remove = useNotificationStore((state) => state.remove);
  const clear = useNotificationStore((state) => state.clear);
  const setPanelOpen = useNotificationStore((state) => state.setPanelOpen);

  const [isOpen, setIsOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const navigate = useNavigate();

  // 패널 밖을 누르거나 Esc 를 누르면 닫는다.
  useEffect(() => {
    if (!isOpen) {
      return;
    }
    const onPointerDown = (event: PointerEvent) => {
      if (!containerRef.current?.contains(event.target as Node)) {
        setIsOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setIsOpen(false);
      }
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [isOpen]);

  // 패널이 열려 있는 동안에는 같은 자리에 알림을 띄우지 않는다.
  useEffect(() => {
    setPanelOpen(isOpen);
    return () => setPanelOpen(false);
  }, [isOpen, setPanelOpen]);

  const toggle = () => {
    setIsOpen((open) => {
      // 열어서 본 순간 읽은 것으로 친다.
      if (!open) {
        markAllRead();
      }
      return !open;
    });
  };

  const open = (notification: AppNotification) => {
    setIsOpen(false);
    if (notification.path !== null) {
      navigate(notification.path);
    }
  };

  return (
    <div className={style.bellWrapper} ref={containerRef}>
      <button
        type="button"
        className={inline ? `${style.bell} ${style.bellInline}` : style.bell}
        onClick={toggle}
        aria-label={
          unreadCount > 0 ? `알림 ${unreadCount}개` : "알림"
        }
        aria-expanded={isOpen}
      >
        <Bell size={20} aria-hidden="true" />
        {unreadCount > 0 && (
          <span className={style.badge}>
            {unreadCount > MAX_BADGE ? `${MAX_BADGE}+` : unreadCount}
          </span>
        )}
      </button>

      {isOpen && (
        <div className={style.panel} role="dialog" aria-label="알림 목록">
          <div className={style.panelHeader}>
            <span className={style.panelTitle}>알림</span>
            {items.length > 0 && (
              <button type="button" className={style.clearButton} onClick={clear}>
                전체 삭제
              </button>
            )}
          </div>

          {items.length === 0 ? (
            <p className={style.empty}>
              <Check size={16} aria-hidden="true" />
              아직 받은 알림이 없어요.
            </p>
          ) : (
            <ul className={style.list}>
              {items.map((item) => (
                <li key={item.id} className={style.item}>
                  <button
                    type="button"
                    className={style.itemBody}
                    onClick={() => open(item)}
                  >
                    <span className={`${style.dot} ${style[item.tone]}`} aria-hidden="true" />
                    <span className={style.itemText}>
                      <span className={style.itemTitle}>{item.title}</span>
                      {item.body && <span className={style.itemDetail}>{item.body}</span>}
                      <span className={style.itemTime}>{relativeTime(item.createdAt)}</span>
                    </span>
                  </button>
                  <button
                    type="button"
                    className={style.itemRemove}
                    aria-label="이 알림 지우기"
                    onClick={() => remove(item.id)}
                  >
                    <X size={14} />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
