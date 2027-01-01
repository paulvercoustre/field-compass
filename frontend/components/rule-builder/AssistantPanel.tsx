import React from 'react';
import { useNavigation } from '../../contexts/NavigationContext';
import { claudePrompt, openInClaude, suggestChecksPrompt } from '../../utils/assistantPrompts';
import Button from '../ui/Button';
import CopyBlock from '../ui/CopyBlock';
import { AssistantLogo, AssistantLogos } from '../ui/AssistantLogo';

interface AssistantPanelProps {
  surveyId: string;
  surveyName: string;
  onClose: () => void;
}

/** How to have your own Claude or ChatGPT write this survey's checks. */
const AssistantPanel: React.FC<AssistantPanelProps> = ({ surveyId, surveyName, onClose }) => {
  const { navigate } = useNavigation();
  return (
    <>
      <p className="flex items-center gap-2 text-sm font-medium text-gray-900 dark:text-white">
        <AssistantLogos />
        Use your own Claude, ChatGPT or Gemini
      </p>
      <p className="mt-0.5 text-sm text-gray-500 dark:text-gray-400">
        The assistant sees the form, summaries of the answers and the answers a check reads during a test, never whole
        submissions.
      </p>
      <ol className="mt-4 space-y-4 text-sm text-gray-700 dark:text-gray-300">
        <li className="flex items-baseline gap-3">
          <span className="w-4 flex-shrink-0 font-semibold tabular-nums text-gray-900 dark:text-white">1.</span>
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-2">
            <span>Connect the assistant to Field Compass, once.</span>
            <Button size="sm" onClick={() => navigate({ view: 'userSettings', tab: 'ai' })}>
              Show me how
            </Button>
          </div>
        </li>
        <li className="flex items-baseline gap-3">
          <span className="w-4 flex-shrink-0 font-semibold tabular-nums text-gray-900 dark:text-white">2.</span>
          <div className="min-w-0 flex-1 space-y-2">
            <p>Ask, for example:</p>
            <CopyBlock text={suggestChecksPrompt(surveyName)} label="Copy the question" />
            <Button
              size="sm"
              icon={<AssistantLogo assistant="claude" className="h-3.5 w-3.5" />}
              onClick={() => openInClaude(claudePrompt('checks', { survey_id: surveyId, survey_name: surveyName }))}
            >
              Open in Claude
            </Button>
            <p className="text-xs text-gray-500 dark:text-gray-400">New checks appear below, marked Assistant.</p>
          </div>
        </li>
      </ol>
      <div className="mt-4 flex justify-end">
        <Button variant="ghost" onClick={onClose}>
          Close
        </Button>
      </div>
    </>
  );
};

export default AssistantPanel;
