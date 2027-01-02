import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useAuth } from '../contexts/AuthContext';
import WhatToFix from '../components/form/WhatToFix';
import NoticeLine from '../components/notices/NoticeLine';
import { useVerifyEmailNotice } from '../components/notices/useVerifyEmailNotice';
import Banner from '../components/ui/Banner';
import Button from '../components/ui/Button';
import { Card, CardHeader } from '../components/ui/Card';
import { LogoTile } from '../components/ui/Logo';
import { Spinner } from '../components/Spinner';
import { PRIVACY_NOTICE_URL } from '../constants/links';
import { SAMPLE_FORM } from '../constants/sampleForm';
import { FormTestReport, testForm } from '../services/formTestApi';
import { FORM_TEST_PATH, SIMULATE_PATH } from '../utils/appUrl';
import { keepForm, keepGeneration, keptForm, OpenForm } from '../utils/testForm';
import { parseXlsForm } from '../utils/xlsForm';
import LoginPage from './LoginPage';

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
        <span className="mt-3 text-sm text-gray-500 dark:text-gray-400">
          Form only in Kobo? Open the project’s Form page and choose Download XLS.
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
 * interviews. From there, with an account, into the app: a survey made from the
 * form and filled with simulated responses (SimulatePage), which `onGenerate`
 * opens. The marketing site's "Test your form" buttons lead here.
 */
const VerifyEmail: React.FC = () => {
  const notice = useVerifyEmailNotice();
  return notice && <NoticeLine notice={notice} />;
};

const FormTestPage: React.FC<{ onGenerate: () => void }> = ({ onGenerate }) => {
  const { user } = useAuth();
  const [open, setOpen] = useState<OpenForm | null>(keptForm);
  const [report, setReport] = useState<FormTestReport | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [signingIn, setSigningIn] = useState<{ start: 'login' | 'register'; generate: boolean } | null>(null);
  // A result for a form that has since been replaced is dropped.
  const turn = useRef(0);

  useEffect(() => {
    document.title = 'Test your form · Field Compass';
  }, [signingIn]);
  useEffect(() => {
    if (!user || !signingIn) return;
    setSigningIn(null);
    if (signingIn.generate) onGenerate();
  }, [user, signingIn, onGenerate]);

  const start = useCallback(async (next: OpenForm) => {
    const mine = ++turn.current;
    setOpen(next);
    setReport(null);
    setError(null);
    setRunning(true);
    keepForm(next);
    try {
      const result = await testForm(next.form);
      if (mine === turn.current) setReport(result);
    } catch (err) {
      if (mine === turn.current) setError(message(err));
    } finally {
      if (mine === turn.current) setRunning(false);
    }
  }, []);

  // Back from signing in with Google or Microsoft, or a reload: the same form again.
  useEffect(() => {
    const before = keptForm();
    if (before) void start(before);
  }, [start]);

  const choose = async (file: File) => {
    setError(null);
    try {
      await start({ name: file.name, form: await parseXlsForm(file) });
    } catch (err) {
      setError(message(err));
    }
  };

  const reset = () => {
    turn.current += 1;
    keepForm(null);
    setOpen(null);
    setReport(null);
    setRunning(false);
    setError(null);
  };

  const signIn = (how: 'login' | 'register', generating = false) => {
    // Kept for coming back from Google or Microsoft: only what was asked for last.
    keepGeneration(generating ? 'asked' : null);
    setSigningIn({ start: how, generate: generating });
  };

  const generate = () => {
    if (!user) {
      signIn('register', true);
      return;
    }
    keepGeneration('asked');
    onGenerate();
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
          next={signingIn.generate ? SIMULATE_PATH : FORM_TEST_PATH}
          start={signingIn.start}
          note={
            signingIn.generate
              ? 'Then see your survey filled with simulated responses.'
              : open
                ? 'Your form is still open. You’ll come back to it.'
                : undefined
          }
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
            <button type="button" onClick={() => signIn('login')} className={link}>
              Sign in
            </button>
          )}
        </div>
      </header>
      {user && (
        <div className="mx-auto max-w-3xl">
          <VerifyEmail />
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
              onSample={() => void start({ name: 'Sample household survey', form: SAMPLE_FORM })}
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
            {open && !report && !running && (
              <>
                {' '}
                <button
                  type="button"
                  onClick={() => void start(open)}
                  className="font-medium underline underline-offset-2"
                >
                  Try again
                </button>
              </>
            )}
          </Banner>
        )}

        {running && (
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
            <WhatToFix reading={report.lint} interviews={report.pretest} isSurvey={false} />
            <Card>
              <CardHeader
                className=""
                title="See your survey filled with data"
                description="Field Compass makes a survey from your form and fills it with simulated responses, so you see what the checks catch and how your open questions work. The respondents are simulated and written by AI."
              />
              <div className="mt-4 flex flex-wrap items-center gap-3">
                <Button variant="primary" onClick={generate}>
                  Generate simulated responses
                </Button>
                <p className="min-w-0 flex-[1_1_14rem] text-gray-500 dark:text-gray-400">
                  {user
                    ? 'Uses one of your monthly AI requests. '
                    : 'Needs a free account. Your form stays open while you sign up. '}
                  The survey is saved in your account, and our AI provider reads the form’s questions.
                </p>
              </div>
            </Card>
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
