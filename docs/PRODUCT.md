# Product principles

What Field Compass is for, and how to choose when a feature could go several ways. Read it before proposing, designing or building anything a user will notice. [DESIGN.md](DESIGN.md) covers how it should look and behave; [SECURITY.md](SECURITY.md) covers the data.

**How sure each rule is.** Every principle carries one of these marks:

| Mark | Meaning | What to do with it |
|---|---|---|
| **Decided** | Paul, who owns the product, chose this. | Follow it. Think it's wrong? Say so, and don't build the alternative unasked. |
| **Built** | The app works this way today, but nobody has stated it as a rule. | Follow it. Changing it is a decision to put to Paul. |
| **Inferred** | Claude's reading of the code and past choices. | Use it as the default. It gives way to anything Paul says. |

When Paul confirms or corrects a rule, change its mark in the same pull request.

## What it is

Data quality checks for KoboToolbox surveys, run while data collection is still under way. Problems surface while the field team can still go back to the household: a correction is a phone call, not a return visit.

It is run by Fieldcompass.org, an NGO in Paris. It is free, open source (MIT) and can be self-hosted.

| Who | Comes to | How often, on what |
|---|---|---|
| **Reviewer**, data quality officer | Decide on flagged submissions | Daily, long sessions, laptop, often a poor connection |
| **Field coordinator** | Know which enumerator to call, and about what | Daily to weekly |
| **Survey owner**, M&E lead | Connect a project, choose checks and targets, report | At the start, then weekly |
| **Viewer**: manager, donor, partner | See progress and quality | Weekly, any device |

When their needs conflict, the reviewer's daily loop comes first. **Decided** (2026-12-26).

## Principles

### 1. Find it while it can still be fixed
**Decided** (README and website). The value is in the timing. Prefer what helps someone act today over what makes a better report after fieldwork. A finding should lead to an action: the submissions to review, the enumerator to call, the question to reword.

### 2. AI everywhere it helps, a person decides
**Decided** (2026-10-12). Integrate AI strongly, with a human in the loop. AI may suggest, write, flag, translate, summarise and play respondents. It does not approve or reject a submission, or change an answer.
- A finding is a reason to look, not a verdict.
- The same goes for a connected assistant: it records the decisions the user names, never its own.
- Don't water an AI feature down out of caution. Build the strong version, and make its output easy to check and undo.

### 3. On by default, with the controls one step away
**Decided** (2026-12-25): turn on what we think makes sense, rather than leaving people to find it. The exceptions are features that are destructive or that modify the data. The default should be right for someone who has never heard of the method. Experts keep every control, under Advanced, with a line on what each option does (2026-12-26, for every feature).
- A feature that sends answers to another company, or spends the user's AI allowance, waits for the owner to turn it on: AI review, transcription, translation (2026-12-26).
- Don't remove a power-user option to simplify a page. Move it.
- Show the data behind an automatic choice: people want to see the distribution, not only the limit.
- Start from how a user would expect it to work, not from how the engine does.

