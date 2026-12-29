"""
Interviews with people an AI plays: the answers it wrote for each go through
the form, and what the form refused, never asked or flagged comes back.

The people are realistic, so a refusal here is usually the form's problem, and
a flag is often a check that would cry wolf in the field. Problems are counted
over everyone: one person's odd answer is noise, the same one for five is not.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pretest.interview import Item, Walk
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


@dataclass
class Person:
    """Someone to interview: who they are, and their answers by question name."""

    who: str
    answers: Mapping[str, Any]


@dataclass
class _Problem:
    kind: str
    subject: str  # the question's name, or the check's
    details: str
    label: str | None = None
    people: list[str] = field(default_factory=list)
    examples: list[str] = field(default_factory=list)


def play(pretest: Pretest, people: Sequence[Person]) -> dict[str, Any]:
    problems: dict[tuple[str, str], _Problem] = {}
    interviews = []
    for person in people:
        played = Played(person.answers)
        walk = pretest.interviewer.run(played)
        for kind, subject, details, example in _problems(pretest, walk, played):
            problem = problems.setdefault((kind, subject), _Problem(kind, subject, details))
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
    ordered = sorted(problems.values(), key=lambda p: (_ORDER.index(p.kind), -len(p.people)))
    return {
        "people": len(interviews),
        "problems": [
            {
                "kind": problem.kind,
                "subject": problem.subject,
                "label": problem.label,
                "details": problem.details,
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


def _problems(
    pretest: Pretest, walk: Walk, person: Played
) -> Iterator[tuple[str, str, str, str | None]]:
    """(kind, question or check, details, an example)."""
    items = pretest.form.items
    explained = set(person.not_offered)
    for refusal in walk.refused:
        explained.add(refusal.name)
        rule = items[refusal.name].question.constraint
        yield REFUSED, refusal.name, f"The constraint `{rule}` refused the answer.", refusal.answer
    for name, (answer, options) in person.not_offered.items():
        listed = ", ".join(options[:_MAX_OPTIONS]) + (", …" if len(options) > _MAX_OPTIONS else "")
        details = f"The options were: {listed}." if options else "The answer must be a number."
        yield NOT_AN_OPTION, name, details, answer
    for refusal in walk.no_options:
        explained.add(refusal.name)
        rule = items[refusal.name].choice_filter
        given = ", ".join(f"{name} = {value or 'blank'}" for name, value in refusal.given)
        yield NO_OPTIONS, refusal.name, f"The choice filter `{rule}` left no options.", given
    for name in walk.blank:
        if name not in explained:
            yield (
                NOT_ANSWERED,
                name,
                "The form requires an answer from someone who had none to give. The question "
                "may not apply to everyone.",
                None,
            )
    for name in person.names():
        if name not in items:
            yield NOT_IN_FORM, name, "Not in the form.", None
        elif name not in walk.shown and items[name].is_asked:
            gates = " and ".join(f"`{gate}`" for gate in items[name].gates)
            yield (
                NEVER_ASKED,
                name,
                f"Some respondents had an answer, but the form skipped the question: {gates}."
                if gates
                else "Some respondents had an answer, but the form didn't ask.",
                None,
            )
    names = {str(rule.rule_id): rule.rule_name for rule in pretest.rules}
    for issue in pretest.engine.run_checks(walk.data, "pretest"):
        if built_in_check_of(issue.check) in _ABOUT_FIELDWORK:
            continue
        if issue.check == "missing_enumerator":
            continue
        rule_id = str((issue.metadata or {}).get("rule_id"))
        yield FLAGGED, names.get(rule_id, issue.check), issue.message, None
