import type { LintFinding, LintReport } from '../services/lintApi';
import type { PeopleProblem, PeopleReport, PretestFinding, PretestReport } from '../services/pretestApi';
import { issueName } from './issueNames';

export type Severity = 'error' | 'warning' | 'info';

/** One thing to fix in a form or its checks, however it was found. */
export interface Fix {
  id: string;
  /** Where it is fixed: in the Kobo form, or in the survey's checks. */
  where: 'Form' | 'Check';
  severity: Severity;
  title: string;
  /** Who met it, or how many questions it is about. */
  summary: string | null;
  /** What is wrong, a paragraph each. */
  details: string[];
  why: string | null;
  how: string | null;
  questions: string[];
  /** What the people who met it answered. */
  answers: string[];
  people: string[];
  /** The findings behind it, for the ones that can become a quality check. */
  findings: LintFinding[];
}

const times = (n: number, noun: string) => `${n} ${noun}${n === 1 ? '' : 's'}`;
const unique = (items: string[]) => [...new Set(items)];

const fix = (about: Pick<Fix, 'id' | 'severity' | 'title'> & Partial<Fix>): Fix => ({
  where: 'Form',
  summary: null,
  details: [],
  why: null,
  how: null,
  questions: [],
  answers: [],
  people: [],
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

const TITLES: Record<PeopleProblem['kind'], (name: string) => string> = {
  answer_refused: (name) => `${name} refuses an answer`,
  no_options: (name) => `${name} has nothing to pick`,
  never_asked: (name) => `${name} is skipped for people who should be asked`,
  required_not_answered: (name) => `${name} is required of people with nothing to answer`,
  not_an_option: (name) => `${name} is missing an option`,
  flagged_by_check: (name) => `“${name}” flags people who may be fine`,
  no_such_question: (name) => name,
};
/**
 * Whether what a respondent met is worth fixing. Respondents written by AI slip
 * too, so it takes a reason. A question left with no options, or a check that
 * flags most of them, speaks for itself.
 */
const holds = (problem: PeopleProblem, total: number) =>
  problem.kind === 'no_options' ||
  (problem.kind === 'flagged_by_check' ? problem.count * 2 > total : Boolean(problem.why));

const STOPS: PeopleProblem['kind'][] = ['answer_refused', 'no_options'];

const fromPeople = (problem: PeopleProblem, total: number): Fix => {
  const isCheck = problem.kind === 'flagged_by_check';
  const name = isCheck ? issueName(problem.subject) : (problem.label ?? problem.subject);
  return fix({
    id: `${problem.kind}-${problem.subject}`,
    where: isCheck ? 'Check' : 'Form',
    severity: STOPS.includes(problem.kind) ? 'error' : 'warning',
    title: TITLES[problem.kind](name),
    summary: `${problem.count} of ${times(total, 'respondent')}`,
    details: [problem.details],
    why: problem.why ?? null,
    how: problem.fix ?? null,
    questions: isCheck ? [] : [problem.subject],
    answers: problem.examples,
    people: problem.people,
  });
};

// Different ways of meeting one problem with a question's skip logic, its
// constraint or its choices.
const SAME: Array<{ interviews: string[]; reading: string[]; people: PeopleProblem['kind'][] }> = [
  {
    interviews: ['never_shown'],
    reading: ['unreachable_question', 'condition_missing_choice'],
    people: ['never_asked'],
  },
  { interviews: ['always_shown'], reading: ['condition_missing_choice'], people: [] },
  { interviews: ['refuses_all', 'sometimes_refuses_all'], reading: [], people: ['answer_refused'] },
  { interviews: ['no_options'], reading: [], people: ['no_options'] },
];

/**
 * Everything worth fixing, as one list with each problem in it once: what
 * reading the form found, what the simulated interviews ran into, and what
 * respondents written by AI met. What stops an interview comes first.
 */
export const fixesOf = (
  reading: LintReport | null,
  interviews: PretestReport | null,
  people: PeopleReport | null
): Fix[] => {
  let read = reading?.findings ?? [];
  let met = (people?.problems ?? []).filter((problem) => holds(problem, people?.people ?? 0));

  const tried = (interviews?.findings ?? []).map((finding) => {
    const made = fromInterviews(finding);
    const same = SAME.find((group) => group.interviews.includes(finding.kind));
    if (!same) return made;
    const isRead = (f: LintFinding) => same.reading.includes(f.check_id) && finding.questions.includes(nameOf(f));
    const isMet = (p: PeopleProblem) => same.people.includes(p.kind) && finding.questions.includes(p.subject);
    const alsoRead = read.filter(isRead);
    const alsoMet = met.filter(isMet);
    read = read.filter((f) => !isRead(f));
    met = met.filter((p) => !isMet(p));
    const who = unique(alsoMet.flatMap((p) => p.people));
    return {
      ...made,
      // Reading the form names the cause; the interviews show that it bites.
      details: unique([...alsoRead.flatMap((f) => (f.details ? [f.details] : [])), ...made.details]),
      why: alsoRead[0]?.why_it_matters ?? alsoMet[0]?.why ?? null,
      how: alsoRead[0]?.suggested_fix ?? alsoMet[0]?.fix ?? null,
      answers: unique(alsoMet.flatMap((p) => p.examples)),
      people: who,
      summary: who.length > 0 ? `${who.length} of ${times(people?.people ?? 0, 'respondent')}` : null,
    };
  });

  // One condition can skip half the form: that is one thing to fix, not ten.
  const skipped = new Map<string, Fix>();
  const fromThem = met.flatMap((problem) => {
    const made = fromPeople(problem, people?.people ?? 0);
    const same = problem.kind === 'never_asked' ? skipped.get(problem.details) : undefined;
    if (!same) {
      if (problem.kind === 'never_asked') skipped.set(problem.details, made);
      return made;
    }
    same.questions.push(problem.subject);
    same.people = unique([...same.people, ...problem.people]);
    same.title = `${same.questions.length} questions are skipped for people who should be asked`;
    same.summary = `${same.people.length} of ${times(people?.people ?? 0, 'respondent')}`;
    return [];
  });

  const all = [...tried, ...fromReading(read), ...(interviews ? fromChecks(interviews) : []), ...fromThem];
  return (['error', 'warning', 'info'] as const).flatMap((severity) => all.filter((f) => f.severity === severity));
};
