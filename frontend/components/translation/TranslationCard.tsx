import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useActivity } from '../../contexts/ActivityContext';
import {
  getTranslationOverview,
  importKoboHistory,
  saveTranslationSettings,
  sendTranslationsToKobo,
  TranslatableQuestion,
  translateNow,
  TranslationOverview,
  TranslationSettingsInput,
} from '../../services/translationApi';
import Banner from '../ui/Banner';
import Button from '../ui/Button';
import ConfirmDialog from '../ui/ConfirmDialog';
import FieldLabel from '../ui/FieldLabel';
import { TranslateIcon } from '../ui/icons';
import SurveyKeyPicker from '../ai/SurveyKeyPicker';

interface TranslationCardProps {
  surveyId: string;
  /** Reloaded when the form is refreshed, so new questions appear. */
  formKey?: string | number;
}

const checkboxClass =
  'h-4 w-4 rounded border-gray-300 text-indigo-600 focus:ring-indigo-600 disabled:opacity-60 dark:border-gray-600 dark:bg-gray-700';

const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

/**
 * Survey Settings › Translation. Answers to the questions the owner picks --
 * typed answers, and the transcripts of recorded ones -- are translated into
 * one language by AI: the owner's own key for translation, or the included
 * translations. Translations Kobo already has are kept, never redone.
 */
interface QuestionListProps {
  title: string;
  questions: TranslatableQuestion[];
  /** Paths of the questions chosen for translation. */
  chosen: string[];
  disabled: boolean;
  onToggle: (path: string, on: boolean) => void;
  onTurnOnTranscription: () => void;
}

/** One kind of question (text or audio), each with its box to tick. */
const QuestionList: React.FC<QuestionListProps> = ({
  title,
  questions,
  chosen,
  disabled,
  onToggle,
  onTurnOnTranscription,
}) =>
  questions.length === 0 ? null : (
    <div>
      <p className="mb-1.5 text-xs font-medium uppercase tracking-wide text-gray-500 dark:text-gray-400">{title}</p>
      <div className="space-y-1.5">
        {questions.map((question) => (
          <label key={question.path} className="flex items-start gap-2 text-sm">
            <input
              type="checkbox"
              className={`mt-0.5 ${checkboxClass}`}
              disabled={disabled || question.in_repeat}
              checked={chosen.includes(question.path) && !question.in_repeat}
              onChange={(e) => onToggle(question.path, e.target.checked)}
            />
            <span className="min-w-0">
              <span className="text-gray-900 dark:text-white">{question.label}</span>
              <span className="block text-xs text-gray-500 dark:text-gray-400">{question.path}</span>
              {question.in_repeat && (
                <span className="block text-xs text-gray-500 dark:text-gray-400">
                  Inside a repeat group: can't be translated yet.
                </span>
              )}
              {!question.in_repeat && question.kind === 'audio' && !question.transcribed && (
                <span className="block text-xs text-amber-700 dark:text-amber-300">
                  Field Compass doesn't transcribe this question, so only recordings that already have a transcript in
                  Kobo will be translated.{' '}
                  <button
                    type="button"
                    onClick={onTurnOnTranscription}
                    className="font-medium underline underline-offset-2"
                  >
                    Turn on its transcription
                  </button>
                </span>
              )}
            </span>
          </label>
        ))}
      </div>
    </div>
  );

/** The same settings, whatever order the questions were ticked in. */
const sameSettings = (a: TranslationSettingsInput, b: TranslationSettingsInput) =>
  a.enabled === b.enabled &&
  a.language === b.language &&
  a.send_to_kobo === b.send_to_kobo &&
  [...a.questions].sort().join('\n') === [...b.questions].sort().join('\n');

