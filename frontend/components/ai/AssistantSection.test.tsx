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

describe('AssistantSection', () => {
  beforeEach(() => {
    api.listAssistantTokens.mockResolvedValue([]);
  });
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('shows a new token once, with the setup for each assistant', async () => {
    api.createAssistantToken.mockResolvedValue({ ...listed, token: 'fc_pat_secretAb12' });
    render(<AssistantSection />);
    expect(await screen.findByText('No assistant connected.')).toBeTruthy();
    expect(screen.getByText('https://app.example.org/api/mcp')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /new token/i }));
    fireEvent.change(screen.getByPlaceholderText(/claude code on my laptop/i), { target: { value: 'Laptop' } });
    api.listAssistantTokens.mockResolvedValue([listed]);
    fireEvent.click(screen.getByRole('button', { name: /make token/i }));

    expect(await screen.findByText(/won't be shown again/)).toBeTruthy();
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
    expect(screen.getByText('https://app.example.org/api/mcp')).toBeTruthy();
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
    expect(await screen.findByText(/won't be shown again/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Revoke' }));
    api.listAssistantTokens.mockResolvedValue([]);
    const dialogButtons = screen.getAllByRole('button', { name: 'Revoke' });
    fireEvent.click(dialogButtons[dialogButtons.length - 1]);
    await waitFor(() => expect(api.revokeAssistantToken).toHaveBeenCalledWith('t1'));
    expect(screen.queryByText(/fc_pat_secretAb12/)).toBeNull();
    expect(await screen.findByText('No assistant connected.')).toBeTruthy();
  });
});
