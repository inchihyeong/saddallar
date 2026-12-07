import { useCallback, useEffect, useState } from "react";
import { ApiError } from "../../../api/apiClient";
import { SERVER_EVENT } from "../../../api/eventStream";
import { useServerEvent } from "../../../hooks/useServerEvent";
import {
  getOrderHistory,
  type OrderHistoryFilter,
  type OrderHistoryItem,
  type OrderPeriod,
} from "../api/ordersApi";

const LOAD_FAILED_MESSAGE = "주문·체결 내역을 불러오지 못했어요.";

interface HistoryResult {
  filterKey: string;
  requestKey: string;
  orders: OrderHistoryItem[];
  error: string;
}

export const useOrderHistory = (
  period: OrderPeriod,
  status: OrderHistoryFilter,
) => {
  // 호출하는 쪽이 매번 새 객체를 넘겨도 다시 조회하지 않도록 원시값으로 풀어 둔다.
  const days = "days" in period ? period.days : null;
  const startDate = "startDate" in period ? period.startDate : "";
  const endDate = "endDate" in period ? period.endDate : "";
  const [reloadKey, setReloadKey] = useState(0);
  const filterKey = `${days ?? `${startDate}~${endDate}`}-${status}`;
  const requestKey = `${filterKey}-${reloadKey}`;
  const [result, setResult] = useState<HistoryResult>({
    filterKey: "",
    requestKey: "",
    orders: [],
    error: "",
  });

  const retry = useCallback(() => setReloadKey((key) => key + 1), []);

  useServerEvent(SERVER_EVENT.ORDER_STATE, retry);
  useServerEvent(SERVER_EVENT.RECONNECTED, retry);

  useEffect(() => {
    let isStale = false;

    getOrderHistory(days === null ? { startDate, endDate } : { days }, status)
      .then((response) => {
        if (!isStale) {
          setResult({ filterKey, requestKey, orders: response.orders, error: "" });
        }
      })
      .catch((caught: unknown) => {
        if (isStale) return;
        setResult((prev) =>
          prev.filterKey === filterKey && prev.error === ""
            ? { ...prev, requestKey }
            : {
                filterKey,
                requestKey,
                orders: [],
                error:
                  caught instanceof ApiError
                    ? caught.message
                    : LOAD_FAILED_MESSAGE,
              },
        );
      });

    return () => {
      isStale = true;
    };
  }, [days, startDate, endDate, status, filterKey, requestKey]);

  const isCurrent = result.requestKey === requestKey;
  const keepsPrevious =
    !isCurrent && result.filterKey === filterKey && result.error === "";

  return {
    orders: isCurrent || keepsPrevious ? result.orders : [],
    isLoading: !isCurrent && !keepsPrevious,
    error: isCurrent ? result.error : "",
    retry,
  };
};
