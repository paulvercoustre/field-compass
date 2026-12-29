import React from 'react';
import { PeopleReport, PretestCheck, PretestCheckStatus, PretestReport } from '../../services/pretestApi';
import { issueName } from '../../utils/issueNames';
import Banner from '../ui/Banner';

type Tone = 'red' | 'amber' | 'green' | 'gray';

const TONES: Record<Tone, string> = {
  red: 'bg-red-50 text-red-700 ring-red-600/15 dark:bg-red-500/10 dark:text-red-300 dark:ring-red-400/20',
  amber: 'bg-amber-50 text-amber-800 ring-amber-600/20 dark:bg-amber-500/10 dark:text-amber-200 dark:ring-amber-400/20',
  green:
    'bg-emerald-50 text-emerald-800 ring-emerald-600/15 dark:bg-emerald-500/10 dark:text-emerald-200 dark:ring-emerald-400/20',
  gray: 'bg-gray-100 text-gray-600 ring-gray-500/15 dark:bg-gray-800 dark:text-gray-300 dark:ring-gray-600/30',
};

export const Tag: React.FC<{ tone: Tone; children: React.ReactNode }> = ({ tone, children }) => (
  <span
    className={`shrink-0 whitespace-nowrap rounded px-1.5 py-px text-xs font-medium ring-1 ring-inset ${TONES[tone]}`}
  >
    {children}
  </span>
);

/** What needs a look first. */
const CHECK_STATUS: Record<PretestCheckStatus, { label: string; tone: Tone; order: number }> = {
  broken: { label: 'Can’t run', tone: 'red', order: 0 },
  always: { label: 'Always flags', tone: 'red', order: 1 },
  never: { label: 'Never flags', tone: 'amber', order: 2 },
  not_tested: { label: 'Not tested', tone: 'gray', order: 3 },
  prevented: { label: 'Prevented by the form', tone: 'gray', order: 4 },
  fires: { label: 'Works', tone: 'green', order: 5 },
};

const LIST = 'divide-y divide-gray-100 dark:divide-gray-800';
const ROW = 'flex items-start gap-3 px-5 py-3';
const NAME = 'text-sm font-medium text-gray-900 dark:text-white';
const MORE = 'border-t border-gray-100 px-5 py-3 text-sm text-gray-600 dark:border-gray-800 dark:text-gray-400';
const DETAIL = 'mt-0.5 break-words text-sm text-gray-600 dark:text-gray-400';

/** The server's sentences, with the form's own logic between backticks set as code. */
export const Sentence: React.FC<{ text: string }> = ({ text }) => (
  <>
    {text.split('`').map((part, index) =>
      index % 2 ? (
        <code key={index} className="font-mono text-xs">
          {part}
        </code>
      ) : (
        part
      )
    )}
  </>
);

export const count = (n: number, noun: string, plural = `${noun}s`) => `${n} ${n === 1 ? noun : plural}`;

const CheckRow: React.FC<{ check: PretestCheck }> = ({ check }) => {
  const status = CHECK_STATUS[check.status];
  const example = Object.entries(check.example ?? {}).map(([name, value]) => `${name} = ${String(value ?? 'blank')}`);
  return (
    <li className={ROW}>
      <div className="min-w-0 flex-1">
        <p className={NAME}>{check.built_in ? issueName(check.name) : check.name}</p>
        <p className={DETAIL}>
          <Sentence text={check.details} />
          {example.length > 0 && ` For example: ${example.join(', ')}.`}
        </p>
      </div>
      <Tag tone={status.tone}>{status.label}</Tag>
    </li>
  );
};

/** Every quality check that is on, tried on an interview with the problem it looks for. */
export const CheckResults: React.FC<{ checks: PretestCheck[] }> = ({ checks }) => {
  if (checks.length === 0) {
    return (
      <p className={MORE}>No quality checks are on yet. Turn some on in Settings, and the form check will test them.</p>
    );
  }
  const ordered = [...checks].sort((a, b) => CHECK_STATUS[a.status].order - CHECK_STATUS[b.status].order);
  return (
    <details className={MORE}>
      <summary className="cursor-pointer">How your {count(checks.length, 'quality check')} did</summary>
      <ul className={`-mx-5 mt-2 ${LIST}`}>
        {ordered.map((check) => (
          <CheckRow key={`${check.built_in}-${check.name}`} check={check} />
        ))}
      </ul>
    </details>
  );
};

export const NotTested: React.FC<{ rows: PretestReport['not_tested'] }> = ({ rows }) =>
  rows.length === 0 ? null : (
    <details className={MORE}>
      <summary className="cursor-pointer">{count(rows.length, 'thing')} that couldn’t be tested</summary>
      <ul className="mt-2 space-y-1">
        {rows.map((row) => (
          <li key={`${row.question}-${row.what}`} className="break-words">
            <span className="font-mono text-xs">{row.question}</span>, {row.what}: <Sentence text={row.why} />
          </li>
        ))}
      </ul>
    </details>
  );

/** What stopped a form from being checked in full. */
export const Limits: React.FC<{ logicMissing: boolean; complete: boolean }> = ({ logicMissing, complete }) => (
  <>
    {logicMissing && (
      <Banner tone="warning">
        The saved copy of this form has no skip logic or constraints, and it could not be read again from Kobo. Refresh
        the form, then check it again.
      </Banner>
    )}
    {!complete && (
      <Banner tone="warning">
        Time ran out before every question was tried. What is listed was found; there may be more.
      </Banner>
    )}
  </>
);

/** Each person's answers, folded away under who they are. */
export const Interviews: React.FC<{ interviews: PeopleReport['interviews'] }> = ({ interviews }) => (
  <div className="space-y-2">
    {interviews.map((interview) => (
      <details key={interview.who} className="text-sm text-gray-700 dark:text-gray-300">
        <summary className="cursor-pointer">
          {interview.who}{' '}
          <span className="text-gray-500 dark:text-gray-400">({count(interview.questions_asked, 'question')})</span>
        </summary>
        <dl className="mb-3 mt-2 space-y-1.5 border-l border-gray-200 pl-4 dark:border-gray-700">
          {interview.answers.map((row, index) => (
            <div key={index}>
              <dt className="text-xs text-gray-500 dark:text-gray-400">{row.question}</dt>
              <dd className="break-words">{row.answer}</dd>
            </div>
          ))}
        </dl>
      </details>
    ))}
  </div>
);
