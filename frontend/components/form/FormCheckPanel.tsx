import React, { useCallback, useEffect, useRef, useState } from 'react';
import { adoptLintRules, LintFinding, LintReport, lintSurvey } from '../../services/lintApi';
import {
  fetchPretestRun,
  fetchPretestRuns,
  pretestForm,
  PretestReport,
  PretestRun,
  PretestRunSummary,
} from '../../services/pretestApi';
import { FORM_TEST_PATH } from '../../utils/appUrl';
import { keepForm } from '../../utils/testForm';
import MakeTestCopy from '../onboarding/MakeTestCopy';
import { Spinner } from '../Spinner';
import Banner from '../ui/Banner';
import Button from '../ui/Button';
import { Card, CardHeader } from '../ui/Card';
import { Interviews } from './FormCheckParts';
import WhatToFix, { Adopt } from './WhatToFix';

interface FormCheckPanelProps {
  surveyId: string;
  /** Making a test copy needs editor access. */
  canEdit: boolean;
  /** Turning a finding into a quality check. */
  canAdopt: boolean;
  labelColumn?: string | null;
  /** On a test copy: the survey it copies, or null when that one is gone or it was made from an uploaded form. */
  copyOf?: string | null;
  /** Checks without being asked when it is set and changes: a form just read from Kobo. */
  autoRunKey?: number;
}

const RunSelect: React.FC<{ runs: PretestRunSummary[]; value: string; onChange: (runId: string) => void }> = ({
  runs,
  value,
  onChange,
}) => (
  <select
    value={value}
    onChange={(e) => onChange(e.target.value)}
    aria-label="Earlier run"
    className="h-8 max-w-full rounded-md border border-gray-300 bg-white py-0 pl-2.5 pr-8 text-sm text-gray-700 shadow-xs dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200"
  >
    <option value="">Choose one</option>
    {runs.map((run) => (
      <option key={run.run_id} value={run.run_id}>
        {new Date(run.created_at).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}
      </option>
    ))}
  </select>
);

const testCorrectedForm = () => {
  keepForm(null); // the page opens ready for a file, not on the form as it was
  window.location.assign(FORM_TEST_PATH);
};

const messageOf = (error: unknown, otherwise: string) => (error instanceof Error ? error.message : otherwise);

interface Result {
  reading: LintReport | null;
  interviews: PretestReport | null;
}

/**
 * The form check: reads the form, runs simulated interviews through it and
 * its quality checks, and gives one list of what to fix. On a test copy it
 * runs by itself, with the copy's simulated respondents to read below it.
 */
