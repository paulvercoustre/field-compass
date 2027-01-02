# Design principles

How Field Compass looks, reads and behaves. Read it before adding or changing a screen, a message, an email or a chart. Read [PRODUCT.md](PRODUCT.md) first if the feature itself is still being shaped.

Marks, as in PRODUCT.md: **Decided** by Paul, **Built** that way today, **Inferred** by Claude and open to correction.

## The feel

A calm work tool that people use for hours. Grey and quiet, so that the few coloured things are the ones that need attention. Dense enough to scan, never cramped. No decoration, celebration or gamification. **Decided** (2026-12-26).

**The new look comes after the fixes.** A new design system exists, with its own colours and typefaces. What the 2027 UI/UX review found is fixed in today's look first. Moving the app to the new look is then its own piece of work, with mock-ups before code. **Decided** (2027-01-02).

## Principles

### 1. End in the work
**Built.** Every summary leads to the submissions, question or enumerator behind it: a count opens its filtered list. A number that leads nowhere needs a reason to be on the page.

### 2. Evidence beside the decision
**Built.** Why something was flagged, the answers involved and the buttons to decide sit together. Never make a reviewer scroll past checks that passed to find the one that failed.

### 3. Fast on repeat
**Built.** Review is the same action hundreds of times. After a decision the next submission opens, Undo stays for 8 seconds, and everything has a key (`A` `N` `H`, `J` `K`, `Z`, `/`). Auto-advance and shortcuts are user settings, on by default. Count clicks per decision before and after any change here, and nothing on the card may move under the pointer.

### 4. Nothing happens silently
**Built.** Every save, refresh and decision shows its outcome where the person is looking, and an error stays until it's dismissed. Work in the background survives a reload and has a clear end. Data pages say when they were last updated from Kobo.

### 5. An empty screen explains itself
**Built.** An empty chart reads as "no data" or "no problems". Say which it is, and what to do: no submissions yet, too few to judge, a setting missing, checks off, nothing found. With no survey open, the page greets the person by name and offers their surveys, with how many submissions each has to review (**Decided** 2027-01-02). Use `CapabilityNotice` for a missing setting, and never show the name of the configuration key.

### 6. Say less
**Built.** One idea per sentence, one line per hint. Cut a label that repeats its heading. If a control needs a paragraph, redesign the control.

### 7. The common path first, the rest under Advanced
**Decided** (2026-12-26). The page answers "is it on, what does it do, is it right for my data?" Method, thresholds and exceptions open below, with a short note on each choice.

### 8. Show the data
**Decided** (2026-12-26). Next to a limit or a check, show the distribution it cuts, how many submissions it would flag, and examples. People judge a rule by its effect on their data, before they save it.

### 9. Reversible beats confirmed
**Decided** (2026-12-25). Prefer Undo to "Are you sure?". Keep a confirmation for what is destructive or costly, like deleting a survey, and for sending data to a company that hasn't received it before (2026-12-26). It says exactly what will happen, and the button names the action ("Delete survey", not "OK").

**What saves by itself, and what needs Save.** **Built**; recommended to Paul on 2026-12-26.
- *An action* takes effect at once, with Undo: a decision, turning one custom check on or off.
- *Settings* are saved per section. Save and Cancel show once something differs, and "Saved 14:32" stays afterwards. A change re-checks the survey's submissions for the whole team, and several fields often change together, so people finish first and then save.
- Leaving a page with unsaved settings asks first: "Keep editing" or "Leave without saving" (`UnsavedChangesContext`).
- Never mix the two in one section: a switch beside a Save button leaves people unsure what is saved.

**Nothing above the page: everything in the bell.** **Decided** (2027-01-02). No banners under the header. What to do about the open survey or the account comes first in the bell, each with an action and a way to dismiss it, and counts on the bell until done or dismissed; then finished updates and problems. In order: the form changed in Kobo, what a test copy found, the next setup step, the email to confirm, checks turned on. "Sample" and "Test data" are labels beside the survey's name, always visible, which open what the label means.

