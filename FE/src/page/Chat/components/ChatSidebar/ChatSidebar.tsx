import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  ChevronRight,
  Clock,
  LogOut,
  PanelLeftClose,
  Plus,
  ReceiptText,
  Search,
  User,
  X,
} from "lucide-react";
import logo from "../../../../assets/logo.svg";
import type { ChatRoom } from "../../api/chatApi";
import ChatRoomItem from "../ChatRoomItem/ChatRoomItem";
import { useInfiniteScroll } from "../../../../hooks/useInfiniteScroll";
import { useAuthStore } from "../../../../store/authStore";
import style from "./ChatSidebar.module.css";

const SKELETON_ROWS = [1, 2, 3, 4, 5];

const QUICK_START = [
  { icon: Clock, label: "내 투자 현황", path: "/mypage" },
  { icon: ReceiptText, label: "주문·체결 내역", path: "/orders" },
];

interface ChatSidebarProps {
  rooms: ChatRoom[];
  isLoading: boolean;
  error: string;
  onRetry: () => void;
  hasNext: boolean;
  isLoadingMore: boolean;
  loadMoreError: string;
  onLoadMore: () => void;
  activeChatId: number | null;
  openMenuChatId: number | null;
  onOpenRoomMenu: (room: ChatRoom, anchor: HTMLElement) => void;
  onCloseRoomMenu: () => void;
  editing: { chatId: number; initialTitle: string } | null;
  renameErrorChatId: number | null;
  onSubmitRoomTitle: (room: ChatRoom, title: string) => void;
  onCancelRoomEdit: () => void;
  onRetryRoomRename: (room: ChatRoom) => void;
  onSelectRoom: (chatId: number) => void;
  onNewChat: () => void;
  onBrandClick: () => void;
  onCollapse: () => void;
  onLogout: () => void;
  isLoggingOut: boolean;
  width: number;
  minWidth: number;
  maxWidth: number;
  onResizeStart: () => void;
  onResizeKeyDown: (event: React.KeyboardEvent) => void;
}

