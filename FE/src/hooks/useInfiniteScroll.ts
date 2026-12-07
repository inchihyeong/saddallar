import { useEffect, useRef, type RefObject } from "react";

interface UseInfiniteScrollOptions {
  hasNext: boolean;
  isLoading: boolean;
  disabled?: boolean;
  rootRef: RefObject<HTMLElement | null>;
  onLoadMore: () => void;
  rootMargin?: string;
}

export const useInfiniteScroll = ({
  hasNext,
  isLoading,
  disabled = false,
  rootRef,
  onLoadMore,
  rootMargin = "120px",
}: UseInfiniteScrollOptions) => {
  const sentinelRef = useRef<HTMLDivElement>(null);
  const onLoadMoreRef = useRef(onLoadMore);

  useEffect(() => {
    onLoadMoreRef.current = onLoadMore;
  }, [onLoadMore]);

  useEffect(() => {
    const sentinel = sentinelRef.current;

    if (!sentinel || !hasNext || disabled || isLoading) {
      return;
    }

    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) {
          onLoadMoreRef.current();
        }
      },
      { root: rootRef.current, rootMargin, threshold: 0 },
    );

    observer.observe(sentinel);

    return () => observer.disconnect();
  }, [hasNext, disabled, isLoading, rootRef, rootMargin]);

  return sentinelRef;
};
