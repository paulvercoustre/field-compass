import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { KoboToolData } from '../../types';
import { useUnsavedChanges } from '../../contexts/UnsavedChangesContext';
import { CheckPreview, CheckReport, previewCheck, refusalReport, validateCheck } from '../../services/checksApi';
import { ConditionTree, emptyTree, formulaTree, treeFormula } from '../../utils/checkFormula';
import { CheckDraft } from '../../utils/customChecks';
import { Spinner } from '../Spinner';
import ConditionBuilder from './ConditionBuilder';
import FormulaEditor from './FormulaEditor';
import { indexForm } from './formQuestions';

interface CheckEditorProps {
  surveyId: string;
  koboToolData: KoboToolData;
  /** The check being edited, or what AI wrote for a new one; null starts empty. */
  initial: CheckDraft | null;
  isEdit: boolean;
  /** Warnings the AI's check came with. */
  initialWarnings?: string[];
  onSave: (draft: CheckDraft) => Promise<void>;
  onCancel: () => void;
}

type Mode = 'conditions' | 'formula';

const inputClass =
  'w-full rounded-md border border-gray-300 bg-white px-3 py-2 text-sm text-gray-900 shadow-xs placeholder-gray-400 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 dark:border-gray-700 dark:bg-gray-900 dark:text-white';
const labelClass = 'mb-1 block text-sm font-medium text-gray-700 dark:text-gray-300';

const showValue = (value: unknown): string => {
  if (value === null || value === undefined || value === '') return '—';
  if (Array.isArray(value)) return value.map(showValue).join(', ');
  return String(value);
};

/**
 * Writing one check: when it flags (as conditions, or as a formula), what
 * the reviewer reads, and a test on the survey's submissions before saving.
 * What the form says is wrong shows as you type.
 */
