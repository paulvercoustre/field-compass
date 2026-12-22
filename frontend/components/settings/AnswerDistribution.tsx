import React, { useState } from 'react';
import { AnswerChart, QuestionLimits } from '../../services/outlierLimitsApi';
import { plainNumber } from '../../utils/questions';
import { CHART_ACCENT } from '../charts/chartTheme';

// Amber, as flagged answers are in By question.
const FLAGGED = '#d97706';
const compact = new Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 1 });

const answers = (count: number) => `${plainNumber(count)} answer${count === 1 ? '' : 's'}`;
const share = (part: number) => `${part * 100}%`;

const barText = ({ from, to, count, flagged }: AnswerChart['bars'][number]): string =>
  `${from === to ? plainNumber(from) : `${plainNumber(from)} to ${plainNumber(to)}`}: ${answers(count)}${flagged ? `, ${plainNumber(flagged)} flagged` : ''}`;

/** "Not drawn: 2 answers further up, the largest 950,000." */
const apartText = ({ below, above }: AnswerChart): string | null => {
  const sides = [
    above && `${answers(above.count)} further up, the largest ${plainNumber(above.furthest)}`,
    below && `${answers(below.count)} further down, the smallest ${plainNumber(below.furthest)}`,
  ].filter(Boolean);
  return sides.length > 0 ? `Not drawn: ${sides.join('; ')}.` : null;
};

const Key: React.FC<{ children: React.ReactNode; swatch: React.ReactNode }> = ({ children, swatch }) => (
  <span className="flex items-center gap-1">
    {swatch}
    {children}
  </span>
);

/**
 * A question's answers with the outlier limits among them. It opens on the
 * scale the limits are drawn on; the other is a look, and changes no setting.
 * Hovering or tapping a bar says what it holds.
 */
const AnswerDistribution: React.FC<{ label: string; limits: QuestionLimits }> = ({ label, limits }) => {
  const [picked, setPicked] = useState<boolean | null>(null);
  const [active, setActive] = useState<number | null>(null);
  const log = picked ?? limits.log_scale;
  const chart = log ? limits.log_chart : limits.chart;
  if (!chart) return null;

  const { bars, lower, upper, ticks } = chart;
  const max = Math.max(1, ...bars.map((b) => b.count));
  // One answer among hundreds still shows.
  const height = (count: number) => (count ? `max(3px, ${share(count / max)})` : 0);
  const apart = apartText(chart);
  const shown = active === null ? undefined : bars[active];

  return (
    <div className="mb-3 ml-7 mr-1 text-[11px] text-gray-500 dark:text-gray-400">
      <div className="flex min-h-5 items-center justify-between gap-3">
        {shown ? (
          <span className="tabular text-gray-700 dark:text-gray-200">{barText(shown)}</span>
        ) : (
          <span className="flex flex-wrap items-center gap-x-3">
            <Key swatch={<span className="h-2 w-2 rounded-sm" style={{ background: CHART_ACCENT }} />}>Answers</Key>
            {bars.some((b) => b.flagged > 0) && (
              <Key swatch={<span className="h-2 w-2 rounded-sm" style={{ background: FLAGGED }} />}>Flagged</Key>
            )}
            {(lower !== null || upper !== null) && (
              <Key swatch={<span className="h-3 border-l border-dashed border-gray-500 dark:border-gray-300" />}>
                Limit
              </Key>
            )}
          </span>
        )}
        <span role="group" aria-label={`Scale of the chart for ${label}`} className="flex flex-shrink-0 gap-2">
          View:
          {[false, true].map((isLog) => (
            <button
              key={String(isLog)}
              type="button"
              aria-pressed={log === isLog}
              onClick={() => {
                setPicked(isLog);
                setActive(null);
              }}
              className={
                log === isLog
                  ? 'font-semibold text-gray-900 dark:text-white'
                  : 'text-indigo-700 hover:underline dark:text-indigo-300'
              }
            >
              {isLog ? 'Log' : 'Normal'}
            </button>
          ))}
        </span>
      </div>
      <div
        role="img"
        aria-label={`Answers to ${label}, on a ${log ? 'log' : 'normal'} scale`}
        className="relative mt-1 flex h-16 border-b border-gray-300 dark:border-gray-600"
        onMouseLeave={() => setActive(null)}
      >
        {/* Outside the limits. */}
        {lower !== null && (
          <span className="absolute inset-y-0 left-0 bg-amber-500/10" style={{ width: share(lower) }} />
        )}
        {upper !== null && (
          <span className="absolute inset-y-0 right-0 bg-amber-500/10" style={{ width: share(1 - upper) }} />
        )}
        {bars.map((bar, i) => (
          // The whole column answers, not just its bar.
          <span
            key={i}
            data-testid={`bar-${i}`}
            className={`relative flex h-full flex-1 flex-col justify-end px-px ${active === i ? 'bg-gray-500/10' : ''}`}
            onMouseEnter={() => setActive(i)}
            onClick={() => setActive(i)}
          >
            <span className="flex flex-col overflow-hidden rounded-t-sm" style={{ height: height(bar.count) }}>
              {bar.flagged > 0 && (
                <span style={{ background: FLAGGED, height: share(bar.flagged / bar.count), minHeight: 3 }} />
              )}
              <span className="min-h-0 flex-1" style={{ background: CHART_ACCENT }} />
            </span>
          </span>
        ))}
        {[lower, upper].map(
          (at, i) =>
            at !== null && (
              <span
                key={i}
                className="pointer-events-none absolute inset-y-0 border-l border-dashed border-gray-500 dark:border-gray-300"
                style={{ left: share(at) }}
              />
            )
        )}
      </div>
      <div className="tabular relative h-4" aria-hidden="true">
        {ticks.map(({ at, value }) => (
          <span
            key={value}
            className={`absolute top-0.5 ${at < 0.03 ? '' : at > 0.97 ? '-translate-x-full' : '-translate-x-1/2'}`}
            style={{ left: share(at) }}
          >
            {compact.format(value)}
          </span>
        ))}
      </div>
      {apart && <p>{apart}</p>}
    </div>
  );
};

export default AnswerDistribution;
