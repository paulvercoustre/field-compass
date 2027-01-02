import { useEffect, useState } from 'react';
import { useSurvey } from '../../contexts/SurveyContext';
import { useNavigation } from '../../contexts/NavigationContext';
import {
  acknowledgeFormChanges,
  fetchFormChanges,
  FormChangeEntry,
  FormChangesResponse,
} from '../../services/formChangesApi';
import type { Notice } from './NoticeLine';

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

/** A form change found by a pull while collection was under way, until someone has looked at it. */
export const useFormChangeNotice = (): Notice | null => {
  const { selectedSurvey } = useSurvey();
  const { navigate } = useNavigation();
  const [data, setData] = useState<FormChangesResponse | null>(null);
  const [dismissedIds, setDismissedIds] = useState<Record<string, boolean>>({});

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
      try {
        await acknowledgeFormChanges(surveyId);
      } catch {
        // Keep dismissed locally for this visit.
      }
    }
  };

  return {
    id: 'form-change',
    tone: 'warning',
    text: `Form changed in Kobo during collection: ${summarizeChange(latestUnack)}${
      affected > 0 ? ` (${affected} ${affected === 1 ? 'check' : 'checks'} affected)` : ''
    }.`,
    short: 'Form changed',
    actions: [{ label: 'View changes', onClick: () => navigate({ view: 'form', tab: 'changes' }) }],
    onDismiss: () => void handleDismiss(),
  };
};