const FormCheckPanel: React.FC<FormCheckPanelProps> = ({
  surveyId,
  canEdit,
  canAdopt,
  labelColumn,
  copyOf,
  autoRunKey,
}) => {
  const isCopy = copyOf !== undefined;
  const [result, setResult] = useState<Result | null>(null);
  const [checking, setChecking] = useState(false);
  const [runs, setRuns] = useState<PretestRunSummary[]>([]);
  const [people, setPeople] = useState<PretestRun | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [adopting, setAdopting] = useState<LintFinding | null>(null);
  const [adopted, setAdopted] = useState<Set<string>>(new Set());
  // Only the last check asked for counts, and none once the panel has closed.
  const turn = useRef(0);
  const wanted = useRef<string | null>(null);
  useEffect(
    () => () => {
      turn.current += 1;
      wanted.current = null;
    },
    []
  );

  const check = useCallback(async () => {
    const mine = ++turn.current;
    setChecking(true);
    setError(null);
    const [reading, interviews] = await Promise.allSettled([
      lintSurvey(surveyId, labelColumn),
      pretestForm(surveyId, labelColumn),
    ]);
    if (mine !== turn.current) return;
    setChecking(false);
    const failed = [reading, interviews].find((part) => part.status === 'rejected');
    if (failed) setError(messageOf(failed.reason, 'Could not check this form.'));
    // One half still says something without the other.
    if (reading.status === 'fulfilled' || interviews.status === 'fulfilled') {
      setResult({
        reading: reading.status === 'fulfilled' ? reading.value : null,
        interviews: interviews.status === 'fulfilled' ? interviews.value : null,
      });
    }
  }, [surveyId, labelColumn]);

  const openRun = useCallback(
    async (runId: string) => {
      wanted.current = runId;
      setError(null);
      if (!runId) {
        setPeople(null);
        return;
      }
      try {
        const run = await fetchPretestRun(surveyId, runId);
        if (wanted.current === runId) setPeople(run);
      } catch (err) {
        if (wanted.current === runId) setError(messageOf(err, 'Could not open this run.'));
      }
    },
    [surveyId]
  );

  useEffect(() => {
    let closed = false;
    fetchPretestRuns(surveyId)
      .then((kept) => {
        if (closed) return;
        setRuns(kept);
        // A copy has the one its interviews were made with.
        if (isCopy && kept.length > 0) void openRun(kept[0].run_id);
      })
      .catch((err) => !closed && setError(messageOf(err, 'Could not load the earlier runs.')));
    return () => {
      closed = true;
    };
  }, [surveyId, isCopy, openRun]);

  // By itself on a copy and after a refresh. Another label language redoes
  // what is on screen, which quotes the labels.
  const hasResult = useRef(false);
  hasResult.current = result !== null;
  useEffect(() => {
    if (isCopy || autoRunKey || hasResult.current) void check();
  }, [isCopy, autoRunKey, check]);

  const keyOf = (finding: LintFinding) => `${finding.check_id}:${finding.question_path ?? ''}`;
  const adopt: Adopt = (finding) => {
    if (!canAdopt || adopted.has(keyOf(finding))) return null;
    return {
      adopting: adopting === finding,
      onAdopt: () => {
        setAdopting(finding);
        setError(null);
        adoptLintRules(
          surveyId,
          [{ check_id: finding.check_id, question_path: finding.question_path }],
          true,
          labelColumn
        )
          .then(() => setAdopted((done) => new Set(done).add(keyOf(finding))))
          .catch((err) => setError(messageOf(err, 'Could not add that quality check.')))
          .finally(() => setAdopting(null));
      },
    };
  };

  return (
    <div className="space-y-5">
      {!isCopy && (
        <Card className="flex flex-wrap items-center justify-between gap-4">
          <CardHeader
            className="flex-[1_1_20rem]"
            title="Is your form ready for fieldwork?"
            description="Field Compass reads your form, runs simulated interviews and lists what to fix. Nothing is added to your submissions or sent to Kobo."
          />
          <Button variant={result ? 'secondary' : 'primary'} loading={checking} onClick={() => void check()}>
            {result ? 'Check again' : 'Check the form'}
          </Button>
        </Card>
      )}
      {error && <Banner tone="error">{error}</Banner>}
      {checking && !result && (
        <p role="status" className="flex items-center gap-2 text-sm text-gray-600 dark:text-gray-400">
          <Spinner size="sm" /> Reading the form and running simulated interviews…
        </p>
      )}
      {result && (
        <WhatToFix
          reading={result.reading}
          interviews={result.interviews}
          people={isCopy ? (people?.report ?? null) : null}
          adopt={adopt}
          actions={
            copyOf && canEdit ? (
              <MakeTestCopy surveyId={copyOf} label="Try again with the latest form" variant="secondary" />
            ) : copyOf === null ? (
              <Button onClick={testCorrectedForm}>Test the corrected form</Button>
            ) : undefined
          }
        />
      )}
      {!isCopy && canEdit && (
        <Card className="flex flex-wrap items-center justify-between gap-4">
          <CardHeader
            className="flex-[1_1_20rem]"
            title="See the survey filled with data"
            description="Make a copy of this survey filled with simulated interviews, to see how each page looks and what the checks catch."
          />
          <MakeTestCopy surveyId={surveyId} label="Make a test copy" variant="secondary" />
        </Card>
      )}
      {!isCopy && runs.length > 0 && (
        <>
          <Card className="flex flex-wrap items-center justify-between gap-4">
            <CardHeader
              className="flex-[1_1_20rem]"
              title="Earlier runs with simulated respondents"
              description="What the respondents answered, with the form as it was at the time."
            />
            <RunSelect runs={runs} value={people?.run_id ?? ''} onChange={(runId) => void openRun(runId)} />
          </Card>
          {people && (
            <Card>
              <Interviews interviews={people.report.interviews} />
            </Card>
          )}
        </>
      )}
    </div>
  );
};

export default FormCheckPanel;
