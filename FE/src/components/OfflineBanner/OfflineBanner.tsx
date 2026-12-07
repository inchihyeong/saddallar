import { WifiOff } from "lucide-react";
import { useOnlineStatus } from "../../hooks/useOnlineStatus";
import style from "./OfflineBanner.module.css";

/**
 * 인터넷이 끊겼을 때 화면 위에 띠를 띄운다.
 *
 * <p>끊긴 채로 채팅을 보내면 요청이 실패만 하고 이유가 보이지 않는다. 연결이
 * 돌아오면 저절로 사라진다. 클릭을 가로채지 않도록 띠는 누를 수 없게 둔다.</p>
 */
export default function OfflineBanner() {
  const online = useOnlineStatus();

  if (online) {
    return null;
  }

  return (
    <div className={style.banner} role="status" aria-live="polite">
      <WifiOff size={16} aria-hidden="true" />
      <span>인터넷 연결이 끊겼어요. 연결되면 다시 시도해 주세요.</span>
    </div>
  );
}
