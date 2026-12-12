/**
 * What each decision means is spelled out on the review card for a person's
 * first decisions in this browser, then tucked behind a "What do these do?".
 */
const KEY = 'fc.decisionsMade';
export const EXPLAIN_FIRST = 10;

export const decisionsMade = (): number => {
  try {
    return Number(localStorage.getItem(KEY)) || 0;
  } catch {
    return EXPLAIN_FIRST;
  }
};

export const noteDecision = (): void => {
  try {
    localStorage.setItem(KEY, String(decisionsMade() + 1));
  } catch {
    // Without storage the explanations show until asked away.
  }
};
