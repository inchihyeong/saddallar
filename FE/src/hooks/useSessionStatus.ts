import { useEffect } from "react";
import { refreshSession } from "../api/apiClient";
import { useAuthStore } from "../store/authStore";
import { useIsAuthenticated } from "./useIsAuthenticated";

export type SessionStatus = "authenticated" | "restoring" | "unauthenticated";

export const useSessionStatus = (): SessionStatus => {
  const isAuthenticated = useIsAuthenticated();
  const hasSession = useAuthStore((state) => state.user !== null);

  useEffect(() => {
    if (isAuthenticated || !hasSession) {
      return;
    }

    refreshSession().catch(() => {
      useAuthStore.getState().logout();
    });
  }, [isAuthenticated, hasSession]);

  if (isAuthenticated) {
    return "authenticated";
  }

  return hasSession ? "restoring" : "unauthenticated";
};
