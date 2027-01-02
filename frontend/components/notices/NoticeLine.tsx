import React from 'react';
import { AlertTriangleIcon, CheckCircleIcon, CloseIcon, FlagIcon } from '../ui/icons';

interface NoticeAction {
  label: string;
  onClick: () => void;
  disabled?: boolean;
  /** Opens another page, so the list of notices closes behind it. */
  leads?: boolean;
}

/** One thing to know or do about the open survey or the account. */
export interface Notice {
  id: string;
  tone: 'next' | 'warning' | 'done';
  text: string;
  /** What went wrong with an action, in place of the text. */
  error?: string | null;
  actions: NoticeAction[];
  /** What the close button does, and its name when "Dismiss" doesn't say enough. */
  onDismiss: () => void;
  dismissLabel?: string;
}

const ICONS = {
  next: <FlagIcon className="h-4 w-4 text-indigo-600 dark:text-indigo-400" />,
  warning: <AlertTriangleIcon className="h-4 w-4 text-amber-700 dark:text-amber-400" />,
  done: <CheckCircleIcon className="h-4 w-4 text-emerald-700 dark:text-emerald-400" />,
};

/** One notice: what it is, what to do about it, and a way to be rid of it. */
const NoticeLine: React.FC<{ notice: Notice; onLeave?: () => void }> = ({ notice, onLeave }) => (
  <div className="flex gap-3 py-2 pl-4 pr-2 text-sm">
    <span className="flex h-8 flex-shrink-0 items-center">{ICONS[notice.tone]}</span>
    <div className="min-w-0 flex-1 pt-1.5">
      {notice.error ? (
        <p role="alert" className="text-red-700 dark:text-red-300">
          {notice.error}
        </p>
      ) : (
        <p className="font-medium text-gray-900 dark:text-white">{notice.text}</p>
      )}
      {notice.actions.length > 0 && (
        <div className="flex flex-wrap gap-x-4">
          {notice.actions.map((action) => (
            <button
              key={action.label}
              type="button"
              onClick={() => {
                if (action.leads) onLeave?.();
                action.onClick();
              }}
              disabled={action.disabled}
              className="min-h-8 rounded font-medium text-indigo-700 hover:underline disabled:opacity-60 dark:text-indigo-300"
            >
              {action.label}
            </button>
          ))}
        </div>
      )}
    </div>
    <button
      type="button"
      onClick={notice.onDismiss}
      aria-label={notice.dismissLabel ?? 'Dismiss'}
      title={notice.dismissLabel ?? 'Dismiss'}
      className="flex h-8 w-8 flex-shrink-0 items-center justify-center rounded text-gray-500 hover:bg-gray-200/60 hover:text-gray-900 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-white"
    >
      <CloseIcon className="h-4 w-4" />
    </button>
  </div>
);

export default NoticeLine;
