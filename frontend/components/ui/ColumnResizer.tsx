import React, { useLayoutEffect, useState } from 'react';
import { clampColumn, COLUMN_MIN, columnMax } from '../../hooks/useColumnWidth';

const STEP = 16;
const BIG_STEP = 64;

interface ColumnResizerProps {
  /** The column being resized: its width is read when none was set yet. */
  columnRef: React.RefObject<HTMLElement | null>;
  width: number | null;
  /** While dragging (`persist` false), then once more when it ends. */
  onResize: (width: number, persist?: boolean) => void;
  onSave: (width: number) => void;
  onReset: () => void;
  label: string;
  className?: string;
}

/**
 * The edge between a list column and what is beside it: drag it, or focus it
 * and use the arrow keys (Shift for bigger steps, Home and End for the
 * limits), to change the column's width. Double-click puts it back.
 */
const ColumnResizer: React.FC<ColumnResizerProps> = ({
  columnRef,
  width,
  onResize,
  onSave,
  onReset,
  label,
  className = '',
}) => {
  // The column's default width, measured once it is on the page.
  const [measured, setMeasured] = useState<number | null>(null);
  useLayoutEffect(() => {
    if (width == null && columnRef.current) setMeasured(columnRef.current.getBoundingClientRect().width || null);
  }, [width, columnRef]);
  const current = () => width ?? columnRef.current?.getBoundingClientRect().width ?? measured ?? COLUMN_MIN;

  const onPointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    const handle = event.currentTarget;
    const startX = event.clientX;
    const startWidth = current();
    let last = startWidth;
    handle.setPointerCapture?.(event.pointerId);
    const { cursor, userSelect } = document.body.style;
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';

    const move = (moved: PointerEvent) => {
      last = startWidth + moved.clientX - startX;
      onResize(last, false);
    };
    const end = () => {
      handle.removeEventListener('pointermove', move);
      handle.removeEventListener('pointerup', end);
      handle.removeEventListener('pointercancel', end);
      document.body.style.cursor = cursor;
      document.body.style.userSelect = userSelect;
      if (last !== startWidth) onSave(last);
    };
    handle.addEventListener('pointermove', move);
    handle.addEventListener('pointerup', end);
    handle.addEventListener('pointercancel', end);
  };

  const onKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const step = event.shiftKey ? BIG_STEP : STEP;
    const next = {
      ArrowLeft: current() - step,
      ArrowRight: current() + step,
      Home: COLUMN_MIN,
      End: columnMax(),
    }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    onResize(next, true);
  };

  const shown = Math.round(width ?? clampColumn(measured ?? COLUMN_MIN));
  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      aria-valuenow={shown}
      aria-valuemin={COLUMN_MIN}
      aria-valuemax={columnMax()}
      tabIndex={0}
      title="Drag to resize · double-click to reset"
      onPointerDown={onPointerDown}
      onKeyDown={onKeyDown}
      onDoubleClick={onReset}
      className={`group relative z-10 -mx-1 w-2 flex-shrink-0 cursor-col-resize touch-none focus:outline-none ${className}`}
    >
      <span
        aria-hidden="true"
        className="absolute inset-y-0 left-1/2 w-0.5 -translate-x-1/2 transition-colors group-hover:bg-indigo-400 group-focus-visible:bg-indigo-500 dark:group-hover:bg-indigo-500"
      />
    </div>
  );
};

export default ColumnResizer;
