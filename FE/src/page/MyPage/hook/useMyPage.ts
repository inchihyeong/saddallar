import { useState } from "react";
import { useAuthStore } from "../../../store/authStore";
import { useLogout } from "../../../hooks/useLogout";
import { useConnectedAccount } from "../../../hooks/useConnectedAccount";
import { useOrderHistory } from "../../Orders/hooks/useOrderHistory";
import { useUserProfile } from "./useUserProfile";
import { useWithdraw } from "./useWithdraw";

export type MyPageDialog =
  | "profile"
  | "portfolio"
  | "broker"
  | "security"
  | "withdraw"
  | "logout";

export type InfoDialog = Exclude<MyPageDialog, "profile" | "portfolio">;

export const dialogContent: Record<
  InfoDialog,
  { title: string; description: string }
> = {
  broker: {
    title: "증권사 변경",
    description: "증권사 연결 화면으로 이동할까요? ",
  },
  security: {
    title: "계정 보안",
    description:
      "Google 계정으로 로그인하고 있어요. 비밀번호와 2단계 인증은 Google 계정의 보안 설정에서 관리할 수 있습니다.",
  },
  withdraw: {
    title: "회원 탈퇴",
    description:
      "탈퇴하면 연결된 증권 계좌와 App Key·App Secret이 함께 삭제되고, 대화 기록도 다시 볼 수 없어요. 이 동작은 되돌릴 수 없습니다.",
  },
  logout: {
    title: "로그아웃",
    description:
      "현재 계정에서 로그아웃할까요? 다시 로그인하면 서비스를 이용할 수 있어요.",
  },
};

/** 카드에 얹을 최근 주문의 범위. 목록 화면(/orders)의 기본 기간과 같은 창을 본다. */
const RECENT_ORDER_DAYS = 7;
const RECENT_ORDER_PERIOD = { days: RECENT_ORDER_DAYS };

export default function useMyPage() {
  const user = useAuthStore((state) => state.user);
  const {
    profile,
    isLoading: isProfileLoading,
    error: profileError,
    retry: retryProfile,
    applyProfile,
  } = useUserProfile();
  const {
    account,
    status: accountStatus,
    error: accountError,
    balance,
    isBalanceLoading,
    balanceError,
    retry: retryAccount,
  } = useConnectedAccount();
  const { logout, isLoggingOut } = useLogout();
  const {
    withdraw,
    isWithdrawing,
    error: withdrawError,
    clearError: clearWithdrawError,
  } = useWithdraw();
  // 카드에는 건수와 가장 최근 한 건만 얹는다. 전체 목록은 /orders 가 따로 갖고 있다.
  const {
    orders: recentOrders,
    isLoading: isOrdersLoading,
    error: ordersError,
  } = useOrderHistory(RECENT_ORDER_PERIOD, "ALL");
  const [dialog, setDialog] = useState<MyPageDialog | null>(null);

  // 서버 응답을 우선하되, 도착 전까지는 로그인 때 저장해 둔 값을 그대로 보여준다.
  const displayProfile = {
    name: profile?.name ?? user?.name ?? "",
    email: profile?.email ?? user?.email ?? "",
    profileImg: profile?.profileImg ?? user?.profileImg ?? "",
    provider: profile?.provider ?? "",
  };

  return {
    user,
    profile: displayProfile,
    isProfileLoading,
    profileError,
    retryProfile,
    applyProfile,
    account,
    accountStatus,
    accountError,
    balance: balance?.summary ?? null,
    positions: balance?.positions ?? [],
    isBalanceLoading,
    balanceError,
    retryAccount,
    recentOrders,
    isOrdersLoading,
    ordersError,
    recentOrderDays: RECENT_ORDER_DAYS,
    dialog,
    setDialog,
    logout,
    isLoggingOut,
    withdraw,
    isWithdrawing,
    withdrawError,
    clearWithdrawError,
  };
}
