import { useState } from "react";
import { Bot, ChevronRight, CircleAlert, Clock3, ReceiptText, RefreshCw } from "lucide-react";
import { useNavigate } from "react-router-dom";
import AppBar from "../../../mobile/components/AppBar/AppBar";
import NotificationBell from "../../../components/Notifications/NotificationBell";
import BottomSheet from "../../../mobile/components/BottomSheet/BottomSheet";
import type {
  OrderHistoryFilter,
  OrderHistoryItem,
  OrderHistoryStatus,
  OrderPeriod,
} from "../api/ordersApi";
import DateRangePicker from "../components/DateRangePicker/DateRangePicker";
import { defaultRange, PERIOD_OPTIONS, rangeLabel } from "../orderPeriod";
import { useOrderHistory } from "../hooks/useOrderHistory";
import style from "../css/Orders.mobile.module.css";
import { parseServerTime } from "../../../utils/serverTime";


const FILTERS: { value: OrderHistoryFilter; label: string }[] = [
  { value: "PENDING", label: "미체결" },
  { value: "FILLED", label: "체결" },
  { value: "FAILED", label: "실패" },
  { value: "ALL", label: "전체" },
];

const STATUS_LABEL: Record<OrderHistoryStatus, string> = {
  PENDING: "접수",
  PARTIAL: "부분체결",
  FILLED: "체결 완료",
  REJECTED: "거부",
  CANCELLED: "취소",
};

const won = (value: number) => `${value.toLocaleString("ko-KR")}원`;

const formatDateTime = (value: string) =>
  parseServerTime(value).toLocaleString("ko-KR", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });

const orderQuestion = (order: OrderHistoryItem) => {
  const side = order.side === "BUY" ? "매수" : "매도";
  return `${order.name}(${order.symbol}) ${side} 주문 ${order.orderId}의 현재 상태가 ${STATUS_LABEL[order.status]}인 이유와 확인할 점을 설명해줘`;
};

const needsBrokerAppGuide = (order: OrderHistoryItem) =>
  (order.status === "PENDING" || order.status === "PARTIAL") &&
  order.remainQty > 0;

/**
 * 주문·체결 내역 — 모바일.
 *
 * <p>데스크톱은 목록과 상세를 좌우로 나란히 두지만, 폰에서는 둘을 같이 놓을 폭이
 * 없다. 목록이 화면을 다 쓰고, 한 건을 누르면 상세가 시트로 올라온다.</p>
 */
