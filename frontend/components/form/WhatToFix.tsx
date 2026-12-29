import React, { useMemo, useRef, useState } from 'react';
import type { LintFinding, LintReport } from '../../services/lintApi';
import type { PeopleReport, PretestReport } from '../../services/pretestApi';
import { Fix, fixesOf, Severity } from '../../utils/formFixes';
import Button from '../ui/Button';
import { Card, CardHeader } from '../ui/Card';
import { CheckResults, count, Interviews, Limits, NotTested, Sentence, Tag } from './FormCheckParts';

const GROUPS: Array<{ severity: Severity; heading: string }> = [
  { severity: 'error', heading: 'Fix before collecting' },
  { severity: 'warning', heading: 'Worth fixing' },
  { severity: 'info', heading: 'Worth knowing' },
];

const HEADING = 'mt-5 text-sm font-medium text-gray-900 dark:text-white';
const TEXT = 'max-w-prose break-words text-sm text-gray-700 dark:text-gray-300';

/** Turns a finding into a quality check; null for the ones that can't be one, or are one already. */
export type Adopt = (finding: LintFinding) => { adopting: boolean; onAdopt: () => void } | null;

const AdoptButton: React.FC<{ finding: LintFinding; adopt?: Adopt }> = ({ finding, adopt }) => {
  const adoption = finding.auto_rule ? adopt?.(finding) : null;
  if (!adoption) return null;
  return (
    <Button size="sm" loading={adoption.adopting} onClick={adoption.onAdopt}>
      Add as quality check
    </Button>
  );
};

interface DetailsProps {
  fix: Fix;
  interviews: PeopleReport['interviews'];
  adopt?: Adopt;
}

const Details: React.FC<DetailsProps> = ({ fix, interviews, adopt }) => {
  const met = interviews.filter((interview) => fix.people.includes(interview.who));
  const several = fix.findings.length > 1;
  return (
    <>
      <h4 className="break-words text-base font-semibold tracking-tight text-gray-900 dark:text-white">{fix.title}</h4>
      {fix.details.map((text) => (
        <p key={text} className={`mt-2 ${TEXT}`}>
          <Sentence text={text} />
        </p>
      ))}
      {fix.answers.length > 0 && (
        <p className={`mt-2 ${TEXT}`}>
          {fix.people.length > 0 ? 'Answers given' : 'For example'}: {fix.answers.join(' · ')}
        </p>
      )}
      {fix.why && (
        <>
          <h5 className={HEADING}>Why it matters</h5>
          <p className={`mt-1 ${TEXT}`}>
            <Sentence text={fix.why} />
          </p>
        </>
      )}
      {fix.how && (
        <>
          <h5 className={HEADING}>How to fix it</h5>
          <p className={`mt-1 whitespace-pre-wrap ${TEXT}`}>
            <Sentence text={fix.how} />
          </p>
        </>
      )}
      {several ? (
        <ul className="mt-5 divide-y divide-gray-100 border-t border-gray-100 dark:divide-gray-800 dark:border-gray-800">
          {fix.findings.map((finding, index) => (
            <li key={`${finding.question_path}-${index}`} className="flex flex-wrap items-start gap-3 py-2.5">
              <div className="min-w-0 flex-[1_1_14rem] text-sm">
                <p className="break-words text-gray-900 dark:text-white">{finding.message}</p>
                {finding.suggested_fix && (
                  <p className="mt-0.5 whitespace-pre-wrap break-words text-gray-600 dark:text-gray-400">
                    <Sentence text={finding.suggested_fix} />
                  </p>
                )}
              </div>
              <AdoptButton finding={finding} adopt={adopt} />
            </li>
          ))}
        </ul>
      ) : (
        fix.findings.map((finding) => (
          <div key={finding.check_id} className="mt-4">
            <AdoptButton finding={finding} adopt={adopt} />
          </div>
        ))
      )}
      {fix.questions.length > 0 && (
        <>
          <h5 className={HEADING}>{fix.questions.length > 1 ? 'Questions' : 'Question'}</h5>
          <p className="mt-1 break-words font-mono text-xs text-gray-600 dark:text-gray-400">
            {fix.questions.join(', ')}
          </p>
        </>
      )}
      {met.length > 0 && (
        <>
          <h5 className={`${HEADING} mb-2`}>Who met it</h5>
          <Interviews interviews={met} />
        </>
      )}
      {fix.where === 'Check' && (
        <p className="mt-5 text-sm text-gray-500 dark:text-gray-400">
          Change the check in Settings, under Quality checks.
        </p>
      )}
    </>
  );
};

