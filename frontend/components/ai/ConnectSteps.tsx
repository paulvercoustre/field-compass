import React, { useState } from 'react';
import { mcpServerUrl } from '../../services/assistantTokensApi';
import { IMPROVE_CHECKS_PROMPT, suggestChecksPrompt } from '../../utils/assistantPrompts';
import CopyBlock from '../ui/CopyBlock';
import { ExternalLinkIcon } from '../ui/icons';
import { SubTabButton } from '../ui/SubTabButton';
import { AssistantName } from '../ui/AssistantLogo';

type App = 'claude' | 'chatgpt' | 'gemini';

/** A word as it is written in the other app. */
const Label: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <strong className="font-semibold text-gray-900 dark:text-white">{children}</strong>
);

const OutLink: React.FC<{ href: string; children: React.ReactNode }> = ({ href, children }) => (
  <a
    href={href}
    target="_blank"
    rel="noopener noreferrer"
    className="inline-flex items-center gap-1 whitespace-nowrap font-medium text-indigo-600 hover:text-indigo-500 hover:underline dark:text-indigo-400"
  >
    {children}
    <ExternalLinkIcon className="h-3.5 w-3.5" />
  </a>
);

const Steps: React.FC<{ children: React.ReactNode[] }> = ({ children }) => (
  <ol className="mt-4 space-y-3 text-sm text-gray-700 dark:text-gray-300">
    {children.map((step, index) => (
      <li key={index} className="flex gap-3">
        <span className="w-4 flex-shrink-0 font-semibold tabular-nums text-gray-900 dark:text-white">{index + 1}.</span>
        <div className="min-w-0 flex-1 space-y-2">{step}</div>
      </li>
    ))}
  </ol>
);

const note = 'mt-3 text-xs text-gray-500 dark:text-gray-400';

/**
 * How to connect Claude, ChatGPT or Gemini, for someone who has never done it.
 * The words in bold are the ones on the other app's screen, as its help pages
 * had them in December 2026:
 * https://support.claude.com/en/articles/11175166
 * https://help.openai.com/en/articles/12584461
 * https://support.google.com/gemini/answer/17209137
 */
const ConnectSteps: React.FC = () => {
  const [app, setApp] = useState<App>('claude');

  const address = (
    <>
      <p>Copy this address:</p>
      <CopyBlock mono text={mcpServerUrl()} label="Copy the address" />
    </>
  );

  return (
    <div>
      <div
        role="group"
        aria-label="Which app"
        className="inline-flex gap-0.5 rounded-lg bg-gray-100 p-0.5 dark:bg-gray-950"
      >
        <SubTabButton<App> tabId="claude" activeTab={app} onClick={setApp}>
          <AssistantName assistant="claude" />
        </SubTabButton>
        <SubTabButton<App> tabId="chatgpt" activeTab={app} onClick={setApp}>
          <AssistantName assistant="chatgpt" />
        </SubTabButton>
        <SubTabButton<App> tabId="gemini" activeTab={app} onClick={setApp}>
          <AssistantName assistant="gemini" />
        </SubTabButton>
      </div>

      {app === 'claude' ? (
        <>
          <p className="mt-3 text-sm text-gray-700 dark:text-gray-300">
            Works on every Claude plan, including the free one.
          </p>
          <Steps>
            {address}
            <p>
              Open <OutLink href="https://claude.ai/customize/connectors">Connectors in Claude</OutLink> and choose{' '}
              <Label>Add</Label>, then <Label>Add custom connector</Label>.
            </p>
            <p>
              Paste the address, choose <Label>Continue</Label>, then <Label>Add</Label>. Leave the rest unchanged.
            </p>
            <p>
              Choose <Label>Connect</Label>, sign in to Field Compass if asked, and choose <Label>Allow</Label>.
            </p>
          </Steps>
          <p className={note}>
            On Claude Team or Enterprise, an owner of your organisation adds Field Compass first, under Organization
            settings › Connectors. You then open Connectors in Claude and do step 4.
          </p>
        </>
      ) : app === 'chatgpt' ? (
        <>
          <p className="mt-3 text-sm text-gray-700 dark:text-gray-300">
            Needs ChatGPT Business, Enterprise or Edu, in a web browser. On another ChatGPT plan, use Claude instead:
            the free plan is enough.
          </p>
          <Steps>
            {address}
            <p>
              Open <OutLink href="https://chatgpt.com/plugins">Plugins in ChatGPT</OutLink> and choose <Label>+</Label>,
              then <Label>Add custom MCP server</Label>.
            </p>
            <p>
              Name it Field Compass and paste the address. If asked how to sign in, choose <Label>OAuth</Label>.
            </p>
            <p>
              Tick <Label>I understand and want to continue</Label>, choose <Label>Create as a plugin</Label> and
              install it. Sign in to Field Compass if asked, and choose <Label>Allow</Label>.
            </p>
          </Steps>
          <p className={note}>If you can't see these choices, ask the person who manages your ChatGPT workspace.</p>
        </>
      ) : (
        <>
          <p className="mt-3 text-sm text-gray-700 dark:text-gray-300">
            Needs a personal Google account in the US, in English, with Gemini History on, in a web browser. On a work
            account or outside the US, use Claude instead (the free plan is enough), or Gemini CLI under Other apps
            below.
          </p>
          <Steps>
            {address}
            <p>
              Open <OutLink href="https://gemini.google.com/apps">Connected Apps in Gemini</OutLink> (or choose{' '}
              <Label>Settings</Label>, then <Label>Connected Apps</Label>).
            </p>
            <p>
              Under <Label>Custom apps</Label>, choose <Label>Add a custom app</Label>, paste the address, and choose{' '}
              <Label>Next</Label>. Leave Advanced features as they are.
            </p>
            <p>
              Sign in to Field Compass if asked, and choose <Label>Allow</Label>.
            </p>
          </Steps>
          <p className={note}>
            Once connected on the web, Field Compass works in the Gemini mobile app too. On Gemini Enterprise, an
            administrator adds Field Compass under Library › Connectors.
          </p>
        </>
      )}

      <h3 className="mt-6 text-sm font-semibold text-gray-900 dark:text-white">Then ask</h3>
      <p className="mt-1 text-sm text-gray-700 dark:text-gray-300">
        {app === 'claude' ? (
          <>
            Start a new chat and paste one of these. If Claude can’t find your surveys, choose <Label>+</Label>, then{' '}
            <Label>Connectors</Label>, and switch Field Compass on.
          </>
        ) : (
          <>
            Start a new chat, type <Label>@</Label> and choose Field Compass, then paste one of these.
          </>
        )}
      </p>
      <div className="mt-3 space-y-2">
        <CopyBlock text={suggestChecksPrompt()} label="Copy the question about new checks" />
        <CopyBlock text={IMPROVE_CHECKS_PROMPT} label="Copy the question about existing checks" />
      </div>
      <p className={note}>
        New checks appear in the survey’s custom checks, marked Assistant, and run on your submissions within seconds.
      </p>
    </div>
  );
};

export default ConnectSteps;