### 10. A page has one job
**Decided** for the four main pages (2026-10-09). Before adding a page, a tab or a card, say which question it answers and for whom. If an existing page already answers it, improve that one.

## Building a screen

Look in [`frontend/components/ui/`](../frontend/components/ui) before writing markup, and extend a component rather than copying it.

| Need | Use |
|---|---|
| Any button | `Button`. One `primary` per view, `secondary` for the rest, `ghost` in toolbars, `danger` for removing or stopping something. |
| Title bar | `PageHeader`: title, one-line description, actions on the right. |
| Container | `Card` and `CardHeader`; `flush` for tables and charts. |
| Outcome or warning | `Banner`, in place. `info`, `success`, `warning`, `error`. |
| Something to know or do about the survey or the account, on every page | A hook in `components/notices/`, added to `useNotices` in order of importance: the bell lists them. |
| Asking to confirm | `ConfirmDialog`. Never the browser's `confirm()`. |
| Any other overlay | `Dialog`, which traps and returns focus; `sheet` for long content on a phone. |
| Form field | `FieldLabel` with a one-line hint. Pairs of fields go in `.field-grid`. |
| What a count means | `TermInfo`, with the words from `glossary.ts`. |
| Table | `TableFrame` with `STICKY_HEAD`. |
| Chart | Recharts with [`chartTheme.ts`](../frontend/components/charts/chartTheme.ts). |
| Period, sub-tabs | `PeriodSelect`, `SubTabButton`. |

Some older screens still have hand-made buttons and overlays. They are debt, not precedent: move one to the shared component when you change it.

**Colour means something.** Indigo is for actions, links and the current selection. Status colours are only for status:

| Colour | Meaning |
|---|---|
| Emerald | Approved, success |
| Rose | Flagged, Not approved |
| Amber | On hold, warning, worth a look |
| Sky | Waiting for approval, information |
| Red | Error, destructive action |
| Grey | Everything else, review progress included |

A decision button is neutral until chosen. Never rely on colour alone: add a word, a tick or a shape.

**The logo** is a grid of submissions with a compass needle pointing at the amber one, the one worth a look. At 20 px and under, use the simpler drawing without the grid (`site/favicon.svg`). **Decided** (2027-01-01).

**Type.** Inter. `text-sm` for almost everything, `text-xs` for details, `text-base font-semibold` for a page title. `.tabular` on numbers in a column or that change.

**Dark mode** follows the system. Give every colour its `dark:` partner, and look at both.

**Motion** explains where something went and is over in about 200 ms. For animation from script use [`motion.ts`](../frontend/utils/motion.ts), which respects reduced motion.

**No outside assets.** Fonts, scripts and images come from the app's own origin; the content security policy blocks the rest.

**Addresses.** Every page and open item has its own URL and tab title, so it can be shared, reloaded and opened in a new tab.

**Permissions.** Hide what a viewer can't do, rather than showing a button that fails. If hiding it would confuse, say who can do it.

## Charts and numbers

**Decided** (2026-10-09 and 10-10) for the data pages:
- Compare days by share, not by count. Progress is where counts belong.
- Use the median. Show the whole team or period as a dashed line, named in the legend.
- Highlight from twice the team's share, and only what a check found. Leave duration and don't-know rates plain. Never on one or two submissions: at least 3 flagged, out of at least 5. (2027-01-02; the figure 3, here and below, is a default, not yet confirmed)
- A day with under 3 submissions is drawn grey: one flagged out of one is 100%, and says nothing. (2027-01-02)
- Review progress is grey, and never ranked.

**Built**:
- Show the count beside the percentage. Under the minimum number of answers or submissions, say "too few" and give no figure.
- Say what was left out ("4 submissions have no enumerator recorded").
- Titles and axes in words, with units. Tooltips add detail, never the only copy of it.

## Words

Write for someone who knows surveys, reads English as a second or third language, and is in a hurry. **Decided** (2026-12-26).

