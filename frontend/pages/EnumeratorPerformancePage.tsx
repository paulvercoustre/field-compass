import React, { useState, useEffect, useCallback, useRef } from 'react';
import { progressApi, getSurveyConfig, SurveyConfig } from '../services/progressApi';
import { useSurvey } from '../contexts/SurveyContext';
import { RequestedTab, useNavigation } from '../contexts/NavigationContext';
import { FilterState, PerformanceData } from '../types';
import { Spinner } from '../components/Spinner';
import AskClaude from '../components/ai/AskClaude';
import Banner from '../components/ui/Banner';
import PageHeader from '../components/ui/PageHeader';
import { UpdateNotices, UpdateStatus, useKoboUpdates } from '../components/activity/UpdateStatus';
import CapabilityNotice from '../components/ui/CapabilityNotice';
import SummaryTiles, { NoChecksNotice } from '../components/metrics/SummaryTiles';
import PeriodSelect from '../components/ui/PeriodSelect';
import FollowUpTable from '../components/field-team/FollowUpTable';
import EnumeratorList from '../components/field-team/EnumeratorList';
import ColumnResizer from '../components/ui/ColumnResizer';
import { columnStyle, columnWidthClass, useColumnWidth } from '../hooks/useColumnWidth';
import CallSheet, { CallSheetLink } from '../components/field-team/CallSheet';
import { NO_ENUMERATOR } from '../utils/filterUtils';
import { Period, periodDates } from '../utils/period';

interface EnumeratorPerformancePageProps {
  onNavigateToSubmissions?: (filters?: FilterState) => void;
  /** The enumerator the address names, opened on arrival and on Back and Forward. */
  requestedTab?: RequestedTab;
  /** Reports the open enumerator to the address, or '' when none is. */
  onTabChange?: (tab: string) => void;
}

/**
 * Field team: which enumerator needs a call, and about what. The follow-up
 * table, and each enumerator's call sheet at /surveys/<id>/team/<enumerator>.
 */
