import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowRight, ChevronRight, MessageSquarePlus, PanelLeft, Pencil, Plus, ReceiptText, Search, Settings, Trash2, Wallet, X } from "lucide-react";
import { useNavigate } from "react-router-dom";
import logo from "../../../assets/logo.svg";
import { SERVER_EVENT } from "../../../api/eventStream";
import { useConnectedAccount } from "../../../hooks/useConnectedAccount";
import { useInfiniteScroll } from "../../../hooks/useInfiniteScroll";
import { useServerEvent } from "../../../hooks/useServerEvent";
import BottomSheet from "../../../mobile/components/BottomSheet/BottomSheet";
import Carousel from "../../../mobile/components/Carousel/Carousel";
import Drawer from "../../../mobile/components/Drawer/Drawer";
import { useToast } from "../../../mobile/components/Toast/ToastContext";
import ChatComposer from "../components/ChatComposer/ChatComposer";
import AiProgressIndicator from "../components/AiProgressIndicator/AiProgressIndicator";
import ChatMessageItem from "../components/ChatMessageItem/ChatMessageItem";
import { MESSAGE_MAX_LENGTH, type ChatRoom } from "../api/chatApi";
import { useActiveChatId } from "../hooks/useActiveChatId";
import { useChatMessages } from "../hooks/useChatMessages";
import { useChatRooms } from "../hooks/useChatRooms";
import { useConversationScroll } from "../hooks/useConversationScroll";
import { useCreateChatRoom } from "../hooks/useCreateChatRoom";
import { useDeleteChatRoom } from "../hooks/useDeleteChatRoom";
import { useRenameChatRoom } from "../hooks/useRenameChatRoom";
import style from "../css/Chat.mobile.module.css";
// 랜딩과 같은 목록을 쓴다.
import { SUGGESTED_QUESTIONS } from "../../../data/exampleQuestions";
import BackgroundGlow from "../../../components/BackgroundGlow/BackgroundGlow";
import NotificationBell from "../../../components/Notifications/NotificationBell";
import { parseServerTime } from "../../../utils/serverTime";

const formatDateLabel = (isoString: string) => {
  const date = parseServerTime(isoString);
  const today = new Date();

  if (date.toDateString() === today.toDateString()) return "오늘";

  const yesterday = new Date(today);
  yesterday.setDate(today.getDate() - 1);
  if (date.toDateString() === yesterday.toDateString()) return "어제";

  if (date.getFullYear() !== today.getFullYear()) {
    return date.toLocaleDateString("ko-KR", { year: "numeric", month: "long", day: "numeric" });
  }
  return date.toLocaleDateString("ko-KR", { month: "long", day: "numeric" });
};

const isSameDay = (left: string, right: string) =>
  parseServerTime(left).toDateString() === parseServerTime(right).toDateString();

interface ChatMobileProps {
  initialDraft?: string;
}

