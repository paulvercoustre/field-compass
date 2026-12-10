/**
 * A custom check's formula, and the conditions the editor shows it as.
 *
 * A check is stored as an XLSForm formula (backend/rules/). The editor's
 * Conditions view is that formula in a shape a form can show: groups of
 * conditions, joined by AND or OR. Conditions always write a formula; a
 * formula opens as conditions only when it has that shape, and otherwise
 * stays a formula.
 */

import { XNode, parseXPath } from './xpath';

export type Join = 'and' | 'or';

export type Op =
  | 'eq'
  | 'ne'
  | 'gt'
  | 'ge'
  | 'lt'
  | 'le'
  | 'includes'
  | 'excludes'
  | 'includes_any'
  | 'one_of'
  | 'none_of'
  | 'blank'
  | 'answered'
  | 'dont_know';

export interface Condition {
  question: string;
  op: Op;
  /** A value, a question name (compareTo 'question'), or codes separated by commas. */
  value: string;
  compareTo: 'value' | 'question';
}

export interface Group {
  join: Join;
  conditions: Condition[];
}

export interface ConditionTree {
  join: Join;
  groups: Group[];
}

export type QuestionKind = 'select_one' | 'select_multiple' | 'number' | 'date' | 'text';

const NUMERIC = new Set(['integer', 'decimal', 'range', 'calculate']);
const DATES = new Set(['date', 'datetime', 'today', 'start', 'end', 'time']);

/** What kind of answer a question gives, from its XLSForm type. */
export const kindOf = (type: string | undefined): QuestionKind => {
  const base = (type ?? '').trim().split(/\s+/)[0];
  if (base === 'select_one') return 'select_one';
  if (base === 'select_multiple') return 'select_multiple';
  if (NUMERIC.has(base)) return 'number';
  if (DATES.has(base)) return 'date';
  return 'text';
};

const OP_LABELS: Record<Op, string> = {
  eq: 'is',
  ne: 'is not',
  gt: 'is more than',
  ge: 'is at least',
  lt: 'is less than',
  le: 'is at most',
  includes: 'includes',
  excludes: "doesn't include",
  includes_any: 'includes any of',
  one_of: 'is one of',
  none_of: 'is none of',
  blank: 'was left blank',
  answered: 'was answered',
  dont_know: "is don't know",
};

const DATE_LABELS: Partial<Record<Op, string>> = {
  gt: 'is after',
  ge: 'is on or after',
  lt: 'is before',
  le: 'is on or before',
};

export const opLabel = (op: Op, kind: QuestionKind): string =>
  (kind === 'date' ? DATE_LABELS[op] : undefined) ??
  (kind === 'select_multiple' && op === 'eq' ? 'is only' : OP_LABELS[op]);

/** The operators that make sense for a kind of answer, most used first. */
export const opsFor = (kind: QuestionKind): Op[] => {
  switch (kind) {
    case 'select_multiple':
      return ['includes', 'excludes', 'includes_any', 'eq', 'blank', 'answered', 'dont_know'];
    case 'select_one':
      return ['eq', 'ne', 'one_of', 'none_of', 'blank', 'answered', 'dont_know'];
    case 'number':
      return ['gt', 'ge', 'lt', 'le', 'eq', 'ne', 'blank', 'answered', 'dont_know'];
    case 'date':
      return ['gt', 'ge', 'lt', 'le', 'eq', 'ne', 'blank', 'answered'];
    default:
      return ['eq', 'ne', 'blank', 'answered', 'dont_know'];
  }
};

/** Operators with no value to enter. */
export const VALUELESS: ReadonlySet<Op> = new Set(['blank', 'answered', 'dont_know']);
/** Operators that take several choice codes. */
export const MULTI_CODE: ReadonlySet<Op> = new Set(['includes_any', 'one_of', 'none_of']);
/** Operators that may compare with another question. */
export const COMPARING: ReadonlySet<Op> = new Set(['eq', 'ne', 'gt', 'ge', 'lt', 'le']);

const SYMBOL: Partial<Record<Op, string>> = { eq: '=', ne: '!=', gt: '>', ge: '>=', lt: '<', le: '<=' };

