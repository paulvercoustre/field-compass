import React, { useEffect, useRef, useState } from 'react';
import {
  SuggestedCheck,
  SuggestedChecks as Suggestions,
  SuggestedChecksChange,
  SuggestedChecksState,
  TurnedOn,
  applySuggestedChecks,
  getSuggestedChecks,
  skipSuggestedChecks,
  undoSuggestedChecks,
} from '../../services/suggestedChecksApi';
import Button from '../ui/Button';
import { Spinner } from '../Spinner';
import { PencilIcon } from '../ui/icons';
import { AssistantLogos } from '../ui/AssistantLogo';

interface SuggestedChecksProps {
  surveyId: string;
  /** Editors and owners. Viewers see nothing here. */
  canEdit: boolean;
  /** Whether any check is on, built-in or the survey's own; undefined until known. */
  checksOn: boolean | undefined;
  /** What the survey's config keeps: "Skip for now", the last turn-on. */
  state: SuggestedChecksState;
  /** The owner lets people's own assistants (Claude, ChatGPT) read this survey. */
  assistantAllowed: boolean;
  /** Opens "Describe a check" in Custom checks. */
  onDescribe: () => void;
  /** Opens "Use Claude or ChatGPT" in Custom checks. */
  onUseAssistant: () => void;
  /** The survey's config after a change, for the rest of the page to show. */
  onChanged: (change: SuggestedChecksChange) => void;
  onError: (message: string) => void;
}

const CARD = 'rounded-xl border border-gray-200 bg-white p-5 shadow-card dark:border-gray-800 dark:bg-gray-900';

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short' });

/** "3 of 72", and the share when it is past the tenth that leaves a check unticked. */
const WouldFlag: React.FC<{ check: SuggestedCheck; of: number }> = ({ check, of }) => {
  const share = of > 0 ? Math.round((check.flagged / of) * 100) : 0;
  return (
    <span className={check.ticked ? 'text-gray-700 dark:text-gray-300' : 'text-amber-700 dark:text-amber-300'}>
      {check.flagged} of {of}
      {!check.ticked && ` (${share}%)`}
    </span>
  );
};

/** "Describe a check" and "Use Claude or ChatGPT": checks the suggestions can't think of. */
const OtherWays: React.FC<Pick<SuggestedChecksProps, 'assistantAllowed' | 'onDescribe' | 'onUseAssistant'>> = ({
  assistantAllowed,
  onDescribe,
  onUseAssistant,
}) => (
  <div className="flex flex-wrap items-center gap-1">
    <Button variant="ghost" icon={<PencilIcon className="h-3.5 w-3.5" />} onClick={onDescribe}>
      Describe a check
    </Button>
    {assistantAllowed && (
      <Button variant="ghost" icon={<AssistantLogos />} onClick={onUseAssistant}>
        Use Claude, ChatGPT or Gemini
      </Button>
    )}
  </div>
);

/** What a turn-on turned on and what each flagged then, with Undo. */
const TurnedOnSummary: React.FC<{
  turnedOn: TurnedOn;
  busy: boolean;
  onUndo: () => void;
  onMore: (() => void) | null;
}> = ({ turnedOn, busy, onUndo, onMore }) => (
  <section className={CARD} aria-labelledby="turned-on-heading">
    <h2 id="turned-on-heading" className="text-base font-semibold tracking-tight text-gray-900 dark:text-white">
      {turnedOn.automatic ? `We turned on ${plural(turnedOn.checks.length, 'check')}` : 'Checks turned on'}
    </h2>
    <p className="mt-0.5 text-sm text-gray-600 dark:text-gray-400">
      {turnedOn.automatic
        ? `On ${day(turnedOn.at)}, based on your first ${turnedOn.submissions} submissions. Each limit was read from them.`
        : `On ${day(turnedOn.at)}, with limits read from ${plural(turnedOn.submissions, 'submission')}.`}{' '}
      What they flag shows on Submissions once they are checked again, a few minutes later.
    </p>
    <ul className="mt-3 divide-y divide-gray-100 dark:divide-gray-800">
      {turnedOn.checks.map((check) => (
        <li key={check.key} className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-0.5 py-2 text-sm">
          <span className="min-w-0">
            <span className="font-medium text-gray-900 dark:text-white">{check.title}</span>
            <span className="text-gray-500 dark:text-gray-400"> · {check.setting}</span>
          </span>
          <span className="text-gray-700 dark:text-gray-300">
            flagged {check.flagged} of {turnedOn.submissions}
          </span>
        </li>
      ))}
    </ul>
    <div className="mt-3 flex flex-wrap items-center gap-2">
      <Button onClick={onUndo} loading={busy}>
        Undo
      </Button>
      {onMore && (
        <Button variant="ghost" onClick={onMore}>
          More suggestions
        </Button>
      )}
    </div>
  </section>
);

