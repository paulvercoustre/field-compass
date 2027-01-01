import type { LintFinding, LintReport } from '../services/lintApi';
import type { PretestFinding, PretestReport } from '../services/pretestApi';
import { issueName } from './issueNames';

export type Severity = 'error' | 'warning' | 'info';

/** One thing to fix in a form or its checks, however it was found. */
export interface Fix {
  id: string;
  /** Where it is fixed: in the Kobo form, or in the survey's checks. */
  where: 'Form' | 'Check';
  severity: Severity;
  title: string;
  /** What is wrong, a paragraph each. */
  details: string[];
  why: string | null;
  how: string | null;
  questions: string[];
  /** Answers that show it. */
  answers: string[];
  /** The findings behind it, for the ones that can become a quality check. */
  findings: LintFinding[];
}

const unique = (items: string[]) => [...new Set(items)];

const fix = (about: Pick<Fix, 'id' | 'severity' | 'title'> & Partial<Fix>): Fix => ({
  where: 'Form',
  details: [],
  why: null,
  how: null,
  questions: [],
  answers: [],
  findings: [],
  ...about,
});

// The same slip on many questions is one thing to go through, not a page of rows.
const TOGETHER: Record<string, (n: number) => string> = {
  missing_required: (n) => `${n} questions can be left blank`,
  unbounded_numeric: (n) => `${n} questions accept any number`,
  unbounded_date: (n) => `${n} questions accept any date`,
  orphan_choice_list: (n) => `${n} choice lists are never used`,
};
const TOGETHER_FROM = 3;

const nameOf = (finding: LintFinding) => finding.question_path?.split('/').pop() ?? '';
const severityOf = (severity: string): Severity => (severity === 'error' || severity === 'warning' ? severity : 'info');

const fromReading = (findings: LintFinding[]): Fix[] => {
  const byCheck = new Map<string, LintFinding[]>();
  for (const finding of findings) byCheck.set(finding.check_id, [...(byCheck.get(finding.check_id) ?? []), finding]);
  return [...byCheck].flatMap(([check, found]) => {
    if (TOGETHER[check] && found.length >= TOGETHER_FROM) {
      return fix({
        id: check,
        severity: severityOf(found[0].severity),
        title: TOGETHER[check](found.length),
        why: found[0].why_it_matters,
        findings: found,
      });
    }
    return found.map((finding, index) =>
      fix({
        // A check on the whole form can report more than once.
        id: `${check}-${finding.question_path ?? ''}-${index}`,
        severity: severityOf(finding.severity),
        title: finding.message,
        details: finding.details ? [finding.details] : [],
        why: finding.why_it_matters,
        how: finding.suggested_fix,
        questions: finding.question_path ? [nameOf(finding)] : [],
        findings: [finding],
      })
    );
  });
};

const fromInterviews = (finding: PretestFinding): Fix =>
  fix({
    id: `${finding.kind}-${finding.questions.join()}`,
    severity: finding.severity,
    title: finding.message,
    details: [finding.details],
    questions: finding.questions,
  });

const CHECKS: Partial<Record<PretestReport['checks'][number]['status'], (name: string) => string>> = {
  broken: (name) => `“${name}” can’t run`,
  always: (name) => `“${name}” flags every interview`,
  never: (name) => `“${name}” never flags anything`,
};

const fromChecks = (report: PretestReport): Fix[] =>
  report.checks.flatMap((check) => {
    const title = CHECKS[check.status];
    if (!title) return [];
    return fix({
      id: `${check.status}-${check.built_in}-${check.name}`,
      where: 'Check',
      severity: check.status === 'never' ? 'warning' : 'error',
      title: title(check.built_in ? issueName(check.name) : check.name),
      details: [check.details],
      answers: Object.entries(check.example ?? {}).map(([name, value]) => `${name} = ${String(value ?? 'blank')}`),
    });
  });

// Different ways of meeting one problem with a question's skip logic.
const SAME: Record<string, string[]> = {
  never_shown: ['unreachable_question', 'condition_missing_choice'],
  always_shown: ['condition_missing_choice'],
};

/**
 * Everything worth fixing, as one list with each problem in it once: what
 * reading the form found and what the simulated interviews showed. What stops
 * an interview comes first. What respondents written by AI ran into is not in
 * it: they are sample data, and don't know the survey's design.
 */
export const fixesOf = (reading: LintReport | null, interviews: PretestReport | null): Fix[] => {
  let read = reading?.findings ?? [];

  const tried = (interviews?.findings ?? []).map((finding) => {
    const made = fromInterviews(finding);
    const isRead = (f: LintFinding) =>
      (SAME[finding.kind] ?? []).includes(f.check_id) && finding.questions.includes(nameOf(f));
    const alsoRead = read.filter(isRead);
    read = read.filter((f) => !isRead(f));
    return {
      ...made,
      // Reading the form names the cause; the interviews show that it bites.
      details: unique([...alsoRead.flatMap((f) => (f.details ? [f.details] : [])), ...made.details]),
      why: alsoRead[0]?.why_it_matters ?? null,
      how: alsoRead[0]?.suggested_fix ?? null,
    };
  });

  const all = [...tried, ...fromReading(read), ...(interviews ? fromChecks(interviews) : [])];
  return (['error', 'warning', 'info'] as const).flatMap((severity) => all.filter((f) => f.severity === severity));
};
