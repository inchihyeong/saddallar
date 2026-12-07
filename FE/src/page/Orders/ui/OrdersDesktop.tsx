import {
  ArrowLeft,
  Bot,
  ChevronRight,
  CircleAlert,
  Clock3,
  RefreshCw,
  ReceiptText,
} from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import logo from "../../../assets/logo.svg";
import type {
  OrderHistoryFilter,
  OrderHistoryItem,
  OrderHistoryStatus,
  OrderPeriod,
} from "../api/ordersApi";
import DateRangePicker from "../components/DateRangePicker/DateRangePicker";
import { defaultRange, PERIOD_OPTIONS, rangeLabel } from "../orderPeriod";
import { useOrderHistory } from "../hooks/useOrderHistory";
import style from "../Orders.module.css";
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

export default function OrdersDesktop() {
  const navigate = useNavigate();
  const [period, setPeriod] = useState<OrderPeriod>({ days: 7 });
  const [isPickingRange, setIsPickingRange] = useState(false);
  const [filter, setFilter] = useState<OrderHistoryFilter>("ALL");
  const [selectedOrderId, setSelectedOrderId] = useState<string | null>(null);
  const { orders, isLoading, error, retry } = useOrderHistory(period, filter);

  const selectedOrder =
    orders.find((order) => order.orderId === selectedOrderId) ??
    orders[0] ??
    null;

  return (
    <div className={style.page}>
      <header className={style.header}>
        <button
          type="button"
          className={style.backButton}
          aria-label="채팅으로 돌아가기"
          onClick={() => navigate("/chat")}
        >
          <ArrowLeft size={20} />
        </button>
        <button
          type="button"
          className={style.brand}
          aria-label="채팅으로 이동"
          onClick={() => navigate("/chat")}
        >
          <img src={logo} alt="" />
          <span>사달라</span>
        </button>
      </header>

      <main className={style.main}>
        <div className={style.titleBlock}>
          <span className={style.titleIcon}>
            <ReceiptText size={23} />
          </span>
          <div>
            <h1>주문·체결 내역</h1>
            <p>주문 접수부터 체결까지 한곳에서 확인하세요.</p>
          </div>
        </div>

        <section className={style.filters} aria-label="주문 내역 필터">
          <div className={style.filterGroup}>
            <span>조회 기간</span>
            <div>
              {PERIOD_OPTIONS.map(({ days, label }) => {
                const isActive = "days" in period && period.days === days;
                return (
                  <button
                    type="button"
                    key={days}
                    className={isActive ? style.activeFilter : ""}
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
                className={"startDate" in period ? style.activeFilter : ""}
                aria-pressed={"startDate" in period}
                aria-expanded={isPickingRange}
                onClick={() => setIsPickingRange((open) => !open)}
              >
                {"startDate" in period
                  ? rangeLabel(period.startDate, period.endDate)
                  : "직접 선택"}
              </button>
            </div>
          </div>
          <div className={style.filterGroup}>
            <span>주문 상태</span>
            <div>
              {FILTERS.map(({ value, label }) => (
                <button
                  type="button"
                  key={value}
                  className={filter === value ? style.activeFilter : ""}
                  aria-pressed={filter === value}
                  onClick={() => setFilter(value)}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
        </section>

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

        <div className={style.content}>
          <section className={style.listPanel} aria-label="주문 목록">
            <div className={style.panelHeader}>
              <h2>주문 목록</h2>
              {!isLoading && !error && <span>{orders.length}건</span>}
            </div>

            {isLoading ? (
              <div className={style.state} role="status">
                <RefreshCw className={style.spinner} size={22} />
                <strong>주문 내역을 불러오고 있어요</strong>
              </div>
            ) : error ? (
              <div className={style.state} role="alert">
                <CircleAlert size={24} />
                <strong>{error}</strong>
                <span>잠시 후 다시 시도해 주세요.</span>
                <button type="button" onClick={retry}>다시 불러오기</button>
              </div>
            ) : orders.length === 0 ? (
              <div className={style.state}>
                <ReceiptText size={24} />
                <strong>조건에 맞는 주문이 없어요</strong>
                <span>기간이나 주문 상태를 바꿔 확인해 보세요.</span>
              </div>
            ) : (
              <ul className={style.orderList}>
                {orders.map((order) => (
                  <li key={order.orderId}>
                    <button
                      type="button"
                      className={
                        selectedOrder?.orderId === order.orderId
                          ? style.selectedOrder
                          : ""
                      }
                      onClick={() => setSelectedOrderId(order.orderId)}
                    >
                      <span className={style.orderTop}>
                        <span>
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
                        {order.orderQty.toLocaleString("ko-KR")}주 · {order.orderType === "MARKET" ? "시장가" : won(order.orderPrice ?? 0)}
                      </span>
                      <span className={style.orderMeta}>
                        <Clock3 size={13} />
                        {formatDateTime(order.orderedAt)}
                        <ChevronRight size={15} />
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <aside className={style.detailPanel} aria-label="주문 상세">
            {selectedOrder ? (
              <>
                <div className={style.panelHeader}>
                  <h2>주문 상세</h2>
                  <span className={`${style.status} ${style[`status${selectedOrder.status}`]}`}>
                    {STATUS_LABEL[selectedOrder.status]}
                  </span>
                </div>
                <div className={style.detailStock}>
                  <strong>{selectedOrder.name}</strong>
                  <span>{selectedOrder.symbol}</span>
                </div>
                <dl className={style.detailList}>
                  <div><dt>구분</dt><dd className={selectedOrder.side === "BUY" ? style.buy : style.sell}>{selectedOrder.side === "BUY" ? "매수" : "매도"}</dd></div>
                  <div><dt>주문 유형</dt><dd>{selectedOrder.orderType === "MARKET" ? "시장가" : "지정가"}</dd></div>
                  <div><dt>주문 수량</dt><dd>{selectedOrder.orderQty.toLocaleString("ko-KR")}주</dd></div>
                  <div><dt>체결 수량</dt><dd>{selectedOrder.filledQty.toLocaleString("ko-KR")}주</dd></div>
                  <div><dt>남은 수량</dt><dd>{selectedOrder.remainQty.toLocaleString("ko-KR")}주</dd></div>
                  <div><dt>주문 가격</dt><dd>{selectedOrder.orderPrice === null ? "시장가" : won(selectedOrder.orderPrice)}</dd></div>
                  <div><dt>평균 체결가</dt><dd>{selectedOrder.avgFillPrice === null ? "-" : won(selectedOrder.avgFillPrice)}</dd></div>
                  <div><dt>체결 금액</dt><dd>{won(selectedOrder.filledAmount)}</dd></div>
                  <div><dt>주문 시각</dt><dd>{formatDateTime(selectedOrder.orderedAt)}</dd></div>
                  <div><dt>주문번호</dt><dd>{selectedOrder.orderId}</dd></div>
                </dl>
                {needsBrokerAppGuide(selectedOrder) && (
                  <div
                    className={style.detailCancelNote}
                    aria-label="취소·정정 안내"
                  >
                    <strong>취소·정정 안내</strong>
                    <span>
                      남은 {selectedOrder.remainQty.toLocaleString("ko-KR")}주를
                      취소·정정하려면 한국투자증권 앱(HTS·MTS)을 이용해 주세요.
                    </span>
                  </div>
                )}
                <button
                  type="button"
                  className={style.askButton}
                  onClick={() =>
                    navigate("/chat", {
                      state: { draft: orderQuestion(selectedOrder) },
                    })
                  }
                >
                  <Bot size={18} />
                  이 주문에 대해 AI에게 물어보기
                </button>
              </>
            ) : (
              <div className={style.state}>
                <ReceiptText size={24} />
                <strong>주문을 선택해 주세요</strong>
                <span>선택한 주문의 상세 상태가 여기에 표시돼요.</span>
              </div>
            )}
          </aside>
        </div>
      </main>
    </div>
  );
}