/**
 * Suggested checks, at the top of Settings › Quality checks: while no check is
 * on, the checks that fit this survey's data, each with why and what it would
 * flag, ticked unless it flags more than a tenth; after a turn-on, what it
 * turned on, with Undo.
 */
const SuggestedChecks: React.FC<SuggestedChecksProps> = ({
  surveyId,
  canEdit,
  checksOn,
  state,
  assistantAllowed,
  onDescribe,
  onUseAssistant,
  onChanged,
  onError,
}) => {
  // Asked for: after "Skip for now", or for more once checks are on.
  const [asked, setAsked] = useState(false);
  const [found, setFound] = useState<Suggestions | null>(null);
  const [loading, setLoading] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState<'apply' | 'skip' | 'undo' | null>(null);
  const request = useRef(0);

  const showTable = canEdit && checksOn !== undefined && (asked || (!checksOn && !state.skipped));

  useEffect(() => {
    if (!showTable) return;
    const id = ++request.current;
    setLoading(true);
    getSuggestedChecks(surveyId)
      .then((next) => {
        if (request.current !== id) return;
        setFound(next);
        setPicked(new Set(next.suggestions.filter((s) => s.ticked).map((s) => s.key)));
      })
      .catch((err) => {
        if (request.current === id) onError(err instanceof Error ? err.message : 'Could not read the suggestions.');
      })
      .finally(() => {
        if (request.current === id) setLoading(false);
      });
    // Read again after checks go on or off: the suggestions are what is off.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [surveyId, showTable, checksOn]);

  if (!canEdit || checksOn === undefined) return null;

  const change = async (kind: 'apply' | 'skip' | 'undo', send: () => Promise<SuggestedChecksChange>) => {
    setBusy(kind);
    try {
      const result = await send();
      setAsked(false);
      onChanged(result);
    } catch (err) {
      onError(err instanceof Error ? err.message : 'Could not change the checks.');
    } finally {
      setBusy(null);
    }
  };
  const undo = () => change('undo', () => undoSuggestedChecks(surveyId));

  if (!showTable) {
    if (checksOn && state.turned_on) {
      return (
        <TurnedOnSummary
          turnedOn={state.turned_on}
          busy={busy === 'undo'}
          onUndo={undo}
          onMore={() => setAsked(true)}
        />
      );
    }
    if (!checksOn) {
      // Skipped: one line, and the suggestions a click away.
      return (
        <section className={`${CARD} flex flex-wrap items-center justify-between gap-3`}>
          <p className="text-sm text-gray-700 dark:text-gray-300">No checks are on, so every submission looks clean.</p>
          <Button variant="secondary" onClick={() => setAsked(true)}>
            Show suggested checks
          </Button>
        </section>
      );
    }
    return null;
  }

  const suggestions = found?.suggestions ?? [];
  const toggle = (key: string) =>
    setPicked((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  const chosen = suggestions.filter((s) => picked.has(s.key)).map((s) => s.key);
  const submissions = found?.submissions ?? 0;

  return (
    <section className={CARD} aria-labelledby="suggested-checks-heading">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2
            id="suggested-checks-heading"
            className="text-base font-semibold tracking-tight text-gray-900 dark:text-white"
          >
            {checksOn ? 'More checks for your data' : 'Turn on checks'}
          </h2>
          <p className="mt-0.5 max-w-2xl text-sm text-gray-600 dark:text-gray-400">
            {checksOn
              ? 'Checks that are off, with limits read from your submissions.'
              : 'No checks are on yet, so every submission looks clean. These fit your data: each limit is read from your submissions. The ones that would flag more than a tenth of them start unticked.'}
          </p>
        </div>
        <OtherWays assistantAllowed={assistantAllowed} onDescribe={onDescribe} onUseAssistant={onUseAssistant} />
      </div>

      {loading && !found ? (
        <p className="mt-4 flex items-center gap-2 text-sm text-gray-600 dark:text-gray-400">
          <Spinner size="sm" /> Reading your submissions…
        </p>
      ) : suggestions.length === 0 ? (
        <p className="mt-4 text-sm text-gray-600 dark:text-gray-400">
          {submissions === 0 && !checksOn
            ? 'Suggestions appear once submissions are in from Kobo.'
            : 'Nothing more to suggest from your data yet. Describe a check of your own, or ask Claude, ChatGPT or Gemini.'}
        </p>
      ) : (
        <>
          <table className="mt-4 w-full text-left text-sm">
            <caption className="sr-only">Suggested checks</caption>
            <thead className="border-b border-gray-200 text-xs font-medium text-gray-500 dark:border-gray-800 dark:text-gray-400">
              <tr>
                <th scope="col" className="w-8 py-2">
                  <span className="sr-only">Turn on</span>
                </th>
                <th scope="col" className="py-2 pr-4">
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    <span>Check</span>
                    {suggestions.length > 1 && (
                      <span className="flex items-center gap-2 font-normal">
                        {picked.size < suggestions.length && (
                          <button
                            type="button"
                            onClick={() => setPicked(new Set(suggestions.map((c) => c.key)))}
                            className="font-medium text-indigo-700 hover:underline dark:text-indigo-300"
                          >
                            Select all
                          </button>
                        )}
                        {picked.size > 0 && (
                          <button
                            type="button"
                            onClick={() => setPicked(new Set())}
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
                  Setting
                </th>
                <th scope="col" className="hidden whitespace-nowrap py-2 text-right sm:table-cell">
                  Would flag
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100 dark:divide-gray-800">
              {suggestions.map((check) => {
                const id = `suggested-${check.key}`;
                return (
                  <tr key={check.key} className="align-top">
                    <td className="py-2.5">
                      <input
                        id={id}
                        type="checkbox"
                        checked={picked.has(check.key)}
                        onChange={() => toggle(check.key)}
                        className="mt-0.5 h-4 w-4 rounded border-gray-300 text-indigo-600 focus:ring-indigo-600 dark:border-gray-600 dark:bg-gray-700"
                      />
                    </td>
                    <td className="py-2.5 pr-4">
                      <label htmlFor={id} className="font-medium text-gray-900 dark:text-white">
                        {check.title}
                      </label>
                      <p className="text-gray-600 dark:text-gray-400">{check.why}</p>
                      {/* On a phone, the other two columns go under the check. */}
                      <p className="mt-0.5 text-xs text-gray-500 sm:hidden dark:text-gray-400">
                        {check.setting} · would flag <WouldFlag check={check} of={submissions} />
                      </p>
                    </td>
                    <td className="hidden py-2.5 pr-4 text-gray-700 sm:table-cell dark:text-gray-300">
                      {check.setting}
                    </td>
                    <td className="hidden whitespace-nowrap py-2.5 text-right sm:table-cell">
                      <WouldFlag check={check} of={submissions} />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {found?.truncated && (
            <p className="mt-2 text-xs text-gray-500 dark:text-gray-400">
              Counted on the newest {submissions} submissions.
            </p>
          )}
        </>
      )}

      <div className="mt-4 flex flex-wrap items-center gap-2">
        {suggestions.length > 0 && (
          <Button
            variant="primary"
            disabled={chosen.length === 0 || busy !== null}
            loading={busy === 'apply'}
            onClick={() => change('apply', () => applySuggestedChecks(surveyId, chosen))}
          >
            Turn on {plural(chosen.length, 'check')}
          </Button>
        )}
        {checksOn || state.skipped ? (
          <Button variant="ghost" onClick={() => setAsked(false)} disabled={busy !== null}>
            Hide
          </Button>
        ) : (
          <Button
            variant="ghost"
            loading={busy === 'skip'}
            disabled={busy !== null}
            onClick={() => change('skip', () => skipSuggestedChecks(surveyId))}
          >
            Skip for now
          </Button>
        )}
      </div>
    </section>
  );
};

export default SuggestedChecks;
