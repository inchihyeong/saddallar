import { CircleUser, MessagesSquare } from "lucide-react";
import { NavLink } from "react-router-dom";
import style from "./BottomNav.module.css";

const TABS = [
  { to: "/chat", label: "채팅", Icon: MessagesSquare },
  { to: "/mypage", label: "마이페이지", Icon: CircleUser },
] as const;

/**
 * 하단 고정 내비게이션.
 *
 * <p>채팅과 마이페이지 둘만 둔다. 계좌 연결은 한 번 끝내고 마는 설정이라
 * 상시 노출할 자리가 아니다 — 마이페이지와 채팅 서랍에서 들어간다.</p>
 *
 * <p>홈 인디케이터가 있는 기기에서는 탭이 인디케이터에 겹치므로
 * safe-area 만큼 아래를 더 채운다.</p>
 */
export default function BottomNav() {
  return (
    <nav className={style.nav} aria-label="주요 메뉴">
      {TABS.map(({ to, label, Icon }) => (
        <NavLink
          key={to}
          to={to}
          className={({ isActive }) => (isActive ? `${style.tab} ${style.active}` : style.tab)}
        >
          {({ isActive }) => (
            <>
              <Icon size={22} strokeWidth={isActive ? 2.2 : 1.7} aria-hidden="true" />
              <span>{label}</span>
            </>
          )}
        </NavLink>
      ))}
    </nav>
  );
}
