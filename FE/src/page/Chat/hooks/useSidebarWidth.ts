import { useCallback, useEffect, useState } from "react";

const MIN_WIDTH = 220;
const MAX_WIDTH = 420;
const DEFAULT_WIDTH = 280;
const STEP = 16;
const STORAGE_KEY = "chat-sidebar-width";

const clamp = (value: number) =>
  Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, Math.round(value)));

const readStoredWidth = () => {
  try {
    const saved = Number(localStorage.getItem(STORAGE_KEY));
    return Number.isFinite(saved) && saved > 0 ? clamp(saved) : DEFAULT_WIDTH;
  } catch {
    return DEFAULT_WIDTH;
  }
};

export const useSidebarWidth = () => {
  const [width, setWidth] = useState(readStoredWidth);
  const [isResizing, setIsResizing] = useState(false);

  const startResize = useCallback(() => setIsResizing(true), []);

  const nudge = useCallback((delta: number) => {
    setWidth((current) => clamp(current + delta));
  }, []);

  const handleKeyDown = useCallback(
    (event: React.KeyboardEvent) => {
      if (event.key === "ArrowLeft") {
        event.preventDefault();
        nudge(-STEP);
      }
      if (event.key === "ArrowRight") {
        event.preventDefault();
        nudge(STEP);
      }
    },
    [nudge],
  );

  useEffect(() => {
    if (!isResizing) return;

    const handleMove = (event: MouseEvent) => setWidth(clamp(event.clientX));
    const handleUp = () => setIsResizing(false);

    window.addEventListener("mousemove", handleMove);
    window.addEventListener("mouseup", handleUp);

    return () => {
      window.removeEventListener("mousemove", handleMove);
      window.removeEventListener("mouseup", handleUp);
    };
  }, [isResizing]);

  useEffect(() => {
    if (isResizing) return;

    try {
      localStorage.setItem(STORAGE_KEY, String(width));
    } catch {
      return;
    }
  }, [isResizing, width]);

  return { width, isResizing, startResize, handleKeyDown, MIN_WIDTH, MAX_WIDTH };
};
