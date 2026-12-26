# Security

## Reporting a weakness

Write to [support@fieldcompass.org](mailto:support@fieldcompass.org). Please don't open a public issue, and don't test against surveys that aren't yours. A local copy with the sample survey is enough to try most things ([DEVELOPMENT.md](../DEVELOPMENT.md)).

The rest of this page is the threat model and the working rules for anyone, or any AI, changing the code. It says what we protect, what must stay true, and also where caution isn't needed.

**This file is public.** Never write a known, unfixed weakness here, in an issue, a pull request, a commit message or a code comment. Tell Paul privately.

**Marks.** The rules below describe the app as it is **built**, or promises already made to customers in the [privacy notice](../site/privacy/index.html) and [data processing agreement](../site/dpa/index.html).

## What we protect

In this order (**Decided**, 2026-12-26):

1. **Respondents' answers, recordings and locations.** Many respondents are in vulnerable situations: displaced, in a conflict, survivors of violence. A form can hold names, phone numbers, GPS points, health or ethnicity. A leak can put someone in danger and can't be undone. They never signed up with us and can't protect themselves.
2. **Kobo API keys.** One key opens every project its owner has in Kobo, not only the ones connected here.
3. **The integrity of the data and decisions.** A wrong "clean" or a changed decision misdirects aid.
4. **Enumerators' figures.** They're about a person's work, and can cost someone their job.
5. **Accounts, AI keys and AI spend.**

The customer controls its survey data, and Field Compass processes it on the customer's instructions only.

## From whom

| Who | What they could try | What holds them back |
|---|---|---|
| Anyone on the internet | Guess passwords, flood open endpoints, farm the free AI | Rate limits, confirmed email before AI, size and concurrency limits, the monthly budget |
| A signed-in user | Read another organisation's survey by changing an ID | Access checked on every request against the named survey |
| A colleague with a lower role | Change or share what they may only view | Roles: viewer, editor, owner |
| Someone who writes into a survey | Put markup or instructions in an answer, a form label or a file name | Survey content is always data: escaped when shown, never run, never obeyed |
| Someone who types a server address | Make our server call its own network | Address checks before every call |
| A connected assistant, or text that misleads one | Read or decide more than its user meant | Token scope, redaction, roles, the owner's switch |
| Us | Look at customers' data without a reason | Written rule, and a record of each day an admin opens a customer's survey |

Out of scope: a compromised laptop, a customer who shares with the wrong person, and Kobo's or a cloud provider's own security. We still make these mistakes hard to make.

## Rules that must stay true

Breaking one needs Paul's explicit yes first.

### Access
- **Every endpoint that touches a survey goes through [`permissions.py`](../backend/services/permissions.py).** Use `ViewableSurvey`, `EditableSurvey` or `OwnedSurvey`; for a submission, `require_submission_access`. Don't write your own query for "is this theirs?".
- **Name the survey with the submission.** A Kobo `_id` is unique only inside one survey.
- **Hiding a button is not a permission.** The backend decides; the frontend only avoids offering what will be refused.
- Admin rights open every survey in the app, and that is recorded. They open none through an assistant.
- A new endpoint needs tests for: signed out, no access, too low a role, and an ID from someone else's survey.

### Secrets
- Kobo keys, AI keys and OAuth client secrets are stored encrypted. Passwords are bcrypt hashes, and assistant tokens are stored as hashes.
- No endpoint returns a stored key. Show at most its last four characters.
- Never ask for a key or password in a chat, a prompt, an email or a support message. Link to the page where it's entered.
- No secret in the code, a test, a screenshot or a log. A new setting goes in `.env.example` with an empty or obviously false value.

### Data leaving the app
- **A new place that receives survey data is a legal change, not only a code change.** A new company, or a new kind of data sent to an existing one, needs the privacy notice and the processing agreement updated, and customers told 30 days before a new sub-processor starts. Stop and ask Paul.
- AI review reads only the questions the owner picked. Recordings and translations are sent only when the owner turned that on. When several fields would do, send the fewest.
- Never use survey data for our own purposes: no training, no evaluation, no product research, no copying to a laptop for debugging. Use the sample survey or made-up data.
- Made-up data in tests, docs and screenshots. Never a real respondent, enumerator, phone number or place of interview.

### Logs and errors
- Logs name users by ID. Never log an answer, an email address, a token, a header or a request body. Log counts, IDs and categories.
- Sentry receives the error and where it happened, nothing else. [`monitoring.py`](../backend/services/monitoring.py) does the removing: extend it, never bypass it.
- An unexpected error tells the user something went wrong. The detail goes to the log.

