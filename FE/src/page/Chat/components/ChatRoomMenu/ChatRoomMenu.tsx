import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Pencil, Trash2 } from "lucide-react";
import type { ChatRoom } from "../../api/chatApi";
import style from "./ChatRoomMenu.module.css";

const GAP = 4;
const SCREEN_PADDING = 8;
const OFFSCREEN = -9999;

interface ChatRoomMenuProps {
  room: ChatRoom;
  anchor: HTMLElement;
  onRename: (room: ChatRoom) => void;
  onDelete: (room: ChatRoom) => void;
  onClose: () => void;
}

export default function ChatRoomMenu({
  room,
  anchor,
  onRename,
  onDelete,
  onClose,
}: ChatRoomMenuProps) {
  const menuRef = useRef<HTMLDivElement>(null);
  const [position, setPosition] = useState({ top: OFFSCREEN, left: OFFSCREEN });

  useLayoutEffect(() => {
    const menu = menuRef.current;
    if (!menu) {
      return;
    }

    const anchorRect = anchor.getBoundingClientRect();
    const { width, height } = menu.getBoundingClientRect();

    const below = anchorRect.bottom + GAP;
    const fitsBelow = below + height <= window.innerHeight - SCREEN_PADDING;
    const top = fitsBelow ? below : anchorRect.top - height - GAP;

    const left = Math.min(
      Math.max(anchorRect.right - width, SCREEN_PADDING),
      window.innerWidth - width - SCREEN_PADDING,
    );

    setPosition({
      top: Math.max(SCREEN_PADDING, top),
      left: Math.max(SCREEN_PADDING, left),
    });

    menu.querySelector<HTMLButtonElement>("button")?.focus();
  }, [anchor]);

  useEffect(() => {
    const closeAndRestoreFocus = () => {
      if (document.body.contains(anchor)) {
        anchor.focus();
      }
      onClose();
    };

    const handlePointerDown = (event: PointerEvent) => {
      const target = event.target as HTMLElement;

      if (menuRef.current?.contains(target)) {
        return;
      }
      if (target.closest("[data-room-menu-trigger]")) {
        return;
      }

      onClose();
    };

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        closeAndRestoreFocus();
      }
    };

    document.addEventListener("pointerdown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    window.addEventListener("scroll", onClose, true);
    window.addEventListener("resize", onClose);

    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("scroll", onClose, true);
      window.removeEventListener("resize", onClose);
    };
  }, [anchor, onClose]);

  return (
    <div
      ref={menuRef}
      className={style.menu}
      style={{ top: position.top, left: position.left }}
      role="menu"
      aria-label={`${room.chatTitle} 메뉴`}
    >
      <button
        type="button"
        role="menuitem"
        className={style.renameItem}
        onClick={() => onRename(room)}
      >
        <Pencil size={16} />
        이름 변경
      </button>
      <button
        type="button"
        role="menuitem"
        className={style.deleteItem}
        onClick={() => onDelete(room)}
      >
        <Trash2 size={16} />
        삭제
      </button>
    </div>
  );
}
