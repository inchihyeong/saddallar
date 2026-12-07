import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useLockBodyScroll } from "../../hooks/useLockBodyScroll";
import style from "./Drawer.module.css";

interface Props {
  open: boolean;
  label: string;
  onClose: () => void;
  header?: ReactNode;
  footer?: ReactNode;
  children: ReactNode;
}

/** 이만큼 왼쪽으로 밀면 닫는다. */
const DISMISS_DISTANCE = 72;
const DISMISS_VELOCITY = 0.5;

const ENTER_TRANSITION = "transform 0.32s cubic-bezier(0.32, 0.72, 0, 1)";

/**
 * 왼쪽에서 밀려 나오는 서랍.
 *
 * <p>대화 목록처럼 "지금 화면을 대신하지 않고 옆에서 잠깐 꺼내 보는" 것에는
 * 바텀 시트보다 서랍이 맞다. 목록이 길고, 세로로 훑는 동작이 자연스럽고,
 * 한 손으로 잡았을 때 엄지가 왼쪽 가장자리에서 시작하기 때문이다.</p>
 */
export default function Drawer(props: Props) {
  if (!props.open) return null;
  return <Panel {...props} />;
}

function Panel({ label, onClose, header, footer, children }: Props) {
  const panelRef = useRef<HTMLDivElement>(null);
  const [drag, setDrag] = useState(0);
  const [isDragging, setIsDragging] = useState(false);
  const gesture = useRef<{ startX: number; startedAt: number } | null>(null);

  /*
   * 등장을 @keyframes 대신 상태로 굴린다. animation 은 인라인 스타일을 이기기 때문에
   * 키프레임으로 두면 밀어서 닫을 때 손가락을 따라오지 않는다 — Drawer.module.css 참고.
   */
  const [entered, setEntered] = useState(false);
  useEffect(() => {
    const frame = requestAnimationFrame(() => setEntered(true));
    return () => cancelAnimationFrame(frame);
  }, []);

  useLockBodyScroll(true);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  useEffect(() => {
    panelRef.current?.focus();
  }, []);

  const onPointerDown = useCallback((event: React.PointerEvent) => {
    gesture.current = { startX: event.clientX, startedAt: Date.now() };
    setIsDragging(true);
    event.currentTarget.setPointerCapture(event.pointerId);
  }, []);

  const onPointerMove = useCallback((event: React.PointerEvent) => {
    if (!gesture.current) return;
    // 오른쪽으로는 끌리지 않는다. 서랍이 화면 밖으로 넘어가면 가짜처럼 보인다.
    setDrag(Math.min(0, event.clientX - gesture.current.startX));
  }, []);

  const onPointerUp = useCallback(() => {
    const started = gesture.current;
    gesture.current = null;
    setIsDragging(false);
    if (!started) return;

    const elapsed = Math.max(1, Date.now() - started.startedAt);
    const distance = Math.abs(drag);

    if (distance > DISMISS_DISTANCE || distance / elapsed > DISMISS_VELOCITY) {
      onClose();
      return;
    }
    setDrag(0);
  }, [drag, onClose]);

  return createPortal(
    <div className={style.layer}>
      <button
        type="button"
        className={style.scrim}
        aria-label="닫기"
        onClick={onClose}
        style={{ opacity: entered ? Math.max(0, 1 + drag / 260) : 0 }}
      />
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label={label}
        tabIndex={-1}
        className={style.panel}
        style={{
          transform: `translate3d(${entered ? `${drag}px` : "-100%"}, 0, 0)`,
          // 미는 동안에는 전환을 꺼야 손가락을 그대로 따라온다.
          transition: isDragging ? "none" : ENTER_TRANSITION,
        }}
      >
        {header && <div className={style.header}>{header}</div>}
        <div className={style.body}>{children}</div>
        {footer && <div className={style.footer}>{footer}</div>}

        {/*
          오른쪽 가장자리만 드래그를 받는다. 본문에서 받으면 목록 세로 스크롤과 싸운다.
          닫기는 스크림 탭으로도 되므로 이 띠는 보조 수단이다.
        */}
        <div
          className={style.edge}
          aria-hidden="true"
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={onPointerUp}
        />
      </div>
    </div>,
    document.body,
  );
}