export default function OrdersMobile() {
  const navigate = useNavigate();
  const [period, setPeriod] = useState<OrderPeriod>({ days: 7 });
  const [isPickingRange, setIsPickingRange] = useState(false);
  const [filter, setFilter] = useState<OrderHistoryFilter>("ALL");
  const [openedOrderId, setOpenedOrderId] = useState<string | null>(null);
  const { orders, isLoading, error, retry } = useOrderHistory(period, filter);

  const openedOrder = orders.find((order) => order.orderId === openedOrderId) ?? null;

  const askAboutOrder = (order: OrderHistoryItem) => {
    // Chat 라우트가 state.draft 를 읽어 입력창에 채워 준다.
    navigate("/chat", { state: { draft: orderQuestion(order) } });
  };

  return (
    <div className={style.page}>
      <AppBar
        title="주문·체결 내역"
        onBack={() => navigate("/chat")}
        trailing={<NotificationBell inline />}
      />

      {/*
        필터는 화면 위에 붙여 둔다. 목록을 훑다가 기간을 바꾸려고 맨 위까지
        돌아가야 하면 한 손으로 쓰기 어렵다.
      */}
      <div className={style.filters}>
        <div className={style.chipRow} role="group" aria-label="조회 기간">
          {PERIOD_OPTIONS.map(({ days, label }) => {
            const isActive = "days" in period && period.days === days;
            return (
              <button
                type="button"
                key={days}
                className={isActive ? `${style.chip} ${style.chipActive}` : style.chip}
                aria-pressed={isActive}
                onClick={() => {
                  setPeriod({ days });
                  setIsPickingRange(false);
                }}
              >
                {label}
              </button>
            );
          })}
          <button
            type="button"
            className={"startDate" in period ? `${style.chip} ${style.chipActive}` : style.chip}
            aria-pressed={"startDate" in period}
            aria-expanded={isPickingRange}
            onClick={() => setIsPickingRange((open) => !open)}
          >
            {"startDate" in period ? rangeLabel(period.startDate, period.endDate) : "직접 선택"}
          </button>
          <span className={style.chipDivider} aria-hidden="true" />
          {FILTERS.map(({ value, label }) => (
            <button
              type="button"
              key={value}
              className={filter === value ? `${style.chip} ${style.chipActive}` : style.chip}
              aria-pressed={filter === value}
              onClick={() => setFilter(value)}
            >
              {label}
            </button>
          ))}
        </div>
        {isPickingRange && (
          <div className={style.rangePanel}>
            <DateRangePicker
              initial={defaultRange(period)}
              onApply={(range) => {
                setPeriod(range);
                setIsPickingRange(false);
              }}
            />
          </div>
        )}
      </div>

      <main className={style.list}>
        {isLoading ? (
          <div className={style.state} role="status">
            <RefreshCw className={style.spinner} size={22} aria-hidden="true" />
            <strong>주문 내역을 불러오고 있어요</strong>
          </div>
        ) : error ? (
          <div className={style.state} role="alert">
            <CircleAlert size={24} aria-hidden="true" />
            <strong>{error}</strong>
            <button type="button" className={style.stateButton} onClick={retry}>
              다시 불러오기
            </button>
          </div>
        ) : orders.length === 0 ? (
          <div className={style.state}>
            <ReceiptText size={24} aria-hidden="true" />
            <strong>조건에 맞는 주문이 없어요</strong>
            <span>기간이나 주문 상태를 바꿔 확인해 보세요.</span>
          </div>
        ) : (
          <>
            <p className={style.count}>{orders.length}건</p>
            <ul className={style.orders}>
              {orders.map((order) => (
                <li key={order.orderId}>
                  <button
                    type="button"
                    className={style.order}
                    onClick={() => setOpenedOrderId(order.orderId)}
                  >
                    <span className={style.orderTop}>
                      <span className={style.orderName}>
                        <strong>{order.name}</strong>
                        <small>{order.symbol}</small>
                      </span>
                      <span className={`${style.status} ${style[`status${order.status}`]}`}>
                        {STATUS_LABEL[order.status]}
                      </span>
                    </span>

                    <span className={style.orderSummary}>
                      <strong className={order.side === "BUY" ? style.buy : style.sell}>
                        {order.side === "BUY" ? "매수" : "매도"}
                      </strong>
                      {order.orderQty.toLocaleString("ko-KR")}주 ·{" "}
                      {order.orderType === "MARKET" ? "시장가" : won(order.orderPrice ?? 0)}
                    </span>

                    <span className={style.orderMeta}>
                      <Clock3 size={13} aria-hidden="true" />
                      {formatDateTime(order.orderedAt)}
                      <ChevronRight size={15} aria-hidden="true" />
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </>
        )}
      </main>

      <BottomSheet
        open={openedOrder !== null}
        title="주문 상세"
        onClose={() => setOpenedOrderId(null)}
        footer={
          openedOrder ? (
            <button
              type="button"
              className={style.askButton}
              onClick={() => askAboutOrder(openedOrder)}
            >
              <Bot size={18} aria-hidden="true" />
              이 주문에 대해 물어보기
            </button>
          ) : undefined
        }
      >
        {openedOrder && (
          <>
            <div className={style.detailHead}>
              <span className={style.orderName}>
                <strong>{openedOrder.name}</strong>
                <small>{openedOrder.symbol}</small>
              </span>
              <span className={`${style.status} ${style[`status${openedOrder.status}`]}`}>
                {STATUS_LABEL[openedOrder.status]}
              </span>
            </div>

            <dl className={style.detailList}>
              <div>
                <dt>구분</dt>
                <dd className={openedOrder.side === "BUY" ? style.buy : style.sell}>
                  {openedOrder.side === "BUY" ? "매수" : "매도"}
                </dd>
              </div>
              <div><dt>주문 유형</dt><dd>{openedOrder.orderType === "MARKET" ? "시장가" : "지정가"}</dd></div>
              <div><dt>주문 수량</dt><dd>{openedOrder.orderQty.toLocaleString("ko-KR")}주</dd></div>
              <div><dt>체결 수량</dt><dd>{openedOrder.filledQty.toLocaleString("ko-KR")}주</dd></div>
              <div><dt>남은 수량</dt><dd>{openedOrder.remainQty.toLocaleString("ko-KR")}주</dd></div>
              <div><dt>주문 가격</dt><dd>{openedOrder.orderPrice === null ? "시장가" : won(openedOrder.orderPrice)}</dd></div>
              <div><dt>평균 체결가</dt><dd>{openedOrder.avgFillPrice === null ? "-" : won(openedOrder.avgFillPrice)}</dd></div>
              <div><dt>체결 금액</dt><dd>{won(openedOrder.filledAmount)}</dd></div>
              <div><dt>주문 시각</dt><dd>{formatDateTime(openedOrder.orderedAt)}</dd></div>
              {/* 주문번호는 길어서 줄바꿈을 허용한다. 자르면 문의할 때 못 쓴다. */}
              <div><dt>주문번호</dt><dd className={style.orderId}>{openedOrder.orderId}</dd></div>
            </dl>

            {needsBrokerAppGuide(openedOrder) && (
              <div
                className={style.detailCancelNote}
                aria-label="취소·정정 안내"
              >
                <strong>취소·정정 안내</strong>
                <span>
                  남은 {openedOrder.remainQty.toLocaleString("ko-KR")}주를
                  취소·정정하려면 한국투자증권 앱(HTS·MTS)을 이용해 주세요.
                </span>
              </div>
            )}
          </>
        )}
      </BottomSheet>
    </div>
  );
}
