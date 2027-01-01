import React, { useEffect, useMemo, useRef, useState } from 'react';
import { KoboToolData } from '../../types';
import { GeneratedCheck, generateRuleFromNaturalLanguage } from '../../services/aiApi';
import { CheckDraft, CheckSource, CustomCheck, SOURCE_LABELS } from '../../utils/customChecks';
import CheckEditor from './CheckEditor';
import AISuggestedRules from './AISuggestedRules';
import AssistantPanel from './AssistantPanel';
import ErrorMessage from '../ui/ErrorMessage';
import { Spinner } from '../Spinner';
import { SparkleIcon } from '../ui/icons';
import { AssistantLogos } from '../ui/AssistantLogo';

interface CustomChecksProps {
  surveyId: string;
  surveyName: string;
  checks: CustomCheck[];
  isLoading: boolean;
  canEdit: boolean;
  /** The owner lets people's own assistants (Claude, ChatGPT) read this survey. */
  assistantAllowed: boolean;
  /** The survey's form; adding or editing a check needs its questions. */
  koboToolData: KoboToolData | null;
  /** Creates a check when `checkId` is null, otherwise updates that one. Throws on failure. */
  onSave: (draft: CheckDraft, checkId: string | null, source?: CheckSource) => Promise<void>;
  onSetActive: (checkId: string, isActive: boolean) => Promise<void>;
  onDelete: (checkId: string) => Promise<void>;
  onAddMany: (drafts: CheckDraft[], source: CheckSource) => Promise<void>;
  /** A panel asked for from elsewhere on the page (the suggested checks): opened, and scrolled to. */
  panelRequest?: CustomChecksPanelRequest | null;
}

type Panel = 'none' | 'compose' | 'suggest' | 'assistant';

/** "Describe a check" or "Use Claude or ChatGPT", asked for at a moment (so asking twice opens it twice). */
export interface CustomChecksPanelRequest {
  panel: 'compose' | 'assistant';
  at: number;
}
type Filter = 'all' | CheckSource;

const describeAiError = (message: string): string => {
  if (message.includes('Not authenticated')) {
    return 'Your session has expired. Refresh the page and sign in again.';
  }
  if (message.includes('AI service is not available')) {
    return 'AI is not set up for this survey. Add a provider in Account settings → AI integration.';
  }
  return message;
};

const draftOf = (check: GeneratedCheck): CheckDraft => ({
  name: check.name,
  message: check.message,
  formula: check.formula,
  rosterName: check.roster_name,
});

const secondaryButton =
  'inline-flex h-8 items-center gap-1.5 rounded-md border border-gray-300 bg-white px-3 text-sm font-medium text-gray-900 shadow-xs hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 dark:hover:bg-gray-800';
const ghostButton =
  'inline-flex h-7 items-center rounded-md px-2 text-sm font-medium text-gray-600 hover:bg-gray-100 hover:text-gray-900 disabled:opacity-50 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-white';

const BADGE: Record<CheckSource, string> = {
  manual: 'bg-gray-100 text-gray-700 dark:bg-gray-800 dark:text-gray-300',
  ai: 'bg-violet-50 text-violet-700 dark:bg-violet-950 dark:text-violet-300',
  assistant: 'bg-sky-50 text-sky-700 dark:bg-sky-950 dark:text-sky-300',
  linter: 'bg-amber-50 text-amber-800 dark:bg-amber-950 dark:text-amber-300',
};

/** On or off, sent straight away. */
const ActiveSwitch: React.FC<{ check: CustomCheck; disabled: boolean; onChange: (on: boolean) => void }> = ({
  check,
  disabled,
  onChange,
}) => (
  <button
    type="button"
    role="switch"
    aria-checked={check.isActive}
    aria-label={`${check.name} is ${check.isActive ? 'on' : 'off'}`}
    disabled={disabled}
    onClick={() => onChange(!check.isActive)}
    className={`relative inline-flex h-5 w-9 flex-shrink-0 items-center rounded-full transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
      check.isActive ? 'bg-indigo-600' : 'bg-gray-300 dark:bg-gray-700'
    }`}
  >
    <span
      className={`inline-block h-4 w-4 transform rounded-full bg-white shadow transition-transform ${
        check.isActive ? 'translate-x-4' : 'translate-x-0.5'
      }`}
    />
  </button>
);

