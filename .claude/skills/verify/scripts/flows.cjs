/**
 * The journeys the app exists for, done in the browser as people do them, and
 * read back from where they end up: the stand-in Kobo, the database, an email.
 *
 *   node flows.cjs                 all of them
 *   node flows.cjs review checks   only these
 *
 * Each leaves the surveys as it found them, so they can run again and again.
 */
const { verify } = require('./browser.cjs');

const until = async (what, ask, seconds = 30) => {
  const deadline = Date.now() + seconds * 1000;
  for (;;) {
    const answer = await ask();
    if (answer) return answer;
    if (Date.now() > deadline) throw new Error(`Waited ${seconds} seconds for ${what}`);
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
};

/** In the header of a test survey or a test copy. */
const sampleLabel = (page) => page.getByRole('button', { name: 'Test data', exact: true });

const FLOWS = {
  /** Someone new: an account, a first survey with findings in it, a confirmed address. */
  async signup({ open, assert, emails }) {
    const app = await open();
    const { page } = app;
    const name = `new${Date.now()}`;
    await app.go('/#register');
    await page.getByLabel('Email').fill(`${name}@example.org`);
    await page.getByLabel('Password', { exact: true }).fill('a-long-password');
    await page.getByRole('checkbox').check();
    await page.getByRole('button', { name: 'Create account' }).click();
    await page.getByText('Set up your first survey').waitFor();
    assert(true, 'signup: a new account opens on the first steps');

    await page.getByRole('button', { name: 'Try a sample survey' }).click();
    await page.getByRole('tab', { name: /^All 130/ }).waitFor();
    await until('the sample survey to be checked', async () => {
      await app.go(new URL(page.url()).pathname);
      return page.getByRole('tab', { name: /^Needs review [1-9]/ }).isVisible();
    });
    await app.shot('flow-signup');
    assert(true, 'signup: the sample survey fills the review queue');

    const [email] = await until('the confirmation email', () => {
      const sent = emails(`${name}@example.org`);
      return sent.length && sent;
    });
    await page.goto(email.link);
    await page
      .getByText(/confirmed/i)
      .first()
      .waitFor();
    assert((await app.api('GET', '/users/me')).body.email_verified, 'signup: the emailed link confirms the address');

    // With its survey: left behind, they would add up over the runs.
    assert((await app.api('DELETE', '/users/me')).status === 204, 'signup: the account can be deleted');
    await app.close();
  },

  /** An editor decides on a submission, and Kobo has the decision; then takes it back. */
  async review({ open, assert, seed }) {
    const app = await open({ as: 'editor' });
    const { page } = app;
    await app.go('/surveys/{kobo}/submissions');
    const tab = page.getByRole('tab', { name: /^Needs review/ });
    const before = await tab.innerText();
    await page.keyboard.press('j');
    await page.getByRole('region', { name: 'Review' }).waitFor();
    await page.waitForURL(/submissions\/\d+/);
    const id = page.url().match(/submissions\/(\d+)/)[1];
    const inKobo = async () => {
      const answer = await fetch(`${seed.mock}/api/v2/assets/aSynthHH2026Demo0000001/data/?limit=1000`);
      const { results } = await answer.json();
      return results.find((submission) => String(submission._id) === id)._validation_status.label ?? null;
    };
    await app.shot('flow-review');

    await page.getByRole('button', { name: /^Not approved/ }).click();
    // Named by its shortcut: the notice about suggested checks has an Undo too.
    const undo = page.getByRole('button', { name: 'Undo Z' });
    await undo.waitFor();
    assert((await inKobo()) === 'Not Approved', `review: "Not approved" on #${id} reaches Kobo`);
    await until('the submission to leave "Needs review"', async () => (await tab.innerText()) !== before);
    assert(true, 'review: it leaves "Needs review"');

    await undo.click();
    await until('Kobo to have no decision', async () => (await inKobo()) === null);
    await until('it to be back in "Needs review"', async () => (await tab.innerText()) === before);
    assert(true, 'review: Undo takes it back, here and in Kobo');

    const viewer = await open({ as: 'viewer' });
    await viewer.go(`/surveys/{kobo}/submissions/${id}`);
    const buttons = await viewer.page.getByRole('button', { name: /^(Approved|Not approved|On hold)/ }).count();
    assert(buttons === 0, 'review: a viewer is offered no decision');
    const refused = await viewer.api('PATCH', `/submissions/${id}/validation-status?survey_id={kobo}`, {
      validation_status: 'Approved',
    });
    assert(refused.status === 403, `review: and the API refuses one (${refused.status})`);
  },

  /** An owner writes a check, tries it on the data, saves it, and submissions are flagged by it. */
  async checks({ open, assert }) {
    const app = await open({ as: 'owner' });
    const { page } = app;
    const name = `Three or more meals ${Date.now()}`;
    await app.go('/surveys/{sample}/settings/quality');
    await page.getByRole('button', { name: 'Add check' }).click();
    await page.getByLabel(/^Name/).fill(name);
    await page.getByRole('button', { name: 'Formula', exact: true }).click();
    const formula = page.getByPlaceholder(/sampling_category/);
    await formula.fill('${no_such_question} > 2');
    await page
      .getByText(/no_such_question/)
      .last()
      .waitFor();
    await app.settle();
    const save = page.getByRole('button', { name: 'Save check' });
    await until('the wrong formula to be refused', () => save.isDisabled());
    assert(true, 'checks: a question the form lacks is refused');

    await formula.fill('${meals_yesterday} > 2');
    await page.getByLabel('Message for reviewers').fill('Ate ${meals_yesterday} meals.');
    await until('the formula to be accepted', () => save.isEnabled());
    await page.getByRole('button', { name: 'Test on my data' }).click();
    const said = await page.getByText(/^Flags \d+ of 130 submissions/).innerText();
    const expected = Number(said.match(/\d+/)[0]);
    await app.shot('flow-checks');
    assert(expected > 0, `checks: the trial says "${said}"`);

    await save.click();
    await page.getByRole('switch', { name: `${name} is on` }).waitFor();
    const rules = (await app.api('GET', '/surveys/{sample}/rules')).body;
    const { rule_id } = rules.find((rule) => rule.rule_name === name);
    const issue = `rule_${rule_id.slice(0, 8)}`; // the check's name in a finding
    const flagged = async () =>
      (await app.api('GET', `/submissions?survey_id={sample}&review=all&issue=${issue}`)).body.total;
    try {
      await until(`${expected} submissions to be flagged`, async () => (await flagged()) === expected);
      await app.go(`/surveys/{sample}/submissions?review=all&issue=${issue}`);
      await page
        .getByRole('button', { name: new RegExp(name) })
        .first()
        .waitFor();
      await app.shot('flow-checks-flagged');
      assert(true, `checks: once saved, it flags those ${expected}, by its name`);
    } finally {
      await app.api('DELETE', `/surveys/{sample}/rules/${rule_id}`);
    }
    await until('the flags to go', async () => (await flagged()) === 0);
    assert(true, 'checks: deleted, its flags go');
  },

  /** A pull from Kobo, started from the page, runs in the worker and says how it ended. */
  async pull({ open, assert }) {
    const app = await open({ as: 'owner' });
    const { page } = app;
    await app.go('/surveys/{kobo}/submissions');
    await page.getByRole('button', { name: 'Refresh from Kobo now' }).click();
    const run = await until('the pull to end', async () => {
      const { body } = await app.api('GET', '/surveys/{kobo}/runs');
      const latest = (body.runs ?? body).find((r) => r.kind === 'pull');
      return latest && !['queued', 'running', 'background'].includes(latest.status) && latest;
    });
    assert(run.status === 'finished', `pull: it ends "${run.status}"`);
    await app.go('/surveys/{kobo}/submissions');
    assert(
      await page
        .getByText(/^Updated/)
        .first()
        .isVisible(),
      'pull: the page says when it was updated'
    );
  },

  /** Anyone tests a form without an account: the sample, a real XLSForm, and a file that isn't one. */
  async formtest({ open, assert }) {
    const app = await open();
    const { page } = app;
    await app.go('/test-form');
    await page.getByRole('button', { name: /sample form/ }).click();
    await page.getByRole('heading', { name: /things? to fix in your form/ }).waitFor();
    await app.shot('flow-formtest', { fullPage: true });
    assert(
      (await page.getByRole('button', { name: /Which other source/ }).count()) === 1,
      'formtest: the sample form gets one list, with each problem in it once'
    );

    await page.getByRole('button', { name: 'Test another form' }).click();
    const fixture = require('node:path').join(__dirname, '../../../../frontend/utils/__fixtures__/xlsform.xlsx');
    await page.locator('input[type=file]').setInputFiles(fixture);
    await page.getByRole('heading', { name: /to fix in your form/ }).waitFor();
    assert(true, 'formtest: an uploaded XLSForm is tested');

    await page.getByRole('button', { name: 'Test another form' }).click();
    await page.locator('input[type=file]').setInputFiles({
      name: 'notes.xlsx',
      mimeType: 'application/octet-stream',
      buffer: Buffer.from('not a spreadsheet'),
    });
    await page.getByRole('alert').waitFor();
    assert(true, `formtest: a file that is no form is refused: "${await page.getByRole('alert').innerText()}"`);
  },

  /** From a tested form into the app: a survey made from it, filled with simulated responses. */
  async simulate({ open, assert }) {
    const app = await open({ as: 'owner' });
    const { page } = app;
    await app.go('/test-form');
    await page.getByRole('button', { name: /sample form/ }).click();
    await page.getByRole('button', { name: 'Generate simulated responses' }).click();
    await page.getByText('Generating simulated responses…').waitFor();
    assert(new URL(page.url()).pathname === '/simulate', 'simulate: the button leads into the app at once');
    await sampleLabel(page).waitFor({ timeout: 60_000 });
    const made = new URL(page.url()).pathname.split('/')[2];
    const { body } = await app.api('GET', `/submissions/facets?survey_id=${made}`);
    assert(body.tabs.all > 80, 'simulate: then its survey opens, full of simulated responses');
    await until('the simulated responses to be checked', async () => {
      await app.go(`/surveys/${made}/submissions`);
      return page.getByRole('tab', { name: /^Needs review [1-9]/ }).isVisible();
    });
    await app.shot('flow-simulate');

    await page.getByRole('button', { name: /^Notifications/ }).click();
    await page.getByRole('button', { name: 'See what to fix' }).click();
    await page.getByRole('button', { name: 'Test the corrected form' }).waitFor({ timeout: 60_000 });
    await page.getByText(/^What the \d+ simulated respondents answered$/).click();
    await page.getByText('Widow, 68, lives alone').first().waitFor();
    await app.shot('flow-simulate-fix', { fullPage: true });
    assert(true, 'simulate: what to fix is listed, with who met it');

    await sampleLabel(page).click();
    await page.getByRole('button', { name: 'Delete this test survey' }).click();
    await page.getByRole('button', { name: 'Delete test survey', exact: true }).click();
    await sampleLabel(page).waitFor({ state: 'hidden' });
    assert((await app.api('GET', `/surveys/${made}`)).status === 404, 'simulate: the survey can be deleted');
  },

  /** The AI features, answered by the stand-in: what is sent, shown and refused, not how good the AI is. */
  async ai({ open, assert }) {
    const app = await open({ as: 'owner' });
    const { page } = app;
    await app.go('/surveys/{kobo}/settings/quality');
    await page.getByRole('button', { name: 'Add check' }).click();
    await page.getByLabel('Describe the check').fill('households of more than 20 people');
    await page.keyboard.press('Enter');
    await until('the described check to be filled in', async () =>
      (await page.getByLabel(/^Name/).inputValue()).startsWith('Household above 20')
    );
    assert(true, 'ai: a described check fills the editor in');

    await page.getByRole('button', { name: 'Cancel' }).click();
    await page.getByRole('button', { name: 'Suggest from form' }).click();
    await page.getByText('No meals yesterday').waitFor();
    assert(!(await page.getByText('Unknown question').isVisible()), 'ai: a suggestion the form refuses is not offered');

    const submissions = async (id) => (await app.api('GET', `/submissions/facets?survey_id=${id}`)).body.tabs.all;
    const before = await submissions('{kobo}');
    await app.go('/surveys/{kobo}/form/check');
    await page.getByRole('button', { name: 'Make a test copy' }).click();
    await page.getByRole('button', { name: 'Make test copy' }).click();
    // It opens by itself, on its submissions.
    await sampleLabel(page).waitFor({ timeout: 60_000 });
    const copy = new URL(page.url()).pathname.split('/')[2];
    assert((await submissions(copy)) > 80, 'ai: a test copy is full of simulated interviews');
    assert((await submissions('{kobo}')) === before, 'ai: the survey it copies gets none of them');
    await until('the simulated interviews to be checked', async () => {
      await app.go(`/surveys/${copy}/submissions`);
      return page.getByRole('tab', { name: /^Needs review [1-9]/ }).isVisible();
    });
    await app.shot('flow-ai-copy');

    await page.getByRole('button', { name: /^Notifications/ }).click();
    await page.getByRole('button', { name: 'See what to fix' }).click();
    await page.getByText(/^What the \d+ simulated respondents answered$/).click({ timeout: 60_000 });
    await page.getByText('Widow, 68, lives alone').first().waitFor();
    await app.shot('flow-ai-fix', { fullPage: true });
    assert(true, 'ai: what the simulated respondents answered can be read');

    await sampleLabel(page).click();
    await page.getByRole('button', { name: 'Delete this copy' }).click();
    await page.getByRole('button', { name: 'Delete copy', exact: true }).click();
    await sampleLabel(page).waitFor({ state: 'hidden' });
    assert((await app.api('GET', `/surveys/${copy}`)).status === 404, 'ai: a test copy can be deleted');
  },
};

// The surveys they change: flows that share one take turns.
const TURNS = [['signup'], ['formtest', 'simulate'], ['checks'], ['review', 'pull', 'ai']];

const asked = process.argv.slice(2);
if (asked.some((name) => !FLOWS[name])) {
  console.error(`Flows: ${Object.keys(FLOWS).join(', ')}`);
  process.exit(2);
}

verify(async (t) => {
  const run = async (names) => {
    for (const name of names) {
      if (asked.length && !asked.includes(name)) continue;
      // One that stops doesn't stop the others.
      await FLOWS[name](t).catch((error) => t.assert(false, `${name}: ${error.message.split('\n')[0]}`));
    }
  };
  await Promise.all(TURNS.map(run));
});
