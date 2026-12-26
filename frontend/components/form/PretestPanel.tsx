import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  fetchPretestRun,
  fetchPretestRuns,
  PeopleProblem,
  PeopleProblemKind,
  PeopleReport,
  PretestCheck,
  PretestCheckStatus,
  pretestForm,
  PretestReport,
  PretestRun,
  PretestRunSummary,
  pretestWithPeople,
} from '../../services/pretestApi';
import { issueName } from '../../utils/issueNames';
import Banner from '../ui/Banner';
import Button from '../ui/Button';
import { Card, CardHeader } from '../ui/Card';

interface PretestPanelProps {
  surveyId: string;
  /** AI respondents use an AI request, so they need editor access. */
  canUseAi: boolean;
  labelColumn?: string | null;
}

type Tone = 'red' | 'amber' | 'green' | 'gray';

const TONES: Record<Tone, string> = {
  red: 'bg-red-50 text-red-700 ring-red-600/15 dark:bg-red-500/10 dark:text-red-300 dark:ring-red-400/20',
  amber: 'bg-amber-50 text-amber-800 ring-amber-600/20 dark:bg-amber-500/10 dark:text-amber-200 dark:ring-amber-400/20',
  green:
    'bg-emerald-50 text-emerald-800 ring-emerald-600/15 dark:bg-emerald-500/10 dark:text-emerald-200 dark:ring-emerald-400/20',
  gray: 'bg-gray-100 text-gray-600 ring-gray-500/15 dark:bg-gray-800 dark:text-gray-300 dark:ring-gray-600/30',
};

const Tag: React.FC<{ tone: Tone; children: React.ReactNode }> = ({ tone, children }) => (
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
  prevented: { label: 'Form prevents it', tone: 'gray', order: 4 },
  fires: { label: 'Works', tone: 'green', order: 5 },
};

const PROBLEMS: Record<PeopleProblemKind, { label: string; tone: Tone }> = {
  answer_refused: { label: 'Answer refused', tone: 'red' },
  no_options: { label: 'No options', tone: 'red' },
  flagged_by_check: { label: 'Flagged by a check', tone: 'amber' },
  never_asked: { label: 'Never asked', tone: 'amber' },
  required_not_answered: { label: 'Required, no answer', tone: 'amber' },
  not_an_option: { label: 'Not an option', tone: 'gray' },
  no_such_question: { label: 'Not in the form', tone: 'gray' },
};

const LIST = 'divide-y divide-gray-100 dark:divide-gray-800';
const ROW = 'flex items-start gap-3 px-5 py-3';
const NAME = 'text-sm font-medium text-gray-900 dark:text-white';
const DETAIL = 'mt-0.5 break-words text-sm text-gray-600 dark:text-gray-400';

