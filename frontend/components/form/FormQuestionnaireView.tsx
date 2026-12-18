import React, { useMemo, useState } from 'react';
import { KoboChoice, KoboQuestion } from '../../types';
import { Card } from '../ui/Card';

type StoredQuestionRow = KoboQuestion & {
  label?: string;
  required?: string | boolean;
  constraint?: string;
  calculation?: string;
  group_label?: string;
  [key: string]: unknown;
};

type StoredChoiceRow = KoboChoice & {
  label?: string;
  [key: string]: unknown;
};

type TypeFilter = 'all' | 'choice' | 'number' | 'text' | 'media' | 'date_geo' | 'note_calc';

const SYSTEM_TYPES = new Set([
  'start',
  'end',
  'today',
  'deviceid',
  'username',
  'phonenumber',
  'audit',
  'subscriberid',
  'simserial',
  'start-geopoint',
]);

const TYPE_LABELS: Record<string, string> = {
  select_one: 'Single choice',
  select_multiple: 'Multiple choice',
  integer: 'Integer',
  decimal: 'Decimal',
  text: 'Text',
  audio: 'Audio',
  image: 'Photo',
  video: 'Video',
  file: 'File',
  date: 'Date',
  datetime: 'Date & time',
  time: 'Time',
  geopoint: 'GPS point',
  geotrace: 'GPS trace',
  geoshape: 'GPS shape',
  note: 'Note',
  calculate: 'Calculation',
  acknowledge: 'Acknowledge',
  barcode: 'Barcode',
  range: 'Range',
};

const baseType = (rawType: string): string => {
  const t = (rawType || '').trim().toLowerCase();
  if (t.startsWith('select_one')) return 'select_one';
  if (t.startsWith('select_multiple')) return 'select_multiple';
  return t;
};

const matchesTypeFilter = (rawType: string, filter: TypeFilter): boolean => {
  if (filter === 'all') return true;
  const t = baseType(rawType);
  switch (filter) {
    case 'choice':
      return t === 'select_one' || t === 'select_multiple' || t === 'rank';
    case 'number':
      return t === 'integer' || t === 'decimal' || t === 'range';
    case 'text':
      return t === 'text' || t === 'acknowledge' || t === 'barcode';
    case 'media':
      return t === 'audio' || t === 'image' || t === 'video' || t === 'file';
    case 'date_geo':
      return ['date', 'datetime', 'time', 'geopoint', 'geotrace', 'geoshape'].includes(t);
    case 'note_calc':
      return t === 'note' || t === 'calculate';
  }
};

const rowLabel = (row: Record<string, unknown>, labelColumn: string, prefix = 'label'): string => {
  const preferred = prefix === 'label' ? labelColumn : labelColumn.replace(/^label/, prefix);
  const direct = row[preferred];
  if (typeof direct === 'string' && direct.trim()) return direct.trim();
  const bare = row[prefix];
  if (typeof bare === 'string' && bare.trim()) return bare.trim();
  for (const key of Object.keys(row)) {
    if (key.startsWith(`${prefix}::`) && typeof row[key] === 'string' && (row[key] as string).trim()) {
      return (row[key] as string).trim();
    }
  }
  return '';
};

const formatGroupPath = (path: string): string =>
  path
    .split('/')
    .filter(Boolean)
    .map((part) => part.replace(/_/g, ' '))
    .join(' › ');

const ChoiceList: React.FC<{ choices: StoredChoiceRow[]; labelColumn: string }> = ({ choices, labelColumn }) => {
  const [expanded, setExpanded] = useState(false);
  const LIMIT = 8;
  const shown = expanded || choices.length <= LIMIT ? choices : choices.slice(0, 6);

  return (
    <div className="mt-2 flex flex-wrap items-center gap-1.5">
      {shown.map((choice) => {
        const text = rowLabel(choice, labelColumn) || choice.name;
        const showCode = text.toLowerCase() !== String(choice.name).toLowerCase();
        return (
          <span
            key={`${choice.list_name}-${choice.name}`}
            className="inline-flex items-baseline gap-1 rounded-md bg-gray-100 px-2 py-0.5 text-xs text-gray-700 dark:bg-gray-800 dark:text-gray-300"
          >
            <span>{text}</span>
            {showCode && <code className="text-[10px] text-gray-500 dark:text-gray-400">{choice.name}</code>}
          </span>
        );
      })}
      {choices.length > LIMIT && (
        <button
          type="button"
          onClick={() => setExpanded((isOpen) => !isOpen)}
          className="text-xs font-medium text-indigo-700 hover:underline dark:text-indigo-300"
        >
          {expanded ? 'Show fewer' : `Show all ${choices.length} choices`}
        </button>
      )}
    </div>
  );
};

interface FormQuestionnaireViewProps {
  survey: KoboQuestion[];
  choices: KoboChoice[];
  labelColumn: string;
}

/**
 * Clean, searchable questionnaire viewer for the stored Kobo form: groups
 * questions by section, shows labels in the active language, inline choices,
 * required flags, skip logic, and constraints.
 */