### 4. No silent guesses
**Built.** The app works out what it can (identifiers, don't-know codes, limits), shows it, and lets people change it. If the answer is ambiguous, it leaves the field empty and says what that costs. An unset option is a valid choice, not an error.
- An automatic action says what it did, on what evidence, and offers Undo. The model is suggested checks (**Decided**, 2026-12-25): a new survey turns them on by itself, once, after 30 submissions, with a notice and Undo ([`suggested_checks.py`](../backend/services/suggested_checks.py)).
- An update never changes how an existing survey behaves without its owner choosing it.

### 5. "Clean" has to mean checked
**Built.** The worst failure is telling someone their data is fine when nobody looked. Failed, skipped, stalled and not-yet-run checks are never shown as "no issues". With no checks on, the app says so, and refuses to approve clean submissions together. A partial count says "at least".

### 6. One number, one meaning
**Decided** (2026-10-09). A count is computed once and named the same on every screen, in the report and by the assistant. The formulas are in [`metrics.py`](../backend/services/metrics.py) and the words in [`glossary.ts`](../frontend/utils/glossary.ts).
- `Submissions = Needs review + On hold + Clean + Approved + Not approved`, always.
- Need a new number? Add it to both files first. Never work out a variant inside a page.

### 7. Help the field team, don't police it
**Decided** (2026-10-09). The Field team page exists to prepare a useful call. Compare an enumerator with the team's share, and highlight from twice that share. No rankings, no podium, no daily objective per enumerator. Under 5 submissions, don't compare. Review progress says how far reviewers have got, so it never counts for or against an enumerator.

### 8. Kobo keeps the record
**Built.** Field Compass reads from Kobo and adds judgement. Answers are edited in Kobo. Decisions, transcripts and translations are sent there only when a user asks or has turned that on. Never silently replace something a person typed in Kobo. Made-up data, from a sample survey or a pre-test, never goes to Kobo.

### 9. Keep what a run produced
**Decided** for pre-test runs (2026-12-24): running it again adds a result and doesn't replace the last one. This is about results that took time or AI credit to make. It is not a general rule (2026-12-25): when someone edits something and saves, the new version replaces the old one, and it needs no history unless a feature calls for it.

### 10. The app and the assistant are one product
**Built.** Whatever a user can set or read in the app should work through the connector too, with the same code, names, limits and permissions. New capability? Decide both sides in the same change, and say so if one is left out on purpose. Left out for now (Paul, 2027-01-01): reviewer notes, and the settings for AI review, transcription and translation. [SECURITY.md](SECURITY.md#the-assistant) says what must not go through the assistant.

### 11. Do what a chatbot can't
**Decided** as the test for new features (2026-12-22): could a user get this by uploading the form to Claude or ChatGPT? If so, it isn't enough. A chatbot reads the form's logic; Field Compass runs it, on real submissions as they come in, for the whole team, with a decision at the end.

### 12. A feature people can't find isn't finished
**Decided** (2026-12-26). Before building, say where it lives, how someone gets there, and what they do next. Don't add a panel at the bottom of the nearest page.

### 13. Useful before any commitment
**Decided** (2026-12-22). Testing a form needs no account. AI respondents need one, because they cost money. A sample survey shows the whole app without a Kobo project. Ask for an account, a key or a setting only at the moment it's needed, and say why.

### 14. Costs have a ceiling
**Built.** AI that runs on Field Compass's own keys uses an inexpensive model by default, counts toward a monthly allowance per user, and stops at the service's budget ([ai-budget.md](ai-budget.md)). When it stops, the app says so and until when. An organisation's own key has neither limit.

## Settled, don't reopen

| Topic | Decision |
|---|---|
| Name | Settled (2026-12-22). Say it works with KoboToolbox; never suggest Kobo or ODK made or endorses it, and keep their names out of product names. |
| Main pages | Submissions, Progress, Data quality, Field team, in that order. One job each: decide; will we reach the sample; what is wrong and where; who needs a call. |
| Targets | Each group counts up to its own target. Extra interviews in one don't make up for another's. |
| Period | The whole survey by default. |
| Field team | Shows enumerator IDs, not names. Submissions shows the answer's label. |
| Not approved | A major signal. Never counts toward a target. |
| Phones | Nobody is blocked. Review, progress and call sheets work well; settings can say "best on a computer" (2026-12-26). |
| Outliers | Automatic limits by default. Method, threshold and log scale under Advanced. |
| Form check and pre-test | One thing to users (2026-12-28): one check, one list of what to fix, never which method found it. Seeing the survey with data in it is a test copy (2026-12-26), offered from the empty Submissions page and the form check. On "Test your form", "Generate simulated responses" leads into the app, to a survey made from the form and filled as it is generated (2026-12-29). |
| What the form check may claim | An error only when the form's own logic proves it. A standard (an indicator, P-codes) only when the form is recognised as using it, with the source named. Limits that come from the survey's design, such as who is sampled where, are not form errors (Paul, 2027-01-01). Built from the discussion, not yet confirmed word for word. |
| Pre-test respondents | Rule-made answers aren't good enough for open questions; a cheap AI model writes those. Sample data only: what they run into is never listed as a problem with the form, because a limit can come from the survey's design. **Decided** (2027-01-01). |
| AI review of translated answers | Reads the original answer, not the translation. |
| Kobo translations | Never replaced silently. Out-of-date ones are counted, and redone when the owner asks. |

The reasoning is in [W6](ui-ux-review/wireframes/W6-field-team-data-quality-progress.md), [translation](specs/translation.md#2-decisions) and [version history](specs/version-history.md#3-decisions).

**New surveys and checks.** A new survey turns its suggested checks on by itself once 30 submissions are in (2026-12-25). This replaces the decision of 2026-10-09 that new surveys keep their checks off.

## Still open

Don't settle these by building one answer. Ask, or keep the change neutral.

- **What synthetic data is for** beyond testing a form: showing checks in action, training the field team, giving analysts something to write scripts against.

## Not now

Daily objectives per enumerator, back-checks, editing answers in Field Compass, transcribing whole-interview background audio. *(Out of scope in the specs; ask before starting one.)*

## Before you build

Answer these in the pull request or the plan, in a line each:

1. Who is it for, and what will they do differently today?
2. What does it add over asking a chatbot?
3. Where does it live, and how do they find it?
4. What does it do by default, with nothing configured?
5. What does it show when it fails, is off, or has too little data?
6. Does the assistant get it too?
7. What happens to surveys that already exist?

A small fix needs none of this.
