import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useSurvey } from '../contexts/SurveyContext';
import { RequestedTab, useNavigation } from '../contexts/NavigationContext';
import { getSurveyConfig, SurveyConfig, updateSurvey } from '../services/progressApi';
import {
  acknowledgeFormChanges,
  fetchFormChanges,
  FormChangeEntry,
  FormChangeItem,
  FormChangesResponse,
  syncFormAndHistory,
} from '../services/formChangesApi';
import { FORM_TABS, FormTab } from '../utils/appUrl';
import { reconstructKoboToolData } from '../utils/koboDataUtils';
import { formLabelColumns, labelColumnOf } from '../utils/koboLabelUtils';
import { KoboToolData } from '../types';
import { Spinner } from '../components/Spinner';
import PageHeader from '../components/ui/PageHeader';
import { SubTabButton } from '../components/ui/SubTabButton';
import Banner from '../components/ui/Banner';
import { Card } from '../components/ui/Card';
import TableFrame, { STICKY_HEAD } from '../components/ui/TableFrame';
import FormLintPanel from '../components/linter/FormLintPanel';
import PretestPanel from '../components/form/PretestPanel';
import FormQuestionnaireView from '../components/form/FormQuestionnaireView';
import { RefreshIcon } from '../components/ui/icons';

const isFormTab = (tab: string | undefined): tab is FormTab => FORM_TABS.some((t) => t.id === tab);

const link = 'font-medium text-indigo-700 hover:underline dark:text-indigo-300';

const FIELD_LABELS: Record<string, string> = {
  type: 'Question type',
  list_name: 'Choice list',
  relevant: 'Skip logic',
  group_relevant: 'Group skip logic',
  constraint: 'Constraint',
  required: 'Required',
  calculation: 'Calculation',
  choice_filter: 'Choice filter',
  label: 'Wording',
  has_audit: 'Audit log',
};

const changeKindLabel = (item: FormChangeItem): string => {
  switch (item.kind) {
    case 'question_removed':
      return 'Question removed';
    case 'question_added':
      return 'Question added';
    case 'question_modified':
      return item.field ? (FIELD_LABELS[item.field] ?? item.field) : 'Edited';
    case 'choice_removed':
      return 'Choice removed';
    case 'choice_added':
      return 'Choice added';
    case 'choice_modified':
      return 'Choice wording';
    case 'audit_changed':
      return 'Audit log';
  }
};

const sourceLabel = (source: string): string => {
  if (source === 'kobo_history') return 'Kobo deployment history';
  if (source === 'manual_refresh') return 'Manual refresh';
  return 'Detected on Kobo pull';
};

const severityTone = (severity: FormChangeItem['severity']): string => {
  if (severity === 'breaking') {
    return 'bg-red-50 text-red-700 ring-red-600/15 dark:bg-red-500/10 dark:text-red-300 dark:ring-red-400/20';
  }
  if (severity === 'warning') {
    return 'bg-amber-50 text-amber-800 ring-amber-600/20 dark:bg-amber-500/10 dark:text-amber-200 dark:ring-amber-400/20';
  }
  return 'bg-gray-100 text-gray-600 ring-gray-500/15 dark:bg-gray-800 dark:text-gray-300 dark:ring-gray-600/30';
};

const formatDateTime = (iso: string): string => {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
};

const summaryParts = (entry: FormChangeEntry): string[] => {
  const s = entry.summary;
  const parts: string[] = [];
  if (s.questions_removed > 0) parts.push(`${s.questions_removed} removed`);
  if (s.questions_added > 0) parts.push(`${s.questions_added} added`);
  if (s.questions_modified > 0) parts.push(`${s.questions_modified} edited`);
  if (s.choices_changed > 0)
    parts.push(`${s.choices_changed} choice ${s.choices_changed === 1 ? 'change' : 'changes'}`);
  if (s.audit_changed) parts.push('audit log changed');
  return parts;
};

interface FormPageProps {
  requestedTab?: RequestedTab;
  onTabChange?: (tab: string) => void;
}

