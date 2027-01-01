import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Spinner } from '../components/Spinner';
import Banner from '../components/ui/Banner';
import Button from '../components/ui/Button';
import { Card, CardHeader } from '../components/ui/Card';
import PageHeader from '../components/ui/PageHeader';
import { useAuth } from '../contexts/AuthContext';
import { useNavigation } from '../contexts/NavigationContext';
import { useSurvey } from '../contexts/SurveyContext';
import { surveyFromForm } from '../services/formTestApi';
import type { Survey } from '../services/progressApi';
import { FORM_TEST_PATH } from '../utils/appUrl';
import { keepGeneration, keptForm, keptGeneration, OpenForm } from '../utils/testForm';

// The one under way, wherever the person went meanwhile: coming back shows it,
// and never starts another.
let underWay: Promise<Survey | undefined> | null = null;

const generate = (open: OpenForm, refreshSurveys: () => Promise<Survey[]>): Promise<Survey | undefined> => {
  underWay ??= (async () => {
    keepGeneration('sent');
    try {
      const made = await surveyFromForm(open);
      // The survey is made: a list that doesn't load must not have it made again.
      const surveys = await refreshSurveys().catch((): Survey[] => []);
      return surveys.find((survey) => survey.survey_id === made.survey_id);
    } finally {
      keepGeneration(null);
      underWay = null;
    }
  })();
  return underWay;
};

/** The submissions to come, in outline. */
const Outline: React.FC = () => (
  <div aria-hidden="true" className="animate-pulse divide-y divide-gray-100 dark:divide-gray-800">
    {[52, 68, 44, 60, 74, 48, 64, 56].map((width) => (
      <div key={width} className="flex items-center gap-4 px-6 py-4">
        <span className="h-3 w-10 flex-shrink-0 rounded bg-gray-200 dark:bg-gray-800" />
        <span className="min-w-0 flex-1">
          <span className="block h-3 rounded bg-gray-200 dark:bg-gray-800" style={{ width: `${width}%` }} />
        </span>
        <span className="h-5 w-20 flex-shrink-0 rounded-full bg-gray-100 dark:bg-gray-800/60" />
      </div>
    ))}
  </div>
);

/**
 * Where "Generate simulated responses" on the "Test your form" page leads: a
 * survey is made from the form and filled, and opens on its submissions.
 */
const SimulatePage: React.FC = () => {
  const { user, emailEnabled } = useAuth();
  const { refreshSurveys } = useSurvey();
  const { navigate } = useNavigation();
  const [open] = useState(keptForm);
  // Sent before this page was loaded, so its answer went to the page before.
  const [reloaded, setReloaded] = useState(() => keptGeneration() === 'sent' && !underWay);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const unconfirmed = emailEnabled && user?.email_verified === false;
  const latest = useRef({ refreshSurveys, navigate });
  latest.current = { refreshSurveys, navigate };
  // Someone who went elsewhere meanwhile isn't brought back.
  const turn = useRef(0);

  const start = useCallback(async () => {
    if (!open) return;
    const mine = ++turn.current;
    setGenerating(true);
    setReloaded(false);
    setError(null);
    try {
      const survey = await generate(open, latest.current.refreshSurveys);
      if (mine === turn.current) latest.current.navigate({ view: 'dashboard', survey });
    } catch (err) {
      if (mine !== turn.current) return;
      setError(err instanceof Error ? err.message : 'Could not generate the responses.');
      setGenerating(false);
    }
  }, [open]);

  useEffect(() => {
    if (underWay || (keptGeneration() === 'asked' && !unconfirmed)) void start();
    return () => {
      turn.current += 1;
    };
  }, [start, unconfirmed]);

  const waiting = unconfirmed && keptGeneration() === 'asked';

  return (
    <div className="flex h-full flex-col">
      <PageHeader title={open?.name ?? 'Simulated responses'} description={open ? 'Simulated responses' : undefined} />
      <div className="min-h-0 flex-1 overflow-y-auto">
        {generating ? (
          <>
            <div role="status" className="flex items-start gap-3 px-6 py-5">
              <Spinner size="sm" className="mt-0.5" />
              <div className="min-w-0">
                <p className="font-medium text-gray-900 dark:text-white">Generating simulated responses…</p>
                <p className="mt-0.5 text-gray-600 dark:text-gray-400">
                  AI is writing the respondents and answering your form for them. The survey opens when the responses
                  are ready, usually in less than a minute.
                </p>
              </div>
            </div>
            <Outline />
          </>
        ) : (
          <div className="mx-auto max-w-2xl space-y-4 p-6">
            {error && <Banner tone="error">{error}</Banner>}
            {reloaded && (
              <Banner tone="info">
                This page was reloaded while the responses were being generated. The survey will be in your list of
                surveys when the responses are ready: reload the page in a minute.
              </Banner>
            )}
            {!open ? (
              <Card className="flex flex-wrap items-center justify-between gap-4">
                <CardHeader
                  className="flex-[1_1_16rem]"
                  title="Choose a form first"
                  description="Test your XLSForm, then generate simulated responses from the results."
                />
                <Button variant="primary" onClick={() => window.location.assign(FORM_TEST_PATH)}>
                  Test a form
                </Button>
              </Card>
            ) : waiting ? (
              <Card>
                <CardHeader
                  className=""
                  title="Confirm your email address first"
                  description={`Open the link we sent to ${user?.email}, then return to this tab. The responses are generated as soon as your address is confirmed.`}
                />
              </Card>
            ) : (
              <Card className="flex flex-wrap items-center justify-between gap-4">
                <CardHeader
                  className="flex-[1_1_16rem]"
                  title="See your survey filled with data"
                  description="Makes a survey from your form and fills it with simulated responses, written by AI. Uses one of your monthly AI requests."
                />
                <Button variant={reloaded ? 'secondary' : 'primary'} onClick={() => void start()}>
                  {error ? 'Try again' : 'Generate simulated responses'}
                </Button>
              </Card>
            )}
          </div>
        )}
      </div>
    </div>
  );
};

export default SimulatePage;
