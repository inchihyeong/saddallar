import { useCallback, useEffect, useRef, useState } from "react";
import { getChatRooms, type ChatRoom } from "../api/chatApi";

const LOAD_FAILED_MESSAGE = "대화 목록을 불러오지 못했어요.";
const LOAD_MORE_FAILED_MESSAGE = "대화를 더 불러오지 못했어요.";

const keepAddedRoomsOnTop = (current: ChatRoom[], firstPage: ChatRoom[]) => {
  const firstPageIds = new Set(firstPage.map((room) => room.chatId));

  return [
    ...current.filter((room) => !firstPageIds.has(room.chatId)),
    ...firstPage,
  ];
};

const appendRooms = (current: ChatRoom[], nextPage: ChatRoom[]) => {
  const currentIds = new Set(current.map((room) => room.chatId));

  return [
    ...current,
    ...nextPage.filter((room) => !currentIds.has(room.chatId)),
  ];
};

export const useChatRooms = () => {
  const [rooms, setRooms] = useState<ChatRoom[]>([]);
  const [nextCursor, setNextCursor] = useState<number | null>(null);
  const [hasNext, setHasNext] = useState(false);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState("");
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  const [loadMoreError, setLoadMoreError] = useState("");
  const [reloadKey, setReloadKey] = useState(0);
  const isLoadingMoreRef = useRef(false);

  const retry = useCallback(() => {
    setIsLoading(true);
    setError("");
    setReloadKey((key) => key + 1);
  }, []);

  const addRoom = useCallback((room: ChatRoom) => {
    setRooms((prev) => [
      room,
      ...prev.filter((prevRoom) => prevRoom.chatId !== room.chatId),
    ]);
  }, []);

  const removeRoom = useCallback((chatId: number) => {
    setRooms((prev) => prev.filter((room) => room.chatId !== chatId));
  }, []);

  const updateRoomTitle = useCallback(
    (chatId: number, chatTitle: string, expectedTitle?: string) => {
      setRooms((prev) =>
        prev.map((room) =>
          room.chatId === chatId &&
          (expectedTitle === undefined || room.chatTitle === expectedTitle)
            ? { ...room, chatTitle }
            : room,
        ),
      );
    },
    [],
  );

  const loadMore = useCallback(async () => {
    if (isLoadingMoreRef.current || !hasNext || nextCursor === null) {
      return;
    }

    isLoadingMoreRef.current = true;
    setIsLoadingMore(true);
    setLoadMoreError("");

    try {
      const page = await getChatRooms(nextCursor);
      setRooms((prev) => appendRooms(prev, page.chats));
      setNextCursor(page.nextCursor);
      setHasNext(page.hasNext);
    } catch (caught) {
      console.error(caught);
      setLoadMoreError(LOAD_MORE_FAILED_MESSAGE);
    } finally {
      isLoadingMoreRef.current = false;
      setIsLoadingMore(false);
    }
  }, [hasNext, nextCursor]);

  useEffect(() => {
    let isStale = false;

    const load = async () => {
      try {
        const page = await getChatRooms();
        if (!isStale) {
          setRooms((prev) => keepAddedRoomsOnTop(prev, page.chats));
          setNextCursor(page.nextCursor);
          setHasNext(page.hasNext);
        }
      } catch (caught) {
        console.error(caught);
        if (!isStale) {
          setError(LOAD_FAILED_MESSAGE);
        }
      } finally {
        if (!isStale) {
          setIsLoading(false);
        }
      }
    };

    load();

    return () => {
      isStale = true;
    };
  }, [reloadKey]);

  return {
    rooms,
    isLoading,
    error,
    retry,
    addRoom,
    removeRoom,
    updateRoomTitle,
    hasNext,
    isLoadingMore,
    loadMoreError,
    loadMore,
  };
};
