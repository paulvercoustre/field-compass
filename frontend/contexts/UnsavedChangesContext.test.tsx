import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Survey } from '../services/progressApi';
import { NavigationProvider, useNavigation } from './NavigationContext';
import { SurveyProvider, useSurvey } from './SurveyContext';
import { EditScope, UnsavedChangesProvider, useUnsavedChanges } from './UnsavedChangesContext';

vi.mock('../services/progressApi', () => ({
  getSurveys: vi.fn(async () => [
    { survey_id: 's1', survey_name: 's1' } as Survey,
    { survey_id: 's2', survey_name: 's2' } as Survey,
  ]),
}));

let navigation: ReturnType<typeof useNavigation>;
let selected: string | undefined;

const Settings = ({ scope }: { scope: EditScope }) => {
  useUnsavedChanges(true, scope);
  return null;
};
const Pages = ({ scope }: { scope: EditScope }) => {
  navigation = useNavigation();
  const { selectedSurvey, surveys } = useSurvey();
  selected = selectedSurvey?.survey_id;
  return (
    <>
      <span>{surveys.length} surveys</span>
      {navigation.view === 'settings' && <Settings scope={scope} />}
    </>
  );
};

const open = async (scope: EditScope = 'page') => {
  render(
    <SurveyProvider>
      <UnsavedChangesProvider>
        <NavigationProvider>
          <Pages scope={scope} />
        </NavigationProvider>
      </UnsavedChangesProvider>
    </SurveyProvider>
  );
  await screen.findByText('2 surveys');
  act(() => navigation.navigate({ view: 'qualityOverview', survey_id: 's1' }));
  act(() => navigation.navigate({ view: 'settings' }));
};
const asked = () => screen.queryByText('Leave without saving?');

describe('unsaved changes', () => {
  beforeEach(() => window.history.replaceState(null, '', '/'));
  afterEach(cleanup);

  it('asks before another page, and stays or leaves as told', async () => {
    await open();
    act(() => navigation.navigate({ view: 'dashboard' }));
    expect(navigation.view).toBe('settings');
    fireEvent.click(screen.getByRole('button', { name: 'Keep editing' }));
    expect(asked()).toBeNull();
    expect(navigation.view).toBe('settings');

    act(() => navigation.navigate({ view: 'dashboard', survey_id: 's2' }));
    fireEvent.click(screen.getByRole('button', { name: 'Leave without saving' }));
    expect(navigation.view).toBe('dashboard');
    expect(selected).toBe('s2');
    // Nothing left to lose.
    act(() => navigation.navigate({ view: 'form' }));
    expect(navigation.view).toBe('form');
  });

  it('asks on Back too, with the address of the page still open', async () => {
    await open();
    const settings = window.location.pathname;
    act(() => window.history.back());
    await waitFor(() => expect(asked()).toBeTruthy());
    expect(navigation.view).toBe('settings');
    expect(window.location.pathname).toBe(settings);
    fireEvent.click(screen.getByRole('button', { name: 'Leave without saving' }));
    await waitFor(() => expect(navigation.view).toBe('qualityOverview'));
    expect(window.location.pathname).not.toBe(settings);
  });

  it('asks about another section only for edits that do not outlive theirs', async () => {
    await open();
    act(() => navigation.navigate({ view: 'settings', tab: 'quality' }));
    expect(asked()).toBeNull();
    cleanup();
    await open('section');
    act(() => navigation.navigate({ view: 'settings', tab: 'access' }));
    expect(asked()).toBeTruthy();
  });

  it('has the browser ask before the tab closes', async () => {
    await open();
    const closing = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(closing);
    expect(closing.defaultPrevented).toBe(true);
  });
});
