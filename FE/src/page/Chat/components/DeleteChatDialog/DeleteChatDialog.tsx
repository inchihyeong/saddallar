import { useEffect, useRef } from "react";
import { useDismissOnBackdropClick } from "../../../../hooks/useDismissOnBackdropClick";
import type { ChatRoom } from "../../api/chatApi";
import style from "./DeleteChatDialog.module.css";

const TITLE_ID = "delete-chat-dialog-title";

interface DeleteChatDialogProps {
  room: ChatRoom | null;
  isDeleting: boolean;
  error: string;
  onConfirm: () => void;
  onCancel: () => void;
}

export default function DeleteChatDialog({
  room,
  isDeleting,
  error,
  onConfirm,
  onCancel,
}: DeleteChatDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) {
      return;
    }

    if (room && !dialog.open) {
      dialog.showModal();
    } else if (!room && dialog.open) {
      dialog.close();
    }
  }, [room]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) {
      return;
    }

    const handleCancel = (event: Event) => {
      if (isDeleting) {
        event.preventDefault();
      }
    };
    const handleClose = () => {
      onCancel();
    };

    dialog.addEventListener("cancel", handleCancel);
    dialog.addEventListener("close", handleClose);

    return () => {
      dialog.removeEventListener("cancel", handleCancel);
      dialog.removeEventListener("close", handleClose);
    };
  }, [isDeleting, onCancel]);

  useDismissOnBackdropClick(dialogRef, onCancel, { enabled: !isDeleting });

  return (
    <dialog ref={dialogRef} className={style.dialog} aria-labelledby={TITLE_ID}>
      <h2 id={TITLE_ID} className={style.title}>
        채팅방을 삭제할까요?
      </h2>
      <p className={style.description}>
        <strong className={style.roomTitle}>{room?.chatTitle}</strong> 대화가
        목록에서 사라집니다.
      </p>

      {error && (
        <p className={style.error} role="alert">
          {error}
        </p>
      )}

      <div className={style.actions}>
        <button
          type="button"
          className={style.cancelButton}
          onClick={onCancel}
          disabled={isDeleting}
        >
          취소
        </button>
        <button
          type="button"
          className={style.confirmButton}
          onClick={onConfirm}
          disabled={isDeleting}
        >
          {isDeleting ? "삭제 중…" : "삭제"}
        </button>
      </div>
    </dialog>
  );
}
