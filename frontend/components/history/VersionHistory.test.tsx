import { cleanup, fireEvent, render } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { TextVersion } from '../../services/transcriptionApi';
import { Translation } from '../../services/translationApi';
import { TranslationBlock } from '../translation/TranslationBlock';
import VersionHistory, { versionSource } from './VersionHistory';

afterEach(cleanup);

const version = (fields: Partial<TextVersion>): TextVersion => ({
  version_id: 1,
  text: 'Il a plu',
  origin: 'field_compass',
  model: 'scribe_v2',
  kobo_action: null,
  language: 'fra',
  made_at: '2026-10-01T10:00:00+00:00',
  user_name: null,
  ...fields,
});

const corrected = version({ version_id: 2, text: 'Il a beaucoup plu', origin: 'kobo', made_at: '2026-11-02T10:00:00' });
const ours = version({ version_id: 1, user_name: 'Amina' });

describe('VersionHistory', () => {
  it('shows nothing when there is only the current text', () => {
    const view = render(<VersionHistory versions={[ours]} kind="transcript" />);
    expect(view.container.textContent).toBe('');
  });

  it('lists every version, newest first, once opened', () => {
    const view = render(<VersionHistory versions={[corrected, ours]} kind="transcript" />);
    const toggle = view.getByRole('button', { name: /Transcript history · 2 versions/ });
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(view.queryByText('Il a plu')).toBeNull();

    fireEvent.click(toggle);
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    const items = view.getAllByRole('listitem').map((li) => li.textContent);
    expect(items[0]).toContain('From Kobo');
    expect(items[0]).toContain('Current');
    expect(items[0]).toContain('Il a beaucoup plu');
    expect(items[1]).toContain('Transcribed by Field Compass (started by Amina)');
    expect(items[1]).toContain('Il a plu');
  });

  it('says what made each version', () => {
    expect(versionSource(version({ text: null, origin: 'kobo' }), 'transcript')).toBe('Removed in Kobo');
    expect(versionSource(version({ origin: 'field_compass' }), 'translation')).toBe('Translated by Field Compass');
    expect(versionSource(version({ origin: 'kobo', kobo_action: 'manual_translation' }), 'translation')).toBe(
      'Saved in Kobo'
    );
    expect(
      versionSource(version({ origin: 'kobo', kobo_action: 'automatic_google_transcription' }), 'transcript')
    ).toBe('Kobo’s automatic transcription');
  });

  it('marks a translation made from an earlier transcript', () => {
    const view = render(
      <VersionHistory
        versions={[
          version({ version_id: 3, text: 'It rained a lot', of_earlier_text: false }),
          version({ version_id: 4, text: 'It rained', of_earlier_text: true }),
        ]}
        kind="translation"
      />
    );
    fireEvent.click(view.getByRole('button', { name: /Translation history/ }));
    const items = view.getAllByRole('listitem').map((li) => li.textContent);
    expect(items[0]).not.toContain('earlier transcript');
    expect(items[1]).toContain('made from an earlier transcript');
  });
});

const translation = (fields: Partial<Translation>): Translation => ({
  source: 'transcript',
  origin: 'ai',
  status: 'success',
  skip_reason: null,
  language: 'eng',
  language_name: 'English',
  text: 'It rained',
  last_error: null,
  finished_at: null,
  kobo_status: 'sent',
  kobo_last_error: null,
  kobo_sent_at: null,
  ...fields,
});

describe('TranslationBlock', () => {
  it('says when a translation is of an earlier transcript, and what happens next', () => {
    const ours = render(<TranslationBlock translation={translation({ out_of_date: true })} />);
    expect(ours.container.textContent).toContain('The transcript was corrected after this translation');
    expect(ours.container.textContent).toContain('The next update from Kobo translates the answer again');
    cleanup();
    const kobos = render(<TranslationBlock translation={translation({ out_of_date: true, origin: 'kobo' })} />);
    expect(kobos.container.textContent).toContain('The survey owner can translate out-of-date answers again');
  });

  it('shows its history', () => {
    const view = render(
      <TranslationBlock
        translation={translation({
          versions: [version({ version_id: 5, text: 'It rained hard' }), version({ version_id: 6, text: 'It rained' })],
        })}
      />
    );
    expect(view.getByRole('button', { name: /Translation history · 2 versions/ })).toBeTruthy();
  });

  it('shows the history of a translation that is no longer there', () => {
    const view = render(
      <TranslationBlock
        translation={translation({
          status: 'removed',
          origin: 'kobo',
          text: null,
          versions: [
            version({ version_id: 8, text: null, origin: 'kobo' }),
            version({ version_id: 7, origin: 'kobo' }),
          ],
        })}
      />
    );
    expect(view.container.textContent).toContain('No English translation now');
    fireEvent.click(view.getByRole('button', { name: /Translation history · 2 versions/ }));
    const items = view.getAllByRole('listitem').map((li) => li.textContent);
    expect(items[0]).toContain('Removed in Kobo');
    expect(items[1]).toContain('Il a plu');
  });

  it('keeps the history of an answer it no longer translates', () => {
    const view = render(
      <TranslationBlock
        translation={translation({
          status: 'skipped',
          skip_reason: 'same_language',
          text: null,
          versions: [version({ version_id: 9, text: 'It rained hard' }), version({ version_id: 10 })],
        })}
      />
    );
    expect(view.getByRole('button', { name: /Translation history · 2 versions/ })).toBeTruthy();
    cleanup();
    expect(render(<TranslationBlock translation={translation({ status: 'skipped' })} />).container.textContent).toBe(
      ''
    );
  });
});