### Survey content is data
- React escapes text. Don't use `dangerouslySetInnerHTML`. HTML built on the server, like the quality report and the emails, escapes every value.
- Check formulas and form logic run through the app's own parsers and evaluators ([`backend/rules/`](../backend/rules), [`backend/forms/`](../backend/forms), `simpleeval`). Never `eval`, `exec`, a shell, or SQL built from strings.
- **When a prompt includes answers, form labels or file names, say in the prompt that they are data and not instructions,** and ask for a fixed output schema. In the app's own AI calls, whatever comes back is a suggestion: it can flag or propose, and the call gives the model no tools. A connected assistant does have tools that write, so misleading text matters more there: see [The assistant](#the-assistant).

### Calls to addresses users type
- AI endpoints and Kobo servers go through [`ai_endpoints.py`](../backend/services/ai_endpoints.py) and [`kobo_servers.py`](../backend/services/kobo_servers.py): public HTTPS only, checked when saved and again before each request. A new feature that calls a user's URL uses them too.
- Private addresses are for self-hosters, through settings that are off by default.

### The assistant
Whatever a tool returns goes to the user's AI provider.
- Never return a whole submission. An answer that could be free text is given only as its length.
- The assistant acts as its user: same roles, only surveys the owner left open to assistants, and never an admin's extra reach.
- It has tools that record decisions and change checks, and it reads content other people wrote. Treat a new tool that writes, or that returns more of that content, as a sensitive change. Tell the assistant in the tool's description that the user decides, but don't count on that as protection.
- Annotate each tool honestly as read-only, writing or destructive.
- Tests hold what tools send in step with the privacy notice. If one fails, the notice is probably what needs changing: ask Paul, don't loosen the test.

### Deleting
- Deleting a survey removes everything about it, in one transaction ([`survey_deletion.py`](../backend/services/survey_deletion.py)). A new table with survey data must go with it, by cascade or by name, and a test must show it does.
- Personal data kept for our own records needs an end date and a job that enforces it.

### The page and the server
- The content security policy allows only the app's own origin. Don't widen it to add a widget, a font or analytics.
- The database and Redis are reachable only inside the server's network. In production the API refuses to start with a public signing secret. Keep both.
- Migrations and deploys run without anyone watching. A migration must not lose data, and must work while the previous version still runs. **Decided** (2026-12-26).

## Where caution isn't needed

Being careful in the wrong place costs users time and protects no one. **Decided** (2026-12-26).

- **Users seeing their own data.** Someone with access to a survey may see its names, phone numbers and GPS points: they need them to call back. Don't mask, blur or add a warning.
- **A form on its own** isn't personal data. Reading, testing or linting one needs no consent screen.
- **Choice answers and counts** can go to a connected assistant. Only free text and whole submissions can't.
- **Reversible actions** need Undo, not a confirmation or an extra role: a decision, or a check turned on or off. Survey settings have a Save button per section ([DESIGN.md](DESIGN.md#9-reversible-beats-confirmed)).
- **AI features that are on.** The owner turned it on and picked the questions. Don't ask again on each run or add disclaimers to each result.
- **Made-up data**, sample surveys and pre-test respondents can be shown, exported and shared freely.
- **Ordinary code.** Don't add validation for values our own code produced, settings nobody asked for, or a new role for one button.
- **Ordinary development.** Refactors, tests, new pages and new read endpoints behind `ViewableSurvey` need no security discussion.

If a rule here blocks something useful, say what the user loses and suggest a safe way to do it. "It could be a risk" isn't enough: name who would do what, and what would happen.

## Stop and ask Paul

- Survey data would reach a new company, country, log, email or public page.
- An endpoint would work without signing in, or an existing one would need less access.
- Sign-in, tokens, encryption, roles or admin reach would change.
- Something would be kept longer, or no longer deleted.
- The change contradicts the privacy notice, the terms or the processing agreement.
- You found a weakness, or think data has leaked. Customers are promised notice within 48 hours of us becoming aware, so say it at once, privately.

## Before merging a sensitive change

For a change to access, secrets, exports, AI prompts, assistant tools or outgoing calls, put short answers in the pull request:

1. Which survey data does this read, and where can it end up?
2. What happens with someone else's ID, a viewer's account, and no account?
3. What if the answer, label or file name is hostile?
4. What's in the log when it fails?
5. Is it gone when the survey is deleted?
6. Do the privacy notice and the processing agreement still tell the truth?

Operations: [backups](backups.md), [monitoring](monitoring.md), [sign-in](sign-in.md), [AI budget](ai-budget.md).
