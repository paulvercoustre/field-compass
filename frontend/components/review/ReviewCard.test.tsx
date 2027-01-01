import { cloneElement } from 'react';
import { cleanup, fireEvent, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import ReviewCard from './ReviewCard';
import { Finding } from '../../utils/findings';

const finding: Finding = { key: 'k', check: 'duration_too_short', title: 'Interview too short', source: 'Check' };

const card = (submissionId: number, status: string | null) => (
  <ReviewCard
    submissionId={submissionId}
    status={status}
    findings={[finding]}
    passed={3}
    allChecksOpen={false}
    onToggleAllChecks={() => undefined}
    canEdit
    shortcuts
    note=""
    onNoteChange={() => undefined}
    savedNote=""
    saving={null}
    error={null}
    onDecide={() => undefined}
    onSaveNote={() => undefined}
  />
);

describe('ReviewCard after a decision', () => {
  // Past the first decisions: the meanings are tucked away.
  beforeEach(() => localStorage.setItem('fc.decisionsMade', '10'));
  afterEach(() => {
    cleanup();
    localStorage.clear();
  });

  it('changes only the button when the decision is made here', () => {
    const view = render(card(1, null));
    const before = view.getByRole('heading').textContent;
    view.rerender(card(1, 'Approved'));
    expect(view.getByRole('heading').textContent).toBe(before);
    expect(view.getByRole('button', { name: /^Approved/ }).getAttribute('aria-pressed')).toBe('true');
    expect(view.queryByText(/in Kobo/)).toBeNull();
  });

  it('says where a submission stands when it arrives decided', () => {
    const view = render(card(1, null));
    view.rerender(card(2, 'On Hold'));
    expect(view.container.textContent).toContain('Marked on hold in Kobo.');
    view.rerender(card(2, 'Approved'));
    expect(view.container.textContent).toContain('Marked approved in Kobo.');
  });
});

describe('What a decision means', () => {
  afterEach(() => {
    cleanup();
    localStorage.clear();
  });

  it('is spelled out for the first decisions, and says the decision goes to Kobo', () => {
    const view = render(card(1, null));
    expect(view.getByText('What should happen to this submission?')).toBeTruthy();
    const approve = view.getByRole('button', { name: /^Approved/ });
    expect(approve.getAttribute('aria-describedby')).toBeTruthy();
    expect(view.getByText('The data is fine to use.')).toBeTruthy();
    expect(view.getByText('You’re waiting for an answer from the field.')).toBeTruthy();
    expect(view.container.textContent).toContain('Your decision is saved in Kobo too');
  });

  it('does not speak of Kobo on a sample survey', () => {
    const view = render(cloneElement(card(1, null), { sentToKobo: false }));
    expect(view.container.textContent).toContain('You can change your decision any time.');
    expect(view.container.textContent).not.toContain('Kobo');
  });

  it('is tucked away after ten decisions, and comes back on request', () => {
    localStorage.setItem('fc.decisionsMade', '10');
    const view = render(card(1, null));
    expect(view.queryByText('The data is fine to use.')).toBeNull();
    fireEvent.click(view.getByRole('button', { name: 'What do these do?' }));
    expect(view.getByText('The data is fine to use.')).toBeTruthy();
    fireEvent.click(view.getByRole('button', { name: 'Hide' }));
    expect(view.queryByText('The data is fine to use.')).toBeNull();
  });
});

describe('The decision box', () => {
  afterEach(() => {
    cleanup();
    localStorage.clear();
  });

  it.each(['0', '10'])('is never pinned over the findings on a phone, after %s decisions', (made) => {
    localStorage.setItem('fc.decisionsMade', made);
    const box = render(card(1, null)).getByRole('textbox').parentElement!.classList;
    expect(box.contains('sticky')).toBe(false);
    const roomy = '[@media(min-width:768px)_and_(min-height:500px)]:sticky';
    // With the meanings spelled out the box is tall: the card itself must be wide too.
    expect(box.contains(made === '0' ? `[@container(min-width:30rem)]:${roomy}` : roomy)).toBe(true);
  });
});
