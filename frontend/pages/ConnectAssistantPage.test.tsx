import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { safeNext } from '../services/signInApi';
import ConnectAssistantPage, { connectRequestFrom } from './ConnectAssistantPage';

const auth = vi.hoisted(() => ({ user: { email: 'me@example.org' } as { email: string } | null }));
const api = vi.hoisted(() => ({ describeConnection: vi.fn(), answerConnection: vi.fn() }));

vi.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ user: auth.user }) }));
vi.mock('../services/assistantTokensApi', () => api);
vi.mock('./LoginPage', () => ({ default: ({ next }: { next?: string }) => <p>Sign in, then {next}</p> }));

describe('connectRequestFrom', () => {
  it('reads the request on its page only', () => {
    expect(connectRequestFrom({ pathname: '/connect-assistant', search: '?request=abc' })).toBe('abc');
    expect(connectRequestFrom({ pathname: '/connect-assistant/', search: '' })).toBe('');
    expect(connectRequestFrom({ pathname: '/settings', search: '?request=abc' })).toBeNull();
  });

  it('rejects control characters and unsafe paths in safeNext', () => {
    expect(safeNext('/connect-assistant?request=abc')).toBe('/connect-assistant?request=abc');
    expect(safeNext('/\t//evil.com')).toBe('/');
    expect(safeNext('/\\evil.com')).toBe('/');
    expect(safeNext('//evil.com')).toBe('/');
  });
});

describe('ConnectAssistantPage', () => {
  const assign = vi.fn();
  beforeEach(() => {
    auth.user = { email: 'me@example.org' };
    api.describeConnection.mockResolvedValue({ client_name: 'Claude', redirect_host: 'claude.ai', scopes: ['checks'] });
    vi.stubGlobal('location', { ...window.location, assign });
  });
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    vi.unstubAllGlobals();
  });

  it('asks to sign in first, and comes back here', () => {
    auth.user = null;
    render(<ConnectAssistantPage request="sealed" />);
    expect(screen.getByText('Sign in, then /connect-assistant?request=sealed')).toBeTruthy();
  });

  it('names the app and where it sends you, and allows', async () => {
    api.answerConnection.mockResolvedValue({ redirect: 'https://claude.ai/cb?code=x&state=s' });
    render(<ConnectAssistantPage request="sealed" />);
    expect(await screen.findByText('Connect Claude?')).toBeTruthy();
    expect(screen.getByText('claude.ai')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Allow' }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith('https://claude.ai/cb?code=x&state=s'));
    expect(api.answerConnection).toHaveBeenCalledWith('sealed', true);
  });

  it('refuses', async () => {
    api.answerConnection.mockResolvedValue({ redirect: 'https://claude.ai/cb?error=access_denied' });
    render(<ConnectAssistantPage request="sealed" />);
    fireEvent.click(await screen.findByRole('button', { name: "Don't allow" }));
    await waitFor(() => expect(api.answerConnection).toHaveBeenCalledWith('sealed', false));
  });

  it('says when the request has expired', async () => {
    api.describeConnection.mockRejectedValue(new Error('This request has expired or isn’t valid.'));
    render(<ConnectAssistantPage request="old" />);
    expect(await screen.findByText(/has expired/)).toBeTruthy();
  });
});
