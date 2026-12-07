import { useCallback, useRef } from "react";
import { SERVER_EVENT } from "../api/eventStream";
import {
  parseOrderStateEvent,
  type OrderStateEvent,
} from "../page/Chat/api/chatEvents";
import {
  useNotificationStore,
  type AppNotification,
} from "../store/notificationStore";
import { useAuthStore } from "../store/authStore";
import { useServerEvent } from "./useServerEvent";

type NewNotification = Omit<AppNotification, "createdAt" | "read">;

const won = (value: number) => `${value.toLocaleString("ko-KR")}원`;

const fillDetail = (event: OrderStateEvent): string | null => {
  if (event.filledQuantity <= 0) {
    return null;
  }
  const quantity = `${event.requestedQuantity}주 중 ${event.filledQuantity}주 체결`;
  return event.averageFillPrice === null
    ? quantity
    : `${quantity} · 평균 ${won(event.averageFillPrice)}`;
};

/**
 * 주문 변경을 사용자에게 보여 줄 한 줄로 옮긴다.
 *
 * <p>접수 단계는 사용자가 방금 버튼을 눌러 이미 아는 사실이라 알리지 않는다.
 * 사유 문구는 서버가 대화에 남기는 안내 메시지가 맡는다. 여기서 지어내지 않는다.</p>
 */
const toNotification = (event: OrderStateEvent): NewNotification | null => {
  // 안내 메시지가 생긴 변경이면 그 대화로, 아니면 주문 내역으로 보낸다.
  const path = event.chatId === null ? "/orders" : `/chat/${event.chatId}`;
  const id = `order:${event.orderId}:${event.stateVersion}`;
  const side = event.side === "BUY" ? "매수" : "매도";

  switch (event.status) {
    case "FILLED":
      return {
        id,
        title: `${side} 주문이 모두 체결되었어요`,
        body: fillDetail(event),
        tone: "success",
        path,
      };
    case "PARTIALLY_FILLED":
      return {
        id,
        title: `${side} 주문이 일부 체결되었어요`,
        body: fillDetail(event),
        tone: "info",
        path,
      };
    case "CANCELED":
      return {
        id,
        title: `${side} 주문이 취소되었어요`,
        body: fillDetail(event) ?? "체결되지 않은 채 마감되었어요.",
        tone: "warning",
        path,
      };
    case "REJECTED":
      return {
        id,
        title: `${side} 주문이 거부되었어요`,
        body: null,
        tone: "error",
        path,
      };
    case "FAILED":
      return {
        id,
        title: `${side} 주문 처리에 실패했어요`,
        body: null,
        tone: "error",
        path,
      };
    case "UNKNOWN":
      return {
        id,
        title: "주문 결과를 확인하지 못했어요",
        body: "주문·체결 내역에서 확인해 주세요.",
        tone: "warning",
        path: "/orders",
      };
    default:
      return null;
  }
};

/**
 * 체결 결과를 알림으로 받는다.
 *
 * <p>어느 화면에 있든 받아야 하므로 페이지가 아니라 앱 한 곳에서만 부른다.
 * 두 곳에서 부르면 같은 알림이 두 번 쌓인다.</p>
 */
export const useOrderNotifications = () => {
  const add = useNotificationStore((state) => state.add);
  // 알림은 같은 이벤트를 두 번 보낼 수 있다. 지난 이벤트로 알림을 다시 띄우지 않는다.
  const latestVersions = useRef(new Map<number, number>());

  const receive = useCallback(
    (data: unknown) => {
      if (useAuthStore.getState().user === null) {
        return;
      }

      const event = parseOrderStateEvent(data);
      if (event === null) {
        return;
      }

      const current = latestVersions.current.get(event.orderId) ?? -1;
      if (event.stateVersion <= current) {
        return;
      }
      latestVersions.current.set(event.orderId, event.stateVersion);

      const notification = toNotification(event);
      if (notification !== null) {
        add(notification);
      }
    },
    [add],
  );

  useServerEvent(SERVER_EVENT.ORDER_STATE, receive);
};
