import { useEffect, useRef } from "react";
import { X } from "lucide-react";
import { useDismissOnBackdropClick } from "../../../hooks/useDismissOnBackdropClick";
import PortfolioDetail from "../components/PortfolioDetail";
import type { BalancePosition, BalanceSummary } from "../../../api/accountApi";
import style from "../css/MyPage.module.css";

interface Props {
  summary: BalanceSummary;
  positions: BalancePosition[];
  onClose: () => void;
}

export default function PortfolioDialog({ summary, positions, onClose }: Props) {
  const ref = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);

  useDismissOnBackdropClick(ref, onClose);

  return (
    <dialog
      ref={ref}
      className={`${style.dialog} ${style.wideDialog}`}
      onCancel={onClose}
      aria-labelledby="portfolio-dialog-title"
    >
      <button type="button" className={style.closeButton} onClick={onClose} aria-label="닫기">
        <X size={22} />
      </button>
      <h2 id="portfolio-dialog-title">포트폴리오</h2>
      <PortfolioDetail summary={summary} positions={positions} />
    </dialog>
  );
}
