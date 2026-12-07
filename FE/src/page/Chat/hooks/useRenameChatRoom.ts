import { useCallback, useRef, useState } from "react";
import { ApiError } from "../../../api/apiClient";
import { updateChatRoomTitle, type ChatRoom } from "../api/chatApi";

const NOT_FOUND_STATUS = 404;

export type RenameResult =
  | { status: "renamed"; room: ChatRoom }
  | { status: "not-found" }
  | { status: "failed" }
  | { status: "busy" };

export const useRenameChatRoom = () => {
  const [renamingChatIds, setRenamingChatIds] = useState<ReadonlySet<number>>(
    () => new Set(),
  );
  const renamingRef = useRef(new Set<number>());

  const setRenaming = useCallback((chatId: number, renaming: boolean) => {
    if (renaming) {
      renamingRef.current.add(chatId);
    } else {
      renamingRef.current.delete(chatId);
    }
    setRenamingChatIds(new Set(renamingRef.current));
  }, []);

  const rename = useCallback(
    async (chatId: number, chatTitle: string): Promise<RenameResult> => {
      if (renamingRef.current.has(chatId)) {
        return { status: "busy" };
      }

      setRenaming(chatId, true);

      try {
        const room = await updateChatRoomTitle(chatId, chatTitle);
        return { status: "renamed", room };
      } catch (caught) {
        if (caught instanceof ApiError && caught.status === NOT_FOUND_STATUS) {
          return { status: "not-found" };
        }

        console.error(caught);
        return { status: "failed" };
      } finally {
        setRenaming(chatId, false);
      }
    },
    [setRenaming],
  );

  return { rename, renamingChatIds };
};
