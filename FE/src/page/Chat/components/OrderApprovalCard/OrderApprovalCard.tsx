import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { AlertTriangle } from "lucide-react";
import type { OrderApproval } from "../../api/chatApi";
import { toApprovalStatus } from "../../api/chatEvents";
import { failureMessageFor } from "../../api/orderFailure";
import type { OrderFailure } from "../../hooks/useChatMessages";
import OrderSubmitProgress from "../OrderSubmitProgress/OrderSubmitProgress";
import style from "./OrderApprovalCard.module.css";
import { assertFreshDeadline, parseServerTime } from "../../../../utils/serverTime";

const ACCOUNT_NOT_CONNECTED = "ACCOUNT_NOT_CONNECTED";
const ACCOUNT_LINK_PATH = "/company";

interface OrderApprovalCardProps {
  approval: OrderApproval;
  isSubmitting: boolean;
  isDeclining: boolean;
  isChecking: boolean;
  failure: OrderFailure | null;
  onConfirm: (approvalId: string) => void;
  onDecline: (approvalId: string) => void;
  onCheckStatus: (approvalId: string) => void;
}

const won = (value: number) => `${value.toLocaleString("ko-KR")}원`;

const remainingLabel = (milliseconds: number) => {
  const totalSeconds = Math.max(0, Math.floor(milliseconds / 1000));
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;

  return `${minutes}분 ${String(seconds).padStart(2, "0")}초 뒤 만료`;
};

const useRemaining = (expiresAt: string, active: boolean) => {
  /*
   * 서버는 존 표시 없이 UTC 를 준다(utils/serverTime.ts 참고). 그대로 읽으면
   * 9시간 과거가 되어 승인이 만들어지자마자 만료로 떨어진다 — 임시 보정이다.
   */
  const deadline = useMemo(() => {
    const parsed = parseServerTime(expiresAt).getTime();
    // 보정이 어긋나면 주문 기능이 통째로 죽는 자리라 개발 중에 티가 나게 둔다.
    assertFreshDeadline("주문 승인 expiresAt", parsed);
    return parsed;
  }, [expiresAt]);
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    if (!active) {
      return;
    }

    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [active]);

  return deadline - now;
};

