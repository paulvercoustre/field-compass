import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useActivity } from '../../contexts/ActivityContext';
import { useUnsavedChanges } from '../../contexts/UnsavedChangesContext';
import { rerunAiChecks } from '../../services/progressApi';
import {
  Backlog,
  chooseAnswersIn,
  getAnswersIn,
  getOpenAnswers,
  OpenAnswerStep,
  OpenAnswers,
  OpenAnswersInput,
  OpenQuestion,
  saveOpenAnswers,
  STEPS,
} from '../../services/openAnswersApi';
import { estimateTranscription, sendTranscriptsToKobo, transcribeNow } from '../../services/transcriptionApi';
import { importKoboHistory, sendTranslationsToKobo, translateNow } from '../../services/translationApi';
import SurveyKeyPicker from '../ai/SurveyKeyPicker';
import Banner from '../ui/Banner';
import Button from '../ui/Button';
import ConfirmDialog from '../ui/ConfirmDialog';
import { ChevronDownIcon, MicIcon, TextLinesIcon } from '../ui/icons';
import { AnswersInDialog, ConsentDialog } from './OpenAnswersDialogs';

interface OpenAnswersTabProps {
  surveyId: string;
  /** Reloaded when the form is refreshed, so new questions appear. */
  formKey?: string | number;
}

type Draft = Omit<OpenAnswersInput, 'acknowledge'>;
type Redo = 'transcribe' | 'translate' | 'review' | null;

const count = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`;
const checkbox =
  'h-4 w-4 rounded border-gray-300 text-indigo-600 focus:ring-indigo-600 disabled:opacity-60 dark:border-gray-600 dark:bg-gray-700';
const STEP_NAME: Record<OpenAnswerStep, string> = {
  transcribe: 'Transcribe',
  translate: 'Translate',
  review: 'AI review',
};

const draftOf = (data: OpenAnswers): Draft => ({
  enabled: data.enabled,
  language: data.language,
  send_to_kobo: data.send_to_kobo,
  multiple_speakers: data.multiple_speakers,
  recording_language: data.recording_language,
  questions: data.questions.map(({ path, transcribe, translate, review }) => ({ path, transcribe, translate, review })),
});

/** What a question's answers go through when it is ticked: everything that applies to it. */
const fullSteps = (q: OpenQuestion) => ({ transcribe: q.kind === 'audio', translate: true, review: true });

const Switch: React.FC<{ on: boolean; label: string; disabled?: boolean; onChange: (on: boolean) => void }> = ({
  on,
  label,
  disabled,
  onChange,
}) => (
  <button
    type="button"
    role="switch"
    aria-checked={on}
    aria-label={label}
    disabled={disabled}
    onClick={() => onChange(!on)}
    className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors disabled:opacity-60 ${
      on ? 'bg-indigo-600' : 'bg-gray-300 dark:bg-gray-600'
    }`}
  >
    <span
      className={`inline-block h-5 w-5 transform rounded-full bg-white shadow transition-transform ${
        on ? 'translate-x-5' : 'translate-x-0.5'
      }`}
    />
  </button>
);

/** A step in a question's row: what its answers go through. */
const Chip: React.FC<{ children: React.ReactNode; off?: boolean }> = ({ children, off }) => (
  <span
    className={`inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ${
      off
        ? 'border border-dashed border-gray-300 text-gray-500 dark:border-gray-600 dark:text-gray-400'
        : 'border border-indigo-200 bg-indigo-50 text-indigo-800 dark:border-indigo-800 dark:bg-indigo-950 dark:text-indigo-200'
    }`}
  >
    {children}
  </span>
);

const Arrow = () => (
  <span aria-hidden="true" className="text-gray-400">
    →
  </span>
);

const Pipeline: React.FC<{ question: OpenQuestion; steps: Draft['questions'][number]; languageName: string }> = ({
  question,
  steps,
  languageName,
}) => {
  const parts: React.ReactNode[] = [
    <span key="src" className="text-xs text-gray-500 dark:text-gray-400">
      {question.kind === 'audio' ? 'Recording' : 'Typed answer'}
    </span>,
  ];
  if (question.kind === 'audio')
    parts.push(
      <Chip key="t" off={!steps.transcribe}>
        Transcript
      </Chip>
    );
  parts.push(
    <Chip key="l" off={!steps.translate}>
      {steps.translate ? languageName : 'Not translated'}
    </Chip>
  );
  parts.push(
    <Chip key="r" off={!steps.review}>
      {steps.review ? 'AI review' : 'Not reviewed'}
    </Chip>
  );
  return (
    <span className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
      {parts.flatMap((part, i) => (i ? [<Arrow key={`a${i}`} />, part] : [part]))}
    </span>
  );
};