const CheckEditor: React.FC<CheckEditorProps> = ({
  surveyId,
  koboToolData,
  initial,
  isEdit,
  initialWarnings = [],
  onSave,
  onCancel,
}) => {
  const form = useMemo(() => indexForm(koboToolData), [koboToolData]);
  const lookupFor = useCallback(
    (roster: string | null) => (qName: string) => {
      const q = form.byName.get(qName);
      if (!q || (q.repeat !== null && q.repeat !== roster)) return null;
      return { kind: q.kind, choices: q.choices.length > 0 ? q.choices.map((c) => c.name) : undefined };
    },
    [form]
  );
  const startingTree = useMemo(
    () => (initial?.formula ? formulaTree(initial.formula, lookupFor(initial?.rosterName ?? null)) : emptyTree()),
    [initial, lookupFor]
  );

  const [name, setName] = useState(initial?.name ?? '');
  const [message, setMessage] = useState(initial?.message ?? '');
  const [rosterName, setRosterName] = useState<string | null>(initial?.rosterName ?? null);
  const [mode, setMode] = useState<Mode>(startingTree ? 'conditions' : 'formula');
  const [tree, setTree] = useState<ConditionTree>(startingTree ?? emptyTree());
  const [formula, setFormula] = useState(initial?.formula ?? '');
  const [report, setReport] = useState<CheckReport | null>(null);
  const [checking, setChecking] = useState(false);
  const [preview, setPreview] = useState<CheckPreview | null>(null);
  const [testing, setTesting] = useState(false);
  const [testError, setTestError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const testReqId = useRef(0);

  const current = mode === 'conditions' ? treeFormula(tree, form.kindOf) : formula.trim();
  const questionLookup = useMemo(() => lookupFor(rosterName), [lookupFor, rosterName]);
  const questions = useMemo(
    () => form.questions.filter((q) => q.repeat === null || q.repeat === rosterName),
    [form, rosterName]
  );

  // Another section, or another page, would close the editor.
  const opened = useRef({ name, message, rosterName, current });
  useUnsavedChanges(
    name !== opened.current.name ||
      message !== opened.current.message ||
      rosterName !== opened.current.rosterName ||
      current !== opened.current.current,
    'section'
  );

  // What the form says about the formula, a moment after typing stops.
  useEffect(() => {
    testReqId.current += 1;
    setTesting(false);
    setPreview(null);
    setTestError(null);
    if (!current) {
      setChecking(false);
      setReport(null);
      return;
    }
    let stale = false;
    setChecking(true);
    const timer = setTimeout(() => {
      validateCheck(surveyId, { formula: current, message, roster_name: rosterName })
        .then((next) => !stale && setReport(next))
        .catch(() => !stale && setReport(null))
        .finally(() => !stale && setChecking(false));
    }, 400);
    return () => {
      stale = true;
      clearTimeout(timer);
    };
  }, [surveyId, current, message, rosterName]);

  const switchTo = (next: Mode) => {
    if (next === mode) return;
    if (next === 'formula') {
      setFormula(treeFormula(tree, form.kindOf));
    } else {
      const parsed = current ? formulaTree(current, questionLookup) : emptyTree();
      if (!parsed) return;
      setTree(parsed);
    }
    setMode(next);
  };
  const fitsConditions = mode === 'conditions' || !current || formulaTree(current, questionLookup) !== null;

  const errors = report?.errors ?? [];
  const warnings = report ? report.warnings.map((w) => w.message) : initialWarnings;
  const canSave = !!name.trim() && !!current && errors.length === 0 && !saving;

  const runTest = async () => {
    const reqId = ++testReqId.current;
    setTesting(true);
    setTestError(null);
    try {
      const result = await previewCheck(surveyId, { formula: current, message, roster_name: rosterName });
      if (testReqId.current !== reqId) return;
      setPreview(result);
      setReport(result.report);
    } catch (err) {
      if (testReqId.current !== reqId) return;
      setTestError(err instanceof Error ? err.message : 'Could not test the check');
    } finally {
      if (testReqId.current === reqId) setTesting(false);
    }
  };

  const save = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!canSave) return;
    setSaving(true);
    try {
      await onSave({ name: name.trim(), message: message.trim(), formula: current, rosterName });
    } catch (err) {
      const refused = refusalReport(err);
      if (refused) setReport(refused);
    } finally {
      setSaving(false);
    }
  };

  const insertAnswer = (question: string) =>
    setMessage((text) => `${text}${text && !text.endsWith(' ') ? ' ' : ''}\${${question}}`);

  return (
    <form onSubmit={save} className="space-y-4">
      <div>
        <label htmlFor="check-name" className={labelClass}>
          Name <span className="text-red-600 dark:text-red-400">*</span>
        </label>
        <input
          id="check-name"
          type="text"
          maxLength={255}
          value={name}
          placeholder="e.g. Processor that doesn't distil"
          onChange={(e) => setName(e.target.value)}
          className={inputClass}
        />
      </div>

      <div>
        <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
          <span className={labelClass.replace('mb-1 block', '')}>Flag when</span>
          <div className="flex rounded-md bg-gray-100 p-0.5 dark:bg-gray-800" role="group" aria-label="Write it as">
            {(['conditions', 'formula'] as const).map((option) => (
              <button
                key={option}
                type="button"
                aria-pressed={mode === option}
                disabled={option === 'conditions' && !fitsConditions}
                title={
                  option === 'conditions' && !fitsConditions
                    ? 'This formula has arithmetic or functions that conditions can’t show'
                    : undefined
                }
                onClick={() => switchTo(option)}
                className={`rounded px-2.5 py-1 text-xs font-medium disabled:cursor-not-allowed disabled:opacity-40 ${
                  mode === option
                    ? 'bg-white text-gray-900 shadow-xs dark:bg-gray-700 dark:text-white'
                    : 'text-gray-500 hover:text-gray-900 dark:text-gray-400 dark:hover:text-white'
                }`}
              >
                {option === 'conditions' ? 'Conditions' : 'Formula'}
              </button>
            ))}
          </div>
        </div>
        {mode === 'conditions' ? (
          <>
            <ConditionBuilder tree={tree} form={form} questions={questions} onChange={setTree} />
            {current && (
              <code className="mt-2 block font-mono [overflow-wrap:anywhere] text-xs text-gray-500 dark:text-gray-400">
                {current}
              </code>
            )}
          </>
        ) : (
          <FormulaEditor
            value={formula}
            onChange={setFormula}
            form={form}
            invalid={errors.some((e) => e.where === 'formula')}
          />
        )}
      </div>

      {(form.repeats.length > 0 || rosterName !== null) && (
        <div>
          <label htmlFor="check-repeat" className={labelClass}>
            Check each entry of a repeat
          </label>
          <select
            id="check-repeat"
            value={rosterName ?? ''}
            onChange={(e) => {
              const nextRoster = e.target.value || null;
              if (mode === 'conditions' && current && formulaTree(current, lookupFor(nextRoster)) === null) {
                setFormula(current);
                setMode('formula');
              }
              setRosterName(nextRoster);
            }}
            className={`${inputClass} sm:w-72`}
          >
            <option value="">No: once per submission</option>
            {form.repeats.map((repeat) => (
              <option key={repeat} value={repeat}>
                Each {repeat} entry
              </option>
            ))}
            {rosterName && !form.repeats.includes(rosterName) && (
              <option value={rosterName}>Each {rosterName} entry (not in form)</option>
            )}
          </select>
        </div>
      )}

      <div>
        <div className="mb-1 flex flex-wrap items-end justify-between gap-2">
          <label htmlFor="check-message" className={labelClass.replace('mb-1 ', '')}>
            Message for reviewers
          </label>
          {report && report.references.length > 0 && (
            <select
              aria-label="Show an answer in the message"
              value=""
              onChange={(e) => e.target.value && insertAnswer(e.target.value)}
              className="h-7 rounded-md border border-gray-300 bg-white px-2 text-xs text-gray-700 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200"
            >
              <option value="">+ Show an answer…</option>
              {report.references.map((ref) => (
                <option key={ref} value={ref}>
                  {ref}
                </option>
              ))}
            </select>
          )}
        </div>
        <input
          id="check-message"
          type="text"
          maxLength={1000}
          value={message}
          placeholder="e.g. Sampled as a processor but does: ${activities}"
          onChange={(e) => setMessage(e.target.value)}
          className={inputClass}
        />
        <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
          <code className="font-mono">{'${question}'}</code> shows an answer;{' '}
          <code className="font-mono">{'{${a} * ${b}}'}</code> shows a computed value.
        </p>
      </div>

      {(errors.length > 0 || warnings.length > 0) && (
        <ul className="space-y-1 text-sm" aria-live="polite">
          {errors.map((problem) => (
            <li key={`e-${problem.message}`} className="flex gap-2 text-red-700 dark:text-red-400">
              <span aria-hidden="true">✕</span>
              <span>{problem.message}</span>
            </li>
          ))}
          {warnings.map((warning) => (
            <li key={`w-${warning}`} className="flex gap-2 text-amber-700 dark:text-amber-400">
              <span aria-hidden="true">!</span>
              <span>{warning}</span>
            </li>
          ))}
        </ul>
      )}

      {preview && <PreviewResult preview={preview} hasMessage={!!message.trim()} />}
      {testError && <p className="text-sm text-red-700 dark:text-red-400">{testError}</p>}

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-gray-100 pt-4 dark:border-gray-800">
        <button
          type="button"
          onClick={runTest}
          disabled={!current || errors.length > 0 || testing}
          className="inline-flex h-8 items-center gap-1.5 rounded-md border border-gray-300 bg-white px-3 text-sm font-medium text-gray-900 shadow-xs hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 dark:hover:bg-gray-800"
        >
          {testing && <Spinner size="sm" className="text-current" />}
          {testing ? 'Testing…' : 'Test on my data'}
        </button>
        <div className="flex items-center gap-2">
          {checking && <span className="text-xs text-gray-400">Checking…</span>}
          <button
            type="button"
            onClick={onCancel}
            className="h-8 rounded-md border border-gray-300 bg-white px-3 text-sm font-medium text-gray-900 shadow-xs hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 dark:hover:bg-gray-800"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={!canSave}
            className="h-8 rounded-md bg-indigo-600 px-3 text-sm font-medium text-white shadow-xs hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {saving ? 'Saving…' : isEdit ? 'Save changes' : 'Save check'}
          </button>
        </div>
      </div>
    </form>
  );
};

