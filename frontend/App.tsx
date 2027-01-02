import React, { useCallback, useEffect, useState } from 'react';
import { SurveyProvider, useSurvey } from './contexts/SurveyContext';
import { AuthProvider, useAuth } from './contexts/AuthContext';
import { NavigationProvider, useNavigation, View } from './contexts/NavigationContext';
import { UnsavedChangesProvider, useLeave } from './contexts/UnsavedChangesContext';
import { isFormTestPage, SIMULATE_PATH, VIEW_LABELS } from './utils/appUrl';
import Dashboard from './components/Dashboard';
import DataCollectionProgressPage from './pages/DataCollectionProgressPage';
import EnumeratorPerformancePage from './pages/EnumeratorPerformancePage';
import QualityOverviewPage from './pages/QualityOverviewPage';
import FormPage from './pages/FormPage';
import CreateSurveyPage from './pages/CreateSurveyPage';
import SimulatePage from './pages/SimulatePage';
import SurveySettingsPage from './pages/SurveySettingsPage';
import UserSettingsPage from './pages/UserSettingsPage';
import LoginPage from './pages/LoginPage';
import EmailLinkPage, { emailLinkFrom } from './pages/EmailLinkPages';
import ConnectAssistantPage, { connectRequestFrom } from './pages/ConnectAssistantPage';
import FormTestPage from './pages/FormTestPage';
import Sidebar from './components/Sidebar';
import { Spinner } from './components/Spinner';
import SetupChecklist from './components/onboarding/SetupChecklist';
import SampleLabel from './components/onboarding/SampleLabel';
import Notices from './components/notices/Notices';
import BottomBar, { PhoneTitle } from './components/PhoneNav';
import HelpPanel from './components/help/HelpPanel';
import { SetupProvider } from './contexts/SetupContext';
import { ActivityProvider } from './contexts/ActivityContext';
import ActivityIndicator, { ActivityPanel } from './components/activity/ActivityIndicator';
import NotificationBell from './components/activity/NotificationBell';
import { usePhone } from './hooks/useMediaQuery';
import { FilterState } from './types';

// Views that are about one survey. Rendering them with nothing selected is
// what produced a permanent spinner on the Submissions queue: the page waits
// for a survey that is never coming.
//
// The gate lives here rather than in each page so the answer is the same
// everywhere -- and so a view added later gets it by being listed, rather than
// by someone remembering to write the empty state again.
const SURVEY_SCOPED_VIEWS: View[] = [
  'dashboard',
  'dataCollectionProgress',
  'enumeratorPerformance',
  'qualityOverview',
  'form',
  'settings',
];

/** The shape of a page, and what is under way: on a slow connection the list of surveys takes a while. */
const LoadingSurveys: React.FC = () => (
  <div className="p-4 md:p-6">
    <p role="status" className="text-sm text-gray-500 dark:text-gray-400">
      Loading your surveys…
    </p>
    <div className="mt-4 space-y-3 motion-safe:animate-pulse" aria-hidden="true">
      {['w-1/3', 'w-full', 'w-full', 'w-full', 'w-2/3'].map((width, index) => (
        <div key={index} className={`h-10 rounded-md bg-gray-100 dark:bg-gray-800/70 ${width}`} />
      ))}
    </div>
  </div>
);

const RequiresSurvey: React.FC<{ view: View; onAddSurvey: () => void; children: React.ReactNode }> = ({
  view,
  onAddSurvey,
  children,
}) => {
  const { selectedSurvey, surveys, isLoading, error } = useSurvey();

  if (!SURVEY_SCOPED_VIEWS.includes(view) || selectedSurvey) {
    return <>{children}</>;
  }

  // While the list is still arriving, say only that. "No survey selected" would
  // be a claim about a question not yet answered.
  if (isLoading) {
    return <LoadingSurveys />;
  }

  // If there was an error loading surveys, show the error instead of onboarding
  if (error) {
    return (
      <div className="flex items-center justify-center h-full">
        <div className="text-center">
          <p className="text-red-600 dark:text-red-400 text-lg mb-2">Could not load your surveys</p>
          <p className="text-gray-500 text-sm">{error}</p>
        </div>
      </div>
    );
  }

  // No surveys at all: a new user. Show what to do, in order, rather than
  // pointing at an empty sidebar.
  if (surveys.length === 0) {
    return <SetupChecklist onAddSurvey={onAddSurvey} />;
  }

  return (
    <div className="flex items-center justify-center h-full">
      <div className="text-center">
        <p className="text-sm font-medium text-gray-900 dark:text-white mb-1">No survey selected</p>
        <p className="text-gray-500 dark:text-gray-400 text-sm">Choose one from the list of surveys.</p>
      </div>
    </div>
  );
};

