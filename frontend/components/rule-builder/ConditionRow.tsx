import React from 'react';
import { COMPARING, Condition, MULTI_CODE, Op, VALUELESS, opLabel, opsFor } from '../../utils/checkFormula';
import { FormIndex, FormQuestion } from './formQuestions';

interface ConditionRowProps {
  condition: Condition;
  form: FormIndex;
  /** The questions this check may read: the main form, plus one repeat's when it runs per entry. */
  questions: FormQuestion[];
  onChange: (condition: Condition) => void;
  onRemove: () => void;
  canRemove: boolean;
}

const control =
  'h-9 min-w-0 rounded-md border border-gray-300 bg-white px-2.5 text-sm text-gray-900 shadow-xs focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 dark:border-gray-700 dark:bg-gray-900 dark:text-white';

const questionOption = (q: FormQuestion) => (
  <option key={q.name} value={q.name} title={q.label}>
    {q.label && q.label !== q.name ? `${q.name} — ${q.label.slice(0, 60)}` : q.name}
  </option>
);

/** Choice codes ticked on and off, for "includes any of", "is one of" and "is none of". */
const CodePicker: React.FC<{
  question: FormQuestion;
  value: string;
  onChange: (value: string) => void;
}> = ({ question, value, onChange }) => {
  const picked = value
    .split(',')
    .map((code) => code.trim())
    .filter(Boolean);
  const toggle = (code: string) =>
    onChange((picked.includes(code) ? picked.filter((c) => c !== code) : [...picked, code]).join(', '));
  return (
    <div className="flex min-w-0 flex-1 flex-wrap gap-1" role="group" aria-label="Options">
      {question.choices.map((choice) => {
        const on = picked.includes(choice.name);
        return (
          <button
            key={choice.name}
            type="button"
            aria-pressed={on}
            onClick={() => toggle(choice.name)}
            title={choice.name}
            className={`rounded-full border px-2 py-0.5 text-xs ${
              on
                ? 'border-indigo-500 bg-indigo-50 text-indigo-700 dark:border-indigo-400 dark:bg-indigo-950 dark:text-indigo-200'
                : 'border-gray-300 text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:text-gray-300 dark:hover:bg-gray-800'
            }`}
          >
            {choice.label}
          </button>
        );
      })}
    </div>
  );
};

/** One condition: a question, what to test, and the value or question to test it against. */
const ConditionRow: React.FC<ConditionRowProps> = ({ condition, form, questions, onChange, onRemove, canRemove }) => {
  const question = form.byName.get(condition.question);
  const kind = question?.kind ?? 'text';
  const ops = opsFor(kind);

  const setQuestion = (name: string) => {
    const next = form.byName.get(name);
    const nextOps = opsFor(next?.kind ?? 'text');
    onChange({
      question: name,
      // A first pick takes the question's usual test; a change of question keeps it when it fits.
      op: condition.question && nextOps.includes(condition.op) ? condition.op : nextOps[0],
      value: '',
      compareTo: 'value',
    });
  };

  const setOp = (op: Op) =>
    onChange({
      ...condition,
      op,
      value: VALUELESS.has(op) || MULTI_CODE.has(op) !== MULTI_CODE.has(condition.op) ? '' : condition.value,
      compareTo: COMPARING.has(op) ? condition.compareTo : 'value',
    });

  const comparable = questions.filter((q) => q.name !== condition.question && q.kind === kind);

  const valueInput = () => {
    if (VALUELESS.has(condition.op)) return null;
    if (condition.compareTo === 'question') {
      return (
        <select
          aria-label="Other question"
          value={condition.value}
          onChange={(e) => onChange({ ...condition, value: e.target.value })}
          className={`${control} flex-1`}
        >
          <option value="">Choose a question…</option>
          {comparable.map(questionOption)}
        </select>
      );
    }
    if (question && question.choices.length > 0 && MULTI_CODE.has(condition.op)) {
      return (
        <CodePicker
          question={question}
          value={condition.value}
          onChange={(value) => onChange({ ...condition, value })}
        />
      );
    }
    if (question && question.choices.length > 0) {
      return (
        <select
          aria-label="Option"
          value={condition.value}
          onChange={(e) => onChange({ ...condition, value: e.target.value })}
          className={`${control} flex-1`}
        >
          <option value="">Choose an option…</option>
          {question.choices.map((choice) => (
            <option key={choice.name} value={choice.name}>
              {choice.label}
            </option>
          ))}
        </select>
      );
    }
    return (
      <input
        aria-label="Value"
        type={kind === 'number' ? 'number' : kind === 'date' ? 'date' : 'text'}
        value={condition.value}
        placeholder={kind === 'number' ? 'Number' : 'Value'}
        onChange={(e) => onChange({ ...condition, value: e.target.value })}
        className={`${control} flex-1`}
      />
    );
  };

  return (
    <div className="flex flex-wrap items-center gap-2">
      <select
        aria-label="Question"
        value={condition.question}
        onChange={(e) => setQuestion(e.target.value)}
        className={`${control} w-full sm:w-56`}
      >
        <option value="">Choose a question…</option>
        {questions.map(questionOption)}
      </select>
      <select
        aria-label="Test"
        value={condition.op}
        onChange={(e) => setOp(e.target.value as Op)}
        disabled={!condition.question}
        className={control}
      >
        {ops.map((op) => (
          <option key={op} value={op}>
            {opLabel(op, kind)}
          </option>
        ))}
      </select>
      {COMPARING.has(condition.op) && condition.question && comparable.length > 0 && (
        <div
          className="flex flex-shrink-0 rounded-md bg-gray-100 p-0.5 dark:bg-gray-800"
          role="group"
          aria-label="Compare with"
        >
          {(['value', 'question'] as const).map((target) => (
            <button
              key={target}
              type="button"
              aria-pressed={condition.compareTo === target}
              onClick={() => onChange({ ...condition, compareTo: target, value: '' })}
              className={`rounded px-2 py-1 text-xs font-medium ${
                condition.compareTo === target
                  ? 'bg-white text-gray-900 shadow-xs dark:bg-gray-700 dark:text-white'
                  : 'text-gray-500 hover:text-gray-900 dark:text-gray-400 dark:hover:text-white'
              }`}
            >
              {target === 'value' ? 'Value' : 'Question'}
            </button>
          ))}
        </div>
      )}
      {condition.question && valueInput()}
      <button
        type="button"
        onClick={onRemove}
        disabled={!canRemove}
        title="Remove condition"
        aria-label="Remove condition"
        className="flex-shrink-0 rounded-md p-1.5 text-gray-400 hover:bg-gray-100 hover:text-gray-700 disabled:invisible dark:hover:bg-gray-800 dark:hover:text-gray-200"
      >
        <svg
          xmlns="http://www.w3.org/2000/svg"
          className="h-4 w-4"
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
        >
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
        </svg>
      </button>
    </div>
  );
};

export default ConditionRow;