/**
 * The custom checks of a survey: the list comes first, and adding, editing
 * and AI help open only when asked for, next to what they change.
 */
const CustomChecks: React.FC<CustomChecksProps> = ({
  surveyId,
  surveyName,
  checks,
  isLoading,
  canEdit,
  assistantAllowed,
  koboToolData,
  onSave,
  onSetActive,
  onDelete,
  onAddMany,
  panelRequest = null,
}) => {
  const [openedPanel, setPanel] = useState<Panel>('none');
  const sectionRef = useRef<HTMLElement>(null);
  // Switched off for this survey while open: the invitation goes.
  const panel: Panel = openedPanel === 'assistant' && !assistantAllowed ? 'none' : openedPanel;
  const [editingId, setEditingId] = useState<string | null>(null);
  const [confirmingDeleteId, setConfirmingDeleteId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>('all');

  // "Describe it" state for the composer
  const [prompt, setPrompt] = useState('');
  const [seed, setSeed] = useState<GeneratedCheck | null>(null);
  const [seedRevision, setSeedRevision] = useState(0);
  const [isGenerating, setIsGenerating] = useState(false);
  const [aiError, setAiError] = useState<string | null>(null);
  const aiReqId = useRef(0);

  const canCompose = canEdit && !!koboToolData;
  const sources = useMemo(() => [...new Set(checks.map((c) => c.source))], [checks]);
  const effectiveFilter: Filter = filter === 'all' || sources.includes(filter) ? filter : 'all';
  const shown = effectiveFilter === 'all' ? checks : checks.filter((c) => c.source === effectiveFilter);

  const closePanel = () => {
    aiReqId.current += 1;
    setIsGenerating(false);
    setPanel('none');
    setPrompt('');
    setSeed(null);
    setAiError(null);
  };

  const openPanel = (next: Panel) => {
    aiReqId.current += 1;
    setIsGenerating(false);
    setEditingId(null);
    setSeed(null);
    setAiError(null);
    setPanel(next);
  };

  useEffect(() => {
    if (!panelRequest || !canEdit) return;
    openPanel(panelRequest.panel);
    sectionRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'start' });
    // Only a new request opens a panel, not a re-render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [panelRequest]);

  const handleFillWithAI = async () => {
    if (!prompt.trim()) return;
    const reqId = ++aiReqId.current;
    setIsGenerating(true);
    setAiError(null);
    try {
      const next = await generateRuleFromNaturalLanguage(surveyId, prompt);
      if (aiReqId.current !== reqId) return;
      setSeed(next);
      setSeedRevision((n) => n + 1);
    } catch (err) {
      if (aiReqId.current !== reqId) return;
      setAiError(describeAiError(err instanceof Error ? err.message : 'Could not write the check'));
    } finally {
      if (aiReqId.current === reqId) setIsGenerating(false);
    }
  };

  const handleCreate = async (draft: CheckDraft) => {
    await onSave(draft, null, seed ? 'ai' : 'manual');
    closePanel();
  };

  const handleUpdate = async (draft: CheckDraft) => {
    if (!editingId) return;
    await onSave(draft, editingId);
    setEditingId(null);
  };

  const handleDelete = async (checkId: string) => {
    setDeletingId(checkId);
    try {
      await onDelete(checkId);
    } finally {
      setDeletingId(null);
      setConfirmingDeleteId(null);
    }
  };

  return (
    <section
      ref={sectionRef}
      className="scroll-mt-4 rounded-xl border border-gray-200 bg-white p-5 shadow-card dark:border-gray-800 dark:bg-gray-900"
    >
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-base font-semibold tracking-tight text-gray-900 dark:text-white">Custom checks</h2>
          {canEdit && !koboToolData && (
            <p className="mt-0.5 text-sm text-gray-500 dark:text-gray-400">
              Load the Kobo form (General → Kobo form) to add checks.
            </p>
          )}
          {checks.length > 0 && (
            <p className="mt-0.5 text-sm text-gray-500 dark:text-gray-400">
              New and changed checks run on your submissions within seconds.
            </p>
          )}
        </div>
        {canEdit && panel === 'none' && (
          <div className="flex flex-wrap items-center gap-1">
            {assistantAllowed && (
              <button
                type="button"
                onClick={() => openPanel('assistant')}
                disabled={!canCompose}
                className={`${ghostButton} gap-1.5`}
              >
                <AssistantLogos />
                Use Claude, ChatGPT or Gemini
              </button>
            )}
            <button
              type="button"
              onClick={() => openPanel('suggest')}
              disabled={!canCompose}
              className={`${ghostButton} gap-1.5`}
            >
              <SparkleIcon className="h-3.5 w-3.5" />
              Suggest from form
            </button>
            <button
              type="button"
              onClick={() => openPanel('compose')}
              disabled={!canCompose}
              className={secondaryButton}
            >
              <span aria-hidden="true">+</span> Add check
            </button>
          </div>
        )}
      </div>

      {panel === 'compose' && koboToolData && (
        <div className="mb-4 rounded-lg border border-gray-200 bg-gray-50/60 p-4 dark:border-gray-800 dark:bg-gray-950/40">
          <div className="mb-4 flex flex-col gap-2 sm:flex-row">
            <input
              type="text"
              maxLength={1000}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  handleFillWithAI();
                }
              }}
              placeholder="Describe the check, e.g. flag traders who don't sell abroad but say they export"
              aria-label="Describe the check"
              disabled={isGenerating}
              className="h-9 min-w-0 flex-1 rounded-md border border-gray-300 bg-white px-3 text-sm text-gray-900 shadow-xs placeholder-gray-400 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 dark:border-gray-700 dark:bg-gray-900 dark:text-white"
            />
            <button
              type="button"
              onClick={handleFillWithAI}
              disabled={!prompt.trim() || isGenerating}
              className={`${secondaryButton} h-9 justify-center`}
            >
              {isGenerating ? <Spinner size="sm" className="text-current" /> : <SparkleIcon className="h-3.5 w-3.5" />}
              {isGenerating ? 'Writing…' : 'Fill in with AI'}
            </button>
          </div>
          {aiError && <ErrorMessage error={aiError} autoHide={false} className="mb-4" />}

          <CheckEditor
            key={seed ? `seed-${seedRevision}` : 'new'}
            surveyId={surveyId}
            koboToolData={koboToolData}
            initial={seed ? draftOf(seed) : null}
            initialWarnings={seed?.warnings}
            isEdit={false}
            onCancel={closePanel}
            onSave={handleCreate}
          />
        </div>
      )}

      {panel === 'suggest' && (
        <div className="mb-4 rounded-lg border border-gray-200 bg-gray-50/60 p-4 dark:border-gray-800 dark:bg-gray-950/40">
          <p className="mb-3 text-sm font-medium text-gray-900 dark:text-white">Suggested from your form</p>
          <AISuggestedRules
            surveyId={surveyId}
            autoStart
            onRulesAdded={(suggested) => onAddMany(suggested.map(draftOf), 'ai')}
            onClose={closePanel}
          />
        </div>
      )}

      {panel === 'assistant' && (
        <div className="mb-4 rounded-lg border border-gray-200 bg-gray-50/60 p-4 dark:border-gray-800 dark:bg-gray-950/40">
          <AssistantPanel surveyId={surveyId} surveyName={surveyName} onClose={closePanel} />
        </div>
      )}

      {sources.length > 1 && (
        <div className="mb-2 flex flex-wrap gap-1" role="group" aria-label="Show checks from">
          {(['all', ...sources] as Filter[]).map((option) => (
            <button
              key={option}
              type="button"
              aria-pressed={effectiveFilter === option}
              onClick={() => setFilter(option)}
              className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${
                effectiveFilter === option
                  ? 'bg-gray-900 text-white dark:bg-white dark:text-gray-900'
                  : 'text-gray-600 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-800'
              }`}
            >
              {option === 'all'
                ? `All (${checks.length})`
                : `${SOURCE_LABELS[option]} (${checks.filter((c) => c.source === option).length})`}
            </button>
          ))}
        </div>
      )}

      {isLoading && checks.length === 0 ? (
        <div className="flex justify-center py-6">
          <Spinner />
        </div>
      ) : checks.length === 0 ? (
        panel === 'none' && <p className="text-sm text-gray-500 dark:text-gray-400">No custom checks yet.</p>
      ) : (
        <ul className="divide-y divide-gray-100 rounded-lg border border-gray-200 dark:divide-gray-800 dark:border-gray-800">
          {shown.map((check) =>
            editingId === check.id && koboToolData ? (
              <li key={check.id} className="bg-gray-50/60 p-4 dark:bg-gray-950/40">
                <CheckEditor
                  surveyId={surveyId}
                  koboToolData={koboToolData}
                  initial={{
                    name: check.name,
                    message: check.message,
                    formula: check.formula ?? '',
                    rosterName: check.rosterName,
                  }}
                  isEdit
                  onCancel={() => setEditingId(null)}
                  onSave={handleUpdate}
                />
              </li>
            ) : (
              <li
                key={check.id}
                className={`flex flex-wrap items-start justify-between gap-x-4 gap-y-2 px-4 py-3 ${
                  check.isActive ? '' : 'opacity-60'
                }`}
              >
                <div className="flex min-w-0 flex-1 basis-64 gap-3">
                  {canEdit && (
                    <ActiveSwitch check={check} disabled={false} onChange={(on) => onSetActive(check.id, on)} />
                  )}
                  <div className="min-w-0">
                    <p className="flex flex-wrap items-center gap-2 text-sm font-medium text-gray-900 dark:text-white">
                      {check.name}
                      <span className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${BADGE[check.source]}`}>
                        {SOURCE_LABELS[check.source]}
                      </span>
                      {!check.isActive && <span className="text-xs font-normal text-gray-500">Off</span>}
                    </p>
                    {check.message && <p className="text-sm text-gray-500 dark:text-gray-400">{check.message}</p>}
                    <code
                      className="mt-1 block font-mono [overflow-wrap:anywhere] text-xs text-gray-600 dark:text-gray-300"
                      title={check.isFormula ? undefined : 'An older rule'}
                    >
                      {check.formula ?? check.expression}
                    </code>
                    {check.rosterName && (
                      <p className="mt-0.5 text-xs text-gray-500 dark:text-gray-400">Each {check.rosterName} entry</p>
                    )}
                  </div>
                </div>
                {canEdit &&
                  (confirmingDeleteId === check.id ? (
                    <div className="flex flex-shrink-0 items-center gap-2">
                      <span className="text-sm text-gray-600 dark:text-gray-400">Delete this check?</span>
                      <button type="button" onClick={() => setConfirmingDeleteId(null)} className={ghostButton}>
                        Cancel
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDelete(check.id)}
                        disabled={deletingId === check.id}
                        className="inline-flex h-7 items-center rounded-md bg-red-600 px-2.5 text-sm font-medium text-white hover:bg-red-500 disabled:opacity-50"
                      >
                        {deletingId === check.id ? 'Deleting…' : 'Delete'}
                      </button>
                    </div>
                  ) : (
                    <div className="flex flex-shrink-0 items-center gap-1">
                      {!check.readOnly && (
                        <button
                          type="button"
                          onClick={() => {
                            closePanel();
                            setConfirmingDeleteId(null);
                            setEditingId(check.id);
                          }}
                          disabled={!koboToolData}
                          className={ghostButton}
                        >
                          Edit
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => setConfirmingDeleteId(check.id)}
                        className={`${ghostButton} hover:text-red-600 dark:hover:text-red-400`}
                      >
                        Delete
                      </button>
                    </div>
                  ))}
              </li>
            )
          )}
        </ul>
      )}
    </section>
  );
};

export default CustomChecks;
