import { Fragment, useCallback, useState } from "react";
import { ArrowRight, PanelLeftOpen } from "lucide-react";
import logo from "../../../assets/logo.svg";
import { SERVER_EVENT } from "../../../api/eventStream";
import { useInfiniteScroll } from "../../../hooks/useInfiniteScroll";
import { useLogout } from "../../../hooks/useLogout";
import { useServerEvent } from "../../../hooks/useServerEvent";
import ChatComposer from "../components/ChatComposer/ChatComposer";
import AiProgressIndicator from "../components/AiProgressIndicator/AiProgressIndicator";
import ChatMessageItem from "../components/ChatMessageItem/ChatMessageItem";
import ChatRoomMenu from "../components/ChatRoomMenu/ChatRoomMenu";
import DeleteChatDialog from "../components/DeleteChatDialog/DeleteChatDialog";
import ChatSidebar from "../components/ChatSidebar/ChatSidebar";
import { MESSAGE_MAX_LENGTH, type ChatRoom } from "../api/chatApi";
import { useActiveChatId } from "../hooks/useActiveChatId";
import { useChatMessages } from "../hooks/useChatMessages";
import { useChatRooms } from "../hooks/useChatRooms";
import { useConversationScroll } from "../hooks/useConversationScroll";
import { useDeleteChatRoom } from "../hooks/useDeleteChatRoom";
import { useRenameChatRoom } from "../hooks/useRenameChatRoom";
import { useCreateChatRoom } from "../hooks/useCreateChatRoom";
import { useSidebarWidth } from "../hooks/useSidebarWidth";
import style from "../css/Chat.module.css";
import { SUGGESTED_QUESTIONS } from "../../../data/exampleQuestions";
import BackgroundGlow from "../../../components/BackgroundGlow/BackgroundGlow";
import { parseServerTime } from "../../../utils/serverTime";

const formatDateLabel = (isoString: string) => {
  const date = parseServerTime(isoString);
  const today = new Date();

  if (date.toDateString() === today.toDateString()) {
    return "오늘";
  }

  const yesterday = new Date(today);
  yesterday.setDate(today.getDate() - 1);

  if (date.toDateString() === yesterday.toDateString()) {
    return "어제";
  }

  if (date.getFullYear() !== today.getFullYear()) {
    return date.toLocaleDateString("ko-KR", {
      year: "numeric",
      month: "long",
      day: "numeric",
    });
  }

  return date.toLocaleDateString("ko-KR", { month: "long", day: "numeric" });
};

const isSameDay = (left: string, right: string) =>
  parseServerTime(left).toDateString() === parseServerTime(right).toDateString();

interface ChatDesktopProps {
  initialDraft?: string;
}

