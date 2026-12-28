import React, { useMemo, useRef, useState } from 'react';
import { PeopleReport, PretestReport } from '../../services/pretestApi';
import { Fix, fixesOf } from '../../utils/pretestFixes';
import { Card, CardHeader } from '../ui/Card';
import { CHECK_STATUS, CheckResults, count, Interviews, Limits, NotTested, Sentence, Tag } from './PretestResults';

const HEADING = 'mt-5 text-sm font-medium text-gray-900 dark:text-white';

const Details: React.FC<{ fix: Fix; interviews: PeopleReport['interviews'] }> = ({ fix, interviews }) => {
  const met = interviews.filter((interview) => fix.people.includes(interview.who));
  return (
    <>
      <h4 className="text-base font-semibold tracking-tight text-gray-900 dark:text-white">{fix.title}</h4>
      <p className="mt-2 max-w-prose break-words text-sm text-gray-700 dark:text-gray-300">
        <Sentence text={fix.details} />
      </p>
      {fix.answers.length > 0 && (
        <p className="mt-2 break-words text-sm text-gray-700 dark:text-gray-300">
          {fix.people.length > 0 ? 'They answered' : 'For example'}: {fix.answers.join(' · ')}
        </p>
      )}
      {fix.questions.length > 1 && (
        <>
          <h5 className={HEADING}>Questions</h5>
          <ul className="mt-1.5 space-y-1 text-sm text-gray-700 dark:text-gray-300">
            {fix.questions.map((question) => (
              <li key={question} className="break-words">
                {question}
              </li>
            ))}
          </ul>
        </>
      )}
      {met.length > 0 && (
        <>
          <h5 className={`${HEADING} mb-2`}>Who met it</h5>
          <Interviews interviews={met} />
        </>
      )}
      <p className="mt-5 text-sm text-gray-500 dark:text-gray-400">
        {fix.where === 'Form' ? 'Fix it in the form in Kobo.' : 'Fix it in Settings, under Quality checks.'}
      </p>
    </>
  );
};

interface WhatToFixProps {
  form: PretestReport | null;
  people: PeopleReport | null;
  /** Beside the title: which run is open, or making a new copy. */
  actions?: React.ReactNode;
}

/** What the test interviews found, as one list to work through, with the interviews behind it. */
const WhatToFix: React.FC<WhatToFixProps> = ({ form, people, actions }) => {
  const fixes = useMemo(() => fixesOf(form, people), [form, people]);
  const [openId, setOpenId] = useState<string | null>(null);
  const details = useRef<HTMLDivElement>(null);
  const open = fixes.find((fix) => fix.id === openId) ?? fixes[0];
  const checks = [...(form?.checks ?? [])].sort((a, b) => CHECK_STATUS[a.status].order - CHECK_STATUS[b.status].order);

  const choose = (id: string) => {
    setOpenId(id);
    // On a phone the details are below the list, out of sight.
    requestAnimationFrame(() => details.current?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' }));
  };

  return (
    <>
      {form && <Limits report={form} />}
      <Card flush>
        <div
          className={`flex flex-wrap items-start justify-between gap-3 px-5 py-4 ${
            open ? 'border-b border-gray-100 dark:border-gray-800' : ''
          }`}
        >
          <CardHeader
            className="flex-[1_1_16rem]"
            title={fixes.length > 0 ? `What to fix before the pilot (${fixes.length})` : 'Nothing to fix'}
            description={
              fixes.length > 0
                ? 'What the simulated interviews ran into, in the form and in the checks.'
                : 'Every simulated interview got through the form, and the checks behaved.'
            }
          />
          {actions}
        </div>
        {open && (
          <div className="md:flex">
            <ul className="divide-y divide-gray-100 border-b border-gray-100 md:w-80 md:flex-shrink-0 md:border-b-0 md:border-r dark:divide-gray-800 dark:border-gray-800">
              {fixes.map((fix) => (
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
                      <span className="mt-0.5 block text-xs text-gray-500 dark:text-gray-400">{fix.summary}</span>
                    </span>
                    <Tag tone={fix.serious ? 'red' : 'amber'}>{fix.where}</Tag>
                  </button>
                </li>
              ))}
            </ul>
            <div ref={details} className="min-w-0 flex-1 px-5 py-5">
              <Details key={open.id} fix={open} interviews={people?.interviews ?? []} />
            </div>
          </div>
        )}
        {form && <NotTested rows={form.not_tested} />}
      </Card>
      {people && (
        <Card>
          <CardHeader
            title="The respondents"
            description={`${count(people.people, 'person', 'people')} simulated by AI, and everything they answered.`}
          />
          <Interviews interviews={people.interviews} />
        </Card>
      )}
      {form && <CheckResults checks={checks} />}
    </>
  );
};

export default WhatToFix;
