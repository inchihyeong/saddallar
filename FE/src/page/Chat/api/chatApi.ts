import { authorizedRequest } from "../../../api/apiClient";

export interface ChatRoom {
  chatId: number;
  chatTitle: string;
  createdAt: string;
}

export interface ChatRoomPage {
  chats: ChatRoom[];
  nextCursor: number | null;
  hasNext: boolean;
}

export interface CreateChatRoomRequest {
  message: string;
}

export type CreateChatRoomResponse = ChatRoom;

export type MessageRole = "USER" | "ASSISTANT";

export type OrderSide = "BUY" | "SELL";

export type OrderType = "LIMIT" | "MARKET";

export type ApprovalStatus =
  | "READY"
  /** 사용자가 승인해 주문을 보낸 뒤 서버가 남기는 상태. 실행 결과는 주문 내역에 있다. */
  | "APPROVED"
  | "EXPIRED"
  | "SUPERSEDED"
  | "SUBMITTING"
  | "SUBMITTED"
  | "PARTIALLY_FILLED"
  | "FILLED"
  | "REJECTED"
  | "FAILED"
  | "CANCELED"
  /** 사용자가 주문을 보내기 전에 거절했다. CANCELED 는 이미 나간 주문이 취소된 경우다. */
  | "DECLINED"
  /**
   * 증권사에 주문이 들어갔는지 확인하지 못한 상태.
   *
   * <p>성공도 실패도 아니다. 어느 한쪽으로 뭉개면 안 된다 — 실패로 보면 사용자가
   * 다시 주문해 이중 체결이 나고, 성공으로 보면 들어가지 않은 주문을 들어간 것으로
   * 알게 된다. 확인은 주문 내역에서 해야 한다.</p>
   */
  | "UNKNOWN";

export interface OrderApproval {
  approvalId: string;
  env: string;
  symbol: string;
  name: string;
  side: OrderSide;
  qty: number;
  orderType: OrderType;
  price: number | null;
  estimatedAmount: number;
  isEstimate: boolean;
  referencePrice: number | null;
  worstCaseAmount: number | null;
  isFullSell: boolean;
  profitLoss: number | null;
  profitLossRate: number | null;
  warnings: string[];
  expiresAt: string;
  status: ApprovalStatus;
  orderId: string | null;
  filledQty?: number | null;
  filledPrice?: number | null;
  reason?: string | null;
  /** 주문 전송 실패 사유 코드. 서버가 준 원문을 그대로 들고 있는다. */
  failureCode?: string | null;
}

export interface ChatMessage {
  messageId: number;
  chatId: number;
  role: MessageRole;
  content: string;
  createdAt: string;
  approval: OrderApproval | null;
}

/**
 * 주문 전송 결과의 진행 단계. 승인 카드의 {@link ApprovalStatus} 와는 다른 축이다.
 *
 * <p>REQUESTED·EXECUTING 은 아직 처리 중이라는 뜻으로 200 과 함께 올라온다.
 * 같은 approvalId 로 다시 누르면 서버가 기존 레코드를 그대로 돌려주고 증권사를
 * 부르지 않으므로, 재시도해도 응답이 달라지지 않는다.</p>
 */
export type OrderExecutionStatus =
  | "REQUESTED"
  | "EXECUTING"
  | "SUBMITTED"
  | "REJECTED"
  | "UNKNOWN";

/** BE OrderExecutionResponse 와 1:1. authorizedRequest 가 data 를 벗겨 이 형태로 들어온다. */
export interface ConfirmOrderResponse {
  approvalId: string;
  executionId: string;
  status: OrderExecutionStatus;
  externalOrderId: string | null;
  failureCode: string | null;
}

export interface ChatMessagePage {
  messages: ChatMessage[];
  nextCursor: number | null;
  hasNext: boolean;
}

export interface SendChatMessageRequest {
  content: string;
}

export const MESSAGE_MAX_LENGTH = 4000;

export const CHAT_TITLE_MAX_LENGTH = 50;

export interface UpdateChatRoomTitleRequest {
  chatTitle: string;
}

const PAGE_SIZE = 20;

export const getChatRooms = (cursor?: number | null): Promise<ChatRoomPage> => {
  const params = new URLSearchParams({ size: String(PAGE_SIZE) });

  if (cursor) {
    params.set("cursor", String(cursor));
  }

  return authorizedRequest<ChatRoomPage>(`/v1/chats?${params}`);
};

export const createChatRoom = (
  message: string,
): Promise<CreateChatRoomResponse> => {
  const payload: CreateChatRoomRequest = { message };

  return authorizedRequest<CreateChatRoomResponse>("/v1/chats", {
    method: "POST",
    body: JSON.stringify(payload),
  });
};

export const deleteChatRoom = (chatId: number): Promise<void> =>
  authorizedRequest<void>(`/v1/chats/${chatId}`, { method: "DELETE" });

export const updateChatRoomTitle = (
  chatId: number,
  chatTitle: string,
): Promise<ChatRoom> => {
  const payload: UpdateChatRoomTitleRequest = { chatTitle };

  return authorizedRequest<ChatRoom>(`/v1/chats/${chatId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
};

export const getChatMessages = (
  chatId: number,
  cursor?: number | null,
): Promise<ChatMessagePage> => {
  const params = new URLSearchParams({ size: String(PAGE_SIZE) });

  if (cursor) {
    params.set("cursor", String(cursor));
  }

  return authorizedRequest<ChatMessagePage>(
    `/v1/chats/${chatId}/messages?${params}`,
  );
};

export const confirmOrder = (
  approvalId: string,
): Promise<ConfirmOrderResponse> =>
  authorizedRequest<ConfirmOrderResponse>("/v1/orders", {
    method: "POST",
    body: JSON.stringify({ approvalId }),
  });

/** 거절 결과로 서버가 돌려주는 승인안. 카드는 상태만 쓴다. */
export interface DeclineOrderResponse {
  approvalId: string;
  status: string;
}

export const declineOrder = (approvalId: string): Promise<DeclineOrderResponse> =>
  authorizedRequest<DeclineOrderResponse>(
    `/v1/orders/${encodeURIComponent(approvalId)}/reject`,
    { method: "POST" },
  );

export type OrderSnapshotStatus =
  | "SUBMITTING"
  | "SUBMITTED"
  | "PARTIALLY_FILLED"
  | "FILLED"
  | "CANCELED"
  | "REJECTED"
  | "FAILED"
  | "UNKNOWN";

/** 체결 확인 결과. BE OrderSnapshotResponse 와 1:1 로 대응한다. */
export interface OrderSnapshotResponse {
  orderId: number;
  approvalId: string;
  chatId: number | null;
  status: OrderSnapshotStatus;
  stateVersion: number;
  side: OrderSide;
  orderType: OrderType;
  requestedQuantity: number;
  filledQuantity: number;
  brokerRemainingQuantity: number | null;
  brokerCanceledQuantity: number | null;
  filledNotional: number | null;
  averageFillPrice: number | null;
  submittedAt: string | null;
  lastReconciledAt: string | null;
  finalizedAt: string | null;
}

export const getOrderStatus = (
  approvalId: string,
): Promise<OrderSnapshotResponse> =>
  authorizedRequest<OrderSnapshotResponse>(
    `/v1/orders/${encodeURIComponent(approvalId)}/status`,
  );

export const sendChatMessage = (
  chatId: number,
  content: string,
): Promise<ChatMessage> => {
  const payload: SendChatMessageRequest = { content };

  return authorizedRequest<ChatMessage>(`/v1/chats/${chatId}/messages`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
};
