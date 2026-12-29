import React, { useEffect, useState } from 'react';
import { useAuth } from '../contexts/AuthContext';
import { LogoTile } from '../components/ui/Logo';
import { Spinner } from '../components/Spinner';
import Banner from '../components/ui/Banner';
import Button from '../components/ui/Button';
import { ConnectionRequest, answerConnection, describeConnection } from '../services/assistantTokensApi';
import LoginPage from './LoginPage';

/** The sealed request an AI app's OAuth sign-in sent here, if this is that page. */
export function connectRequestFrom(location: { pathname: string; search: string }): string | null {
  if (location.pathname.replace(/\/+$/, '') !== '/connect-assistant') return null;
  return new URLSearchParams(location.search).get('request') ?? '';
}

const CAN = [
  'See the surveys you can open, their forms and summaries of their answers (counts and ranges, never text answers)',
  'See the projects in your Kobo account and add them as surveys, using the Kobo key saved here (never shown to the app)',
  'Test checks on your data, seeing the answers those checks read for a few submissions',
  'See flagged submissions, with the enumerator and what the checks found (text answers only as their length), and each enumerator’s results',
  'Approve submissions, or mark them not approved or on hold, here and in Kobo, on surveys you can edit',
  'Add, turn on, change, switch off and delete checks on surveys you can edit',
  'Change the settings of surveys you own, such as the codes that mean "don\'t know"',
];

/**
 * An AI app (Claude.ai, ChatGPT) asks to connect to Field Compass: the page
 * OAuth sends the person to. Signed in, they see which app, where it sends
 * them back, and what it could do as them; Allow sends the app a one-time
 * code, Don't allow tells it no.
 */
const ConnectAssistantPage: React.FC<{ request: string }> = ({ request }) => {
  const { user } = useAuth();
  const [asked, setAsked] = useState<ConnectionRequest | null>(null);
  const [error, setError] = useState<string | null>(request ? null : 'This link is incomplete.');
  const [busy, setBusy] = useState<'allow' | 'deny' | null>(null);

  useEffect(() => {
    document.title = 'Connect an AI app · Field Compass';
  }, []);

  useEffect(() => {
    if (!user || !request) return;
    describeConnection(request)
      .then(setAsked)
      .catch((err) => setError(err instanceof Error ? err.message : 'This request can’t be read.'));
  }, [user, request]);

  if (!user) return <LoginPage next={`/connect-assistant?request=${encodeURIComponent(request)}`} />;

  const answer = async (allow: boolean) => {
    setBusy(allow ? 'allow' : 'deny');
    try {
      const { redirect } = await answerConnection(request, allow);
      window.location.assign(redirect);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Something went wrong. Try connecting again.');
      setBusy(null);
    }
  };

  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-gray-50 px-4 py-10 dark:bg-gray-950">
      <div className="w-full max-w-md animate-fade-in">
        <div className="mb-8 flex flex-col items-center text-center">
          <LogoTile size="lg" />
          <h1 className="mt-5 text-2xl font-semibold tracking-tight text-gray-900 dark:text-white">
            {asked ? `Connect ${asked.client_name}?` : 'Connect an AI app'}
          </h1>
        </div>
        <div className="space-y-4 rounded-2xl border border-gray-200 bg-white p-6 shadow-[0_1px_2px_rgb(0_0_0/0.04),0_8px_32px_-12px_rgb(0_0_0/0.12)] dark:border-gray-800 dark:bg-gray-900/80 sm:p-7">
          {error ? (
            <Banner tone="error">{error}</Banner>
          ) : !asked ? (
            <div className="flex items-center justify-center gap-2 py-4 text-sm text-gray-500 dark:text-gray-400">
              <Spinner size="sm" />
              <span>Reading the request…</span>
            </div>
          ) : (
            <>
              <p className="text-sm text-gray-700 dark:text-gray-300">
                <strong className="text-gray-900 dark:text-white">{asked.client_name}</strong> wants to work with your
                Field Compass account, <strong className="text-gray-900 dark:text-white">{user.email}</strong>. The app
                could:
              </p>
              <ul className="list-disc space-y-1 pl-5 text-sm text-gray-700 dark:text-gray-300">
                {CAN.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
              <p className="text-xs text-gray-500 dark:text-gray-400">
                Everything the app reads goes to the app’s AI provider. You'll go back to{' '}
                <strong className="font-mono text-gray-700 dark:text-gray-300">{asked.redirect_host}</strong>. You can
                disconnect the app any time in Account settings › AI integration.
              </p>
              <div className="flex justify-end gap-2 pt-2">
                <Button
                  variant="ghost"
                  loading={busy === 'deny'}
                  disabled={busy !== null}
                  onClick={() => answer(false)}
                >
                  Don't allow
                </Button>
                <Button
                  variant="primary"
                  loading={busy === 'allow'}
                  disabled={busy !== null}
                  onClick={() => answer(true)}
                >
                  Allow
                </Button>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
};

export default ConnectAssistantPage;
