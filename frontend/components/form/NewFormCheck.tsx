import React, { useEffect, useState } from 'react';
import { lintForm, LintReport } from '../../services/lintApi';
import { Spinner } from '../Spinner';
import Banner from '../ui/Banner';
import WhatToFix from './WhatToFix';

interface NewFormCheckProps {
  form: Record<string, unknown>;
  /** The label language findings quote, as a sheet column (`label::French (fr)`). */
  labelColumn?: string | null;
}

/** What to fix in the form of a survey being created, read as soon as it is chosen. */
const NewFormCheck: React.FC<NewFormCheckProps> = ({ form, labelColumn }) => {
  const [report, setReport] = useState<LintReport | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => setReport(null), [form]);
  useEffect(() => {
    let stale = false;
    setError(null);
    lintForm(form, labelColumn)
      .then((next) => !stale && setReport(next))
      .catch((err) => !stale && setError(err instanceof Error ? err.message : 'Could not check this form.'));
    return () => {
      stale = true;
    };
  }, [form, labelColumn]);

  if (error) return <Banner tone="error">{error}</Banner>;
  if (!report) {
    return (
      <p role="status" className="flex items-center gap-2 text-sm text-gray-600 dark:text-gray-400">
        <Spinner size="sm" /> Reading your form…
      </p>
    );
  }
  return <WhatToFix reading={report} interviews={null} people={null} isSurvey={false} />;
};

export default NewFormCheck;
