import { cleanup, fireEvent, render } from '@testing-library/react';
import React, { useRef } from 'react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { clampColumn, COLUMN_MIN, columnMax, columnWidthClass, useColumnWidth } from '../../hooks/useColumnWidth';
import ColumnResizer from './ColumnResizer';

const Harness: React.FC = () => {
  const ref = useRef<HTMLElement>(null);
  const column = useColumnWidth();
  return (
    <div>
      <section ref={ref} data-testid="column" data-width={column.width ?? 'default'} />
      <ColumnResizer
        label="Resize the queue"
        columnRef={ref}
        width={column.width}
        onResize={column.setWidth}
        onSave={column.save}
        onReset={column.reset}
      />
    </div>
  );
};

beforeEach(() => {
  window.localStorage.clear();
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1440 });
});
afterEach(cleanup);

describe('the list column width', () => {
  it('stays within its limits, and leaves room beside it on a narrow window', () => {
    expect(clampColumn(100)).toBe(COLUMN_MIN);
    expect(clampColumn(5000)).toBe(columnMax());
    expect(columnMax(800)).toBe(440);
    expect(columnMax(500)).toBe(COLUMN_MIN);
  });

  it('keeps its default classes until someone changes it', () => {
    expect(columnWidthClass(null)).toBe('md:w-[22rem] lg:w-[24rem]');
    expect(columnWidthClass(400)).toContain('var(--list-width)');
  });
});

describe('ColumnResizer', () => {
  it('changes the width with the keyboard and remembers it', () => {
    const view = render(<Harness />);
    const handle = view.getByRole('separator', { name: 'Resize the queue' });
    expect(handle.getAttribute('aria-orientation')).toBe('vertical');

    fireEvent.keyDown(handle, { key: 'Home' });
    expect(view.getByTestId('column').dataset.width).toBe(String(COLUMN_MIN));
    fireEvent.keyDown(handle, { key: 'ArrowRight' });
    expect(view.getByTestId('column').dataset.width).toBe(String(COLUMN_MIN + 16));
    fireEvent.keyDown(handle, { key: 'ArrowRight', shiftKey: true });
    expect(view.getByTestId('column').dataset.width).toBe(String(COLUMN_MIN + 80));
    expect(handle.getAttribute('aria-valuenow')).toBe(String(COLUMN_MIN + 80));
    expect(window.localStorage.getItem('fc.listColumnWidth')).toBe(String(COLUMN_MIN + 80));

    // A new page reads it back.
    cleanup();
    const again = render(<Harness />);
    expect(again.getByTestId('column').dataset.width).toBe(String(COLUMN_MIN + 80));
  });

  it('goes back to the default on double-click', () => {
    window.localStorage.setItem('fc.listColumnWidth', '500');
    const view = render(<Harness />);
    expect(view.getByTestId('column').dataset.width).toBe('500');
    fireEvent.doubleClick(view.getByRole('separator'));
    expect(view.getByTestId('column').dataset.width).toBe('default');
    expect(window.localStorage.getItem('fc.listColumnWidth')).toBeNull();
  });

  it('ignores a stored width it would not offer', () => {
    window.localStorage.setItem('fc.listColumnWidth', 'wide');
    expect(render(<Harness />).getByTestId('column').dataset.width).toBe('default');
  });
});
