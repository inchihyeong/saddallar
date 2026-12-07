import { useCallback, useRef, useState } from "react";
import { ApiError } from "../../../api/apiClient";
import { deleteChatRoom } from "../api/chatApi";

const DELETE_FAILED_MESSAGE =
  "대화를 삭제하지 못했어요. 잠시 후 다시 시도해주세요.";
const ALREADY_DELETED_STATUS = 404;

export const useDeleteChatRoom = () => {
  const [isDeleting, setIsDeleting] = useState(false);
  const [error, setError] = useState("");
  const isDeletingRef = useRef(false);

  const deleteRoom = useCallback(async (chatId: number): Promise<boolean> => {
    if (isDeletingRef.current) {
      return false;
    }

    isDeletingRef.current = true;
    setIsDeleting(true);
    setError("");

    try {
      await deleteChatRoom(chatId);
      return true;
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === ALREADY_DELETED_STATUS) {
        return true;
      }

      console.error(caught);
      setError(DELETE_FAILED_MESSAGE);
      return false;
    } finally {
      isDeletingRef.current = false;
      setIsDeleting(false);
    }
  }, []);

  const clearError = useCallback(() => setError(""), []);

  return { deleteRoom, isDeleting, error, clearError };
};
