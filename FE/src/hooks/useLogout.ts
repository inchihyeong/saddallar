import { useCallback, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { logout as requestLogout } from "../page/Login/api/authApi";
import { useAuthStore } from "../store/authStore";

export const useLogout = () => {
  const navigate = useNavigate();
  const clearSession = useAuthStore((state) => state.logout);
  const [isLoggingOut, setIsLoggingOut] = useState(false);
  const isLoggingOutRef = useRef(false);

  const logout = useCallback(async () => {
    if (isLoggingOutRef.current) {
      return;
    }

    isLoggingOutRef.current = true;
    setIsLoggingOut(true);

    try {
      await requestLogout();
    } catch (caught) {
      console.error(caught);
    } finally {
      clearSession();
      isLoggingOutRef.current = false;
      setIsLoggingOut(false);
      navigate("/login", { replace: true });
    }
  }, [clearSession, navigate]);

  return { logout, isLoggingOut };
};
