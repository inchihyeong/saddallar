import style from "./OrderSubmitProgress.module.css";

export default function OrderSubmitProgress() {
  return (
    <div className={style.progress} role="status" aria-live="polite">
      <span className={style.dot} aria-hidden="true">
        ●
      </span>
      <span>주문을 전송하고 있어요</span>
    </div>
  );
}
