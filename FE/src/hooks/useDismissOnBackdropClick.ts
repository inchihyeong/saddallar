import { useEffect, useRef, type RefObject } from "react";

interface Options {
  /** false 면 바깥을 눌러도 닫지 않는다. 전송 중처럼 끊기면 곤란할 때 쓴다. */
  enabled?: boolean;
}

export const useDismissOnBackdropClick = (
  ref: RefObject<HTMLDialogElement | null>,
  onDismiss: () => void,
  { enabled = true }: Options = {},
) => {
  // 리스너를 매번 다시 달지 않으려고 최신 콜백만 갈아 끼운다.
  const dismissRef = useRef(onDismiss);
  useEffect(() => {
    dismissRef.current = onDismiss;
  }, [onDismiss]);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog || !enabled) return;

    let pressedOutside = false;

    const isOutside = (event: MouseEvent) => {
      const rect = dialog.getBoundingClientRect();
      // 닫혀 있으면 크기가 0 이라 모든 좌표가 "바깥"이 된다. 그때는 판단하지 않는다.
      if (rect.width === 0 || rect.height === 0) return false;

      return (
        event.clientX < rect.left ||
        event.clientX > rect.right ||
        event.clientY < rect.top ||
        event.clientY > rect.bottom
      );
    };

    const handlePointerDown = (event: PointerEvent) => {
      pressedOutside = isOutside(event);
    };

    const handleClick = (event: MouseEvent) => {
      // 키보드로 버튼을 누르면 좌표가 0,0 으로 온다. pressedOutside 가 false 라 걸러진다.
      if (pressedOutside && isOutside(event)) {
        dismissRef.current();
      }
      pressedOutside = false;
    };

    dialog.addEventListener("pointerdown", handlePointerDown);
    dialog.addEventListener("click", handleClick);

    return () => {
      dialog.removeEventListener("pointerdown", handlePointerDown);
      dialog.removeEventListener("click", handleClick);
    };
  }, [ref, enabled]);
};
