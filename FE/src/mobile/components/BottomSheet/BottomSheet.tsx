import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useLockBodyScroll } from "../../hooks/useLockBodyScroll";
import style from "./BottomSheet.module.css";

interface Props {
  open: boolean;
  title: string;
  onClose: () => void;
  children: ReactNode;
  /** 시트 하단에 고정으로 남는 영역. 키보드가 올라와도 가려지지 않는다. */
  footer?: ReactNode;
  /** 내용이 길어 화면을 거의 다 써야 할 때 */
  fullHeight?: boolean;
}

/** 이만큼 끌어내리면 닫는다. 살짝 스친 것과 닫으려는 의도를 가르는 선. */
const DISMISS_DISTANCE = 96;
const DISMISS_VELOCITY = 0.55;
/** 이 거리를 넘겨야 "끄는 중"으로 본다. 탭이 미세하게 흔들려도 시트가 들썩이지 않게. */
const DRAG_SLOP = 6;

const ENTER_TRANSITION = "transform 0.34s cubic-bezier(0.32, 0.72, 0, 1)";

/**
 * 바텀 시트.
 *
 * <p>닫힐 때 통째로 언마운트된다 — 그래야 끌어 내린 거리 같은 내부 상태가
 * 저절로 초기화되고, 다음에 열 때 항상 제자리에서 올라온다.</p>
 */
export default function BottomSheet(props: Props) {
  if (!props.open) return null;
  return <Sheet {...props} />;
}

function Sheet({ title, onClose, children, footer, fullHeight }: Props) {
  const sheetRef = useRef<HTMLDivElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const [drag, setDrag] = useState(0);
  const [isDragging, setIsDragging] = useState(false);
  const gesture = useRef<{ startY: number; startedAt: number; active: boolean } | null>(null);

  /*
   * 등장을 CSS @keyframes 가 아니라 상태로 굴린다.
   *
   * <p>animation 은 캐스케이드에서 인라인 스타일보다 세다. fill-mode 가 both 면
   * 애니메이션이 끝난 뒤에도 키프레임의 transform 이 계속 이겨서, 드래그로 넣는
   * transform 이 아예 화면에 반영되지 않는다 — 잡고 내려도 시트가 안 움직인다.
   * 첫 프레임만 아래에 두고 다음 프레임에 제자리로 보내면 transition 으로도 같은
   * 등장이 나오고, transform 의 주인은 계속 인라인 스타일로 남는다.</p>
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

  // 열리면 포커스를 시트 안으로 옮긴다. 안 그러면 뒤 화면 버튼에 포커스가 남는다.
  useEffect(() => {
    sheetRef.current?.focus();
  }, []);

  /** 손잡이에서 시작한 제스처는 언제나 시트를 끈다. */
  const beginFromGrip = useCallback((event: React.PointerEvent) => {
    gesture.current = { startY: event.clientY, startedAt: Date.now(), active: true };
    setIsDragging(true);
    event.currentTarget.setPointerCapture(event.pointerId);
  }, []);

  const moveFromGrip = useCallback((event: React.PointerEvent) => {
    const started = gesture.current;
    if (!started?.active) return;
    // 위로는 끌리지 않는다. 시트가 천장에 붙어 늘어나면 가짜처럼 보인다.
    setDrag(Math.max(0, event.clientY - started.startY));
  }, []);

  /**
   * 본문에서 시작한 제스처는 "맨 위에서 아래로 끌 때"만 시트를 끈다.
   *
   * <p>네이티브 시트가 이렇게 동작한다 — 목록을 훑다가 맨 위에 닿은 뒤
   * 계속 내리면 그때부터 시트가 따라 내려온다.</p>
   */
  const beginFromBody = useCallback((event: React.PointerEvent) => {
    if (event.pointerType === "mouse") return;
    gesture.current = { startY: event.clientY, startedAt: Date.now(), active: false };
  }, []);

  const moveFromBody = useCallback((event: React.PointerEvent) => {
    const started = gesture.current;
    if (!started) return;

    const delta = event.clientY - started.startY;

    if (!started.active) {
      const atTop = (bodyRef.current?.scrollTop ?? 0) <= 0;
      if (!atTop || delta <= DRAG_SLOP) return;

      started.active = true;
      setIsDragging(true);
      event.currentTarget.setPointerCapture(event.pointerId);
    }

    setDrag(Math.max(0, delta - DRAG_SLOP));
  }, []);

  const end = useCallback(() => {
    const started = gesture.current;
    gesture.current = null;
    setIsDragging(false);
    if (!started?.active) return;

    const elapsed = Math.max(1, Date.now() - started.startedAt);

    // 멀리 끌었거나, 짧아도 빠르게 튕겼으면 닫는다.
    if (drag > DISMISS_DISTANCE || drag / elapsed > DISMISS_VELOCITY) {
      onClose();
      return;
    }
    setDrag(0);
  }, [drag, onClose]);

  const offset = entered ? `${drag}px` : "100%";

  return createPortal(
    <div className={style.layer}>
      <button
        type="button"
        className={style.scrim}
        aria-label="닫기"
        onClick={onClose}
        // 끌어내린 만큼 뒤 화면이 드러난다 — 손가락을 따라 배경이 밝아져야 진짜처럼 느껴진다.
        style={{ opacity: entered ? Math.max(0, 1 - drag / 320) : 0 }}
      />
      <div
        ref={sheetRef}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        tabIndex={-1}
        className={`${style.sheet} ${fullHeight ? style.full : ""}`}
        style={{
          transform: `translate3d(0, ${offset}, 0)`,
          // 끄는 동안에는 전환을 꺼야 손가락을 그대로 따라온다.
          transition: isDragging ? "none" : ENTER_TRANSITION,
        }}
      >
        <div
          className={style.grip}
          onPointerDown={beginFromGrip}
          onPointerMove={moveFromGrip}
          onPointerUp={end}
          onPointerCancel={end}
        >
          <span className={style.gripBar} aria-hidden="true" />
          <h2 className={style.title}>{title}</h2>
        </div>

        <div
          ref={bodyRef}
          className={style.body}
          onPointerDown={beginFromBody}
          onPointerMove={moveFromBody}
          onPointerUp={end}
          onPointerCancel={end}
        >
          {children}
        </div>

        {footer && <div className={style.footer}>{footer}</div>}
      </div>
    </div>,
    document.body,
  );
}
