import { cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as progressApi from '../../services/progressApi';
import McpAccessSection from './McpAccessSection';

vi.mock('../../services/progressApi', () => ({ setSurveyMcpAccess: vi.fn() }));

describe('McpAccessSection', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('lets the survey owner toggle AI assistant access immediately', async () => {
    vi.mocked(progressApi.setSurveyMcpAccess).mockResolvedValue(false);
    const onUpdated = vi.fn();
    const onError = vi.fn();
    const onSuccess = vi.fn();

    const { getByRole } = render(
      <McpAccessSection surveyId="s1" isOwner enabled onUpdated={onUpdated} onError={onError} onSuccess={onSuccess} />
    );

    const checkbox = getByRole('checkbox', { name: /Allow external AI assistants/i }) as HTMLInputElement;
    expect(checkbox.checked).toBe(true);
    expect(checkbox.disabled).toBe(false);

    fireEvent.click(checkbox);

    await waitFor(() => expect(progressApi.setSurveyMcpAccess).toHaveBeenCalledWith('s1', false));
    expect(onError).toHaveBeenCalledWith(null);
    expect(onUpdated).toHaveBeenCalledWith(false);
    expect(onSuccess).toHaveBeenCalledWith('AI assistant access turned off.');
  });

  it('disables toggling when the user is not the survey owner', () => {
    const { getByRole, getByText } = render(
      <McpAccessSection
        surveyId="s1"
        isOwner={false}
        enabled
        onUpdated={vi.fn()}
        onError={vi.fn()}
        onSuccess={vi.fn()}
      />
    );

    const checkbox = getByRole('checkbox', { name: /Allow external AI assistants/i }) as HTMLInputElement;
    expect(checkbox.disabled).toBe(true);
    expect(getByText(/Only the survey owner can turn AI assistant access on or off/i)).toBeTruthy();
  });

  it('reports errors cleanly if saving fails', async () => {
    vi.mocked(progressApi.setSurveyMcpAccess).mockRejectedValue(new Error('Network error'));
    const onUpdated = vi.fn();
    const onError = vi.fn();
    const onSuccess = vi.fn();

    const { getByRole } = render(
      <McpAccessSection
        surveyId="s1"
        isOwner
        enabled={false}
        onUpdated={onUpdated}
        onError={onError}
        onSuccess={onSuccess}
      />
    );

    fireEvent.click(getByRole('checkbox', { name: /Allow external AI assistants/i }));

    await waitFor(() => expect(onError).toHaveBeenCalledWith('Network error'));
    expect(onUpdated).not.toHaveBeenCalled();
    expect(onSuccess).not.toHaveBeenCalled();
  });
});
