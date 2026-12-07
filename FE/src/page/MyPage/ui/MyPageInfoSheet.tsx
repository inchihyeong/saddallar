import { useState } from "react";
import { Link } from "react-router-dom";
import BottomSheet from "../../../mobile/components/BottomSheet/BottomSheet";
import { dialogContent, type InfoDialog } from "../hook/useMyPage";
import style from "../css/MyPage.mobile.module.css";

interface Props {
  kind: InfoDialog;
  onClose: () => void;
  onLogout: () => Promise<void>;
  isLoggingOut: boolean;
  onWithdraw: () => Promise<void>;
  isWithdrawing: boolean;
  withdrawError: string;
}

/** 데스크톱의 안내 다이얼로그를 모바일에서는 바텀 시트로 띄운다. */
export default function MyPageInfoSheet({
  kind,
  onClose,
  onLogout,
  isLoggingOut,
  onWithdraw,
  isWithdrawing,
  withdrawError,
}: Props) {
  const content = dialogContent[kind];

  /*
   * 탈퇴는 되돌릴 수 없고 증권 인증정보까지 함께 지운다. 시트는 엄지가 닿는
   * 자리에 버튼이 있어 더 쉽게 눌리므로, 확인란을 체크해야 열리게 둔다.
   */
  const [acknowledged, setAcknowledged] = useState(false);

  return (
    <BottomSheet
      open
      title={content.title}
      onClose={onClose}
      footer={
        <>
          <button
            type="button"
            className={style.sheetGhostButton}
            onClick={onClose}
            disabled={isWithdrawing}
          >
            닫기
          </button>
          {kind === "broker" && (
            <Link className={style.sheetPrimaryLink} to="/company" onClick={onClose}>
              연결 화면으로
            </Link>
          )}
          {kind === "security" && (
            <a
              className={style.sheetPrimaryLink}
              href="https://myaccount.google.com/security"
              target="_blank"
              rel="noreferrer"
            >
              Google 계정 관리
            </a>
          )}
          {kind === "logout" && (
            <button
              type="button"
              className={style.sheetDangerButton}
              disabled={isLoggingOut}
              onClick={() => void onLogout()}
            >
              {isLoggingOut ? "로그아웃 중…" : "로그아웃"}
            </button>
          )}
          {kind === "withdraw" && (
            <button
              type="button"
              className={style.sheetDangerButton}
              disabled={!acknowledged || isWithdrawing}
              onClick={() => void onWithdraw()}
            >
              {isWithdrawing ? "탈퇴 처리 중…" : "탈퇴하기"}
            </button>
          )}
        </>
      }
    >
      <p className={style.sheetBody}>{content.description}</p>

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
          {withdrawError && <p className={style.sheetError} role="alert">{withdrawError}</p>}
        </>
      )}
    </BottomSheet>
  );
}
