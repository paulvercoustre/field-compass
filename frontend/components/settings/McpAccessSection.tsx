import React, { useState } from 'react';
import { setSurveyMcpAccess } from '../../services/progressApi';

interface McpAccessSectionProps {
  surveyId: string;
  isOwner: boolean;
  enabled: boolean;
  disabled?: boolean;
  onUpdated: (enabled: boolean) => void;
  onError: (message: string | null) => void;
  onSuccess: (message: string) => void;
}

/** Owner control for letting team members connect external AI assistants (MCP) to this survey. */
const McpAccessSection: React.FC<McpAccessSectionProps> = ({
  surveyId,
  isOwner,
  enabled,
  disabled = false,
  onUpdated,
  onError,
  onSuccess,
}) => {
  const [saving, setSaving] = useState(false);

  const toggle = async (next: boolean) => {
    setSaving(true);
    onError(null);
    try {
      const saved = await setSurveyMcpAccess(surveyId, next);
      onUpdated(saved);
      onSuccess(saved ? 'AI assistant access turned on.' : 'AI assistant access turned off.');
    } catch (err) {
      onError(err instanceof Error ? err.message : 'Could not update AI assistant access');
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="bg-white dark:bg-gray-900 p-5 rounded-xl border border-gray-200 dark:border-gray-800 shadow-card">
      <div className="mb-3">
        <h2 className="text-base font-semibold tracking-tight text-gray-900 dark:text-white">AI assistant access</h2>
      </div>
      <div className="flex items-start">
        <div className="flex h-5 items-center">
          <input
            id="mcp-access-enabled"
            type="checkbox"
            disabled={disabled || !isOwner || saving}
            checked={enabled}
            onChange={(e) => toggle(e.target.checked)}
            className="h-4 w-4 rounded border-gray-300 text-indigo-600 focus:ring-indigo-600 dark:border-gray-600 dark:bg-gray-700"
          />
        </div>
        <div className="ml-3">
          <label htmlFor="mcp-access-enabled" className="text-sm font-medium text-gray-900 dark:text-white">
            Allow external AI assistants to read this survey
          </label>
          <p className="text-xs text-gray-500 dark:text-gray-400">
            Team members with access to this survey can connect their own AI assistant (like Claude, ChatGPT or Gemini)
            to read the form, answer summaries, progress, flagged submissions&apos; findings and enumerators&apos;
            results, never whole submissions. Editors can also test or add checks, approve or flag submissions, and make
            test copies.
          </p>
          {!isOwner && (
            <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
              Only the survey owner can turn AI assistant access on or off.
            </p>
          )}
        </div>
      </div>
    </section>
  );
};

export default McpAccessSection;
