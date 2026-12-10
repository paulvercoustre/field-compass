import { describe, expect, it } from 'vitest';
import {
  ConditionTree,
  QuestionKind,
  conditionFormula,
  formulaTree,
  kindOf,
  legacyFormula,
  treeFormula,
} from './checkFormula';
import { parseXPath, referencedQuestions } from './xpath';

const KINDS: Record<string, QuestionKind> = {
  activities: 'select_multiple',
  sampling_category: 'select_one',
  revenue: 'number',
  revenue_2025: 'number',
  visit: 'date',
  notes: 'text',
};
const kind = (name: string) => KINDS[name] ?? 'text';

describe('kindOf', () => {
  it('reads XLSForm types', () => {
    expect(kindOf('select_one yes_no')).toBe('select_one');
    expect(kindOf('select_multiple')).toBe('select_multiple');
    expect(kindOf('decimal')).toBe('number');
    expect(kindOf('datetime')).toBe('date');
    expect(kindOf('text')).toBe('text');
    expect(kindOf(undefined)).toBe('text');
  });
});

describe('conditions to formula', () => {
  it('writes each operator', () => {
    const c = (op: any, value = '', question = 'activities', compareTo: any = 'value') =>
      conditionFormula({ question, op, value, compareTo }, kind);
    expect(c('includes', 'distil')).toBe("selected(${activities}, 'distil')");
    expect(c('excludes', 'distil')).toBe("not(selected(${activities}, 'distil'))");
    expect(c('includes_any', 'grow, distil')).toBe(
      "(selected(${activities}, 'grow') or selected(${activities}, 'distil'))"
    );
    expect(c('eq', 'grow')).toBe("${activities} = 'grow'");
    expect(c('one_of', 'a, b', 'sampling_category')).toBe("(${sampling_category} = 'a' or ${sampling_category} = 'b')");
    expect(c('none_of', 'a, b', 'sampling_category')).toBe(
      "not(${sampling_category} = 'a' or ${sampling_category} = 'b')"
    );
    expect(c('none_of', 'a', 'sampling_category')).toBe("${sampling_category} != 'a'");
    expect(c('gt', '5', 'revenue')).toBe('${revenue} > 5');
    expect(c('gt', 'revenue_2025', 'revenue', 'question')).toBe('${revenue} > ${revenue_2025}');
    expect(c('lt', '2026-01-01', 'visit')).toBe("${visit} < '2026-01-01'");
    expect(c('eq', "it's", 'notes')).toBe('${notes} = "it\'s"');
    expect(c('blank', '', 'notes')).toBe('is-blank(${notes})');
    expect(c('answered', '', 'notes')).toBe("${notes} != ''");
    expect(c('dont_know', '', 'revenue')).toBe('dont-know(${revenue})');
  });

  it('leaves out incomplete conditions', () => {
    expect(conditionFormula({ question: '', op: 'eq', value: 'x', compareTo: 'value' }, kind)).toBe('');
    expect(conditionFormula({ question: 'revenue', op: 'gt', value: ' ', compareTo: 'value' }, kind)).toBe('');
  });

  it('brackets groups only when there are several', () => {
    const tree: ConditionTree = {
      join: 'and',
      groups: [
        {
          join: 'and',
          conditions: [{ question: 'sampling_category', op: 'eq', value: 'processor', compareTo: 'value' }],
        },
        {
          join: 'or',
          conditions: [
            { question: 'revenue', op: 'gt', value: '0', compareTo: 'value' },
            { question: 'revenue_2025', op: 'gt', value: '0', compareTo: 'value' },
          ],
        },
      ],
    };
    expect(treeFormula(tree, kind)).toBe(
      "${sampling_category} = 'processor' and (${revenue} > 0 or ${revenue_2025} > 0)"
    );
    expect(treeFormula({ ...tree, groups: [tree.groups[1]] }, kind)).toBe('${revenue} > 0 or ${revenue_2025} > 0');
  });
});

