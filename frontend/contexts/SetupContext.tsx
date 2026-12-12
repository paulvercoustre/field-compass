import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { getSurveySetup, SurveySetup } from '../services/setupApi';
import { useActivity } from './ActivityContext';
import { useNavigation } from './NavigationContext';
import { useSurvey } from './SurveyContext';

const HIDDEN_KEY = 'fc.setupHidden.';
// While a step is left, re-read now and then: a check turned on or a first
// decision anywhere in the app moves the steps on.
const POLL_MS = 20_000;

interface SetupContextValue {
  /** The selected survey's setup; null until read, or with no survey. */
  setup: SurveySetup | null;
  /** The setup steps are hidden for this survey. */
  hidden: boolean;
  hide: () => void;
  show: () => void;
  refresh: () => void;
}

const SetupContext = createContext<SetupContextValue | null>(null);

/** The selected survey's setup; null outside the provider (tests, pages shown alone). */
export const useSetup = () => useContext(SetupContext);

const isDone = (setup: SurveySetup) => setup.kobo_connected && setup.checks_on && setup.decided;

const readHidden = (surveyId: string | undefined): boolean => {
  if (!surveyId) return false;
  try {
    return localStorage.getItem(HIDDEN_KEY + surveyId) === '1';
  } catch {
    return false;
  }
};

/**
 * How far the selected survey is through its first run: Kobo connected, a
 * check on, a first decision. Re-read on every page change, after background
 * work lands, on returning to the tab, and every 20 s while a step is left.
 */
export const SetupProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { selectedSurvey } = useSurvey();
  const { view } = useNavigation();
  const { version } = useActivity();
  const surveyId = selectedSurvey?.survey_id;
  const [setup, setSetup] = useState<SurveySetup | null>(null);
  const [hidden, setHidden] = useState(() => readHidden(surveyId));
  const current = useRef(surveyId);
  current.current = surveyId;

  const refresh = useCallback(() => {
    if (!surveyId) return;
    getSurveySetup(surveyId)
      .then((next) => {
        if (current.current === surveyId) setSetup(next);
      })
      .catch(() => undefined);
  }, [surveyId]);

  useEffect(() => {
    setSetup(null);
    setHidden(readHidden(surveyId));
  }, [surveyId]);

  useEffect(refresh, [refresh, view, version]);

  const done = setup ? isDone(setup) : false;
  useEffect(() => {
    if (!surveyId || done) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') refresh();
    }, POLL_MS);
    window.addEventListener('focus', refresh);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('focus', refresh);
    };
  }, [surveyId, done, refresh]);

  const remember = useCallback(
    (value: boolean) => {
      setHidden(value);
      if (!surveyId) return;
      try {
        if (value) localStorage.setItem(HIDDEN_KEY + surveyId, '1');
        else localStorage.removeItem(HIDDEN_KEY + surveyId);
      } catch {
        // The choice then lasts this visit.
      }
    },
    [surveyId]
  );

  const value = useMemo(
    () => ({ setup, hidden, hide: () => remember(true), show: () => remember(false), refresh }),
    [setup, hidden, remember, refresh]
  );
  return <SetupContext.Provider value={value}>{children}</SetupContext.Provider>;
};