export const emptyCondition = (): Condition => ({ question: '', op: 'eq', value: '', compareTo: 'value' });
export const emptyTree = (): ConditionTree => ({
  join: 'and',
  groups: [{ join: 'and', conditions: [emptyCondition()] }],
});

const quote = (text: string): string => (text.includes("'") ? `"${text}"` : `'${text}'`);
const canQuote = (text: string): boolean => !(text.includes("'") && text.includes('"'));

const codes = (value: string): string[] =>
  value
    .split(',')
    .map((code) => code.trim())
    .filter(Boolean);

const isComplete = (c: Condition): boolean =>
  !!c.question && (VALUELESS.has(c.op) || (MULTI_CODE.has(c.op) ? codes(c.value).length > 0 : c.value.trim() !== ''));

/** One condition as a formula; '' while it is incomplete. */
export function conditionFormula(c: Condition, kindOfQuestion: (name: string) => QuestionKind): string {
  if (!isComplete(c)) return '';
  const q = `\${${c.question}}`;
  const kind = kindOfQuestion(c.question);
  const literal = (value: string): string | null => {
    if (c.compareTo === 'question') return `\${${value.trim()}}`;
    const trimmed = value.trim();
    if (kind === 'number' && trimmed !== '' && Number.isFinite(Number(trimmed))) return trimmed;
    return canQuote(trimmed) ? quote(trimmed) : null;
  };
  switch (c.op) {
    case 'blank':
      return `is-blank(${q})`;
    case 'answered':
      return `${q} != ''`;
    case 'dont_know':
      return `dont-know(${q})`;
    case 'includes': {
      const code = c.value.trim();
      return canQuote(code) ? `selected(${q}, ${quote(code)})` : '';
    }
    case 'excludes': {
      const code = c.value.trim();
      return canQuote(code) ? `not(selected(${q}, ${quote(code)}))` : '';
    }
    case 'includes_any': {
      const list = codes(c.value);
      if (list.some((code) => !canQuote(code))) return '';
      const parts = list.map((code) => `selected(${q}, ${quote(code)})`);
      return parts.length === 1 ? parts[0] : `(${parts.join(' or ')})`;
    }
    case 'one_of': {
      const list = codes(c.value);
      if (list.some((code) => !canQuote(code))) return '';
      const parts = list.map((code) => `${q} = ${quote(code)}`);
      return parts.length === 1 ? parts[0] : `(${parts.join(' or ')})`;
    }
    case 'none_of': {
      const list = codes(c.value);
      if (list.some((code) => !canQuote(code))) return '';
      const parts = list.map((code) => `${q} = ${quote(code)}`);
      return parts.length === 1 ? `${q} != ${quote(list[0])}` : `not(${parts.join(' or ')})`;
    }
    default: {
      const rhs = literal(c.value);
      return rhs === null ? '' : `${q} ${SYMBOL[c.op]} ${rhs}`;
    }
  }
}

/** The formula the conditions say; '' while none is complete. */
export function treeFormula(tree: ConditionTree, kindOfQuestion: (name: string) => QuestionKind): string {
  const groups = tree.groups
    .map((group) => group.conditions.map((c) => conditionFormula(c, kindOfQuestion)).filter(Boolean))
    .map((parts, index) => ({ parts, join: tree.groups[index].join }))
    .filter((group) => group.parts.length > 0);
  if (groups.length === 0) return '';
  const several = groups.length > 1;
  return groups
    .map(({ parts, join }) => {
      const text = parts.join(` ${join} `);
      return several && parts.length > 1 ? `(${text})` : text;
    })
    .join(` ${tree.join} `);
}

// --- formula -> conditions ---------------------------------------------------

interface QuestionSpec {
  kind: QuestionKind;
  choices?: readonly string[];
}

type QuestionLookup = (name: string) => QuestionKind | QuestionSpec | null;

const flatten = (node: XNode, op: Join): XNode[] =>
  node.kind === 'binary' && node.op === op ? [...flatten(node.left, op), ...flatten(node.right, op)] : [node];

const textOf = (node: XNode): string | null => {
  if (node.kind === 'literal') return String(node.value);
  if (node.kind === 'negate' && node.operand.kind === 'literal' && typeof node.operand.value === 'number') {
    return String(-node.operand.value);
  }
  return null;
};

