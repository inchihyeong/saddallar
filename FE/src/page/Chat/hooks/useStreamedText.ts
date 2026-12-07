import { useEffect, useRef, useState } from "react";

/** 글자 하나를 드러내는 데 쓰는 시간. 전체 길이에 곱해 총 재생 시간을 정한다. */
const MS_PER_CHAR = 14;
const MIN_DURATION_MS = 400;
const MAX_DURATION_MS = 4000;

const durationFor = (length: number) =>
  Math.min(MAX_DURATION_MS, Math.max(MIN_DURATION_MS, length * MS_PER_CHAR));

interface RevealProgress {
  text: string;
  revealed: number;
}

/**
 * 서버가 한 번에 준 답변을 스트리밍처럼 조금씩 드러낸다.
 *
 * <p>enabled 가 false 면 전체 텍스트를 바로 돌려준다. 드러내기가 끝나면
 * onDone 을 한 번 부른다. 텍스트가 바뀌면 처음부터 다시 드러낸다.</p>
 */
export const useStreamedText = (
  text: string,
  enabled: boolean,
  onDone?: () => void,
) => {
  const [progress, setProgress] = useState<RevealProgress>({
    text,
    revealed: 0,
  });
  const onDoneRef = useRef(onDone);

  // 텍스트가 바뀌면 렌더 중에 되감는다. 효과 안에서 동기적으로 setState 하지 않기 위해서다.
  if (progress.text !== text) {
    setProgress({ text, revealed: 0 });
  }

  const revealed = progress.text === text ? progress.revealed : 0;

  useEffect(() => {
    onDoneRef.current = onDone;
  }, [onDone]);

  useEffect(() => {
    if (!enabled) {
      return;
    }

    const length = text.length;
    const duration = durationFor(length);
    const startedAt = performance.now();
    let frame = 0;
    let lastCount = -1;

    const tick = (now: number) => {
      const elapsed = now - startedAt;
      const count = Math.min(length, Math.ceil((length * elapsed) / duration));

      if (count !== lastCount) {
        lastCount = count;
        setProgress({ text, revealed: count });
      }

      if (count >= length) {
        onDoneRef.current?.();
        return;
      }

      frame = requestAnimationFrame(tick);
    };

    frame = requestAnimationFrame(tick);

    return () => cancelAnimationFrame(frame);
  }, [enabled, text]);

  const isStreaming = enabled && revealed < text.length;

  return {
    visibleText: isStreaming ? text.slice(0, revealed) : text,
    isStreaming,
  };
};
