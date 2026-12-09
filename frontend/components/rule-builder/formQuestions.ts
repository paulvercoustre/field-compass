import { KoboToolData } from '../../types';
import { QuestionKind, kindOf } from '../../utils/checkFormula';
import { labelColumnOf, labelIn } from '../../utils/koboLabelUtils';

/** A question a check can read, as the editor offers it. */
export interface FormQuestion {
  name: string;
  label: string;
  type: string;
  kind: QuestionKind;
  /** The repeat it sits in, if any. */
  repeat: string | null;
  choices: { name: string; label: string }[];
}

export interface FormIndex {
  questions: FormQuestion[];
  byName: Map<string, FormQuestion>;
  repeats: string[];
  kindOf: (name: string) => QuestionKind;
}

const NOT_ANSWERS = new Set([
  'note',
  'begin_group',
  'end_group',
  'begin_repeat',
  'end_repeat',
  'begin group',
  'end group',
  'begin repeat',
  'end repeat',
  'audit',
  'deviceid',
  'username',
  'phonenumber',
  'simserial',
  'subscriberid',
]);

/** The form's questions, choices and repeats, for the check editor. */
export function indexForm(tool: KoboToolData): FormIndex {
  const labelColumn = tool.labelColumn ?? labelColumnOf(tool);
  const choicesOf = new Map<string, { name: string; label: string }[]>();
  for (const choice of tool.choices) {
    const list = choicesOf.get(choice.list_name) ?? [];
    if (!list.some((c) => c.name === choice.name)) {
      list.push({ name: choice.name, label: labelIn(choice, labelColumn, choice.name) });
    }
    choicesOf.set(choice.list_name, list);
  }
  const repeats = new Set<string>();
  const questions: FormQuestion[] = [];
  // Rows read from Kobo name their repeat (`roster_name`); sheet rows sit
  // between begin_repeat and end_repeat instead.
  const open: string[] = [];
  for (const row of tool.survey) {
    const type = (row.type ?? '').trim();
    const base = type.split(/\s+/)[0];
    if ((base === 'begin_repeat' || type === 'begin repeat') && row.name) {
      repeats.add(row.name);
      open.push(row.name);
      continue;
    }
    if (base === 'end_repeat' || type === 'end repeat') {
      open.pop();
      continue;
    }
    if (row.roster_name) repeats.add(row.roster_name);
    if (!row.name || NOT_ANSWERS.has(base) || NOT_ANSWERS.has(type)) continue;
    const listName = row.list_name ?? (type.split(/\s+/)[1] || null);
    questions.push({
      name: row.name,
      label: labelIn(row, labelColumn, row.name),
      type: base,
      kind: kindOf(base),
      repeat: row.roster_name ?? open[open.length - 1] ?? null,
      choices: listName ? (choicesOf.get(listName) ?? []) : [],
    });
  }
  const byName = new Map(questions.map((q) => [q.name, q]));
  return {
    questions,
    byName,
    repeats: [...repeats],
    kindOf: (name: string) => byName.get(name)?.kind ?? 'text',
  };
}