export default function ChatSidebar({
  rooms,
  isLoading,
  error,
  onRetry,
  hasNext,
  isLoadingMore,
  loadMoreError,
  onLoadMore,
  activeChatId,
  openMenuChatId,
  onOpenRoomMenu,
  onCloseRoomMenu,
  editing,
  renameErrorChatId,
  onSubmitRoomTitle,
  onCancelRoomEdit,
  onRetryRoomRename,
  onSelectRoom,
  onNewChat,
  onBrandClick,
  onCollapse,
  onLogout,
  isLoggingOut,
  width,
  minWidth,
  maxWidth,
  onResizeStart,
  onResizeKeyDown,
}: ChatSidebarProps) {
  const navigate = useNavigate();
  const user = useAuthStore((state) => state.user);
  const profileImg = user?.profileImg ?? "";
  const [brokenProfileImg, setBrokenProfileImg] = useState<string | null>(null);
  const [isUserMenuOpen, setIsUserMenuOpen] = useState(false);
  const userAreaRef = useRef<HTMLDivElement>(null);
  const recentSectionRef = useRef<HTMLElement>(null);
  const [isSearchOpen, setIsSearchOpen] = useState(false);
  const [query, setQuery] = useState("");
  const searchInputRef = useRef<HTMLInputElement>(null);

  const keyword = query.trim().toLowerCase();
  const visibleRooms = useMemo(() => {
    if (!keyword) {
      return rooms;
    }
    return rooms.filter((room) => room.chatTitle.toLowerCase().includes(keyword));
  }, [rooms, keyword]);

  const toggleSearch = () => {
    if (isSearchOpen) {
      closeSearch();
      return;
    }
    setIsSearchOpen(true);
    requestAnimationFrame(() => searchInputRef.current?.focus());
  };

  const closeSearch = () => {
    setIsSearchOpen(false);
    setQuery("");
  };

  const clearQuery = () => {
    setQuery("");
    searchInputRef.current?.focus();
  };

  const sentinelRef = useInfiniteScroll({
    hasNext,
    isLoading: isLoadingMore,
    disabled: Boolean(loadMoreError),
    rootRef: recentSectionRef,
    onLoadMore,
  });

  useEffect(() => {
    if (!isUserMenuOpen) {
      return;
    }

    const handlePointerDown = (event: PointerEvent) => {
      if (!userAreaRef.current?.contains(event.target as Node)) {
        setIsUserMenuOpen(false);
      }
    };
    const handleEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setIsUserMenuOpen(false);
      }
    };

    document.addEventListener("pointerdown", handlePointerDown);
    document.addEventListener("keydown", handleEscape);

    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
      document.removeEventListener("keydown", handleEscape);
    };
  }, [isUserMenuOpen]);

  return (
    <aside className={style.sidebar} style={{ width }}>
      <div className={style.header}>
        <button
          type="button"
          className={style.brand}
          aria-label="새 대화로 이동"
          onClick={onBrandClick}
        >
          <img className={style.logo} src={logo} alt="" />
          <span className={style.brandName}>사달라</span>
        </button>

        <div className={style.headerActions}>
          <button
            type="button"
            className={style.iconButton}
            aria-label={isSearchOpen ? "검색 닫기" : "대화 검색"}
            aria-expanded={isSearchOpen}
            onClick={toggleSearch}
          >
            <Search size={18} />
          </button>
          <button
            type="button"
            className={style.iconButton}
            aria-label="사이드바 접기"
            onClick={onCollapse}
          >
            <PanelLeftClose size={18} />
          </button>
        </div>
      </div>

      <button type="button" className={style.newChat} onClick={onNewChat}>
        <Plus size={18} />
        새 대화
      </button>

      {isSearchOpen && (
        <div className={style.searchField}>
          <Search size={16} aria-hidden="true" />
          <input
            ref={searchInputRef}
            type="search"
            className={style.searchInput}
            value={query}
            placeholder="대화 검색"
            aria-label="대화 검색"
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Escape") {
                closeSearch();
              }
            }}
          />
          {query && (
            <button
              type="button"
              className={style.searchClear}
              aria-label="검색어 지우기"
              onClick={clearQuery}
            >
              <X size={14} />
            </button>
          )}
        </div>
      )}

      <nav className={style.section} aria-label="빠른 시작">
        <p className={style.sectionLabel}>빠른 시작</p>
        <ul className={style.list}>
          {QUICK_START.map(({ icon: Icon, label, path }) => (
            <li key={label}>
              <button
                type="button"
                className={style.item}
                onClick={() => navigate(path)}
              >
                <Icon className={style.itemIcon} size={16} />
                <span className={style.itemLabel}>{label}</span>
              </button>
            </li>
          ))}
        </ul>
      </nav>

      <div className={style.divider} />

      <section
        className={style.recentSection}
        aria-label="최근 대화"
        ref={recentSectionRef}
      >
        <p className={style.sectionLabel}>최근 대화</p>

        {isLoading ? (
          <ul className={style.list} aria-label="불러오는 중">
            {SKELETON_ROWS.map((row) => (
              <li key={row} className={style.skeleton} />
            ))}
          </ul>
        ) : error ? (
          <div className={style.errorBox}>
            <p className={style.errorText}>{error}</p>
            <button type="button" className={style.retryButton} onClick={onRetry}>
              다시 시도
            </button>
          </div>
        ) : visibleRooms.length === 0 ? (
          <p className={style.emptyState}>
            {keyword ? "검색 결과가 없어요." : "아직 대화가 없어요."}
          </p>
        ) : (
          <>
            <ul className={style.list}>
              {visibleRooms.map((room) => (
                <ChatRoomItem
                  key={room.chatId}
                  room={room}
                  isActive={room.chatId === activeChatId}
                  isMenuOpen={room.chatId === openMenuChatId}
                  editingTitle={
                    editing?.chatId === room.chatId ? editing.initialTitle : null
                  }
                  hasRenameError={room.chatId === renameErrorChatId}
                  onSelect={onSelectRoom}
                  onOpenMenu={onOpenRoomMenu}
                  onCloseMenu={onCloseRoomMenu}
                  onSubmitTitle={onSubmitRoomTitle}
                  onCancelEdit={onCancelRoomEdit}
                  onRetryRename={onRetryRoomRename}
                />
              ))}
            </ul>

            {loadMoreError ? (
              <div className={style.errorBox}>
                <p className={style.errorText}>{loadMoreError}</p>
                <button
                  type="button"
                  className={style.retryButton}
                  onClick={onLoadMore}
                >
                  다시 시도
                </button>
              </div>
            ) : (
              <>
                {isLoadingMore && (
                  <p className={style.loadingMore} role="status">
                    불러오는 중…
                  </p>
                )}
                {hasNext && (
                  <div
                    className={style.sentinel}
                    ref={sentinelRef}
                    aria-hidden="true"
                  />
                )}
              </>
            )}
          </>
        )}
      </section>

      <div className={style.divider} />

      <div className={style.userArea} ref={userAreaRef}>
        {isUserMenuOpen && (
          <div className={style.userMenu} role="menu" aria-label="사용자 메뉴">
            <button
              type="button"
              role="menuitem"
              className={style.userMenuItem}
              onClick={() => navigate("/mypage")}
            >
              <User size={16} />
              내 정보
            </button>
            <button
              type="button"
              role="menuitem"
              className={style.userMenuItem}
              onClick={onLogout}
              disabled={isLoggingOut}
            >
              <LogOut size={16} />
              {isLoggingOut ? "로그아웃 중…" : "로그아웃"}
            </button>
          </div>
        )}

        <button
          type="button"
          className={style.user}
          aria-haspopup="menu"
          aria-expanded={isUserMenuOpen}
          onClick={() => setIsUserMenuOpen((open) => !open)}
        >
          <span className={style.avatar}>
            {profileImg && brokenProfileImg !== profileImg ? (
              <img
                className={style.avatarImage}
                src={profileImg}
                alt=""
                referrerPolicy="no-referrer"
                onError={() => setBrokenProfileImg(profileImg)}
              />
            ) : (
              <User size={18} />
            )}
          </span>
          <span className={style.userText}>
            <span className={style.userName}>{user?.name ?? "게스트"}</span>
          </span>
          <ChevronRight
            className={`${style.userChevron} ${
              isUserMenuOpen ? style.userChevronOpen : ""
            }`}
            size={16}
          />
        </button>
      </div>

      <div
        className={style.resizeHandle}
        role="separator"
        aria-orientation="vertical"
        aria-label="사이드바 너비 조절"
        aria-valuenow={width}
        aria-valuemin={minWidth}
        aria-valuemax={maxWidth}
        tabIndex={0}
        onMouseDown={onResizeStart}
        onKeyDown={onResizeKeyDown}
      />
    </aside>
  );
}
