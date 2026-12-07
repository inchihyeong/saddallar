import { useEffect } from "react";

/**
 * 시트나 모달이 떠 있는 동안 뒤 페이지가 같이 스크롤되는 걸 막는다.
 *
 * <p>`overflow: hidden` 만으로는 iOS 사파리가 body 를 계속 끌어 내린다.
 * 스크롤 위치를 고정한 뒤 닫을 때 되돌려 놔야 제자리에 남는다.</p>
 */
export const useLockBodyScroll = (locked: boolean) => {
  useEffect(() => {
    if (!locked) return;

    const { body } = document;
    const scrollY = window.scrollY;
    const previous = {
      position: body.style.position,
      top: body.style.top,
      width: body.style.width,
      overflow: body.style.overflow,
    };

    body.style.position = "fixed";
    body.style.top = `-${scrollY}px`;
    body.style.width = "100%";
    body.style.overflow = "hidden";

    return () => {
      body.style.position = previous.position;
      body.style.top = previous.top;
      body.style.width = previous.width;
      body.style.overflow = previous.overflow;
      window.scrollTo(0, scrollY);
    };
  }, [locked]);
};