const REVERSED: Record<string, Op> = { '=': 'eq', '!=': 'ne', '>': 'gt', '>=': 'ge', '<': 'lt', '<=': 'le' };

function sameQuestionCodes(nodes: XNode[], match: (node: XNode) => [string, string] | null): [string, string[]] | null {
  const pairs = nodes.map(match);
  if (pairs.some((pair) => pair === null)) return null;
  const question = pairs[0]![0];
  if (pairs.some((pair) => pair![0] !== question)) return null;
  return [question, pairs.map((pair) => pair![1])];
}

const selectedCode = (node: XNode): [string, string] | null => {
  if (node.kind !== 'call' || node.name !== 'selected' || node.args.length !== 2) return null;
  const [target, code] = node.args;
  const text = textOf(code);
  return target.kind === 'ref' && text !== null ? [target.name, text] : null;
};

const equalsCode = (node: XNode): [string, string] | null => {
  if (node.kind !== 'binary' || node.op !== '=' || node.left.kind !== 'ref') return null;
  const text = textOf(node.right);
  return text !== null ? [node.left.name, text] : null;
};

function validCondition(c: Condition, lookup?: QuestionLookup): Condition | null {
  if (!lookup) return c;
  const raw = lookup(c.question);
  if (raw === null) return null;
  const spec: QuestionSpec = typeof raw === 'string' ? { kind: raw } : raw;
  if (!opsFor(spec.kind).includes(c.op)) return null;
  if (c.compareTo === 'question') {
    if (!COMPARING.has(c.op) || c.value === c.question) return null;
    const other = lookup(c.value);
    if (other === null) return null;
    const otherKind = typeof other === 'string' ? other : other.kind;
    return otherKind === spec.kind ? c : null;
  }
  if (VALUELESS.has(c.op)) return c;
  if (MULTI_CODE.has(c.op)) {
    const list = codes(c.value);
    if (list.length === 0) return null;
    if (spec.choices && spec.choices.length > 0 && list.some((code) => !spec.choices!.includes(code))) return null;
    return c;
  }
  if (spec.choices && spec.choices.length > 0) {
    return spec.choices.includes(c.value) ? c : null;
  }
  if (spec.kind === 'number') {
    return c.value.trim() !== '' && Number.isFinite(Number(c.value)) ? c : null;
  }
  if (spec.kind === 'date') {
    return /^\d{4}-\d{2}-\d{2}$/.test(c.value) ? c : null;
  }
  return c;
}

/** One formula node as a condition, or null when it isn't one. */
function asCondition(node: XNode, lookup?: QuestionLookup): Condition | null {
  if (node.kind === 'call' && node.args.length === 1 && node.args[0].kind === 'ref') {
    const question = node.args[0].name;
    if (node.name === 'is-blank')
      return validCondition({ question, op: 'blank', value: '', compareTo: 'value' }, lookup);
    if (node.name === 'dont-know')
      return validCondition({ question, op: 'dont_know', value: '', compareTo: 'value' }, lookup);
  }
  const selected = selectedCode(node);
  if (selected)
    return validCondition({ question: selected[0], op: 'includes', value: selected[1], compareTo: 'value' }, lookup);
  if (node.kind === 'call' && node.name === 'not' && node.args.length === 1) {
    const inner = node.args[0];
    const excluded = selectedCode(inner);
    if (excluded)
      return validCondition({ question: excluded[0], op: 'excludes', value: excluded[1], compareTo: 'value' }, lookup);
    const many = sameQuestionCodes(flatten(inner, 'or'), equalsCode);
    if (many && many[1].length > 1)
      return validCondition(
        { question: many[0], op: 'none_of', value: many[1].join(', '), compareTo: 'value' },
        lookup
      );
    return null;
  }
  if (node.kind === 'binary' && node.op === 'or') {
    const parts = flatten(node, 'or');
    const any = sameQuestionCodes(parts, selectedCode);
    if (any) {
      const matched = validCondition(
        { question: any[0], op: 'includes_any', value: any[1].join(', '), compareTo: 'value' },
        lookup
      );
      if (matched) return matched;
    }
    const oneOf = sameQuestionCodes(parts, equalsCode);
    if (oneOf) {
      const matched = validCondition(
        { question: oneOf[0], op: 'one_of', value: oneOf[1].join(', '), compareTo: 'value' },
        lookup
      );
      if (matched) return matched;
    }
    return null;
  }
  if (node.kind === 'binary' && node.op in REVERSED && node.left.kind === 'ref') {
    const op = REVERSED[node.op];
    if (node.right.kind === 'ref')
      return validCondition({ question: node.left.name, op, value: node.right.name, compareTo: 'question' }, lookup);
    const text = textOf(node.right);
    if (text === null) return null;
    if (op === 'ne' && text === '')
      return validCondition({ question: node.left.name, op: 'answered', value: '', compareTo: 'value' }, lookup);
    if (text === '') return null;
    return validCondition({ question: node.left.name, op, value: text, compareTo: 'value' }, lookup);
  }
  return null;
}

