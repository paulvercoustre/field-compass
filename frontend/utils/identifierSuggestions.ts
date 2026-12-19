import { useEffect, useState } from 'react';
import { findIdentifierSuggestions, IdentifierSuggestions } from '../services/lintApi';

/**
 * Which question in the form is likely the consent question, the enumerator
 * ID, the interview date, or null while that is loading.
 *
 * Found by the server (backend/services/identifier_suggestions.py), which also
 * fills these in when an assistant adds a survey, so the app and the assistant
 * never suggest differently. The rules are there: only names the form
 * contains, matched exactly, and filled in only when exactly one matches.
 *
 * Empty on failure rather than a guess from a second set of rules: the
 * dropdowns still list every question.
 */
export const useIdentifierSuggestions = (survey: Array<Record<string, any>>): IdentifierSuggestions | null => {
  const [found, setFound] = useState<IdentifierSuggestions | null>(null);

  useEffect(() => {
    if (!survey || survey.length === 0) {
      // Callers pass a fresh `[]` each render when no form is loaded; keep the
      // same state object so that does not re-render in a loop.
      setFound((prev) => (prev && Object.keys(prev).length === 0 ? prev : {}));
      return;
    }
    let cancelled = false;
    setFound(null);
    findIdentifierSuggestions(survey)
      .then((result) => {
        if (!cancelled) setFound(result);
      })
      .catch(() => {
        if (!cancelled) setFound({});
      });
    return () => {
      cancelled = true;
    };
  }, [survey]);

  return found;
};
