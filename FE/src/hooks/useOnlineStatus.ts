import { useSyncExternalStore } from "react";

const subscribe = (onChange: () => void) => {
  window.addEventListener("online", onChange);
  window.addEventListener("offline", onChange);
  return () => {
    window.removeEventListener("online", onChange);
    window.removeEventListener("offline", onChange);
  };
};

/**
 * 브라우저가 네트워크에 붙어 있는지.
 *
 * <p>false 는 확실히 끊긴 것이다. true 라고 인터넷이 된다는 보장은 없다(와이파이에는
 * 붙었지만 바깥으로 못 나가는 경우). 그래서 끊겼을 때 알리는 데만 쓴다.</p>
 */
export const useOnlineStatus = (): boolean =>
  useSyncExternalStore(
    subscribe,
    () => navigator.onLine,
    // 서버 렌더링은 하지 않지만, 판단할 수 없을 때는 연결된 쪽으로 둔다.
    () => true,
  );
