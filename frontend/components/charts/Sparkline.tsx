import React from 'react';

const BAR = 5;
const GAP = 2;
const HEIGHT = 20;
/** A share under this never fills the height: one flag among ten looks small. */
const LEAST_FULL = 20;

export interface SparkBar {
  /** A share, 0 to 100; null for a day with nothing to share out. */
  share: number | null;
  /** What hovering the bar says: "14 Sep: 3 of 8 (38%)". */
  title: string;
  /** Too few submissions that day to read much into. */
  few?: boolean;
}

/**
 * A share per day as tiny bars, scaled to the row's highest day so its trend
 * shows. A day with too few submissions is a grey bar that never sets the scale,
 * a day with none flagged a grey stub, a day with no submissions a gap.
 */
const Sparkline: React.FC<{ bars: SparkBar[]; label: string }> = ({ bars, label }) => {
  const enough = bars.filter((b) => !b.few && b.share);
  // With only days of a few submissions, a full bar is a full 100%.
  const max = enough.length ? Math.max(LEAST_FULL, ...enough.map((b) => b.share ?? 0)) : 100;
  return (
    <svg
      width={bars.length * (BAR + GAP) - GAP}
      height={HEIGHT}
      role="img"
      aria-label={label}
      className="block overflow-visible"
    >
      {bars.map((bar, i) => {
        const height = bar.share === null ? 0 : bar.share ? Math.max(3, Math.min(1, bar.share / max) * HEIGHT) : 1;
        // The whole column answers a hover, not just the bar: a stub is 1px tall.
        return (
          <g key={i}>
            <title>{bar.title}</title>
            <rect x={i * (BAR + GAP)} y={0} width={BAR + GAP} height={HEIGHT} fill="transparent" />
            {bar.share !== null && (
              <rect
                x={i * (BAR + GAP)}
                y={HEIGHT - height}
                width={BAR}
                height={height}
                rx={1}
                className={
                  !bar.share
                    ? 'fill-gray-300 dark:fill-gray-700'
                    : bar.few
                      ? 'fill-gray-400 dark:fill-gray-500'
                      : 'fill-amber-600 dark:fill-amber-500'
                }
              />
            )}
          </g>
        );
      })}
    </svg>
  );
};

export default Sparkline;
