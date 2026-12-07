import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "../../../api/apiClient";
import { SERVER_EVENT } from "../../../api/eventStream";
import { useServerEvent } from "../../../hooks/useServerEvent";
import {
  confirmOrder,
  declineOrder,
  getChatMessages,
  getOrderStatus,
  sendChatMessage,
  type ApprovalStatus,
  type ChatMessage,
  type OrderExecutionStatus,
  type OrderSnapshotResponse,
} from "../api/chatApi";
import {
  type AiChatEvent,
  type AiExecutionProgress,
  type AiExecutionStatus,
  type AiToolProgress,
  type AiToolProgressStatus,
  parseAiJobEvent,
  parseChatMessage,
  parseOrderStateEvent,
  toApprovalStatus,
} from "../api/chatEvents";
import { failureMessageFor } from "../api/orderFailure";

const LOAD_FAILED_MESSAGE = "대화를 불러오지 못했어요.";
const LOAD_OLDER_FAILED_MESSAGE = "이전 대화를 불러오지 못했어요.";
const REPLY_TIMEOUT_MESSAGE = "답변을 받지 못했어요. 잠시 후 다시 확인해주세요.";
const REPLY_FAILED_MESSAGE = "답변을 만들지 못했어요. 다시 질문해주세요.";
const REPLY_TIMEOUT_MS = 60000;
const CHECK_FAILED_MESSAGE = "체결 여부를 확인하지 못했어요. 잠시 후 다시 시도해주세요.";
const DECLINE_FAILED_MESSAGE = "주문을 거절하지 못했어요. 잠시 후 다시 시도해주세요.";
const REPLY_CANCELLED_MESSAGE = "답변 생성을 취소했어요. 다시 질문해주세요.";

const AI_EVENT_DEDUPE_LIMIT = 256;

const ORDER_FAILED_MESSAGE = "주문을 전송하지 못했어요. 잠시 후 다시 시도해주세요.";

/**
 * 주문 전송 결과(실행 단계)를 승인 카드가 이해하는 상태로 옮긴다.
 *
 * <p>REQUESTED·EXECUTING 은 서버가 아직 처리 중이라는 뜻이다. 이 상태에서는
 * 승인 카드에도 SUBMITTING 을 표시하고, 실제 주문 상태는 order-state-event 또는
 * OrderSnapshotResponse 로 갱신한다.</p>
 *
 * <p>UNKNOWN 은 성공도 실패도 아니다. 어느 쪽으로도 뭉개지 않고 그대로 넘긴다.</p>
 */
const EXECUTION_TO_APPROVAL: Record<OrderExecutionStatus, ApprovalStatus> = {
  REQUESTED: "SUBMITTING",
  EXECUTING: "SUBMITTING",
  SUBMITTED: "SUBMITTED",
  REJECTED: "REJECTED",
  UNKNOWN: "UNKNOWN",
};

export interface OrderFailure {
  message: string;
  code: string;
}

export type MessageStatus = "sending" | "sent" | "failed";

export interface ConversationMessage extends ChatMessage {
  key: string;
  status: MessageStatus;
  isLocal: boolean;
}

interface Conversation {
  messages: ConversationMessage[];
  nextCursor: number | null;
  hasOlder: boolean;
}

interface LoadResult {
  chatId: number;
  reloadKey: number;
  failed: boolean;
}

interface OlderLoadState {
  chatId: number;
  status: "loading" | "failed";
}

interface PendingCompletedJob {
  aiJobId: number;
  reloadKey: number;
}

const EMPTY_CONVERSATION: Conversation = {
  messages: [],
  nextCursor: null,
  hasOlder: false,
};

const keyOf = (messageId: number) => `message-${messageId}`;

const fromServer = (message: ChatMessage): ConversationMessage => ({
  ...message,
  key: keyOf(message.messageId),
  status: "sent",
  isLocal: false,
});

const mergeFirstPage = (
  current: ConversationMessage[],
  page: ChatMessage[],
): ConversationMessage[] => {
  const serverIds = new Set(page.map((message) => message.messageId));
  const localOnly = current.filter(
    (message) => message.isLocal && !serverIds.has(message.messageId),
  );

  return [...page.map(fromServer), ...localOnly];
};

