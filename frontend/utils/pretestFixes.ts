import type { PeopleProblem, PeopleReport, PretestReport } from '../services/pretestApi';
import { issueName } from './issueNames';

/** One thing to fix before the pilot, whichever kind of test interview found it. */
export interface Fix {
  id: string;
  /** Where it is fixed: in the Kobo form, or in the survey's checks. */
  where: 'Form' | 'Check';
  /** Someone in the field would be stuck, or the check is of no use. */
  serious: boolean;
  title: string;
  summary: string;
  details: string;
  questions: string[];
  /** What the people who met it answered. */
  answers: string[];
  people: string[];
}

const times = (n: number, noun: string) => `${n} ${noun}${n === 1 ? '' : 's'}`;

const TITLES: Record<PeopleProblem['kind'], (name: string) => string> = {
  answer_refused: (name) => `${name} refuses an answer`,
  no_options: (name) => `${name} has nothing to pick`,
  never_asked: (name) => `${name} is skipped for people it applies to`,
  required_not_answered: (name) => `${name} is required of people with no answer`,
  not_an_option: (name) => `${name} is missing an option`,
  flagged_by_check: (name) => `“${name}” flags people who may be fine`,
  no_such_question: (name) => name,
};
const SERIOUS: PeopleProblem['kind'][] = ['answer_refused', 'no_options'];

const fromPeople = (report: PeopleReport): Fix[] => {
  const fixes: Fix[] = [];
  const skipped = new Map<string, Fix>();
  for (const problem of report.problems) {
    // The AI answered a question the form doesn't have: its mistake, not the form's.
    if (problem.kind === 'no_such_question') continue;
    const isCheck = problem.kind === 'flagged_by_check';
    const name = isCheck ? issueName(problem.subject) : (problem.label ?? problem.subject);
    // One condition can skip half the form: that is one thing to fix, not ten.
    const same = problem.kind === 'never_asked' ? skipped.get(problem.details) : undefined;
    if (same) {
      same.questions.push(name);
      same.people = [...new Set([...same.people, ...problem.people])];
      same.title = `${same.questions.length} questions are skipped for people they apply to`;
      same.summary = `${same.people.length} of ${times(report.people, 'respondent')}`;
      continue;
    }
    const fix: Fix = {
      id: `${problem.kind}-${problem.subject}`,
      where: isCheck ? 'Check' : 'Form',
      serious: SERIOUS.includes(problem.kind),
      title: TITLES[problem.kind](name),
      summary: `${problem.count} of ${times(report.people, 'respondent')}`,
      details: problem.details,
      questions: isCheck ? [] : [name],
      answers: problem.examples,
      people: problem.people,
    };
    if (problem.kind === 'never_asked') skipped.set(problem.details, fix);
    fixes.push(fix);
  }
  return fixes;
};

const CHECKS: Partial<Record<PretestReport['checks'][number]['status'], (name: string) => string>> = {
  broken: (name) => `“${name}” can’t run`,
  always: (name) => `“${name}” flags every interview`,
  never: (name) => `“${name}” never flags anything`,
};

const fromForm = (report: PretestReport): Fix[] => [
  ...report.findings.map((finding) => ({
    id: `${finding.kind}-${finding.questions.join()}`,
    where: 'Form' as const,
    serious: finding.severity === 'error',
    title: finding.message,
    summary: `Found in ${times(report.interviews, 'test interview')}`,
    details: finding.details,
    questions: finding.questions,
    answers: [],
    people: [],
  })),
  ...report.checks.flatMap((check) => {
    const title = CHECKS[check.status];
    if (!title) return [];
    const example = Object.entries(check.example ?? {}).map(([name, value]) => `${name} = ${String(value ?? 'blank')}`);
    return {
      id: `${check.status}-${check.built_in}-${check.name}`,
      where: 'Check' as const,
      serious: check.status !== 'never',
      title: title(check.built_in ? issueName(check.name) : check.name),
      summary: `Tried in ${times(report.interviews, 'test interview')}`,
      details: check.details,
      questions: [],
      answers: example,
      people: [],
    };
  }),
];

/** Everything worth fixing, what stops an interview or makes a check useless first. */
export const fixesOf = (form: PretestReport | null, people: PeopleReport | null): Fix[] => {
  const all = [...(form ? fromForm(form) : []), ...(people ? fromPeople(people) : [])];
  return [...all.filter((fix) => fix.serious), ...all.filter((fix) => !fix.serious)];
};
