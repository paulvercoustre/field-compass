---
name: verify
description: Check a Field Compass change in the real running app before it reaches Paul. Starts the whole stack with made-up surveys, uses it in a browser, and reads the result back. Use before opening or updating a pull request that changes anything people see or do (frontend/, backend/, site/), when asked to run, test, try or screenshot the app, and to reproduce a reported bug.
---

# Verify a change in the running app

The unit tests run against stubs: the frontend's without an API, the backend's on SQLite, without a worker. This is where a change meets Postgres, the worker, Kobo's answers and a real browser. The aim is to find what is wrong with the change, not to show that it works.

All commands run from the repository root. `S=.claude/skills/verify/scripts`

## 1. Start the app

```bash
$S/stack.sh up
```

About 30 seconds the first time, a few when it is already running. It prints the addresses and accounts. **Run it again after every backend change**: the API and the worker don't reload by themselves, and `up` restarts them, applies new migrations and installs new packages when the code on disk differs from what is running. The web app and the website reload by themselves.

It needs PostgreSQL, Redis, Node and Python 3.11, no Docker. It uses its own ports and database and ignores `.env`, so no real key is ever used.

What is in it:

| | |
|---|---|
| Accounts | `owner`, `editor`, `viewer` (all three on both surveys), `newcomer` (just signed up: no survey, address not confirmed), `admin` (sees App usage). `<name>@example.org`, password `verify-pass-123` |
| `{sample}` | The in-app sample: 130 submissions, problems planted in them, suggested checks on, three custom checks. No Kobo behind it |
| `{kobo}` | 147 submissions pulled from a stand-in Kobo: two languages, groups, audit logs, decisions already taken |
| Kobo and AI | `docs/ui-ux-review/fixtures/mock_services.py`. The AI's answers are fixed: they show that a feature works, never that a prompt is good |

## 2. Check the change itself

First write down, from the diff and the request, what someone should now be able to do, and what could break. Then write a script that does it as they would. Put it outside the repository, e.g. `/tmp/check.cjs`:

```js
const { verify } = require('/ABSOLUTE/PATH/TO/REPO/.claude/skills/verify/scripts/browser.cjs');

verify(async ({ open, assert }) => {
  const app = await open({ as: 'owner' }); // also: phone: true, dark: true, width: 1024; no `as`: signed out
  await app.go('/surveys/{sample}/settings/quality');
  await app.page.getByLabel('Threshold (%)').fill('45');
  await app.page.getByRole('button', { name: 'Save' }).first().click();
  await app.shot('threshold'); // waits for the page to settle, looks for faults, takes the picture

  const { body } = await app.api('GET', '/surveys/{sample}');
  assert(body.config_data.quality_checks.dk_percentage_threshold === 45, 'the new threshold is stored');
});
```

`page` is a Playwright page. `scripts/browser.cjs` describes the rest, `scripts/flows.cjs` has worked examples. Any uncaught error, console error, failed request, overflowing page, unnamed control, or "undefined" or "NaN" on screen fails the run without being asked for.

Read the result back from where it ends up, not from the message on screen: `app.api(...)`, `$S/stack.sh psql -c '...'`, the stand-in Kobo (the `review` flow shows how), `emails(address)`.

Put back what the script changed, or finish with `stack.sh reset`: the next run starts from the same data.

Then try to break it. Take the ones that apply:

- **Someone else:** a viewer, an editor, a newcomer, signed out. The screen hides it *and* the API refuses it (`app.api` as the viewer).
- **Nothing there, or a lot:** no submissions, no enumerator chosen, no checks, a very long name, a filter that finds nothing.
- **Odd data:** blank answers, `-99`, don't-know codes, a second language, a question inside a group or repeat, accents and quotes.
- **Odd timing:** a double click, going back, a reload half-way, two tabs, leaving with unsaved edits.
- **Something down:** `VERIFY_AI=off $S/stack.sh up` is a server without AI; `page.route(...)` can fail or delay one request.
- **Small screen and dark:** `phone: true`, `dark: true`.

For a bug fix, run the script on the old code first and see it fail; a check that never failed proves nothing.

