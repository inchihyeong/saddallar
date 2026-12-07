import { useCallback, useEffect, useRef } from "react";
import { useNavigate, useParams } from "react-router-dom";

type NextChatId = number | null | ((current: number | null) => number | null);

/**
 * 지금 보고 있는 대화방 id. URL(`/chat/:chatId`)이 유일한 진실이다.
 *
 * <p>예전에는 React state 에만 들고 있어서 새로고침하면 null 로 초기화됐고,
 * 보고 있던 방에서 "새 대화" 빈 화면으로 튕겼다. URL 에 두면 새로고침·뒤로가기·
 * 링크 공유가 전부 저절로 맞는다.</p>
 *
 * <p>반환 형태를 {@code useState} 와 같은 {@code [값, setter]} 튜플로 맞춰,
 * 기존 호출부를 그대로 둘 수 있게 했다. setter 는 직접 값과 함수형 업데이터
 * 둘 다 받는다 — 삭제·이름변경 후 "지금 방이 그 방이면 비운다"는 코드가
 * 업데이터 형태로 쓰고 있다.</p>
 */
export const useActiveChatId = (): [number | null, (next: NextChatId) => void] => {
  const { chatId } = useParams<{ chatId: string }>();
  const navigate = useNavigate();

  // URL 파라미터는 문자열이다. 양의 정수만 방 id 로 인정하고, 나머지는 방 없음으로 본다.
  const parsed = Number(chatId);
  const activeChatId =
    chatId !== undefined && Number.isInteger(parsed) && parsed > 0 ? parsed : null;

  /*
   * setter 의 정체성을 고정하기 위해 현재 값은 ref 로 들고 있는다.
   * 값을 deps 에 넣으면 URL 이 바뀔 때마다 setter 가 새로 만들어져,
   * 그걸 쓰는 useCallback 들이 전부 deps 를 갱신해야 한다.
   * ref 는 커밋 뒤 effect 에서 갱신하므로, 이벤트 핸들러가 돌 때는 항상 최신이다.
   */
  const currentRef = useRef(activeChatId);
  useEffect(() => {
    currentRef.current = activeChatId;
  }, [activeChatId]);

  const setActiveChatId = useCallback(
    (next: NextChatId) => {
      const current = currentRef.current;
      const value = typeof next === "function" ? next(current) : next;

      // 이미 그 방이면 같은 주소를 히스토리에 또 쌓지 않는다.
      if (value === current) return;

      navigate(value === null ? "/chat" : `/chat/${value}`);
    },
    [navigate],
  );

  return [activeChatId, setActiveChatId];
};
