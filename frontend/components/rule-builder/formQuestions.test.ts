import { describe, expect, it } from 'vitest';
import { KoboToolData } from '../../types';
import { indexForm } from './formQuestions';

const tool = (survey: Record<string, unknown>[], choices: Record<string, unknown>[] = []) =>
  ({ survey, choices, variableMap: new Map() }) as unknown as KoboToolData;

describe('indexForm', () => {
  it('places questions between begin_repeat and end_repeat in that repeat', () => {
    const form = indexForm(
      tool([
        { type: 'integer', name: 'hh_size' },
        { type: 'begin_repeat', name: 'members' },
        { type: 'integer', name: 'age' },
        { type: 'begin_repeat', name: 'jobs' },
        { type: 'text', name: 'job' },
        { type: 'end_repeat', name: '' },
        { type: 'select_one yn', name: 'works' },
        { type: 'end_repeat', name: '' },
        { type: 'note', name: 'thanks' },
      ])
    );
    expect(form.questions.map((q) => [q.name, q.repeat])).toEqual([
      ['hh_size', null],
      ['age', 'members'],
      ['job', 'jobs'],
      ['works', 'members'],
    ]);
    expect(form.repeats).toEqual(['members', 'jobs']);
  });

  it('reads the repeat Kobo names on each row', () => {
    const form = indexForm(tool([{ type: 'integer', name: 'age', roster_name: 'members' }]));
    expect(form.byName.get('age')?.repeat).toBe('members');
    expect(form.repeats).toEqual(['members']);
  });

  it('gives select questions their options and kinds', () => {
    const form = indexForm(
      tool(
        [
          { type: 'select_multiple crops', name: 'crops' },
          { type: 'select_one', list_name: 'yn', name: 'ok' },
          { type: 'decimal', name: 'area' },
        ],
        [
          { list_name: 'crops', name: 'maize', 'label::English (en)': 'Maize' },
          { list_name: 'yn', name: 'yes' },
        ]
      )
    );
    expect(form.byName.get('crops')).toMatchObject({
      kind: 'select_multiple',
      choices: [{ name: 'maize', label: 'Maize' }],
    });
    expect(form.byName.get('ok')?.choices.map((c) => c.name)).toEqual(['yes']);
    expect(form.kindOf('area')).toBe('number');
  });
});
