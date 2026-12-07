import { useEffect, useRef } from "react";
import style from "./CursorBinaryBackground.module.css";

type TrailPoint = {
  x: number;
  y: number;
  createdAt: number;
};

type Ripple = TrailPoint;

const GRID_SIZE = 12;
const EFFECT_RADIUS = 125;
const TRAIL_DURATION = 720;
const MAX_TRAIL_POINTS = 18;
const STOP_DELAY = 150;
const RIPPLE_DURATION = 760;
const RIPPLE_RADIUS = 105;

const binaryAt = (column: number, row: number) =>
  Math.abs(column * 31 + row * 17) % 2 === 0 ? "0" : "1";

export default function CursorBinaryBackground() {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    const context = canvas?.getContext("2d");
    const precisePointer = window.matchMedia("(hover: hover) and (pointer: fine)");
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    if (!canvas || !context || !precisePointer.matches || reducedMotion.matches) return;

    const trail: TrailPoint[] = [];
    let ripple: Ripple | null = null;
    let stopTimer: number | null = null;
    let animationFrame: number | null = null;

    const resize = () => {
      const bounds = canvas.getBoundingClientRect();
      const pixelRatio = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.max(1, Math.floor(bounds.width * pixelRatio));
      canvas.height = Math.max(1, Math.floor(bounds.height * pixelRatio));
      context.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);
    };

    const render = (now: number) => {
      const bounds = canvas.getBoundingClientRect();
      context.clearRect(0, 0, bounds.width, bounds.height);

      while (trail.length > 0 && now - trail[0].createdAt > TRAIL_DURATION) {
        trail.shift();
      }

      const cells = new Map<string, { column: number; row: number; alpha: number }>();
      for (const point of trail) {
        const age = (now - point.createdAt) / TRAIL_DURATION;
        const minColumn = Math.floor((point.x - EFFECT_RADIUS) / GRID_SIZE);
        const maxColumn = Math.ceil((point.x + EFFECT_RADIUS) / GRID_SIZE);
        const minRow = Math.floor((point.y - EFFECT_RADIUS) / GRID_SIZE);
        const maxRow = Math.ceil((point.y + EFFECT_RADIUS) / GRID_SIZE);

        for (let row = minRow; row <= maxRow; row += 1) {
          for (let column = minColumn; column <= maxColumn; column += 1) {
            const x = column * GRID_SIZE + GRID_SIZE / 2;
            const y = row * GRID_SIZE + GRID_SIZE / 2;
            const distance = Math.hypot(x - point.x, y - point.y);
            if (distance > EFFECT_RADIUS) continue;

            const radialFade = 1 - distance / EFFECT_RADIUS;
            const alpha = radialFade * radialFade * (1 - age) * 0.78;
            const key = `${column}:${row}`;
            const existing = cells.get(key);
            if (!existing || existing.alpha < alpha) {
              cells.set(key, { column, row, alpha });
            }
          }
        }
      }

      if (ripple) {
        const progress = (now - ripple.createdAt) / RIPPLE_DURATION;
        if (progress >= 1) {
          ripple = null;
        } else {
          const radius = RIPPLE_RADIUS * progress;
          const band = 22;
          const strength = Math.sin(Math.PI * progress) * 0.34;

          // Brighten only the existing binary field so the wave feels embedded
          // in the background instead of drawing a separate artificial ring.
          for (const cell of cells.values()) {
            const x = cell.column * GRID_SIZE + GRID_SIZE / 2;
            const y = cell.row * GRID_SIZE + GRID_SIZE / 2;
            const ringDistance = Math.abs(
              Math.hypot(x - ripple.x, y - ripple.y) - radius,
            );
            const wave = Math.exp(-(ringDistance ** 2) / (2 * band ** 2));
            cell.alpha = Math.min(
              0.9,
              cell.alpha + wave * strength * (0.45 + cell.alpha),
            );
          }
        }
      }

      context.font = '9px "SFMono-Regular", Consolas, monospace';
      context.textAlign = "center";
      context.textBaseline = "middle";
      for (const { column, row, alpha } of cells.values()) {
        const brightness = Math.min(1, alpha / 0.78);
        const red = Math.round(148 + 67 * brightness);
        const green = Math.round(136 + 73 * brightness);
        context.fillStyle = `rgba(${red}, ${green}, 255, ${Math.min(alpha, 0.92).toFixed(3)})`;
        context.fillText(
          binaryAt(column, row),
          column * GRID_SIZE + GRID_SIZE / 2,
          row * GRID_SIZE + GRID_SIZE / 2,
        );
      }

      if (trail.length > 0 || ripple) {
        animationFrame = window.requestAnimationFrame(render);
      } else {
        animationFrame = null;
      }
    };

    const startRendering = () => {
      if (animationFrame === null) {
        animationFrame = window.requestAnimationFrame(render);
      }
    };

    const handlePointerMove = (event: PointerEvent) => {
      if (event.pointerType !== "mouse") return;
      const bounds = canvas.getBoundingClientRect();
      const x = event.clientX - bounds.left;
      const y = event.clientY - bounds.top;
      if (x < 0 || y < 0 || x > bounds.width || y > bounds.height) {
        if (stopTimer !== null) window.clearTimeout(stopTimer);
        return;
      }

      const now = performance.now();
      ripple = null;
      if (stopTimer !== null) window.clearTimeout(stopTimer);
      stopTimer = window.setTimeout(() => {
        ripple = { x, y, createdAt: performance.now() };
        startRendering();
      }, STOP_DELAY);

      const previous = trail.at(-1);
      if (previous && Math.hypot(x - previous.x, y - previous.y) < 7) {
        startRendering();
        return;
      }
      trail.push({ x, y, createdAt: now });
      if (trail.length > MAX_TRAIL_POINTS) trail.shift();
      startRendering();
    };

    const handlePointerLeave = (event: PointerEvent) => {
      if (event.relatedTarget !== null) return;
      if (stopTimer !== null) window.clearTimeout(stopTimer);
      stopTimer = null;
      startRendering();
    };

    const resizeObserver = new ResizeObserver(resize);
    resizeObserver.observe(canvas);
    resize();
    window.addEventListener("pointermove", handlePointerMove, { passive: true });
    window.addEventListener("pointerout", handlePointerLeave, { passive: true });

    return () => {
      window.removeEventListener("pointermove", handlePointerMove);
      window.removeEventListener("pointerout", handlePointerLeave);
      resizeObserver.disconnect();
      if (stopTimer !== null) window.clearTimeout(stopTimer);
      if (animationFrame !== null) window.cancelAnimationFrame(animationFrame);
      context.clearRect(0, 0, canvas.width, canvas.height);
    };
  }, []);

  return <canvas ref={canvasRef} className={style.canvas} aria-hidden="true" />;
}
