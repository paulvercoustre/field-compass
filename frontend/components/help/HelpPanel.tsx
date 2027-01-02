import React, { useEffect, useRef, useState } from 'react';
import { GETTING_STARTED, PAGE_HELP } from '../../constants/help';
import { useSetup } from '../../contexts/SetupContext';
import { useSurvey } from '../../contexts/SurveyContext';
import { View } from '../../contexts/NavigationContext';
import { CloseIcon } from '../ui/icons';

/**
 * Help about the page that's open, beside it, only when asked for: three
 * lines on what the page is for, and the way back to the setup steps. It
 * never opens by itself.
 */
const HelpPanel: React.FC<{ view: View; onClose: () => void }> = ({ view, onClose }) => {
  const { surveys, selectedSurvey } = useSurvey();
  const setup = useSetup();
  const help = surveys.length === 0 ? GETTING_STARTED : (PAGE_HELP[view] ?? GETTING_STARTED);
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => closeRef.current?.focus(), []);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const [shown, setShown] = useState(false);
  const canSetUp = selectedSurvey && selectedSurvey.permission !== 'viewer' && setup?.hidden;

  return (
    <aside
      aria-labelledby="help-title"
      className="fixed inset-0 z-40 flex flex-col gap-4 overflow-y-auto bg-white p-5 md:static md:z-auto md:w-80 md:flex-shrink-0 md:border-l md:border-gray-200 dark:bg-gray-950 md:dark:border-gray-800"
    >
      <div className="flex items-center justify-between gap-3">
        <h2 id="help-title" className="text-base font-semibold text-gray-900 dark:text-white">
          {help.title}
        </h2>
        <button
          ref={closeRef}
          type="button"
          onClick={onClose}
          aria-label="Close help"
          className="inline-flex h-8 w-8 items-center justify-center rounded-md text-gray-500 hover:bg-gray-100 hover:text-gray-900 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-white"
        >
          <CloseIcon />
        </button>
      </div>
      <ul className="flex flex-col gap-3 text-sm text-gray-700 dark:text-gray-300">
        {help.lines.map((line) => (
          <li key={line} className="flex gap-2.5">
            <span className="mt-[7px] h-1.5 w-1.5 flex-shrink-0 rounded-full bg-indigo-500" aria-hidden="true" />
            {line}
          </li>
        ))}
      </ul>
      {canSetUp && (
        <button
          type="button"
          onClick={() => {
            setup.show();
            setShown(true);
          }}
          className="self-start text-sm font-medium text-indigo-700 hover:underline dark:text-indigo-300"
        >
          See the setup steps
        </button>
      )}
      {shown && !canSetUp && (
        <p role="status" className="text-sm text-gray-600 dark:text-gray-400">
          The next step is in the bell, at the top of the page.
        </p>
      )}
    </aside>
  );
};

export default HelpPanel;