| Do | Don't |
|---|---|
| "Interview too short" | `duration_too_short`, "duration threshold violation" |
| The choice's label, in the language set under Settings › Form | The choice's code |
| "Refresh", "Updated 12 min ago" | "Run ETL", "sync job" |
| "3 submissions could not be checked. We'll try again at 14:00." | "An error occurred" |
| "Not checked yet: needs at least 30 answers." | An empty box, or 0 |
| "Worth a look", "flagged" | "Bad", "fraud", "failed enumerator" |

- Count names come from [`glossary.ts`](../frontend/utils/glossary.ts), word for word. Check names come from [`issueNames.ts`](../frontend/utils/issueNames.ts), and for checks adopted from the form from [`check_names.py`](../backend/services/check_names.py): one plain name for a check everywhere, never a code. "Outlier" is plain enough: not "Number far from the rest". (Decided 2027-01-02)
- One problem gives one finding. When two checks find the same thing, keep the one the person wrote or already knows, and never drop a finding that says something more. (Decided 2027-01-02)
- Add a sentence only if it helps the reader decide, act or trust the result. Under "No submissions yet", don't add "They come in from Kobo by themselves, in a few minutes". Say it once: a title, a hint and a button don't repeat each other. (Paul's review, 2026-12-29)
- Name the thing. No "it", "they" or "its" for a form, a check or a submission: "good answers the form refuses", not "good answers it refuses". (Paul's review, 2026-12-29)
- Cut words the sentence works without: "runs simulated interviews", not "runs simulated interviews through it". (Paul's review, 2026-12-29)
- Sentence case. A button starts with a verb. No exclamation marks, no "please", no "successfully".
- An error says what happened, whether anything was lost, and what to do next.
- Say when AI did something: "AI review", "translated by AI". Never dress it up as certain.
- Before data goes to another company, name the company and what is sent.
- Findings describe the interview, not the person.
- Simulated interviews, respondents and submissions are called "simulated" or "sample", never "made-up" or "fake", with no count of them in introductions. Say once that AI writes the respondents. **Decided** (2026-12-27 and 12-28).

## The website

**Decided** (2026-12-26 to 12-30).
- What it promises, in order: speed (straight to analysis once fieldwork ends), quality, control over AI, transparency, an easy start. Headings say the benefit.
- Leading with AI is right, shown as reasonable: a layer on top of the checks, with a person deciding.
- The form test is a main way in. "Test your form" opens the test itself in the app, with no page in between. A separate page, `/test-xlsform/`, explains what the test checks, for people who come from a search engine (2026-12-30).
- On the home page, say "our AI providers" without naming them. The privacy notice names them.
- Don't ask for the Kobo API key upfront.

## Works for everyone, on the hardware they have

What a new or changed screen must meet. Some older ones don't yet, so fix what you touch. **Decided** (2026-12-26).
- Every action works from the keyboard, focus is visible, and tab order follows reading order.
- Controls have names; changes are announced (`role="status"`, or `alert` for errors).
- Text contrast is at least 4.5:1 in both themes.
- Usable at 200% zoom, on a small laptop and on a tablet.
- On a phone, nobody is blocked. Signing in, reviewing, progress, call sheets and notifications work well at 375 px; settings and check building can say "best on a computer".
- **Getting around on a phone.** **Decided** (2027-01-02). A bar along the bottom: Review, Progress, Quality and Team one tap away, Form and Settings under More. The survey's name, at the top, switches survey. No sidebar. A wide table becomes a list (`usePhone`).
- On a slow connection, show the page first and fill it in. Load long lists in parts, and keep what's on screen while refreshing.

## Working on a design

1. **Sketch before building** anything that adds a page, moves a feature or changes the review loop. Show two or three options with one recommended, and let Paul choose. A small fix goes straight to code.
2. **Walk the whole path**: how someone finds it, first use with nothing set up, normal use, too little data, failure, a viewer's version, coming back tomorrow.
3. **Look at it running**, with the sample survey, in light and dark, wide and at 375 px. A passing test says nothing about layout.
4. **Put before and after screenshots** in the pull request.

Past work to build on: the [2026 review](ui-ux-review/REPORT.md) and its [wireframes](ui-ux-review/wireframes). W6 replaces W2.
