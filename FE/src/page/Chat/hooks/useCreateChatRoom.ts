import { useCallback, useRef, useState } from "react";
import { createChatRoom, type CreateChatRoomResponse } from "../api/chatApi";

const CREATE_FAILED_MESSAGE =
  "대화를 시작하지 못했어요. 잠시 후 다시 시도해주세요.";

export const useCreateChatRoom = () => {
  const [isCreating, setIsCreating] = useState(false);
  const [error, setError] = useState("");
  const isCreatingRef = useRef(false);

  const createRoom = useCallback(
    async (message: string): Promise<CreateChatRoomResponse | null> => {
      if (isCreatingRef.current) {
        return null;
      }

      isCreatingRef.current = true;
      setIsCreating(true);
      setError("");

      try {
        return await createChatRoom(message);
      } catch (caught) {
        console.error(caught);
        setError(CREATE_FAILED_MESSAGE);
        return null;
      } finally {
        isCreatingRef.current = false;
        setIsCreating(false);
      }
    },
    [],
  );

  const clearError = useCallback(() => setError(""), []);

  return { createRoom, isCreating, error, clearError };
};
