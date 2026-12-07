import { isMobile } from "react-device-detect";
import { Outlet } from "react-router-dom";
import Header from "../components/Header/Header";

export default function Layout() {
  return (
    <div style={{ height: "100%", display: "flex", flexDirection: "column" }}>
      {/*
        모바일 화면은 저마다 상단 바를 직접 들고 있다(랜딩은 전면 히어로, 계좌 연결은 AppBar).
        여기서 데스크톱 헤더까지 얹으면 상단이 두 겹이 되고 노치 영역과도 싸운다.
      */}
      {!isMobile && <Header />}
      <Outlet />
    </div>
  );
}