export default function ChatDesktop({ initialDraft = "" }: ChatDesktopProps) {
  const [isSidebarOpen, setIsSidebarOpen] = useState(
    () => !window.matchMedia("(max-width: 768px)").matches,
  );
  // URL(/chat/:chatId) 이 진실이다. state 로 두면 새로고침에 방이 날아간다.
  const [activeChatId, setActiveChatId] = useActiveChatId();
  const [glowRound, setGlowRound] = useState(0);
  const [draft, setDraft] = useState(() =>
    initialDraft.slice(0, MESSAGE_MAX_LENGTH),
  );
  const [replyDraft, setReplyDraft] = useState("");
  const [menuTarget, setMenuTarget] = useState<{
    room: ChatRoom;
    anchor: HTMLElement;
  } | null>(null);
  const [roomToDelete, setRoomToDelete] = useState<ChatRoom | null>(null);
  const [editing, setEditing] = useState<{
    chatId: number;
    initialTitle: string;
  } | null>(null);
  const [renameError, setRenameError] = useState<{
    chatId: number;
    title: string;
  } | null>(null);

  const {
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
  } = useChatRooms();
  const {
    createRoom,
    isCreating,
    error: createError,
    clearError,
  } = useCreateChatRoom();
  const {
    deleteRoom,
    isDeleting,
    error: deleteError,
    clearError: clearDeleteError,
  } = useDeleteChatRoom();
  const { rename, renamingChatIds } = useRenameChatRoom();
  const {
    messages,
    isLoading: isMessagesLoading,
    error: messagesError,
    retry: retryMessages,
    hasOlder,
    isLoadingOlder,
    olderError,
    loadOlder,
    isSending,
    send,
    resend,
    isAwaitingReply,
    replyError,
    canRetryReply,
    retryReply,
    aiProgress,
    submitOrder,
    submittingApprovalIds,
    rejectOrder,
    decliningApprovalIds,
    checkOrderStatus,
    checkingApprovalIds,
    orderErrors,
    streamingMessageIds,
    finishStreaming,
  } = useChatMessages(activeChatId);
  const { logout, isLoggingOut } = useLogout();
  const {
    width,
    isResizing,
    startResize,
    handleKeyDown,
    MIN_WIDTH,
    MAX_WIDTH,
  } = useSidebarWidth();

  const { containerRef: messagesRef, followBottom } = useConversationScroll(
    activeChatId,
    messages,
    isAwaitingReply,
  );
  const olderSentinelRef = useInfiniteScroll({
    hasNext: hasOlder,
    isLoading: isLoadingOlder,
    disabled: isMessagesLoading || Boolean(olderError),
    rootRef: messagesRef,
    onLoadMore: loadOlder,
  });

  useServerEvent(SERVER_EVENT.RECONNECTED, retryMessages);

  const activeRoom = rooms.find((room) => room.chatId === activeChatId);

  const openRoomMenu = useCallback((room: ChatRoom, anchor: HTMLElement) => {
    setMenuTarget({ room, anchor });
  }, []);

  const closeRoomMenu = useCallback(() => {
    setMenuTarget(null);
  }, []);

  const startRename = useCallback(
    (room: ChatRoom) => {
      setMenuTarget(null);

      if (renamingChatIds.has(room.chatId)) {
        return;
      }

      setRenameError((current) =>
        current?.chatId === room.chatId ? null : current,
      );
      setEditing({ chatId: room.chatId, initialTitle: room.chatTitle });
    },
    [renamingChatIds],
  );

  const cancelRename = useCallback(() => {
    setEditing(null);
  }, []);

  const submitRename = useCallback(
    async (room: ChatRoom, requestedTitle: string) => {
      setEditing(null);

      const title = requestedTitle.trim();

      if (title === "" || title === room.chatTitle) {
        return;
      }

      setRenameError((current) =>
        current?.chatId === room.chatId ? null : current,
      );
      updateRoomTitle(room.chatId, title);

      const result = await rename(room.chatId, title);

      if (result.status === "renamed") {
        updateRoomTitle(room.chatId, result.room.chatTitle, title);
        return;
      }

      if (result.status === "not-found") {
        removeRoom(room.chatId);
        setActiveChatId((current) => (current === room.chatId ? null : current));
        return;
      }

      updateRoomTitle(room.chatId, room.chatTitle, title);

      if (result.status === "failed") {
        setRenameError({ chatId: room.chatId, title });
      }
    },
    [rename, removeRoom, updateRoomTitle, setActiveChatId],
  );

  const retryRename = useCallback(
    (room: ChatRoom) => {
      const attemptedTitle =
        renameError?.chatId === room.chatId ? renameError.title : room.chatTitle;

      setRenameError(null);
      setEditing({ chatId: room.chatId, initialTitle: attemptedTitle });
    },
    [renameError],
  );

  const requestDelete = useCallback((room: ChatRoom) => {
    setMenuTarget(null);
    setRoomToDelete(room);
  }, []);

  const confirmDelete = useCallback(async () => {
    if (!roomToDelete) {
      return;
    }

    const { chatId } = roomToDelete;
    const deleted = await deleteRoom(chatId);

    if (!deleted) {
      return;
    }

    removeRoom(chatId);
    setActiveChatId((current) => (current === chatId ? null : current));
    setEditing((current) => (current?.chatId === chatId ? null : current));
    setRenameError((current) => (current?.chatId === chatId ? null : current));
    setRoomToDelete(null);
  }, [roomToDelete, deleteRoom, removeRoom, setActiveChatId]);

  const closeDeleteDialog = useCallback(() => {
    setRoomToDelete(null);
    clearDeleteError();
  }, [clearDeleteError]);

  const selectRoom = (chatId: number) => {
    if (chatId !== activeChatId) {
      setReplyDraft("");
    }
    setActiveChatId(chatId);
  };

  const startNewChat = () => {
    setActiveChatId(null);
    setGlowRound((round) => round + 1);
    setDraft("");
    setReplyDraft("");
    clearError();
  };

  const goToNewChat = () => {
    if (activeChatId !== null) {
      startNewChat();
    }
  };

  const submitNewChat = async () => {
    const message = draft.trim();
    const room = await createRoom(message);

    if (!room) {
      return;
    }

    addRoom({
      chatId: room.chatId,
      chatTitle: room.chatTitle,
      createdAt: room.createdAt,
    });
    setActiveChatId(room.chatId);
    setReplyDraft("");
    setDraft("");
    send(room.chatId, message);
  };

  const submitReply = () => {
    const content = replyDraft.trim();

    if (activeChatId === null || content === "") {
      return;
    }

    if (send(activeChatId, content)) {
      setReplyDraft("");
    }
  };

  return (
    <div
      className={`${style.page} ${isResizing ? style.resizing : ""} ${
        isSidebarOpen ? "" : style.sidebarClosed
      }`}
    >
      {isSidebarOpen ? (
        <ChatSidebar
          rooms={rooms}
          isLoading={isLoading}
          error={error}
          onRetry={retry}
          hasNext={hasNext}
          isLoadingMore={isLoadingMore}
          loadMoreError={loadMoreError}
          onLoadMore={loadMore}
          activeChatId={activeChatId}
          openMenuChatId={menuTarget?.room.chatId ?? null}
          onOpenRoomMenu={openRoomMenu}
          onCloseRoomMenu={closeRoomMenu}
          editing={editing}
          renameErrorChatId={renameError?.chatId ?? null}
          onSubmitRoomTitle={submitRename}
          onCancelRoomEdit={cancelRename}
          onRetryRoomRename={retryRename}
          onSelectRoom={selectRoom}
          onNewChat={startNewChat}
          onBrandClick={goToNewChat}
          onCollapse={() => setIsSidebarOpen(false)}
          onLogout={logout}
          isLoggingOut={isLoggingOut}
          width={width}
          minWidth={MIN_WIDTH}
          maxWidth={MAX_WIDTH}
          onResizeStart={startResize}
          onResizeKeyDown={handleKeyDown}
        />
      ) : (
        <button
          type="button"
          className={style.openButton}
          aria-label="사이드바 열기"
          onClick={() => setIsSidebarOpen(true)}
        >
          <PanelLeftOpen size={20} />
        </button>
      )}

      <main
        className={`${style.main} ${
          activeChatId === null ? "" : style.mainConversation
        }`}
      >
        {activeChatId === null && <BackgroundGlow key={glowRound} />}
        {activeChatId === null ? (
          <div className={style.newChat}>
            <img className={style.logo} src={logo} alt="" />
            <h1 className={style.headline}>무엇을 도와드릴까요?</h1>
            <p className={style.subCopy}>
              궁금한 시장 이야기부터 주문 준비까지, 편하게 말해보세요.
            </p>

            <ChatComposer
              className={style.newChatComposer}
              value={draft}
              onChange={setDraft}
              onSubmit={submitNewChat}
              placeholder="사달라에게 투자 관련 요청을 말해보세요"
              isSubmitting={isCreating}
              maxLength={MESSAGE_MAX_LENGTH}
            />

            {createError && (
              <p className={style.errorText} role="alert">
                {createError}
              </p>
            )}

            <ul className={style.suggestions}>
              {SUGGESTED_QUESTIONS.map((suggestion) => (
                <li key={suggestion}>
                  <button
                    type="button"
                    className={style.suggestion}
                    onClick={() => setDraft(suggestion)}
                    disabled={isCreating}
                  >
                    <span className={style.suggestionText}>{suggestion}</span>
                    <ArrowRight className={style.suggestionArrow} size={18} />
                  </button>
                </li>
              ))}
            </ul>

            <p className={style.footerNote}>
              사달라는 투자 정보와 주식 매매를 돕는 서비스입니다.
              <br />
              매매를 권유하거나 강요하지 않으며, 투자 판단과 책임은 본인에게
              있습니다.
            </p>
          </div>
        ) : (
          <section className={style.conversation}>
            <header className={style.conversationHeader}>
              <h1 className={style.conversationTitle}>
                {activeRoom?.chatTitle}
              </h1>
            </header>

            <div className={style.messages} ref={messagesRef}>
              <div className={style.messagesInner}>
                {hasOlder && (
                  <div className={style.olderSlot}>
                    {olderError ? (
                      <>
                        <span>{olderError}</span>
                        <button
                          type="button"
                          className={style.inlineRetry}
                          onClick={loadOlder}
                        >
                          다시 시도
                        </button>
                      </>
                    ) : isLoadingOlder ? (
                      <span role="status">이전 대화를 불러오는 중…</span>
                    ) : (
                      <div
                        className={style.olderSentinel}
                        ref={olderSentinelRef}
                        aria-hidden="true"
                      />
                    )}
                  </div>
                )}

                {messagesError && (
                  <div className={style.conversationError} role="alert">
                    <span>{messagesError}</span>
                    <button
                      type="button"
                      className={style.inlineRetry}
                      onClick={retryMessages}
                    >
                      다시 시도
                    </button>
                  </div>
                )}

                {messages.length > 0 ? (
                  <ul className={style.messageList}>
                    {messages.map((message, index) => (
                      <Fragment key={message.key}>
                        {(index === 0 ||
                          !isSameDay(
                            messages[index - 1].createdAt,
                            message.createdAt,
                          )) && (
                          <li className={style.dateDivider}>
                            {formatDateLabel(message.createdAt)}
                          </li>
                        )}
                        <ChatMessageItem
                          message={message}
                          onResend={resend}
                          isSubmittingOrder={
                            message.approval !== null &&
                            submittingApprovalIds.has(message.approval.approvalId)
                          }
                          orderFailure={
                            message.approval === null
                              ? null
                              : (orderErrors[message.approval.approvalId] ??
                                null)
                          }
                          isDecliningOrder={
                            message.approval !== null &&
                            decliningApprovalIds.has(message.approval.approvalId)
                          }
                          onConfirmOrder={submitOrder}
                          onDeclineOrder={rejectOrder}
                          isCheckingOrder={
                            message.approval !== null &&
                            checkingApprovalIds.has(message.approval.approvalId)
                          }
                          onCheckOrder={checkOrderStatus}
                          isStreaming={streamingMessageIds.has(message.messageId)}
                          onStreamEnd={finishStreaming}
                          onStreamGrow={followBottom}
                        />
                      </Fragment>
                    ))}
                  </ul>
                ) : isMessagesLoading ? (
                  <p className={style.emptyConversation} role="status">
                    대화를 불러오고 있어요…
                  </p>
                ) : messagesError ? null : (
                  <p className={style.emptyConversation}>
                    아직 대화 내용이 없어요.
                  </p>
                )}

                {isAwaitingReply && (
                  <AiProgressIndicator progress={aiProgress} />
                )}

                {replyError && (
                  <div className={style.conversationError} role="alert">
                    <span>{replyError}</span>
                    {canRetryReply && (
                      <button
                        type="button"
                        className={style.inlineRetry}
                        onClick={retryReply}
                      >
                        다시 불러오기
                      </button>
                    )}
                  </div>
                )}
              </div>
            </div>

            <div className={style.conversationFooter}>
              <div className={style.conversationFooterInner}>
                <ChatComposer
                  value={replyDraft}
                  onChange={setReplyDraft}
                  onSubmit={submitReply}
                  placeholder="추가로 궁금한 점을 말해보세요"
                  isSubmitting={isSending}
                  maxLength={MESSAGE_MAX_LENGTH}
                />
                <p className={style.conversationNote}>
                  사달라는 투자 정보와 주식 매매를 돕는 서비스입니다. 매매를
                  권유하거나 강요하지 않으며, 투자 판단과 책임은 본인에게
                  있습니다.
                </p>
              </div>
            </div>
          </section>
        )}
      </main>

      {menuTarget && (
        <ChatRoomMenu
          room={menuTarget.room}
          anchor={menuTarget.anchor}
          onRename={startRename}
          onDelete={requestDelete}
          onClose={closeRoomMenu}
        />
      )}

      <DeleteChatDialog
        room={roomToDelete}
        isDeleting={isDeleting}
        error={deleteError}
        onConfirm={confirmDelete}
        onCancel={closeDeleteDialog}
      />
    </div>
  );
}
