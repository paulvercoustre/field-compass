import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { parseXlsForm } from './xlsForm';

const fixture = (name: string) => new File([readFileSync(resolve(__dirname, '__fixtures__', name))], name);

describe('parseXlsForm', () => {
  it('reads the sheets under the names the server knows, however the columns are written', async () => {
    const form = await parseXlsForm(fixture('xlsform.xlsx'));

    expect(form.has_audit).toBe(true);
    expect(form.survey).toHaveLength(7); // the empty row is dropped
    expect(form.survey[3]).toEqual({
      type: 'select_one yn',
      name: 'consent',
      'label::English (en)': 'Consent?',
      'label::French (fr)': 'Accord ?',
      required: 'true',
    });
    expect(form.survey[4]).toMatchObject({ relevant: "${consent} = '1'", constraint: '. >= 0' });
    expect(form.survey[5].calculation).toBe('${age} * 2');
    // Codes as text, and the author's own columns, which a choice filter reads, as written.
    expect(form.choices[1]).toEqual({ list_name: 'yn', name: '0', 'label::English (en)': 'No', Zone: 'B' });
  });

  it('says what to do with a file that is not an XLSForm', async () => {
    await expect(parseXlsForm(fixture('sampling-frame.xlsx'))).rejects.toThrow('No questions found');
    await expect(parseXlsForm(new File(['x'], 'form.xls'))).rejects.toThrow('.xlsx');
    await expect(parseXlsForm(new File(['x'], 'form.docx'))).rejects.toThrow('Choose an XLSForm');
    await expect(parseXlsForm(new File(['x'], 'form.xlsx'))).rejects.toThrow('can’t be read');
  });
});
