import { extension, read } from './samplingFrameParser';

type Row = Record<string, string>;

/** An XLSForm's question and choice rows, by column, as the server's form reader takes them. */
export interface XlsForm {
  survey: Row[];
  choices: Row[];
  /** Whether it keeps Kobo's audit log. */
  has_audit: boolean;
}

/** Column names XLSForm also accepts, by the one the server reads. */
const ALIASES: Record<string, string> = {
  relevance: 'relevant',
  calculate: 'calculation',
  'list name': 'list_name',
  value: 'name',
  caption: 'label',
};
const TRANSLATED = ['label', 'hint', 'constraint_message', 'required_message'];

/** `Label : English (en)` -> `label::English (en)`; the author's own columns keep their case. */
const columnName = (header: unknown, sheet: 'survey' | 'choices'): string => {
  const text = String(header ?? '').trim();
  const [first, ...language] = text.split(/\s*::?\s*/);
  const base = first.toLowerCase().replace(/\s+/g, '_');
  if (language.length > 0 && TRANSLATED.includes(base)) return `${base}::${language.join(':')}`;
  const known = ALIASES[first.toLowerCase()];
  if (known && (known !== 'name' || sheet === 'choices')) return known;
  const columns = sheet === 'survey' ? SURVEY_COLUMNS : ['list_name', 'name', 'label'];
  return columns.includes(base) ? base : text;
};

const SURVEY_COLUMNS = [
  'type',
  'name',
  'required',
  'relevant',
  'constraint',
  'calculation',
  'choice_filter',
  'repeat_count',
  'disabled',
  ...TRANSLATED,
];

const cellText = (cell: unknown): string => {
  if (cell === null || cell === undefined) return '';
  if (cell instanceof Date) return cell.toISOString().slice(0, 10);
  return String(cell).trim();
};

const isYes = (value: string | undefined) => ['yes', 'true', 'true()', '1'].includes((value ?? '').toLowerCase());

const toRows = (table: readonly (readonly unknown[])[], sheet: 'survey' | 'choices'): Row[] => {
  const [header = [], ...body] = table;
  const columns = header.map((cell) => columnName(cell, sheet));
  return body
    .map((cells) => {
      const row: Row = {};
      columns.forEach((column, index) => {
        const text = cellText(cells[index]);
        if (column && text) row[column] = text;
      });
      return row;
    })
    .filter((row) => Object.keys(row).length > 0 && !isYes(row.disabled));
};

/**
 * Read an XLSForm (.xlsx) in the browser: the file itself is never uploaded.
 * Throws with what to do when it isn't one.
 */
export const parseXlsForm = async (file: File): Promise<XlsForm> => {
  const kind = extension(file);
  if (kind === 'xls') throw new Error('Old Excel files (.xls) can’t be read. Save it as .xlsx and try again.');
  if (kind !== 'xlsx') throw new Error('Choose an XLSForm: the .xlsx file you upload to Kobo.');

  const { default: readSheets } = await import('read-excel-file/browser');
  let sheets: Awaited<ReturnType<typeof readSheets>>;
  try {
    sheets = await readSheets(await read(file, 'buffer'));
  } catch {
    throw new Error('This file can’t be read. Open it in Excel, save it as .xlsx and try again.');
  }
  const sheet = (name: string) => sheets.find((s) => s.sheet.trim().toLowerCase() === name)?.data ?? [];
  const survey = toRows(sheet('survey'), 'survey');
  if (!survey.some((row) => row.type && row.name)) {
    throw new Error(
      'No questions found. An XLSForm has a sheet called “survey” with a type and a name for each question. In Kobo, download yours with ⋯ › Download XLS.'
    );
  }
  return {
    survey,
    choices: toRows(sheet('choices'), 'choices'),
    has_audit: survey.some((row) => row.type === 'audit'),
  };
};