export default function OrderApprovalCard({
  approval,
  isSubmitting,
  isDeclining,
  isChecking,
  failure,
  onConfirm,
  onDecline,
  onCheckStatus,
}: OrderApprovalCardProps) {
  const isBusy = isSubmitting || isDeclining;
  const [isConfirming, setIsConfirming] = useState(false);
  const status = toApprovalStatus(approval.status);
  const remaining = useRemaining(approval.expiresAt, status === "READY");
  const isExpired = status === "EXPIRED" || remaining <= 0;
  const isReady = status === "READY" && !isExpired;
  const isBuy = approval.side === "BUY";
  const isReal = approval.env === "real";
  const amountLabel = approval.isEstimate ? "예상 주문금액" : "주문금액";
  const sideLabel = isBuy ? "매수" : "매도";

  const showConfirm = isReady && isConfirming;
  // 접수만 되고 체결이 끝나지 않은 주문. 증권사에 체결 여부를 물어볼 수 있다.
  const isOpen =
    status === "SUBMITTING" ||
    status === "SUBMITTED" ||
    status === "PARTIALLY_FILLED";
  const reason = approval.reason ?? failureMessageFor(approval.failureCode ?? null);
  const autoChecked = useRef(false);

  useEffect(() => {
    if (!isOpen || autoChecked.current) {
      return;
    }
    autoChecked.current = true;
    onCheckStatus(approval.approvalId);
  }, [approval.approvalId, isOpen, onCheckStatus]);

  const requestConfirm = useCallback(() => {
    if (isReal) {
      setIsConfirming(true);
      return;
    }

    onConfirm(approval.approvalId);
  }, [approval.approvalId, isReal, onConfirm]);

  const statusNotice = () => {
    if (isSubmitting) {
      return "주문을 전송하고 있어요.";
    }

    switch (status) {
      case "APPROVED":
        return "주문 요청을 보냈어요. 결과는 주문 내역에서 확인해 주세요.";
      case "SUBMITTING":
        return "주문을 처리하고 있어요.";
      case "SUBMITTED":
        return "주문을 전송했어요. 체결을 기다리는 중이에요.";
      case "PARTIALLY_FILLED":
        return `${approval.qty}주 중 ${approval.filledQty ?? 0}주 체결됐어요.`;
      case "FILLED":
        return approval.filledPrice
          ? `${approval.qty}주 체결 완료 · ${won(approval.filledPrice * approval.qty)}`
          : `${approval.qty}주 체결 완료`;
      case "REJECTED":
        return reason ?? "주문이 거부됐어요.";
      case "FAILED":
        return reason ?? "주문 처리에 실패했어요.";
      case "UNKNOWN":
        return reason ?? "주문 결과를 확인하지 못했어요. 주문 내역에서 확인해 주세요.";
      case "CANCELED":
        return approval.filledQty
          ? `${approval.filledQty}주 체결 후 나머지 주문은 취소됐어요.`
          : "주문이 취소됐어요.";
      case "DECLINED":
        return "주문을 거절했어요.";
      case "SUPERSEDED":
        return "새 주문으로 대체됐어요.";
      default:
        return isExpired ? "만료되었어요. 다시 요청해 주세요." : "";
    }
  };

  const notice = statusNotice();
  /*
   * 확인 불가 상태는 빨간 실패 톤으로 보이면 안 된다. 실제로 체결됐을 수 있어서
   * 재주문을 유도하면 이중 주문이 난다. 주의 톤으로 두고 주문 내역으로 보낸다.
   */
  const isUnknown = status === "UNKNOWN";

  return (
    <div
      className={`${style.card} ${status === "SUPERSEDED" ? style.faded : ""}`}
    >
      <div className={style.header}>
        <div className={style.stock}>
          <span className={style.name}>{approval.name}</span>
          <span className={style.symbol}>{approval.symbol}</span>
        </div>
        <div className={style.headerRight}>
          <span
            className={`${style.envBadge} ${approval.env === "real" ? style.envReal : ""}`}
          >
            {approval.env === "real" ? "실전투자" : "모의투자"}
          </span>
          {approval.referencePrice !== null && (
            <span className={style.referencePrice}>
              {won(approval.referencePrice)}
            </span>
          )}
        </div>
      </div>

      <dl className={style.summary}>
        <div className={style.summaryItem}>
          <dt>구분</dt>
          <dd className={isBuy ? style.buy : style.sell}>
            {isBuy ? "매수" : "매도"}
            <span className={style.orderType}>
              {approval.orderType === "LIMIT" ? "지정가" : "시장가"}
            </span>
          </dd>
        </div>
        <div className={style.summaryItem}>
          <dt>수량</dt>
          <dd>
            {approval.qty}주
            {approval.isFullSell && (
              <span className={style.fullSell}>보유 전량</span>
            )}
          </dd>
        </div>
        <div className={style.summaryItem}>
          <dt>{amountLabel}</dt>
          <dd>{won(approval.estimatedAmount)}</dd>
        </div>
      </dl>

      {approval.orderType === "LIMIT" && approval.price !== null && (
        <p className={style.detail}>주문 가격 {won(approval.price)}</p>
      )}

      {approval.worstCaseAmount !== null && (
        <p className={style.detail}>
          {isBuy
            ? `최대 ${won(approval.worstCaseAmount)}까지 사용될 수 있어요.`
            : `최소 ${won(approval.worstCaseAmount)}을 받게 될 수 있어요.`}
        </p>
      )}

      {approval.profitLoss !== null && (
        <p className={style.detail}>
          예상 손익{" "}
          <span className={approval.profitLoss >= 0 ? style.plus : style.minus}>
            {approval.profitLoss >= 0 ? "+" : ""}
            {won(approval.profitLoss)}
            {approval.profitLossRate !== null &&
              ` (${approval.profitLossRate > 0 ? "+" : ""}${approval.profitLossRate}%)`}
          </span>
        </p>
      )}

      {approval.warnings.length > 0 && (
        <ul className={style.warnings}>
          {approval.warnings.map((warning) => (
            <li key={warning}>
              <AlertTriangle size={14} aria-hidden="true" />
              <span>{warning}</span>
            </li>
          ))}
        </ul>
      )}

      {isSubmitting && <OrderSubmitProgress />}

      {showConfirm ? (
        <div className={style.confirmPanel} role="group" aria-label="주문 확인">
          <p className={style.confirmTitle}>실전 계좌로 실제 주문이 전송돼요.</p>
          <p className={style.confirmDetail}>
            {approval.name} {approval.qty}주를 {sideLabel}할까요?
            <span className={style.confirmAmount}>
              {amountLabel} {won(approval.estimatedAmount)}
            </span>
          </p>
          <div className={style.confirmActions}>
            <button
              type="button"
              className={style.cancelButton}
              onClick={() => setIsConfirming(false)}
              disabled={isBusy}
            >
              취소
            </button>
            <button
              type="button"
              className={style.confirmButton}
              onClick={() => onConfirm(approval.approvalId)}
              disabled={isBusy}
            >
              {isSubmitting ? "전송 중…" : "주문하기"}
            </button>
          </div>
        </div>
      ) : (
        <div className={style.footer}>
          <span className={style.footerText} role={isReady ? "timer" : undefined}>
            {isSubmitting
              ? null
              : isReady
                ? remainingLabel(remaining)
                : isUnknown
                  ? null
                  : notice}
          </span>
          {isOpen && (
            <button
              type="button"
              className={style.cancelButton}
              onClick={() => onCheckStatus(approval.approvalId)}
              disabled={isChecking}
            >
              {isChecking ? "확인 중…" : "체결 확인"}
            </button>
          )}
          {isReady && (
            <div className={style.footerActions}>
              <button
                type="button"
                className={style.cancelButton}
                onClick={() => onDecline(approval.approvalId)}
                disabled={isBusy}
              >
                {isDeclining ? "거절 중…" : "거절하기"}
              </button>
              <button
                type="button"
                className={style.confirmButton}
                onClick={requestConfirm}
                disabled={isBusy}
              >
                {isSubmitting ? "전송 중…" : "수락하기"}
              </button>
            </div>
          )}
        </div>
      )}

      {isReady && notice && <p className={style.detail}>{notice}</p>}

      {status === "APPROVED" && (
        <Link className={style.linkButton} to="/orders">
          주문 내역 보기
        </Link>
      )}

      {isUnknown && (
        <div className={style.caution} role="status">
          <AlertTriangle size={16} aria-hidden="true" />
          <div>
            <p className={style.cautionText}>{notice}</p>
            <Link className={style.linkButton} to="/orders">
              주문 내역 보기
            </Link>
          </div>
        </div>
      )}

      {failure !== null && (
        <div className={style.failure} role="alert">
          <p className={style.error}>{failure.message}</p>
          {failure.code === ACCOUNT_NOT_CONNECTED && (
            <>
              <p className={style.detail}>
                주문하려면 증권사 계좌 연결이 필요해요.
              </p>
              <Link className={style.linkButton} to={ACCOUNT_LINK_PATH}>
                계좌 연결하러 가기
              </Link>
            </>
          )}
        </div>
      )}
    </div>
  );
}
