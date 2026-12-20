import React, { useCallback, useEffect, useState } from 'react';
import { AssistantToken, listAssistantTokens, revokeAssistantToken } from '../../services/assistantTokensApi';
import Banner from '../ui/Banner';
import Button from '../ui/Button';
import ConfirmDialog from '../ui/ConfirmDialog';
import AssistantTokens, { FreshToken } from './AssistantTokens';
import ConnectSteps from './ConnectSteps';
import { AssistantLogos } from '../ui/AssistantLogo';

const date = (iso: string | null): string =>
  iso ? new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) : '—';

const ConnectionList: React.FC<{ items: AssistantToken[]; onRevoke: (token: AssistantToken) => void }> = ({
  items,
  onRevoke,
}) => (
  <ul className="divide-y divide-gray-100 dark:divide-gray-800">
    {items.map((token) => (
      <li key={token.token_id} className="flex flex-wrap items-center justify-between gap-3 py-3">
        <div className="min-w-0">
          <p className="text-sm font-medium text-gray-900 dark:text-white">
            {token.name}
            {!token.connected_app && (
              <span className="ml-2 font-mono text-xs font-normal text-gray-500">…{token.hint}</span>
            )}
          </p>
          <p className="text-xs text-gray-500 dark:text-gray-400">
            {token.connected_app ? 'Connected' : 'Token · made'} {date(token.created_at)} · last used{' '}
            {token.last_used_at ? date(token.last_used_at) : 'never'}
            {token.expires_at && ` · works until ${date(token.expires_at)}`}
          </p>
        </div>
        <Button size="sm" variant="ghost" onClick={() => onRevoke(token)}>
          Revoke
        </Button>
      </li>
    ))}
  </ul>
);

/**
 * Account settings › AI integration › Connect Claude or ChatGPT: the user's
 * own assistant reads their surveys' forms and answer summaries and writes
 * checks, as them. Claude and ChatGPT connect with an address and a sign-in;
 * developer tools, with a token, are tucked under Other apps.
 */
const AssistantSection: React.FC = () => {
  const [tokens, setTokens] = useState<AssistantToken[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [fresh, setFresh] = useState<FreshToken | null>(null);
  const [revoking, setRevoking] = useState<AssistantToken | null>(null);

  const load = useCallback(async () => {
    try {
      setTokens(await listAssistantTokens());
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load what is connected.');
    }
  }, []);

  useEffect(() => {
    load();
    // Connecting happens in another tab: coming back shows it. Quietly, since nobody asked.
    const refresh = () => {
      listAssistantTokens()
        .then(setTokens)
        .catch(() => {});
    };
    window.addEventListener('focus', refresh);
    return () => window.removeEventListener('focus', refresh);
  }, [load]);

  const revoke = async () => {
    if (!revoking) return;
    const revokedId = revoking.token_id;
    setBusy(true);
    try {
      await revokeAssistantToken(revokedId);
      if (revokedId === fresh?.id) setFresh(null);
      setRevoking(null);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not revoke access.');
    } finally {
      setBusy(false);
    }
  };

  const apps = tokens.filter((token) => token.connected_app);
  const pasted = tokens.filter((token) => !token.connected_app);

  return (
    <section className="rounded-xl border border-gray-200 bg-white p-6 shadow-card dark:border-gray-800 dark:bg-gray-900">
      <h2 className="flex items-center gap-2.5 text-base font-semibold tracking-tight text-gray-900 dark:text-white">
        <AssistantLogos className="h-4 w-4" />
        Connect Claude, ChatGPT or Gemini
      </h2>
      <p className="mt-1 text-sm text-gray-700 dark:text-gray-300">
        Ask your own Claude, ChatGPT or Gemini for the checks you need, and it adds them to your survey.
      </p>
      <p className="mt-1 text-sm text-gray-500 dark:text-gray-400">
        It sees the form, summaries of the answers and the answers a check reads when it's tested, never whole
        submissions. What it sees goes to Anthropic (Claude), OpenAI (ChatGPT) or Google (Gemini). It works as you, on
        the surveys you can open, unless a survey's owner has turned this off.
      </p>

      {error && (
        <Banner tone="error" className="mt-3" onDismiss={() => setError(null)}>
          {error}
        </Banner>
      )}

      {apps.length > 0 && (
        <div className="mt-4 rounded-md border border-gray-200 px-4 dark:border-gray-800">
          <ConnectionList items={apps} onRevoke={setRevoking} />
        </div>
      )}

      <div className="mt-5">
        <ConnectSteps />
      </div>

      <details className="mt-6 border-t border-gray-100 pt-4 dark:border-gray-800">
        <summary className="cursor-pointer text-sm font-medium text-gray-900 dark:text-white">
          Other apps{pasted.length > 0 && ` (${pasted.length})`}
          <span className="ml-2 font-normal text-gray-500 dark:text-gray-400">For developers</span>
        </summary>
        <div className="mt-4">
          <AssistantTokens fresh={fresh} onFresh={setFresh} onMade={load}>
            {pasted.length > 0 && (
              <div className="mt-4 border-t border-gray-100 dark:border-gray-800">
                <ConnectionList items={pasted} onRevoke={setRevoking} />
              </div>
            )}
          </AssistantTokens>
        </div>
      </details>

      <ConfirmDialog
        open={revoking !== null}
        title="Revoke access?"
        confirmLabel="Revoke"
        busy={busy}
        onConfirm={revoke}
        onCancel={() => setRevoking(null)}
      >
        {revoking && (
          <p>
            <strong className="text-gray-900 dark:text-white">{revoking.name}</strong> stops working at once. Checks it
            added stay.
          </p>
        )}
      </ConfirmDialog>
    </section>
  );
};

export default AssistantSection;
