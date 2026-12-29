import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useAuth } from '../contexts/AuthContext';
import WhatToFix from '../components/form/WhatToFix';
import VerifyEmailBanner from '../components/onboarding/VerifyEmailBanner';
import Banner from '../components/ui/Banner';
import Button from '../components/ui/Button';
import { Card, CardHeader } from '../components/ui/Card';
import { LogoTile } from '../components/ui/Logo';
import { Spinner } from '../components/Spinner';
import { PRIVACY_NOTICE_URL } from '../constants/links';
import { SAMPLE_FORM } from '../constants/sampleForm';
import { FormTestReport, testForm, testFormWithPeople } from '../services/formTestApi';
import type { PeopleReport } from '../services/pretestApi';
import { parseXlsForm, XlsForm } from '../utils/xlsForm';
import LoginPage from './LoginPage';

const PATH = '/test-form';

export const isFormTestPage = (location: { pathname: string }): boolean =>
  location.pathname.replace(/\/+$/, '') === PATH;

interface OpenForm {
  name: string;
  form: XlsForm;
}

// Kept in this tab only, so the form is still here after signing up, which
// can leave for Google or Microsoft and come back.
const STORAGE_KEY = 'field_compass_form_test';

const keep = (open: OpenForm | null) => {
  try {
    if (open) sessionStorage.setItem(STORAGE_KEY, JSON.stringify(open));
    else sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    // No storage, or a form too large for it: it is chosen again after signing up.
  }
};

const kept = (): OpenForm | null => {
  try {
    const saved = sessionStorage.getItem(STORAGE_KEY);
    return saved ? (JSON.parse(saved) as OpenForm) : null;
  } catch {
    return null;
  }
};

const link = 'font-medium text-indigo-600 hover:text-indigo-500 dark:text-indigo-400 dark:hover:text-indigo-300';
const message = (error: unknown) => (error instanceof Error ? error.message : 'Something went wrong. Try again.');

