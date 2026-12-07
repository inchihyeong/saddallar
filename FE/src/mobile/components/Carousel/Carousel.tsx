import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import style from "./Carousel.module.css";

interface Props {
  label: string;
  children: ReactNode;
  /** 카드 한 장이 차지할 너비. 다음 장이 살짝 보여야 넘길 수 있다는 게 전달된다. */
  itemWidth?: string;
  /** 점 표시기 숨김 — 카드가 2장 이하로 뻔할 때 */
  hideDots?: boolean;
}

/**
 * 가로 캐러셀.
 *
 * <p>드래그를 JS 로 흉내 내지 않고 브라우저의 가로 스크롤 + scroll-snap 을 쓴다.
 * 그래야 제스처 시작 방향을 브라우저가 판단해서, 세로로 그으면 페이지가 스크롤되고
 * 가로로 그으면 캐러셀만 넘어간다 — 둘이 서로를 뺏지 않는다.</p>
 */
export default function Carousel({ label, children, itemWidth = "82%", hideDots }: Props) {
  const trackRef = useRef<HTMLDivElement>(null);
  const [active, setActive] = useState(0);
  const [count, setCount] = useState(0);

  const syncActive = useCallback(() => {
    const track = trackRef.current;
    if (!track) return;

    const items = Array.from(track.children) as HTMLElement[];
    setCount(items.length);

    // 트랙 중앙에 가장 가까운 카드를 현재 장으로 본다.
    const center = track.scrollLeft + track.clientWidth / 2;
    let nearest = 0;
    let shortest = Infinity;
    items.forEach((item, index) => {
      const distance = Math.abs(item.offsetLeft + item.offsetWidth / 2 - center);
      if (distance < shortest) {
        shortest = distance;
        nearest = index;
      }
    });
    setActive(nearest);
  }, []);

  useEffect(() => {
    syncActive();
  }, [syncActive, children]);

  const goTo = (index: number) => {
    const track = trackRef.current;
    const item = track?.children[index] as HTMLElement | undefined;
    if (!track || !item) return;
    track.scrollTo({ left: item.offsetLeft - 16, behavior: "smooth" });
  };

  return (
    <div className={style.carousel}>
      <div
        ref={trackRef}
        className={style.track}
        role="group"
        aria-label={label}
        onScroll={syncActive}
        style={{ "--carousel-item-width": itemWidth } as React.CSSProperties}
      >
        {children}
      </div>

      {!hideDots && count > 1 && (
        <div className={style.dots}>
          {Array.from({ length: count }, (_, index) => (
            <button
              key={index}
              type="button"
              className={index === active ? `${style.dot} ${style.dotActive}` : style.dot}
              aria-label={`${index + 1}번째 카드 보기`}
              aria-current={index === active}
              onClick={() => goTo(index)}
            />
          ))}
        </div>
      )}
    </div>
  );
}