/** `hasMessage`: one is written. Without it, each row would only repeat a stand-in. */
const PreviewResult: React.FC<{ preview: CheckPreview; hasMessage: boolean }> = ({ preview, hasMessage }) => {
  if (!preview.report.ok) return null;
  const share = preview.submissions ? Math.round((preview.flagged / preview.submissions) * 100) : 0;
  const columns = preview.examples.length ? Object.keys(preview.examples[0].values) : [];
  return (
    <div
      className="rounded-lg border border-gray-200 bg-white p-3 dark:border-gray-800 dark:bg-gray-900"
      aria-live="polite"
    >
      <p className="text-sm text-gray-900 dark:text-white">
        {preview.submissions === 0 ? (
          'No submissions to test on yet.'
        ) : (
          <>
            Flags <strong>{preview.flagged}</strong> of {preview.submissions.toLocaleString()} submissions ({share}%)
            {preview.flags > preview.flagged && ` · ${preview.flags} entries`}
            {preview.could_not_tell > 0 && ` · ${preview.could_not_tell} couldn't be judged (answers missing)`}
            {preview.errors > 0 && ` · ${preview.errors} failed`}
            {preview.truncated && ' · tested on the latest 20,000'}
          </>
        )}
      </p>
      {preview.error && <p className="mt-1 text-xs text-red-700 dark:text-red-400">{preview.error}</p>}
      {share >= 30 && preview.submissions >= 10 && (
        <p className="mt-1 text-xs text-amber-700 dark:text-amber-400">
          Many flags: make sure the formula describes the problem, not the normal case.
        </p>
      )}
      {preview.examples.length > 0 && (
        <div className="mt-2 overflow-x-auto">
          <table className="min-w-full text-left text-xs">
            <thead className="text-gray-500 dark:text-gray-400">
              <tr>
                <th className="py-1 pr-3 font-medium">Submission</th>
                {hasMessage && <th className="py-1 pr-3 font-medium">Message</th>}
                {columns.map((column) => (
                  <th key={column} className="py-1 pr-3 font-mono font-medium">
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="text-gray-800 dark:text-gray-200">
              {preview.examples.map((example) => (
                <tr key={example.submission_id} className="border-t border-gray-100 dark:border-gray-800">
                  <td className="py-1 pr-3 tabular-nums">{example.submission_id}</td>
                  {hasMessage && <td className="py-1 pr-3">{example.message}</td>}
                  {columns.map((column) => (
                    <td key={column} className="py-1 pr-3">
                      {showValue(example.values[column])}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};

export default CheckEditor;
