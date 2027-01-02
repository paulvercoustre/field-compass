import { View } from '../contexts/NavigationContext';

/** What the Help panel says about each page: what it is for, in three lines. */
export interface PageHelp {
  title: string;
  lines: string[];
}

export const PAGE_HELP: Partial<Record<View, PageHelp>> = {
  dashboard: {
    title: 'Reviewing submissions',
    lines: [
      'The list shows what your checks flagged, most issues first.',
      'Open a submission to see what looks wrong, next to the answers.',
      'Approve, mark not approved or put on hold. Your decision is saved in Kobo too, and the next submission opens.',
    ],
  },
  qualityOverview: {
    title: 'Data quality',
    lines: [
      'Which checks flag the most, and on which questions.',
      'Click a bar to see those submissions.',
      'Many flags on one question can mean the question is unclear, not that the team is careless.',
    ],
  },
  dataCollectionProgress: {
    title: 'Progress',
    lines: [
      'How many submissions you have, against your targets.',
      'Set the targets in Settings, under General.',
      'Submissions marked not approved don’t count towards the targets.',
    ],
  },
  enumeratorPerformance: {
    title: 'Field team',
    lines: [
      'Each enumerator’s submissions, flags and interview length, next to the team’s.',
      'Flags at least twice the team’s share are highlighted, once there are enough to compare.',
      'Open an enumerator for a call sheet to follow up with them.',
    ],
  },
  form: {
    title: 'Form',
    lines: [
      'Browse the questionnaire under Questions, including choices, skip logic and constraints.',
      'See every Kobo deployment detected before or during collection under Changes, with any affected checks.',
      'Run Form check before fieldwork for one list of what to fix, and make a test copy to see the survey filled with data.',
    ],
  },
  settings: {
    title: 'Survey settings',
    lines: [
      'Turn checks on or off under Quality checks.',
      'Share the survey with your team under Access.',
      'Transcribe, translate and review typed and recorded answers under Open answers.',
      'Only owners and editors can change settings.',
    ],
  },
  userSettings: {
    title: 'Account settings',
    lines: [
      'Connect or change your Kobo account under Kobo connection.',
      'Connect Claude, ChatGPT or Gemini under AI integration.',
      'Choose what you’re notified about under Notifications.',
    ],
  },
  createSurvey: {
    title: 'Adding a survey',
    lines: [
      'Pick the project from your Kobo account.',
      'Tell Field Compass which questions hold the enumerator and the interview times.',
      'Submissions start arriving once the survey is added.',
    ],
  },
};

/** For a user with no survey yet, whatever page is open. */
export const GETTING_STARTED: PageHelp = {
  title: 'Getting started',
  lines: [
    'Connect your Kobo account, then add the survey you’re collecting.',
    'Turn on checks, and Field Compass flags what looks wrong.',
    'Review what’s flagged: your decisions are saved in Kobo too.',
  ],
};
