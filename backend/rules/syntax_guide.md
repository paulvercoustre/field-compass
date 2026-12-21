# Writing Field Compass checks

A check is a **formula that describes a problem**. When it is true for a submission, the submission is flagged and reviewers see the check's message. This is the opposite of a Kobo `constraint`, which describes a valid answer.

Formulas use the XLSForm expression language, as in a Kobo `relevant`:

```
${sampling_category} = 'processor' and not(selected(${activities}, 'distil'))
```

## Questions and values

- `${question_name}`: the answer to a question. Use the question's `name` from the form, not its label.
- `'text'`: a choice code or text, in single or double quotes. Choice codes are the `name` column of the choices sheet (`'dont_know'`, not `'Don't know'`).
- Numbers: `5`, `1.5`, `-3`.

## Operators

| | |
|---|---|
| Comparison | `=` `!=` `<` `<=` `>` `>=` (one comparison at a time: `a < b and b < c`) |
| Logic | `and` `or` `not(...)`, with brackets to group: `${a} = 'x' and (${b} > 0 or ${c} > 0)` |
| Arithmetic | `+` `-` `*` `div` `mod` (`/` also works) |

## Functions

| Function | Meaning |
|---|---|
| `selected(${q}, 'code')` | the option was ticked (select_one or select_multiple) |
| `count-selected(${q})` | how many options were ticked |
| `if(cond, a, b)` | `a` when `cond` holds, otherwise `b` |
| `coalesce(${q}, 0)` | the answer, or `0` when there is none |
| `number()` `int()` `round(x, digits)` `abs()` | numbers |
| `min(a, b, …)` `max(a, b, …)` | smallest and largest |
| `string-length()` `contains(a, b)` `starts-with(a, b)` `ends-with(a, b)` `regex(${q}, 'pattern')` | text |
| `today()` `date('2026-01-31')` | dates; date answers compare as dates, and `today() - ${d}` is a number of days |
| `dont-know(${q})` | the answer is a don't-know code set in the survey's settings (e.g. -99, `dont_know`, or `ne sait pas` typed in a text question) |
| `is-blank(${q})` | the question was shown (by its skip logic) and left empty |

## Answers nobody gave

A check **never fires on a question that wasn't asked, was left blank or was answered don't know**. Anything that needs such an answer (a comparison, a sum, `selected()`) is *unknown*, and unknown is not a flag:

- `${a} > 5 or ${b} > 5` still flags on `b` when `a` was skipped.
- `not(...)` of something unknown stays unknown.
- Use `coalesce(${q}, 0)` to count a missing number as 0.
- To look at the missing answer itself, ask for it: `${q} = ''` (no answer), `is-blank(${q})` or `dont-know(${q})`.

Don't add `${q} != -99` guards: don't-know codes are already excluded.

## select_multiple questions

Answers are the ticked codes separated by spaces. Use `selected(${q}, 'code')` to test one option. `${q} = 'code'` is only true when that option is the **only** one ticked. That is right for an exclusive option such as `'none'`, and wrong otherwise.

## Repeats

- **Once per entry.** To check each entry of a repeat, set the check's repeat (`roster_name`) to the repeat's name. Then `${age}` is that entry's answer, and questions outside the repeat read as usual. Each flagged entry is its own flag, labelled "Entry 2: …".
- **Across all entries.** From outside the repeat, read every entry with `sum(${q})`, `count(${q})`, `min(${q})` or `max(${q})`. `count(${repeat_name})` is the number of entries.

## Messages

The message is what a reviewer reads. It can show the answers and the numbers the check compared:

- `${q}` shows an answer, by its label when it is a choice: "Sool", not `SO14`.
- `{formula}` shows a computed value.

```
Sales add up to {${sold_kg} * ${price}} AFN but revenue is ${revenue} AFN
```

## Good checks

Good checks are about **consistency between answers**. Single-question range checks belong in the form's constraints. Typical checks:

- **Routing and roles**: the sampling category agrees with what the respondent says they do.
  - `${sampling_category} = 'trader' and not(selected(${activities}, 'trade'))`
- **Contradictions**: a "yes" here and a "none" there.
  - `${equipment_invested} = 'yes' and ${assets_main} = 'none'`
- **Ordering**: one price or quantity must exceed another.
  - `${price_first_grade} < ${price_second_grade}`
- **Reconciliation**: quantities × prices against a reported total, with a tolerance.
  - `${sold_kg} * ${price} > 1.5 * ${revenue}`
- **Ratios**: per-unit values outside what's plausible.
  - `${harvest_kg} div ${area} > 2000`
- **Protocol**: interview rules.
  - `${enumerator_gender} = 'male' and ${respondent_gender} = 'female'`

Use tolerances (`1.5 *`, `3 *`) for reported figures: respondents round. One check per problem, named for the problem, with a message that says what to verify with the respondent.
