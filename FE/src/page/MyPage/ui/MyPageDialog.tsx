import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { X } from "lucide-react";
import { useDismissOnBackdropClick } from "../../../hooks/useDismissOnBackdropClick";
import { dialogContent, type InfoDialog } from "../hook/useMyPage";
import style from "../css/MyPage.module.css";

interface Props {
  kind: InfoDialog;
  onClose: () => void;
  onLogout: () => Promise<void>;
  isLoggingOut: boolean;
  onWithdraw: () => Promise<void>;
  isWithdrawing: boolean;
  withdrawError: string;
}

export default function MyPageDialog({
  kind,
  onClose,
  onLogout,
  isLoggingOut,
  onWithdraw,
  isWithdrawing,
  withdrawError,
}: Props) {
  const ref = useRef<HTMLDialogElement>(null);
  const content = dialogContent[kind];

  /*
   * 탈퇴는 되돌릴 수 없고 증권 인증정보까지 함께 지운다. 닫기 옆의 버튼을
   * 한 번 잘못 누르는 것만으로 끝나면 안 되므로, 확인란을 체크해야 열린다.
   */
  const [acknowledged, setAcknowledged] = useState(false);

  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);

  useDismissOnBackdropClick(ref, onClose, { enabled: !isWithdrawing });

  return (
    <dialog ref={ref} className={style.dialog} onCancel={onClose} aria-labelledby="mypage-dialog-title">
      <button type="button" className={style.closeButton} onClick={onClose} aria-label="닫기"><X size={22} /></button>
      <h2 id="mypage-dialog-title">{content.title}</h2>
      <p>{content.description}</p>

      {kind === "withdraw" && (
        <>
          <label className={style.confirmCheck}>
            <input
              type="checkbox"
              checked={acknowledged}
              disabled={isWithdrawing}
              onChange={(event) => setAcknowledged(event.target.checked)}
            />
            <span>위 내용을 확인했고, 탈퇴에 동의합니다.</span>
          </label>
          {withdrawError && <p className={style.dialogError} role="alert">{withdrawError}</p>}
        </>
      )}

      <div className={style.dialogActions}>
        <button type="button" className={style.outlineButton} onClick={onClose} disabled={isWithdrawing}>닫기</button>
        {kind === "broker" && <Link className={style.primaryButton} to="/company">연결 화면으로</Link>}
        {kind === "security" && <a className={style.primaryButton} href="https://myaccount.google.com/security" target="_blank" rel="noreferrer">Google 계정 관리</a>}
        {kind === "logout" && <button type="button" className={style.primaryButton} disabled={isLoggingOut} onClick={() => void onLogout()}>{isLoggingOut ? "로그아웃 중…" : "로그아웃"}</button>}
        {kind === "withdraw" && (
          <button
            type="button"
            className={style.dangerButton}
            disabled={!acknowledged || isWithdrawing}
            onClick={() => void onWithdraw()}
          >
            {isWithdrawing ? "탈퇴 처리 중…" : "탈퇴하기"}
          </button>
        )}
      </div>
    </dialog>
  );
}
