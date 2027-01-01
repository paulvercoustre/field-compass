import React, { createContext, useCallback, useContext, useEffect, useId, useMemo, useRef, useState } from 'react';
import ConfirmDialog from '../components/ui/ConfirmDialog';

/**
 * How far unsaved edits survive: 'page', as long as their page is open, or
 * 'section', only until another section of that page opens.
 */
export type EditScope = 'page' | 'section';

interface UnsavedChangesValue {
  /** Tell whether the edits named `id` are unsaved. */
  report: (id: string, scope: EditScope | null) => void;
  /**
   * Do `go` now, or ask first when it would lose unsaved edits. `moving` is
   * what it leaves: the whole page, or only the open section.
   */
  leave: (go: () => void, moving?: EditScope) => void;
  /** The edits no longer matter, such as those to a survey just deleted. */
  forget: () => void;
}

// Outside the provider (tests, pages shown alone) nothing is asked.
const PASS: UnsavedChangesValue = { report: () => undefined, leave: (go) => go(), forget: () => undefined };
const UnsavedChangesContext = createContext<UnsavedChangesValue>(PASS);

/** Asks before unsaved edits are lost: on leaving their page in the app, and on closing or reloading the tab. */
export const UnsavedChangesProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const edits = useRef(new Map<string, EditScope>());
  // While a confirmed move runs, whatever it calls moves without asking again.
  const moving = useRef(false);
  const [asked, setAsked] = useState<{ go: () => void } | null>(null);

  const report = useCallback((id: string, scope: EditScope | null) => {
    if (scope) edits.current.set(id, scope);
    else edits.current.delete(id);
  }, []);

  const run = useCallback((go: () => void) => {
    const nested = moving.current;
    moving.current = true;
    try {
      go();
    } finally {
      moving.current = nested;
    }
  }, []);

  const leave = useCallback(
    (go: () => void, leaving: EditScope = 'page') => {
      const scopes = [...edits.current.values()];
      const lost = leaving === 'page' ? scopes.length > 0 : scopes.includes('section');
      if (lost && !moving.current) setAsked({ go });
      else run(go);
    },
    [run]
  );

  const forget = useCallback(() => edits.current.clear(), []);

  // Closing or reloading the tab: the browser asks, in its own words.
  useEffect(() => {
    const onUnload = (event: BeforeUnloadEvent) => {
      if (edits.current.size > 0) event.preventDefault();
    };
    window.addEventListener('beforeunload', onUnload);
    return () => window.removeEventListener('beforeunload', onUnload);
  }, []);

  const value = useMemo(() => ({ report, leave, forget }), [report, leave, forget]);
  return (
    <UnsavedChangesContext.Provider value={value}>
      {children}
      <ConfirmDialog
        open={!!asked}
        title="Leave without saving?"
        confirmLabel="Leave without saving"
        cancelLabel="Keep editing"
        onCancel={() => setAsked(null)}
        onConfirm={() => {
          setAsked(null);
          if (asked) run(asked.go);
        }}
      >
        <p>Your changes on this page haven’t been saved. They will be lost if you leave.</p>
      </ConfirmDialog>
    </UnsavedChangesContext.Provider>
  );
};

/** Ask before edits are lost while `dirty`. */
export const useUnsavedChanges = (dirty: boolean, scope: EditScope = 'page') => {
  const { report } = useContext(UnsavedChangesContext);
  const id = useId();
  useEffect(() => {
    report(id, dirty ? scope : null);
    return () => report(id, null);
  }, [report, id, dirty, scope]);
};

/** To move somewhere that may lose unsaved edits. */
export const useLeave = () => {
  const { leave, forget } = useContext(UnsavedChangesContext);
  return useMemo(() => ({ leave, forget }), [leave, forget]);
};
