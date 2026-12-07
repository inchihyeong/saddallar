import { Link } from "react-router-dom";
import logo from "../../../assets/logo.svg";
import style from "../css/NotFound.mobile.module.css";

export default function NotFoundMobile() {
  return (
    <main className={style.page}>
      <img className={style.logo} src={logo} alt="" />
      <p className={style.code}>404</p>
      <h1 className={style.title}>페이지를 찾을 수 없어요</h1>
      <p className={style.description}>
        주소가 잘못되었거나, 페이지가 이동 또는 삭제되었어요.
      </p>
      <Link className={style.homeLink} to="/">
        홈으로 가기
      </Link>
    </main>
  );
}