const FormQuestionnaireView: React.FC<FormQuestionnaireViewProps> = ({ survey, choices, labelColumn }) => {
  const [search, setSearch] = useState('');
  const [typeFilter, setTypeFilter] = useState<TypeFilter>('all');
  const [includeSystem, setIncludeSystem] = useState(false);

  const rows = survey as StoredQuestionRow[];
  const choiceRows = choices as StoredChoiceRow[];

  const choicesByList = useMemo(() => {
    const map = new Map<string, StoredChoiceRow[]>();
    for (const c of choiceRows) {
      if (!c.list_name) continue;
      const list = map.get(c.list_name) ?? [];
      list.push(c);
      map.set(c.list_name, list);
    }
    return map;
  }, [choiceRows]);

  const systemCount = useMemo(() => rows.filter((q) => SYSTEM_TYPES.has(baseType(q.type))).length, [rows]);

  const filtered = useMemo(() => {
    const needle = search.trim().toLowerCase();
    return rows.filter((q) => {
      const t = baseType(q.type);
      if (!includeSystem && SYSTEM_TYPES.has(t)) return false;
      if (!matchesTypeFilter(q.type, typeFilter)) return false;
      if (!needle) return true;

      const label = rowLabel(q, labelColumn).toLowerCase();
      const groupLabel = rowLabel(q, labelColumn, 'group_label').toLowerCase();
      if (
        label.includes(needle) ||
        (q.name || '').toLowerCase().includes(needle) ||
        (q.group_path || '').toLowerCase().includes(needle) ||
        groupLabel.includes(needle)
      ) {
        return true;
      }
      if (q.list_name) {
        const list = choicesByList.get(q.list_name) ?? [];
        return list.some(
          (c) =>
            (c.name || '').toLowerCase().includes(needle) || rowLabel(c, labelColumn).toLowerCase().includes(needle)
        );
      }
      return false;
    });
  }, [rows, includeSystem, typeFilter, search, labelColumn, choicesByList]);

  // Group consecutive questions by group_path so sections stay in form order.
  const sections = useMemo(() => {
    const result: Array<{
      key: string;
      groupKey: string;
      title: string;
      roster: string | null;
      items: Array<{ question: StoredQuestionRow; index: number }>;
    }> = [];

    filtered.forEach((question, index) => {
      const path = question.group_path || '';
      const groupTitle = rowLabel(question, labelColumn, 'group_label') || (path ? formatGroupPath(path) : '');
      const roster = question.roster_name || null;
      const groupKey = `${path}::${roster ?? ''}`;
      const prev = result[result.length - 1];
      if (prev && prev.groupKey === groupKey) {
        prev.items.push({ question, index: index + 1 });
      } else {
        result.push({
          key: `${groupKey}-${index}`,
          groupKey,
          title: groupTitle,
          roster,
          items: [{ question, index: index + 1 }],
        });
      }
    });
    return result;
  }, [filtered, labelColumn]);

  if (rows.length === 0) {
    return (
      <div className="mx-auto max-w-xl py-16 text-center">
        <h2 className="mb-1 text-sm font-medium text-gray-900 dark:text-white">No questionnaire stored yet</h2>
        <p className="text-sm text-gray-500 dark:text-gray-400">
          Click Refresh form above to read the deployed questionnaire from KoboToolbox.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <input
          type="search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          aria-label="Find a question or choice"
          placeholder="Find a question or choice"
          className="h-8 w-64 max-w-full rounded-md border border-gray-300 bg-white px-3 text-sm text-gray-900 placeholder-gray-500 shadow-xs focus:outline-none focus:ring-2 focus:ring-indigo-500 dark:border-gray-700 dark:bg-gray-900 dark:text-white"
        />
        <select
          aria-label="Filter by question type"
          value={typeFilter}
          onChange={(e) => setTypeFilter(e.target.value as TypeFilter)}
          className="h-8 rounded-md border border-gray-300 bg-white px-2.5 text-xs font-medium text-gray-700 shadow-xs focus:outline-none focus:ring-2 focus:ring-indigo-500 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200"
        >
          <option value="all">All question types</option>
          <option value="choice">Choices</option>
          <option value="number">Numbers</option>
          <option value="text">Text</option>
          <option value="media">Audio &amp; media</option>
          <option value="date_geo">Dates &amp; GPS</option>
          <option value="note_calc">Notes &amp; calculations</option>
        </select>
        {systemCount > 0 && (
          <label className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-md border border-gray-200 bg-white px-2.5 text-xs font-medium text-gray-700 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200 dark:hover:bg-gray-800">
            <input
              type="checkbox"
              checked={includeSystem}
              onChange={(e) => setIncludeSystem(e.target.checked)}
              className="h-3.5 w-3.5 rounded border-gray-300 text-indigo-600 focus:ring-indigo-500 dark:border-gray-600 dark:bg-gray-800"
            />
            <span>
              Include {systemCount} system field{systemCount === 1 ? '' : 's'}
            </span>
          </label>
        )}
        <span className="ml-auto text-xs text-gray-500 dark:text-gray-400">
          Showing {filtered.length} of {includeSystem ? rows.length : rows.length - systemCount} questions
        </span>
      </div>

      {sections.length === 0 ? (
        <Card className="py-10 text-center">
          <p className="text-sm text-gray-500 dark:text-gray-400">No questions match your filter.</p>
        </Card>
      ) : (
        <div className="space-y-4">
          {sections.map((section) => (
            <Card key={section.key} flush>
              {(section.title || section.roster) && (
                <div className="flex flex-wrap items-center gap-2 border-b border-gray-100 bg-gray-50/70 px-5 py-2.5 dark:border-gray-800 dark:bg-gray-950/60">
                  <h3 className="text-xs font-semibold uppercase tracking-wide text-gray-600 dark:text-gray-300">
                    {section.title || section.roster}
                  </h3>
                  {section.roster && (
                    <span className="rounded bg-indigo-50 px-1.5 py-px text-[11px] font-medium text-indigo-700 ring-1 ring-inset ring-indigo-600/15 dark:bg-indigo-500/10 dark:text-indigo-300 dark:ring-indigo-400/20">
                      Repeat group
                    </span>
                  )}
                </div>
              )}
              <ol className="divide-y divide-gray-100 dark:divide-gray-800">
                {section.items.map(({ question, index }) => {
                  const t = baseType(question.type);
                  const label = rowLabel(question, labelColumn) || question.name;
                  const isRequired = question.required === 'yes' || question.required === true;
                  const qChoices = question.list_name ? (choicesByList.get(question.list_name) ?? []) : [];
                  const isNote = t === 'note';
                  const isCalc = t === 'calculate';

                  return (
                    <li key={`${question.name}-${index}`} className="px-5 py-3.5">
                      <div className="flex flex-wrap items-start justify-between gap-3">
                        <div className="min-w-0 flex-1">
                          <div className="flex items-baseline gap-2">
                            <span className="tabular text-xs font-medium text-gray-400 dark:text-gray-500">
                              {index}.
                            </span>
                            <p
                              className={`text-sm ${
                                isNote
                                  ? 'italic text-gray-600 dark:text-gray-300'
                                  : 'font-medium text-gray-900 dark:text-white'
                              }`}
                            >
                              {label}
                              {isRequired && (
                                <span className="ml-1 text-red-600 dark:text-red-400" title="Required">
                                  *
                                </span>
                              )}
                            </p>
                          </div>
                          <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 pl-5 text-xs text-gray-500 dark:text-gray-400">
                            <code className="font-mono">{question.name}</code>
                            {question.list_name && (
                              <span>
                                · list <code className="font-mono">{question.list_name}</code>
                              </span>
                            )}
                          </div>
                        </div>

                        <span
                          title={question.type}
                          className={`flex-shrink-0 rounded px-1.5 py-px text-xs font-medium ring-1 ring-inset ${
                            isCalc
                              ? 'bg-purple-50 text-purple-700 ring-purple-600/15 dark:bg-purple-500/10 dark:text-purple-300 dark:ring-purple-400/20'
                              : isNote
                                ? 'bg-gray-100 text-gray-600 ring-gray-500/15 dark:bg-gray-800 dark:text-gray-400 dark:ring-gray-600/30'
                                : 'bg-gray-50 text-gray-700 ring-gray-300/80 dark:bg-gray-800 dark:text-gray-200 dark:ring-gray-700'
                          }`}
                        >
                          {TYPE_LABELS[t] ?? question.type}
                        </span>
                      </div>

                      {qChoices.length > 0 && (
                        <div className="pl-5">
                          <ChoiceList choices={qChoices} labelColumn={labelColumn} />
                        </div>
                      )}

                      {(question.relevant || question.constraint || question.calculation || question.choice_filter) && (
                        <div className="mt-2 space-y-0.5 pl-5 text-xs text-gray-500 dark:text-gray-400">
                          {question.relevant && (
                            <div>
                              <span className="font-medium text-gray-600 dark:text-gray-300">Skip logic: </span>
                              <code className="break-all font-mono text-[11px]">{question.relevant}</code>
                            </div>
                          )}
                          {question.constraint && (
                            <div>
                              <span className="font-medium text-gray-600 dark:text-gray-300">Constraint: </span>
                              <code className="break-all font-mono text-[11px]">{question.constraint}</code>
                            </div>
                          )}
                          {question.choice_filter && (
                            <div>
                              <span className="font-medium text-gray-600 dark:text-gray-300">Choice filter: </span>
                              <code className="break-all font-mono text-[11px]">{question.choice_filter}</code>
                            </div>
                          )}
                          {question.calculation && (
                            <div>
                              <span className="font-medium text-gray-600 dark:text-gray-300">Calculation: </span>
                              <code className="break-all font-mono text-[11px]">{question.calculation}</code>
                            </div>
                          )}
                        </div>
                      )}
                    </li>
                  );
                })}
              </ol>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
};

export default FormQuestionnaireView;
