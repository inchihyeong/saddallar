import { isMobile } from "react-device-detect";
import { useAuthStore } from "../../store/authStore";
import { useOrderNotifications } from "../../hooks/useOrderNotifications";
import NotificationBell from "./NotificationBell";
import NotificationToasts from "./NotificationToasts";
import style from "./Notifications.module.css";

/**
 * 어느 화면에서나 같은 자리에 있는 알림함.
 *
 * <p>데스크톱은 창 오른쪽 위에 띄워 둔다. 페이지마다 헤더 모양이 달라도
 * 위치가 흔들리지 않는다. 모바일은 화면 위쪽에 이미 버튼이 있어 겹치므로,
 * 각 화면의 상단 바가 {@link NotificationBell} 을 직접 놓는다.</p>
 */
export default function NotificationCenter() {
  // 알림 수신은 화면 종류와 상관없이 앱에서 한 번만 연결한다.
  useOrderNotifications();
  const user = useAuthStore((state) => state.user);

  // 로그인 전에는 받을 알림이 없다. 랜딩·로그인 화면을 가리지 않는다.
  if (user === null) {
    return null;
  }

  return (
    <>
      {!isMobile && (
        <div className={style.floating}>
          <NotificationBell />
        </div>
      )}
      <NotificationToasts />
    </>
  );
}
