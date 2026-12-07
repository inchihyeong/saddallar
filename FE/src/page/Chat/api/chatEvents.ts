import type {
  ApprovalStatus,
  ChatMessage,
  MessageRole,
  OrderApproval,
  OrderSide,
  OrderType,
} from "./chatApi";

const ROLES: readonly MessageRole[] = ["USER", "ASSISTANT"];
const SIDES: readonly OrderSide[] = ["BUY", "SELL"];
const ORDER_TYPES: readonly OrderType[] = ["LIMIT", "MARKET"];
const STATUSES: readonly ApprovalStatus[] = [
  "READY",
  "APPROVED",
  "EXPIRED",
  "SUPERSEDED",
  "SUBMITTING",
  "SUBMITTED",
  "PARTIALLY_FILLED",
  "FILLED",
  "REJECTED",
  "FAILED",
  "CANCELED",
  "DECLINED",
  // 승인 카드의 ApprovalStatus 와 같은 집합이어야 한다. 빠지면 그 상태의 SSE 가 조용히 버려진다.
  "UNKNOWN",
];

export type AiEventType =
  | "AI_JOB_STARTED"
  | "AI_TOOL_STARTED"
  | "AI_TOOL_COMPLETED"
  | "AI_TOOL_FAILED"
  | "AI_JOB_COMPLETED"
  | "AI_JOB_FAILED"
  | "AI_JOB_TIMED_OUT"
  | "AI_JOB_CANCELLED";

export const AI_EVENT_TYPES: readonly AiEventType[] = [
  "AI_JOB_STARTED",
  "AI_TOOL_STARTED",
  "AI_TOOL_COMPLETED",
  "AI_TOOL_FAILED",
  "AI_JOB_COMPLETED",
  "AI_JOB_FAILED",
  "AI_JOB_TIMED_OUT",
  "AI_JOB_CANCELLED",
];

export interface AiChatEvent {
  eventId: string;
  eventType: AiEventType;
  userId: number;
  chatId: number;
  aiJobId: number;
  executionId: string;
  sequenceNo: number;
  jobStatus: string;
  assistantMessageId: number | null;
  toolCallId: string | null;
  toolCode: string | null;
  terminalCode: string | null;
  publicMessage: string | null;
  occurredAt: string;
}

export type AiToolProgressStatus = "RUNNING" | "COMPLETED" | "FAILED";

export interface AiToolProgress {
  toolCallId: string;
  toolCode: string;
  status: AiToolProgressStatus;
}

export type AiExecutionStatus = "STARTED" | "RUNNING" | "COMPLETED" | "FAILED";

export interface AiExecutionProgress {
  aiJobId: number;
  chatId: number;
  lastSequenceNo: number;
  status: AiExecutionStatus;
  tools: AiToolProgress[];
}

export type OrderStateEventStatus =
  | "SUBMITTED"
  | "PARTIALLY_FILLED"
  | "FILLED"
  | "CANCELED"
  | "REJECTED"
  | "FAILED"
  | "UNKNOWN";

export interface OrderStateEvent {
  eventId: string;
  eventType: "ORDER_STATE_CHANGED";
  payloadVersion: number;
  orderId: number;
  approvalId: string;
  userId: number;
  stateVersion: number;
  status: OrderStateEventStatus;
  requestedQuantity: number;
  filledQuantity: number;
  brokerRemainingQuantity: number | null;
  brokerCanceledQuantity: number | null;
  filledNotional: number | null;
  averageFillPrice: number | null;
  side: OrderSide;
  orderType: OrderType;
  chatId: number | null;
  messageId: number | null;
}

const isOneOf = <T extends string>(
  value: unknown,
  allowed: readonly T[],
): value is T => typeof value === "string" && allowed.includes(value as T);

// 모르는 상태라고 카드를 비우면 주문 기록이 조용히 사라진다. 결과 확인 안내로 남긴다.
export const toApprovalStatus = (value: unknown): ApprovalStatus =>
  isOneOf(value, STATUSES) ? value : "UNKNOWN";

const optionalNumber = (value: unknown): number | null =>
  typeof value === "number" ? value : null;

const optionalString = (value: unknown): string | null =>
  typeof value === "string" ? value : null;

const nullableNumber = (value: unknown): number | null =>
  value === null || value === undefined || typeof value !== "number"
    ? null
    : value;

const isAiEventType = (value: unknown): value is AiEventType =>
  typeof value === "string" && AI_EVENT_TYPES.includes(value as AiEventType);

const asRecord = (value: unknown): Record<string, unknown> | null =>
  typeof value === "object" && value !== null
    ? (value as Record<string, unknown>)
    : null;

