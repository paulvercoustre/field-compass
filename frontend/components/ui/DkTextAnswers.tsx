import React, { useState } from 'react';
import FieldLabel from './FieldLabel';
import { CORE_IDENTIFIER_HINTS } from '../../constants/coreIdentifiers';

interface DkTextAnswersProps {
  answers: string[];
  onChange: (answers: string[]) => void;
  readOnly?: boolean;
}

/**
 * The answers to text questions this survey counts as "don't know", e.g.
 * `ne sait pas`.
 *
 * Typed in, not picked from the form: they are what enumerators write, which
 * no form lists. Kept apart from the answer options, whose codes mean what
 * the form says they mean.
 */
const DkTextAnswers: React.FC<DkTextAnswersProps> = ({ answers, onChange, readOnly = false }) => {
  const [typed, setTyped] = useState('');
  const answer = typed.trim();
  const canAdd = answer !== '' && !answers.some((existing) => existing.toLowerCase() === answer.toLowerCase());

  const add = () => {
    if (!canAdd) return;
    onChange([...answers, answer]);
    setTyped('');
  };

  const chosenAnswers =
    answers.length > 0 ? (
      <div className="flex flex-wrap gap-2 mb-2">
        {answers.map((value) => (
          <span
            key={value}
            className="inline-flex items-center gap-1 pl-2 pr-1.5 py-0.5 bg-indigo-50 dark:bg-indigo-500/10 text-indigo-700 dark:text-indigo-300 ring-1 ring-inset ring-indigo-600/15 dark:ring-indigo-400/20 rounded-md text-sm"
          >
            {value}
            {!readOnly && (
              <button
                type="button"
                onClick={() => onChange(answers.filter((existing) => existing !== value))}
                aria-label={`Remove ${value}`}
                className="text-indigo-600 dark:text-indigo-300 hover:text-indigo-900 dark:hover:text-white"
              >
                ×
              </button>
            )}
          </span>
        ))}
      </div>
    ) : (
      <p className="text-sm text-gray-500 mb-2">
        {readOnly ? '—' : 'None set — text answers count only when they match one of the codes here.'}
      </p>
    );

  // Three children, matching the field-grid rows: label, control, extras.
  return (
    <div className="field-cell">
      <FieldLabel hint={CORE_IDENTIFIER_HINTS.dk_text_values}>Don't know — text answers</FieldLabel>
      <div>
        {readOnly ? (
          chosenAnswers
        ) : (
          <div className="flex gap-2 mb-2">
            <input
              type="text"
              maxLength={100}
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  add();
                }
              }}
              placeholder="Add an answer, e.g. ne sait pas"
              aria-label="Add a don't-know text answer"
              className="min-w-0 flex-1 px-3 py-2 bg-white dark:bg-gray-900 border border-gray-300 dark:border-gray-700 rounded-md shadow-xs text-gray-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-indigo-500"
            />
            <button
              type="button"
              onClick={add}
              disabled={!canAdd}
              className="flex-shrink-0 px-3 py-2 text-sm font-medium bg-white text-gray-900 border border-gray-300 shadow-xs rounded-md hover:bg-gray-50 dark:bg-gray-900 dark:text-gray-100 dark:border-gray-700 dark:hover:bg-gray-800 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              Add
            </button>
          </div>
        )}
      </div>
      <div>{!readOnly && chosenAnswers}</div>
    </div>
  );
};

export default DkTextAnswers;