const TranslationCard: React.FC<TranslationCardProps> = ({ surveyId, formKey }) => {
  const { trackRun, setPanelOpen, navigate, version } = useActivity();
  const [overview, setOverview] = useState<TranslationOverview | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [draft, setDraft] = useState<TranslationSettingsInput | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  /** What is being started: a translation run (by mode), or the history import. */
  const [starting, setStarting] = useState<'missing' | 'all' | 'out_of_date' | 'history' | null>(null);
  const [translateAgain, setTranslateAgain] = useState(false);
  /** In “Translate all again”: Kobo's translations are redone too. */
  const [includeKobo, setIncludeKobo] = useState(false);

  const load = useCallback(async () => {
    try {
      const data = await getTranslationOverview(surveyId);
      setOverview(data);
      setDraft({ ...data.settings });
      setLoadError(null);
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : 'Could not load translation settings.');
    }
  }, [surveyId]);

  useEffect(() => {
    setOverview(null);
    load();
  }, [load, formKey]);

  // Keep the counts current while translations run (not with unsaved
  // changes: a reload would replace them).
  const changed = useRef(false);
  useEffect(() => {
    if (!changed.current && overview) load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [version]);

  if (loadError) {
    return <Banner tone="error">{loadError}</Banner>;
  }
  if (!overview || !draft) {
    return null;
  }

  const { settings, counts, allowance, key } = overview;
  const canEdit = overview.can_edit;
  // Editors change the settings as they stand: Save and Cancel show once they differ from what is saved.
  const editable = canEdit;
  const dirty = !sameSettings(draft, settings);
  changed.current = dirty;

  const languageName = (code: string | null) =>
    code ? (overview.languages.find((lang) => lang.code === code)?.name ?? code) : 'Not chosen';
  const selectable = overview.questions.filter((q) => !q.in_repeat);
  const text = overview.questions.filter((q) => q.kind === 'text');
  const audio = overview.questions.filter((q) => q.kind === 'audio');
  const labelOf = (path: string) => overview.questions.find((q) => q.path === path)?.label ?? path;
  const chosenAudio = draft.questions.some((path) => audio.some((q) => q.path === path));
  const toAccountKeys = () => navigate({ view: 'userSettings', tab: 'ai' });
  const ownKey = key.source === 'own';
  const whoTranslates = ownKey
    ? `your key “${key.label}”`
    : key.source === 'operator'
      ? 'Field Compass’s AI, within the included translations'
      : null;
  const toRetry = counts.missing + counts.failed + counts.not_run;
  const outOfDate = counts.out_of_date ?? 0;
  const outOfDateFromKobo = counts.out_of_date_from_kobo ?? 0;
  const pause = settings.send_to_kobo ? overview.kobo_pause : null;

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      const saved = await saveTranslationSettings(surveyId, draft);
      setOverview(saved);
      setDraft({ ...saved.settings });
      setNotice(
        saved.settings.enabled && !settings.enabled
          ? 'Translation is on. New answers are translated as they come in from Kobo; use “Translate now” for the ones already in.'
          : 'Translation settings saved.'
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save.');
    } finally {
      setSaving(false);
    }
  };

  const translate = async (mode: 'missing' | 'all' | 'out_of_date') => {
    setError(null);
    setStarting(mode);
    try {
      trackRun(await translateNow(surveyId, mode, { includeKobo: mode === 'all' && includeKobo }));
      setTranslateAgain(false);
      setPanelOpen(true);
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not start translating.');
      setTranslateAgain(false);
    } finally {
      setStarting(null);
    }
  };

  const importHistory = async () => {
    setError(null);
    setStarting('history');
    try {
      trackRun(await importKoboHistory(surveyId));
      setNotice(
        'Reading the history from Kobo. Follow it in Activity; earlier versions show in each answer once read.'
      );
      setPanelOpen(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not start the import.');
    } finally {
      setStarting(null);
    }
  };

  const resend = async () => {
    setError(null);
    try {
      trackRun(await sendTranslationsToKobo(surveyId));
      setPanelOpen(true);
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not send to Kobo.');
    }
  };

  const toggleQuestion = (path: string, on: boolean) =>
    setDraft({
      ...draft,
      questions: on ? [...draft.questions, path] : draft.questions.filter((p) => p !== path),
    });

  const questionListProps = {
    chosen: draft.questions,
    disabled: !editable || !draft.enabled,
    onToggle: toggleQuestion,
    onTurnOnTranscription: () => navigate({ view: 'settings', survey_id: surveyId, tab: 'transcription' }),
  };

  return (
    <section className="rounded-xl border border-gray-200 bg-white p-5 shadow-card dark:border-gray-800 dark:bg-gray-900">
      <div className="mb-1 flex items-center justify-between gap-3">
        <h2 className="flex items-center gap-2 text-base font-semibold tracking-tight text-gray-900 dark:text-white">
          <TranslateIcon className="h-4 w-4 text-indigo-500 dark:text-indigo-400" />
          Translation
        </h2>
      </div>
      <p className="mb-4 text-sm text-gray-500 dark:text-gray-400">
        Answers to the questions you choose are translated into one language by AI, so everyone can read them: typed
        answers, and the transcripts of recorded ones. Translations already made in Kobo are kept, unless you choose to
        translate them again.
      </p>
      {key.viewer_is_owner && (
        <div className="mb-4">
          <SurveyKeyPicker
            surveyId={surveyId}
            use="translation"
            included={
              overview.included_per_month ? plural(overview.included_per_month, 'translation') + ' a month' : null
            }
            onChange={load}
          />
        </div>
      )}

      {!overview.available && (
        <Banner tone="info" className="mb-4">
          {key.viewer_is_owner ? (
            <>
              Translation needs an API key: add one in Account settings ›{' '}
              <button type="button" onClick={toAccountKeys} className="font-medium underline underline-offset-2">
                AI integration
              </button>
              , then choose it above.
            </>
          ) : (
            "Translation isn't set up for this survey: its owner needs to add an AI key in their Account settings and choose this survey for translation."
          )}
        </Banner>
      )}
      {key.paused && (
        <Banner tone="warning" className="mb-4">
          Translation paused: {key.paused}
          {key.viewer_is_owner && (
            <>
              {' '}
              <button type="button" onClick={toAccountKeys} className="font-medium underline underline-offset-2">
                Open AI integration
              </button>
            </>
          )}
        </Banner>
      )}
      {error && (
        <Banner tone="error" className="mb-4" onDismiss={() => setError(null)}>
          {error}
        </Banner>
      )}
      {notice && (
        <Banner tone="success" className="mb-4" onDismiss={() => setNotice(null)}>
          {notice}
        </Banner>
      )}

      <div className="space-y-5">
        <div className="flex items-start">
          <input
            id="translation-enabled"
            type="checkbox"
            className={`mt-0.5 ${checkboxClass}`}
            disabled={!editable}
            checked={draft.enabled}
            onChange={(e) => setDraft({ ...draft, enabled: e.target.checked })}
          />
          <div className="ml-3">
            <label htmlFor="translation-enabled" className="text-sm font-medium text-gray-900 dark:text-white">
              Translate answers
            </label>
            <p className="text-xs text-gray-500 dark:text-gray-400">
              Each answer is translated once, in the background, as it comes in from Kobo, and again if it changes.{' '}
              {ownKey
                ? `Runs on your key “${key.label}”, with no Field Compass limit.`
                : key.source === 'operator' && allowance
                  ? `Runs on the included usage: ${plural(allowance.limit, 'translation')} a month, shared by all your surveys, on top of AI review.`
                  : 'Needs an AI key first.'}
            </p>
          </div>
        </div>

        {editable && draft.enabled && (
          <div className="ml-7 space-y-5">
            <div className="max-w-sm">
              <FieldLabel htmlFor="translation-language" hint="Answers already in this language are left as they are.">
                Translate into
              </FieldLabel>
              <select
                id="translation-language"
                value={draft.language ?? ''}
                disabled={!editable || !draft.enabled}
                onChange={(e) => setDraft({ ...draft, language: e.target.value || null })}
                className="w-full rounded-md border border-gray-300 bg-white px-3 py-2 text-sm text-gray-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 disabled:opacity-60 dark:border-gray-600 dark:bg-gray-900 dark:text-white"
              >
                <option value="">Choose a language</option>
                {overview.languages.map((lang) => (
                  <option key={lang.code} value={lang.code}>
                    {lang.name}
                  </option>
                ))}
              </select>
            </div>

            <fieldset>
              <div className="mb-2 flex items-center justify-between gap-3">
                <legend className="text-sm font-medium text-gray-900 dark:text-white">
                  Questions to translate
                  <span className="ml-1.5 font-normal text-gray-500 dark:text-gray-400">
                    {draft.questions.length} of {selectable.length}
                  </span>
                </legend>
                {draft.enabled && selectable.length > 1 && (
                  <span className="flex gap-3 text-xs font-medium">
                    <button
                      type="button"
                      onClick={() => setDraft({ ...draft, questions: selectable.map((q) => q.path) })}
                      className="text-indigo-600 hover:text-indigo-500 dark:text-indigo-400"
                    >
                      Select all
                    </button>
                    <button
                      type="button"
                      onClick={() => setDraft({ ...draft, questions: [] })}
                      className="text-gray-500 hover:text-gray-900 dark:text-gray-400 dark:hover:text-white"
                    >
                      Clear
                    </button>
                  </span>
                )}
              </div>
              {overview.questions.length === 0 ? (
                <p className="text-sm text-gray-500 dark:text-gray-400">This form has no text or audio questions.</p>
              ) : (
                <div className="max-h-96 space-y-4 overflow-y-auto pr-1">
                  <QuestionList title="Text questions" questions={text} {...questionListProps} />
                  <QuestionList title="Audio questions (their transcript)" questions={audio} {...questionListProps} />
                </div>
              )}
            </fieldset>

            {chosenAudio && (
              <div className="flex items-start">
                <input
                  id="translation-kobo"
                  type="checkbox"
                  className={`mt-0.5 ${checkboxClass}`}
                  disabled={!editable || !draft.enabled}
                  checked={draft.send_to_kobo}
                  onChange={(e) => setDraft({ ...draft, send_to_kobo: e.target.checked })}
                />
                <div className="ml-3">
                  <label htmlFor="translation-kobo" className="text-sm font-medium text-gray-900 dark:text-white">
                    Send translations of recordings to Kobo
                  </label>
                  <p className="text-xs text-gray-500 dark:text-gray-400">
                    Adds them next to the transcript in Kobo's data table and exports, once Kobo has the transcript.
                    Kobo has no place for translations of typed answers: those stay in Field Compass. Corrections made
                    in Kobo are kept.
                  </p>
                </div>
              </div>
            )}

            <p className="text-xs text-gray-500 dark:text-gray-400">
              Answers to the chosen questions are sent to {whoTranslates ?? 'the AI provider'} to be translated, with
              their question labels. Nothing else from the submission is sent. Make sure respondents' consent covers
              this.
            </p>
          </div>
        )}

        {editable && dirty && (
          <div className="flex gap-3 pt-1">
            <Button variant="primary" onClick={save} loading={saving}>
              Save changes
            </Button>
            <Button
              variant="secondary"
              onClick={() => {
                setDraft({ ...settings });
                setError(null);
              }}
              disabled={saving}
            >
              Cancel
            </Button>
          </div>
        )}

        {!editable && settings.enabled && (
          <dl className="ml-7 grid grid-cols-[auto,1fr] gap-x-4 gap-y-1 text-sm">
            <dt className="text-gray-500 dark:text-gray-400">Into</dt>
            <dd className="text-gray-900 dark:text-white">{languageName(settings.language)}</dd>
            <dt className="text-gray-500 dark:text-gray-400">Questions</dt>
            <dd className="text-gray-900 dark:text-white">
              {settings.questions.length > 4
                ? `${settings.questions.length} questions: ${settings.questions.slice(0, 3).map(labelOf).join(', ')} and ${
                    settings.questions.length - 3
                  } more`
                : settings.questions.map(labelOf).join(', ')}
            </dd>
            <dt className="text-gray-500 dark:text-gray-400">Key</dt>
            <dd className="text-gray-900 dark:text-white">
              {ownKey
                ? `${key.label} · no Field Compass limit`
                : allowance
                  ? `Included usage · ${plural(allowance.limit, 'translation')} a month, shared by your surveys`
                  : 'None yet'}
            </dd>
            <dt className="text-gray-500 dark:text-gray-400">Kobo</dt>
            <dd className="text-gray-900 dark:text-white">
              {settings.send_to_kobo ? 'Translations of recordings are sent to Kobo' : 'Kept in Field Compass only'}
            </dd>
          </dl>
        )}

        {settings.enabled && (
          <div className="ml-7 space-y-3 border-t border-gray-100 pt-4 dark:border-gray-800">
            <p className="text-sm text-gray-700 dark:text-gray-300">
              {plural(counts.success, 'answer')} translated
              {counts.from_kobo > 0 && <> · {counts.from_kobo.toLocaleString()} already translated in Kobo</>}
              {counts.in_progress > 0 && <> · {counts.in_progress} in progress</>}
              {counts.failed > 0 && (
                <span className="text-amber-700 dark:text-amber-300"> · {counts.failed} failed</span>
              )}
              {counts.not_run > 0 && <> · {counts.not_run} not run</>}
              {counts.missing > 0 && <> · {counts.missing.toLocaleString()} not translated yet</>}
              {outOfDate > 0 && (
                <span className="text-amber-700 dark:text-amber-300">
                  {' '}
                  · {outOfDate.toLocaleString()} made from an earlier transcript
                </span>
              )}
              {counts.skipped > 0 && (
                <>
                  {' '}
                  · {counts.skipped} already in {languageName(settings.language)} or nothing to translate
                </>
              )}
              .
            </p>
            {allowance && (
              <p className="text-xs text-gray-500 dark:text-gray-400">
                This month, across your surveys: {allowance.used + allowance.in_flight} of{' '}
                {plural(allowance.limit, 'included translation')} used
                {allowance.in_flight > 0 && ` (${allowance.in_flight} in progress)`}. They don't count against AI
                review.
              </p>
            )}

            {settings.send_to_kobo &&
              (counts.kobo.sent + counts.kobo.edited_in_kobo + counts.kobo.failed + counts.kobo.pending > 0 ||
                pause) && (
                <div className="space-y-2">
                  {pause ? (
                    <Banner tone="warning">{pause.message}</Banner>
                  ) : (
                    <p className="text-sm text-gray-700 dark:text-gray-300">
                      {plural(counts.kobo.sent, 'translation')} in Kobo
                      {counts.kobo.edited_in_kobo > 0 && <> · {counts.kobo.edited_in_kobo} corrected in Kobo</>}
                      {counts.kobo.failed > 0 && (
                        <span className="text-amber-700 dark:text-amber-300">
                          {' '}
                          · {counts.kobo.failed} couldn't be sent
                        </span>
                      )}
                      {counts.kobo.pending > 0 && <> · {counts.kobo.pending} on the way</>}.
                    </p>
                  )}
                </div>
              )}

            {outOfDate > 0 && (
              <div className="space-y-2 rounded-md bg-amber-50 px-3 py-2.5 text-sm text-amber-900 dark:bg-amber-500/10 dark:text-amber-200">
                <p>
                  {plural(outOfDate, 'translation')} {outOfDate === 1 ? 'was' : 'were'} made from an earlier transcript:
                  the transcript was corrected since, in Kobo or here.
                  {outOfDateFromKobo > 0 &&
                    (outOfDateFromKobo === outOfDate
                      ? ` ${outOfDate === 1 ? 'It is' : 'They are'} Kobo's, so ${outOfDate === 1 ? 'it is' : 'they are'} kept until you translate ${outOfDate === 1 ? 'it' : 'them'} again.`
                      : ` ${outOfDateFromKobo.toLocaleString()} of them are Kobo's, kept until you translate them again; ours are redone at the next update from Kobo.`)}
                  {outOfDateFromKobo === 0 && ' They are translated again at the next update from Kobo.'}
                </p>
                {canEdit && overview.available && (
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => translate('out_of_date')}
                      loading={starting === 'out_of_date'}
                    >
                      Translate {outOfDate === 1 ? 'it' : `${outOfDate.toLocaleString()}`} again
                    </Button>
                    <span className="text-xs">Only the translations are redone; nothing is transcribed again.</span>
                  </div>
                )}
              </div>
            )}

            {canEdit && overview.available && (
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => translate('missing')}
                  loading={starting === 'missing'}
                  disabled={toRetry === 0}
                >
                  {toRetry > 0 ? `Translate ${toRetry.toLocaleString()} now` : 'Everything is translated'}
                </Button>
                {settings.send_to_kobo && !pause && counts.kobo.unsent > 0 && (
                  <Button size="sm" variant="secondary" onClick={resend}>
                    Send {counts.kobo.unsent.toLocaleString()} to Kobo
                  </Button>
                )}
                {counts.success + counts.from_kobo > 0 && (
                  <button
                    type="button"
                    onClick={() => {
                      setIncludeKobo(false);
                      setTranslateAgain(true);
                    }}
                    className="text-xs font-medium text-gray-600 hover:text-gray-900 dark:text-gray-400 dark:hover:text-white"
                  >
                    Translate all again
                  </button>
                )}
              </div>
            )}
          </div>
        )}

        {canEdit && audio.length > 0 && (
          <div className="ml-7 space-y-2 border-t border-gray-100 pt-4 dark:border-gray-800">
            <p className="text-sm font-medium text-gray-900 dark:text-white">History from Kobo</p>
            <p className="text-xs text-gray-500 dark:text-gray-400">
              Kobo keeps every transcript and translation saved for an answer; a pull reads only the current ones.
              Importing reads each recorded answer's history once, so earlier versions show in the answer's history and
              translations made from an earlier transcript are found. Nothing is changed in Kobo and nothing is
              translated.
            </p>
            <Button size="sm" variant="secondary" onClick={importHistory} loading={starting === 'history'}>
              Import history from Kobo
            </Button>
          </div>
        )}
      </div>

      <ConfirmDialog
        open={translateAgain}
        title="Translate every answer again?"
        confirmLabel="Translate all again"
        tone="primary"
        busy={starting === 'all'}
        onConfirm={() => translate('all')}
        onCancel={() => setTranslateAgain(false)}
      >
        <p>
          About {plural(counts.success + counts.missing + (includeKobo ? counts.from_kobo : 0), 'answer')} are sent to{' '}
          {whoTranslates ?? 'the AI provider'} again.
          {allowance &&
            ` ${allowance.remaining.toLocaleString()} included translations are left this month across your surveys; the rest wait until next month.`}
        </p>
        <p>Ours are all translated again, including those already sent to Kobo. Nothing is transcribed again.</p>
        {counts.from_kobo > 0 && (
          <div className="flex items-start">
            <input
              id="translate-again-kobo"
              type="checkbox"
              className={`mt-0.5 ${checkboxClass}`}
              checked={includeKobo}
              onChange={(e) => setIncludeKobo(e.target.checked)}
            />
            <label htmlFor="translate-again-kobo" className="ml-3">
              <span className="font-medium">
                Also translate again the {plural(counts.from_kobo, 'translation')} from Kobo
              </span>
              <span className="block text-xs text-gray-500 dark:text-gray-400">
                Made or corrected in Kobo, by someone or by Kobo, or made here before the survey was added again. Each
                one’s text is kept in the answer’s history{settings.send_to_kobo && ', and Kobo keeps it in its own'}.
                {settings.send_to_kobo && ' Ours replace them in Kobo, unless someone changes them there first.'}
              </span>
            </label>
          </div>
        )}
        {outOfDate > 0 && !includeKobo && (
          <p>
            To redo only the {plural(outOfDate, 'translation')} made from an earlier transcript, use “Translate{' '}
            {outOfDate === 1 ? 'it' : outOfDate.toLocaleString()} again” instead.
          </p>
        )}
      </ConfirmDialog>
    </section>
  );
};

export default TranslationCard;
