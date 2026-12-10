import React, { useCallback, useEffect, useState } from 'react';
import {
  AssistantToken,
  TokenLifetime,
  createAssistantToken,
  listAssistantTokens,
  mcpServerUrl,
  revokeAssistantToken,
} from '../../services/assistantTokensApi';
import Banner from '../ui/Banner';
import Button from '../ui/Button';
import ConfirmDialog from '../ui/ConfirmDialog';
import { PlusIcon } from '../ui/icons';

type Client = 'claude-code' | 'cursor' | 'vscode' | 'claude-desktop';

const CLIENTS: Record<Client, string> = {
  'claude-code': 'Claude Code',
  cursor: 'Cursor',
  vscode: 'VS Code',
  'claude-desktop': 'Claude Desktop',
};

const setup = (client: Client, url: string, token: string): string => {
  if (client === 'claude-code') {
    return `claude mcp add --transport http field-compass "${url}" --header "Authorization: Bearer ${token}"`;
  }
  if (client === 'cursor') {
    return JSON.stringify(
      { mcpServers: { 'field-compass': { url, headers: { Authorization: `Bearer ${token}` } } } },
      null,
      2
    );
  }
  if (client === 'vscode') {
    return JSON.stringify(
      {
        servers: {
          'field-compass': {
            type: 'http',
            url,
            headers: { Authorization: `Bearer ${token}` },
          },
        },
      },
      null,
      2
    );
  }
  return JSON.stringify(
    {
      mcpServers: {
        'field-compass': {
          command: 'npx',
          args: ['-y', 'mcp-remote', url, '--header', `Authorization:Bearer ${token}`],
        },
      },
    },
    null,
    2
  );
};

const WHERE: Record<Client, string> = {
  'claude-code': 'Run this in a terminal:',
  cursor: 'Add this to .cursor/mcp.json (Cursor):',
  vscode: 'Add this to .vscode/mcp.json or your VS Code MCP settings:',
  'claude-desktop': 'Add this to claude_desktop_config.json (Settings › Developer › Edit config), then restart:',
};

const date = (iso: string | null): string =>
  iso ? new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) : '—';

const CopyBlock: React.FC<{ text: string; label: string }> = ({ text, label }) => {
  const [copied, setCopied] = useState(false);
  return (
    <div className="relative">
      <pre className="overflow-x-auto whitespace-pre-wrap break-all rounded-md bg-gray-900 p-3 pr-16 font-mono text-xs text-gray-100">
        {text}
      </pre>
      <button
        type="button"
        aria-label={label}
        onClick={() => {
          navigator.clipboard
            ?.writeText(text)
            .then(() => {
              setCopied(true);
              setTimeout(() => setCopied(false), 1500);
            })
            .catch(() => {});
        }}
        className="absolute right-2 top-2 rounded bg-gray-700 px-2 py-0.5 text-xs font-medium text-white hover:bg-gray-600"
      >
        {copied ? 'Copied' : 'Copy'}
      </button>
    </div>
  );
};

/**
 * Account settings › AI integration › Connect your AI assistant. A token
 * lets Claude Code, Cursor, VS Code or Claude Desktop read your surveys' forms and
 * answer summaries and write checks, as you. Its text is shown once.
 */
