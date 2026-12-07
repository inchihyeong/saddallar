import { useEffect } from "react";
import { Route, Routes } from "react-router-dom";
import Layout from "./layout/Layout";
import MobileShell from "./mobile/MobileShell";
import NotificationCenter from "./components/Notifications/NotificationCenter";
import OfflineBanner from "./components/OfflineBanner/OfflineBanner";
import RedirectIfAuthenticated from "./components/RedirectIfAuthenticated/RedirectIfAuthenticated";
import RequireAuth from "./components/RequireAuth/RequireAuth";
import { useAuthStorageSync } from "./hooks/useAuthStorageSync";
import Main from "./page/Main/Main";
import Company from "./page/company/Company";
import Login from "./page/Login/Login";
import OAuthCallback from "./page/Login/OAuthCallback/OAuthCallback";
import Chat from "./page/Chat/Chat";
import NotFound from "./page/NotFound/NotFound";
import MyPage from "./page/MyPage/MyPage";
import Orders from "./page/Orders/Orders";
import LegalPage from "./page/Legal/LegalPage";
import { PRIVACY, TERMS } from "./page/Legal/legalDocuments";

function App() {
  useAuthStorageSync();

  useEffect(() => {
    const root = document.documentElement;
    let draggingScrollbar = false;
    const isNearScrollbar = (clientX: number) =>
      clientX >= document.documentElement.clientWidth - 18;

    const showScrollbar = () => root.classList.add("scrollbar-visible");
    const hideScrollbar = () => root.classList.remove("scrollbar-visible");
    const handlePointerMove = (event: PointerEvent) => {
      if (event.pointerType !== "mouse") return;
      if (draggingScrollbar || isNearScrollbar(event.clientX)) {
        showScrollbar();
      } else {
        hideScrollbar();
      }
    };
    const handlePointerDown = (event: PointerEvent) => {
      draggingScrollbar = isNearScrollbar(event.clientX);
      if (draggingScrollbar) showScrollbar();
    };
    const handlePointerUp = (event: PointerEvent) => {
      draggingScrollbar = false;
      if (!isNearScrollbar(event.clientX)) hideScrollbar();
    };

    window.addEventListener("pointermove", handlePointerMove, {
      passive: true,
    });
    window.addEventListener("pointerdown", handlePointerDown, {
      passive: true,
    });
    window.addEventListener("pointerup", handlePointerUp, { passive: true });
    window.addEventListener("blur", hideScrollbar);

    return () => {
      window.removeEventListener("pointermove", handlePointerMove);
      window.removeEventListener("pointerdown", handlePointerDown);
      window.removeEventListener("pointerup", handlePointerUp);
      window.removeEventListener("blur", hideScrollbar);
      hideScrollbar();
    };
  }, []);

  return (
    <MobileShell>
      {/* 어느 화면에서나 같은 자리에 있어야 해서 라우트 밖에 둔다. */}
      <NotificationCenter />
      <OfflineBanner />
      <Routes>
        <Route path="/" element={<Layout />}>
          <Route index element={<Main />} />
          <Route path="company" element={<Company />} />
        </Route>

        <Route element={<RedirectIfAuthenticated />}>
          <Route path="/login" element={<Login />} />
        </Route>
        <Route path="/auth/google/callback" element={<OAuthCallback />} />

        {/* 로그인 화면이 동의를 받는 문서라 로그인 없이 열려야 한다. */}
        <Route path="/terms" element={<LegalPage legal={TERMS} />} />
        <Route path="/privacy" element={<LegalPage legal={PRIVACY} />} />

        <Route element={<RequireAuth />}>
          <Route path="/mypage" element={<MyPage />} />
          <Route path="/chat" element={<Chat />} />
          {/* 보고 있는 방을 URL 에 둔다 — 새로고침해도 그 방에 남는다. */}
          <Route path="/chat/:chatId" element={<Chat />} />
          <Route path="/orders" element={<Orders />} />
        </Route>

        <Route path="*" element={<NotFound />} />
      </Routes>
    </MobileShell>
  );
}

export default App;