const ChangeCard: React.FC<{
  entry: FormChangeEntry;
  defaultOpen: boolean;
  onOpenChecks: () => void;
}> = ({ entry, defaultOpen, onOpenChecks }) => {
  const [open, setOpen] = useState(defaultOpen);
  const parts = summaryParts(entry);

  return (
    <Card flush>
      <div className="flex flex-wrap items-start justify-between gap-4 px-5 py-4">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
            <h3 className="text-sm font-semibold text-gray-900 dark:text-white">{formatDateTime(entry.detected_at)}</h3>
            {entry.mid_collection ? (
              <span className="rounded px-1.5 py-px text-xs font-medium ring-1 ring-inset bg-amber-50 text-amber-800 ring-amber-600/20 dark:bg-amber-500/10 dark:text-amber-200 dark:ring-amber-400/20">
                Mid-collection · after {entry.submissions_before.toLocaleString()} submission
                {entry.submissions_before === 1 ? '' : 's'}
              </span>
            ) : (
              <span className="rounded px-1.5 py-px text-xs font-medium ring-1 ring-inset bg-gray-100 text-gray-600 ring-gray-500/15 dark:bg-gray-800 dark:text-gray-300 dark:ring-gray-600/30">
                Before collection
              </span>
            )}
            <span className="text-xs text-gray-500 dark:text-gray-400">{sourceLabel(entry.source)}</span>
            {entry.kobo_version_id && (
              <span className="font-mono text-xs text-gray-400 dark:text-gray-500">
                {entry.previous_version_id
                  ? `${entry.previous_version_id.slice(0, 8)} → ${entry.kobo_version_id.slice(0, 8)}`
                  : entry.kobo_version_id.slice(0, 8)}
              </span>
            )}
            {typeof entry.submissions_on_version === 'number' && entry.submissions_on_version > 0 && (
              <span className="text-xs text-gray-500 dark:text-gray-400">
                · {entry.submissions_on_version.toLocaleString()} collected on this version
              </span>
            )}
          </div>

          <p className="text-sm text-gray-600 dark:text-gray-300">
            {parts.join(' · ')}
            {entry.affected_checks.length > 0 && (
              <>
                {' · '}
                <span className="font-medium text-red-700 dark:text-red-300">
                  {entry.affected_checks.length} {entry.affected_checks.length === 1 ? 'check' : 'checks'} affected
                </span>
              </>
            )}
          </p>
        </div>

        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((isOpen) => !isOpen)}
          className="h-7 rounded-md border border-gray-200 bg-white px-2.5 text-xs font-medium text-gray-700 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200 dark:hover:bg-gray-800"
        >
          {open ? 'Hide details' : `Show ${entry.changes.length} change${entry.changes.length === 1 ? '' : 's'}`}
        </button>
      </div>

      {entry.affected_checks.length > 0 && (
        <div className="px-5 pb-4">
          <Banner tone="error">
            <div className="space-y-1">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="font-medium">Active Field Compass checks affected by this change</p>
                <button
                  type="button"
                  onClick={onOpenChecks}
                  className="text-xs font-medium underline underline-offset-2 hover:no-underline"
                >
                  Open Quality checks
                </button>
              </div>
              <ul className="list-disc space-y-0.5 pl-4 text-xs">
                {entry.affected_checks.map((item, idx) => (
                  <li key={`${item.kind}-${item.variable}-${idx}`}>
                    <span className="font-medium">{item.name}</span> (<code>{item.variable}</code>): {item.reason}
                  </li>
                ))}
              </ul>
            </div>
          </Banner>
        </div>
      )}

      {open && (
        <TableFrame className="border-t border-gray-100 dark:border-gray-800">
          <table className="min-w-full">
            <thead className={STICKY_HEAD}>
              <tr>
                <th className="px-5 py-2.5 text-left text-xs font-medium text-gray-500 dark:text-gray-400">Item</th>
                <th className="px-3 py-2.5 text-left text-xs font-medium text-gray-500 dark:text-gray-400">Change</th>
                <th className="px-3 py-2.5 text-left text-xs font-medium text-gray-500 dark:text-gray-400">Before</th>
                <th className="px-5 py-2.5 text-left text-xs font-medium text-gray-500 dark:text-gray-400">After</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100 text-sm text-gray-700 dark:divide-gray-800 dark:text-gray-300">
              {entry.changes.map((item, idx) => (
                <tr key={`${item.kind}-${item.name}-${item.field ?? ''}-${idx}`}>
                  <td className="px-5 py-2.5 align-top">
                    <div className="font-medium text-gray-900 dark:text-white">{item.label || item.name}</div>
                    <div className="mt-0.5 font-mono text-xs text-gray-500 dark:text-gray-400">
                      {item.list_name ? `${item.list_name} / ${item.name}` : item.name}
                    </div>
                  </td>
                  <td className="px-3 py-2.5 align-top whitespace-nowrap">
                    <span
                      className={`inline-block rounded px-1.5 py-px text-xs font-medium ring-1 ring-inset ${severityTone(item.severity)}`}
                    >
                      {changeKindLabel(item)}
                    </span>
                  </td>
                  <td className="max-w-xs break-words px-3 py-2.5 align-top font-mono text-xs text-gray-500 dark:text-gray-400">
                    {item.before ?? <span className="font-sans text-gray-400">—</span>}
                  </td>
                  <td className="max-w-xs break-words px-5 py-2.5 align-top font-mono text-xs text-gray-900 dark:text-gray-100">
                    {item.after ?? <span className="font-sans text-gray-400">—</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </TableFrame>
      )}
    </Card>
  );
};

/**
 * Top-level Form page: the single home for the survey's Kobo questionnaire
 * (Questions), deployed version history (Changes), XLSForm readiness linter
 * (Form check), trying the survey out (Pre-test), label language, and Refresh form & history.
 */
const FormPage: React.FC<FormPageProps> = ({ requestedTab, onTabChange }) => {
  const { selectedSurvey, surveys } = useSurvey();
  const copy = selectedSurvey?.test_copy;
  const { navigate } = useNavigation();
  const [tab, setTab] = useState<FormTab>(() => (isFormTab(requestedTab?.tab) ? requestedTab.tab : 'questions'));
  const [config, setConfig] = useState<SurveyConfig | null>(null);
  const [changesData, setChangesData] = useState<FormChangesResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [savingLanguage, setSavingLanguage] = useState(false);
  const [refreshNotice, setRefreshNotice] = useState<string | null>(null);
  // Bumped by each refresh: a form just read from Kobo is checked without being asked.
  const [checkRunKey, setCheckRunKey] = useState(0);

  useEffect(() => {
    if (isFormTab(requestedTab?.tab)) setTab(requestedTab.tab);
  }, [requestedTab]);
  useEffect(() => onTabChange?.(tab), [tab, onTabChange]);

  const surveyId = selectedSurvey?.survey_id;
  const canEdit = selectedSurvey?.permission === 'owner' || selectedSurvey?.permission === 'admin';
  const canSync = selectedSurvey?.permission !== 'viewer';

  const currentSurveyId = useRef<string | undefined>(surveyId);
  currentSurveyId.current = surveyId;
  const loadSeq = useRef(0);

  const activeConfig = config?.survey_id === surveyId ? config : null;
  const activeChanges = changesData?.survey_id === surveyId ? changesData : null;

  const loadAll = useCallback(async (targetSurveyId: string) => {
    const seq = ++loadSeq.current;
    setLoading(true);
    setError(null);
    try {
      const [cfg, changes] = await Promise.all([
        getSurveyConfig(targetSurveyId),
        fetchFormChanges(targetSurveyId).catch(() => null),
      ]);
      if (currentSurveyId.current !== targetSurveyId || loadSeq.current !== seq) return;
      setConfig(cfg);
      setChangesData(changes);
    } catch (err) {
      if (currentSurveyId.current !== targetSurveyId || loadSeq.current !== seq) return;
      setError(err instanceof Error ? err.message : 'Failed to load form details.');
    } finally {
      if (currentSurveyId.current === targetSurveyId && loadSeq.current === seq) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    setError(null);
    setRefreshNotice(null);
    setRefreshing(false);
    setSavingLanguage(false);
    setCheckRunKey(0);
    if (!surveyId) return;
    void loadAll(surveyId);
  }, [surveyId, loadAll]);

  const koboTool = activeConfig?.config_data?.kobo_tool;
  const labelColumn = labelColumnOf(koboTool);
  const koboToolData: KoboToolData | null =
    koboTool && Array.isArray(koboTool.survey)
      ? {
          ...reconstructKoboToolData(koboTool.survey, koboTool.choices ?? [], labelColumn),
          has_audit: koboTool.has_audit,
        }
      : null;

  const languages = koboToolData ? formLabelColumns([...koboToolData.survey, ...koboToolData.choices]) : [];

  const handleRefreshForm = async () => {
    if (!surveyId || !activeConfig?.kobo_asset_id || refreshing) return;
    const targetSurveyId = activeConfig.survey_id;
    setRefreshing(true);
    setError(null);
    setRefreshNotice(null);
    try {
      const result = await syncFormAndHistory(targetSurveyId);
      if (currentSurveyId.current !== targetSurveyId) return;
      setChangesData(result);
      await loadAll(targetSurveyId);
      if (currentSurveyId.current !== targetSurveyId) return;
      setCheckRunKey((key) => key + 1);
      if (result.synced_count > 0) {
        setRefreshNotice(
          `Synced ${result.synced_count} form ${result.synced_count === 1 ? 'change' : 'changes'} from Kobo’s deployment history.`
        );
      } else if (result.form_updated) {
        setRefreshNotice('Form refreshed from Kobo.');
      } else {
        setRefreshNotice('Form and deployment history are up to date.');
      }
    } catch (err) {
      if (currentSurveyId.current === targetSurveyId) {
        setError(err instanceof Error ? err.message : 'Could not refresh the form from Kobo.');
      }
    } finally {
      if (currentSurveyId.current === targetSurveyId) {
        setRefreshing(false);
      }
    }
  };

  const handleLanguageChange = async (column: string) => {
    if (!surveyId || !activeConfig || !canEdit || savingLanguage) return;
    const targetSurveyId = activeConfig.survey_id;
    setSavingLanguage(true);
    setError(null);
    try {
      const latest = await getSurveyConfig(targetSurveyId);
      const existing = latest.config_data || {};
      const existingTool = existing.kobo_tool;
      if (!existingTool) return;
      await updateSurvey(targetSurveyId, {
        config_data: {
          ...existing,
          kobo_tool: {
            ...existingTool,
            label_column_survey: column,
            label_column_choices: column,
          },
        },
      });
      if (currentSurveyId.current === targetSurveyId) {
        await loadAll(targetSurveyId);
      }
    } catch (err) {
      if (currentSurveyId.current === targetSurveyId) {
        setError(err instanceof Error ? err.message : 'Could not save label language.');
      }
    } finally {
      if (currentSurveyId.current === targetSurveyId) {
        setSavingLanguage(false);
      }
    }
  };

  const handleAcknowledgeAll = async () => {
    if (!surveyId || !canSync) return;
    const targetSurveyId = surveyId;
    try {
      await acknowledgeFormChanges(targetSurveyId);
      if (currentSurveyId.current === targetSurveyId) {
        await loadAll(targetSurveyId);
      }
    } catch {
      // Ignore transient failure.
    }
  };

  if (loading && !activeConfig) {
    return (
      <div className="flex h-full items-center justify-center">
        <Spinner size="md" />
      </div>
    );
  }

  const unackCount = activeChanges?.unacknowledged_count ?? 0;

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Form"
        description={
          koboToolData
            ? `${koboToolData.variableMap.size} variables${
                activeChanges?.current_version_id
                  ? ` · Kobo version ${activeChanges.current_version_id.slice(0, 8)}`
                  : ''
              }${languages.length > 1 ? ` · ${languages.length} languages` : ''}`
            : 'No Kobo form loaded yet'
        }
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {languages.length > 1 && canEdit && (
              <label className="inline-flex items-center gap-1.5 text-xs text-gray-500 dark:text-gray-400">
                <span className="hidden sm:inline">Language</span>
                <select
                  aria-label="Label language"
                  value={labelColumn}
                  disabled={savingLanguage}
                  onChange={(e) => void handleLanguageChange(e.target.value)}
                  className="h-8 rounded-md border border-gray-300 bg-white px-2.5 text-xs font-medium text-gray-800 shadow-xs focus:outline-none focus:ring-2 focus:ring-indigo-500 disabled:opacity-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200"
                >
                  {languages.map((column) => (
                    <option key={column} value={column}>
                      {column.replace('label::', '')}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {canSync && activeConfig?.kobo_asset_id && (
              <button
                type="button"
                onClick={handleRefreshForm}
                disabled={refreshing}
                className="inline-flex h-8 items-center gap-1.5 rounded-md border border-gray-300 bg-white px-3 text-sm font-medium text-gray-800 shadow-xs hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200 dark:hover:bg-gray-800"
              >
                {refreshing ? <Spinner size="sm" className="text-current" /> : <RefreshIcon className="h-3.5 w-3.5" />}
                <span>{refreshing ? 'Syncing from Kobo…' : 'Refresh form'}</span>
              </button>
            )}
          </div>
        }
      />

      <div className="flex-1 overflow-y-auto p-4 text-gray-700 md:p-6 dark:text-gray-300">
        <div className="mx-auto max-w-screen-2xl space-y-5">
          {error && (
            <Banner tone="error" onDismiss={() => setError(null)}>
              <p>{error}</p>
            </Banner>
          )}
          {refreshNotice && (
            <Banner tone="success" onDismiss={() => setRefreshNotice(null)}>
              <p>{refreshNotice}</p>
            </Banner>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3">
            <div
              role="group"
              aria-label="Form view"
              className="inline-flex max-w-full gap-0.5 overflow-x-auto rounded-lg bg-gray-100 p-0.5 dark:bg-gray-900"
            >
              {FORM_TABS.map((t) => (
                <SubTabButton<FormTab> key={t.id} tabId={t.id} activeTab={tab} onClick={setTab}>
                  <span>{t.label}</span>
                  {t.id === 'changes' && unackCount > 0 && (
                    <span className="ml-1.5 rounded bg-amber-100 px-1.5 py-px text-xs font-semibold text-amber-800 dark:bg-amber-900/40 dark:text-amber-200">
                      {unackCount}
                    </span>
                  )}
                </SubTabButton>
              ))}
            </div>
            {tab === 'changes' && unackCount > 0 && canSync && (
              <button type="button" onClick={handleAcknowledgeAll} className={`text-sm ${link}`}>
                Mark all reviewed
              </button>
            )}
          </div>

          {tab === 'questions' && (
            <section aria-label="Questionnaire">
              <FormQuestionnaireView
                survey={koboToolData?.survey ?? []}
                choices={koboToolData?.choices ?? []}
                labelColumn={labelColumn}
              />
            </section>
          )}

          {tab === 'changes' && (
            <section aria-label="Form changes" className="space-y-4">
              {!activeChanges || activeChanges.changes.length === 0 ? (
                <div className="mx-auto max-w-xl py-16 text-center">
                  <h2 className="mb-1 text-sm font-medium text-gray-900 dark:text-white">
                    No form changes recorded yet
                  </h2>
                  <p className="text-sm text-gray-500 dark:text-gray-400">
                    Every Kobo pull syncs deployed form versions and logs added, removed, or edited questions here,
                    along with any active checks they affect.
                  </p>
                  {canSync && activeConfig?.kobo_asset_id && (
                    <button
                      type="button"
                      onClick={handleRefreshForm}
                      disabled={refreshing}
                      className="mt-4 inline-flex h-8 items-center gap-1.5 rounded-md border border-gray-300 bg-white px-3 text-sm font-medium text-gray-800 shadow-xs hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200 dark:hover:bg-gray-800"
                    >
                      {refreshing ? (
                        <Spinner size="sm" className="text-current" />
                      ) : (
                        <RefreshIcon className="h-3.5 w-3.5" />
                      )}
                      <span>{refreshing ? 'Syncing from Kobo…' : 'Sync version history from Kobo'}</span>
                    </button>
                  )}
                </div>
              ) : (
                activeChanges.changes.map((entry, index) => (
                  <ChangeCard
                    key={entry.change_id}
                    entry={entry}
                    defaultOpen={index === 0}
                    onOpenChecks={() => navigate({ view: 'settings', tab: 'quality' })}
                  />
                ))
              )}
            </section>
          )}

          {tab === 'pretest' && surveyId && (
            <section aria-label="Pre-test">
              <PretestPanel
                key={surveyId}
                surveyId={surveyId}
                canEdit={canSync}
                labelColumn={labelColumn}
                copyOf={copy ? (surveys.some((survey) => survey.survey_id === copy.of) ? copy.of : null) : undefined}
              />
            </section>
          )}

          {tab === 'check' && surveyId && (
            <section aria-label="Form check">
              <FormLintPanel
                key={surveyId}
                surveyId={surveyId}
                canEdit={canEdit}
                labelColumn={labelColumn}
                autoRunKey={checkRunKey}
              />
            </section>
          )}
        </div>
      </div>
    </div>
  );
};

export default FormPage;