const DropZone: React.FC<{ onFile: (file: File) => void; onSample: () => void }> = ({ onFile, onSample }) => {
  const [over, setOver] = useState(false);
  return (
    <div>
      <label
        onDragOver={(event) => {
          event.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(event) => {
          event.preventDefault();
          setOver(false);
          const file = event.dataTransfer.files[0];
          if (file) onFile(file);
        }}
        className={`flex cursor-pointer flex-col items-center rounded-xl border-2 border-dashed px-6 py-12 text-center transition-colors focus-within:ring-2 focus-within:ring-indigo-500 ${
          over
            ? 'border-indigo-500 bg-indigo-50 dark:bg-indigo-500/10'
            : 'border-gray-300 bg-white hover:border-indigo-400 dark:border-gray-700 dark:bg-gray-900 dark:hover:border-indigo-500'
        }`}
      >
        <input
          type="file"
          accept=".xlsx"
          className="sr-only"
          onChange={(event) => {
            const file = event.target.files?.[0];
            event.target.value = ''; // the same file, corrected, can be chosen again
            if (file) onFile(file);
          }}
        />
        <span className="text-base font-semibold text-gray-900 dark:text-white">Choose your XLSForm</span>
        <span className="mt-1 text-sm text-gray-500 dark:text-gray-400">
          or drop the file here: the .xlsx you upload to Kobo.
        </span>
      </label>
      <p className="mt-3 text-center text-sm text-gray-500 dark:text-gray-400">
        No form at hand?{' '}
        <button type="button" onClick={onSample} className={link}>
          Try a sample form
        </button>
      </p>
    </div>
  );
};

/**
 * "Test your form": anyone can have an XLSForm checked, with simulated
 * interviews; with an account, respondents written by AI too. The marketing site's
 * "Test your form" buttons lead here.
 */
const FormTestPage: React.FC = () => {
  const { user } = useAuth();
  const [open, setOpen] = useState<OpenForm | null>(kept);
  const [report, setReport] = useState<FormTestReport | null>(null);
  const [people, setPeople] = useState<PeopleReport | null>(null);
  const [running, setRunning] = useState<'form' | 'people' | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [signingIn, setSigningIn] = useState<'login' | 'register' | null>(null);
  // A result for a form that has since been replaced is dropped.
  const turn = useRef(0);

  useEffect(() => {
    document.title = 'Test your form · Field Compass';
  }, [signingIn]);
  useEffect(() => {
    if (user) setSigningIn(null);
  }, [user]);

  const run = useCallback(async <T,>(what: 'form' | 'people', ask: () => Promise<T>, show: (result: T) => void) => {
    const mine = ++turn.current;
    setRunning(what);
    setError(null);
    try {
      const result = await ask();
      if (mine === turn.current) show(result);
    } catch (err) {
      if (mine === turn.current) setError(message(err));
    } finally {
      if (mine === turn.current) setRunning(null);
    }
  }, []);

  const start = useCallback(
    (next: OpenForm) => {
      setOpen(next);
      setReport(null);
      setPeople(null);
      keep(next);
      void run('form', () => testForm(next.form), setReport);
    },
    [run]
  );

  // Back from signing in with Google or Microsoft, or a reload: the same form again.
  useEffect(() => {
    const before = kept();
    if (before) start(before);
  }, [start]);

  const choose = async (file: File) => {
    setError(null);
    try {
      start({ name: file.name, form: await parseXlsForm(file) });
    } catch (err) {
      setError(message(err));
    }
  };

  const reset = () => {
    turn.current += 1;
    keep(null);
    setOpen(null);
    setReport(null);
    setPeople(null);
    setRunning(null);
    setError(null);
  };

  if (signingIn && !user) {
    return (
      <div className="relative">
        <button
          type="button"
          onClick={() => setSigningIn(null)}
          className={`absolute left-4 top-4 z-10 text-sm ${link}`}
        >
          ← {open ? 'Back to your results' : 'Back'}
        </button>
        <LoginPage
          next={PATH}
          start={signingIn}
          note={open ? 'Your form is still open. You’ll come back to it.' : undefined}
        />
      </div>
    );
  }

  return (
    <div className="min-h-full bg-gray-50 font-sans text-sm text-gray-700 dark:bg-gray-950 dark:text-gray-300">
      <header className="border-b border-gray-200 bg-white dark:border-gray-800 dark:bg-gray-950">
        <div className="mx-auto flex h-14 max-w-3xl items-center justify-between gap-4 px-4">
          <a
            href="https://fieldcompass.org/"
            className="flex items-center gap-2.5 font-semibold text-gray-900 dark:text-white"
          >
            <LogoTile />
            Field Compass
          </a>
          {user ? (
            <a href="/" className={link}>
              Open the app
            </a>
          ) : (
            <button type="button" onClick={() => setSigningIn('login')} className={link}>
              Sign in
            </button>
          )}
        </div>
      </header>
      {user && (
        <div className="mx-auto max-w-3xl">
          <VerifyEmailBanner />
        </div>
      )}

      <main className="mx-auto max-w-3xl space-y-5 px-4 py-8 sm:py-10">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-gray-900 dark:text-white">Test your form</h1>
          <p className="mt-1.5 text-base text-gray-600 dark:text-gray-400">
            Find the questions no one reaches, the constraints that refuse good answers and the lists with nothing to
            choose from, before your enumerators do.
          </p>
        </div>

        {!open && (
          <>
            <DropZone
              onFile={(file) => void choose(file)}
              onSample={() => start({ name: 'Sample household survey', form: SAMPLE_FORM })}
            />
            <p className="text-center text-xs text-gray-500 dark:text-gray-400">
              Free, no account needed. Your form’s questions and logic are sent for the test and not stored.{' '}
              <a href={PRIVACY_NOTICE_URL} target="_blank" rel="noreferrer" className="underline underline-offset-2">
                Privacy notice
              </a>
            </p>
          </>
        )}

        {open && (
          <Card className="flex flex-wrap items-center justify-between gap-3">
            <p className="min-w-0 break-words font-medium text-gray-900 dark:text-white">{open.name}</p>
            <Button onClick={reset}>Test another form</Button>
          </Card>
        )}

        {error && (
          <Banner tone="error">
            {error}
            {open && !report && running === null && (
              <>
                {' '}
                <button type="button" onClick={() => start(open)} className="font-medium underline underline-offset-2">
                  Try again
                </button>
              </>
            )}
          </Banner>
        )}

        {running === 'form' && (
          <div role="status" className="flex items-center justify-center gap-3 py-10 text-gray-600 dark:text-gray-400">
            <Spinner size="sm" />
            Reading the form and running simulated interviews…
          </div>
        )}

        {report && open && (
          <>
            {!report.pretest && (
              <Banner tone="warning">
                This form is too complex to run simulated interviews on in the time a free test gets. The problems found
                by reading the form are below.
              </Banner>
            )}
            <WhatToFix reading={report.lint} interviews={report.pretest} people={people} isSurvey={false} />
            {user ? (
              <Card className="flex flex-wrap items-center justify-between gap-4">
                <CardHeader
                  className="flex-[1_1_20rem]"
                  title="See how people would answer your form"
                  description={
                    running === 'people'
                      ? 'Writing and interviewing the respondents, which can take a minute or two.'
                      : 'Simulated respondents, written by AI, answer in their own words, so you see how your open questions work. Any problems are added to the list. Our AI provider reads the form’s questions. Uses one of your monthly AI requests.'
                  }
                />
                <Button
                  variant="primary"
                  loading={running === 'people'}
                  disabled={running !== null}
                  onClick={() => void run('people', () => testFormWithPeople(open.form), setPeople)}
                >
                  {people ? 'Interview new respondents' : 'Interview simulated respondents'}
                </Button>
              </Card>
            ) : (
              <Card>
                <CardHeader className="" title="Keep going with a free account" />
                <ul className="mt-3 list-disc space-y-1.5 pl-5 text-gray-600 dark:text-gray-400">
                  <li>
                    Simulated respondents, written by AI, answer in their own words, so you see how your open questions
                    work.
                  </li>
                  <li>When fieldwork starts, have every new submission from Kobo checked.</li>
                  <li>Each day, review a short list of what needs a look instead of the whole dataset.</li>
                </ul>
                <div className="mt-4 flex flex-wrap items-center gap-3">
                  <Button variant="primary" onClick={() => setSigningIn('register')}>
                    Create a free account
                  </Button>
                  <p className="min-w-0 flex-[1_1_14rem] text-gray-500 dark:text-gray-400">
                    Your form stays open here while you sign up.
                  </p>
                </div>
              </Card>
            )}
            {user && (
              <p className="pb-4 text-center text-gray-600 dark:text-gray-400">
                Collecting with KoboToolbox? Field Compass checks every submission during collection.{' '}
                <a href="/new" className={link}>
                  Add your project
                </a>
              </p>
            )}
          </>
        )}
      </main>
    </div>
  );
};

export default FormTestPage;
