import React, { useEffect, useState } from 'react';
import { getKoboUpdates, KoboUpdates, setKoboUpdates } from '../../services/activityApi';

interface KoboUpdatesSectionProps {
  surveyId: string;
  onError: (message: string | null) => void;
  onSuccess: (message: string) => void;
}

/**
 * Whether the survey updates from Kobo by itself: on unless its owner turns
 * it off (backend/services/kobo_updates.py). Off, it updates only when
 * someone refreshes it.
 */
const KoboUpdatesSection: React.FC<KoboUpdatesSectionProps> = ({ surveyId, onError, onSuccess }) => {
  const [status, setStatus] = useState<KoboUpdates | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setStatus(null);
    getKoboUpdates(surveyId)
      .then((next) => !cancelled && setStatus(next))
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [surveyId]);

  const toggle = async (enabled: boolean) => {
    setSaving(true);
    onError(null);
    try {
      setStatus(await setKoboUpdates(surveyId, enabled));
      onSuccess(
        enabled
          ? 'Automatic updates turned on: the survey updates from Kobo now, then by itself.'
          : 'Automatic updates turned off: the survey updates only when someone refreshes it.'
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : 'Could not change automatic updates');
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="bg-white dark:bg-gray-900 p-5 rounded-xl border border-gray-200 dark:border-gray-800 shadow-card">
      <div className="mb-3">
        <h2 className="text-base font-semibold tracking-tight text-gray-900 dark:text-white">Updates from Kobo</h2>
      </div>
      <div className="flex items-start">
        <div className="flex h-5 items-center">
          <input
            id="kobo-updates-enabled"
            type="checkbox"
            disabled={!status || !status.can_change || saving}
            checked={status?.enabled ?? true}
            onChange={(e) => toggle(e.target.checked)}
            className="h-4 w-4 rounded border-gray-300 text-indigo-600 focus:ring-indigo-600 dark:border-gray-600 dark:bg-gray-700"
          />
        </div>
        <div className="ml-3">
          <label htmlFor="kobo-updates-enabled" className="text-sm font-medium text-gray-900 dark:text-white">
            Update from Kobo automatically
          </label>
          <p className="text-xs text-gray-500 dark:text-gray-400">
            New and edited submissions come in by themselves: every hour while they are arriving, then less often once
            they stop. Uses the survey owner&apos;s Kobo connection. Turned off, the survey updates only when someone
            refreshes it.
          </p>
          {status?.enabled && !status.automatic && (
            <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
              Automatic updates are switched off on this server, so this survey updates when someone refreshes it.
            </p>
          )}
          {status?.stopped && (
            <p className="mt-1 text-xs text-amber-700 dark:text-amber-400">
              Stopped: {status.stopped.text}
              {status.can_change && ' Turning this off and on again tries once more.'}
            </p>
          )}
          {status && !status.can_change && (
            <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
              Only the survey owner can turn automatic updates on or off.
            </p>
          )}
        </div>
      </div>
    </section>
  );
};

export default KoboUpdatesSection;
