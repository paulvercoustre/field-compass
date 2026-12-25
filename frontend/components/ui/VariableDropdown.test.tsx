import { cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import VariableDropdown from './VariableDropdown';

afterEach(cleanup);

const options = (group: Element | null) => Array.from(group?.querySelectorAll('option') ?? []).map((o) => o.value);

describe('VariableDropdown', () => {
  it('lists the suggested names first, and the rest after', () => {
    const { container } = render(
      <VariableDropdown
        value=""
        onChange={vi.fn()}
        label="Consent"
        helpKey="consent"
        availableVariables={['age', 'consent', 'informed_consent']}
        suggested={['consent', 'informed_consent']}
      />
    );
    expect(options(container.querySelector('optgroup[label="Suggested"]'))).toEqual(['consent', 'informed_consent']);
    expect(options(container.querySelector('optgroup[label="All questions"]'))).toEqual(['age']);
  });

  it('only suggests questions it lists', () => {
    const { container } = render(
      <VariableDropdown
        value=""
        onChange={vi.fn()}
        label="Enumerator ID"
        helpKey="enumerator"
        availableVariables={['age']}
        suggested={['enumerator_id']}
      />
    );
    expect(container.querySelector('optgroup')).toBeNull();
    expect(options(container.querySelector('select'))).toEqual(['', 'age']);
  });

  it('ties its label to the list, and to the typed field before a form is read', () => {
    const field = (availableVariables: string[]) => (
      <VariableDropdown value="" onChange={vi.fn()} label="Consent" availableVariables={availableVariables} />
    );
    const view = render(field(['age']));
    expect(view.getByLabelText('Consent').tagName).toBe('SELECT');
    view.rerender(field([]));
    expect(view.getByLabelText('Consent').tagName).toBe('INPUT');
  });
});