const EnumeratorPerformancePage: React.FC<EnumeratorPerformancePageProps> = ({
  onNavigateToSubmissions,
  requestedTab,
  onTabChange,
}) => {
  const { selectedSurvey } = useSurvey();
  const { navigate } = useNavigation();
  const [performanceData, setPerformanceData] = useState<PerformanceData | null>(null);
  const listRef = useRef<HTMLElement>(null);
  const listWidth = useColumnWidth();
  const [config, setConfig] = useState<SurveyConfig | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [period, setPeriod] = useState<Period>('all');
  const [openId, setOpenId] = useState<string | null>(requestedTab?.tab || null);

  // The address decides on arrival, Back and Forward; a link here without one closes the sheet.
  useEffect(() => {
    setOpenId(requestedTab?.tab || null);
  }, [requestedTab]);

  // `quiet`: re-read after a pull without swapping the page for a spinner.
  const fetchData = useCallback(
    async (quiet = false) => {
      if (!selectedSurvey) return;
      if (!quiet) setIsLoading(true);
      setError(null);
      try {
        setPerformanceData(await progressApi.getPerformanceData(selectedSurvey.survey_id, periodDates(period)));
      } catch (e) {
        setError('Could not load the field team.');
        console.error(e);
      } finally {
        setIsLoading(false);
      }
    },
    [selectedSurvey, period]
  );

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  // The form, for naming outliers by their question. The page works without it.
  useEffect(() => {
    if (!selectedSurvey) return;
    getSurveyConfig(selectedSurvey.survey_id)
      .then(setConfig)
      .catch(() => setConfig(null));
  }, [selectedSurvey]);

  const updates = useKoboUpdates(() => fetchData(true));

  const open = (id: string | null) => {
    setOpenId(id);
    onTabChange?.(id ?? '');
  };

  const toSubmissions = (enumeratorId: string, link: CallSheetLink) =>
    onNavigateToSubmissions?.({
      review: link.review,
      enumerators: [enumeratorId],
      ...(link.issue ? { issues: [link.issue] } : {}),
    });

  const openSettings = () => navigate({ view: 'settings', tab: 'quality' });

  if (!selectedSurvey) {
    return (
      <div className="h-full flex items-center justify-center p-8">
        <div className="text-center">
          <h2 className="text-sm font-medium text-gray-900 dark:text-white mb-1">No Survey Selected</h2>
          <p className="text-gray-500 dark:text-gray-400">Choose a survey from the list on the left.</p>
        </div>
      </div>
    );
  }

  const unavailable = performanceData?.unavailable ?? [];
  const team = performanceData?.team ?? null;
  const noEnumerator = performanceData?.no_enumerator?.submissions ?? 0;
  const openEnumerator = openId ? performanceData?.enumerators.find((e) => e.id === openId) : undefined;
  const sheet =
    !isLoading && !error && unavailable.length === 0 && performanceData && team && openEnumerator
      ? { enumerators: performanceData.enumerators, team, enumerator: openEnumerator }
      : null;
  const openNoEnumerator = onNavigateToSubmissions
    ? () => onNavigateToSubmissions({ review: 'all', enumerators: [NO_ENUMERATOR] })
    : undefined;

  return (
    <div className="flex flex-col h-full">
      <PageHeader
        title="Field team"
        actions={
          <>
            <PeriodSelect value={period} onChange={setPeriod} />
            <AskClaude topic="team" config={config} period={period} />
            <UpdateStatus updates={updates} />
          </>
        }
      >
        <UpdateNotices updates={updates} />
      </PageHeader>

      {sheet ? (
        // As in Submissions: the list in its own scrolling column, the open
        // enumerator beside it; on a phone, the sheet alone.
        <div className="flex min-h-0 flex-1 text-gray-700 dark:text-gray-300">
          <aside
            ref={listRef}
            style={columnStyle(listWidth.width)}
            className={`hidden min-h-0 flex-shrink-0 overflow-y-auto border-r border-gray-200 bg-white md:block ${columnWidthClass(listWidth.width)} dark:border-gray-800 dark:bg-gray-950`}
          >
            <EnumeratorList
              enumerators={sheet.enumerators}
              team={sheet.team}
              config={config}
              openId={sheet.enumerator.id}
              onOpen={open}
            />
          </aside>
          <ColumnResizer
            className="hidden md:block"
            label="Resize the list"
            columnRef={listRef}
            width={listWidth.width}
            onResize={listWidth.setWidth}
            onSave={listWidth.save}
            onReset={listWidth.reset}
          />
          <div className="min-w-0 flex-1 overflow-y-auto p-4 md:p-6">
            <CallSheet
              enumerator={sheet.enumerator}
              team={sheet.team}
              config={config}
              onClose={() => open(null)}
              onOpenSubmissions={
                onNavigateToSubmissions ? (link) => toSubmissions(sheet.enumerator.id, link) : undefined
              }
            />
          </div>
        </div>
      ) : (
        <div className="flex-1 overflow-y-auto p-4 md:p-6 text-gray-700 dark:text-gray-300">
          {isLoading ? (
            <div className="flex items-center justify-center h-full">
              <Spinner />
            </div>
          ) : error ? (
            <Banner tone="error">
              <p>{error}</p>
              <button
                onClick={() => fetchData()}
                className="mt-1 text-sm font-medium underline underline-offset-2 hover:no-underline"
              >
                Try again
              </button>
            </Banner>
          ) : unavailable.length > 0 ? (
            // The survey has no enumerator configured. Everything here groups
            // by enumerator, so rendering it would show a single synthetic
            // bucket holding the whole dataset -- which reads as real data.
            <CapabilityNotice
              title="Field team needs to know who did each interview"
              message="Choose the question that records the enumerator."
              onOpenSettings={() => navigate({ view: 'settings' })}
            />
          ) : performanceData && team && team.submissions === 0 ? (
            <div className="mx-auto max-w-xl py-16 text-center">
              <h2 className="mb-1 text-sm font-medium text-gray-900 dark:text-white">No submissions in this period</h2>
              <p className="text-sm text-gray-500 dark:text-gray-400">Choose a longer period, or all time.</p>
            </div>
          ) : performanceData && team ? (
            <div className="mx-auto max-w-screen-2xl space-y-5">
              {openId && (
                <p className="text-sm text-gray-600 dark:text-gray-400" role="status">
                  {openId} has no submissions in this period.
                </p>
              )}
              <SummaryTiles summary={team} checks={performanceData} onOpenSettings={openSettings} showReviewed />
              <NoChecksNotice checks={performanceData} onOpenSettings={openSettings} />
              {/* In the team's figures, so they match Data quality's; never an enumerator of their own. */}
              {noEnumerator > 0 && (
                <p className="text-sm text-gray-600 dark:text-gray-400">
                  {noEnumerator} submission{noEnumerator === 1 ? ' has' : 's have'} no enumerator recorded. Counted in
                  the team’s figures only.{' '}
                  {openNoEnumerator && (
                    <button
                      type="button"
                      onClick={openNoEnumerator}
                      className="font-medium text-indigo-700 hover:underline dark:text-indigo-300"
                    >
                      See {noEnumerator === 1 ? 'the submission' : 'the submissions'}
                    </button>
                  )}
                </p>
              )}
              <FollowUpTable
                data={performanceData}
                config={config}
                onOpen={open}
                onNeedsReview={
                  onNavigateToSubmissions
                    ? (id) => onNavigateToSubmissions({ review: 'needs_review', ...(id ? { enumerators: [id] } : {}) })
                    : undefined
                }
                onNoEnumerator={openNoEnumerator}
              />
            </div>
          ) : null}
        </div>
      )}
    </div>
  );
};

export default EnumeratorPerformancePage;
