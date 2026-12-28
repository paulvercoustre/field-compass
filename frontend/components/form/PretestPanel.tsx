import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  fetchPretestRun,
  fetchPretestRuns,
  pretestForm,
  PretestReport,
  PretestRun,
  PretestRunSummary,
} from '../../services/pretestApi';
import MakeTestCopy from '../onboarding/MakeTestCopy';
import { Spinner } from '../Spinner';
import Banner from '../ui/Banner';
import Button from '../ui/Button';
import { Card, CardHeader } from '../ui/Card';
import { count } from './PretestResults';
import WhatToFix from './WhatToFix';

interface PretestPanelProps {
  surveyId: string;
  /** Making a test copy needs editor access. */
  canEdit: boolean;
  labelColumn?: string | null;
  /** On a test copy: the survey it copies, or null when that one is gone. */
  copyOf?: string | null;
}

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
 * Testing the form before the pilot. On a survey: make a test copy, or only
 * try the form's logic. On a test copy: what its simulated interviews ran into.
 * Runs with AI respondents are kept: the newest is open, with more than one
 * the others are in a menu.
 */
const PretestPanel: React.FC<PretestPanelProps> = ({ surveyId, canEdit, labelColumn, copyOf }) => {
  const isCopy = copyOf !== undefined;
  const [report, setReport] = useState<PretestReport | null>(null);
  const [runs, setRuns] = useState<PretestRunSummary[]>([]);
  const [people, setPeople] = useState<PretestRun | null>(null);
  const [testing, setTesting] = useState(false);
  const [loading, setLoading] = useState(isCopy);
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

  const loadRuns = useCallback(async () => {
    try {
      const kept = await fetchPretestRuns(surveyId);
      if (!open.current) return;
      setRuns(kept);
      if (kept.length > 0) await openRun(kept[0].run_id);
    } catch (err) {
      if (open.current) setError(err instanceof Error ? err.message : 'Could not load the earlier runs.');
    }
  }, [surveyId, openRun]);

  const testForm = useCallback(async () => {
    setTesting(true);
    setError(null);
    try {
      const result = await pretestForm(surveyId, labelColumn);
      if (open.current) setReport(result);
    } catch (err) {
      if (open.current) setError(err instanceof Error ? err.message : 'Could not pre-test this form.');
    } finally {
      if (open.current) setTesting(false);
    }
  }, [surveyId, labelColumn]);

  // A copy was made to see this: both kinds of result come up together, unasked.
  const started = useRef(false);
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    void Promise.all([loadRuns(), isCopy ? testForm() : undefined]).then(() => {
      if (open.current) setLoading(false);
    });
  }, [isCopy, loadRuns, testForm]);

  return (
    <div className="space-y-5">
      {!isCopy && (
        <Card>
          <CardHeader
            className=""
            title="Try the survey before the pilot"
            description="A test copy is this survey with simulated interviews in it: see how every page will look, what the checks catch, and what to fix in the form. Nothing is added to your submissions or sent to Kobo."
          />
          <div className="mt-4 flex flex-wrap items-center gap-2">
            {canEdit && <MakeTestCopy surveyId={surveyId} label="Make a test copy" />}
            <Button loading={testing} onClick={() => void testForm()}>
              {report ? 'Test the form again' : 'Only test the form'}
            </Button>
          </div>
        </Card>
      )}
      {error && <Banner tone="error">{error}</Banner>}
      {loading ? (
        <p role="status" className="flex items-center gap-2 text-sm text-gray-600 dark:text-gray-400">
          <Spinner size="sm" /> Going through the form and its checks…
        </p>
      ) : (
        (report || people) && (
          <WhatToFix
            form={report}
            people={people?.report ?? null}
            actions={
              copyOf && canEdit ? (
                <MakeTestCopy surveyId={copyOf} label="Try again with the latest form" variant="secondary" />
              ) : people && runs.length > 1 ? (
                <RunSelect runs={runs} value={people.run_id} onChange={(runId) => void openRun(runId)} />
              ) : undefined
            }
          />
        )
      )}
    </div>
  );
};

export default PretestPanel;
