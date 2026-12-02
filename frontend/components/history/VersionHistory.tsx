import React, { useId, useState } from 'react';
import { TextVersion } from '../../services/transcriptionApi';

type Kind = 'transcript' | 'translation';

/** Who or what made a version, in words. */
export const versionSource = (version: TextVersion, kind: Kind): string => {
  if (version.text == null) return version.origin === 'kobo' ? 'Removed in Kobo' : 'Removed';
  if (version.origin === 'field_compass') {
    const made = kind === 'transcript' ? 'Transcribed by Field Compass' : 'Translated by Field Compass';
    return version.user_name ? `${made} (started by ${version.user_name})` : made;
  }
  switch (version.kobo_action) {
    case 'automatic_google_transcription':
      return 'Kobo’s automatic transcription';
    case 'automatic_google_translation':
      return 'Kobo’s automatic translation';
    case 'manual_transcription':
    case 'manual_translation':
      return 'Saved in Kobo';
    default:
      return 'From Kobo';
  }
};

const when = (iso: string | null) =>
  iso
    ? new Date(iso).toLocaleString(undefined, {
        day: 'numeric',
        month: 'short',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
      })
    : '';

interface VersionHistoryProps {
  /** Newest first, as the API sends them. */
  versions: TextVersion[] | undefined;
  kind: Kind;
}

/**
 * Every text an answer's transcript or translation has had, newest first,
 * behind a disclosure. Nothing when there is only the current one.
 */
const VersionHistory: React.FC<VersionHistoryProps> = ({ versions, kind }) => {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  if (!versions || versions.length < 2) return null;
  return (
    <div className="text-xs">
      <button
        type="button"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        aria-controls={panelId}
        className="inline-flex items-center gap-1 font-medium text-gray-600 hover:text-gray-900 focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 dark:text-gray-400 dark:hover:text-white"
      >
        <svg
          className={`h-3 w-3 transition-transform ${open ? 'rotate-90' : ''}`}
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth={2.5}
          aria-hidden="true"
        >
          <path d="m9 6 6 6-6 6" />
        </svg>
        {kind === 'transcript' ? 'Transcript history' : 'Translation history'} · {versions.length} versions
      </button>
      {open && (
        <ol id={panelId} className="mt-1.5 space-y-2 border-l-2 border-gray-200 pl-3 dark:border-gray-700">
          {versions.map((version, index) => (
            <li key={version.version_id}>
              <p className="text-gray-500 dark:text-gray-400">
                <span className="font-medium text-gray-700 dark:text-gray-300">{versionSource(version, kind)}</span>
                {version.made_at && <> · {when(version.made_at)}</>}
                {index === 0 && (
                  <span className="ml-1.5 rounded bg-gray-100 px-1.5 py-px text-[11px] font-medium text-gray-700 dark:bg-gray-800 dark:text-gray-300">
                    Current
                  </span>
                )}
                {version.of_earlier_text && (
                  <span className="ml-1.5 text-amber-700 dark:text-amber-300">made from an earlier transcript</span>
                )}
              </p>
              {version.text != null && (
                <p
                  className={`mt-0.5 whitespace-pre-wrap text-[13px] leading-snug ${
                    index === 0 ? 'text-gray-800 dark:text-gray-200' : 'text-gray-600 dark:text-gray-400'
                  }`}
                >
                  {version.text}
                </p>
              )}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
};

export default VersionHistory;
