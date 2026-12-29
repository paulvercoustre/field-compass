/**
 * Every page of the app, as each person sees it, looked at for faults (see
 * browser.cjs) and photographed:
 *
 *   node tour.cjs                          every page: desktop, phone and dark
 *   node tour.cjs form settings/quality    only the pages with this in their name
 *   node tour.cjs --only desktop form      one look: desktop, phone or dark
 *
 * A page added to the app is added to PAGES, with words only it shows.
 */
const { verify } = require('./browser.cjs');

const SURVEY = '/surveys/{sample}';

// [name, address, words the page must show, who opens it]
const PAGES = [
  ['sign-in', '/', 'Sign in to Field Compass', null],
  ['sign-up', '/#register', 'Create your free account', null],
  ['test-form', '/test-form', 'Try it with a sample form', null],
  ['first-visit', '/', 'Set up your first survey', 'newcomer'],
  ['submissions', `${SURVEY}/submissions`, 'to review', 'owner'],
  ['submissions/one', `${SURVEY}/submissions/94`, 'to check', 'owner'],
  ['submissions/none-found', `${SURVEY}/submissions?q=zzzz`, 'No submissions', 'owner'],
  ['submissions/viewer', `${SURVEY}/submissions/94`, 'Deciding on submissions needs editor access', 'viewer'],
  ['progress', `${SURVEY}/progress`, 'Submissions over time', 'owner'],
  ['quality', `${SURVEY}/quality`, 'Oldest still waiting', 'owner'],
  ['quality/by-check', `${SURVEY}/quality/by-check`, 'Interview too short', 'owner'],
  ['quality/by-question', `${SURVEY}/quality/by-question`, 'Worth a look', 'owner'],
  ['team', `${SURVEY}/team`, 'E04', 'owner'],
  ['team/call-sheet', `${SURVEY}/team/E04`, 'most flagged first', 'owner'],
  ['form', `${SURVEY}/form`, 'Main source of drinking water', 'owner'],
  ['form/changes', `${SURVEY}/form/changes`, 'No form changes recorded yet', 'owner'],
  ['form/check', `${SURVEY}/form/check`, 'Is this form ready for fieldwork?', 'owner'],
  ['form/pretest', `${SURVEY}/form/pretest`, 'Try the survey before the pilot', 'owner'],
  ['settings', `${SURVEY}/settings`, 'Survey profile', 'owner'],
  ['settings/access', `${SURVEY}/settings/access`, 'viewer@example.org', 'owner'],
  ['settings/quality', `${SURVEY}/settings/quality`, 'More young children than people', 'owner'],
  ['settings/answers', `${SURVEY}/settings/answers`, 'typed open question', 'owner'],
  ['settings/viewer', `${SURVEY}/settings`, 'Survey profile', 'viewer'],
  ['kobo-submissions', '/surveys/{kobo}/submissions', 'to review', 'owner'],
  ['new-survey', '/new', 'Household Resilience Survey 2026', 'owner'],
  ['account', '/account', 'Change password', 'owner'],
  ['account/kobo', '/account/kobo', 'Test connection', 'owner'],
  ['account/ai', '/account/ai', 'Connect Claude, ChatGPT or Gemini', 'owner'],
  ['account/reviewing', '/account/reviewing', 'Open the next submission after a decision', 'owner'],
  ['account/notifications', '/account/notifications', 'The bell at the top of every page', 'owner'],
  ['account/usage', '/account/usage', 'Accounts', 'admin'],
  ['site', 'site:/', 'AI layer you control', null],
  ['site/test-your-form', 'site:/test-your-form/', 'before your enumerators do', null],
  ['site/assistant', 'site:/assistant/', 'Use Field Compass from your AI assistant', null],
  ['site/not-found', 'site:/404.html', 'This page doesn’t exist', null],
  ['site/privacy', 'site:/privacy/', 'Sub-processors', null],
  ['site/terms', 'site:/terms/', 'Data processing agreement', null],
  ['site/dpa', 'site:/dpa/', 'Security measures', null],
];
const LOOKS = { desktop: {}, phone: { phone: true }, dark: { dark: true } };

const args = process.argv.slice(2);
const at = args.indexOf('--only');
const only = at >= 0 ? args.splice(at, 2)[1] : null;
const looks = Object.keys(LOOKS).filter((look) => !only || look === only);
const pages = PAGES.filter(([name]) => !args.length || args.some((arg) => name.includes(arg)));
if (!looks.length || !pages.length) {
  console.error(`Looks: ${Object.keys(LOOKS).join(', ')}\nPages: ${PAGES.map(([name]) => name).join(', ')}`);
  process.exit(2);
}

verify(async ({ open, assert }) => {
  await Promise.all(
    looks.map(async (look) => {
      const apps = {};
      const missing = [];
      for (const [name, address, words, as] of pages) {
        const app = (apps[as] ??= await open({ as, ...LOOKS[look] }));
        await app.go(address);
        // Its text, and what its fields and lists offer.
        const seen = await app.page.evaluate(() => document.body.innerText + document.body.textContent);
        if (!seen.includes(words)) missing.push(`${name} doesn't show "${words}"`);
        await app.shot(`${name.replaceAll('/', '-')}.${look}`);
      }
      assert(!missing.length, [`${look}: ${pages.length} pages show what they are for`, ...missing].join('\n     '));
    })
  );
});