## 3. Check the rest still works

```bash
node $S/tour.cjs                    # every page: desktop, phone, dark (under a minute)
node $S/tour.cjs form settings      # only pages with this in their name
node $S/flows.cjs                   # the main journeys, end to end (under a minute)
node $S/flows.cjs review checks     # only these
```

| Changed | Run |
|---|---|
| A shared component, `App.tsx`, `index.css`, the Tailwind config, a context | The whole tour |
| One page | The tour for that page, and the flow that crosses it |
| `backend/etl`, `rules`, `linter`, `services/rechecks.py`, `suggested_checks.py` | `flows.cjs checks pull signup` |
| Submissions, permissions, sharing, anything sent to Kobo | `flows.cjs review pull` |
| Sign-up, email, onboarding, the sample survey | `flows.cjs signup` |
| `backend/pretest`, `linter`, `forms`, the public form test | `flows.cjs formtest simulate ai` |
| `ai_client.py`, `ai_service.py` | `flows.cjs ai` |
| A migration | `up` on the database you already have, then `reset` for a new one, then all the flows |
| `site/` | `tour.cjs site` (served with its real security headers) |
| Packages, settings, `docker-compose.yml`, or you are not sure | Everything |

These two run on `main` without a fault. If one fails, the change did it, or the run says why. Faults listed as "Main has these too" are old: fix one if you are there anyway, and take it out of `KNOWN`.

## 4. Look at the pictures

The scripts can't see that something is ugly, misplaced or confusing. Open every picture of a page the change touches (the output names the folder), and compare it with the pages around it:

- Same spacing, type sizes, button styles and colours as its neighbours? Aligned?
- Anything cut off, overlapping, or jumping when it loads?
- Does the text say what happens, in the app's plain words? Do the numbers agree with each other, and with the other pages that show them?
- Would someone who has never seen it know what to do next?

If something looks wrong and may be old, compare with `main`:

```bash
git worktree add --detach /tmp/fc-main origin/main
(cd /tmp/fc-main && VERIFY_SLOT=1 .claude/skills/verify/scripts/stack.sh up)   # beside yours, ports + 1
VERIFY_SLOT=1 node /tmp/fc-main/.claude/skills/verify/scripts/tour.cjs form
```

Afterwards: `VERIFY_SLOT=1 stack.sh down` in the worktree, then `git worktree remove /tmp/fc-main`.

## 5. Fix, repeat, report

Fix what you find and run the failed step again, until a whole pass finds nothing. Then run the unit tests, linters and type checks in the README's Development section: this doesn't replace them.

In the pull request, say what you did in the app and saw, in a few lines; what you found and fixed on the way; and what you could **not** check here: real Kobo, real AI answers, Google and Microsoft sign-in, transcription, emails in a real mailbox, Safari and Firefox. For a visible change, attach one or two pictures to your reply. Never write "verified" for something only a unit test ran.

## When it doesn't behave

- `stack.sh status` says what runs and whether it is your code. `stack.sh logs api` or `logs worker` has the error behind a 500 or a check that never ran.
- **A finding is missing after a save:** checks run again in the worker about four seconds later. Wait for the result (`until` in `flows.cjs`), not for a fixed time.
- **"The database has a migration from another branch":** `stack.sh reset`. Also use it when the data is no longer what the table above says.
- **The sample's dates end yesterday**, so which submission has which problem changes from day to day. Look one up; don't hard-code a number.
- **An editor's decision needs the editor's own Kobo key.** `editor` has one, `viewer` doesn't.
- **Several buttons have the same name** ("Undo", "Edit", "Save"). Narrow it to its section, or the script clicks the wrong one and changes the data.
- **429:** the API's hourly limits count by address. Each `open()` is a new address.

## Keep it true

This skill is only worth its upkeep if it stays right. In the same pull request as the change:

- a new page goes in `PAGES` in `tour.cjs`; a new main journey in `flows.cjs`;
- a new call to Kobo or the AI gets an answer in `mock_services.py`;
- a trap that cost you time goes in the list above, in one line.

Don't loosen a check, or add to `KNOWN`, to get a change through.
