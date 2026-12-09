/**
 * A survey's custom checks as the settings page shows them, from the rules
 * the API stores. Formula checks are edited as they are; an older rule opens
 * as the formula it means when it converts cleanly, and is otherwise kept
 * read-only, as are the rules adopted from form lint.
 */

import { ValidationRule } from '../services/progressApi';
import { legacyFormula } from './checkFormula';

export type CheckSource = 'manual' | 'ai' | 'assistant' | 'linter';

export interface CustomCheck {
  id: string;
  name: string;
  message: string;
  /** The formula, or null for an older rule that has none the editor can show. */
  formula: string | null;
  /** What is stored and runs: the formula, or an older rule's expression. */
  expression: string;
  isFormula: boolean;
  rosterName: string | null;
  source: CheckSource;
  isActive: boolean;
  checkId: string;
  /** Rules from form lint and older rules without a formula can be switched off or deleted, not edited. */
  readOnly: boolean;
}

/** What the editor saves. */
export interface CheckDraft {
  name: string;
  message: string;
  formula: string;
  rosterName: string | null;
}

export const SOURCE_LABELS: Record<CheckSource, string> = {
  manual: 'You',
  ai: 'AI',
  assistant: 'Assistant',
  linter: 'Form lint',
};

const sourceOf = (rule: ValidationRule): CheckSource => {
  const source = rule.rule_data.source;
  if (source === 'ai' || source === 'assistant' || source === 'linter' || source === 'manual') return source;
  return rule.rule_name.startsWith('linter:') ? 'linter' : 'manual';
};

/** `linter:missing_required:household/age` reads "Missing required: age". */
const friendlyName = (rule: ValidationRule): string => {
  const match = /^linter:([^:]+):(.*)$/.exec(rule.rule_name);
  if (!match) return rule.rule_name;
  const what = match[1].replace(/_/g, ' ');
  const question = match[2].split('/').pop();
  return `${what.charAt(0).toUpperCase()}${what.slice(1)}${question && question !== '_form' ? `: ${question}` : ''}`;
};

export function toCustomCheck(rule: ValidationRule): CustomCheck {
  const data = rule.rule_data;
  const isFormula = data.syntax === 'xlsform';
  const source = sourceOf(rule);
  const formula = isFormula ? data.check_expression : legacyFormula(data.check_expression ?? '');
  return {
    id: rule.rule_id,
    name: source === 'linter' ? friendlyName(rule) : rule.rule_name,
    message: data.issue ?? '',
    formula,
    expression: data.check_expression ?? '',
    isFormula,
    rosterName: data.roster_name ?? null,
    source,
    isActive: rule.is_active,
    checkId: data.check_id || rule.rule_name,
    readOnly: source === 'linter' || formula === null,
  };
}

/** The rule_data a draft is saved as: always a formula check. */
export const toRuleData = (draft: CheckDraft, source?: CheckSource) => ({
  syntax: 'xlsform' as const,
  check_expression: draft.formula,
  issue: draft.message,
  roster_name: draft.rosterName,
  ...(source ? { source } : {}),
});
