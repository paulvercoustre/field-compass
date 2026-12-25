/**
 * Field Compass in a real browser, for tour.cjs and for the script written to
 * check one change:
 *
 *   const { verify } = require('<repo>/.claude/skills/verify/scripts/browser.cjs');
 *
 *   verify(async ({ open, assert }) => {
 *     const app = await open({ as: 'owner' });
 *     await app.go('/surveys/{sample}/settings/quality');
 *     await app.page.getByRole('button', { name: 'Save' }).click();
 *     await app.shot('checks-saved');
 *     assert(await app.page.getByText('Saved').isVisible(), 'the save is confirmed');
 *   });
 *
 * open({ as, phone, dark }) signs in as owner, editor, viewer, newcomer or
 * admin; without `as`, nobody. {sample} and {kobo} stand for the two surveys.
 * emails(address) gives the emails the app sent there, the newest last.
 *
 * Whatever a page does wrong on the way fails the run: an uncaught error, a
 * console error, an API answer of 400 or more, a page wider than its window, a
 * control without a name, "undefined" or "NaN" on screen. Where the check
 * provokes one on purpose, say so first: app.expect(/422 .*form-test/).
 */
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

const slot = process.env.VERIFY_SLOT || '0';
const STATE = path.join(process.env.VERIFY_HOME || '/tmp/field-compass-verify', slot);
const OUT = process.env.VERIFY_OUT || path.join(STATE, 'shots');

function loadPlaywright() {
  try {
    return require('playwright');
  } catch {
    throw new Error(
      'Playwright is not installed. Outside the repository, run: npm install playwright && npx playwright install chromium; ' +
        'then set NODE_PATH to that node_modules folder.'
    );
  }
}

function loadSeed() {
  try {
    execFileSync(path.join(__dirname, 'stack.sh'), ['status'], { encoding: 'utf8' });
  } catch (error) {
    throw new Error(`The stack is not ready; run stack.sh up.\n${error.stdout || error.message}`);
  }
  return JSON.parse(fs.readFileSync(path.join(STATE, 'seed.json'), 'utf8'));
}

/**
 * Faults main already has, so that a new one stands out: printed, but they
 * don't fail the run. Take one out when it is fixed; don't add one to get a
 * change through.
 */
const KNOWN = [
  // On a phone, the last pull's result in the header pushes the page's tabs off
  // the screen, for ten minutes after the pull (ActivityIndicator.tsx).
  /^the page is wider than its 390px window: "Activity: /,
  // Settings: labels not tied to their lists (VariableDropdown, DkStringValues, SurveyAccessTab).
  /^a select without a name, near "(Enumerator ID|Consent|Start time|End time|Interview date|Don't know — answer options)"/,
  /^a select without a name, near "(E|V|Share)"/,
  // A page that finds work running looks again a minute later, not after four
  // seconds, so its status can outlive the work (ActivityContext.tsx).
  /^still loading after 15 seconds: a spinner, near "(Re-checking|Updating)/,
];

/** What is wrong with the page as it stands. Runs in the page. */
function lookForFaults() {
  const faults = [];
  const shown = (el) => el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true });

  const root = document.documentElement;
  if (root.scrollWidth > root.clientWidth + 1) {
    // What sticks out: past the edge, and not inside something that scrolls or cuts it off.
    const clipped = (el) => el && (getComputedStyle(el).overflowX !== 'visible' || clipped(el.parentElement));
    const wide = [...document.querySelectorAll('body *')].find(
      (el) => el.getBoundingClientRect().right > root.clientWidth + 1 && !clipped(el)
    );
    const labelled = wide?.closest('[aria-label]') || wide?.querySelector('[aria-label]');
    const what = (labelled?.ariaLabel || wide?.textContent.trim() || wide?.outerHTML || '?').slice(0, 60);
    faults.push(`the page is wider than its ${root.clientWidth}px window: "${what}" sticks out`);
  }

  const text = document.body.innerText;
  const broken = text.match(/.{0,40}(\bundefined\b|\bNaN\b|\[object Object\]|Invalid Date).{0,40}/);
  if (broken) faults.push(`on screen: "${broken[0].trim()}"`);

  for (const el of document.querySelectorAll('button, a[href], input:not([type=hidden]), select, textarea')) {
    if (!shown(el)) continue;
    const labelled = (el.getAttribute('aria-labelledby') || '')
      .split(/\s+/)
      .some((id) => id && document.getElementById(id)?.textContent.trim());
    const named =
      labelled ||
      el.getAttribute('aria-label') ||
      el.title ||
      el.placeholder ||
      [...(el.labels || [])].some((label) => label.textContent.trim()) ||
      (!('labels' in el) || el.tagName === 'BUTTON' ? el.textContent.trim() : '') ||
      el.querySelector('img[alt]:not([alt=""]), svg[aria-label], svg title');
    if (!named) {
      // Where it is: the first words of the smallest part of the page around it that has any.
      let around = el.parentElement;
      const words = () => around.innerText.replace(el.innerText || '\0', '').trim();
      while (around !== document.body && !words()) around = around.parentElement;
      faults.push(`a ${el.tagName.toLowerCase()} without a name, near "${words().split('\n')[0].slice(0, 60)}"`);
    }
  }
  return faults;
}