export const parseOrderApproval = (data: unknown): OrderApproval | null => {
  const source = asRecord(data);

  if (source === null) {
    return null;
  }

  const { approvalId, symbol, side, qty, orderType, estimatedAmount, expiresAt, status } =
    source;

  if (typeof approvalId !== "string" || typeof symbol !== "string") {
    return null;
  }

  if (!isOneOf(side, SIDES) || !isOneOf(orderType, ORDER_TYPES)) {
    return null;
  }

  if (typeof qty !== "number" || typeof estimatedAmount !== "number") {
    return null;
  }

  if (typeof expiresAt !== "string" || typeof status !== "string") {
    return null;
  }

  return {
    approvalId,
    env: typeof source.env === "string" ? source.env : "demo",
    symbol,
    name: typeof source.name === "string" ? source.name : symbol,
    side,
    qty,
    orderType,
    price: optionalNumber(source.price),
    estimatedAmount,
    isEstimate: source.isEstimate === true,
    referencePrice: optionalNumber(source.referencePrice),
    worstCaseAmount: optionalNumber(source.worstCaseAmount),
    isFullSell: source.isFullSell === true,
    profitLoss: optionalNumber(source.profitLoss),
    profitLossRate: optionalNumber(source.profitLossRate),
    warnings: Array.isArray(source.warnings)
      ? source.warnings.filter(
          (warning): warning is string => typeof warning === "string",
        )
      : [],
    expiresAt,
    status: toApprovalStatus(status),
    orderId: optionalString(source.orderId),
    filledQty: optionalNumber(source.filledQty),
    filledPrice: optionalNumber(source.filledPrice),
    reason: optionalString(source.reason),
    failureCode: optionalString(source.failureCode),
  };
};

export const parseChatMessage = (data: unknown): ChatMessage | null => {
  const source = asRecord(data);

  if (source === null) {
    return null;
  }

  const { messageId, chatId, role, content, createdAt } = source;

  if (typeof messageId !== "number" || typeof chatId !== "number") {
    return null;
  }

  if (
    !isOneOf(role, ROLES) ||
    typeof content !== "string" ||
    typeof createdAt !== "string"
  ) {
    return null;
  }

  return {
    messageId,
    chatId,
    role,
    content,
    createdAt,
    approval: parseOrderApproval(source.approval),
  };
};

const ORDER_STATE_STATUSES: readonly OrderStateEventStatus[] = [
  "SUBMITTED",
  "PARTIALLY_FILLED",
  "FILLED",
  "CANCELED",
  "REJECTED",
  "FAILED",
  "UNKNOWN",
];

const isOrderStateStatus = (
  value: unknown,
): value is OrderStateEventStatus =>
  typeof value === "string" &&
  ORDER_STATE_STATUSES.includes(value as OrderStateEventStatus);

const isNullableNumber = (value: unknown): value is number | null =>
  value === null || typeof value === "number";

export const parseOrderStateEvent = (data: unknown): OrderStateEvent | null => {
  const source = asRecord(data);

  if (source === null) {
    return null;
  }

  const {
    eventId,
    eventType,
    payloadVersion,
    orderId,
    approvalId,
    userId,
    stateVersion,
    status,
    requestedQuantity,
    filledQuantity,
    brokerRemainingQuantity,
    brokerCanceledQuantity,
    filledNotional,
    averageFillPrice,
    side,
    orderType,
    chatId,
    messageId,
  } = source;

  if (
    typeof eventId !== "string" ||
    eventType !== "ORDER_STATE_CHANGED" ||
    typeof payloadVersion !== "number" ||
    typeof orderId !== "number" ||
    typeof approvalId !== "string" ||
    typeof userId !== "number" ||
    typeof stateVersion !== "number" ||
    !isOrderStateStatus(status) ||
    typeof requestedQuantity !== "number" ||
    typeof filledQuantity !== "number" ||
    !isNullableNumber(brokerRemainingQuantity) ||
    !isNullableNumber(brokerCanceledQuantity) ||
    !isNullableNumber(filledNotional) ||
    !isNullableNumber(averageFillPrice) ||
    !isOneOf(side, SIDES) ||
    !isOneOf(orderType, ORDER_TYPES) ||
    !isNullableNumber(chatId) ||
    !isNullableNumber(messageId)
  ) {
    return null;
  }

  return {
    eventId,
    eventType,
    payloadVersion,
    orderId,
    chatId,
    approvalId,
    userId,
    stateVersion,
    status,
    requestedQuantity,
    filledQuantity,
    brokerRemainingQuantity,
    brokerCanceledQuantity,
    filledNotional,
    averageFillPrice,
    side,
    orderType,
    messageId,
  };
};

export const parseAiJobEvent = (data: unknown): AiChatEvent | null => {
  const source = asRecord(data);

  if (source === null) {
    return null;
  }

  const {
    eventId,
    eventType,
    userId,
    chatId,
    aiJobId,
    executionId,
    sequenceNo,
    jobStatus,
    occurredAt,
  } = source;

  if (
    typeof eventId !== "string" ||
    !isAiEventType(eventType) ||
    typeof userId !== "number" ||
    typeof chatId !== "number" ||
    typeof aiJobId !== "number" ||
    typeof executionId !== "string" ||
    typeof sequenceNo !== "number" ||
    typeof jobStatus !== "string" ||
    typeof occurredAt !== "string"
  ) {
    return null;
  }

  const toolEvent =
    eventType === "AI_TOOL_STARTED" ||
    eventType === "AI_TOOL_COMPLETED" ||
    eventType === "AI_TOOL_FAILED";
  const toolCallId = optionalString(source.toolCallId);
  const toolCode = optionalString(source.toolCode);

  if (toolEvent && (toolCallId === null || toolCode === null)) {
    return null;
  }

  return {
    eventId,
    eventType,
    userId,
    chatId,
    aiJobId,
    executionId,
    sequenceNo,
    jobStatus,
    assistantMessageId: nullableNumber(source.assistantMessageId),
    toolCallId,
    toolCode,
    terminalCode: optionalString(source.terminalCode),
    publicMessage: optionalString(source.publicMessage),
    occurredAt,
  };
};
