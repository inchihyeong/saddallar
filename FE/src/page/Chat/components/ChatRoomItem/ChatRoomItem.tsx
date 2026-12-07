import { useEffect, useRef, useState } from "react";
import { Ellipsis } from "lucide-react";
import { CHAT_TITLE_MAX_LENGTH, type ChatRoom } from "../../api/chatApi";
import style from "./ChatRoomItem.module.css";

interface ChatRoomItemProps {
  room: ChatRoom;
  isActive: boolean;
  isMenuOpen: boolean;
  editingTitle: string | null;
  hasRenameError: boolean;
  onSelect: (chatId: number) => void;
  onOpenMenu: (room: ChatRoom, anchor: HTMLElement) => void;
  onCloseMenu: () => void;
  onSubmitTitle: (room: ChatRoom, title: string) => void;
  onCancelEdit: () => void;
  onRetryRename: (room: ChatRoom) => void;
}

interface TitleEditorProps {
  initialTitle: string;
  label: string;
  onFinish: (title: string | null, viaKeyboard: boolean) => void;
}

const limitTitle = (value: string) =>
  Array.from(value).slice(0, CHAT_TITLE_MAX_LENGTH).join("");

function TitleEditor({ initialTitle, label, onFinish }: TitleEditorProps) {
  const [draft, setDraft] = useState(initialTitle);
  const inputRef = useRef<HTMLInputElement>(null);
  const finishedRef = useRef(false);

  useEffect(() => {
    inputRef.current?.focus();
    inputRef.current?.select();
  }, []);

  const finish = (title: string | null, viaKeyboard: boolean) => {
    if (finishedRef.current) {
      return;
    }
    finishedRef.current = true;
    onFinish(title, viaKeyboard);
  };

  return (
    <input
      ref={inputRef}
      className={style.titleInput}
      value={draft}
      aria-label={label}
      onChange={(event) => setDraft(limitTitle(event.target.value))}
      onKeyDown={(event) => {
        if (event.nativeEvent.isComposing) {
          return;
        }
        if (event.key === "Enter") {
          event.preventDefault();
          finish(draft, true);
        } else if (event.key === "Escape") {
          event.preventDefault();
          finish(null, true);
        }
      }}
      onBlur={() => finish(draft, false)}
    />
  );
}

export default function ChatRoomItem({
  room,
  isActive,
  isMenuOpen,
  editingTitle,
  hasRenameError,
  onSelect,
  onOpenMenu,
  onCloseMenu,
  onSubmitTitle,
  onCancelEdit,
  onRetryRename,
}: ChatRoomItemProps) {
  const isEditing = editingTitle !== null;
  const titleButtonRef = useRef<HTMLButtonElement>(null);
  const restoreFocusRef = useRef(false);

  useEffect(() => {
    if (!isEditing && restoreFocusRef.current) {
      restoreFocusRef.current = false;
      titleButtonRef.current?.focus();
    }
  }, [isEditing]);

  const finishEditing = (title: string | null, viaKeyboard: boolean) => {
    restoreFocusRef.current = viaKeyboard;

    if (title === null) {
      onCancelEdit();
      return;
    }
    onSubmitTitle(room, title);
  };

  return (
    <li className={style.container}>
      <div className={`${style.row} ${isMenuOpen ? style.rowMenuOpen : ""}`}>
        {isEditing ? (
          <TitleEditor
            initialTitle={editingTitle}
            label={`${room.chatTitle} 새 이름`}
            onFinish={finishEditing}
          />
        ) : (
          <>
            <button
              ref={titleButtonRef}
              type="button"
              className={`${style.item} ${isActive ? style.active : ""}`}
              aria-current={isActive ? "page" : undefined}
              onClick={() => onSelect(room.chatId)}
            >
              <span className={style.title}>{room.chatTitle}</span>
            </button>

            <button
              type="button"
              className={style.menuButton}
              data-room-menu-trigger=""
              aria-label={`${room.chatTitle} 메뉴 열기`}
              aria-haspopup="menu"
              aria-expanded={isMenuOpen}
              onClick={(event) => {
                if (isMenuOpen) {
                  onCloseMenu();
                  return;
                }
                onOpenMenu(room, event.currentTarget);
              }}
            >
              <Ellipsis size={16} />
            </button>
          </>
        )}
      </div>

      {hasRenameError && !isEditing && (
        <div className={style.renameError} role="alert">
          <span>이름을 바꾸지 못했어요.</span>
          <button
            type="button"
            className={style.renameRetry}
            onClick={() => onRetryRename(room)}
          >
            다시 시도
          </button>
        </div>
      )}
    </li>
  );
}
