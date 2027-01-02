import React, { useState } from 'react';
import { useNavigation } from '../../contexts/NavigationContext';
import { useSurvey } from '../../contexts/SurveyContext';
import { useLeave } from '../../contexts/UnsavedChangesContext';
import { deleteSurvey, Survey } from '../../services/progressApi';
import Banner from '../ui/Banner';
import Button from '../ui/Button';
import ConfirmDialog from '../ui/ConfirmDialog';
import Dialog from '../ui/Dialog';

const chipClass =
  'flex-shrink-0 whitespace-nowrap rounded bg-amber-50 px-1.5 py-px text-xs font-medium text-amber-800 ring-1 ring-inset ring-amber-600/20 dark:bg-amber-500/10 dark:text-amber-200 dark:ring-amber-400/20';

const labelOf = (survey: Survey) => (survey.test_copy ? 'Test data' : 'Sample');

/** Beside the name in the list of surveys: these are not real answers. */
export const SampleChip: React.FC<{ survey: Survey }> = ({ survey }) =>
  survey.is_sample ? <span className={chipClass}>{labelOf(survey)}</span> : null;

/**
 * In the header of a sample survey's pages, always: its submissions are
 * samples. Opens what that means, how to start on real data and, on a test
 * copy, what to fix and how to be rid of the copy (its owner only).
 */
const SampleLabel: React.FC = () => {
  const { selectedSurvey, refreshSurveys, setSelectedSurvey } = useSurvey();
  const { navigate } = useNavigation();
  const { forget } = useLeave();
  const [open, setOpen] = useState<'about' | 'delete' | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!selectedSurvey?.is_sample) return null;

  const copy = selectedSurvey.test_copy;
  const of = copy?.of ?? null;
  const what = of ? 'copy' : 'test survey';
  const [title, text] = of
    ? [
        'Test copy',
        'Simulated interviews, generated from your form. No real respondents. Nothing you do here goes to Kobo or to your real survey.',
      ]
    : copy
      ? [
          'Test survey',
          'Simulated responses, generated from your form. No real respondents. Nothing you do here goes to Kobo.',
        ]
      : ['Sample survey', 'Sample submissions, not real answers. Nothing you do here goes to Kobo.'];

  const go = (place: Parameters<typeof navigate>[0]) => {
    setOpen(null);
    navigate(place);
  };

  const remove = async () => {
    setBusy(true);
    setError(null);
    try {
      await deleteSurvey(selectedSurvey.survey_id);
      const original = (await refreshSurveys()).find((s) => s.survey_id === of) ?? null;
      setOpen(null);
      forget();
      setSelectedSurvey(original);
      if (original) navigate({ view: 'dashboard', survey: original });
    } catch (err) {
      setError(err instanceof Error ? err.message : `Could not delete this ${what}.`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen('about')}
        title={`${title}: what this means`}
        className="group flex min-h-8 flex-shrink-0 items-center"
      >
        <span className={`${chipClass} group-hover:bg-amber-100 dark:group-hover:bg-amber-500/20`}>
          {labelOf(selectedSurvey)}
        </span>
      </button>
      <Dialog
        open={open === 'about'}
        title={title}
        onClose={() => setOpen(null)}
        actions={
          <>
            {copy && selectedSurvey.is_owner && (
              <Button onClick={() => setOpen('delete')}>{of ? 'Delete this copy' : 'Delete this test survey'}</Button>
            )}
            {!of && (
              <Button variant={copy ? 'secondary' : 'primary'} onClick={() => go({ view: 'createSurvey' })}>
                Add a survey from Kobo
              </Button>
            )}
            {copy && (
              <Button variant="primary" onClick={() => go({ view: 'form', tab: 'check' })}>
                See what to fix
              </Button>
            )}
          </>
        }
      >
        <p>{text}</p>
      </Dialog>
      <ConfirmDialog
        open={open === 'delete'}
        title={of ? 'Delete this test copy?' : 'Delete this test survey?'}
        confirmLabel={`Delete ${what}`}
        busy={busy}
        onConfirm={() => void remove()}
        onCancel={() => {
          setError(null);
          setOpen(null);
        }}
      >
        <p>
          {selectedSurvey.survey_name}, its simulated interviews and what they found are deleted for good.
          {of && ' The survey it copies is not touched.'}
        </p>
        {error && <Banner tone="error">{error}</Banner>}
      </ConfirmDialog>
    </>
  );
};

export default SampleLabel;
