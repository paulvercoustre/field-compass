import React, { useMemo, useRef, useState } from 'react';
import { FormIndex } from './formQuestions';

interface FormulaEditorProps {
  value: string;
  onChange: (value: string) => void;
  form: FormIndex;
  /** Shown as the field's accessible name. */
  label?: string;
  invalid?: boolean;
}

interface Suggestion {
  insert: string;
  title: string;
  detail?: string;
}

const MAX_SUGGESTIONS = 8;

/** What to offer at the caret: a question after `${`, an option inside `selected(${q}, '`. */
function suggestionsAt(text: string, form: FormIndex): { replace: number; items: Suggestion[] } | null {
  const question = /\$\{([\w.-]*)$/.exec(text);
  if (question) {
    const typed = question[1].toLowerCase();
    const items = form.questions
      .filter((q) => q.name.toLowerCase().includes(typed) || q.label.toLowerCase().includes(typed))
      .sort((a, b) => Number(!a.name.toLowerCase().startsWith(typed)) - Number(!b.name.toLowerCase().startsWith(typed)))
      .slice(0, MAX_SUGGESTIONS)
      .map((q) => ({ insert: `${q.name}}`, title: q.name, detail: `${q.type} · ${q.label}` }));
    return { replace: question[1].length, items };
  }
  const option = /(?:selected\(\s*\$\{([^}]+)\}\s*,|\$\{([^}]+)\}\s*!?=)\s*(['"])([^'"]*)$/.exec(text);
  if (option) {
    const target = form.byName.get((option[1] ?? option[2]).trim());
    if (!target || target.choices.length === 0) return null;
    const typed = option[4].toLowerCase();
    const quoteChar = option[3];
    const items = target.choices
      .filter((c) => !(c.name.includes("'") && c.name.includes('"')))
      .filter((c) => c.name.toLowerCase().includes(typed) || c.label.toLowerCase().includes(typed))
      .slice(0, MAX_SUGGESTIONS)
      .map((c) => {
        const q = c.name.includes(quoteChar) ? (quoteChar === "'" ? '"' : "'") : quoteChar;
        return { insert: `${q}${c.name}${q}`, title: c.name, detail: c.label };
      });
    return { replace: option[4].length + 1, items };
  }
  return null;
}

const REFERENCE: [string, string][] = [
  ["${q} = 'code'", 'an answer, a choice code'],
  ["selected(${q}, 'code')", 'the option was ticked'],
  ['count-selected(${q})', 'how many options were ticked'],
  ['and · or · not(…)', 'group with brackets'],
  ['+ - * div mod', 'arithmetic'],
  ['coalesce(${q}, 0)', '0 when there is no answer'],
  ['if(cond, a, b) · min() · max() · round()', 'values'],
  ['sum(${q}) · count(${repeat})', 'across a repeat'],
  ["today() · date('2026-01-31')", 'dates'],
  ["is-blank(${q}) · dont-know(${q}) · ${q} = ''", 'answers nobody gave'],
];

/**
 * The formula itself, in XLSForm: as in a Kobo `relevant`, and true when
 * there is a problem. Typing `${` offers the form's questions; a quote after
 * `selected(${q},` or `${q} =` offers its options.
 */
const FormulaEditor: React.FC<FormulaEditorProps> = ({ value, onChange, form, label = 'Formula', invalid }) => {
  const area = useRef<HTMLTextAreaElement>(null);
  const [caret, setCaret] = useState(0);
  const [active, setActive] = useState(0);
  const [dismissed, setDismissed] = useState(false);
  const [showReference, setShowReference] = useState(false);

  const offer = useMemo(
    () => (dismissed ? null : suggestionsAt(value.slice(0, caret), form)),
    [value, caret, form, dismissed]
  );
  const items = offer?.items ?? [];

  const accept = (item: Suggestion) => {
    if (!offer) return;
    const start = caret - offer.replace;
    const next = value.slice(0, start) + item.insert + value.slice(caret);
    const position = start + item.insert.length;
    onChange(next);
    setCaret(position);
    requestAnimationFrame(() => {
      area.current?.focus();
      area.current?.setSelectionRange(position, position);
    });
  };

  const onKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (items.length === 0) return;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      setActive((current) => (current + (event.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length);
    } else if (event.key === 'Enter' || event.key === 'Tab') {
      event.preventDefault();
      accept(items[Math.min(active, items.length - 1)]);
    } else if (event.key === 'Escape') {
      setDismissed(true);
    }
  };

  return (
    <div className="relative">
      <textarea
        ref={area}
        aria-label={label}
        aria-invalid={invalid || undefined}
        value={value}
        rows={3}
        maxLength={4000}
        spellCheck={false}
        placeholder="${sampling_category} = 'processor' and not(selected(${activities}, 'distil'))"
        onChange={(e) => {
          onChange(e.target.value);
          setCaret(e.target.selectionStart);
          setActive(0);
          setDismissed(false);
        }}
        onSelect={(e) => setCaret(e.currentTarget.selectionStart)}
        onKeyDown={onKeyDown}
        onBlur={() => setTimeout(() => setDismissed(true), 150)}
        onFocus={() => setDismissed(false)}
        className={`block w-full rounded-md border bg-white px-3 py-2 font-mono text-sm text-gray-900 shadow-xs placeholder-gray-400 focus:outline-none focus:ring-2 dark:bg-gray-900 dark:text-white ${
          invalid
            ? 'border-red-400 focus:border-red-500 focus:ring-red-500 dark:border-red-700'
            : 'border-gray-300 focus:border-indigo-500 focus:ring-indigo-500 dark:border-gray-700'
        }`}
      />
      {items.length > 0 && (
        <ul
          role="listbox"
          aria-label="Suggestions"
          className="absolute z-20 mt-1 max-h-64 w-full overflow-y-auto rounded-md border border-gray-200 bg-white py-1 text-sm shadow-lg dark:border-gray-700 dark:bg-gray-900"
        >
          {items.map((item, index) => (
            <li
              key={item.title}
              role="option"
              aria-selected={index === active}
              onMouseDown={(e) => {
                e.preventDefault();
                accept(item);
              }}
              className={`flex cursor-pointer items-baseline gap-2 px-3 py-1.5 ${
                index === active ? 'bg-indigo-50 dark:bg-indigo-950' : 'hover:bg-gray-50 dark:hover:bg-gray-800'
              }`}
            >
              <span className="font-mono text-gray-900 dark:text-white">{item.title}</span>
              {item.detail && <span className="truncate text-xs text-gray-500 dark:text-gray-400">{item.detail}</span>}
            </li>
          ))}
        </ul>
      )}
      <div className="mt-1 flex justify-between gap-2 text-xs text-gray-500 dark:text-gray-400">
        <span>
          Type <code className="font-mono">{'${'}</code> for a question. True means flagged.
        </span>
        <button
          type="button"
          onClick={() => setShowReference((shown) => !shown)}
          className="font-medium text-indigo-600 hover:text-indigo-500 dark:text-indigo-400"
          aria-expanded={showReference}
        >
          {showReference ? 'Hide reference' : 'Reference'}
        </button>
      </div>
      {showReference && (
        <dl className="mt-2 grid grid-cols-1 gap-x-4 gap-y-1 rounded-md bg-gray-50 p-3 text-xs sm:grid-cols-[auto_1fr] dark:bg-gray-950">
          {REFERENCE.map(([syntax, meaning]) => (
            <React.Fragment key={syntax}>
              <dt className="font-mono text-gray-800 dark:text-gray-200">{syntax}</dt>
              <dd className="text-gray-500 dark:text-gray-400">{meaning}</dd>
            </React.Fragment>
          ))}
          <dd className="text-gray-500 sm:col-span-2 dark:text-gray-400">
            A check never fires on a question that wasn't asked, was left blank or answered don't know, unless the
            formula tests for that with is-blank(), dont-know() or = ''.
          </dd>
        </dl>
      )}
    </div>
  );
};

export default FormulaEditor;