const Meter: React.FC<{ name: string; used: number; limit: number; unit?: string }> = ({ name, used, limit, unit }) => (
  <div className="min-w-[9rem] flex-1">
    <div className="flex justify-between gap-2 text-xs">
      <span className="font-medium text-gray-800 dark:text-gray-200">{name}</span>
      <span className="tabular-nums text-gray-500 dark:text-gray-400">
        {Math.round(used).toLocaleString()} of {limit.toLocaleString()}
        {unit ? ` ${unit}` : ''}
      </span>
    </div>
    <div className="mt-1 h-1.5 rounded-full bg-gray-100 dark:bg-gray-800">
      <div
        className="h-1.5 rounded-full bg-indigo-500"
        style={{ width: `${limit ? Math.min(100, Math.round((100 * used) / limit)) : 0}%` }}
      />
    </div>
  </div>
);

/**
 * Survey settings › Open answers: the form's typed and recorded questions,
 * transcribed, translated into the language the team reads and reviewed by
 * AI, set up in one list. Changes reach the answers already in too: at once
 * when that fits the included usage, otherwise the owner chooses.
 */
const OpenAnswersTab: React.FC<OpenAnswersTabProps> = ({ surveyId, formKey }) => {
  const { trackRun, version } = useActivity();
  const [data, setData] = useState<OpenAnswers | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [configuring, setConfiguring] = useState(false);
  const [consent, setConsent] = useState(false);
  const [backlog, setBacklog] = useState<Backlog | null>(null);
  const [pendingSave, setPendingSave] = useState<{ draft: Draft; acknowledge: boolean } | null>(null);
  const [adjust, setAdjust] = useState(false);
  const [options, setOptions] = useState(false);
  const [menu, setMenu] = useState(false);
  const [redo, setRedo] = useState<Redo>(null);
  const [redoCount, setRedoCount] = useState<number | null>(null);
  const [includeKobo, setIncludeKobo] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    try {
      const next = await getOpenAnswers(surveyId);
      setData(next);
      setDraft(draftOf(next));
      setLoadError(null);
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : 'Could not load the settings.');
    }
  }, [surveyId]);

  useEffect(() => {
    setData(null);
    void load();
  }, [load, formKey]);

  // Counts follow the work under way, without losing what is being edited.
  useEffect(() => {
    if (!data) return;
    getOpenAnswers(surveyId)
      .then((next) => setData((prev) => (prev ? { ...next } : prev)))
      .catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [version]);

  useEffect(() => {
    if (!menu) return;
    const close = (event: MouseEvent | KeyboardEvent) => {
      if (event instanceof KeyboardEvent ? event.key === 'Escape' : !menuRef.current?.contains(event.target as Node)) {
        setMenu(false);
      }
    };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', close);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('keydown', close);
    };
  }, [menu]);

  const languageName = useMemo(() => {
    const code = draft?.language;
    return data?.languages.find((l) => l.code === code)?.name ?? code ?? 'English';
  }, [data, draft?.language]);

  const dirty = useMemo(
    () => !!data && !!draft && JSON.stringify(draftOf(data)) !== JSON.stringify(draft),
    [data, draft]
  );
  useUnsavedChanges(dirty && !!data?.can_edit, 'section');

  if (loadError) return <Banner tone="error">{loadError}</Banner>;
  if (!data || !draft) {
    return <p className="text-sm text-gray-500 dark:text-gray-400">Loading…</p>;
  }

  const editable = data.can_edit;
  const steps = (path: string) => draft.questions.find((q) => q.path === path)!;
  const usable = data.questions.filter((q) => !q.in_repeat);
  const recorded = usable.filter((q) => q.kind === 'audio').length;
  const typed = usable.length - recorded;
  const uses = (step: OpenAnswerStep) => draft.enabled && draft.questions.some((q) => q[step]);
  const savedUses = (step: OpenAnswerStep) => data.enabled && data.questions.some((q) => q[step]);

  const setQuestion = (path: string, change: Partial<Record<OpenAnswerStep, boolean>>) =>
    setDraft((prev) =>
      prev ? { ...prev, questions: prev.questions.map((q) => (q.path === path ? { ...q, ...change } : q)) } : prev
    );

  /** A recording is reviewed through its transcript: no transcript, no review. */
  const needsTranscript = (question: OpenQuestion, step: OpenAnswerStep) =>
    step === 'review' && question.kind === 'audio' && !steps(question.path).transcribe;

  const toggleQuestion = (question: OpenQuestion, on: boolean) =>
    setQuestion(question.path, on ? fullSteps(question) : { transcribe: false, translate: false, review: false });

  const fail = (err: unknown, fallback: string) => setError(err instanceof Error ? err.message : fallback);

  const save = async (next: Draft, acknowledge = false, answersIn?: 'all' | 'new_only') => {
    if (next.enabled && !data.acknowledged && !acknowledge) {
      setConsent(true);
      return;
    }
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const result = await saveOpenAnswers(surveyId, {
        ...next,
        acknowledge,
        ...(answersIn ? { answers_in: answersIn } : {}),
      });
      setConsent(false);
      if (result.asked && result.backlog) {
        setPendingSave({ draft: next, acknowledge });
        setBacklog(result.backlog);
        return;
      }
      setPendingSave(null);
      setBacklog(null);
      setConfiguring(false);
      setData(result.settings);
      setDraft(draftOf(result.settings));
      if (result.blocked) {
        setError(`Saved. ${result.blocked}`);
      } else if (result.run) {
        trackRun(result.run);
        setNotice('Saved. The answers already in are being done too: follow the progress in Activity.');
      } else if (answersIn === 'new_only') {
        setNotice('Saved. Only answers that come in from now on will be done. You can do the rest later, from More.');
      } else {
        setNotice(result.settings.enabled ? 'Saved. New answers are done as they come in.' : 'Saved.');
      }
    } catch (err) {
      // Closed, so the reason shows on the page.
      setConsent(false);
      fail(err, 'Could not save.');
    } finally {
      setSaving(false);
    }
  };

  const turn = (on: boolean) => {
    setError(null);
    if (!data.enabled && !on) {
      setDraft(draftOf(data));
      setConfiguring(false);
      return;
    }
    const next = {
      ...draft,
      enabled: on,
      questions: on ? turnedOnQuestions(draft, data) : draft.questions,
    };
    setDraft(next);
    if (on && !data.set_up) {
      setConfiguring(true);
    }
  };

  const chooseAnswers = async (choice: 'all' | 'new_only') => {
    if (pendingSave) {
      await save(pendingSave.draft, pendingSave.acknowledge, choice);
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const result = await chooseAnswersIn(surveyId, choice);
      setData(result.settings);
      setDraft(draftOf(result.settings));
      setBacklog(null);
      if (result.run) trackRun(result.run);
      setNotice(
        choice === 'all'
          ? 'The answers already in are being done: follow the progress in Activity.'
          : 'Only answers that come in from now on will be done. You can do the rest later, from More.'
      );
    } catch (err) {
      fail(err, 'Could not start.');
    } finally {
      setSaving(false);
    }
  };

  const askAnswersIn = async () => {
    setMenu(false);
    try {
      const next = await getAnswersIn(surveyId);
      if (next.any) setBacklog(next);
      else setNotice('Nothing is waiting: every answer already in is done.');
    } catch (err) {
      fail(err, 'Could not count the answers already in.');
    }
  };

  const openRedo = async (what: Redo) => {
    setMenu(false);
    setRedo(what);
    setRedoCount(null);
    setIncludeKobo(false);
    if (what === 'transcribe') {
      try {
        setRedoCount((await estimateTranscription(surveyId, 'all')).recordings);
      } catch {
        setRedoCount(null);
      }
    }
  };

  const runRedo = async () => {
    setSaving(true);
    setError(null);
    try {
      if (redo === 'transcribe') trackRun(await transcribeNow(surveyId, 'all'));
      if (redo === 'translate') trackRun(await translateNow(surveyId, 'all', { includeKobo }));
      if (redo === 'review') {
        const result = await rerunAiChecks(surveyId);
        if (result.run) trackRun(result.run);
        else setNotice('Every answer will be reviewed again at the next refresh from Kobo.');
      }
      setRedo(null);
    } catch (err) {
      fail(err, 'Could not start.');
    } finally {
      setSaving(false);
    }
  };

  const unsentTranscripts = data.transcription.counts.kobo.unsent;
  const unsentTranslations = data.translation.counts.kobo.unsent;
  const sendToKobo = async () => {
    setMenu(false);
    setError(null);
    try {
      if (unsentTranscripts) trackRun(await sendTranscriptsToKobo(surveyId));
      if (unsentTranslations) trackRun(await sendTranslationsToKobo(surveyId));
    } catch (err) {
      fail(err, 'Could not send to Kobo.');
    }
  };

  const readHistory = async () => {
    setMenu(false);
    try {
      trackRun(await importKoboHistory(surveyId));
      setNotice('Reading earlier versions from Kobo: follow the progress in Activity.');
    } catch (err) {
      fail(err, 'Could not start the import.');
    }
  };

  const heldBack = Object.keys(data.new_only_since).length > 0;
  const menuItems: Array<{ label: string; onClick: () => void; show: boolean }> = [
    { label: 'Do the answers already in…', onClick: () => void askAnswersIn(), show: data.enabled && heldBack },
    { label: 'Transcribe all again…', onClick: () => void openRedo('transcribe'), show: savedUses('transcribe') },
    { label: 'Translate all again…', onClick: () => void openRedo('translate'), show: savedUses('translate') },
    { label: 'Review all again…', onClick: () => void openRedo('review'), show: savedUses('review') },
    {
      label: `Send ${count(unsentTranscripts + unsentTranslations, 'answer')} to Kobo`,
      onClick: () => void sendToKobo(),
      show: data.send_to_kobo && unsentTranscripts + unsentTranslations > 0,
    },
    { label: 'Read earlier versions from Kobo', onClick: () => void readHistory(), show: data.has_audio },
  ];
  const shownItems = menuItems.filter((item) => item.show);

  const unavailable: string[] = [];
  if (uses('transcribe') && !data.transcription.available) {
    unavailable.push(
      'Transcription needs an ElevenLabs key: the survey’s owner adds one in Account settings › AI integration.'
    );
  }
  if ((uses('translate') || uses('review')) && !(data.translation.available && data.review.available)) {
    unavailable.push(
      'Translation and AI review need an AI key: the survey’s owner adds one in Account settings › AI integration.'
    );
  }
  const paused = [data.transcription.key.paused, data.translation.key.paused, data.review.key.paused].filter(
    (p): p is string => !!p
  );

  const progress = [
    data.transcription.counts.success && `${count(data.transcription.counts.success, 'recording')} transcribed`,
    data.translation.counts.success && `${count(data.translation.counts.success, 'answer')} translated`,
    data.transcription.counts.in_progress + data.translation.counts.in_progress &&
      `${(data.transcription.counts.in_progress + data.translation.counts.in_progress).toLocaleString()} in progress`,
    data.transcription.counts.failed + data.translation.counts.failed &&
      `${(data.transcription.counts.failed + data.translation.counts.failed).toLocaleString()} failed`,
  ].filter(Boolean);

  const usage = (
    <div className="rounded-xl border border-gray-200 p-4 dark:border-gray-700">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <p className="text-sm font-medium text-gray-900 dark:text-gray-100">
          {[data.transcription.key, data.translation.key, data.review.key].some((k) => k.source === 'own')
            ? 'Runs on your own keys where you chose one, and on the included usage otherwise'
            : 'Runs on Field Compass’s included usage this month'}
        </p>
        {data.viewer_is_owner && (
          <button
            type="button"
            className="text-sm font-medium text-indigo-700 hover:text-indigo-900 dark:text-indigo-300"
            onClick={() => setOptions(true)}
          >
            Use your own key
          </button>
        )}
      </div>
      <div className="mt-3 flex flex-wrap gap-x-6 gap-y-3">
        {data.has_audio && data.transcription.allowance && (
          <Meter
            name="Transcription"
            used={data.transcription.allowance.used_minutes}
            limit={data.transcription.allowance.limit_minutes}
            unit="min"
          />
        )}
        {data.translation.allowance && (
          <Meter name="Translation" used={data.translation.allowance.used} limit={data.translation.allowance.limit} />
        )}
        {data.review.allowance && (
          <Meter name="AI review" used={data.review.allowance.used} limit={data.review.allowance.limit} />
        )}
      </div>
    </div>
  );

  const nonPersonalUsable = usable.filter((q) => !q.personal);
  const anySelected = draft.questions.some((q) => q.transcribe || q.translate || q.review);
  const allNonPersonalSelected =
    nonPersonalUsable.length > 0 &&
    nonPersonalUsable.every((q) => {
      const row = steps(q.path);
      return row.transcribe || row.translate || row.review;
    });

  const selectAllQuestions = () =>
    setDraft((prev) =>
      prev
        ? {
            ...prev,
            questions: prev.questions.map((q) => {
              const question = data.questions.find((d) => d.path === q.path)!;
              return question.in_repeat || question.personal ? q : { path: q.path, ...fullSteps(question) };
            }),
          }
        : prev
    );

  const clearAllQuestions = () =>
    setDraft((prev) =>
      prev
        ? {
            ...prev,
            questions: prev.questions.map((q) => ({
              path: q.path,
              transcribe: false,
              translate: false,
              review: false,
            })),
          }
        : prev
    );

  const toggleStepColumn = (step: OpenAnswerStep, on: boolean) =>
    setDraft((prev) =>
      prev
        ? {
            ...prev,
            questions: prev.questions.map((q) => {
              const question = data.questions.find((d) => d.path === q.path)!;
              if (question.in_repeat) return q;
              // Personal information (PII) is only ever ticked one question at a time.
              if (on && question.personal) return q;
              if (step === 'transcribe') {
                if (question.kind !== 'audio') return q;
                return on ? { ...q, transcribe: true } : { ...q, transcribe: false, review: false };
              }
              if (step === 'review' && on && question.kind === 'audio' && !q.transcribe) {
                return q;
              }
              return { ...q, [step]: on };
            }),
          }
        : prev
    );

  const questionTable = (readOnly: boolean) => (
    <div className="overflow-x-auto rounded-xl border border-gray-200 dark:border-gray-700">
      <table className="w-full text-sm">
        <thead className="bg-gray-50 text-left text-xs font-medium text-gray-500 dark:bg-gray-900 dark:text-gray-400">
          <tr>
            <th scope="col" className="w-10 py-2 pl-4">
              <span className="sr-only">Included</span>
            </th>
            <th scope="col" className="py-2 pr-4">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span>Question</span>
                {!readOnly && usable.length > 1 && (
                  <span className="flex items-center gap-2 font-normal">
                    {!allNonPersonalSelected && nonPersonalUsable.length > 0 && (
                      <button
                        type="button"
                        onClick={selectAllQuestions}
                        className="font-medium text-indigo-700 hover:underline dark:text-indigo-300"
                      >
                        Select all
                      </button>
                    )}
                    {anySelected && (
                      <button
                        type="button"
                        onClick={clearAllQuestions}
                        className="font-medium text-indigo-700 hover:underline dark:text-indigo-300"
                      >
                        Unselect all
                      </button>
                    )}
                  </span>
                )}
              </div>
            </th>
            <th scope="col" className="hidden py-2 pr-4 sm:table-cell">
              What happens to the answers
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-gray-100 dark:divide-gray-800">
          {data.questions.map((question) => {
            const row = steps(question.path);
            const on = row.transcribe || row.translate || row.review;
            const partial =
              on && (row.translate !== true || row.review !== true || (question.kind === 'audio' && !row.transcribe));
            const id = `oa-${question.path}`;
            const what = question.in_repeat ? (
              <span className="text-xs text-gray-500 dark:text-gray-400">In a repeat group: not yet possible</span>
            ) : on ? (
              <Pipeline question={question} steps={row} languageName={languageName} />
            ) : question.personal ? (
              <span className="text-xs text-gray-500 dark:text-gray-400">Left out: personal information (PII)</span>
            ) : (
              <span className="text-xs text-gray-500 dark:text-gray-400">Left out</span>
            );
            return (
              <tr key={question.path}>
                <td className="py-2.5 pl-4 align-top">
                  <input
                    id={id}
                    type="checkbox"
                    className={checkbox}
                    checked={on}
                    disabled={readOnly || question.in_repeat}
                    onChange={(e) => toggleQuestion(question, e.target.checked)}
                  />
                </td>
                <th scope="row" className="py-2.5 pr-4 text-left align-top font-normal">
                  <label
                    htmlFor={id}
                    className={`flex items-center gap-2 font-medium ${
                      on ? 'text-gray-900 dark:text-gray-100' : 'text-gray-500 dark:text-gray-400'
                    }`}
                  >
                    {question.kind === 'audio' ? (
                      <MicIcon className="h-4 w-4 shrink-0 text-gray-400" />
                    ) : (
                      <TextLinesIcon className="h-4 w-4 shrink-0 text-gray-400" />
                    )}
                    {question.label}
                  </label>
                  <span className="ml-6 text-xs text-gray-500 dark:text-gray-400">
                    {question.kind === 'audio' ? 'Recorded' : 'Typed'}
                    {partial && (
                      <span className="ml-2 rounded bg-gray-100 px-1.5 text-gray-600 dark:bg-gray-800 dark:text-gray-300">
                        Adjusted
                      </span>
                    )}
                  </span>
                  <div className="ml-6 mt-1.5 sm:hidden">{what}</div>
                </th>
                <td className="hidden py-2.5 pr-4 align-top sm:table-cell">{what}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );

  const adjustTable = (
    <div className="overflow-x-auto rounded-xl border border-gray-200 dark:border-gray-700">
      <table className="w-full min-w-[32rem] text-sm">
        <thead className="bg-gray-50 text-xs font-medium text-gray-500 dark:bg-gray-900 dark:text-gray-400">
          <tr>
            <th scope="col" className="py-2 pl-4 text-left">
              Question
            </th>
            {STEPS.map((step) => {
              const eligible = usable.filter((q) => {
                if (q.personal) return false;
                if (step === 'transcribe') return q.kind === 'audio';
                return !needsTranscript(q, step);
              });
              const anyInCol = usable.some((q) => steps(q.path)[step]);
              const allInCol = eligible.length > 0 && eligible.every((q) => steps(q.path)[step]);
              return (
                <th key={step} scope="col" className="px-3 py-2 text-center">
                  <div>{STEP_NAME[step]}</div>
                  {editable && (eligible.length > 1 || anyInCol) && (
                    <button
                      type="button"
                      onClick={() => toggleStepColumn(step, !allInCol)}
                      className="mt-0.5 text-[11px] font-medium text-indigo-700 hover:underline dark:text-indigo-300"
                    >
                      {allInCol ? 'None' : 'All'}
                    </button>
                  )}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody className="divide-y divide-gray-100 dark:divide-gray-800">
          {data.questions
            .filter((q) => !q.in_repeat)
            .map((question) => (
              <tr key={question.path}>
                <th scope="row" className="py-2 pl-4 text-left font-medium text-gray-900 dark:text-gray-100">
                  {question.label}
                </th>
                {STEPS.map((step) => (
                  <td key={step} className="px-3 py-2 text-center">
                    {step === 'transcribe' && question.kind !== 'audio' ? (
                      <span className="text-gray-400">–</span>
                    ) : (
                      <input
                        type="checkbox"
                        className={checkbox}
                        aria-label={`${STEP_NAME[step]}: ${question.label}`}
                        // The AI reviews a recording's transcript.
                        title={needsTranscript(question, step) ? 'Needs the transcript' : undefined}
                        checked={steps(question.path)[step]}
                        disabled={!editable || needsTranscript(question, step)}
                        onChange={(e) =>
                          setQuestion(
                            question.path,
                            step === 'transcribe' && !e.target.checked
                              ? { transcribe: false, review: false }
                              : { [step]: e.target.checked }
                          )
                        }
                      />
                    )}
                  </td>
                ))}
              </tr>
            ))}
        </tbody>
      </table>
    </div>
  );

  const languageSelect = (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
      <label htmlFor="oa-language" className="text-sm font-medium text-gray-900 dark:text-gray-100">
        Your team reads
      </label>
      <select
        id="oa-language"
        value={draft.language}
        disabled={!editable}
        onChange={(e) => setDraft({ ...draft, language: e.target.value })}
        className="rounded-md border-gray-300 py-1.5 text-sm dark:border-gray-600 dark:bg-gray-800 dark:text-gray-100"
      >
        {data.languages.map((language) => (
          <option key={language.code} value={language.code}>
            {language.name}
          </option>
        ))}
      </select>
      <span className="text-sm text-gray-500 dark:text-gray-400">
        Answers already in {languageName} are left as they are.
        {data.has_audio ? ' The language of each recording is detected.' : ''}
      </span>
    </div>
  );

  // Never set up: what it would do, and one button to pick questions before turning it on.
  if (!data.enabled && !data.set_up && !configuring) {
    return (
      <div className="max-w-5xl space-y-5">
        <div className="rounded-xl border border-indigo-200 bg-indigo-50 p-5 dark:border-indigo-900 dark:bg-indigo-950/40">
          <h2 className="text-base font-semibold text-gray-900 dark:text-gray-100">
            {usable.length === 0
              ? 'This form has no typed or recorded open questions'
              : `This form has ${[
                  recorded && `${recorded.toLocaleString()} recorded`,
                  typed && `${typed.toLocaleString()} typed`,
                ]
                  .filter(Boolean)
                  .join(' and ')} open ${usable.length === 1 ? 'question' : 'questions'}`}
          </h2>
          {usable.length > 0 && (
            <p className="mt-1 max-w-2xl text-sm text-gray-700 dark:text-gray-300">
              Field Compass can {recorded ? 'transcribe the recordings, ' : ''}translate the answers into the language
              your team reads, and have AI review them for answers that don’t fit the question.
            </p>
          )}
          {usable.length > 0 && editable && (
            <div className="mt-4">
              <Button onClick={() => turn(true)} disabled={saving}>
                Turn on…
              </Button>
            </div>
          )}
        </div>
        {usable.length > 0 && (
          <div className="pointer-events-none space-y-4 opacity-60" aria-hidden="true">
            {languageSelect}
            {questionTable(true)}
          </div>
        )}
        {error && <Banner tone="error">{error}</Banner>}
      </div>
    );
  }

  return (
    <div className="max-w-5xl space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="flex items-start gap-3">
          <Switch
            on={draft.enabled}
            label="Transcribe, translate and review open answers"
            disabled={!editable || saving}
            onChange={turn}
          />
          <div>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-100">
              Transcribe, translate and review open answers
            </h2>
            <p className="text-sm text-gray-500 dark:text-gray-400">
              {data.enabled ? 'New answers are done as they come in from Kobo.' : 'Off: nothing is sent.'}
              {progress.length > 0 && ` ${progress.join(' · ')}.`}
            </p>
          </div>
        </div>
        {editable && shownItems.length > 0 && (
          <div className="relative" ref={menuRef}>
            <Button variant="secondary" aria-haspopup="menu" aria-expanded={menu} onClick={() => setMenu(!menu)}>
              More <ChevronDownIcon className="h-4 w-4" />
            </Button>
            {menu && (
              <div
                role="menu"
                className="absolute right-0 z-20 mt-1 w-72 rounded-lg border border-gray-200 bg-white p-1 shadow-lg dark:border-gray-700 dark:bg-gray-900"
              >
                {shownItems.map((item) => (
                  <button
                    key={item.label}
                    type="button"
                    role="menuitem"
                    onClick={item.onClick}
                    className="block w-full rounded-md px-3 py-2 text-left text-sm text-gray-800 hover:bg-gray-100 dark:text-gray-200 dark:hover:bg-gray-800"
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      {unavailable.map((text) => (
        <Banner key={text} tone="warning">
          {text}
        </Banner>
      ))}
      {paused.map((text) => (
        <Banner key={text} tone="warning">
          Paused: {text}
        </Banner>
      ))}
      {data.kobo_pause && (
        <Banner tone="warning">
          {data.kobo_pause.message} Once the problem is fixed, save these settings again to resume sending.
        </Banner>
      )}
      {heldBack && data.enabled && (
        <Banner tone="info">
          Only answers that came in after you chose “Only new answers” are being done. For the rest, choose More › Do
          the answers already in.
        </Banner>
      )}

      {languageSelect}

      <div className="space-y-2">
        {adjust ? adjustTable : questionTable(!editable)}
        <div className="flex flex-wrap gap-x-5 gap-y-1">
          <button
            type="button"
            className="text-sm font-medium text-indigo-700 hover:text-indigo-900 dark:text-indigo-300"
            aria-expanded={adjust}
            onClick={() => setAdjust(!adjust)}
          >
            {adjust ? 'Back to the list' : 'Adjust per question'}
          </button>
          <button
            type="button"
            className="text-sm font-medium text-indigo-700 hover:text-indigo-900 dark:text-indigo-300"
            aria-expanded={options}
            onClick={() => setOptions(!options)}
          >
            {options ? 'Fewer options' : 'More options'}
          </button>
        </div>
      </div>

      {options && (
        <div className="grid gap-4 md:grid-cols-2">
          {data.has_audio && (
            <fieldset className="rounded-xl border border-gray-200 p-4 dark:border-gray-700">
              <legend className="px-1 text-sm font-semibold text-gray-900 dark:text-gray-100">Recordings</legend>
              <label htmlFor="oa-recording-language" className="block text-sm text-gray-700 dark:text-gray-300">
                Their language
              </label>
              <select
                id="oa-recording-language"
                value={draft.recording_language ?? ''}
                disabled={!editable}
                onChange={(e) => setDraft({ ...draft, recording_language: e.target.value || null })}
                className="mt-1 w-full rounded-md border-gray-300 py-1.5 text-sm dark:border-gray-600 dark:bg-gray-800 dark:text-gray-100"
              >
                <option value="">Detect for each recording</option>
                {data.form_languages
                  .filter((l) => l.code)
                  .map((l) => (
                    <option key={`form-${l.code}`} value={l.code!}>
                      {l.name ?? l.label} (in the form)
                    </option>
                  ))}
                {data.languages.map((l) => (
                  <option key={l.code} value={l.code}>
                    {l.name}
                  </option>
                ))}
              </select>
              <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
                Choosing one helps with short or noisy recordings.
              </p>
              <label className="mt-3 flex items-center gap-2 text-sm text-gray-700 dark:text-gray-300">
                <input
                  type="checkbox"
                  className={checkbox}
                  checked={draft.multiple_speakers}
                  disabled={!editable}
                  onChange={(e) => setDraft({ ...draft, multiple_speakers: e.target.checked })}
                />
                Several people speak: show who said what
              </label>
            </fieldset>
          )}
          {data.viewer_is_owner && (
            <fieldset className="space-y-3 rounded-xl border border-gray-200 p-4 dark:border-gray-700">
              <legend className="px-1 text-sm font-semibold text-gray-900 dark:text-gray-100">Your own keys</legend>
              {(
                [
                  ['transcription', 'Transcription', data.has_audio],
                  ['translation', 'Translation', true],
                  ['review', 'AI review', true],
                ] as const
              )
                .filter(([, , shown]) => shown)
                .map(([use, name]) => (
                  <div key={use}>
                    <p className="mb-1 text-xs font-medium text-gray-500 dark:text-gray-400">{name}</p>
                    <SurveyKeyPicker surveyId={surveyId} use={use} onChange={load} />
                  </div>
                ))}
            </fieldset>
          )}
        </div>
      )}

      <div className="flex items-start gap-3 rounded-xl border border-gray-200 p-4 dark:border-gray-700">
        <Switch
          on={draft.send_to_kobo}
          label="Save transcripts and translations in Kobo too"
          disabled={!editable}
          onChange={(on) => setDraft({ ...draft, send_to_kobo: on })}
        />
        <div>
          <p className="text-sm font-medium text-gray-900 dark:text-gray-100">
            Save transcripts and translations in Kobo too
          </p>
          <p className="text-sm text-gray-500 dark:text-gray-400">
            Kobo keeps translations of recordings only, so translations of typed answers stay here and in your exports.
            A correction made in Kobo is never overwritten.
          </p>
        </div>
      </div>

      {usage}

      {error && <Banner tone="error">{error}</Banner>}
      {notice && (
        <Banner tone="success" onDismiss={() => setNotice(null)}>
          {notice}
        </Banner>
      )}

      {editable && dirty && (
        <div className="sticky bottom-0 flex flex-wrap items-center gap-3 border-t border-gray-200 bg-white/95 py-3 dark:border-gray-800 dark:bg-gray-950/95">
          <Button onClick={() => void save(draft)} disabled={saving}>
            {saving ? (draft.enabled ? 'Checking answers…' : 'Saving…') : 'Save'}
          </Button>
          <Button
            variant="secondary"
            onClick={() => {
              setDraft(draftOf(data));
              setConfiguring(false);
              setError(null);
            }}
            disabled={saving}
          >
            Cancel
          </Button>
        </div>
      )}

      <ConsentDialog
        open={consent}
        busy={saving}
        hasAudio={data.has_audio}
        onCancel={() => setConsent(false)}
        onConfirm={() => void save({ ...draft, enabled: true }, true)}
      />
      <AnswersInDialog
        backlog={backlog}
        busy={saving}
        savingPending={pendingSave !== null}
        languageName={languageName}
        onChoose={(choice) => void chooseAnswers(choice)}
        onClose={() => {
          setBacklog(null);
          setPendingSave(null);
        }}
      />
      <ConfirmDialog
        open={redo !== null}
        title={
          redo === 'transcribe'
            ? 'Transcribe every recording again?'
            : redo === 'translate'
              ? 'Translate every answer again?'
              : 'Review every answer again?'
        }
        confirmLabel={
          redo === 'transcribe' ? 'Transcribe again' : redo === 'translate' ? 'Translate again' : 'Review again'
        }
        busy={saving}
        onConfirm={() => void runRedo()}
        onCancel={() => setRedo(null)}
      >
        {redo === 'transcribe' && (
          <p>
            {redoCount !== null ? `${count(redoCount, 'recording')} ` : 'Every recording '}
            transcribed here is done again; transcripts from Kobo are kept. Uses your transcription minutes.
          </p>
        )}
        {redo === 'translate' && (
          <>
            <p>Only the translations are redone; nothing is transcribed again.</p>
            <label className="mt-3 flex items-center gap-2">
              <input
                type="checkbox"
                className={checkbox}
                checked={includeKobo}
                onChange={(e) => setIncludeKobo(e.target.checked)}
              />
              Also redo the translations from Kobo
            </label>
          </>
        )}
        {redo === 'review' && <p>Every submission’s answers are reviewed by AI again. Uses your AI reviews.</p>}
      </ConfirmDialog>
    </div>
  );
};

/** The questions as they will be once it's turned on: suggested ones when none is chosen. */
const turnedOnQuestions = (draft: Draft, data: OpenAnswers): Draft['questions'] =>
  draft.questions.some((q) => q.transcribe || q.translate || q.review)
    ? draft.questions
    : draft.questions.map((q) => {
        const question = data.questions.find((d) => d.path === q.path)!;
        return question.in_repeat || question.personal ? q : { path: q.path, ...fullSteps(question) };
      });

export default OpenAnswersTab;
