import React from 'react';
import { AlertTriangleIcon, CheckCircleIcon, ChevronDownIcon, CloseIcon, FlagIcon } from '../ui/icons';

interface NoticeAction {
  label: string;
  onClick: () => void;
  disabled?: boolean;
}

/** One thing to know or do about the open survey or the account. */
export interface Notice {
  id: string;
  tone: 'next' | 'warning' | 'done';
  text: React.ReactNode;
  /** The same in a few words, for the one line a phone has. */
  short: string;
  /** What went wrong with an action, in place of the text. */
  error?: string | null;
  actions: NoticeAction[];
  /** What the close button does, and its name when "Dismiss" doesn't say enough. */
  onDismiss: () => void;
  dismissLabel?: string;
}

const ICONS = {
  next: <FlagIcon className="h-4 w-4 flex-shrink-0 text-indigo-600 dark:text-indigo-400" />,
  warning: <AlertTriangleIcon className="h-4 w-4 flex-shrink-0 text-amber-700 dark:text-amber-400" />,
  done: <CheckCircleIcon className="h-4 w-4 flex-shrink-0 text-emerald-700 dark:text-emerald-400" />,
};

interface NoticeLineProps {
  notice: Notice;
  /** In few words on a phone: the only notice showing, on one line. */
  brief?: boolean;
  /** Notices behind this one; with a handler, a button that shows or hides them. */
  more?: number;
  open?: boolean;
  onToggle?: () => void;
}

/** One notice: what it is, what to do about it, and a way to be rid of it. */
const NoticeLine: React.FC<NoticeLineProps> = ({ notice, brief = false, more = 0, open = false, onToggle }) => (
  <div
    className={`flex items-center gap-x-3 gap-y-1 py-1 pl-4 pr-2 text-[13px] md:pl-6 md:pr-4 ${brief ? '' : 'flex-wrap md:flex-nowrap'}`}
  >
    <p className="flex min-h-8 min-w-0 flex-1 items-center gap-2 text-gray-900 dark:text-white">
      {ICONS[notice.tone]}
      {notice.error ? (
        <span role="alert" className="text-red-700 dark:text-red-300">
          {notice.error}
        </span>
      ) : brief ? (
        <>
          <span className="truncate md:hidden">{notice.short}</span>
          <span className="hidden md:inline">{notice.text}</span>
        </>
      ) : (
        <span>{notice.text}</span>
      )}
    </p>
    <div className="flex flex-shrink-0 items-center gap-1">
      {notice.actions.map((action) => (
        <button
          key={action.label}
          type="button"
          onClick={action.onClick}
          disabled={action.disabled}
          className="min-h-8 rounded px-1.5 font-medium text-indigo-700 hover:underline disabled:opacity-60 dark:text-indigo-300"
        >
          {action.label}
        </button>
      ))}
      {onToggle && (
        <button
          type="button"
          onClick={onToggle}
          aria-expanded={open}
          className="flex min-h-8 items-center gap-0.5 whitespace-nowrap rounded px-1.5 text-gray-600 hover:text-gray-900 dark:text-gray-400 dark:hover:text-white"
        >
          {open ? 'Fewer' : `${more} more`}
          <ChevronDownIcon className={`h-3.5 w-3.5 ${open ? 'rotate-180' : ''}`} />
        </button>
      )}
      <button
        type="button"
        onClick={notice.onDismiss}
        aria-label={notice.dismissLabel ?? 'Dismiss'}
        title={notice.dismissLabel ?? 'Dismiss'}
        className="flex h-8 w-8 items-center justify-center rounded text-gray-500 hover:bg-gray-200/60 hover:text-gray-900 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-white"
      >
        <CloseIcon className="h-4 w-4" />
      </button>
    </div>
  </div>
);

export default NoticeLine;
