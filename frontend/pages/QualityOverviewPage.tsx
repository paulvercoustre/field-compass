import React, { useCallback, useEffect, useState } from 'react';
import { FilterState, QualityOverviewResponse, QuestionsResponse } from '../types';
import { useSurvey } from '../contexts/SurveyContext';
import { RequestedTab, useNavigation } from '../contexts/NavigationContext';
import { fetchQualityOverview, fetchQualityQuestions, fetchQualityReportHtml } from '../services/qualityApi';
import { getSurveyConfig, SurveyConfig } from '../services/progressApi';
import { QUALITY_TABS, QualityTab } from '../utils/appUrl';
import { GLOSSARY, Term, percentOf } from '../utils/glossary';
import { Period, periodDates } from '../utils/period';
import { Spinner } from '../components/Spinner';
import Button from '../components/ui/Button';
import AskClaude from '../components/ai/AskClaude';
import PageHeader from '../components/ui/PageHeader';
import PeriodSelect from '../components/ui/PeriodSelect';
import Banner from '../components/ui/Banner';
import { Card, CardHeader } from '../components/ui/Card';
import { SubTabButton } from '../components/ui/SubTabButton';
import TermInfo from '../components/ui/TermInfo';
import { noSubmissionsYet, UpdateNotices, UpdateStatus, useKoboUpdates } from '../components/activity/UpdateStatus';
import SummaryTiles, { NoChecksNotice } from '../components/metrics/SummaryTiles';
import { ReviewCount } from '../components/metrics/ReviewBar';
import DailyChart from '../components/charts/DailyChart';
import ReviewCard from '../components/quality-dashboard/ReviewCard';
import ByCheckTable from '../components/quality-dashboard/ByCheckTable';
import ByQuestionView from '../components/quality-dashboard/ByQuestionView';

/** "Flagged, by day ⓘ". */
const ChartTitle: React.FC<{ term: Term }> = ({ term }) => (
  <span className="flex items-center gap-1">
    {term.name}, by day
    <TermInfo term={term} />
  </span>
);

const isQualityTab = (tab: string | undefined): tab is QualityTab => QUALITY_TABS.some((t) => t.id === tab);

interface QualityOverviewPageProps {
  onNavigateToSubmissions?: (filters?: FilterState) => void;
  /** The view the address names: Overview or By check. */
  requestedTab?: RequestedTab;
  /** The view shown, for the address. */
  onTabChange?: (tab: string) => void;
}

/**
 * Data quality: what is going wrong in the data, and how far review has got.
 * Overview, and By check at /surveys/<id>/quality/by-check
 * (docs/ui-ux-review/wireframes/W6-field-team-data-quality-progress.md).
 */
