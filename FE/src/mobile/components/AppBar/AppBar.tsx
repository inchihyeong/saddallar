import { ChevronLeft } from "lucide-react";
import type { ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import style from "./AppBar.module.css";

interface Props {
  title: string;
  /** 뒤로가기 표시 여부. 탭 최상위 화면에는 두지 않는다. */
  onBack?: () => void;
  /** 오른쪽 액션 하나. 두 개 넘어가면 모바일에서 오탭이 잦다. */
  trailing?: ReactNode;
  /** 스크롤과 함께 사라지지 않고 상단에 고정 */
  sticky?: boolean;
}

export default function AppBar({ title, onBack, trailing, sticky = true }: Props) {
  const navigate = useNavigate();
  const goBack = onBack ?? (() => navigate(-1));

  return (
    <header className={sticky ? `${style.bar} ${style.sticky}` : style.bar}>
      {onBack === undefined ? (
        <span className={style.slot} aria-hidden="true" />
      ) : (
        <button type="button" className={style.iconButton} onClick={goBack} aria-label="뒤로 가기">
          <ChevronLeft size={24} />
        </button>
      )}
      <h1 className={style.title}>{title}</h1>
      <span className={style.slot}>{trailing}</span>
    </header>
  );
}
