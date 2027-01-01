import type { XlsForm } from './xlsForm';

/** The form open on "Test your form" (pages/FormTestPage.tsx). */
export interface OpenForm {
  name: string;
  form: XlsForm;
}

/**
 * Where generating simulated responses from it has got to: asked for and to
 * start as soon as the app is open, or sent and not to be sent a second time.
 */
export type Generation = 'asked' | 'sent';

// Kept in this tab only, so the form is still here after a reload or after
// signing up, which can leave for Google or Microsoft and come back.
const FORM_KEY = 'field_compass_form_test';
const GENERATION_KEY = 'field_compass_generation';

// Without storage, or with a form too large for it, this still holds until the page is left.
let current: OpenForm | null = null;
let generation: Generation | null = null;

const store = (key: string, value: string | null) => {
  try {
    if (value === null) sessionStorage.removeItem(key);
    else sessionStorage.setItem(key, value);
  } catch {
    // An older value must not be taken for this one.
    try {
      sessionStorage.removeItem(key);
    } catch {
      // No storage at all.
    }
  }
};

const read = (key: string): string | null => {
  try {
    return sessionStorage.getItem(key);
  } catch {
    return null;
  }
};

export const keepGeneration = (next: Generation | null) => {
  generation = next;
  store(GENERATION_KEY, next);
};

export const keptGeneration = (): Generation | null => generation ?? (read(GENERATION_KEY) as Generation | null);

export const keepForm = (open: OpenForm | null) => {
  current = open;
  store(FORM_KEY, open && JSON.stringify(open));
  keepGeneration(null);
};

export const keptForm = (): OpenForm | null => {
  if (current) return current;
  try {
    return JSON.parse(read(FORM_KEY) ?? 'null') as OpenForm | null;
  } catch {
    return null;
  }
};