const NavButton: React.FC<{ active: boolean; onClick: () => void; children: React.ReactNode }> = ({
  active,
  onClick,
  children,
}) => (
  // The underline sits on the header's bottom border, as in a tab strip.
  <button
    onClick={onClick}
    aria-current={active ? 'page' : undefined}
    className={`group relative flex h-full flex-shrink-0 items-center px-1 text-sm font-medium transition-colors ${
      active
        ? 'text-gray-900 dark:text-white'
        : 'text-gray-500 hover:text-gray-900 dark:text-gray-400 dark:hover:text-white'
    }`}
  >
    <span className="rounded-md px-2 py-1.5 lg:px-2.5 group-hover:bg-gray-100 dark:group-hover:bg-gray-800/70">
      {children}
    </span>
    {active && (
      <span className="absolute inset-x-1 -bottom-px h-0.5 rounded-full bg-gray-900 dark:bg-white" aria-hidden="true" />
    )}
  </button>
);

// In the order a survey is followed: the review queue, then whether
// collection is on track, then whether the data is good, then who to call, then the form.
const SURVEY_NAV: View[] = [
  'dashboard',
  'dataCollectionProgress',
  'qualityOverview',
  'enumeratorPerformance',
  'form',
  'settings',
];

// The signed-in app: sidebar, view tabs and the current page.
const Shell: React.FC = () => {
  const { user, logout } = useAuth();
  const { view, requestedTab, dashboardFilters, navigate, reportPlace } = useNavigation();
  const { leave } = useLeave();
  const phone = usePhone();
  const { surveys, selectedSurvey, isLoading, error: surveysError } = useSurvey();
  const noSurveys = !isLoading && !surveysError && surveys.length === 0 && !selectedSurvey;
  const onTabChange = useCallback((tab: string) => reportPlace({ tab }), [reportPlace]);
  const [isSidebarOpen, setIsSidebarOpen] = useState(() => {
    // On a phone or an upright tablet an open sidebar leaves the page too little
    // room, so start collapsed there whatever was saved; it is one tap to open.
    if (window.matchMedia('(max-width: 1023px)').matches) return false;
    const saved = localStorage.getItem('sidebarOpen');
    return saved !== null ? saved === 'true' : true;
  });

  const handleSidebarToggle = () => {
    setIsSidebarOpen((prev) => {
      const next = !prev;
      localStorage.setItem('sidebarOpen', String(next));
      return next;
    });
  };

  // Help about the open page, beside it, only when asked for.
  const [helpOpen, setHelpOpen] = useState(false);
  const closeHelp = useCallback(() => setHelpOpen(false), []);

  const toSubmissions = (filters?: Partial<FilterState>) => navigate({ view: 'dashboard', filters });
  const handleAddSurvey = () => navigate({ view: 'createSurvey' });

  const handleLogout = () =>
    leave(() => {
      // Signing out leaves the start address, so the next sign-in starts afresh.
      window.history.replaceState(null, '', '/');
      logout();
    });
  const toggleHelp = () => setHelpOpen((open) => !open);
  const aboutSurvey = SURVEY_SCOPED_VIEWS.includes(view);

  const handleSurveySelect = () => {
    // Picking a survey stays on the current survey page. Pages that are not
    // about a survey -- creating one, Account settings -- have nothing to
    // show for it, so they make way for its dashboard.
    if (!aboutSurvey) {
      navigate({ view: 'dashboard' });
    }
  };

  const views: Record<View, React.ReactElement> = {
    dashboard: <Dashboard initialFilters={dashboardFilters} />,
    dataCollectionProgress: <DataCollectionProgressPage onNavigateToSubmissions={toSubmissions} />,
    enumeratorPerformance: (
      <EnumeratorPerformancePage
        onNavigateToSubmissions={toSubmissions}
        requestedTab={requestedTab}
        onTabChange={onTabChange}
      />
    ),
    qualityOverview: (
      <QualityOverviewPage
        onNavigateToSubmissions={toSubmissions}
        requestedTab={requestedTab}
        onTabChange={onTabChange}
      />
    ),
    form: <FormPage requestedTab={requestedTab} onTabChange={onTabChange} />,
    createSurvey: <CreateSurveyPage />,
    simulate: <SimulatePage />,
    settings: <SurveySettingsPage requestedTab={requestedTab} onTabChange={onTabChange} />,
    userSettings: <UserSettingsPage requestedTab={requestedTab} onTabChange={onTabChange} />,
  };

  return (
    <>
      {/* Clipped, so nothing hidden for screen readers makes the whole window scroll. */}
      <div className="relative flex h-full overflow-clip font-sans text-sm text-gray-700 dark:text-gray-300 bg-white dark:bg-gray-950">
        {!phone && (
          <Sidebar
            onAddSurvey={handleAddSurvey}
            onSurveySelect={handleSurveySelect}
            user={user!}
            onUserSettings={() => navigate({ view: 'userSettings' })}
            onLogout={handleLogout}
            isUserSettingsActive={view === 'userSettings'}
            isOpen={isSidebarOpen}
            onToggle={handleSidebarToggle}
            isHelpOpen={helpOpen}
            onHelp={toggleHelp}
          />
        )}

        <div className="flex flex-col flex-1 min-w-0">
          <header className="flex-shrink-0 border-b border-gray-200 bg-white dark:border-gray-800 dark:bg-gray-950">
            <div className="flex h-14 items-stretch gap-3 px-4 md:h-12 md:gap-4">
              {phone ? (
                <div className="flex min-w-0 flex-1 items-center gap-2">
                  <PhoneTitle view={view} onAddSurvey={handleAddSurvey} onSurveySelect={handleSurveySelect} />
                  {aboutSurvey && <SampleLabel />}
                </div>
              ) : (
                <nav
                  aria-label="Survey views"
                  className="-mb-px flex min-w-0 flex-1 items-stretch gap-0.5 overflow-x-auto overflow-y-hidden"
                >
                  {/* Before the first survey every one of them would open the same setup page. */}
                  {noSurveys ? (
                    <NavButton active={aboutSurvey} onClick={() => navigate({ view: 'dashboard' })}>
                      Get started
                    </NavButton>
                  ) : (
                    SURVEY_NAV.map((item) => (
                      <NavButton key={item} active={view === item} onClick={() => navigate({ view: item })}>
                        {VIEW_LABELS[item]}
                      </NavButton>
                    ))
                  )}
                </nav>
              )}
              {/* Background work and notifications, on every page. */}
              <div className="flex flex-shrink-0 items-center gap-1">
                {!phone && aboutSurvey && <SampleLabel />}
                <ActivityIndicator />
                <NotificationBell />
              </div>
            </div>
          </header>

          <Notices view={view} aboutSurvey={aboutSurvey} />

          <div className="flex flex-1 min-h-0">
            <main className="flex-1 min-w-0 min-h-0 overflow-hidden">
              <RequiresSurvey view={view} onAddSurvey={handleAddSurvey}>
                {views[view]}
              </RequiresSurvey>
            </main>
            {helpOpen && <HelpPanel view={view} onClose={closeHelp} />}
          </div>
          {phone && (
            <BottomBar
              view={view}
              noSurveys={noSurveys}
              email={user!.email}
              onNavigate={(next) => navigate({ view: next })}
              onHelp={toggleHelp}
              onLogout={handleLogout}
            />
          )}
        </div>
      </div>
      <ActivityPanel />
    </>
  );
};

