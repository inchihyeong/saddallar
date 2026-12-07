import { Navigate, Outlet } from "react-router-dom";
import PageLoader from "../PageLoader/PageLoader";
import { useSessionStatus } from "../../hooks/useSessionStatus";

export default function RedirectIfAuthenticated() {
  const status = useSessionStatus();

  if (status === "restoring") {
    return <PageLoader message="로그인 상태를 확인하고 있어요..." />;
  }

  if (status === "authenticated") {
    return <Navigate to="/chat" replace />;
  }

  return <Outlet />;
}
