import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import AssistantSection from './AssistantSection';

const api = vi.hoisted(() => ({
  listAssistantTokens: vi.fn(),
  createAssistantToken: vi.fn(),
  revokeAssistantToken: vi.fn(),
}));

vi.mock('../../services/assistantTokensApi', () => ({
  ...api,
  mcpServerUrl: () => 'https://app.example.org/api/mcp',
}));

const listed = {
  token_id: 't1',
  name: 'Claude Code on my laptop',
  kind: 'pat',
  hint: 'Ab12',
  connected_app: false,
  created_at: '2026-12-01T10:00:00Z',
  last_used_at: null,
  expires_at: '2027-03-01T10:00:00Z',
};

const connected = {
  ...listed,
  token_id: 'c1',
  name: 'Claude',
  kind: 'oauth_refresh',
  hint: 'Zz99',
  connected_app: true,
};

const otherApps = () => screen.getByText(/^Other apps/).closest('details')!;

describe('AssistantSection', () => {
  beforeEach(() => {
    api.listAssistantTokens.mockResolvedValue([]);
  });
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('leads with Claude, ChatGPT and Gemini, in plain words', async () => {
    const { container } = render(<AssistantSection />);
    expect(screen.getByRole('heading', { name: 'Connect Claude, ChatGPT or Gemini' })).toBeTruthy();
    expect(screen.getByRole('link', { name: /Connectors in Claude/ }).getAttribute('href')).toBe(
      'https://claude.ai/customize/connectors'
    );
    expect(screen.getByText('Add custom connector')).toBeTruthy();
    expect(screen.getByText(/Works on every Claude plan/)).toBeTruthy();

    // The developer setup is there, closed, and its words stay inside it.
    expect(otherApps().open).toBe(false);
    const mainPath = container.textContent!.replace(otherApps().textContent!, '');
    expect(mainPath).not.toMatch(/\bMCP\b|token|server url/i);

    fireEvent.click(screen.getByRole('button', { name: 'ChatGPT' }));
    expect(screen.getByRole('link', { name: /Plugins in ChatGPT/ }).getAttribute('href')).toBe(
      'https://chatgpt.com/plugins'
    );
    expect(screen.getByText(/Needs ChatGPT Business, Enterprise or Edu/)).toBeTruthy();
    expect(screen.queryByText('Add custom connector')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Gemini' }));
    expect(screen.getByRole('link', { name: /Connected Apps in Gemini/ }).getAttribute('href')).toBe(
      'https://gemini.google.com/apps'
    );
    expect(screen.getByText('Add a custom app')).toBeTruthy();
    expect(screen.getByText(/Needs a personal Google account/)).toBeTruthy();
    await waitFor(() => expect(api.listAssistantTokens).toHaveBeenCalled());
  });

  it('copies the address and the questions', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    render(<AssistantSection />);

    fireEvent.click(screen.getByRole('button', { name: 'Copy the address' }));
    expect(writeText).toHaveBeenLastCalledWith('https://app.example.org/api/mcp');
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Copy the question about new checks' }));
    expect(writeText).toHaveBeenLastCalledWith(expect.stringMatching(/suggest consistency checks/));
  });

  it('shows an app once it has connected in another tab, apart from tokens', async () => {
    render(<AssistantSection />);
    await waitFor(() => expect(api.listAssistantTokens).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole('button', { name: 'Revoke' })).toBeNull();

    api.listAssistantTokens.mockResolvedValue([connected, listed]);
    fireEvent.focus(window);
    expect(await screen.findByText('Other apps (1)')).toBeTruthy();
    expect(otherApps().contains(screen.getByText('Claude Code on my laptop'))).toBe(true);
    const row = screen.getByText(/^Connected /).closest('li')!;
    expect(row.textContent).toContain('Claude');
    expect(row.textContent).not.toContain('Zz99');
    expect(otherApps().contains(row)).toBe(false);
  });

  it('says so beside the form when a token can’t be made', async () => {
    api.createAssistantToken.mockRejectedValue(new Error('Too many tokens'));
    render(<AssistantSection />);
    fireEvent.click(screen.getByRole('button', { name: /new token/i }));
    fireEvent.change(screen.getByPlaceholderText(/claude code on my laptop/i), { target: { value: 'Laptop' } });
    fireEvent.click(screen.getByRole('button', { name: /make token/i }));
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('Too many tokens');
    expect(otherApps().contains(alert)).toBe(true);
  });

  it('shows a new token once, with the setup for each assistant', async () => {
    api.createAssistantToken.mockResolvedValue({ ...listed, token: 'fc_pat_secretAb12' });
    render(<AssistantSection />);
    await waitFor(() => expect(api.listAssistantTokens).toHaveBeenCalled());

    fireEvent.click(screen.getByRole('button', { name: /new token/i }));
    fireEvent.change(screen.getByPlaceholderText(/claude code on my laptop/i), { target: { value: 'Laptop' } });
    api.listAssistantTokens.mockResolvedValue([listed]);
    fireEvent.click(screen.getByRole('button', { name: /make token/i }));

    expect(await screen.findByText(/a token is shown only once/)).toBeTruthy();
    expect(api.createAssistantToken).toHaveBeenCalledWith('Laptop', 90);
    expect(
      screen.getByText(
        'claude mcp add --transport http field-compass "https://app.example.org/api/mcp" --header "Authorization: Bearer fc_pat_secretAb12"'
      )
    ).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Cursor' }));
    expect(screen.getByText(/"mcpServers":/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'VS Code' }));
    expect(screen.getByText(/"type": "http"/)).toBeTruthy();
    expect(screen.getByText(/"Authorization": "Bearer fc_pat_secretAb12"/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Done' }));
    expect(screen.queryByText(/fc_pat_secretAb12/)).toBeNull();
    expect(screen.getByText('…Ab12')).toBeTruthy();
  });

  it('revokes after confirming and hides fresh token if revoked', async () => {
    api.createAssistantToken.mockResolvedValue({ ...listed, token: 'fc_pat_secretAb12' });
    api.revokeAssistantToken.mockResolvedValue({ message: 'Revoked' });
    render(<AssistantSection />);
    fireEvent.click(await screen.findByRole('button', { name: /new token/i }));
    fireEvent.change(screen.getByPlaceholderText(/claude code on my laptop/i), { target: { value: 'Laptop' } });
    api.listAssistantTokens.mockResolvedValue([listed]);
    fireEvent.click(screen.getByRole('button', { name: /make token/i }));
    expect(await screen.findByText(/a token is shown only once/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Revoke' }));
    api.listAssistantTokens.mockResolvedValue([]);
    const dialogButtons = screen.getAllByRole('button', { name: 'Revoke' });
    fireEvent.click(dialogButtons[dialogButtons.length - 1]);
    await waitFor(() => expect(api.revokeAssistantToken).toHaveBeenCalledWith('t1'));
    expect(screen.queryByText(/fc_pat_secretAb12/)).toBeNull();
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Revoke' })).toBeNull());
  });
});