const QualityOverviewPage: React.FC<QualityOverviewPageProps> = ({
  onNavigateToSubmissions,
  requestedTab,
  onTabChange,
}) => {
  const { selectedSurvey } = useSurvey();
  const { navigate } = useNavigation();
  const [data, setData] = useState<QualityOverviewResponse | null>(null);
  const [config, setConfig] = useState<SurveyConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [period, setPeriod] = useState<Period>('all');
  const [reportBusy, setReportBusy] = useState(false);
  const [tab, setTab] = useState<QualityTab>(() => (isQualityTab(requestedTab?.tab) ? requestedTab.tab : 'overview'));

  useEffect(() => {
    if (isQualityTab(requestedTab?.tab)) setTab(requestedTab.tab);
  }, [requestedTab]);
  useEffect(() => onTabChange?.(tab), [tab, onTabChange]);

  // `quiet`: re-read after a pull without swapping the page for a spinner.
  const load = useCallback(
    async (quiet = false) => {
      if (!selectedSurvey) return;
      if (!quiet) setLoading(true);
      setError(null);
      try {
        setData(await fetchQualityOverview(selectedSurvey.survey_id, periodDates(period)));
      } catch (err: unknown) {
        setError(
          err instanceof Error
            ? err.message
            : err && typeof err === 'object' && 'detail' in err
              ? String((err as { detail: unknown }).detail)
              : 'Could not load data quality'
        );
      } finally {
        setLoading(false);
      }
    },
    [selectedSurvey, period]
  );

  useEffect(() => {
    load();
  }, [load]);

  // The form, for naming outliers by their question. The page works without it.
  useEffect(() => {
    if (!selectedSurvey) return;
    getSurveyConfig(selectedSurvey.survey_id)
      .then(setConfig)
      .catch(() => setConfig(null));
  }, [selectedSurvey]);

  // By question reads every answer, so it is loaded only when opened, and again
  // for another survey or period.
  const [questions, setQuestions] = useState<{ key: string; data: QuestionsResponse } | null>(null);
  const [questionsError, setQuestionsError] = useState<string | null>(null);
  const questionsKey = `${selectedSurvey?.survey_id}|${period}`;
  const loadQuestions = useCallback(async () => {
    if (!selectedSurvey) return;
    setQuestionsError(null);
    try {
      const key = `${selectedSurvey.survey_id}|${period}`;
      setQuestions({ key, data: await fetchQualityQuestions(selectedSurvey.survey_id, periodDates(period)) });
    } catch {
      setQuestionsError('Could not load the questions.');
    }
  }, [selectedSurvey, period]);
  useEffect(() => {
    if (tab === 'by-question' && questions?.key !== questionsKey) loadQuestions();
  }, [tab, questions?.key, questionsKey, loadQuestions]);

  const updates = useKoboUpdates(() => {
    load(true);
    if (questions) loadQuestions();
  });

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

  // A review state opens the Submissions tab of the same name; Approved and
  // Not approved share Reviewed, so they also filter to their decision.
  const openState = onNavigateToSubmissions
    ? (state: ReviewCount) => {
        if (state === 'needs_review') onNavigateToSubmissions({ review: 'needs_review' });
        else if (state === 'on_hold') onNavigateToSubmissions({ review: 'on_hold' });
        else
          onNavigateToSubmissions({
            review: 'reviewed',
            validationStatuses: [state === 'approved' ? 'Approved' : 'Not Approved'],
          });
      }
    : undefined;
  const openSettings = () => navigate({ view: 'settings', tab: 'quality' });

  const body = () => {
    if (loading)
      return (
        <div className="flex h-64 items-center justify-center">
          <Spinner />
        </div>
      );
    if (error)
      return (
        <Banner tone="error">
          <p>{error}</p>
          <button
            onClick={() => load()}
            className="mt-1 text-sm font-medium underline underline-offset-2 hover:no-underline"
          >
            Try again
          </button>
        </Banner>
      );
    if (!data) return null;
    const summary = data.summary;
    if (summary.submissions === 0)
      return (
        <div className="mx-auto max-w-xl py-16 text-center">
          <h2 className="mb-1 text-sm font-medium text-gray-900 dark:text-white">
            {period === 'all' ? 'No submissions yet' : 'No submissions in this period'}
          </h2>
          <p className="text-sm text-gray-500 dark:text-gray-400">
            {period === 'all' ? noSubmissionsYet(updates) : 'Choose a longer period, or all time.'}
          </p>
        </div>
      );

    if (tab === 'by-question') {
      if (questionsError)
        return (
          <Banner tone="error">
            <p>{questionsError}</p>
            <button
              onClick={() => loadQuestions()}
              className="mt-1 text-sm font-medium underline underline-offset-2 hover:no-underline"
            >
              Try again
            </button>
          </Banner>
        );
      if (questions?.key !== questionsKey)
        return (
          <div className="flex h-64 items-center justify-center">
            <Spinner />
          </div>
        );
      return (
        <ByQuestionView
          data={questions.data}
          config={config}
          allTime={period === 'all'}
          onOpenFormCheck={() => navigate({ view: 'form', tab: 'check' })}
          onOpenSubmission={(submissionId) => navigate({ view: 'dashboard', filters: { review: 'all' }, submissionId })}
          onOpenSettings={openSettings}
          onOpenCheck={
            onNavigateToSubmissions ? (check) => onNavigateToSubmissions({ review: 'all', issues: [check] }) : undefined
          }
        />
      );
    }

    return tab === 'overview' ? (
      <>
        <NoChecksNotice checks={data} onOpenSettings={openSettings} />
        <ReviewCard summary={summary} oldestNeedsReview={data.oldest_needs_review} onOpen={openState} />
        <SummaryTiles summary={summary} checks={data} onOpenSettings={openSettings} />
        {/* Shares of each day's submissions, never counts: how many came in is progress. */}
        <div className="grid gap-5 lg:grid-cols-2">
          <Card className="p-4">
            <CardHeader className="mb-3" title={<ChartTitle term={GLOSSARY.flagged} />} />
            <DailyChart
              daily={summary.daily}
              measure="flagged"
              average={percentOf(summary.flagged, summary.submissions)}
              barLabel="Share of the day’s submissions"
              averageLabel="Whole period"
            />
          </Card>
          <Card className="p-4">
            <CardHeader className="mb-3" title={<ChartTitle term={GLOSSARY.issuesPerSubmission} />} />
            <DailyChart
              daily={summary.daily}
              measure="issues"
              average={summary.issues_per_submission}
              barLabel="Each day"
              averageLabel="Whole period"
            />
          </Card>
        </div>
      </>
    ) : (
      <>
        <NoChecksNotice checks={data} onOpenSettings={openSettings} />
        <ByCheckTable
          rows={data.by_check}
          submissions={summary.submissions}
          lastDay={data.date_range.end}
          daySubmissions={data.last_14_days}
          config={config}
          onOpenCheck={
            onNavigateToSubmissions ? (check) => onNavigateToSubmissions({ review: 'all', issues: [check] }) : undefined
          }
          onNeedsReview={
            onNavigateToSubmissions
              ? (check) => onNavigateToSubmissions({ review: 'needs_review', issues: [check] })
              : undefined
          }
          onOpenSettings={openSettings}
        />
      </>
    );
  };

  const openReport = async () => {
    if (!selectedSurvey || reportBusy) return;
    setReportBusy(true);
    try {
      const html = await fetchQualityReportHtml(selectedSurvey.survey_id, periodDates(period));
      const blob = new Blob([html], { type: 'text/html;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const tabWindow = window.open(url, '_blank');
      if (tabWindow) {
        tabWindow.opener = null;
      } else {
        const link = document.createElement('a');
        link.href = url;
        link.download = `${selectedSurvey.survey_name.toLowerCase().replace(/[^a-z0-9_-]+/g, '-') || 'survey'}-quality-report.html`;
        link.click();
      }
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not build the report.');
    } finally {
      setReportBusy(false);
    }
  };

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Data quality"
        actions={
          <>
            <PeriodSelect value={period} onChange={setPeriod} />
            <Button variant="secondary" size="sm" onClick={() => void openReport()} disabled={reportBusy}>
              {reportBusy ? 'Building report…' : 'Report'}
            </Button>
            <AskClaude topic="quality" config={config} period={period} />
            <UpdateStatus updates={updates} />
          </>
        }
      >
        <UpdateNotices updates={updates} />
      </PageHeader>
      <div className="flex-1 overflow-y-auto p-4 text-gray-700 md:p-6 dark:text-gray-300">
        <div className="mx-auto max-w-screen-2xl space-y-5">
          <div
            role="group"
            aria-label="View"
            className="inline-flex gap-0.5 rounded-lg bg-gray-100 p-0.5 dark:bg-gray-900"
          >
            {QUALITY_TABS.map((t) => (
              <SubTabButton<QualityTab> key={t.id} tabId={t.id} activeTab={tab} onClick={setTab}>
                {t.label}
              </SubTabButton>
            ))}
          </div>
          {body()}
        </div>
      </div>
    </div>
  );
};

export default QualityOverviewPage;