/** What was done to the form, whatever it found. */
const howItWasChecked = (read: boolean, interviewed: boolean): string => {
  if (!read) return 'Field Compass ran simulated interviews.';
  return `Field Compass read your form${interviewed ? ', then ran simulated interviews' : ''}.`;
};

interface WhatToFixProps {
  reading: LintReport | null;
  interviews: PretestReport | null;
  people: PeopleReport | null;
  /** A form that is not a survey yet has no quality checks to report on. */
  isSurvey?: boolean;
  adopt?: Adopt;
  actions?: React.ReactNode;
}

/** What the form check found, as one list to work through. How each was found is not the reader's concern. */
const WhatToFix: React.FC<WhatToFixProps> = ({ reading, interviews, people, isSurvey = true, adopt, actions }) => {
  const fixes = useMemo(() => fixesOf(reading, interviews, people), [reading, interviews, people]);
  const [openId, setOpenId] = useState<string | null>(null);
  const details = useRef<HTMLDivElement>(null);
  const open = fixes.find((fix) => fix.id === openId) ?? fixes[0];

  const choose = (id: string) => {
    setOpenId(id);
    // On a phone the details are below the list, out of sight.
    requestAnimationFrame(() => details.current?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' }));
  };

  return (
    <>
      <Limits
        logicMissing={Boolean(reading?.form_logic_missing || interviews?.form_logic_missing)}
        complete={interviews?.complete ?? true}
      />
      <Card flush>
        <div
          className={`flex flex-wrap items-start justify-between gap-3 px-5 py-4 ${
            open ? 'border-b border-gray-100 dark:border-gray-800' : ''
          }`}
        >
          <CardHeader
            className="flex-[1_1_16rem]"
            title={
              fixes.length > 0 ? `${count(fixes.length, 'thing')} to fix in your form` : 'Nothing to fix in your form'
            }
            description={howItWasChecked(reading !== null, interviews !== null || people !== null)}
          />
          {actions}
        </div>
        {open && (
          <div className="md:flex">
            <div className="border-b border-gray-100 md:w-80 md:flex-shrink-0 md:border-b-0 md:border-r dark:border-gray-800">
              {GROUPS.map(({ severity, heading }) => {
                const group = fixes.filter((fix) => fix.severity === severity);
                if (group.length === 0) return null;
                return (
                  <section key={severity} aria-label={heading}>
                    <h4 className="border-b border-gray-100 bg-gray-50 px-5 py-2 text-xs font-medium text-gray-600 dark:border-gray-800 dark:bg-gray-800/40 dark:text-gray-400">
                      {heading}
                    </h4>
                    <ul className="divide-y divide-gray-100 border-b border-gray-100 last:border-b-0 dark:divide-gray-800 dark:border-gray-800">
                      {group.map((fix) => (
                        <li key={fix.id}>
                          <button
                            type="button"
                            onClick={() => choose(fix.id)}
                            aria-pressed={fix.id === open.id}
                            className={`flex w-full items-start gap-3 px-5 py-3 text-left ${
                              fix.id === open.id
                                ? 'bg-indigo-50 dark:bg-indigo-500/10'
                                : 'hover:bg-gray-50 dark:hover:bg-gray-800/60'
                            }`}
                          >
                            <span className="min-w-0 flex-1">
                              <span className="block break-words text-sm font-medium text-gray-900 dark:text-white">
                                {fix.title}
                              </span>
                              {fix.summary && (
                                <span className="mt-0.5 block text-xs text-gray-500 dark:text-gray-400">
                                  {fix.summary}
                                </span>
                              )}
                            </span>
                            {fix.where === 'Check' && <Tag tone="gray">Quality check</Tag>}
                          </button>
                        </li>
                      ))}
                    </ul>
                  </section>
                );
              })}
            </div>
            <div ref={details} className="min-w-0 flex-1 px-5 py-5">
              <Details key={open.id} fix={open} interviews={people?.interviews ?? []} adopt={adopt} />
            </div>
          </div>
        )}
        {interviews && <NotTested rows={interviews.not_tested} />}
        {isSurvey && interviews && <CheckResults checks={interviews.checks} />}
        {people && (
          <details className="border-t border-gray-100 px-5 py-3 text-sm text-gray-600 dark:border-gray-800 dark:text-gray-400">
            <summary className="cursor-pointer">What the {people.people} simulated respondents answered</summary>
            <div className="mt-3">
              <Interviews interviews={people.interviews} />
            </div>
          </details>
        )}
      </Card>
    </>
  );
};

export default WhatToFix;
