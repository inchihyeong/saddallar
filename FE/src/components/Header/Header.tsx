import { Link } from "react-router-dom";
import style from "./Header.module.css";
import logo from "../../assets/logo.svg";

export default function Header() {
  return (
    <header className={style.header}>
      <div className={style.container}>
        {/* 로그인하지 않았으면 /chat 앞의 RequireAuth 가 로그인 화면으로 보낸다. */}
        <Link to="/chat" className={style.logoContainer} aria-label="사달라 대화로 이동">
          <img src={logo} alt="" className={style.logo} />
          <span>사달라</span>
        </Link>
      </div>
    </header>
  );
}
