import type React from 'react';
import { useCallback, useState } from 'react';

/** The list column's width limits, in pixels. */
export const COLUMN_MIN = 280;
export const COLUMN_MAX = 720;
/** Room always left for what is beside the column. */
const ROOM_BESIDE = 360;

const STORAGE_KEY = 'fc.listColumnWidth';

/**
 * The column's width classes from `md` up (full width below): its default,
 * or the width chosen, never leaving less than 22rem beside it.
 */
export const columnWidthClass = (width: number | null): string =>
  width == null ? 'md:w-[22rem] lg:w-[24rem]' : 'md:w-[min(var(--list-width),calc(100%_-_22rem))]';

export const columnStyle = (width: number | null): React.CSSProperties | undefined =>
  width == null ? undefined : ({ '--list-width': `${width}px` } as React.CSSProperties);

/** The widest the column may be now: its limit, or less on a narrow window. */
export const columnMax = (viewport: number = typeof window === 'undefined' ? 1440 : window.innerWidth): number =>
  Math.max(COLUMN_MIN, Math.min(COLUMN_MAX, viewport - ROOM_BESIDE));

export const clampColumn = (width: number, viewport?: number): number =>
  Math.round(Math.min(columnMax(viewport), Math.max(COLUMN_MIN, width)));

const stored = (): number | null => {
  try {
    const value = Number(window.localStorage.getItem(STORAGE_KEY));
    return Number.isFinite(value) && value >= COLUMN_MIN && value <= COLUMN_MAX ? value : null;
  } catch {
    return null;
  }
};

const store = (width: number | null) => {
  try {
    if (width == null) window.localStorage.removeItem(STORAGE_KEY);
    else window.localStorage.setItem(STORAGE_KEY, String(width));
  } catch {
    // A private window or blocked storage: the width lasts for this visit.
  }
};

/**
 * The width someone gave the list column beside a detail pane (the
 * submissions queue, the field team list), remembered in this browser. Null
 * until they change it: the column keeps its default width.
 */
export const useColumnWidth = () => {
  const [width, setWidthState] = useState<number | null>(stored);

  const setWidth = useCallback((next: number, persist = true) => {
    const clamped = clampColumn(next);
    setWidthState(clamped);
    if (persist) store(clamped);
  }, []);

  const save = useCallback((value: number) => store(clampColumn(value)), []);

  const reset = useCallback(() => {
    setWidthState(null);
    store(null);
  }, []);

  return { width, setWidth, save, reset };
};