/** The server's sentences, with the form's own logic between backticks set as code. */
const Sentence: React.FC<{ text: string }> = ({ text }) => (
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

const count = (n: number, noun: string) => `${n} ${noun}${n === 1 ? '' : 's'}`;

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

const ProblemRow: React.FC<{ problem: PeopleProblem; people: number }> = ({ problem, people }) => {
  const kind = PROBLEMS[problem.kind];
  const name = problem.kind === 'flagged_by_check' ? issueName(problem.subject) : (problem.label ?? problem.subject);
  return (
    <li className={ROW}>
      <div className="min-w-0 flex-1">
        <p className={NAME}>{name}</p>
        <p className={DETAIL}>
          <Sentence text={problem.details} />
          {problem.examples.length > 0 && ` Answers: ${problem.examples.join(' · ')}.`}
        </p>
        <p className="mt-0.5 text-xs text-gray-500 dark:text-gray-400">
          {problem.count} of {count(people, 'respondent')}
        </p>
      </div>
      <Tag tone={kind.tone}>{kind.label}</Tag>
    </li>
  );
};

const CheckResults: React.FC<{ checks: PretestCheck[] }> = ({ checks }) => (
  <Card flush>
    <CardHeader
      className="px-5 py-4"
      title="The quality checks"
      description="Each check that is on, tried on an interview with the problem it looks for."
    />
    <ul className={`border-t border-gray-100 dark:border-gray-800 ${LIST}`}>
      {checks.length === 0 && (
        <li className={`${ROW} text-sm text-gray-600 dark:text-gray-400`}>
          No checks are on yet. Turn some on in Settings, then pre-test again.
        </li>
      )}
      {checks.map((check) => (
        <CheckRow key={`${check.built_in}-${check.name}`} check={check} />
      ))}
    </ul>
  </Card>
);

/** `ofSurvey`: false for a form tested before it is a survey, which has no checks to report on. */
export const FormResults: React.FC<{ report: PretestReport; ofSurvey?: boolean }> = ({ report, ofSurvey = true }) => {
  const checks = [...report.checks].sort((a, b) => CHECK_STATUS[a.status].order - CHECK_STATUS[b.status].order);
  return (
    <>
      {report.form_logic_missing && (
        <Banner tone="warning">
          The saved copy of this form has no skip logic or constraints, and it could not be read again from Kobo.
          Refresh the form, then pre-test it again.
        </Banner>
      )}
      {!report.complete && (
        <Banner tone="warning">
          Time ran out before every question and check was tried. What is listed was found; there may be more.
        </Banner>
      )}
      <Card flush>
        <CardHeader
          className="px-5 py-4"
          title={ofSurvey ? 'The form' : 'Test interviews'}
          description={`${count(report.interviews, 'made-up interview')} reached ${report.questions_reached} of ${count(report.questions, 'question')}. The shortest asked ${report.shortest}, the longest ${report.longest}.`}
        />
        <ul className={`border-t border-gray-100 dark:border-gray-800 ${LIST}`}>
          {report.findings.length === 0 && (
            <li className={`${ROW} text-sm text-gray-600 dark:text-gray-400`}>
              No problems found in the skip logic or constraints.
            </li>
          )}
          {report.findings.map((finding) => (
            <li key={`${finding.kind}-${finding.questions.join()}`} className={ROW}>
              <div className="min-w-0 flex-1">
                <p className={NAME}>{finding.message}</p>
                <p className={DETAIL}>
                  <Sentence text={finding.details} />
                </p>
                <p className="mt-0.5 break-words font-mono text-xs text-gray-500 dark:text-gray-400">
                  {finding.questions.join(', ')}
                </p>
              </div>
              <Tag tone={finding.severity === 'error' ? 'red' : 'amber'}>
                {finding.severity === 'error' ? 'Fix' : 'Look at'}
              </Tag>
            </li>
          ))}
        </ul>
        {report.not_tested.length > 0 && (
          <details className="border-t border-gray-100 px-5 py-3 text-sm text-gray-600 dark:border-gray-800 dark:text-gray-400">
            <summary className="cursor-pointer">{count(report.not_tested.length, 'thing')} it couldn’t test</summary>
            <ul className="mt-2 space-y-1">
              {report.not_tested.map((row) => (
                <li key={`${row.question}-${row.what}`} className="break-words">
                  <span className="font-mono text-xs">{row.question}</span>, {row.what}: <Sentence text={row.why} />
                </li>
              ))}
            </ul>
          </details>
        )}
      </Card>
      {ofSurvey && <CheckResults checks={checks} />}
    </>
  );
};

export const PeopleResults: React.FC<{ report: PeopleReport; actions?: React.ReactNode }> = ({ report, actions }) => (
  <Card flush>
    <div className="flex flex-wrap items-start justify-between gap-3 px-5 py-4">
      <CardHeader
        className="flex-[1_1_16rem]"
        title="AI respondents"
        description={`What the form and its checks did with ${count(report.people, 'realistic respondent')}.`}
      />
      {actions}
    </div>
    <ul className={`border-t border-gray-100 dark:border-gray-800 ${LIST}`}>
      {report.problems.length === 0 && (
        <li className={`${ROW} text-sm text-gray-600 dark:text-gray-400`}>
          Everyone got through, and no check flagged them.
        </li>
      )}
      {report.problems.map((problem) => (
        <ProblemRow key={`${problem.kind}-${problem.subject}`} problem={problem} people={report.people} />
      ))}
    </ul>
    <div className="border-t border-gray-100 px-5 py-4 dark:border-gray-800">
      <h4 className="mb-2 text-sm font-medium text-gray-900 dark:text-white">Their interviews</h4>
      <div className="space-y-2">
        {report.interviews.map((interview) => (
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
    </div>
  </Card>
);

const RunSelect: React.FC<{ runs: PretestRunSummary[]; value: string; onChange: (runId: string) => void }> = ({
  runs,
  value,
  onChange,
}) => (
  <select
    value={value}
    onChange={(e) => onChange(e.target.value)}
    aria-label="Run"
    className="h-8 max-w-full rounded-md border border-gray-300 bg-white py-0 pl-2.5 pr-8 text-sm text-gray-700 shadow-xs dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200"
  >
    {runs.map((run) => (
      <option key={run.run_id} value={run.run_id}>
        {new Date(run.created_at).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}
        {`, ${count(run.problems, 'problem')}`}
      </option>
    ))}
  </select>
);

/**
 * Testing the form before the pilot: rule-made interviews that try to reach
 * every question and check, and interviews with people the AI writes. Runs with
 * the AI's people are kept: the newest is open, the others are in its menu.
 */
const PretestPanel: React.FC<PretestPanelProps> = ({ surveyId, canUseAi, labelColumn }) => {
  const [report, setReport] = useState<PretestReport | null>(null);
  const [runs, setRuns] = useState<PretestRunSummary[]>([]);
  const [people, setPeople] = useState<PretestRun | null>(null);
  const [running, setRunning] = useState<'form' | 'people' | null>(null);
  const [error, setError] = useState<string | null>(null);
  // A result that arrives after the panel closed, on another survey, is dropped.
  const open = useRef(true);
  useEffect(() => {
    open.current = true;
    return () => {
      open.current = false;
    };
  }, []);

  // The run asked for last: one opened earlier can arrive after it.
  const wanted = useRef<string | null>(null);
  const openRun = useCallback(
    async (runId: string) => {
      wanted.current = runId;
      setError(null);
      try {
        const run = await fetchPretestRun(surveyId, runId);
        if (open.current && wanted.current === runId) setPeople(run);
      } catch (err) {
        if (open.current && wanted.current === runId)
          setError(err instanceof Error ? err.message : 'Could not open this run.');
      }
    },
    [surveyId]
  );

  useEffect(() => {
    let stale = false;
    fetchPretestRuns(surveyId)
      .then((kept) => {
        if (stale) return;
        // One made while the list was on its way is already in it.
        setRuns((made) => [...made, ...kept.filter((run) => !made.some((m) => m.run_id === run.run_id))]);
        if (kept.length > 0 && wanted.current === null) void openRun(kept[0].run_id);
      })
      .catch((err: unknown) => {
        if (!stale) setError(err instanceof Error ? err.message : 'Could not load the earlier runs.');
      });
    return () => {
      stale = true;
    };
  }, [surveyId, openRun]);

  const showNew = (made: PretestRun) => {
    wanted.current = made.run_id;
    setRuns((earlier) => [made, ...earlier.filter((run) => run.run_id !== made.run_id)]);
    setPeople(made);
  };

  const run = async <T,>(what: 'form' | 'people', ask: () => Promise<T>, show: (result: T) => void) => {
    setRunning(what);
    setError(null);
    try {
      const result = await ask();
      if (open.current) show(result);
    } catch (err) {
      if (open.current) setError(err instanceof Error ? err.message : 'Could not pre-test this form.');
    } finally {
      if (open.current) setRunning(null);
    }
  };

  return (
    <div className="space-y-5">
      <Card>
        <CardHeader
          className=""
          title="Pre-test before the pilot"
          description="Runs made-up interviews through the form to find questions no one reaches, constraints that refuse good answers, and checks that don’t work. Nothing is added to your submissions or sent to Kobo."
          actions={
            <Button
              variant={report ? 'secondary' : 'primary'}
              loading={running === 'form'}
              disabled={running !== null}
              onClick={() => void run('form', () => pretestForm(surveyId, labelColumn), setReport)}
            >
              {report ? 'Run again' : 'Run pre-test'}
            </Button>
          }
        />
        {canUseAi && (
          <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-gray-100 pt-4 dark:border-gray-800">
            <p className="min-w-0 flex-[1_1_16rem] text-sm text-gray-600 dark:text-gray-400">
              {running === 'people'
                ? 'Writing the respondents and interviewing them. This can take a minute or two.'
                : 'AI can also play realistic respondents, open answers included. It reads the form, never your submissions, and uses one AI request. Every run is kept.'}
            </p>
            <Button
              loading={running === 'people'}
              disabled={running !== null}
              onClick={() => void run('people', () => pretestWithPeople(surveyId, labelColumn), showNew)}
            >
              {people ? 'Interview new AI respondents' : 'Interview AI respondents'}
            </Button>
          </div>
        )}
      </Card>
      {error && <Banner tone="error">{error}</Banner>}
      {people && (
        <PeopleResults
          key={people.run_id}
          report={people.report}
          actions={<RunSelect runs={runs} value={people.run_id} onChange={(runId) => void openRun(runId)} />}
        />
      )}
      {report && <FormResults report={report} />}
    </div>
  );
};

export default PretestPanel;
