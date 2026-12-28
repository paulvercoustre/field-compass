import React, { useState } from 'react';
import { useNavigation } from '../../contexts/NavigationContext';
import { useSurvey } from '../../contexts/SurveyContext';
import { makeTestCopy } from '../../services/pretestApi';
import Banner from '../ui/Banner';
import Button from '../ui/Button';
import Dialog from '../ui/Dialog';

const CONTENTS = [
  ['Your form, settings and checks', 'Copied as they are now. Your survey itself is not touched.'],
  [
    'Simulated interviews',
    'As a small field team would collect them over a few weeks. One enumerator rushes on purpose, so you see what the checks catch.',
  ],
  [
    'What to fix in the form',
    'Questions no one reaches, good answers it refuses, and checks that flag good interviews.',
  ],
];

interface MakeTestCopyProps {
  surveyId: string;
  label: string;
  variant?: 'primary' | 'secondary';
}

/** Makes a test copy of the survey, full of simulated interviews, and opens it. */
const MakeTestCopy: React.FC<MakeTestCopyProps> = ({ surveyId, label, variant = 'primary' }) => {
  const { refreshSurveys, setSelectedSurvey } = useSurvey();
  const { navigate } = useNavigation();
  const [open, setOpen] = useState(false);
  const [withAi, setWithAi] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const close = () => {
    setOpen(false);
    setError(null);
  };

  const make = async () => {
    setBusy(true);
    setError(null);
    try {
      const made = await makeTestCopy(surveyId, withAi);
      const survey = (await refreshSurveys()).find((s) => s.survey_id === made.survey_id);
      setOpen(false);
      if (survey) {
        setSelectedSurvey(survey);
        navigate({ view: 'dashboard', survey });
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not make the test copy.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <Button variant={variant} onClick={() => setOpen(true)}>
        {label}
      </Button>
      <Dialog
        open={open}
        title="Make a test copy of this survey"
        onClose={close}
        busy={busy}
        actions={
          <>
            <Button onClick={close} disabled={busy}>
              Cancel
            </Button>
            <Button variant="primary" onClick={() => void make()} loading={busy}>
              Make test copy
            </Button>
          </>
        }
      >
        <dl className="space-y-3">
          {CONTENTS.map(([what, how]) => (
            <div key={what}>
              <dt className="font-medium text-gray-900 dark:text-white">{what}</dt>
              <dd className="mt-0.5 text-gray-600 dark:text-gray-400">{how}</dd>
            </div>
          ))}
        </dl>
        <label className="!mt-4 flex items-start gap-2.5 rounded-lg bg-gray-50 px-3 py-2.5 dark:bg-gray-800/60">
          <input
            type="checkbox"
            checked={withAi}
            disabled={busy}
            onChange={(e) => {
              setWithAi(e.target.checked);
              setError(null);
            }}
            className="mt-0.5 h-4 w-4 rounded border-gray-300 text-indigo-600 focus:ring-indigo-500"
          />
          <span>
            <span className="font-medium text-gray-900 dark:text-white">Let AI write the simulated respondents</span>
            <span className="mt-0.5 block text-gray-600 dark:text-gray-400">
              {withAi
                ? 'Their answers fit together, open questions included. It reads your form, never your submissions, and uses one AI request.'
                : 'Answers will be random, and open questions get placeholder text. No AI request is used.'}
            </span>
          </span>
        </label>
        {busy && withAi && <p role="status">Writing the respondents. This can take a minute or two.</p>}
        {error && <Banner tone="error">{error}</Banner>}
      </Dialog>
    </>
  );
};

export default MakeTestCopy;