export default function ChatMobile({ initialDraft = "" }: ChatMobileProps) {
  const navigate = useNavigate();
  // URL(/chat/:chatId) 이 진실이다. state 로 두면 새로고침에 방이 날아간다.
  const [activeChatId, setActiveChatId] = useActiveChatId();
  const [glowRound, setGlowRound] = useState(0);
  const [draft, setDraft] = useState(() =>
    initialDraft.slice(0, MESSAGE_MAX_LENGTH),
  );
  const [replyDraft, setReplyDraft] = useState("");

  const [isDrawerOpen, setIsDrawerOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [menuRoom, setMenuRoom] = useState<ChatRoom | null>(null);
  const [roomToDelete, setRoomToDelete] = useState<ChatRoom | null>(null);
  const [renaming, setRenaming] = useState<{ room: ChatRoom; title: string } | null>(null);

  const { showToast } = useToast();
  const { account, status: accountStatus, balance, isBalanceLoading } = useConnectedAccount();
  // useConnectedAccount 는 positions 까지 담은 원본을 준다. 서랍에는 요약만 쓴다.
  const summary = balance?.summary ?? null;

  const {
    rooms, isLoading, error, retry, addRoom, removeRoom, updateRoomTitle,
    hasNext, isLoadingMore, loadMoreError, loadMore,
  } = useChatRooms();
  const { createRoom, isCreating, error: createError, clearError } = useCreateChatRoom();
  const { deleteRoom, isDeleting, error: deleteError, clearError: clearDeleteError } = useDeleteChatRoom();
  const { rename, renamingChatIds } = useRenameChatRoom();
  const {
    messages, isLoading: isMessagesLoading, error: messagesError, retry: retryMessages,
    hasOlder, isLoadingOlder, olderError, loadOlder,
    isSending, send, resend, isAwaitingReply, aiProgress, replyError, canRetryReply, retryReply,
    submitOrder, submittingApprovalIds, rejectOrder, decliningApprovalIds, checkOrderStatus, checkingApprovalIds, orderErrors,
    streamingMessageIds, finishStreaming,
  } = useChatMessages(activeChatId);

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

  // 서랍 속 목록은 뷰포트를 기준으로 관찰한다 — root 가 null 이면 화면 전체가 기준이 된다.
  const viewportRoot = useRef<HTMLElement | null>(null);
  const roomsSentinelRef = useInfiniteScroll({
    hasNext,
    isLoading: isLoadingMore,
    // 검색 중에는 더 불러오지 않는다. 받아 온 목록만 거르는 중이라 페이지를 넘길 맥락이 아니다.
    disabled: !isDrawerOpen || query !== "" || Boolean(loadMoreError),
    rootRef: viewportRoot,
    onLoadMore: loadMore,
  });

  useServerEvent(SERVER_EVENT.RECONNECTED, retryMessages);

  const activeRoom = rooms.find((room) => room.chatId === activeChatId);

  const visibleRooms = useMemo(() => {
    const keyword = query.trim().toLowerCase();
    if (!keyword) return rooms;
    return rooms.filter((room) => room.chatTitle.toLowerCase().includes(keyword));
  }, [rooms, query]);

  // 실패는 전부 토스트 한 곳으로 모은다. 대화 흐름 위에 빨간 블록이 쌓이지 않게.
  const notified = useRef("");
  useEffect(() => {
    const message = createError || messagesError || replyError || deleteError || loadMoreError || error;
    if (!message) {
      notified.current = "";
      return;
    }
    if (notified.current === message) return;
    notified.current = message;
    showToast(message, { tone: "error" });
  }, [createError, messagesError, replyError, deleteError, loadMoreError, error, showToast]);

  const closeDrawer = useCallback(() => {
    setIsDrawerOpen(false);
    setQuery("");
  }, []);

  const selectRoom = useCallback(
    (chatId: number) => {
      setActiveChatId((current) => {
        if (current !== chatId) setReplyDraft("");
        return chatId;
      });
      closeDrawer();
    },
    [closeDrawer, setActiveChatId],
  );

  const startNewChat = useCallback(() => {
    setActiveChatId(null);
    setGlowRound((round) => round + 1);
    setDraft("");
    setReplyDraft("");
    clearError();
    closeDrawer();
  }, [clearError, closeDrawer, setActiveChatId]);

  const submitNewChat = async () => {
    const message = draft.trim();
    const room = await createRoom(message);
    if (!room) return;

    addRoom({ chatId: room.chatId, chatTitle: room.chatTitle, createdAt: room.createdAt });
    setActiveChatId(room.chatId);
    setReplyDraft("");
    setDraft("");
    send(room.chatId, message);
  };

  const submitReply = () => {
    const content = replyDraft.trim();
    if (activeChatId === null || content === "") return;
    if (send(activeChatId, content)) setReplyDraft("");
  };

  const submitRename = async () => {
    if (!renaming) return;

    const { room } = renaming;
    const title = renaming.title.trim();
    setRenaming(null);

    if (title === "" || title === room.chatTitle) return;

    updateRoomTitle(room.chatId, title);
    const result = await rename(room.chatId, title);

    if (result.status === "renamed") {
      updateRoomTitle(room.chatId, result.room.chatTitle, title);
      showToast("이름을 바꿨어요.", { tone: "success" });
      return;
    }

    if (result.status === "not-found") {
      removeRoom(room.chatId);
      setActiveChatId((current) => (current === room.chatId ? null : current));
      return;
    }

    updateRoomTitle(room.chatId, room.chatTitle, title);
    if (result.status === "failed") {
      showToast("이름을 바꾸지 못했어요.", {
        tone: "error",
        action: { label: "다시 시도", onPress: () => setRenaming({ room, title }) },
      });
    }
  };

  const confirmDelete = async () => {
    if (!roomToDelete) return;

    const { chatId } = roomToDelete;
    if (!(await deleteRoom(chatId))) return;

    removeRoom(chatId);
    setActiveChatId((current) => (current === chatId ? null : current));
    setRoomToDelete(null);
    showToast("대화를 삭제했어요.", { tone: "success" });
  };

  return (
    <div className={style.page}>
      <header className={style.header}>
        <button
          type="button"
          className={style.headerButton}
          aria-label="대화 목록 열기"
          onClick={() => setIsDrawerOpen(true)}
        >
          <PanelLeft size={22} />
        </button>
        <h1 className={style.headerTitle}>{activeRoom?.chatTitle ?? "사달라"}</h1>
        <div className={style.headerActions}>
          {/*
            서랍이 열리면 화면 대부분을 덮지만 오른쪽 끝은 반투명 막만 덮는다.
            알림 버튼이 그 틈으로 비쳐 눌릴 것처럼 보여서, 열려 있는 동안 감춘다.
          */}
          {!isDrawerOpen && <NotificationBell inline />}
          <button
            type="button"
            className={style.headerButton}
            aria-label="새 대화 시작"
            onClick={startNewChat}
          >
            <MessageSquarePlus size={22} />
          </button>
        </div>
      </header>

      {activeChatId === null ? (
        <div className={style.intro}>
          <BackgroundGlow key={glowRound} />
          <div className={style.introTop}>
            <img className={style.introLogo} src={logo} alt="" />
            <h2>무엇을 도와드릴까요?</h2>
            <p>궁금한 시장 이야기부터 주문 준비까지, 편하게 말해보세요.</p>
          </div>

          {/* 제안은 세로로 쌓지 않고 옆으로 넘긴다. 세로로 두면 입력창이 화면 밖으로 밀린다. */}
          <Carousel label="추천 질문" itemWidth="72%" hideDots>
            {SUGGESTED_QUESTIONS.map((suggestion) => (
              <button
                key={suggestion}
                type="button"
                className={style.suggestion}
                onClick={() => setDraft(suggestion)}
                disabled={isCreating}
              >
                <span>{suggestion}</span>
                <ArrowRight size={17} aria-hidden="true" />
              </button>
            ))}
          </Carousel>
        </div>
      ) : (
        <div className={style.messages} ref={messagesRef}>
          <div className={style.messagesInner}>
            {hasOlder && (
              <div className={style.olderSlot}>
                {olderError ? (
                  <button type="button" className={style.inlineRetry} onClick={loadOlder}>
                    이전 대화 다시 불러오기
                  </button>
                ) : isLoadingOlder ? (
                  <span role="status">이전 대화를 불러오는 중…</span>
                ) : (
                  <div className={style.olderSentinel} ref={olderSentinelRef} aria-hidden="true" />
                )}
              </div>
            )}

            {messages.length > 0 ? (
              <ul className={style.messageList}>
                {messages.map((message, index) => (
                  <Fragment key={message.key}>
                    {(index === 0 ||
                      !isSameDay(messages[index - 1].createdAt, message.createdAt)) && (
                      <li className={style.dateDivider}>{formatDateLabel(message.createdAt)}</li>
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
                          : (orderErrors[message.approval.approvalId] ?? null)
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
              <p className={style.emptyConversation} role="status">대화를 불러오고 있어요…</p>
            ) : messagesError ? (
              <button type="button" className={style.inlineRetry} onClick={retryMessages}>
                다시 불러오기
              </button>
            ) : (
              <p className={style.emptyConversation}>아직 대화 내용이 없어요.</p>
            )}

            {isAwaitingReply && (
              <AiProgressIndicator progress={aiProgress} />
            )}

            {canRetryReply && (
              <button type="button" className={style.inlineRetry} onClick={retryReply}>
                다시 불러오기
              </button>
            )}
          </div>
        </div>
      )}

      {/*
        입력창은 화면 아래 고정. 키보드가 올라오면 그만큼 올라가고,
        없을 때는 탭바 위에 앉는다 — 두 값 중 큰 쪽만 비우면 겹치지 않는다.
      */}
      <div className={style.composerBar}>
        <ChatComposer
          value={activeChatId === null ? draft : replyDraft}
          onChange={activeChatId === null ? setDraft : setReplyDraft}
          onSubmit={activeChatId === null ? submitNewChat : submitReply}
          /*
            360px 화면에서 입력창에 남는 폭은 180px 정도다. 기존 문구는 240px 라
            끝이 잘렸다. 짧게 줄이고, 그래도 넘치면 아래 CSS 가 말줄임으로 받는다.
          */
          placeholder={activeChatId === null ? "무엇이든 물어보세요" : "추가로 궁금한 점"}
          isSubmitting={activeChatId === null ? isCreating : isSending}
          maxLength={MESSAGE_MAX_LENGTH}
        />
      </div>

      <Drawer
        open={isDrawerOpen}
        label="대화 목록"
        onClose={closeDrawer}
        header={
          <>
            <div className={style.drawerTop}>
              <button
                type="button"
                className={style.drawerBrand}
                aria-label="새 대화로 이동"
                onClick={activeChatId === null ? closeDrawer : startNewChat}
              >
                <img src={logo} alt="" />
                사달라
              </button>
              <button
                type="button"
                className={style.headerButton}
                aria-label="목록 닫기"
                onClick={closeDrawer}
              >
                <X size={20} />
              </button>
            </div>
            <div className={style.searchField}>
              <Search size={17} aria-hidden="true" />
              <input
                type="search"
                value={query}
                placeholder="대화 검색"
                aria-label="대화 검색"
                enterKeyHint="search"
                onChange={(event) => setQuery(event.target.value)}
              />
              {query && (
                <button type="button" aria-label="검색어 지우기" onClick={() => setQuery("")}>
                  <X size={16} />
                </button>
              )}
            </div>
          </>
        }
        footer={
          <>
            <button type="button" className={style.drawerNewChat} onClick={startNewChat}>
              <Plus size={18} />새 대화
            </button>
            <button
              type="button"
              className={style.drawerIconButton}
              aria-label="내 정보"
              onClick={() => { closeDrawer(); navigate("/mypage"); }}
            >
              <Settings size={20} />
            </button>
          </>
        }
      >
        {/*
          목록만 있는 서랍은 "대화를 고르는 곳"에서 끝난다. 오늘 시장과 내 계좌를
          맨 위에 두면 서랍이 곧 홈 화면이 되어, 대화를 고르지 않아도 얻는 게 생긴다.
          검색 중에는 찾는 데 방해가 되므로 감춘다.
        */}
        {!query && (
          <div className={style.drawerSummary}>
            <button
              type="button"
              className={style.summaryCard}
              onClick={() => { closeDrawer(); navigate(accountStatus === "connected" ? "/mypage" : "/company"); }}
            >
              <span className={style.summaryHead}>
                <Wallet size={15} aria-hidden="true" />내 투자 현황
              </span>
              {accountStatus === "connected" && summary ? (
                <>
                  <strong>{summary.totalAsset.toLocaleString("ko-KR")}원</strong>
                  <span className={style.summaryHint}>
                    <span className={summary.totalProfitLossRate < 0 ? style.down : style.up}>
                      {summary.totalProfitLossRate > 0 ? "+" : ""}
                      {summary.totalProfitLossRate.toFixed(2)}%
                    </span>
                    · {account?.ibName}
                    <ChevronRight size={14} aria-hidden="true" />
                  </span>
                </>
              ) : accountStatus === "connected" ? (
                <>
                  <strong>{isBalanceLoading ? "불러오는 중…" : "자산 정보 없음"}</strong>
                  <span className={style.summaryHint}>{account?.ibName}</span>
                </>
              ) : (
                <>
                  <strong>계좌 연결하기</strong>
                  <span className={style.summaryHint}>
                    연결하면 보유 자산과 수익률이 보여요
                    <ChevronRight size={14} aria-hidden="true" />
                  </span>
                </>
              )}
            </button>

            <button
              type="button"
              className={style.summaryCard}
              onClick={() => { closeDrawer(); navigate("/orders"); }}
            >
              <span className={style.summaryHead}>
                <ReceiptText size={15} aria-hidden="true" />주문·체결 내역
              </span>
              <strong>내 주문 상태 확인하기</strong>
              <span className={style.summaryHint}>
                접수·미체결·체결 내역을 모아봐요
                <ChevronRight size={14} aria-hidden="true" />
              </span>
            </button>
          </div>
        )}

        {!query && <p className={style.drawerSectionLabel}>대화</p>}

        {isLoading ? (
          <p className={style.drawerState} role="status">대화 목록을 불러오는 중…</p>
        ) : error ? (
          <button type="button" className={style.inlineRetry} onClick={retry}>다시 불러오기</button>
        ) : visibleRooms.length === 0 ? (
          <p className={style.drawerState}>
            {query ? "검색 결과가 없어요." : "아직 대화가 없어요. 첫 대화를 시작해보세요."}
          </p>
        ) : (
          <ul className={style.roomList}>
            {visibleRooms.map((room) => (
              <li key={room.chatId} className={room.chatId === activeChatId ? style.roomActive : undefined}>
                <button type="button" className={style.roomButton} onClick={() => selectRoom(room.chatId)}>
                  <span className={style.roomTitle}>{room.chatTitle}</span>
                  <span className={style.roomDate}>{formatDateLabel(room.createdAt)}</span>
                </button>
                <button
                  type="button"
                  className={style.roomMenuButton}
                  aria-label={`${room.chatTitle} 관리`}
                  disabled={renamingChatIds.has(room.chatId)}
                  onClick={() => setMenuRoom(room)}
                >
                  <Pencil size={16} />
                </button>
              </li>
            ))}
            {hasNext && !query && (
              <li className={style.roomsSentinel}>
                <div ref={roomsSentinelRef}>{isLoadingMore ? "더 불러오는 중…" : ""}</div>
              </li>
            )}
          </ul>
        )}
      </Drawer>

      <BottomSheet
        open={menuRoom !== null}
        title={menuRoom?.chatTitle ?? ""}
        onClose={() => setMenuRoom(null)}
      >
        <div className={style.menuList}>
          <button
            type="button"
            onClick={() => {
              if (menuRoom) setRenaming({ room: menuRoom, title: menuRoom.chatTitle });
              setMenuRoom(null);
            }}
          >
            <Pencil size={19} />이름 바꾸기
          </button>
          <button
            type="button"
            className={style.menuDanger}
            onClick={() => {
              setRoomToDelete(menuRoom);
              setMenuRoom(null);
            }}
          >
            <Trash2 size={19} />삭제하기
          </button>
        </div>
      </BottomSheet>

      <BottomSheet
        open={renaming !== null}
        title="이름 바꾸기"
        onClose={() => setRenaming(null)}
        footer={
          <>
            <button type="button" className={style.sheetGhost} onClick={() => setRenaming(null)}>취소</button>
            <button type="button" className={style.sheetPrimary} onClick={() => void submitRename()}>저장</button>
          </>
        }
      >
        <label className={style.sheetField}>
          <span>대화 이름</span>
          <input
            type="text"
            value={renaming?.title ?? ""}
            enterKeyHint="done"
            onChange={(event) =>
              setRenaming((current) => (current ? { ...current, title: event.target.value } : current))
            }
          />
        </label>
      </BottomSheet>

      <BottomSheet
        open={roomToDelete !== null}
        title="대화를 삭제할까요?"
        onClose={() => { setRoomToDelete(null); clearDeleteError(); }}
        footer={
          <>
            <button
              type="button"
              className={style.sheetGhost}
              disabled={isDeleting}
              onClick={() => { setRoomToDelete(null); clearDeleteError(); }}
            >
              취소
            </button>
            <button type="button" className={style.sheetDanger} disabled={isDeleting} onClick={() => void confirmDelete()}>
              {isDeleting ? "삭제 중…" : "삭제"}
            </button>
          </>
        }
      >
        <p className={style.sheetState}>
          <strong>{roomToDelete?.chatTitle}</strong> 대화가 사라져요. 이 동작은 되돌릴 수 없어요.
        </p>
      </BottomSheet>
    </div>
  );
}
