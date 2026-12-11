/** What to ask Claude or ChatGPT once it is connected, ready to copy. */

export const suggestChecksPrompt = (surveyName?: string): string =>
  `Look at my survey${surveyName ? ` “${surveyName}”` : ''} in Field Compass and suggest consistency checks. ` +
  'Test them on the data, show me what each one flags, and add only the ones I agree to.';

export const IMPROVE_CHECKS_PROMPT =
  'Which of my Field Compass checks flag the most submissions? Suggest how to make them more accurate.';
