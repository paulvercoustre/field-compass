import React, { useState } from 'react';
import { TokenLifetime, createAssistantToken, mcpServerUrl } from '../../services/assistantTokensApi';
import Banner from '../ui/Banner';
import Button from '../ui/Button';
import CopyBlock from '../ui/CopyBlock';
import { PlusIcon } from '../ui/icons';

type Client = 'claude-code' | 'gemini-cli' | 'cursor' | 'vscode' | 'claude-desktop';

const CLIENTS: Record<Client, string> = {
  'claude-code': 'Claude Code',
  'gemini-cli': 'Gemini CLI',
  cursor: 'Cursor',
  vscode: 'VS Code',
  'claude-desktop': 'Claude Desktop',
};

const setup = (client: Client, url: string, token: string): string => {
  if (client === 'claude-code') {
    return `claude mcp add --transport http field-compass "${url}" --header "Authorization: Bearer ${token}"`;
  }
  if (client === 'gemini-cli') {
    return `gemini mcp add --scope user --transport http field-compass "${url}" --header "Authorization: Bearer ${token}"`;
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
  'gemini-cli': 'Run this in a terminal:',
  cursor: 'Add this to .cursor/mcp.json (Cursor):',
  vscode: 'Add this to .vscode/mcp.json or your VS Code MCP settings:',
  'claude-desktop': 'Add this to claude_desktop_config.json (Settings › Developer › Edit config), then restart:',
};

export interface FreshToken {
  id: string;
  /** Its text, which the server gives only once. */
  text: string;
}

interface AssistantTokensProps {
  /** A token just made, shown until the user is done with it. */
  fresh: FreshToken | null;
  onFresh: (token: FreshToken | null) => void;
  /** A token was made: the list has changed. */
  onMade: () => Promise<void>;
  /** The tokens made so far. */
  children: React.ReactNode;
}

/**
 * Tokens for developer tools: Claude Code, Cursor, VS Code and Claude
 * Desktop's configuration file. A token's text is shown once.
 */
const AssistantTokens: React.FC<AssistantTokensProps> = ({ fresh, onFresh, onMade, children }) => {
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState('');
  const [days, setDays] = useState<TokenLifetime>(90);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [client, setClient] = useState<Client>('claude-code');
  const url = mcpServerUrl();

  const create = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const made = await createAssistantToken(name.trim(), days);
      onFresh({ id: made.token_id, text: made.token });
      setCreating(false);
      setName('');
      await onMade();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not make the token.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <div className="flex items-start justify-between gap-4">
        <p className="text-sm text-gray-500 dark:text-gray-400">
          Tools like Claude Code, Gemini CLI, Cursor and VS Code connect with a token.
        </p>
        {!creating && (
          <Button variant="secondary" size="sm" icon={<PlusIcon />} onClick={() => setCreating(true)}>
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
          <CopyBlock mono text={fresh.text} label="Copy the token" />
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
          <CopyBlock mono text={setup(client, url, fresh.text)} label={`Copy the ${CLIENTS[client]} setup`} />
          <p className="text-xs text-gray-500 dark:text-gray-400">
            Then ask it, for example: "Suggest consistency checks for my survey, test them on the data, and add the good
            ones." Checks it adds are marked Assistant and run on your submissions seconds later.
          </p>
          <Button size="sm" variant="ghost" onClick={() => onFresh(null)}>
            Done
          </Button>
        </div>
      )}

      {children}
    </>
  );
};

export default AssistantTokens;
