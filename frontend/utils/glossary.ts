/**
 * The named counts and measurements, in the words every screen uses for them.
 *
 * The backend computes each one once (backend/services/metrics.py), so
 * Submissions, Data quality, Field team and Progress agree to the submission.
 * Show these names word for word, and these definitions behind the ⓘ; the
 * reasoning is in docs/ui-ux-review/wireframes/W6-field-team-data-quality-progress.md.
 *
 * Submissions = Needs review + On hold + Clean + Approved + Not approved.
 */
export interface Term {
  name: string;
  definition: string;
}

export const GLOSSARY = {
  submissions: {
    name: 'Submissions',
    definition: 'Every submission pulled from Kobo, except deleted ones.',
  },
  flagged: {
    name: 'Flagged',
    definition: 'At least one check found an issue, whatever a reviewer decided.',
  },
  needsReview: {
    name: 'Needs review',
    definition: 'Flagged, and no decision in Kobo yet.',
  },
  onHold: {
    name: 'On hold',
    definition: 'Marked On hold in Kobo by a reviewer.',
  },
  clean: {
    name: 'Clean',
    definition: 'Not flagged, and no decision in Kobo yet.',
  },
  reviewed: {
    name: 'Reviewed',
    definition:
      'Marked Approved or Not approved in Kobo by a reviewer. Shows how far review has got, not how good the interviews were.',
  },
  approved: {
    name: 'Approved',
    definition: 'Marked Approved in Kobo by a reviewer.',
  },
  notApproved: {
    name: 'Not approved',
    definition: 'Marked Not approved in Kobo by a reviewer. Never counted toward the target.',
  },
  done: {
    name: 'Done',
    definition:
      'Every submission except Not approved, approved yet or not. Toward the targets, each group of the sampling plan counts up to its own target: extra interviews in one group don’t make up for another’s shortfall.',
  },
  duration: {
    name: 'Duration',
    definition:
      'The median length of an interview: active time from the audit log or, without one, the time from the start question to the end question, pauses included. The duration check uses the same measure.',
  },
  dkRate: {
    name: 'Don’t-know rate',
    definition: 'Don’t-know answers out of the answers to questions that allow one.',
  },
  issuesPerSubmission: {
    name: 'Issues per submission',
    definition:
      'Everything the checks found, divided by the submissions. A flagged submission can have several issues.',
  },
} satisfies Record<string, Term>;

/** `part` as a whole-number percent of `whole`, or null when there is no whole. */
export const percentOf = (part: number, whole: number): number | null =>
  whole > 0 ? Math.round((part / whole) * 100) : null;

/** A percent for display, or an em dash when there is nothing to divide by. */
export const formatPercent = (value: number | null | undefined): string =>
  value === null || value === undefined ? '—' : `${value}%`;

/** "1 needs review", "3 need review": the Submissions tab's own words, for pull summaries. */
export const needReview = (n: number): string => `${n} ${n === 1 ? 'needs' : 'need'} review`;
