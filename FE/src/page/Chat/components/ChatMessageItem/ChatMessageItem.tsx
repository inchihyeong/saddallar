import { AlertCircle, Check, Clock, Copy } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useState } from "react";
import logo from "../../../../assets/logo.svg";
import type {
  ConversationMessage,
  OrderFailure,
} from "../../hooks/useChatMessages";
import { useStreamedText } from "../../hooks/useStreamedText";
import MarkdownContent from "../MarkdownContent/MarkdownContent";
import OrderApprovalCard from "../OrderApprovalCard/OrderApprovalCard";
import style from "./ChatMessageItem.module.css";
import { parseServerTime } from "../../../../utils/serverTime";

interface ChatMessageItemProps {
  message: ConversationMessage;
  onResend: (message: ConversationMessage) => void;
  isSubmittingOrder?: boolean;
  isDecliningOrder?: boolean;
  isCheckingOrder?: boolean;
  orderFailure?: OrderFailure | null;
  onConfirmOrder?: (approvalId: string) => void;
  onDeclineOrder?: (approvalId: string) => void;
  onCheckOrder?: (approvalId: string) => void;
  /** 새로 받은 답변을 스트리밍처럼 조금씩 드러낼지. 불러온 과거 답변은 false 다. */
  isStreaming?: boolean;
  /** 드러내기가 끝났을 때. 부모가 스트리밍 목록에서 이 메시지를 지운다. */
  onStreamEnd?: (messageId: number) => void;
  /** 드러내는 글이 늘어날 때마다. 부모가 스크롤을 바닥에 붙이는 데 쓴다. */
  onStreamGrow?: () => void;
}

const COPY_RESET_MS = 1500;

const COPY_LABEL = {
  idle: "복사",
  copied: "복사됨",
  failed: "복사하지 못했어요",
} as const;

// 클립보드 API 는 https 가 아니거나 권한이 막히면 실패한다. 그때는 예전 방식으로 복사한다.
const copyWithSelection = (text: string) => {
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.opacity = "0";
  document.body.appendChild(textarea);
  textarea.select();
  const copied = document.execCommand("copy");
  document.body.removeChild(textarea);
  return copied;
};

const copyText = async (text: string) => {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return copyWithSelection(text);
  }
};

function CopyAnswerButton({ text }: { text: string }) {
  const [state, setState] = useState<keyof typeof COPY_LABEL>("idle");

  useEffect(() => {
    if (state === "idle") {
      return;
    }
    const timer = setTimeout(() => setState("idle"), COPY_RESET_MS);
    return () => clearTimeout(timer);
  }, [state]);

  const copy = () => {
    void copyText(text).then((copied) => setState(copied ? "copied" : "failed"));
  };

  return (
    <div
      className={`${style.actions} ${state === "idle" ? "" : style.actionsVisible}`}
    >
      <button
        type="button"
        className={style.copyButton}
        onClick={copy}
        aria-label="답변 복사"
      >
        {state === "copied" ? <Check size={15} /> : <Copy size={15} />}
        <span aria-live="polite">{COPY_LABEL[state]}</span>
      </button>
    </div>
  );
}

const formatTime = (isoString: string) =>
  parseServerTime(isoString).toLocaleTimeString("ko-KR", {
    hour: "numeric",
    minute: "2-digit",
  });

export default function ChatMessageItem({
  message,
  onResend,
  isSubmittingOrder = false,
  isDecliningOrder = false,
  isCheckingOrder = false,
  orderFailure = null,
  onConfirmOrder,
  onDeclineOrder,
  onCheckOrder,
  isStreaming = false,
  onStreamEnd,
  onStreamGrow,
}: ChatMessageItemProps) {
  const isAssistant = message.role === "ASSISTANT";
  const { messageId } = message;
  const handleStreamEnd = useCallback(
    () => onStreamEnd?.(messageId),
    [messageId, onStreamEnd],
  );
  const { visibleText, isStreaming: isTyping } = useStreamedText(
    message.content,
    isAssistant && isStreaming,
    handleStreamEnd,
  );

  useLayoutEffect(() => {
    if (isAssistant && isStreaming) {
      onStreamGrow?.();
    }
  }, [isAssistant, isStreaming, isTyping, onStreamGrow, visibleText]);

  if (isAssistant) {
    return (
      <li className={style.assistant}>
        <img className={style.logo} src={logo} alt="" />
        <div className={style.assistantBody}>
          <div
            className={`${style.assistantContent} ${
              isTyping ? style.assistantContentTyping : ""
            }`}
            aria-busy={isTyping}
          >
            <MarkdownContent content={visibleText} />
          </div>
          {!isTyping &&
            message.approval !== null &&
            onConfirmOrder !== undefined &&
            onDeclineOrder !== undefined &&
            onCheckOrder !== undefined && (
              <OrderApprovalCard
                approval={message.approval}
                isSubmitting={isSubmittingOrder}
                isDeclining={isDecliningOrder}
                isChecking={isCheckingOrder}
                failure={orderFailure}
                onConfirm={onConfirmOrder}
                onDecline={onDeclineOrder}
                onCheckStatus={onCheckOrder}
              />
            )}
          {!isTyping && <CopyAnswerButton text={message.content} />}
        </div>
      </li>
    );
  }

  const isSending = message.status === "sending";
  const isFailed = message.status === "failed";

  return (
    <li className={style.user}>
      <div
        className={`${style.bubble} ${isSending ? style.bubbleSending : ""} ${
          isFailed ? style.bubbleFailed : ""
        }`}
      >
        <p className={style.content}>{message.content}</p>
        <span className={style.meta}>
          <time dateTime={message.createdAt}>
            {formatTime(message.createdAt)}
          </time>
          {isSending && (
            <Clock
              className={style.statusIcon}
              size={14}
              role="img"
              aria-label="보내는 중"
            />
          )}
          {message.status === "sent" && (
            <Check
              className={style.check}
              size={14}
              role="img"
              aria-label="전송됨"
            />
          )}
        </span>
      </div>

      {isFailed && (
        <div className={style.failed} role="alert">
          <AlertCircle size={14} aria-hidden="true" />
          <span>전송하지 못했어요.</span>
          <button
            type="button"
            className={style.resendButton}
            onClick={() => onResend(message)}
          >
            다시 보내기
          </button>
        </div>
      )}
    </li>
  );
}