function asGroup(node: XNode, lookup?: QuestionLookup): Group | null {
  const single = asCondition(node, lookup);
  if (single) return { join: 'and', conditions: [single] };
  if (node.kind !== 'binary' || (node.op !== 'and' && node.op !== 'or')) return null;
  const conditions = flatten(node, node.op as Join).map((item) => asCondition(item, lookup));
  if (conditions.some((c) => c === null)) return null;
  return { join: node.op as Join, conditions: conditions as Condition[] };
}

/** The conditions a formula says, or null when it doesn't fit them (it stays a formula). */
export function formulaTree(formula: string, lookup?: QuestionLookup): ConditionTree | null {
  let root: XNode;
  try {
    root = parseXPath(formula);
  } catch {
    return null;
  }
  const single = asGroup(root, lookup);
  if (single) return { join: 'and', groups: [single] };
  if (root.kind !== 'binary' || (root.op !== 'and' && root.op !== 'or')) return null;
  const join = root.op as Join;
  const groups = flatten(root, join).map((group) => asGroup(group, lookup));
  if (groups.some((group) => group === null)) return null;
  return { join, groups: groups as Group[] };
}

// --- older rules -------------------------------------------------------------

const LEGACY_TOKEN = /\s*(?:("[^"]*"|'[^']*')|(-?\d+(?:\.\d+)?)|(==|!=|>=|<=|>|<|\(|\)|&|\||,)|([A-Za-z_]\w*)|(\S))/y;

/**
 * An older rule's Python-style expression (`age > 90 & consent == "no"`) as a
 * formula, or null when it is something the editor never wrote -- those stay
 * read-only rather than being rewritten into something that means otherwise.
 */
export function legacyFormula(expression: string): string | null {
  const out: string[] = [];
  LEGACY_TOKEN.lastIndex = 0;
  let expectOperand = true;
  while (LEGACY_TOKEN.lastIndex < expression.length) {
    const match = LEGACY_TOKEN.exec(expression);
    if (!match) break;
    const [, text, num, op, name, other] = match;
    if (other !== undefined) return null;
    if (text !== undefined) {
      out.push(quote(text.slice(1, -1)));
      expectOperand = false;
    } else if (num !== undefined) {
      out.push(num);
      expectOperand = false;
    } else if (op !== undefined) {
      if (op === '&') out.push('and');
      else if (op === '|') out.push('or');
      else if (op === '==') out.push('=');
      else if (op === ',') return null;
      else out.push(op);
      expectOperand = op !== ')';
    } else if (name !== undefined) {
      if (name === 'and' || name === 'or') {
        out.push(name);
        expectOperand = true;
      } else if (name === 'is_empty' || name === 'is_not_empty') {
        const call = /^\s*\(\s*([A-Za-z_]\w*)\s*\)/.exec(expression.slice(LEGACY_TOKEN.lastIndex));
        if (!call) return null;
        LEGACY_TOKEN.lastIndex += call[0].length;
        out.push(name === 'is_empty' ? `is-blank(\${${call[1]}})` : `\${${call[1]}} != ''`);
        expectOperand = false;
      } else if (['in', 'not', 'is', 'True', 'False', 'None'].includes(name) || !expectOperand) {
        return null;
      } else {
        out.push(`\${${name}}`);
        expectOperand = false;
      }
    }
  }
  const formula = out.join(' ').replace(/\(\s+/g, '(').replace(/\s+\)/g, ')');
  try {
    parseXPath(formula);
  } catch {
    return null;
  }
  return formula || null;
}
