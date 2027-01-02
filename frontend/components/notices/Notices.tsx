import React, { useState } from 'react';
import { View } from '../../contexts/NavigationContext';
import { useAutomaticChecksNotice } from './useAutomaticChecksNotice';
import { useFormChangeNotice } from './useFormChangeNotice';
import { useSetupNotice } from './useSetupNotice';
import { useTestCopyNotice } from './useTestCopyNotice';
import { useVerifyEmailNotice } from './useVerifyEmailNotice';
import NoticeLine, { Notice } from './NoticeLine';

/**
 * The one line under the header: the most useful notice, the rest behind
 * "2 more", so the work starts at the top of the page whatever there is to
 * say. In order: what can spoil the data, the next step, the account, then
 * what is only good to know.
 */
const Notices: React.FC<{ view: View; aboutSurvey: boolean }> = ({ view, aboutSurvey }) => {
  const formChange = useFormChangeNotice();
  const setup = useSetupNotice();
  const email = useVerifyEmailNotice();
  const checks = useAutomaticChecksNotice();
  const testCopy = useTestCopyNotice();
  const [open, setOpen] = useState(false);

  const notices = [
    aboutSurvey && view !== 'form' ? formChange : null,
    // What the copy was made for comes before its setup.
    aboutSurvey && view !== 'form' ? testCopy : null,
    aboutSurvey ? setup : null,
    email,
    // Where people look first.
    view === 'dashboard' ? checks : null,
  ].filter((notice): notice is Notice => notice !== null);

  const several = notices.length > 1;
  const shown = open && several ? notices : notices.slice(0, 1);
  return (
    // Always there, so a notice that arrives is announced.
    <div role="status" aria-label="Notices" className="flex-shrink-0">
      {shown.length > 0 && (
        <div className="divide-y divide-gray-200 border-b border-gray-200 bg-gray-50 dark:divide-gray-800 dark:border-gray-800 dark:bg-gray-900">
          {shown.map((notice, index) => (
            <NoticeLine
              key={notice.id}
              notice={notice}
              brief={shown.length === 1}
              more={notices.length - 1}
              open={open}
              onToggle={several && index === 0 ? () => setOpen((value) => !value) : undefined}
            />
          ))}
        </div>
      )}
    </div>
  );
};

export default Notices;