// Main app content: sign-in first, then the survey-aware shell.
const AppContent: React.FC = () => {
  const { user, isLoading } = useAuth();
  // A link from an email opens its own page, signed in or not.
  const [emailLink] = useState(() => emailLinkFrom(window.location));
  // An AI app (Claude.ai, ChatGPT) asking to connect, sent here by OAuth.
  const [connectRequest] = useState(() => connectRequestFrom(window.location));

  // "Test your form", open to anyone: the website links to it.
  const [formTest, setFormTest] = useState(() => isFormTestPage(window.location));
  useEffect(() => {
    const onPop = () => setFormTest(isFormTestPage(window.location));
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);
  // Its button leads into the app, where the responses are generated.
  const openSimulation = useCallback(() => {
    window.history.pushState(null, '', SIMULATE_PATH);
    setFormTest(false);
  }, []);

  useEffect(() => {
    if (!user && !isLoading && !emailLink && connectRequest === null && !formTest)
      document.title = 'Sign in · Field Compass';
  }, [user, isLoading, emailLink, connectRequest, formTest]);

  if (isLoading) {
    return (
      <div className="flex items-center justify-center h-screen bg-white dark:bg-gray-950">
        <Spinner />
      </div>
    );
  }

  if (emailLink) {
    return <EmailLinkPage link={emailLink} />;
  }

  if (connectRequest !== null) {
    return <ConnectAssistantPage request={connectRequest} />;
  }

  if (formTest) {
    return <FormTestPage onGenerate={openSimulation} />;
  }

  if (!user) {
    // The address stays as it was: a link followed while signed out opens once signed in.
    return <LoginPage next={window.location.pathname === SIMULATE_PATH ? SIMULATE_PATH : undefined} />;
  }

  return (
    <SurveyProvider>
      <UnsavedChangesProvider>
        <NavigationProvider>
          <ActivityProvider>
            <SetupProvider>
              <Shell />
            </SetupProvider>
          </ActivityProvider>
        </NavigationProvider>
      </UnsavedChangesProvider>
    </SurveyProvider>
  );
};

const App: React.FC = () => {
  return (
    <AuthProvider>
      <AppContent />
    </AuthProvider>
  );
};

export default App;
