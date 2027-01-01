import React, { useState } from 'react';
import { useNavigation } from '../../contexts/NavigationContext';
import { useSurvey } from '../../contexts/SurveyContext';
import { useLeave } from '../../contexts/UnsavedChangesContext';
import { deleteSurvey } from '../../services/progressApi';
import Banner from '../ui/Banner';
import ConfirmDialog from '../ui/ConfirmDialog';

const linkClass = 'font-medium underline underline-offset-2 hover:no-underline';

/** Deletes a test copy and goes back to the survey it copies, if it copies one. Its owner only. */
const DeleteCopy: React.FC<{ surveyId: string; name: string; of: string | null }> = ({ surveyId, name, of }) => {
  const { refreshSurveys, setSelectedSurvey } = useSurvey();
  const { navigate } = useNavigation();
  const { forget } = useLeave();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const what = of ? 'copy' : 'test survey';

  const remove = async () => {
    setBusy(true);
    setError(null);
    try {
      await deleteSurvey(surveyId);
      const original = (await refreshSurveys()).find((s) => s.survey_id === of) ?? null;
      forget();
      setSelectedSurvey(original);
      if (original) navigate({ view: 'dashboard', survey: original });
    } catch (err) {
      setError(err instanceof Error ? err.message : `Could not delete this ${what}.`);
      setBusy(false);
    }
  };

  return (
    <>
      <button type="button" onClick={() => setOpen(true)} className={linkClass}>
        Delete this {what}
      </button>
      <ConfirmDialog
        open={open}
        title={of ? 'Delete this test copy?' : 'Delete this test survey?'}
        confirmLabel={`Delete ${what}`}
        busy={busy}
        onConfirm={() => void remove()}
        onCancel={() => setOpen(false)}
      >
        <p>
          {name}, its simulated interviews and what they found are deleted for good.
          {of && ' The survey it copies is not touched.'}
        </p>
        {error && <Banner tone="error">{error}</Banner>}
      </ConfirmDialog>
    </>
  );
};

/**
 * Along the top of a sample survey's pages: its submissions are samples, and
 * what is decided here stays here. Says how to start on real data; on a test
 * copy, how to be rid of it.
 */
const SampleSurveyBanner: React.FC = () => {
  const { selectedSurvey } = useSurvey();
  const { navigate } = useNavigation();
  if (!selectedSurvey?.is_sample) return null;
  const copy = selectedSurvey.test_copy;
  const [title, text] = copy?.of
    ? [
        'Test copy.',
        'Simulated interviews, generated from your form. No real respondents. Nothing you do here goes to Kobo or to your real survey.',
      ]
    : copy
      ? [
          'Test survey.',
          'Simulated responses, generated from your form. No real respondents. Nothing you do here goes to Kobo.',
        ]
      : ['Sample survey.', 'Sample submissions, not real answers. Nothing you do here goes to Kobo.'];
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-amber-200 bg-amber-50 px-6 py-2 text-[13px] text-amber-900 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200">
      <p>
        <span className="font-semibold">{title}</span> {text}
      </p>
      {copy && (
        <button type="button" onClick={() => navigate({ view: 'form', tab: 'check' })} className={linkClass}>
          See what to fix
        </button>
      )}
      {!copy?.of && (
        <button type="button" onClick={() => navigate({ view: 'createSurvey' })} className={linkClass}>
          Add a survey from Kobo
        </button>
      )}
      {copy && selectedSurvey.is_owner && (
        <DeleteCopy
          key={selectedSurvey.survey_id}
          surveyId={selectedSurvey.survey_id}
          name={selectedSurvey.survey_name}
          of={copy.of}
        />
      )}
    </div>
  );
};

export default SampleSurveyBanner;