const AssistantSection: React.FC = () => {
  const [tokens, setTokens] = useState<AssistantToken[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState('');
  const [days, setDays] = useState<TokenLifetime>(90);
  const [busy, setBusy] = useState(false);
  const [fresh, setFresh] = useState<string | null>(null);
  const [freshTokenId, setFreshTokenId] = useState<string | null>(null);
  const [client, setClient] = useState<Client>('claude-code');
  const [revoking, setRevoking] = useState<AssistantToken | null>(null);

  const load = useCallback(async () => {
    try {
      setTokens(await listAssistantTokens());
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load your tokens.');
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const create = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const made = await createAssistantToken(name.trim(), days);
      setFresh(made.token);
      setFreshTokenId(made.token_id);
      setCreating(false);
      setName('');
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not make the token.');
    } finally {
      setBusy(false);
    }
  };

  const revoke = async () => {
    if (!revoking) return;
    const revokedId = revoking.token_id;
    setBusy(true);
    try {
      await revokeAssistantToken(revokedId);
      if (revokedId === freshTokenId) {
        setFresh(null);
        setFreshTokenId(null);
      }
      setRevoking(null);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not revoke the token.');
    } finally {
      setBusy(false);
    }
  };

  const url = mcpServerUrl();

  return (
    <section className="rounded-xl border border-gray-200 bg-white p-6 shadow-card dark:border-gray-800 dark:bg-gray-900">
      <div className="mb-1 flex items-start justify-between gap-4">
        <div>
          <h2 className="text-base font-semibold tracking-tight text-gray-900 dark:text-white">
            Connect your AI assistant
          </h2>
          <p className="mt-1 text-sm text-gray-500 dark:text-gray-400">
            Let your own assistant (Claude Code, Cursor, VS Code, Claude Desktop) read your surveys' forms and answer
            summaries, and write their checks. It works as you, on the surveys you can open; what it reads goes to its
            AI provider. It never receives whole submissions.
          </p>
        </div>
        {!creating && (
          <Button variant="secondary" icon={<PlusIcon />} onClick={() => setCreating(true)}>
            New token
          </Button>
        )}
      </div>

      <p className="mt-2 text-xs text-gray-500 dark:text-gray-400">
        Server URL: <code className="font-mono text-gray-800 dark:text-gray-200">{url}</code>
      </p>

      {error && (
        <Banner tone="error" className="mt-3" onDismiss={() => setError(null)}>
          {error}
        </Banner>
      )}

      {creating && (
        <form
          onSubmit={create}
          className="mt-4 flex flex-wrap items-end gap-3 rounded-md border border-gray-200 bg-gray-50 p-3 dark:border-gray-700 dark:bg-gray-900/40"
        >
          <label className="flex min-w-48 flex-1 flex-col text-sm">
            <span className="mb-1 font-medium text-gray-700 dark:text-gray-300">Name</span>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={255}
              placeholder="e.g. Claude Code on my laptop"
              className="h-9 rounded-md border border-gray-300 bg-white px-3 text-sm text-gray-900 dark:border-gray-700 dark:bg-gray-900 dark:text-white"
            />
          </label>
          <label className="flex flex-col text-sm">
            <span className="mb-1 font-medium text-gray-700 dark:text-gray-300">Works for</span>
            <select
              value={days}
              onChange={(e) => setDays(Number(e.target.value) as TokenLifetime)}
              className="h-9 rounded-md border border-gray-300 bg-white px-2 text-sm text-gray-900 dark:border-gray-700 dark:bg-gray-900 dark:text-white"
            >
              <option value={30}>30 days</option>
              <option value={90}>90 days</option>
              <option value={365}>A year</option>
            </select>
          </label>
          <div className="flex gap-2">
            <Button variant="ghost" type="button" onClick={() => setCreating(false)}>
              Cancel
            </Button>
            <Button variant="primary" type="submit" loading={busy} disabled={!name.trim()}>
              Make token
            </Button>
          </div>
        </form>
      )}

      {fresh && (
        <div className="mt-4 space-y-3 rounded-md border border-emerald-200 bg-emerald-50/60 p-4 dark:border-emerald-900 dark:bg-emerald-950/30">
          <p className="text-sm font-medium text-gray-900 dark:text-white">
            Your token. Copy it now: it won't be shown again.
          </p>
          <CopyBlock text={fresh} label="Copy the token" />
          <div className="flex flex-wrap gap-1" role="group" aria-label="Set up">
            {(Object.keys(CLIENTS) as Client[]).map((option) => (
              <button
                key={option}
                type="button"
                aria-pressed={client === option}
                onClick={() => setClient(option)}
                className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${
                  client === option
                    ? 'bg-gray-900 text-white dark:bg-white dark:text-gray-900'
                    : 'text-gray-600 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-800'
                }`}
              >
                {CLIENTS[option]}
              </button>
            ))}
          </div>
          <p className="text-sm text-gray-600 dark:text-gray-300">{WHERE[client]}</p>
          <CopyBlock text={setup(client, url, fresh)} label={`Copy the ${CLIENTS[client]} setup`} />
          <p className="text-xs text-gray-500 dark:text-gray-400">
            Then ask it, for example: "Suggest consistency checks for my survey, test them on the data, and add the good
            ones." Checks it adds are marked Assistant and run at the next pull.
          </p>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              setFresh(null);
              setFreshTokenId(null);
            }}
          >
            Done
          </Button>
        </div>
      )}

      {isLoading ? (
        <p className="mt-4 text-sm text-gray-500 dark:text-gray-400">Loading…</p>
      ) : tokens.length === 0 ? (
        !creating && !fresh && <p className="mt-4 text-sm text-gray-500 dark:text-gray-400">No assistant connected.</p>
      ) : (
        <ul className="mt-4 divide-y divide-gray-100 border-t border-gray-100 dark:divide-gray-800 dark:border-gray-800">
          {tokens.map((token) => (
            <li key={token.token_id} className="flex flex-wrap items-center justify-between gap-3 py-3">
              <div className="min-w-0">
                <p className="text-sm font-medium text-gray-900 dark:text-white">
                  {token.name}
                  <span className="ml-2 font-mono text-xs font-normal text-gray-500">…{token.hint}</span>
                </p>
                <p className="text-xs text-gray-500 dark:text-gray-400">
                  {token.connected_app ? 'Connected app' : 'Token'} · made {date(token.created_at)} · last used{' '}
                  {token.last_used_at ? date(token.last_used_at) : 'never'}
                  {token.expires_at && ` · works until ${date(token.expires_at)}`}
                </p>
              </div>
              <Button size="sm" variant="ghost" onClick={() => setRevoking(token)}>
                Revoke
              </Button>
            </li>
          ))}
        </ul>
      )}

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