const prependOlder = (
  current: ConversationMessage[],
  older: ChatMessage[],
): ConversationMessage[] => {
  const existingKeys = new Set(current.map((message) => message.key));
  const newOnes = older
    .map(fromServer)
    .filter((message) => !existingKeys.has(message.key));

  return [...newOnes, ...current];
};

export const useChatMessages = (activeChatId: number | null) => {
  const [conversations, setConversations] = useState<
    Record<number, Conversation>
  >({});
  const [reloadKey, setReloadKey] = useState(0);
  const [loadResult, setLoadResult] = useState<LoadResult | null>(null);
  const [olderLoad, setOlderLoad] = useState<OlderLoadState | null>(null);
  const [sendingChatIds, setSendingChatIds] = useState<ReadonlySet<number>>(
    () => new Set(),
  );
  const [sentMessageIds, setSentMessageIds] = useState<ReadonlySet<number>>(
    () => new Set(),
  );
  const [timedOutChatIds, setTimedOutChatIds] = useState<ReadonlySet<number>>(
    () => new Set(),
  );
  const [replyWaitRound, setReplyWaitRound] = useState(0);
  const [failedReplies, setFailedReplies] = useState<Record<number, string>>(
    {},
  );
  const [submittingApprovalIds, setSubmittingApprovalIds] = useState<
    ReadonlySet<string>
  >(() => new Set());
  const [decliningApprovalIds, setDecliningApprovalIds] = useState<
    ReadonlySet<string>
  >(() => new Set());
  const [checkingApprovalIds, setCheckingApprovalIds] = useState<
    ReadonlySet<string>
  >(() => new Set());
  const [orderErrors, setOrderErrors] = useState<Record<string, OrderFailure>>(
    {},
  );
  const [aiProgressByChat, setAiProgressByChat] = useState<
    Record<number, AiExecutionProgress>
  >({});
  /** 스트리밍처럼 드러내는 중인 답변. 새로 받은 답변만 들어가고, 불러온 과거 답변은 들어가지 않는다. */
  const [streamingMessageIds, setStreamingMessageIds] = useState<
    ReadonlySet<number>
  >(() => new Set());
  const sendingRef = useRef(new Set<number>());
  const conversationsRef = useRef(conversations);
  /** chatId → 답변을 기다리는 사용자 메시지 id. 이 뒤에 오는 첫 답변을 스트리밍처럼 보여 준다. */
  const awaitingRepliesRef = useRef(new Map<number, number>());
  const isLoadingOlderRef = useRef(false);
  const aiProgressRef = useRef<Record<number, AiExecutionProgress>>({});
  const pendingCompletedJobsRef = useRef(new Map<number, PendingCompletedJob>());
  const seenAiEventIdsRef = useRef(new Set<string>());
  const latestOrderVersionsRef = useRef(new Map<number, number>());
  const authoritativeOrderVersionsRef = useRef(new Map<string, number>());

  useEffect(() => {
    conversationsRef.current = conversations;
  }, [conversations]);

  const updateConversation = useCallback(
    (chatId: number, update: (conversation: Conversation) => Conversation) => {
      setConversations((prev) => ({
        ...prev,
        [chatId]: update(prev[chatId] ?? EMPTY_CONVERSATION),
      }));
    },
    [],
  );

  const markStreaming = useCallback((messageIds: number[]) => {
    if (messageIds.length === 0) {
      return;
    }
    setStreamingMessageIds((prev) => {
      const next = new Set(prev);
      messageIds.forEach((id) => next.add(id));
      return next;
    });
  }, []);

  const finishStreaming = useCallback((messageId: number) => {
    setStreamingMessageIds((prev) => {
      if (!prev.has(messageId)) {
        return prev;
      }
      const next = new Set(prev);
      next.delete(messageId);
      return next;
    });
  }, []);

  /** 이 대화방에서 드러내는 중인 답변을 전부 끝낸다. 새 질문을 보낼 때 쓴다. */
  const finishStreamingInChat = useCallback((chatId: number) => {
    const messages = conversationsRef.current[chatId]?.messages ?? [];
    const ids = messages.map((message) => message.messageId);
    setStreamingMessageIds((prev) => {
      const next = new Set(prev);
      ids.forEach((id) => next.delete(id));
      return next.size === prev.size ? prev : next;
    });
  }, []);

  /**
   * 새로 도착한 답변 중 스트리밍처럼 보여 줄 것을 고른다.
   *
   * <p>기다리던 사용자 메시지보다 뒤에 온 ASSISTANT 메시지만 해당한다. 한 번 고르면
   * 기다림을 지워서, 이후 재조회로 같은 답변이 다시 와도 또 드러내지 않는다.</p>
   */
  const pickReplies = useCallback(
    (chatId: number, incoming: ChatMessage[], existing: ConversationMessage[]) => {
      const awaitedId = awaitingRepliesRef.current.get(chatId);

      if (awaitedId === undefined) {
        return [];
      }

      const existingIds = new Set(existing.map((message) => message.messageId));
      const replies = incoming
        .filter(
          (message) =>
            message.role === "ASSISTANT" &&
            message.messageId > awaitedId &&
            !existingIds.has(message.messageId),
        )
        .map((message) => message.messageId);

      if (replies.length > 0) {
        awaitingRepliesRef.current.delete(chatId);
      }

      return replies;
    },
    [],
  );

  const clearReplyState = useCallback((chatId: number) => {
    setTimedOutChatIds((prev) => {
      if (!prev.has(chatId)) {
        return prev;
      }
      const next = new Set(prev);
      next.delete(chatId);
      return next;
    });
    setFailedReplies((prev) => {
      if (prev[chatId] === undefined) {
        return prev;
      }
      const next = { ...prev };
      delete next[chatId];
      return next;
    });
  }, []);

  const retry = useCallback(() => {
    setReloadKey((key) => key + 1);
  }, []);

  const commitAiProgress = useCallback(
    (next: Record<number, AiExecutionProgress>) => {
      aiProgressRef.current = next;
      setAiProgressByChat(next);
    },
    [],
  );

  const clearAiProgress = useCallback(
    (chatId: number, expectedAiJobId?: number) => {
      const current = aiProgressRef.current[chatId];

      if (
        current === undefined ||
        (expectedAiJobId !== undefined && current.aiJobId !== expectedAiJobId)
      ) {
        return;
      }

      const next = { ...aiProgressRef.current };
      delete next[chatId];
      commitAiProgress(next);
    },
    [commitAiProgress],
  );

  const rememberAiEvent = useCallback((eventId: string) => {
    const seen = seenAiEventIdsRef.current;

    if (seen.has(eventId)) {
      return false;
    }

    seen.add(eventId);

    if (seen.size > AI_EVENT_DEDUPE_LIMIT) {
      const oldest = seen.values().next().value;
      if (typeof oldest === "string") {
        seen.delete(oldest);
      }
    }

    return true;
  }, []);

  const applyAiEvent = useCallback(
    (event: AiChatEvent) => {
      const current = aiProgressRef.current[event.chatId];
      const isJobStarted = event.eventType === "AI_JOB_STARTED";
      const isTerminal =
        event.eventType === "AI_JOB_COMPLETED" ||
        event.eventType === "AI_JOB_FAILED" ||
        event.eventType === "AI_JOB_TIMED_OUT" ||
        event.eventType === "AI_JOB_CANCELLED";

      if (current !== undefined) {
        if (isJobStarted) {
          if (
            current.aiJobId === event.aiJobId &&
            event.sequenceNo <= current.lastSequenceNo
          ) {
            return false;
          }
        } else if (
          current.aiJobId !== event.aiJobId ||
          event.sequenceNo <= current.lastSequenceNo
        ) {
          return false;
        }
      } else if (!isJobStarted && !isTerminal) {
        // Tool events without their job start cannot be associated safely.
        return false;
      }

      if (isJobStarted) {
        commitAiProgress({
          ...aiProgressRef.current,
          [event.chatId]: {
            aiJobId: event.aiJobId,
            chatId: event.chatId,
            lastSequenceNo: event.sequenceNo,
            status: "STARTED",
            tools: [],
          },
        });
        return true;
      }

      const base: AiExecutionProgress =
        current ?? {
          aiJobId: event.aiJobId,
          chatId: event.chatId,
          lastSequenceNo: event.sequenceNo,
          status: "STARTED",
          tools: [],
        };
      let status: AiExecutionStatus;
      let tools = base.tools;

      if (
        event.eventType === "AI_TOOL_STARTED" ||
        event.eventType === "AI_TOOL_COMPLETED" ||
        event.eventType === "AI_TOOL_FAILED"
      ) {
        if (event.toolCallId === null || event.toolCode === null) {
          return false;
        }

        const toolStatus: AiToolProgressStatus =
          event.eventType === "AI_TOOL_STARTED"
            ? "RUNNING"
            : event.eventType === "AI_TOOL_COMPLETED"
              ? "COMPLETED"
              : "FAILED";
        const tool: AiToolProgress = {
          toolCallId: event.toolCallId,
          toolCode: event.toolCode,
          status: toolStatus,
        };
        const existingIndex = tools.findIndex(
          (item) => item.toolCallId === event.toolCallId,
        );

        tools =
          existingIndex === -1
            ? [...tools, tool]
            : tools.map((item, index) =>
                index === existingIndex ? tool : item,
              );
        status = "RUNNING";
      } else if (event.eventType === "AI_JOB_COMPLETED") {
        status = "COMPLETED";
      } else {
        status = "FAILED";
      }

      commitAiProgress({
        ...aiProgressRef.current,
        [event.chatId]: {
          ...base,
          lastSequenceNo: event.sequenceNo,
          status,
          tools,
        },
      });
      return true;
    },
    [commitAiProgress],
  );

  const clearCompletedProgressAfterLoad = useCallback(
    (chatId: number, currentReloadKey: number) => {
      const pending = pendingCompletedJobsRef.current.get(chatId);

      if (pending === undefined || currentReloadKey < pending.reloadKey) {
        return;
      }

      pendingCompletedJobsRef.current.delete(chatId);
      clearAiProgress(chatId, pending.aiJobId);
    },
    [clearAiProgress],
  );

  const receiveMessage = useCallback(
    (data: unknown) => {
      const message = parseChatMessage(data);

      if (message === null) {
        return;
      }

      clearReplyState(message.chatId);
      const progress = aiProgressRef.current[message.chatId];
      if (progress?.status === "COMPLETED") {
        pendingCompletedJobsRef.current.delete(message.chatId);
        clearAiProgress(message.chatId, progress.aiJobId);
      }
      markStreaming(
        pickReplies(
          message.chatId,
          [message],
          conversationsRef.current[message.chatId]?.messages ?? [],
        ),
      );
      setConversations((prev) => {
        const conversation = prev[message.chatId];

        if (
          conversation === undefined ||
          conversation.messages.some(
            (item) => item.messageId === message.messageId,
          )
        ) {
          return prev;
        }

        return {
          ...prev,
          [message.chatId]: {
            ...conversation,
            messages: [...conversation.messages, fromServer(message)],
          },
        };
      });
    },
    [clearAiProgress, clearReplyState, markStreaming, pickReplies],
  );

  useServerEvent(SERVER_EVENT.MESSAGE, receiveMessage);

  const applyApprovalByApprovalId = useCallback(
    (
      approvalId: string,
      update: (approval: NonNullable<ChatMessage["approval"]>) => NonNullable<ChatMessage["approval"]>,
    ) => {
      setConversations((prev) => {
        let changed = false;
        const next = { ...prev };

        Object.entries(prev).forEach(([chatId, conversation]) => {
          const messages = conversation.messages.map((message) => {
            if (message.approval?.approvalId !== approvalId) {
              return message;
            }

            changed = true;
            return { ...message, approval: update(message.approval) };
          });

          if (messages !== conversation.messages) {
            next[Number(chatId)] = { ...conversation, messages };
          }
        });

        return changed ? next : prev;
      });
    },
    [],
  );

  const markAuthoritativeOrderState = useCallback(
    (approvalId: string, stateVersion: number) => {
      const current = authoritativeOrderVersionsRef.current.get(approvalId);

      if (current === undefined || stateVersion > current) {
        authoritativeOrderVersionsRef.current.set(approvalId, stateVersion);
      }
    },
    [],
  );

  const applyOrderSnapshot = useCallback(
    (snapshot: OrderSnapshotResponse) => {
      const current = latestOrderVersionsRef.current.get(snapshot.orderId) ?? -1;

      if (snapshot.stateVersion <= current) {
        return false;
      }

      latestOrderVersionsRef.current.set(snapshot.orderId, snapshot.stateVersion);
      markAuthoritativeOrderState(snapshot.approvalId, snapshot.stateVersion);
      applyApprovalByApprovalId(snapshot.approvalId, (approval) => ({
        ...approval,
        status: toApprovalStatus(snapshot.status),
        filledQty: snapshot.filledQuantity,
        filledPrice: snapshot.averageFillPrice,
      }));

      if (snapshot.chatId !== null && snapshot.chatId === activeChatId) {
        retry();
      }

      return true;
    },
    [
      activeChatId,
      applyApprovalByApprovalId,
      markAuthoritativeOrderState,
      retry,
    ],
  );

  const receiveOrderStateEvent = useCallback(
    (data: unknown) => {
      const update = parseOrderStateEvent(data);

      if (update === null) {
        return;
      }

      const current = latestOrderVersionsRef.current.get(update.orderId) ?? -1;

      if (update.stateVersion <= current) {
        return;
      }

      latestOrderVersionsRef.current.set(update.orderId, update.stateVersion);
      markAuthoritativeOrderState(update.approvalId, update.stateVersion);

      applyApprovalByApprovalId(update.approvalId, (approval) => ({
        ...approval,
        status: update.status,
        filledQty: update.filledQuantity,
        filledPrice: update.averageFillPrice,
      }));

      if (
        update.chatId !== null &&
        update.messageId !== null &&
        update.chatId === activeChatId
      ) {
        retry();
      }
    },
    [activeChatId, applyApprovalByApprovalId, markAuthoritativeOrderState, retry],
  );

  useServerEvent(SERVER_EVENT.ORDER_STATE, receiveOrderStateEvent);

  const recoverOrderSnapshots = useCallback(() => {
    const recoverableStatuses = new Set([
      "SUBMITTING",
      "SUBMITTED",
      "PARTIALLY_FILLED",
      "UNKNOWN",
    ]);
    const approvalIds = new Set<string>();

    Object.values(conversations).forEach((conversation) => {
      conversation.messages.forEach((message) => {
        if (
          message.approval !== null &&
          recoverableStatuses.has(message.approval.status)
        ) {
          approvalIds.add(message.approval.approvalId);
        }
      });
    });

    approvalIds.forEach((approvalId) => {
      void getOrderStatus(approvalId)
        .then(applyOrderSnapshot)
        .catch((caught: unknown) => console.error(caught));
    });
  }, [applyOrderSnapshot, conversations]);

  useServerEvent(SERVER_EVENT.RECONNECTED, recoverOrderSnapshots);

  const submitOrder = useCallback(
    (approvalId: string) => {
      if (submittingApprovalIds.has(approvalId) || decliningApprovalIds.has(approvalId)) {
        return;
      }

      const target = Object.values(conversations)
        .flatMap((conversation) => conversation.messages)
        .find((message) => message.approval?.approvalId === approvalId);

      if (target === undefined) {
        return;
      }

      setSubmittingApprovalIds((prev) => new Set(prev).add(approvalId));
      setOrderErrors((prev) => {
        if (prev[approvalId] === undefined) {
          return prev;
        }
        const next = { ...prev };
        delete next[approvalId];
        return next;
      });

      confirmOrder(approvalId)
        .then((result) => {
          applyApprovalByApprovalId(approvalId, (approval) => ({
            ...approval,
            orderId: authoritativeOrderVersionsRef.current.has(approvalId)
              ? approval.orderId ?? result.externalOrderId
              : result.externalOrderId ?? approval.orderId,
            ...(authoritativeOrderVersionsRef.current.has(approvalId)
              ? {}
              : {
                  status: EXECUTION_TO_APPROVAL[result.status],
                  failureCode: result.failureCode,
                  reason: failureMessageFor(result.failureCode),
                }),
          }));
        })
        .catch((caught: unknown) => {
          console.error(caught);
          const message =
            caught instanceof Error && caught.message
              ? caught.message
              : ORDER_FAILED_MESSAGE;
          const code = caught instanceof ApiError ? (caught.code ?? "") : "";
          setOrderErrors((prev) => ({ ...prev, [approvalId]: { message, code } }));
        })
        .finally(() => {
          setSubmittingApprovalIds((prev) => {
            const next = new Set(prev);
            next.delete(approvalId);
            return next;
          });
        });
    },
    [
      applyApprovalByApprovalId,
      conversations,
      decliningApprovalIds,
      submittingApprovalIds,
    ],
  );

  const checkOrderStatus = useCallback(
    (approvalId: string) => {
      if (checkingApprovalIds.has(approvalId)) {
        return;
      }

      const target = Object.values(conversations)
        .flatMap((conversation) => conversation.messages)
        .find((message) => message.approval?.approvalId === approvalId);

      if (target === undefined) {
        return;
      }

      setCheckingApprovalIds((prev) => new Set(prev).add(approvalId));

      getOrderStatus(approvalId)
        .then((result) => {
          applyOrderSnapshot(result);
        })
        .catch((caught: unknown) => {
          console.error(caught);
          const message =
            caught instanceof Error && caught.message
              ? caught.message
              : CHECK_FAILED_MESSAGE;
          const code = caught instanceof ApiError ? (caught.code ?? "") : "";
          setOrderErrors((prev) => ({ ...prev, [approvalId]: { message, code } }));
        })
        .finally(() => {
          setCheckingApprovalIds((prev) => {
            const next = new Set(prev);
            next.delete(approvalId);
            return next;
          });
        });
    },
    [applyOrderSnapshot, checkingApprovalIds, conversations],
  );

  const rejectOrder = useCallback(
    (approvalId: string) => {
      if (submittingApprovalIds.has(approvalId) || decliningApprovalIds.has(approvalId)) {
        return;
      }

      const target = Object.values(conversations)
        .flatMap((conversation) => conversation.messages)
        .find((message) => message.approval?.approvalId === approvalId);

      if (target === undefined) {
        return;
      }

      setOrderErrors((prev) => {
        if (prev[approvalId] === undefined) {
          return prev;
        }
        const next = { ...prev };
        delete next[approvalId];
        return next;
      });

      setDecliningApprovalIds((prev) => new Set(prev).add(approvalId));

      declineOrder(approvalId)
        .then((result) => {
          applyApprovalByApprovalId(approvalId, (approval) => ({
            ...approval,
            status: toApprovalStatus(result.status),
          }));
        })
        .catch((caught: unknown) => {
          console.error(caught);
          const message =
            caught instanceof Error && caught.message
              ? caught.message
              : DECLINE_FAILED_MESSAGE;
          const code = caught instanceof ApiError ? (caught.code ?? "") : "";
          setOrderErrors((prev) => ({ ...prev, [approvalId]: { message, code } }));
        })
        .finally(() => {
          setDecliningApprovalIds((prev) => {
            const next = new Set(prev);
            next.delete(approvalId);
            return next;
          });
        });
    },
    [
      applyApprovalByApprovalId,
      conversations,
      decliningApprovalIds,
      submittingApprovalIds,
    ],
  );

  const setSending = useCallback((chatId: number, sending: boolean) => {
    if (sending) {
      sendingRef.current.add(chatId);
    } else {
      sendingRef.current.delete(chatId);
    }
    setSendingChatIds(new Set(sendingRef.current));
  }, []);

  useEffect(() => {
    if (activeChatId === null) {
      return;
    }

    let isStale = false;
    const chatId = activeChatId;

    getChatMessages(chatId)
      .then((page) => {
        if (isStale) {
          return;
        }
        markStreaming(
          pickReplies(
            chatId,
            page.messages,
            conversationsRef.current[chatId]?.messages ?? [],
          ),
        );
        updateConversation(chatId, (conversation) => ({
          messages: mergeFirstPage(conversation.messages, page.messages),
          nextCursor: page.nextCursor,
          hasOlder: page.hasNext,
        }));
        clearCompletedProgressAfterLoad(chatId, reloadKey);
        setLoadResult({ chatId, reloadKey, failed: false });
      })
      .catch((caught) => {
        console.error(caught);
        if (!isStale) {
          setLoadResult({ chatId, reloadKey, failed: true });
        }
      });

    return () => {
      isStale = true;
    };
  }, [
    activeChatId,
    clearCompletedProgressAfterLoad,
    markStreaming,
    pickReplies,
    reloadKey,
    updateConversation,
  ]);

  const receiveAiJobEvent = useCallback(
    (data: unknown) => {
      const event = parseAiJobEvent(data);

      if (event === null || !rememberAiEvent(event.eventId)) {
        return;
      }

      if (!applyAiEvent(event)) {
        return;
      }

      switch (event.eventType) {
        case "AI_JOB_STARTED":
          clearReplyState(event.chatId);
          return;

        case "AI_TOOL_STARTED":
        case "AI_TOOL_COMPLETED":
        case "AI_TOOL_FAILED":
          // applyAiEvent already updated the individual tool. Tool failure is not job failure.
          return;

        case "AI_JOB_COMPLETED":
          clearReplyState(event.chatId);
          pendingCompletedJobsRef.current.set(event.chatId, {
            aiJobId: event.aiJobId,
            reloadKey:
              event.chatId === activeChatId ? reloadKey + 1 : reloadKey,
          });

          if (event.chatId === activeChatId) {
            retry();
          }
          return;

        case "AI_JOB_FAILED":
        case "AI_JOB_TIMED_OUT":
        case "AI_JOB_CANCELLED":
          break;
      }

      const fallbackMessage =
        event.eventType === "AI_JOB_TIMED_OUT"
          ? REPLY_TIMEOUT_MESSAGE
          : event.eventType === "AI_JOB_CANCELLED"
            ? REPLY_CANCELLED_MESSAGE
            : REPLY_FAILED_MESSAGE;
      const message = event.publicMessage?.trim() || fallbackMessage;

      clearReplyState(event.chatId);
      pendingCompletedJobsRef.current.delete(event.chatId);
      awaitingRepliesRef.current.delete(event.chatId);
      setFailedReplies((prev) => ({
        ...prev,
        [event.chatId]: message,
      }));
      clearAiProgress(event.chatId, event.aiJobId);
    },
    [
      activeChatId,
      applyAiEvent,
      clearAiProgress,
      clearReplyState,
      rememberAiEvent,
      reloadKey,
      retry,
    ],
  );

  useServerEvent(SERVER_EVENT.AI_CHAT, receiveAiJobEvent);

  const conversation =
    activeChatId === null
      ? EMPTY_CONVERSATION
      : (conversations[activeChatId] ?? EMPTY_CONVERSATION);

  const isCurrentLoad =
    loadResult !== null &&
    loadResult.chatId === activeChatId &&
    loadResult.reloadKey === reloadKey;
  const isLoading = activeChatId !== null && !isCurrentLoad;
  const error = isCurrentLoad && loadResult.failed ? LOAD_FAILED_MESSAGE : "";

  const loadOlder = useCallback(async () => {
    if (activeChatId === null || isLoadingOlderRef.current) {
      return;
    }

    const chatId = activeChatId;
    const current = conversations[chatId];

    if (!current?.hasOlder || current.nextCursor === null) {
      return;
    }

    isLoadingOlderRef.current = true;
    setOlderLoad({ chatId, status: "loading" });

    try {
      const page = await getChatMessages(chatId, current.nextCursor);
      updateConversation(chatId, (previous) => ({
        messages: prependOlder(previous.messages, page.messages),
        nextCursor: page.nextCursor,
        hasOlder: page.hasNext,
      }));
      setOlderLoad(null);
    } catch (caught) {
      console.error(caught);
      setOlderLoad({ chatId, status: "failed" });
    } finally {
      isLoadingOlderRef.current = false;
    }
  }, [activeChatId, conversations, updateConversation]);

  const deliver = useCallback(
    async (chatId: number, key: string, content: string) => {
      try {
        const saved = await sendChatMessage(chatId, content);
        updateConversation(chatId, (previous) => ({
          ...previous,
          messages: previous.messages.map((message) =>
            message.key === key
              ? {
                  ...saved,
                  key: keyOf(saved.messageId),
                  status: "sent",
                  isLocal: true,
                }
              : message,
          ),
        }));
        setSentMessageIds((prev) => new Set(prev).add(saved.messageId));
        awaitingRepliesRef.current.set(chatId, saved.messageId);
      } catch (caught) {
        console.error(caught);
        updateConversation(chatId, (previous) => ({
          ...previous,
          messages: previous.messages.map((message) =>
            message.key === key ? { ...message, status: "failed" } : message,
          ),
        }));
      } finally {
        setSending(chatId, false);
      }
    },
    [setSending, updateConversation],
  );

  const send = useCallback(
    (chatId: number, content: string): boolean => {
      if (sendingRef.current.has(chatId)) {
        return false;
      }

      const key = `pending-${crypto.randomUUID()}`;
      const pending: ConversationMessage = {
        messageId: 0,
        chatId,
        role: "USER",
        content,
        createdAt: new Date().toISOString(),
        approval: null,
        key,
        status: "sending",
        isLocal: true,
      };

      clearReplyState(chatId);
      pendingCompletedJobsRef.current.delete(chatId);
      awaitingRepliesRef.current.delete(chatId);
      finishStreamingInChat(chatId);
      clearAiProgress(chatId);
      setSending(chatId, true);
      updateConversation(chatId, (previous) => ({
        ...previous,
        messages: [...previous.messages, pending],
      }));
      void deliver(chatId, key, content);

      return true;
    },
    [
      clearAiProgress,
      clearReplyState,
      deliver,
      finishStreamingInChat,
      setSending,
      updateConversation,
    ],
  );

  const resend = useCallback(
    (message: ConversationMessage) => {
      const { chatId, key, content } = message;

      if (sendingRef.current.has(chatId)) {
        return;
      }

      setSending(chatId, true);
      pendingCompletedJobsRef.current.delete(chatId);
      awaitingRepliesRef.current.delete(chatId);
      finishStreamingInChat(chatId);
      clearAiProgress(chatId);
      updateConversation(chatId, (previous) => ({
        ...previous,
        messages: previous.messages.map((item) =>
          item.key === key ? { ...item, status: "sending" } : item,
        ),
      }));
      void deliver(chatId, key, content);
    },
    [
      clearAiProgress,
      deliver,
      finishStreamingInChat,
      setSending,
      updateConversation,
    ],
  );

  const lastMessage = conversation.messages[conversation.messages.length - 1];
  const isAwaitingReply =
    lastMessage !== undefined &&
    lastMessage.role === "USER" &&
    lastMessage.status === "sent" &&
    sentMessageIds.has(lastMessage.messageId);
  const awaitingMessageId = isAwaitingReply ? lastMessage.messageId : null;
  const isReplyTimedOut =
    isAwaitingReply &&
    activeChatId !== null &&
    timedOutChatIds.has(activeChatId);
  const replyFailure =
    activeChatId === null ? undefined : failedReplies[activeChatId];
  const isReplyFailed = isAwaitingReply && replyFailure !== undefined;
  const aiProgress =
    activeChatId === null ? null : (aiProgressByChat[activeChatId] ?? null);

  useEffect(() => {
    if (activeChatId === null || awaitingMessageId === null) {
      return;
    }

    const chatId = activeChatId;
    const timer = setTimeout(() => {
      setTimedOutChatIds((prev) => new Set(prev).add(chatId));
    }, REPLY_TIMEOUT_MS);

    return () => clearTimeout(timer);
  }, [activeChatId, awaitingMessageId, replyWaitRound]);

  const retryReply = useCallback(() => {
    if (activeChatId === null) {
      return;
    }

    clearReplyState(activeChatId);
    pendingCompletedJobsRef.current.delete(activeChatId);
    clearAiProgress(activeChatId);
    setReplyWaitRound((round) => round + 1);
    retry();
  }, [activeChatId, clearAiProgress, clearReplyState, retry]);

  return {
    messages: conversation.messages,
    isLoading,
    error,
    retry,
    hasOlder: conversation.hasOlder,
    isLoadingOlder:
      olderLoad?.chatId === activeChatId && olderLoad.status === "loading",
    olderError:
      olderLoad?.chatId === activeChatId && olderLoad.status === "failed"
        ? LOAD_OLDER_FAILED_MESSAGE
        : "",
    loadOlder,
    isSending: activeChatId !== null && sendingChatIds.has(activeChatId),
    send,
    resend,
    submitOrder,
    submittingApprovalIds,
    rejectOrder,
    decliningApprovalIds,
    checkOrderStatus,
    checkingApprovalIds,
    orderErrors,
    isAwaitingReply: isAwaitingReply && !isReplyTimedOut && !isReplyFailed,
    replyError: isReplyFailed
      ? (replyFailure ?? "")
      : isReplyTimedOut
        ? REPLY_TIMEOUT_MESSAGE
        : "",
    canRetryReply: isReplyTimedOut && !isReplyFailed,
    retryReply,
    aiProgress,
    streamingMessageIds,
    finishStreaming,
  };
};
