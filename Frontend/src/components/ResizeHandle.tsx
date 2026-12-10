/** A draggable edge for a panel: the left edge of a right-hand panel, or the right edge of a left-hand one. Drag it, use the arrow keys when focused, or double-click to reset.
 *  The width is remembered in localStorage (wrapped: private windows can refuse it). */
import { useCallback, useEffect, useRef, useState } from "react";

const STEP = 24;

function readWidth(key: string, fallback: number): number {
  try {
    const n = Number(localStorage.getItem(key));
    return Number.isFinite(n) && n > 0 ? n : fallback;
  } catch { return fallback; }
}

/** Width state for a resizable panel, clamped to [min, maxFraction of the window]. */
export function usePanelWidth(key: string, initial: number, min: number, maxFraction = 0.7) {
  const clamp = useCallback(
    (w: number) => Math.round(Math.max(min, Math.min(w, window.innerWidth * maxFraction))),
    [min, maxFraction],
  );
  const [width, setRaw] = useState(() => clamp(readWidth(key, initial)));
  const setWidth = useCallback((w: number) => setRaw(clamp(w)), [clamp]);
  const reset = useCallback(() => setRaw(clamp(initial)), [clamp, initial]);

  useEffect(() => { try { localStorage.setItem(key, String(width)); } catch { /* not remembered */ } }, [key, width]);
  useEffect(() => {
    const onResize = () => setRaw((w) => clamp(w));
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [clamp]);

  return { width, setWidth, reset, min };
}

/** Place inside a `relative` panel; it sits on the panel's left border (default) or right border. */
export function ResizeHandle({ width, setWidth, reset, min, label, edge = "left" }: {
  width: number; setWidth: (w: number) => void; reset: () => void; min: number; label: string; edge?: "left" | "right";
}) {
  // Moving the pointer away from the panel widens it: leftwards for a left edge, rightwards for a right edge.
  const dir = edge === "left" ? -1 : 1;
  // Pointer capture sends every move to the handle, even over the PDF iframe.
  const drag = useRef<{ x: number; w: number } | null>(null);
  const [dragging, setDragging] = useState(false);
  const end = () => { drag.current = null; setDragging(false); };

  return (
    <>
      <div role="separator" aria-orientation="vertical" aria-label={label} aria-valuenow={width} aria-valuemin={min}
        tabIndex={0} title="Drag to resize · double-click to reset"
        onPointerDown={(e) => {
          if (e.button !== 0) return;
          e.preventDefault();
          e.currentTarget.setPointerCapture(e.pointerId);
          drag.current = { x: e.clientX, w: width };
        }}
        onPointerMove={(e) => {
          const d = drag.current;
          if (!d || Math.abs(e.clientX - d.x) < 2) return;
          setDragging(true);
          setWidth(d.w + dir * (e.clientX - d.x));
        }}
        onPointerUp={end} onPointerCancel={end} onLostPointerCapture={end}
        onDoubleClick={reset}
        onKeyDown={(e) => {
          if (e.key === "ArrowLeft") { e.preventDefault(); setWidth(width - dir * STEP); }
          else if (e.key === "ArrowRight") { e.preventDefault(); setWidth(width + dir * STEP); }
          else if (e.key === "Home") { e.preventDefault(); reset(); }
        }}
        className={`group absolute inset-y-0 ${edge === "left" ? "-left-1.5" : "-right-1.5"} z-10 w-3 cursor-col-resize touch-none focus:outline-none`}>
        <span aria-hidden className={`absolute inset-y-0 left-1/2 w-0.5 -translate-x-1/2 transition-colors ${dragging
          ? "bg-copper" : "bg-transparent group-hover:bg-copper/60 group-focus-visible:bg-copper"}`} />
      </div>
      {/* Keeps the resize cursor and stops text selection while dragging; shown only after the pointer moves, so a
          double-click still reaches the handle. */}
      {dragging && <div className="fixed inset-0 z-50 cursor-col-resize select-none" aria-hidden />}
    </>
  );
}
