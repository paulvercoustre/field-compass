import React, { useEffect, useState } from 'react';
import { useNavigation } from '../../contexts/NavigationContext';
import { useSurvey } from '../../contexts/SurveyContext';
import { AssistantToken, listAssistantTokens } from '../../services/assistantTokensApi';
import { SurveyConfig } from '../../services/progressApi';
import { addToClaudeUrl, claudePrompt, ClaudeTopic, openInClaude, openTab } from '../../utils/assistantPrompts';
import { Period } from '../../utils/period';
import { AssistantLogo } from '../ui/AssistantLogo';
import Button from '../ui/Button';
import Dialog from '../ui/Dialog';

/** Claude itself, not Claude Code, whose connection the chat can't use. */
const isClaude = (token: AssistantToken) =>
  token.connected_app && /claude/i.test(token.name) && !/code/i.test(token.name);

interface AskClaudeProps {
  topic: ClaudeTopic;
  /** The survey's settings, once loaded. */
  config: SurveyConfig | null;
  period?: Period;
}

/**
 * Opens Claude in a new tab with a question about this page already written.
 * The user reads it and sends it; Claude then reads the survey through the
 * Field Compass connector, so whoever hasn't connected it is shown how first.
 */
const AskClaude: React.FC<AskClaudeProps> = ({ topic, config, period }) => {
  const { selectedSurvey } = useSurvey();
  const { navigate } = useNavigation();
  const [connected, setConnected] = useState(false);
  const [asking, setAsking] = useState(false);

  useEffect(() => {
    // Not known is treated as not connected: the dialog still leads to Claude.
    const check = () => {
      listAssistantTokens()
        .then((tokens) => setConnected(tokens.some(isClaude)))
        .catch(() => {});
    };
    check();
    // Connecting happens in another tab: coming back shows it.
    window.addEventListener('focus', check);
    return () => window.removeEventListener('focus', check);
  }, []);

  // Not until this survey's settings are in: the owner may have turned assistants off.
  if (!selectedSurvey || config?.survey_id !== selectedSurvey.survey_id) return null;
  if (config.config_data?.mcp_access_enabled === false) return null;

  const openClaude = () => {
    setAsking(false);
    openInClaude(claudePrompt(topic, selectedSurvey, period));
  };

  return (
    <>
      <Button
        size="sm"
        icon={<AssistantLogo assistant="claude" className="h-3.5 w-3.5" />}
        title="Opens Claude in a new tab, with a question ready to send"
        aria-label="Ask Claude"
        className="max-md:h-9 max-md:w-9 max-md:px-0"
        onClick={() => (connected ? openClaude() : setAsking(true))}
      >
        {/* The logo alone on a phone, where the title and the filters need the room. */}
        <span className="max-md:hidden">Ask Claude</span>
      </Button>
      <Dialog
        open={asking}
        title={connected ? 'Claude is connected' : 'Connect Claude first'}
        onClose={() => setAsking(false)}
        actions={
          connected ? (
            <Button variant="primary" onClick={openClaude}>
              Open Claude
            </Button>
          ) : (
            <>
              <Button onClick={openClaude}>Already connected</Button>
              <Button variant="primary" onClick={() => openTab(addToClaudeUrl())}>
                Add to Claude
              </Button>
            </>
          )
        }
      >
        {connected ? (
          <p>Claude opens with a question about this page. Read the question, then send it.</p>
        ) : (
          <>
            <p>
              Add Field Compass to Claude, once, then come back here. Works on every Claude plan, including the free
              one.
            </p>
            <p>
              Claude, made by Anthropic, will see the form, summaries of the answers, what the checks found and each
              enumerator’s results, never whole submissions.
            </p>
            <p>
              <button
                type="button"
                onClick={() => navigate({ view: 'userSettings', tab: 'ai' })}
                className="font-medium text-indigo-600 hover:underline dark:text-indigo-400"
              >
                Step-by-step instructions
              </button>
            </p>
          </>
        )}
      </Dialog>
    </>
  );
};

export default AskClaude;
