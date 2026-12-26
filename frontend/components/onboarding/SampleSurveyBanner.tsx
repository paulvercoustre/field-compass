import React, { useState } from 'react';
import { useNavigation } from '../../contexts/NavigationContext';
import { useSurvey } from '../../contexts/SurveyContext';
import { deleteSurvey } from '../../services/progressApi';
import Banner from '../ui/Banner';
import ConfirmDialog from '../ui/ConfirmDialog';

const linkClass = 'font-medium underline underline-offset-2 hover:no-underline';

/** Deletes a test copy and goes back to the survey it copies. Its owner only. */
const DeleteCopy: React.FC<{ surveyId: string; name: string; of: string }> = ({ surveyId, name, of }) => {
  const { refreshSurveys, setSelectedSurvey } = useSurvey();
  const { navigate } = useNavigation();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const remove = async () => {
    setBusy(true);
    setError(null);
    try {
      await deleteSurvey(surveyId);
      const original = (await refreshSurveys()).find((s) => s.survey_id === of) ?? null;
      setSelectedSurvey(original);
      if (original) navigate({ view: 'dashboard', survey: original });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not delete this copy.');
      setBusy(false);
    }
  };

  return (
    <>
      <button type="button" onClick={() => setOpen(true)} className={linkClass}>
        Delete this copy
      </button>
      <ConfirmDialog
        open={open}
        title="Delete this test copy?"
        confirmLabel="Delete copy"
        busy={busy}
        onConfirm={() => void remove()}
        onCancel={() => setOpen(false)}
      >
        <p>
          {name}, its simulated interviews and what they found are deleted for good. The survey it copies is not
          touched.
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
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-amber-200 bg-amber-50 px-6 py-2 text-[13px] text-amber-900 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200">
      <p>
        <span className="font-semibold">{copy ? 'Test copy.' : 'Sample survey.'}</span>{' '}
        {copy
          ? 'Simulated interviews, generated from your form. No real respondents. Nothing you do here goes to Kobo or to your real survey.'
          : 'Its submissions are samples, not real answers, and what you approve or flag here stays here: nothing goes to Kobo.'}
      </p>
      {copy ? (
        <>
          <button type="button" onClick={() => navigate({ view: 'form', tab: 'pretest' })} className={linkClass}>
            See what to fix
          </button>
          {selectedSurvey.is_owner && (
            <DeleteCopy
              key={selectedSurvey.survey_id}
              surveyId={selectedSurvey.survey_id}
              name={selectedSurvey.survey_name}
              of={copy.of}
            />
          )}
        </>
      ) : (
        <button type="button" onClick={() => navigate({ view: 'createSurvey' })} className={linkClass}>
          Add a survey from Kobo
        </button>
      )}
    </div>
  );
};

export default SampleSurveyBanner;
