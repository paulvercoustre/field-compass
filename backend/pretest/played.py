"""
Interviews with people an AI plays: the answers it wrote for each go through
the form, and what the form refused, never asked or flagged comes back.

What the form did with an answer is not yet a problem with the form: whoever
plays someone also skips questions, adds "none" to a list, or answers for a
person the survey isn't about. Field Compass's own AI is asked about each clash
(``pretest/writer.py``), and only what it stands by is reported. An assistant
that plays people itself gets every clash, and judges for itself.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from linter.dk import classify_choice
from pretest.interview import Form, Item, Walk
from pretest.report import Pretest
from pretest.respondents import Played
from services.survey_config import built_in_check_of

MAX_PEOPLE = 25
_MAX_OPTIONS = 30
_MAX_EXAMPLES = 3

REFUSED = "answer_refused"
NOT_AN_OPTION = "not_an_option"
NO_OPTIONS = "no_options"
NOT_ANSWERED = "required_not_answered"
NEVER_ASKED = "never_asked"
NOT_IN_FORM = "no_such_question"
FLAGGED = "flagged_by_check"
_ORDER = (REFUSED, NO_OPTIONS, FLAGGED, NEVER_ASKED, NOT_ANSWERED, NOT_AN_OPTION, NOT_IN_FORM)


# Built-in checks on what a made-up interview doesn't have: when it took place,
# who did it, and a place in the sample.
_ABOUT_FIELDWORK = frozenset(
    {
        "date_out_of_range",
        "interview_on_weekend",
        "interview_out_of_office_hours",
        "duration_too_short",
        "duration_too_long",
        "sampling",
    }
)


_ABOUT_RESPONDENTS = frozenset({"dk_percentage_high", "empty_percentage_high"})


@dataclass(frozen=True)
class Reason:
    """Why a clash with the form is the form's fault, and what to change."""

    why: str
    fix: str = ""


@dataclass
class Person:
    """
    Someone to interview: who they are, and their answers by question name.
    ``stands``: the clashes with the form that were looked into and are its
    fault, by (kind, question). None when nobody looked into them.
    """

    who: str
    answers: Mapping[str, Any]
    stands: Mapping[tuple[str, str], Reason] | None = None


@dataclass(frozen=True)
class Clash:
    """Something a person would answer, and what the form did instead of taking it."""

    kind: str
    name: str
    details: str
    answer: str | None = None


@dataclass
class _Problem:
    kind: str
    subject: str  # the question's name, or the check's
    details: str
    label: str | None = None
    why: str | None = None
    fix: str | None = None
    people: list[str] = field(default_factory=list)
    examples: list[str] = field(default_factory=list)


def play(pretest: Pretest, people: Sequence[Person]) -> dict[str, Any]:
    problems: dict[tuple[str, str], _Problem] = {}
    interviews = []
    for person in people:
        played = Played(person.answers)
        walk = pretest.interviewer.run(played)
        found = [(c.kind, c.name, c.details, c.answer) for c in clashes(pretest.form, walk, played)]
        if person.stands is not None:
            # No choice left is a fact about the form, whoever ran into it.
            found = [f for f in found if f[0] == NO_OPTIONS or (f[0], f[1]) in person.stands]
        for kind, subject, details, example in [*found, *_flags(pretest, walk, person)]:
            problem = problems.setdefault((kind, subject), _Problem(kind, subject, details))
            reason = (person.stands or {}).get((kind, subject))
            if reason and problem.why is None:
                problem.why, problem.fix = reason.why, reason.fix or None
            if kind != FLAGGED and subject in pretest.form.items:
                problem.label = pretest.label(subject)
            if person.who not in problem.people:
                problem.people.append(person.who)
            if (
                example
                and example not in problem.examples
                and len(problem.examples) < _MAX_EXAMPLES
            ):
                problem.examples.append(example)
        interviews.append(
            {
                "who": person.who,
                "questions_asked": walk.asked,
                "answers": list(_transcript(pretest, walk.data)),
            }
        )
    if any(person.stands is not None for person in people):
        # Flagging someone is what a check is for. Flagging most people is not.
        for key, problem in list(problems.items()):
            if problem.kind == FLAGGED and len(problem.people) * 2 <= len(people):
                del problems[key]
    ordered = sorted(problems.values(), key=lambda p: (_ORDER.index(p.kind), -len(p.people)))
    return {
        "people": len(interviews),
        "problems": [
            {
                "kind": problem.kind,
                "subject": problem.subject,
                "label": problem.label,
                "details": problem.details,
                "why": problem.why,
                "fix": problem.fix,
                "count": len(problem.people),
                "people": problem.people,
                "examples": problem.examples,
            }
            for problem in ordered
        ],
        "interviews": interviews,
    }


