/**
 * Tokens an AI assistant connects to Field Compass with, over MCP
 * (backend/routers/api_tokens.py). A token's text comes back once, when made.
 */

import { API_BASE_URL, request } from './apiBase';

export interface AssistantToken {
  token_id: string;
  name: string;
  kind: 'pat' | 'oauth_refresh' | 'oauth_access';
  hint: string;
  /** An app connected through OAuth (Claude.ai, ChatGPT) rather than a token pasted in. */
  connected_app: boolean;
  created_at: string;
  last_used_at: string | null;
  expires_at: string | null;
}

export type TokenLifetime = 30 | 90 | 365;

export const listAssistantTokens = () => request<AssistantToken[]>('/api/users/me/assistant-tokens');

export const createAssistantToken = (name: string, days: TokenLifetime) =>
  request<AssistantToken & { token: string }>('/api/users/me/assistant-tokens', {
    method: 'POST',
    body: JSON.stringify({ name, days }),
  });

export const revokeAssistantToken = (tokenId: string) =>
  request<{ message: string }>(`/api/users/me/assistant-tokens/${tokenId}`, { method: 'DELETE' });

export interface ConnectionRequest {
  client_name: string;
  redirect_host: string;
  scopes: string[];
}

/** Which app asks to connect (the sealed request OAuth sent to /connect-assistant). */
export const describeConnection = (sealed: string) =>
  request<ConnectionRequest>('/api/oauth/assistant/describe', {
    method: 'POST',
    body: JSON.stringify({ request: sealed }),
  });

/** Allow or refuse it: where to send the browser next, back to the app. */
export const answerConnection = (sealed: string, allow: boolean) =>
  request<{ redirect: string }>(`/api/oauth/assistant/${allow ? 'approve' : 'deny'}`, {
    method: 'POST',
    body: JSON.stringify({ request: sealed }),
  });

/** The address assistants connect to: the API's, which is this page's own in production. */
export const mcpServerUrl = (): string => `${API_BASE_URL || window.location.origin}/api/mcp`;
