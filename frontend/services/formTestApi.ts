/**
 * Testing a form that is not a survey (backend routers/form_test.py): the
 * "Test your form" page. The form is read for the reply and not stored.
 */

import type { XlsForm } from '../utils/xlsForm';
import { ApiError, orMessage, request } from './apiBase';
import type { LintReport } from './lintApi';
import type { PeopleReport, PretestReport } from './pretestApi';

export interface FormTestReport {
  lint: LintReport;
  /** null: the form is too complex to interview in the time an open test gets. */
  pretest: PretestReport | null;
}

const send = async <T>(path: string, form: XlsForm, failed: string): Promise<T> => {
  try {
    return await orMessage(request<T>(path, { method: 'POST', body: JSON.stringify({ form }) }), failed);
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
  send<FormTestReport>('/api/form-test', form, 'Could not test this form. Try again in a minute.');

/** Interviews with people the AI writes. Needs an account, and counts as one AI request. */
export const testFormWithPeople = (form: XlsForm) =>
  send<PeopleReport>('/api/form-test/people', form, 'Could not interview simulated respondents.');