def _transcript(pretest: Pretest, data: Mapping[str, Any]) -> Iterator[dict[str, str]]:
    """What the person answered, in words."""
    for key, value in data.items():
        if isinstance(value, list):
            for entry in value:
                yield from _transcript(pretest, entry)
            continue
        item = pretest.form.items[key.rsplit("/", 1)[-1]]
        if item.is_asked:
            yield {"question": pretest.label(item.name), "answer": _in_words(pretest, item, value)}


def _in_words(pretest: Pretest, item: Item, answer: str) -> str:
    if not item.choices:
        return answer
    labels = {choice.name: choice.label_for(pretest.language) for choice in item.choices}
    return ", ".join(labels.get(code, code) for code in answer.split())


def clashes(form: Form, walk: Walk, person: Played) -> Iterator[Clash]:
    """Where a person's answers and the form's rules didn't agree."""
    items = form.items
    explained = set(person.not_offered)
    for refusal in walk.refused:
        explained.add(refusal.name)
        if _mixes(items[refusal.name], refusal.answer):
            continue
        rule = items[refusal.name].question.constraint
        details = f"The constraint `{rule}` refused the answer."
        yield Clash(REFUSED, refusal.name, details, refusal.answer)
    for name, (answer, options) in person.not_offered.items():
        if not options:
            continue  # words where a number goes: nobody can type that in Kobo
        listed = ", ".join(options[:_MAX_OPTIONS]) + (", …" if len(options) > _MAX_OPTIONS else "")
        yield Clash(NOT_AN_OPTION, name, f"The options were: {listed}.", answer)
    for refusal in walk.no_options:
        explained.add(refusal.name)
        if any(value == "" for _, value in refusal.given):
            continue  # they left out the answer the list goes by
        rule = items[refusal.name].choice_filter
        given = ", ".join(f"{name} = {value}" for name, value in refusal.given)
        yield Clash(NO_OPTIONS, refusal.name, f"The choice filter `{rule}` left no options.", given)
    for name in dict.fromkeys(walk.blank):
        if name not in explained:
            yield Clash(
                NOT_ANSWERED,
                name,
                "The form requires an answer from someone who had none to give. The question "
                "may not apply to everyone.",
            )
    for name in person.names():
        if name not in items:
            yield Clash(NOT_IN_FORM, name, "Not in the form.")
        elif name not in walk.shown and items[name].is_asked:
            gates = " and ".join(f"`{gate}`" for gate in items[name].gates)
            yield Clash(
                NEVER_ASKED,
                name,
                f"Some respondents had an answer, but the form skipped the question: {gates}."
                if gates
                else "Some respondents had an answer, but the form didn't ask.",
            )


def _mixes(item: Item, answer: str) -> bool:
    """Whether an answer ticks "none" or "don't know" along with something else."""
    ticked = [choice for choice in item.choices if choice.name in answer.split()]
    return len(ticked) > 1 and any(classify_choice(choice) for choice in ticked)


def _flags(
    pretest: Pretest, walk: Walk, person: Person
) -> Iterator[tuple[str, str, str, str | None]]:
    names = {str(rule.rule_id): rule.rule_name for rule in pretest.rules}
    for issue in pretest.engine.run_checks(walk.data, "pretest"):
        built_in = built_in_check_of(issue.check)
        if built_in in _ABOUT_FIELDWORK or issue.check == "missing_enumerator":
            continue
        # Some of the AI's people are asked to be unsure of a lot, or to say little.
        if person.stands is not None and built_in in _ABOUT_RESPONDENTS:
            continue
        rule_id = str((issue.metadata or {}).get("rule_id"))
        yield FLAGGED, names.get(rule_id, issue.check), issue.message, None
