/**
 * Testing a form that is not a survey (backend routers/form_test.py): the
 * "Test your form" page. The test reads the form for the reply and does not
 * store it; a survey made from the form is stored like any other.
 */

import type { XlsForm } from '../utils/xlsForm';
import { ApiError, orMessage, request } from './apiBase';
import type { LintReport } from './lintApi';
import type { PretestReport, TestCopy } from './pretestApi';
import type { OpenForm } from '../utils/testForm';

export interface FormTestReport {
  lint: LintReport;
  /** null: the form is too complex to interview in the time an open test gets. */
  pretest: PretestReport | null;
}

const send = async <T>(path: string, body: object, failed: string): Promise<T> => {
  try {
    return await orMessage(request<T>(path, { method: 'POST', body: JSON.stringify(body) }), failed);
  } catch (error) {
    // The rate limiter answers without a `detail`.
    if (error instanceof ApiError && error.status === 429 && !error.body?.detail) {
      throw new Error('That’s a lot of tests in a short time. Wait a few minutes, then try again.');
    }
    throw error;
  }
};

/** The form check and the rule-made interviews. No account needed. */
export const testForm = (form: XlsForm) =>
  send<FormTestReport>('/api/form-test', { form }, 'Could not test this form. Try again in a minute.');

/** A survey of the user's, made from the form and filled with responses the AI writes. Counts as one AI request. */
export const surveyFromForm = ({ name, form }: OpenForm) =>
  send<TestCopy>(
    '/api/form-test/survey',
    { form, name: name.replace(/\.xlsx$/i, '').slice(0, 255) },
    'Could not generate simulated responses. Try again in a minute.'
  );
