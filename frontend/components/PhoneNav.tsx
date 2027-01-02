import React, { useState } from 'react';
import { View } from '../contexts/NavigationContext';
import { useSurvey } from '../contexts/SurveyContext';
import { PRIVACY_NOTICE_URL } from '../constants/links';
import { VIEW_LABELS } from '../utils/appUrl';
import SurveyList, { useNewSurvey } from './SurveyList';
import Button from './ui/Button';
import Dialog from './ui/Dialog';
import {
  ChartIcon,
  CheckCircleIcon,
  ChevronDownIcon,
  ExternalLinkIcon,
  FlagIcon,
  HelpIcon,
  ListIcon,
  LogoutIcon,
  MoreIcon,
  PlusIcon,
  SettingsIcon,
  UserCogIcon,
  UsersIcon,
} from './ui/icons';

type Icon = React.FC<{ className?: string }>;

interface PhoneTitleProps {
  view: View;
  onAddSurvey: () => void;
  onSurveySelect: () => void;
}

/** Top left on a phone: the open survey's name, which opens the list to switch or add one. */
export const PhoneTitle: React.FC<PhoneTitleProps> = ({ view, onAddSurvey, onSurveySelect }) => {
  const { surveys, selectedSurvey, isLoading } = useSurvey();
  const newSurvey = useNewSurvey(onAddSurvey);
  const [open, setOpen] = useState(false);
  const close = () => setOpen(false);
  const name = selectedSurvey?.survey_name ?? (isLoading || surveys.length === 0 ? 'Field Compass' : 'Choose a survey');
  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        aria-haspopup="dialog"
        aria-label={`${name}. Switch survey`}
        className="flex h-11 min-w-0 items-center gap-1 text-left text-base font-semibold tracking-tight text-gray-900 dark:text-white"
      >
        <span className="truncate">{name}</span>
        <ChevronDownIcon className="h-4 w-4 flex-shrink-0 text-gray-500 dark:text-gray-400" />
      </button>
      <Dialog
        open={open}
        title="Surveys"
        sheet
        onClose={close}
        actions={
          <Button
            icon={<PlusIcon className="h-4 w-4" />}
            className="h-11 w-full"
            onClick={() => {
              close();
              newSurvey();
            }}
          >
            New survey
          </Button>
        }
      >
        <SurveyList roomy onPick={close} onSurveySelect={onSurveySelect} showSelected={view !== 'userSettings'} />
      </Dialog>
    </>
  );
};

const TABS: { view: View; label: string; Icon: Icon }[] = [
  { view: 'dashboard', label: 'Review', Icon: FlagIcon },
  { view: 'dataCollectionProgress', label: 'Progress', Icon: ChartIcon },
  { view: 'qualityOverview', label: 'Quality', Icon: CheckCircleIcon },
  { view: 'enumeratorPerformance', label: 'Team', Icon: UsersIcon },
];

const BarItem: React.FC<{ label: string; Icon: Icon; active: boolean; onClick: () => void; menu?: boolean }> = ({
  label,
  Icon,
  active,
  onClick,
  menu = false,
}) => (
  <button
    type="button"
    onClick={onClick}
    aria-current={active ? 'page' : undefined}
    aria-haspopup={menu ? 'dialog' : undefined}
    className={`flex min-w-0 flex-1 flex-col items-center justify-center gap-0.5 text-xs ${
      active ? 'font-semibold text-indigo-700 dark:text-indigo-300' : 'text-gray-600 dark:text-gray-400'
    }`}
  >
    <Icon className="h-5 w-5" />
    {label}
  </button>
);

const MenuRow: React.FC<{ Icon: Icon; label: string; hint?: string; active?: boolean; onClick: () => void }> = ({
  Icon,
  label,
  hint,
  active = false,
  onClick,
}) => (
  <button
    type="button"
    onClick={onClick}
    aria-current={active ? 'page' : undefined}
    className={`flex min-h-12 w-full items-center gap-3 rounded-md px-3 py-2 text-left ${
      active ? 'bg-indigo-50 dark:bg-indigo-500/10' : 'hover:bg-gray-100 dark:hover:bg-gray-800'
    }`}
  >
    <Icon className="h-5 w-5 flex-shrink-0 text-gray-500 dark:text-gray-400" />
    <span className="min-w-0">
      <span className="block text-sm font-medium text-gray-900 dark:text-white">{label}</span>
      {hint && <span className="block truncate text-[13px] text-gray-500 dark:text-gray-400">{hint}</span>}
    </span>
  </button>
);

interface BottomBarProps {
  view: View;
  /** Before the first survey, its pages would all open the same setup page. */
  noSurveys: boolean;
  email: string;
  onNavigate: (view: View) => void;
  onHelp: () => void;
  onLogout: () => void;
}

/**
 * The way around on a phone, in place of the sidebar and the tabs: the four
 * pages used in the field one tap away, near the thumb, the rest under More.
 */
const BottomBar: React.FC<BottomBarProps> = ({ view, noSurveys, email, onNavigate, onHelp, onLogout }) => {
  const [open, setOpen] = useState(false);
  const pick = (action: () => void) => () => {
    setOpen(false);
    action();
  };
  return (
    <>
      <nav
        aria-label="Survey views"
        className="flex h-[58px] flex-shrink-0 items-stretch border-t border-gray-200 bg-white dark:border-gray-800 dark:bg-gray-950"
      >
        {noSurveys ? (
          <BarItem
            label="Get started"
            Icon={ListIcon}
            active={view === 'dashboard'}
            onClick={() => onNavigate('dashboard')}
          />
        ) : (
          TABS.map((tab) => (
            <BarItem key={tab.view} {...tab} active={view === tab.view} onClick={() => onNavigate(tab.view)} />
          ))
        )}
        <BarItem
          label="More"
          Icon={MoreIcon}
          active={view === 'form' || view === 'settings' || view === 'userSettings'}
          onClick={() => setOpen(true)}
          menu
        />
      </nav>
      <Dialog open={open} title="More" sheet onClose={() => setOpen(false)}>
        <div className="px-2 py-3">
          {!noSurveys && (
            <>
              <p className="px-3 pb-1 text-[13px] font-medium text-gray-500 dark:text-gray-400">This survey</p>
              <MenuRow
                Icon={ListIcon}
                label={VIEW_LABELS.form}
                hint="Questions, changes, form check"
                active={view === 'form'}
                onClick={pick(() => onNavigate('form'))}
              />
              <MenuRow
                Icon={SettingsIcon}
                label={VIEW_LABELS.settings}
                hint="Checks, people, targets"
                active={view === 'settings'}
                onClick={pick(() => onNavigate('settings'))}
              />
              <div className="mx-3 my-2 h-px bg-gray-200 dark:bg-gray-800" />
            </>
          )}
          <MenuRow Icon={HelpIcon} label="Help" onClick={pick(onHelp)} />
          <MenuRow
            Icon={UserCogIcon}
            label={VIEW_LABELS.userSettings}
            hint={email}
            active={view === 'userSettings'}
            onClick={pick(() => onNavigate('userSettings'))}
          />
          <MenuRow
            Icon={ExternalLinkIcon}
            label="Privacy notice"
            onClick={pick(() => window.open(PRIVACY_NOTICE_URL, '_blank', 'noreferrer'))}
          />
          <MenuRow Icon={LogoutIcon} label="Log out" onClick={pick(onLogout)} />
        </div>
      </Dialog>
    </>
  );
};

export default BottomBar;
