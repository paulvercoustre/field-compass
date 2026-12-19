import { renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { findIdentifierSuggestions } from '../services/lintApi';
import { useIdentifierSuggestions } from './identifierSuggestions';

vi.mock('../services/lintApi', () => ({ findIdentifierSuggestions: vi.fn() }));
const find = vi.mocked(findIdentifierSuggestions);

const FORM = [{ type: 'select_one enums', name: 'enumerator_id' }];

describe('useIdentifierSuggestions', () => {
  // A block, not `() => find.mockReset()`: a function beforeEach returns is run as cleanup.
  beforeEach(() => {
    find.mockReset();
  });

  it("asks the server about the form's questions", async () => {
    const found = { enumerator: { suggested: ['enumerator_id'], filled: 'enumerator_id' } };
    find.mockResolvedValue(found);
    const { result } = renderHook(() => useIdentifierSuggestions(FORM));
    expect(result.current).toBeNull();
    await waitFor(() => expect(result.current).toEqual(found));
    expect(find).toHaveBeenCalledWith(FORM);
  });

  it('suggests nothing when the server cannot be asked', async () => {
    find.mockImplementation(() => Promise.reject(new Error('offline')));
    const { result } = renderHook(() => useIdentifierSuggestions(FORM));
    await waitFor(() => expect(result.current).toEqual({}));
  });

  it('does not ask before a form is read', () => {
    const { result } = renderHook(() => useIdentifierSuggestions([]));
    expect(result.current).toEqual({});
    expect(find).not.toHaveBeenCalled();
  });
});
