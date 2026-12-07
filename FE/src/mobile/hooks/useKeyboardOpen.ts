import { useEffect, useState } from "react";

/** 소프트 키보드를 띄우는 요소. 버튼·select 는 키보드가 아니라 제외한다. */
const isKeyboardTarget = (target: EventTarget | null): boolean => {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable) return true;
  if (target instanceof HTMLTextAreaElement) return true;
  if (target instanceof HTMLInputElement) {
    // 체크박스·라디오·버튼류 input 은 키보드를 부르지 않는다.
    return !["checkbox", "radio", "button", "submit", "reset", "range", "file"].includes(target.type);
  }
  return false;
};

/**
 * 소프트 키보드가 열려 있는지 — 입력 요소에 포커스가 있는지로 판단한다.
 *
 * <p>키보드 높이를 재는 `--keyboard-inset` 방식은 브라우저마다 갈린다.
 * iOS 와 최신 Chrome 은 레이아웃 뷰포트를 그대로 두고 visualViewport 만 줄이므로
 * 높이가 계산되지만, 삼성 브라우저나 일부 안드로이드·PWA 는 레이아웃 뷰포트
 * 자체를 줄여서 계산값이 0 이 된다. 그러면 `bottom: 0` 인 탭바가 키보드 바로
 * 위로 따라 올라와 그대로 보인다.</p>
 *
 * <p>포커스는 어느 브라우저에서나 같은 뜻이라 이걸 기준으로 삼는다.
 * 높이 계산은 입력창을 키보드 위에 붙이는 용도로 그대로 남긴다.</p>
 */
export const useKeyboardOpen = (): boolean => {
  const [open, setOpen] = useState(false);

  useEffect(() => {
    const onFocusIn = (event: FocusEvent) => {
      if (isKeyboardTarget(event.target)) setOpen(true);
    };
    // 다른 입력창으로 옮겨 가면 focusout 뒤 곧바로 focusin 이 오고,
    // React 가 같은 틱의 두 setState 를 묶어 그리므로 탭바가 깜빡이지 않는다.
    const onFocusOut = (event: FocusEvent) => {
      if (isKeyboardTarget(event.target)) setOpen(false);
    };

    document.addEventListener("focusin", onFocusIn);
    document.addEventListener("focusout", onFocusOut);
    return () => {
      document.removeEventListener("focusin", onFocusIn);
      document.removeEventListener("focusout", onFocusOut);
    };
  }, []);

  return open;
};
