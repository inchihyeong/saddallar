import { useCallback, useLayoutEffect, useRef } from "react";
import type { ConversationMessage } from "./useChatMessages";

interface ScrollSnapshot {
  chatId: number | null;
  firstKey: string | undefined;
  lastKey: string | undefined;
  scrollHeight: number;
}

/** 이보다 바닥에 가까우면 답변이 길어질 때 같이 따라 내려간다. */
const FOLLOW_THRESHOLD_PX = 120;

export const useConversationScroll = (
  chatId: number | null,
  messages: ConversationMessage[],
  isAwaitingReply: boolean,
) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const snapshotRef = useRef<ScrollSnapshot | null>(null);

  useLayoutEffect(() => {
    const container = containerRef.current;

    if (!container) {
      snapshotRef.current = null;
      return;
    }

    const firstKey = messages[0]?.key;
    const lastKey = messages[messages.length - 1]?.key;
    const previous = snapshotRef.current;

    if (!previous || previous.chatId !== chatId || previous.lastKey !== lastKey) {
      container.scrollTop = container.scrollHeight;
    } else if (previous.firstKey !== firstKey) {
      container.scrollTop += container.scrollHeight - previous.scrollHeight;
    }

    snapshotRef.current = {
      chatId,
      firstKey,
      lastKey,
      scrollHeight: container.scrollHeight,
    };
  }, [chatId, messages, isAwaitingReply]);

  /**
   * 답변이 스트리밍처럼 길어질 때 부른다. 사용자가 바닥 근처에 있을 때만 따라 내려가고,
   * 위로 올려 읽는 중이면 건드리지 않는다.
   */
  const followBottom = useCallback(() => {
    const container = containerRef.current;

    if (!container) {
      return;
    }

    const distance =
      container.scrollHeight - container.scrollTop - container.clientHeight;
    const previousHeight = snapshotRef.current?.scrollHeight ?? 0;
    const grown = container.scrollHeight - previousHeight;

    if (distance - Math.max(grown, 0) <= FOLLOW_THRESHOLD_PX) {
      container.scrollTop = container.scrollHeight;
    }

    if (snapshotRef.current) {
      snapshotRef.current.scrollHeight = container.scrollHeight;
    }
  }, []);

  return { containerRef, followBottom };
};
