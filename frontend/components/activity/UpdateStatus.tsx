import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useActivity } from '../../contexts/ActivityContext';
import { useNavigation } from '../../contexts/NavigationContext';
import { useSurvey } from '../../contexts/SurveyContext';
import { getKoboUpdates, KoboUpdates, RunSummary } from '../../services/activityApi';
import { ApiError } from '../../services/apiBase';
import { timeAgo } from '../../utils/timeAgo';
import Banner from '../ui/Banner';
import { AlertTriangleIcon, RefreshIcon } from '../ui/icons';
import { Spinner } from '../Spinner';

const busy = (run: RunSummary | null) => !!run && (run.status === 'queued' || run.status === 'running');

// Field Compass may have looked at Kobo since (and found nothing new):
// read the status again this often while the page stays open.
const STATUS_EVERY_MS = 5 * 60_000;

/**
 * A survey's updates from Kobo, for the pages that show its data. Field
 * Compass reads new submissions by itself (backend/services/kobo_updates.py);
 * the page says when it last did and offers a refresh for now. A pull's
 * progress and outcome are in the activity indicator in the top bar; the page
 * only re-reads its data once the pull's submissions are stored (`onLanded`),
 * automatic pulls included. Viewers can't refresh, so they see only when.
 */
export const useKoboUpdates = (onLanded?: () => void) => {
  const { selectedSurvey } = useSurvey();
  const { startPull, latestRunFor } = useActivity();
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState<string | null>(null);

  const surveyId = selectedSurvey?.survey_id;
  // A sample survey's submissions are made up: there is nothing to get from Kobo.
  const fromKobo = !selectedSurvey?.is_sample;
  const canPull = fromKobo && selectedSurvey?.permission !== 'viewer';
  const run = surveyId ? latestRunFor(surveyId) : null;
  const pulling = busy(run);

  // Undefined while unknown.
  const [status, setStatus] = useState<KoboUpdates | undefined>(undefined);
  const loadStatus = useCallback(() => {
    if (!surveyId) return () => undefined;
    let cancelled = false;
    getKoboUpdates(surveyId)
      .then((next) => !cancelled && setStatus(next))
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [surveyId]);

  useEffect(() => setStatus(undefined), [surveyId]);
  useEffect(() => {
    if (pulling) return;
    const stop = loadStatus();
    const timer = window.setInterval(loadStatus, STATUS_EVERY_MS);
    return () => {
      stop();
      window.clearInterval(timer);
    };
  }, [loadStatus, pulling]);

  // Fetching and checking are done once the run leaves queued/running: what
  // follows (AI review, transcripts) does not change these pages' counts.
  const onLandedRef = useRef(onLanded);
  onLandedRef.current = onLanded;
  const wasPulling = useRef<{ surveyId?: string; pulling: boolean }>({ surveyId, pulling });
  useEffect(() => {
    const before = wasPulling.current;
    wasPulling.current = { surveyId, pulling };
    if (before.surveyId === surveyId && before.pulling && !pulling) onLandedRef.current?.();
  }, [surveyId, pulling]);

  useEffect(() => setStartError(null), [surveyId]);

  const start = async () => {
    if (!surveyId) return;
    setStarting(true);
    setStartError(null);
    try {
      await startPull(surveyId);
    } catch (err) {
      // 409: a pull is already under way (an automatic one, maybe);
      // startPull tracks it, so the page shows it.
      if (!(err instanceof ApiError && err.status === 409)) {
        setStartError(err instanceof Error ? err.message : 'Could not refresh from Kobo.');
      }
    } finally {
      setStarting(false);
    }
  };

  return {
    run,
    pulling,
    starting,
    start,
    startError,
    clearStartError: () => setStartError(null),
    disabled: !surveyId,
    canPull,
    fromKobo,
    status,
  };
};

export type KoboUpdatesState = ReturnType<typeof useKoboUpdates>;

/** "Updated 12 min ago", kept current while the page stays open. */
const useMinuteTick = () => {
  const [, tick] = useState(0);
  useEffect(() => {
    const timer = window.setInterval(() => tick((n) => n + 1), 60_000);
    return () => window.clearInterval(timer);
  }, []);
};

/** "Re-checking 512 submissions…": the checks or settings changed (backend/services/rechecks.py). */
const recheckLabel = (run: RunSummary | null): string | null => {
  if (!busy(run) || run?.kind !== 'recheck') return null;
  const total = run.recheck?.total ?? 0;
  return total
    ? `Re-checking ${total.toLocaleString()} ${total === 1 ? 'submission' : 'submissions'}…`
    : 'Re-checking…';
};

const label = (updates: KoboUpdatesState): string | null => {
  const rechecking = recheckLabel(updates.run);
  if (rechecking) return rechecking;
  if (!updates.fromKobo) return null;
  if (updates.pulling) return 'Updating from Kobo…';
  const { status } = updates;
  if (!status) return null;
  if (status.stopped) return 'Automatic updates stopped';
  return status.checked_at ? `Updated ${timeAgo(status.checked_at)}` : 'Not updated from Kobo yet';
};

const explanation = (status: KoboUpdates | undefined): string | undefined => {
  if (!status) return undefined;
  const when = status.checked_at ? `Last read from Kobo ${new Date(status.checked_at).toLocaleString()}. ` : '';
  if (status.stopped) return `${when}${status.stopped.text}`;
  if (status.automatic) return `${when}New submissions come in by themselves, about every hour while they arrive.`;
  return `${when}Automatic updates are off for this survey: refresh to read Kobo now.`;
};

const busyLabel = (updates: KoboUpdatesState): string => {
  if (recheckLabel(updates.run)) return 'Re-checking the submissions: refresh from Kobo once it ends';
  return updates.pulling ? 'Updating from Kobo' : 'Refresh from Kobo now';
};

/**
 * When the data last came from Kobo, and a small refresh for now. Quiet on
 * purpose: Field Compass keeps the data up to date by itself.
 */
export const UpdateStatus: React.FC<{ updates: KoboUpdatesState }> = ({ updates }) => {
  useMinuteTick();
  const text = label(updates);
  const { status } = updates;
  const failing = !updates.pulling && !status?.stopped && status?.failing;
  return (
    <div className="flex items-center gap-1">
      {text && (
        <span
          className={`hidden text-xs sm:inline ${
            status?.stopped && !updates.pulling
              ? 'text-amber-700 dark:text-amber-400'
              : 'text-gray-500 dark:text-gray-400'
          }`}
          title={explanation(status)}
        >
          {text}
        </span>
      )}
      {failing && (
        <span
          className="text-amber-600 dark:text-amber-400"
          role="img"
          aria-label={`The last update failed: ${failing} Field Compass tries again later.`}
          title={`The last update failed: ${failing} Field Compass tries again later.`}
        >
          <AlertTriangleIcon className="h-3.5 w-3.5" />
        </span>
      )}
      {updates.canPull && (
        <button
          type="button"
          onClick={updates.start}
          disabled={updates.disabled || updates.pulling || updates.starting}
          className="rounded-md p-1.5 text-gray-500 hover:bg-gray-100 hover:text-gray-900 disabled:cursor-not-allowed disabled:opacity-60 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-white"
          aria-label={busyLabel(updates)}
          title={busyLabel(updates)}
        >
          {updates.pulling || updates.starting ? <Spinner size="sm" /> : <RefreshIcon className="h-4 w-4" />}
        </button>
      )}
    </div>
  );
};

/** Under the page title: why a refresh could not start, and why updates stopped. */
export const UpdateNotices: React.FC<{ updates: KoboUpdatesState }> = ({ updates }) => {
  const { navigate } = useNavigation();
  const stopped = updates.status?.stopped;
  return (
    <>
      {updates.startError && (
        <Banner tone="error" className="mt-3" onDismiss={updates.clearStartError}>
          {updates.startError}
        </Banner>
      )}
      {stopped && !updates.pulling && (
        <Banner tone="warning" className="mt-3">
          <p>
            <span className="font-medium">Automatic updates from Kobo have stopped.</span> {stopped.text}
          </p>
          {stopped.action === 'open_kobo_settings' && (
            <button
              type="button"
              onClick={() => navigate({ view: 'userSettings', tab: 'kobo' })}
              className="mt-1 text-sm font-medium underline underline-offset-2 hover:no-underline"
            >
              Open Kobo connection
            </button>
          )}
        </Banner>
      )}
    </>
  );
};

/**
 * What a page with no submissions says, instead of which button to press:
 * they come in by themselves.
 */
export const noSubmissionsYet = (updates: KoboUpdatesState): string => {
  if (updates.pulling) return 'Getting your submissions from Kobo…';
  const { status } = updates;
  if (status?.stopped) return 'Automatic updates from Kobo have stopped: see the note above.';
  if (status && !status.checked_at)
    return status.automatic
      ? 'They come in from Kobo by themselves, in a few minutes.'
      : 'Automatic updates are off for this survey: refresh to get them from Kobo.';
  if (status && !status.automatic) return 'Kobo had none at the last update. Refresh to look again.';
  return 'Kobo has none yet. New ones show up here by themselves.';
};
