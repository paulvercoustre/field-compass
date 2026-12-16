import React, { useState } from 'react';
import { Backlog } from '../../services/openAnswersApi';
import Button from '../ui/Button';
import Dialog from '../ui/Dialog';

const count = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

interface ConsentDialogProps {
  open: boolean;
  busy: boolean;
  hasAudio: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

/** Once per survey: where recordings and answers go, and that consent allows it. */
export const ConsentDialog: React.FC<ConsentDialogProps> = ({ open, busy, hasAudio, onConfirm, onCancel }) => {
  const [agreed, setAgreed] = useState(false);
  return (
    <Dialog
      open={open}
      title="Send answers to AI services?"
      onClose={onCancel}
      busy={busy}
      actions={
        <>
          <Button variant="secondary" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button onClick={onConfirm} disabled={!agreed || busy}>
            {busy ? 'Turning it on…' : 'Turn on'}
          </Button>
        </>
      }
    >
      <ul className="list-disc space-y-1.5 pl-5 text-sm text-gray-700 dark:text-gray-300">
        {hasAudio && (
          <li>
            <span className="font-medium text-gray-900 dark:text-gray-100">Recordings</span> go to ElevenLabs, to be
            transcribed.
          </li>
        )}
        <li>
          <span className="font-medium text-gray-900 dark:text-gray-100">
            Typed answers{hasAudio ? ' and transcripts' : ''}
          </span>{' '}
          go to an AI provider, to be translated and reviewed.
        </li>
        <li>
          Questions asking for personal information (PII), such as names or phone numbers, are left out. You can change
          which questions are sent.
        </li>
      </ul>
      <label className="mt-4 flex items-start gap-2.5 rounded-lg border border-gray-200 p-3 text-sm text-gray-800 dark:border-gray-700 dark:text-gray-200">
        <input
          type="checkbox"
          checked={agreed}
          onChange={(e) => setAgreed(e.target.checked)}
          className="mt-0.5 h-4 w-4 rounded border-gray-300 text-indigo-600 focus:ring-indigo-600 dark:border-gray-600 dark:bg-gray-700"
        />
        Respondents’ consent and my organisation’s data agreements allow this.
      </label>
    </Dialog>
  );
};

interface AnswersInDialogProps {
  backlog: Backlog | null;
  busy: boolean;
  /** True when answering as part of saving new settings (closing leaves nothing saved). */
  savingPending?: boolean;
  /** The language answers are translated into, by name. */
  languageName: string;
  onChoose: (choice: 'all' | 'new_only') => void;
  onClose: () => void;
}

/** The answers already in need more than fits this month: all of them now, or only new ones. */
export const AnswersInDialog: React.FC<AnswersInDialogProps> = ({
  backlog,
  busy,
  savingPending = false,
  languageName,
  onChoose,
  onClose,
}) => {
  if (!backlog) return null;
  const rows: Array<[string, string]> = [];
  if (backlog.transcribe.count) {
    rows.push([
      `Transcribe ${count(backlog.transcribe.count, 'recording')}`,
      `about ${count(backlog.transcribe.minutes, 'minute')}`,
    ]);
  }
  if (backlog.translate.count) {
    rows.push([`Translate ${count(backlog.translate.count, 'answer')}`, `into ${languageName}`]);
  }
  if (backlog.review.count) rows.push([`Review ${count(backlog.review.count, 'submission')}`, 'with AI']);

  const over: string[] = [];
  if (!backlog.transcribe.fits && backlog.transcribe.left !== null) {
    over.push(`${count(Math.floor(backlog.transcribe.left), 'minute')} of transcription`);
  }
  if (!backlog.translate.fits && backlog.translate.left !== null) {
    over.push(count(backlog.translate.left, 'translation'));
  }
  if (!backlog.review.fits && backlog.review.left !== null) over.push(count(backlog.review.left, 'AI review'));
  const ownKey = [backlog.transcribe, backlog.translate, backlog.review].some((p) => !p.fits && p.left === null);

  return (
    <Dialog
      open
      title={`Do the ${count(backlog.submissions, 'submission')} already in too?`}
      onClose={onClose}
      busy={busy}
      actions={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            {savingPending ? 'Back to questions' : 'Cancel'}
          </Button>
          <Button variant="secondary" onClick={() => onChoose('new_only')} disabled={busy}>
            Only new answers
          </Button>
          <Button onClick={() => onChoose('all')} disabled={busy}>
            Do all of them
          </Button>
        </>
      }
    >
      <p className="text-sm text-gray-700 dark:text-gray-300">
        {savingPending
          ? 'Nothing is saved yet. Choose what happens to the submissions already here:'
          : 'New answers are done as they come in. For the ones already here:'}
      </p>
      <table className="mt-3 w-full text-sm tabular-nums">
        <tbody>
          {rows.map(([what, detail]) => (
            <tr key={what} className="border-b border-gray-100 last:border-0 dark:border-gray-800">
              <th scope="row" className="py-2 text-left font-medium text-gray-900 dark:text-gray-100">
                {what}
              </th>
              <td className="py-2 text-right text-gray-600 dark:text-gray-400">{detail}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {over.length > 0 && (
        <p className="mt-3 rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-900/30 dark:text-amber-100">
          That’s more than this month’s included usage ({over.join(', ')} left). The rest waits until next month, or
          runs on your own key.
        </p>
      )}
      {ownKey && (
        <p className="mt-3 text-sm text-gray-600 dark:text-gray-400">It runs on your own key, which you pay for.</p>
      )}
      <p className="mt-3 text-xs text-gray-500 dark:text-gray-400">
        {savingPending
          ? '“Only new answers” saves your chosen questions and skips existing submissions; only answers arriving from now on will be processed. You can do the rest later, from More.'
          : 'You can do the rest later, from More.'}
      </p>
    </Dialog>
  );
};