const byte = () => Math.floor(Math.random() * 256);

async function openApp(browser, seed, report, { as, phone = false, dark = false, width, height } = {}) {
  const who = [as || 'signed out', phone && 'phone', dark && 'dark'].filter(Boolean).join(', ');
  const context = await browser.newContext({
    viewport: { width: width || (phone ? 390 : 1440), height: height || (phone ? 844 : 900) },
    isMobile: phone,
    hasTouch: phone,
    colorScheme: dark ? 'dark' : 'light',
    reducedMotion: 'reduce',
    // Each browser is another person's, elsewhere: the API counts its limits
    // (ten sign-ups an hour) by address.
    extraHTTPHeaders: { 'X-Forwarded-For': `198.18.${byte()}.${byte()}` },
  });
  if (as) {
    const account = seed.accounts[as];
    if (!account) throw new Error(`No account "${as}": ${Object.keys(seed.accounts).join(', ')}`);
    // Only where nobody has signed in or out since: a sign-out stays one.
    await context.addInitScript(
      ([origin, token]) => {
        if (location.origin !== origin || sessionStorage.getItem('verify')) return;
        sessionStorage.setItem('verify', '1');
        localStorage.setItem('field_compass_token', token);
      },
      [seed.app, account.token]
    );
  }
  const page = await context.newPage();
  page.setDefaultTimeout(10_000);

  const expected = [];
  const fault = (message) => {
    if (expected.some((pattern) => pattern.test(message))) return;
    let at = page.url().replace(seed.app, '').replace(seed.site, 'site:');
    for (const [key, id] of Object.entries(seed.surveys)) at = at.replace(id, `{${key}}`);
    report.fault(message, `${who}: ${at}`);
  };
  page.on('pageerror', (error) => fault(`uncaught: ${error.message}`));
  page.on('console', (message) => {
    // A failed request is reported below, with its method and address.
    if (message.type() === 'error' && !message.text().startsWith('Failed to load resource')) {
      fault(`console: ${message.text().slice(0, 400)}`);
    }
  });
  const waiting = new Set();
  const isApi = (request) => request.url().startsWith(seed.api);
  const name = (request) => `${request.method()} ${request.url().replace(seed.api, '')}`;
  page.on('request', (request) => isApi(request) && waiting.add(request));
  page.on('requestfinished', (request) => waiting.delete(request));
  page.on('requestfailed', (request) => {
    waiting.delete(request);
    const reason = request.failure()?.errorText;
    if (isApi(request) && reason !== 'net::ERR_ABORTED') fault(`${reason}: ${name(request)}`);
  });
  page.on('response', (response) => {
    // Another page is taking over: what the last one still waited for never ends.
    const request = response.request();
    if (request.isNavigationRequest() && request.frame() === page.mainFrame()) waiting.clear();
    if (response.status() >= 400 && response.url().startsWith('http://localhost')) {
      fault(`${response.status()} from ${name(response.request())}`);
    }
  });

  /** Until the page has what it asked the API for, and shows no spinner (the header's, for background work, aside). */
  const settle = async () => {
    const deadline = Date.now() + 15_000;
    let quietSince = Date.now();
    let spinning;
    while (Date.now() - quietSince < 300) {
      if (Date.now() > deadline) {
        fault(
          `still loading after 15 seconds: ${[...waiting].map(name).join(', ') || `a spinner, near "${spinning}"`}`
        );
        break;
      }
      spinning = await page
        .evaluate(() => {
          let el = [...document.querySelectorAll('.animate-spin')].find(
            (each) => each.checkVisibility() && !each.closest('[aria-label^="Activity"]')
          );
          if (!el) return null;
          while (el.parentElement && !el.innerText?.trim()) el = el.parentElement;
          return el.innerText.trim().slice(0, 80);
        })
        .catch(() => 'a page that is changing');
      if (waiting.size || spinning !== null) quietSince = Date.now();
      await page.waitForTimeout(50);
    }
    await page.evaluate(() => document.fonts.ready);
  };

  const app = {
    page,
    /** The seed's accounts, surveys and addresses. */
    seed,
    settle,
    /** Open an address of the app, e.g. '/surveys/{sample}/quality', or of the website: 'site:/privacy/'. */
    async go(address) {
      const filled = (address.startsWith('site:') ? address.replace('site:', seed.site) : seed.app + address).replace(
        /\{(\w+)\}/g,
        (_, key) => {
          if (!seed.surveys[key]) throw new Error(`No survey "${key}": ${Object.keys(seed.surveys).join(', ')}`);
          return seed.surveys[key];
        }
      );
      // From the same page, an address that differs by its #part alone doesn't load it.
      if (filled.includes('#')) await page.goto('about:blank');
      await page.goto(filled);
      await settle();
    },
    /** Look for faults on the page as it is now, and take its picture. */
    async shot(label, options = {}) {
      await settle();
      for (const found of await page.evaluate(lookForFaults)) fault(found);
      const file = path.join(OUT, `${label}.png`);
      await page.screenshot({ path: file, ...options });
      report.shots.push(file);
      return file;
    },
    /** A fault this check provokes on purpose: a RegExp its message matches. */
    expect: (pattern) => expected.push(pattern),
    /** The API as this account: { status, body }. For setting up, and for reading back what the screen saved. */
    async api(method, address, body) {
      const token = await page.evaluate(() => localStorage.getItem('field_compass_token')).catch(() => null);
      const response = await fetch(`${seed.api}/api${address.replace(/\{(\w+)\}/g, (_, key) => seed.surveys[key])}`, {
        method,
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token || seed.accounts[as]?.token || ''}`,
        },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      const text = await response.text();
      let parsed = text;
      try {
        parsed = JSON.parse(text);
      } catch {
        // Not JSON: a CSV, or nothing.
      }
      return { status: response.status, body: parsed };
    },
    close: () => context.close(),
  };
  return app;
}

/** The emails sent to an address, as { subject, text, link }: the API prints them to its log. */
function emailsTo(address) {
  const log = fs.readFileSync(path.join(STATE, 'logs', 'api.log'), 'utf8');
  return log
    .split(/^Email about .*printed instead of sent.*$/m)
    .slice(1)
    .map((entry) => entry.match(/^\nTo: (.*)\nSubject: (.*)\n\n([\s\S]*)/))
    .filter((parts) => parts?.[1] === address)
    .map(([, , subject, text]) => ({ subject, text, link: text.match(/https?:\/\/\S+/)?.[0] }));
}

/** Run a check: prints what held, what failed and where the pictures are; exits 1 if anything failed. */
async function verify(check) {
  const started = Date.now();
  const faults = new Map(); // what is wrong, to where it was seen
  const fault = (message, place) => {
    if (!faults.has(message)) faults.set(message, new Set());
    if (place) faults.get(message).add(place);
  };
  const report = { shots: [], fault };
  let browser;
  let held = 0;
  try {
    const seed = loadSeed();
    fs.mkdirSync(OUT, { recursive: true });
    browser = await loadPlaywright().chromium.launch();
    await check({
      seed,
      emails: emailsTo,
      open: (options) => openApp(browser, seed, report, options),
      assert(condition, what) {
        console.log(`${condition ? 'ok  ' : 'FAIL'} ${what}`);
        if (condition) held += 1;
        else fault(`not so: ${what}`);
      },
    });
  } catch (error) {
    fault(`the check stopped: ${error.stack || error}`);
  } finally {
    await browser?.close();
  }
  if (report.shots.length) console.log(`\n${report.shots.length} pictures in ${OUT}`);
  const isKnown = (message) => KNOWN.some((pattern) => pattern.test(message));
  const list = (title, messages) => {
    if (messages.length) console.log(`\n${title}`);
    for (const message of messages) {
      const places = [...faults.get(message)];
      console.log(`- ${message}`);
      for (const place of places.slice(0, 3)) console.log(`    ${place}`);
      if (places.length > 3) console.log(`    and ${places.length - 3} more`);
    }
  };
  const fresh = [...faults.keys()].filter((message) => !isKnown(message));
  const known = [...faults.keys()].filter(isKnown);
  if (known.length) console.log(`\nMain has these too (KNOWN in browser.cjs):\n- ${known.join('\n- ')}`);
  list(`${fresh.length} faults:`, fresh);
  const seconds = ((Date.now() - started) / 1000).toFixed(0);
  console.log(`\n${fresh.length ? 'FAILED' : 'PASSED'}: ${held} assertions held, ${seconds} s`);
  process.exitCode = fresh.length ? 1 : 0;
}

module.exports = { verify };
