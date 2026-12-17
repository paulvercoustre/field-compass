import React, { useEffect, useState } from 'react';
import { useSurvey } from '../../contexts/SurveyContext';
import { useNavigation } from '../../contexts/NavigationContext';
import {
  acknowledgeFormChanges,
  fetchFormChanges,
  FormChangeEntry,
  FormChangesResponse,
} from '../../services/formChangesApi';
import { AlertTriangleIcon, CloseIcon } from '../ui/icons';

const linkClass = 'font-medium text-indigo-700 hover:underline disabled:opacity-50 dark:text-indigo-300';

function summarizeChange(entry: FormChangeEntry): string {
  const s = entry.summary;
  const parts: string[] = [];
  if (s.questions_removed) parts.push(`${s.questions_removed} question${s.questions_removed === 1 ? '' : 's'} removed`);
  if (s.questions_added) parts.push(`${s.questions_added} added`);
  if (s.questions_modified) parts.push(`${s.questions_modified} edited`);
  if (s.choices_changed) parts.push(`${s.choices_changed} choice ${s.choices_changed === 1 ? 'change' : 'changes'}`);
  if (s.audit_changed) parts.push('audit log setting changed');
  return parts.join(', ') || 'form structure updated';
}

/**
 * Quiet strip shown under the top bar when a Kobo pull detects a mid-collection
 * form change that has not been reviewed yet. Styled to match
 * AutomaticChecksNotice.
 */
const FormChangeBanner: React.FC = () => {
  const { selectedSurvey } = useSurvey();
  const { navigate } = useNavigation();
  const [data, setData] = useState<FormChangesResponse | null>(null);
  const [dismissedIds, setDismissedIds] = useState<Record<string, boolean>>({});
  const [acknowledging, setAcknowledging] = useState(false);

  const surveyId = selectedSurvey?.survey_id;
  const canEdit = selectedSurvey?.permission !== 'viewer';

  useEffect(() => {
    if (!surveyId) {
      setData(null);
      return;
    }
    let cancelled = false;
    fetchFormChanges(surveyId)
      .then((res) => {
        if (!cancelled) setData(res);
      })
      .catch(() => {
        if (!cancelled) setData(null);
      });
    return () => {
      cancelled = true;
    };
  }, [surveyId]);

  if (!surveyId || !data || dismissedIds[surveyId]) return null;
  const latestUnack = data.changes.find((c) => !c.acknowledged_at && c.mid_collection);
  if (!latestUnack) return null;

  const affected = latestUnack.summary.affected_checks || latestUnack.affected_checks.length;

  const handleDismiss = async () => {
    setDismissedIds((prev) => ({ ...prev, [surveyId]: true }));
    if (canEdit) {
      setAcknowledging(true);
      try {
        await acknowledgeFormChanges(surveyId);
      } catch {
        // Keep dismissed locally for this visit.
      } finally {
        setAcknowledging(false);
      }
    }
  };

  return (
    <div
      role="status"
      className="flex flex-wrap items-center gap-x-4 gap-y-1.5 border-b border-gray-200 bg-white px-6 py-2.5 text-[13px] dark:border-gray-800 dark:bg-gray-950"
    >
      <p className="flex min-w-0 items-center gap-2 text-gray-900 dark:text-white">
        <AlertTriangleIcon className="h-4 w-4 flex-shrink-0 text-amber-600 dark:text-amber-400" aria-hidden="true" />
        <span>
          Kobo form changed during collection: {summarizeChange(latestUnack)}
          {affected > 0 && (
            <span className="font-medium text-red-700 dark:text-red-300">
              {' '}
              ({affected} {affected === 1 ? 'check' : 'checks'} affected)
            </span>
          )}
          .
        </span>
      </p>
      <div className="ml-auto flex items-center gap-4">
        <button type="button" className={linkClass} onClick={() => navigate({ view: 'form', tab: 'changes' })}>
          View changes
        </button>
        <button
          type="button"
          onClick={handleDismiss}
          disabled={acknowledging}
          aria-label="Dismiss"
          title="Dismiss"
          className="rounded p-0.5 text-gray-400 hover:bg-gray-100 hover:text-gray-700 disabled:opacity-50 dark:hover:bg-gray-800 dark:hover:text-gray-200"
        >
          <CloseIcon className="h-4 w-4" />
        </button>
      </div>
    </div>
  );
};

export default FormChangeBanner;
