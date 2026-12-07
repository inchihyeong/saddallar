import { useEffect } from "react";

/**
 * 소프트 키보드가 가린 높이를 `--keyboard-inset` 에 실어 준다.
 *
 * <p>모바일 브라우저는 키보드가 올라와도 레이아웃 뷰포트를 줄이지 않는다.
 * 그래서 `position: fixed` 로 화면 아래 붙여 둔 입력창과 버튼이 키보드 뒤로
 * 사라진다. visualViewport 는 실제로 보이는 영역을 알려주므로, 그 차이만큼
 * 하단을 띄우면 입력창이 키보드 바로 위에 남는다.</p>
 *
 * <p>iOS 는 키보드를 열 때 페이지를 통째로 스크롤해 올리기도 해서
 * `offsetTop` 까지 빼 줘야 실제 가려진 높이가 나온다.</p>
 */
export const useVisualViewport = () => {
  useEffect(() => {
    const viewport = window.visualViewport;
    if (!viewport) return;

    const root = document.documentElement;

    const sync = () => {
      const hidden = window.innerHeight - viewport.height - viewport.offsetTop;
      // 1px 미만 흔들림은 무시한다. 스크롤 중 계속 리페인트가 돌면 버벅인다.
      root.style.setProperty("--keyboard-inset", `${Math.max(0, Math.round(hidden))}px`);
    };

    sync();
    viewport.addEventListener("resize", sync);
    viewport.addEventListener("scroll", sync);

    return () => {
      viewport.removeEventListener("resize", sync);
      viewport.removeEventListener("scroll", sync);
      root.style.setProperty("--keyboard-inset", "0px");
    };
  }, []);
};
