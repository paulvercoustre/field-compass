import { useCallback, useState } from 'react';
import {
  createValidationRule,
  deleteValidationRule,
  getValidationRules,
  updateValidationRule,
} from '../services/progressApi';
import { refusalReport } from '../services/checksApi';
import { CheckDraft, CheckSource, CustomCheck, toCustomCheck, toRuleData } from '../utils/customChecks';
import { rememberCheckNames } from '../utils/issueNames';

/**
 * A survey's custom checks, as saved on the server. Every change is sent
 * straight away and the list read back, so what is shown is what will run.
 *
 * `save` and `addMany` rethrow after reporting, so a form can stay open with
 * what the user entered. A check the server refuses (422) is not reported
 * here: the editor shows what is wrong next to the formula.
 */
export function useCustomChecks(surveyId: string | undefined, onError: (message: string) => void) {
  const [checks, setChecks] = useState<CustomCheck[]>([]);
  const [isLoading, setIsLoading] = useState(false);

  const reload = useCallback(async () => {
    if (!surveyId) return;
    setIsLoading(true);
    try {
      const saved = await getValidationRules(surveyId);
      const loaded = saved.map(toCustomCheck);
      rememberCheckNames(Object.fromEntries(loaded.map((check) => [check.checkId, check.name])), surveyId);
      setChecks(loaded);
    } catch (err) {
      // The rest of the page still works; the list just stays as it was.
      console.error('Error loading validation rules:', err);
    } finally {
      setIsLoading(false);
    }
  }, [surveyId]);

  const report = useCallback(
    (err: unknown, fallback: string) => {
      if (!refusalReport(err)) onError(err instanceof Error ? err.message : fallback);
    },
    [onError]
  );

  const save = useCallback(
    async (draft: CheckDraft, checkId: string | null, source?: CheckSource) => {
      if (!surveyId) return;
      try {
        if (checkId) {
          await updateValidationRule(surveyId, checkId, { rule_name: draft.name, rule_data: toRuleData(draft) });
        } else {
          await createValidationRule(surveyId, {
            rule_name: draft.name,
            rule_data: toRuleData(draft, source ?? 'manual'),
            is_active: true,
          });
        }
        await reload();
      } catch (err) {
        report(err, 'Failed to save the check');
        throw err;
      }
    },
    [surveyId, reload, report]
  );

  const setActive = useCallback(
    async (checkId: string, isActive: boolean) => {
      if (!surveyId) return;
      setChecks((current) => current.map((c) => (c.id === checkId ? { ...c, isActive } : c)));
      try {
        await updateValidationRule(surveyId, checkId, { is_active: isActive });
      } catch (err) {
        report(err, isActive ? 'Failed to turn the check on' : 'Failed to turn the check off');
      }
      await reload();
    },
    [surveyId, reload, report]
  );

  const remove = useCallback(
    async (checkId: string) => {
      if (!surveyId) return;
      try {
        await deleteValidationRule(surveyId, checkId);
        setChecks((current) => current.filter((c) => c.id !== checkId));
        await reload();
      } catch (err) {
        report(err, 'Failed to delete the check');
      }
    },
    [surveyId, reload, report]
  );

  const addMany = useCallback(
    async (drafts: CheckDraft[], source: CheckSource) => {
      if (!surveyId) return;
      try {
        for (const draft of drafts) {
          await createValidationRule(surveyId, {
            rule_name: draft.name,
            rule_data: toRuleData(draft, source),
            is_active: true,
          });
        }
        await reload();
      } catch (err) {
        await reload();
        onError(err instanceof Error ? err.message : 'Failed to add the suggested checks');
        throw err;
      }
    },
    [surveyId, reload, onError]
  );

  return { checks, isLoading, reload, save, setActive, remove, addMany };
}