describe('formula to conditions', () => {
  const roundTrip = [
    "${sampling_category} = 'processor' and not(selected(${activities}, 'distil'))",
    "${sampling_category} = 'processor' and (${revenue} > 0 or ${revenue_2025} > 0)",
    "(selected(${activities}, 'grow') or selected(${activities}, 'distil'))",
    "not(${sampling_category} = 'a' or ${sampling_category} = 'b')",
    "is-blank(${notes}) or dont-know(${revenue}) or ${notes} != ''",
    '${revenue} >= ${revenue_2025}',
  ];

  it.each(roundTrip)('reads %s back as conditions', (formula) => {
    const tree = formulaTree(formula, kind);
    expect(tree).not.toBeNull();
    expect(treeFormula(tree!, kind)).toBe(formula);
  });

  it('round-trips negative numeric literals and numeric OR groups', () => {
    for (const formula of ['${revenue} < -5', '${revenue} >= -12.5', '${revenue} = 0 or ${revenue} = 999']) {
      const tree = formulaTree(formula, kind);
      expect(tree).not.toBeNull();
      expect(treeFormula(tree!, kind)).toBe(formula);
    }
    const orGroup = formulaTree('${revenue} = 0 or ${revenue} = 999', kind);
    expect(orGroup?.groups[0].join).toBe('or');
    expect(orGroup?.groups[0].conditions.every((c) => c.op === 'eq')).toBe(true);
  });

  it('keeps mismatched types or unknown choices as a formula', () => {
    expect(formulaTree("selected(${sampling_category}, 'a')", kind)).toBeNull();
    expect(formulaTree("${activities} != 'grow'", kind)).toBeNull();
    expect(formulaTree('dont-know(${visit})', kind)).toBeNull();
    expect(formulaTree("${notes} > 'a'", kind)).toBeNull();
    expect(formulaTree('${revenue} = ${notes}', kind)).toBeNull();
    expect(formulaTree("${revenue} = 'abc'", kind)).toBeNull();
    expect(formulaTree("${visit} > 'tomorrow'", kind)).toBeNull();
  });

  it('keeps what conditions cannot say as a formula', () => {
    expect(formulaTree('${revenue} * 2 > ${revenue_2025}', kind)).toBeNull();
    expect(formulaTree('count-selected(${activities}) > 1', kind)).toBeNull();
    expect(formulaTree('(${a} = 1 and ${b} = 2) or (${c} = 3 and (${d} = 4 or ${e} = 5))', kind)).toBeNull();
    expect(formulaTree('${a} >', kind)).toBeNull();
  });
});

describe('older rules', () => {
  it.each([
    ['age > 90', '${age} > 90'],
    ['consent == "no" & age < 18', "${consent} = 'no' and ${age} < 18"],
    ['(crop == "a" | crop == "b") & area > 0', "(${crop} = 'a' or ${crop} = 'b') and ${area} > 0"],
    ['is_empty(comments)', 'is-blank(${comments})'],
    ['is_not_empty(comments) and age >= -5', "${comments} != '' and ${age} >= -5"],
    ['age_child > age_parent', '${age_child} > ${age_parent}'],
  ])('converts %s', (expression, formula) => {
    expect(legacyFormula(expression)).toBe(formula);
    expect(() => parseXPath(formula)).not.toThrow();
  });

  it('refuses what the old editor never wrote', () => {
    expect(legacyFormula('(foods != "dk") and (("dk " in foods) or (" dk" in foods))')).toBeNull();
    expect(legacyFormula('name.upper() == "X"')).toBeNull();
    expect(legacyFormula('a b')).toBeNull();
  });
});

describe('parser', () => {
  it('reads arithmetic with XPath precedence', () => {
    const tree = parseXPath('${a} + ${b} * 2 div 4 > 1 and -${c} < 0');
    expect(tree.kind).toBe('binary');
    expect(referencedQuestions('${a} + ${b} > ${a}')).toEqual(['a', 'b']);
  });
});
