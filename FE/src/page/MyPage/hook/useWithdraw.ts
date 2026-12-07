import { useCallback, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError } from "../../../api/apiClient";
import { useAuthStore } from "../../../store/authStore";
import { withdrawMe } from "../api/userApi";

/** 이미 탈퇴한 계정이면 서버가 404 USER_NOT_FOUND 를 준다 — 실패가 아니라 이미 끝난 상태다. */
const ALREADY_WITHDRAWN_STATUS = 404;
const WITHDRAW_FAILED_MESSAGE = "탈퇴를 처리하지 못했어요. 잠시 후 다시 시도해주세요.";

export const useWithdraw = () => {
  const navigate = useNavigate();
  const clearSession = useAuthStore((state) => state.logout);
  const [isWithdrawing, setIsWithdrawing] = useState(false);
  const [error, setError] = useState("");
  const withdrawing = useRef(false);

  const clearError = useCallback(() => setError(""), []);

  const withdraw = useCallback(async () => {
    if (withdrawing.current) return;

    withdrawing.current = true;
    setIsWithdrawing(true);
    setError("");

    try {
      await withdrawMe();
    } catch (caught) {
      console.error(caught);
      const alreadyGone =
        caught instanceof ApiError && caught.status === ALREADY_WITHDRAWN_STATUS;

      if (!alreadyGone) {
        /*
         * 계좌 연결 해제가 먼저 실패하면 서버는 탈퇴를 진행하지 않는다
         * (증권사 작업 중 409, 증권사 장애 503). 세션을 그대로 둬야 다시 시도할 수 있다.
         * 서버가 내려준 문구는 이미 사용자에게 보여줄 말이라 그대로 쓴다.
         */
        setError(caught instanceof ApiError ? caught.message : WITHDRAW_FAILED_MESSAGE);
        withdrawing.current = false;
        setIsWithdrawing(false);
        return;
      }
    }

    /*
     * 액세스 토큰은 무상태 JWT 라 서버가 회수하지 못한다. 남은 수명(최대 30분) 동안
     * 요청이 통과하므로 프론트가 직접 세션을 비워야 한다.
     */
    clearSession();
    withdrawing.current = false;
    setIsWithdrawing(false);
    navigate("/login", { replace: true });
  }, [clearSession, navigate]);

  return { withdraw, isWithdrawing, error, clearError };
};
