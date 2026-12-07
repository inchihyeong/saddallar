import { useCallback, useEffect, useState } from "react";
import { ApiError } from "../api/apiClient";
import {
  getAccountBalance,
  getConnectedAccount,
  type AccountBalance,
  type ConnectedAccount,
} from "../api/accountApi";

const NOT_FOUND_STATUS = 404;
const ACCOUNT_FAILED_MESSAGE = "계좌 정보를 불러오지 못했어요.";
const BALANCE_FAILED_MESSAGE = "자산 정보를 불러오지 못했어요.";

export type AccountStatus = "loading" | "connected" | "disconnected" | "error";

/**
 * 계좌 정보와 잔고를 나눠서 불러온다.
 *
 * <p>계좌 조회는 DB 만 읽어 즉시 끝나지만 잔고는 증권사를 실시간으로 부른다.
 * 하나로 묶으면 증권사가 느리거나 죽었을 때 증권사 이름조차 못 그린다.
 * 그래서 계좌부터 그리고 잔고는 따로 채운다.</p>
 */
export const useConnectedAccount = () => {
  const [account, setAccount] = useState<ConnectedAccount | null>(null);
  const [status, setStatus] = useState<AccountStatus>("loading");
  const [error, setError] = useState("");

  const [balance, setBalance] = useState<AccountBalance | null>(null);
  const [isBalanceLoading, setIsBalanceLoading] = useState(false);
  const [balanceError, setBalanceError] = useState("");

  const [reloadKey, setReloadKey] = useState(0);

  const retry = useCallback(() => {
    setStatus("loading");
    setError("");
    setBalanceError("");
    setReloadKey((key) => key + 1);
  }, []);

  useEffect(() => {
    let isStale = false;

    const load = async () => {
      let connected: ConnectedAccount;

      try {
        connected = await getConnectedAccount();
      } catch (caught) {
        console.error(caught);
        if (isStale) return;

        if (caught instanceof ApiError && caught.status === NOT_FOUND_STATUS) {
          setAccount(null);
          setBalance(null);
          setStatus("disconnected");
          return;
        }

        setStatus("error");
        setError(caught instanceof ApiError ? caught.message : ACCOUNT_FAILED_MESSAGE);
        return;
      }

      if (isStale) return;
      setAccount(connected);
      setStatus("connected");

      setIsBalanceLoading(true);
      setBalanceError("");
      try {
        const snapshot = await getAccountBalance();
        if (!isStale) {
          setBalance(snapshot);
        }
      } catch (caught) {
        console.error(caught);
        if (!isStale) {
          // 429·502 는 서버가 사용자에게 보여줄 문구를 이미 담아 보낸다.
          setBalanceError(caught instanceof ApiError ? caught.message : BALANCE_FAILED_MESSAGE);
        }
      } finally {
        if (!isStale) {
          setIsBalanceLoading(false);
        }
      }
    };

    load();

    return () => {
      isStale = true;
    };
  }, [reloadKey]);

  return { account, status, error, balance, isBalanceLoading, balanceError, retry };
};
