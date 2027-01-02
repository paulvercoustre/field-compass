"""
Pre-testing a survey: many made-up interviews through its form, and what they
found about its skip logic, constraints and quality checks.

A question or a check that no ordinary interview reaches is searched for: short
interviews that ask only what decides it, with the values its logic names. What
the search doesn't find is a finding only when every answer that matters was
tried (``pretest/proof.py``). Otherwise it is listed as not tested: a sound form
called faulty costs more than a fault left to the pilot.

The same made-up interviews every time (``SEED``), so a fixed form shows as a
fixed form.
"""

from __future__ import annotations

import copy
import random
import re
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from database.models import SurveyConfig, ValidationRule
from etl.dk_utils import dk_numeric_codes, dk_string_tokens, dk_text_answers
from etl.hfc_engine import HFCEngine
from forms.answers import find_answer
from forms.schema import FormSchema
from linter.expressions import referenced_choice_equalities
from linter.form_source import SurveyForm
from linter.models import survey_label_language
from linter.questions import headline_label
from pretest.expressions import Unreadable, constants, holds, is_plain, names_read
from pretest.interview import Form, Interviewer, Item, Refusal, Walk
from pretest.proof import MAX_INTERVIEWS, Everything, around, why_not
from pretest.respondents import MadeUp
from rules.formula import is_formula_rule
from services.check_names import CheckNames
from services.survey_config import built_in_checks

SEED = 2026
INTERVIEWS = 60
TRIES = 200
SECONDS = 12.0
# A check that flags every interview, once this many could be judged.
_ALWAYS_FROM = 10
# Answers to one question looked into, when each leaves another with no options.
_MAX_EMPTY = 12
# A blank counts only where the question was shown: `is-blank()`, or `is_empty()` in older checks.
_LOOKS_FOR_BLANKS = re.compile(r"\bis[-_](?:blank|empty)\s*\(")

ERROR, WARNING, INFO = "error", "warning", "info"
_ORDER = {ERROR: 0, WARNING: 1, INFO: 2}

# What became of a quality check.
FIRES = "fires"
ALWAYS = "always"
PREVENTED = "prevented"
NEVER = "never"
BROKEN = "broken"
NOT_TESTED = "not_tested"


@dataclass(frozen=True)
class Finding:
    kind: str
    severity: str
    message: str
    details: str
    questions: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class CheckResult:
    name: str
    built_in: bool
    status: str
    details: str
    example: dict[str, Any] | None = None  # answers that make it flag


@dataclass
class Report:
    interviews: int = 0
    questions: int = 0
    questions_reached: int = 0
    shortest: int = 0  # questions asked
    longest: int = 0
    findings: list[Finding] = field(default_factory=list)
    checks: list[CheckResult] = field(default_factory=list)
    not_tested: list[dict[str, str]] = field(default_factory=list)
    complete: bool = True  # False when time ran out first
    form_logic_missing: bool = False

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class _Tried:
    """A check run on one interview: how often it could be judged, and flagged."""

    judged: int
    flagged: int
    example: dict[str, Any] | None


@dataclass(frozen=True)
class _Check:
    """A custom check, whichever way it is written."""

    names: tuple[str, ...]  # what it reads
    logic: str
    run: Callable[[dict[str, Any]], _Tried]


class _Clock:
    def __init__(self, seconds: float):
        self._end = time.monotonic() + seconds
        self.ran_out = False

    def left(self) -> bool:
        if time.monotonic() > self._end:
            self.ran_out = True
        return not self.ran_out


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def rules_of(db: Session, survey: SurveyConfig) -> list[ValidationRule]:
    return (
        db.query(ValidationRule)
        .filter(ValidationRule.survey_id == survey.survey_id)
        .order_by(ValidationRule.created_at, ValidationRule.rule_id)
        .all()
    )


def _day(text: str | None) -> date | None:
    try:
        return date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


class Pretest:
    def __init__(
        self,
        db: Session,
        survey: SurveyConfig,
        schema: FormSchema,
        *,
        logic_missing: bool = False,
        today: date | None = None,
        seconds: float = SECONDS,
        language: str | None = None,
    ):
        self.survey = survey
        self.config = survey.config_data or {}
        self.schema = schema
        self.form = Form(schema)
        self.today = today or date.today()
        self.logic_missing = logic_missing
        self.engine = HFCEngine(db, survey)
        # The stored copy may have no skip logic when this one, read from Kobo, does.
        self.engine.use_form(SurveyForm(schema, logic_missing))
        self.rules = [rule for rule in rules_of(db, survey) if rule.is_active]
        self.engine.use_rules(self.rules)
        # Outlier limits come from real submissions, which a pre-test never reads.
        self.engine.flag_outliers = False
        self.rng = random.Random(SEED)
        self.clock = _Clock(seconds)
        self.language = language or survey_label_language(self.config, schema.languages)
        self.interviewer = Interviewer(self.form, self.today, self.language)
        # Logic no interview got past, by question and what about it, that may be sound.
        self._unsettled: dict[tuple[str, str], str] = {}
        # Answers that led to each question, to start a search from.
        self._ways: dict[str, dict[str, str]] = {}

    # --- running interviews -------------------------------------------------

    def _note_ways(self, walk: Walk) -> None:
        for name in walk.shown:
            self._ways.setdefault(name, dict(walk.values))

    def _ordinary(self) -> list[Walk]:
        everything = self.form.mentions(self.form.items)
        walks = []
        for number in range(INTERVIEWS):
            if number >= 5 and not self.clock.left():
                break
            blanks = 0.0 if number % 2 else 0.15
            who = MadeUp(self.rng, self.today, mentions=everything, blanks=blanks)
            walks.append(self.interviewer.run(who))
            self._note_ways(walks[-1])
        return walks

    def _search(
        self,
        names: Iterable[str],
        goal: Callable[[Walk], bool],
        *,
        extra: Sequence[str] = (),
        enforce: bool = True,
        blanks: float = 0.0,
        given: Mapping[str, str] | None = None,
    ) -> Walk | None:
        """An interview that meets the goal, asking only what ``names`` depend on."""
        targets = list(names)
        only = self.form.closure(targets)
        mentions = self.form.mentions(only, extra)
        starts = [self._ways[name] for name in sorted(only) if name in self._ways]
        for number in range(TRIES):
            if not self.clock.left():
                return None
            fixed: dict[str, str] = {}
            if starts and number % 2:
                fixed = dict(self.rng.choice(starts))
                # Keep most of a way that got somewhere, and change the rest.
                for name in [n for n in fixed if self.rng.random() < 0.3]:
                    del fixed[name]
            who = MadeUp(
                self.rng,
                self.today,
                mentions=mentions,
                fixed=fixed | dict(given or {}),
                blanks=blanks,
                skip_required=not enforce,
                # A score is only reached when its parts are high, or low, together.
                high=self.rng.random() if number % 4 == 1 else None,
            )
            walk = self.interviewer.run(who, only=only, enforce=enforce)
            if goal(walk):
                return walk
        return None

    def _settle(
        self,
        names: Iterable[str],
        goal: Callable[[Walk], bool],
        *,
        extra: Sequence[str] = (),
        enforce: bool = True,
        blanks: float = 0.0,
    ) -> tuple[Walk | None, bool]:
        """
        An interview that meets the goal, and whether that is settled: found, or
        shown not to exist by trying every answer that matters.
        """
        targets = list(names)
        found = self._search(targets, goal, extra=extra, enforce=enforce, blanks=blanks)
        if found is not None:
            return found, True
        only = self.form.closure(targets)
        if self.clock.ran_out or self._unread(targets) or why_not(self.form, only, extra):
            return None, False
        everyone = Everything(self.form, self.today, only, extra, skip_required=not enforce)
        if everyone.misses_some(self.form, only):
            return None, False
        for _ in range(MAX_INTERVIEWS):
            if not self.clock.left():
                return None, False
            walk = self.interviewer.run(everyone, only=only, enforce=enforce)
            # One the form stops half-way gets nowhere.
            if not (walk.refused or walk.blank) and goal(walk):
                return walk, True
            if not everyone.next():
                return None, not self._unread(targets)
        return None, False

    def _unread(self, names: Iterable[str]) -> bool:
        """Whether anything these questions depend on could not be read, or known."""
        only = self.form.closure(names)
        return any(name in only for name, _ in self.interviewer.unreadable) or any(
            self.form.items[name].is_unknowable for name in only if name in self.form.items
        )

    # --- the form -------------------------------------------------------------

    def run(self) -> Report:
        report = Report(form_logic_missing=self.logic_missing)
        walks = self._ordinary()
        asked = [item.name for item in self.form.items.values() if item.is_asked]
        report.interviews = len(walks)
        report.questions = len(asked)
        report.shortest = min((walk.asked for walk in walks), default=0)
        report.longest = max((walk.asked for walk in walks), default=0)

        shown = {name for walk in walks for name in walk.shown}
        never: list[str] = []
        for name in asked:
            if name in shown:
                continue
            found, settled = self._settle([name], lambda walk, name=name: name in walk.shown)
            if found is not None:
                walks.append(found)
                shown |= found.shown
                self._note_ways(found)
            elif self.clock.ran_out:
                break
            elif settled:
                never.append(name)
            else:
                gates = " and ".join(f"`{gate}`" for gate in self.form.items[name].gates)
                self._unsettled[name, "skip logic"] = gates
        report.questions_reached = len(shown.intersection(asked))
        report.findings += self._never_shown(never)
        report.findings += self._always_shown(asked, shown, walks)
        report.findings += self._stuck(walks)
        report.findings += self._empty_lists(walks)
        report.findings = self._causes(report.findings)
        report.checks = [*self._built_in(walks), *self._custom(walks)]
        report.not_tested = self.untested()
        report.findings.sort(key=lambda finding: _ORDER[finding.severity])
        report.complete = not self.clock.ran_out
        return report

    def _causes(self, findings: list[Finding]) -> list[Finding]:
        """Without what only follows from a question that refuses every answer."""
        dead = {name for f in findings if f.kind == "refuses_all" for name in f.questions}
        return [
            finding
            for finding in findings
            if not any((self.form.closure([name]) - {name}) & dead for name in finding.questions)
        ]

    def label(self, name: str) -> str:
        item = self.form.items.get(name)
        return f"“{headline_label(item.question, self.language)}”" if item else f"“{name}”"

    def _never_shown(self, never: list[str]) -> list[Finding]:
        """One finding per condition: a group nobody reaches is one problem, not twenty."""
        by_gates: dict[tuple[str, ...], list[str]] = {}
        for name in never:
            item = self.form.items[name]
            waits_for = [
                other
                for gate in item.gates
                for other in names_read(gate)
                if other in never and other != name
            ]
            if not waits_for:  # else the question it waits for is the problem
                by_gates.setdefault(item.gates, []).append(name)
        findings = []
        for gates, names in by_gates.items():
            following = self._waiting_on(names, never)
            more = (
                f" {_count(following, 'more question')} can't be reached as a result."
                if following
                else ""
            )
            what = (
                f"{self.label(names[0])} is never shown"
                if len(names) == 1
                else f"{len(names)} questions are never shown"
            )
            findings.append(
                Finding(
                    "never_shown",
                    ERROR,
                    what,
                    (
                        f"The question appears only when {' and '.join(f'`{g}`' for g in gates)}. "
                        "No answers the form accepts meet this condition."
                        if gates
                        else "The repeat around the question never has an entry: check the "
                        "repeat's count."
                    )
                    + more,
                    names,
                )
            )
        return findings

    def _waiting_on(self, names: list[str], never: list[str]) -> int:
        blocked = set(names)
        for name in never:
            if any(o in blocked for g in self.form.items[name].gates for o in names_read(g)):
                blocked.add(name)
        return len(blocked) - len(names)

    def _always_shown(self, asked: list[str], shown: set[str], walks: list[Walk]) -> list[Finding]:
        skipped = {name for walk in walks for name in walk.skipped}
        findings = []
        for name in asked:
            own = self.form.items[name].question.relevant
            if not own or name not in shown or name in skipped or not names_read(own):
                continue
            # `count-selected(${crops}) > 0`: it only makes sure of an answer the form
            # already insists on. Harmless.
            if self._unread([name]) or not self._holds_for_no_one(own):
                continue
            found, settled = self._settle([name], lambda walk, name=name: name in walk.skipped)
            if self.clock.ran_out:
                break
            if found is not None or not settled:
                continue
            findings.append(
                Finding(
                    "always_shown",
                    WARNING,
                    f"{self.label(name)} is never skipped",
                    f"The condition `{own}` is true whatever people answer.{self._why_true(own)}",
                    [name],
                )
            )
        return findings

    def _holds_for_no_one(self, expression: str) -> bool:
        """Whether a condition is true before anything is answered."""
        try:
            return holds(expression, lambda name: "", today=self.today)
        except Unreadable:
            return False

    def _why_true(self, condition: str) -> str:
        """The answer a condition waits for and no one can give, when that is why."""
        for name, value in referenced_choice_equalities(condition):
            item = self.form.items.get(name.rsplit("/", 1)[-1])
            if item is None or not item.choices:
                continue
            if value not in {choice.name for choice in item.choices}:
                if value == "other" and item.question.or_other:
                    continue
                return f" `{value}` is not one of the options of `{item.name}`."
            if item.choice_filter is None:
                continue
            found, settled = self._settle(
                [item.name],
                lambda walk, name=item.name, value=value: (
                    value in walk.values.get(name, "").split()
                ),
                extra=[condition],
            )
            if found is None and settled:
                return (
                    f" `{value}` is never among the options offered for `{item.name}`, because of "
                    f"the choice filter `{item.choice_filter}`."
                )
        return ""

    def _given(self, refusal: Refusal) -> str:
        given = [f"`{name}` = {value or 'blank'}" for name, value in refusal.given]
        return f" with {', '.join(given)}" if given else ""

    def _stuck(self, walks: list[Walk]) -> list[Finding]:
        refusals: dict[str, list[tuple[Walk, Refusal]]] = {}
        accepted: set[str] = set()
        for walk in walks:
            accepted.update(walk.values)
            for refusal in walk.refused:
                refusals.setdefault(refusal.name, []).append((walk, refusal))
        findings = []
        for name, found in refusals.items():
            item = self.form.items[name]
            if self._unread([name]):
                continue
            rule = f"`{item.question.constraint}`"
            if name not in accepted:
                taken, settled = self._settle([name], lambda walk, name=name: name in walk.values)
                if not settled:
                    self._unsettled[name, "constraint"] = rule
                if taken is None and settled:
                    findings.append(
                        Finding(
                            "refuses_all",
                            ERROR if item.question.required else WARNING,
                            f"{self.label(name)} refuses every answer",
                            f"No answer meets the constraint {rule}."
                            + (
                                " The question is required, so the interview stops there."
                                if item.question.required
                                else ""
                            ),
                            [name],
                        )
                    )
                continue
            why = next((w for walk, r in found if (w := self._why_stuck(item, walk, r))), None)
            if why:
                findings.append(
                    Finding(
                        "sometimes_refuses_all",
                        WARNING,
                        f"{self.label(name)} can leave the interview stuck",
                        f"The constraint {rule} refuses every answer when {why}",
                        [name],
                    )
                )
        return findings

    def _why_stuck(self, item: Item, walk: Walk, refusal: Refusal) -> str | None:
        """
        The one earlier answer that makes a constraint refuse everything, and what
        to do. Several that don't add up are what a constraint is there to catch.
        """
        blank = [name for name, value in refusal.given if value == ""]
        given = [(name, value) for name, value in refusal.given if value != ""]
        if not refusal.given or len(given) > 1 or any(name in walk.blank for name in blank):
            return None
        if not self._refuses_whatever(item, dict(refusal.given)):
            return None
        if blank:
            listed = " and ".join(f"`{name}`" for name in blank)
            return (
                f"{listed} has no answer. Make {listed} required, or let the constraint pass "
                "when that answer is blank."
            )
        ((name, value),) = given
        earlier = self.form.items.get(name)
        if earlier is None or not item.question.required:
            return None
        if value.startswith("-") and not earlier.question.constraint:
            return None  # no one is -3 years old: the form check says the question takes any number
        return (
            f"`{name}` = {value}. Skip this question for that answer, or refuse that answer "
            f"to `{name}`."
        )

    def _refuses_whatever(self, item: Item, given: dict[str, str]) -> bool:
        """Whether a constraint refuses every answer, after these. False when that can't be told."""
        constraint, kind = item.question.constraint or "", item.question.type
        if not is_plain(constraint) or kind not in ("integer", "decimal", "range", "date"):
            return False
        named = [*constants(constraint), *(value for value in given.values() if value)]
        return not any(
            self._takes(constraint, answer, given) for answer in around(kind, named, self.today)
        )

    def _takes(self, constraint: str, answer: str, given: dict[str, str]) -> bool:
        try:
            return holds(
                constraint,
                lambda name: given.get(name.rsplit("/", 1)[-1], ""),
                today=self.today,
                current=answer,
            )
        except Unreadable:
            return True

    def _empty_lists(self, walks: list[Walk]) -> list[Finding]:
        """One finding per filter and what empties it, however many questions share it."""
        empty: dict[tuple[str, str, str], list[str]] = {}
        for walk in list(walks):
            for refusal in walk.no_options:
                # A blank it filters on is a blank question's doing, not the list's.
                if any(value == "" for _, value in refusal.given):
                    continue
                if any(refusal.name in names for names in empty.values()):
                    continue
                if self._unread([refusal.name]):
                    continue
                item = self.form.items[refusal.name]
                when, one = self._empties(item, refusal)
                severity = ERROR if one and item.question.required else WARNING
                key = (str(item.choice_filter), when, severity)
                empty.setdefault(key, []).append(refusal.name)
        findings = []
        for (choice_filter, when, severity), names in empty.items():
            what = (
                f"{self.label(names[0])} can have no options to choose from"
                if len(names) == 1
                else f"{len(names)} questions can have no options to choose from"
            )
            findings.append(
                Finding(
                    "no_options",
                    severity,
                    what,
                    f"The choice filter `{choice_filter}` leaves nothing on the list when {when}.",
                    names,
                )
            )
        return findings

    def _empties(self, item: Item, refusal: Refusal) -> tuple[str, bool]:
        """The answers that leave a list empty, and whether a single one is enough."""
        if len(refusal.given) > 1:
            return " and ".join(f"`{name}` is {value}" for name, value in refusal.given), False
        if not refusal.given:
            return "anyone is asked", True
        ((name, met),) = refusal.given
        parent = self.form.items.get(name)
        codes = [choice.name for choice in parent.choices] if parent else []
        if parent is None or parent.question.type != "select_one" or len(codes) > 60:
            return f"`{name}` is {met}", True
        values = [met]
        for code in dict.fromkeys(codes):
            if code == met or self.interviewer.options_given(item.name, {name: code}):
                continue
            if len(values) == _MAX_EMPTY:
                break
            # Not every answer leads to the question.
            if self._search(
                [item.name],
                lambda walk, code=code: any(
                    r.name == item.name and r.given == ((name, code),) for r in walk.no_options
                ),
                given={name: code},
            ):
                values.append(code)
        listed = values[0] if len(values) == 1 else f"{', '.join(values[:-1])} or {values[-1]}"
        return f"`{name}` is {listed}", True

    def untested(self) -> list[dict[str, str]]:
        listed = [
            {
                "question": name,
                "what": what,
                "why": f"Uses something the pre-test can't work out: `{expression}`",
            }
            for (name, what), expression in self.interviewer.unreadable.items()
        ]
        listed += [
            {
                "question": name,
                "what": what,
                "why": f"No simulated interview got past {logic}. That may still be possible.",
            }
            for (name, what), logic in self._unsettled.items()
            if (name, what) not in self.interviewer.unreadable
        ]
        for name, item in self.form.items.items():
            if item.question.type.endswith("_from_file"):
                listed.append(
                    {"question": name, "what": "options", "why": "The options are in a file"}
                )
        return listed

    # --- quality checks ---------------------------------------------------

    def _custom(self, walks: list[Walk]) -> list[CheckResult]:
        return [self._custom_check(rule, walks) for rule in self.rules]

    def _custom_check(self, rule: ValidationRule, walks: list[Walk]) -> CheckResult:
        def result(status: str, details: str, example: dict[str, Any] | None = None) -> CheckResult:
            return CheckResult(CheckNames(self.config).rule(rule), False, status, details, example)

        check = self._runnable(rule)
        if check is None:
            return result(BROKEN, "The formula can't be read.")
        known = {*self.form.items, *self.form.rosters}
        missing = [name for name in check.names if name not in known]
        if missing:
            listed = ", ".join(f"`{name}`" for name in missing)
            return result(BROKEN, f"The form has no question {listed}.")

        judged = flagged = 0
        example: dict[str, Any] | None = None
        for walk in walks[:INTERVIEWS]:
            tried = check.run(walk.data)
            judged += tried.judged
            flagged += tried.flagged
            example = example or tried.example
        if example is not None:
            # A clean interview it leaves alone shows it is the right way round, however rare.
            passed = settled = True
            if judged >= _ALWAYS_FROM and flagged == judged:
                passed, settled = self._leaves_some(check)
            if not settled:
                return result(
                    NOT_TESTED,
                    f"The check flagged all {judged} simulated answers, but some answers may "
                    "still pass. Try the check on a submission that is fine.",
                    example,
                )
            if not passed:
                return result(
                    ALWAYS,
                    f"The check flagged all {judged} simulated answers. A check describes the "
                    "problem, not the valid answer: the formula may be the wrong way round.",
                    example,
                )
            return result(FIRES, "The check flags the problem described.", example)
        return self._hunt(check, result)

    def _leaves_some(self, check: _Check) -> tuple[bool, bool]:
        """Whether the check lets any interview pass, and whether that is settled."""

        def passes(walk: Walk) -> bool:
            tried = check.run(walk.data)
            return tried.judged > 0 and tried.flagged == 0

        walk, settled = self._settle(check.names, passes, extra=[check.logic])
        return walk is not None, settled

    def _runnable(self, rule: ValidationRule) -> _Check | None:
        """The rule as the engine runs it: a formula, or an older Python-style expression."""
        data = rule.rule_data or {}
        if is_formula_rule(data):
            compiled = self.engine.compiled_check(rule)
            if compiled is None:
                return None

            def run_formula(answers: dict[str, Any]) -> _Tried:
                run = self.engine.run_formula_check(compiled, answers)
                example = run.hits[0].values if run.hits else None
                return _Tried(run.evaluated - run.unknown, len(run.hits), example)

            read = [*compiled.names, *([compiled.roster_name] if compiled.roster_name else [])]
            names = tuple(dict.fromkeys(name.rsplit("/", 1)[-1] for name in read))
            return _Check(names, compiled.formula.source, run_formula)

        involved = [str(name) for name in data.get("variables_involved") or []]
        expression = str(data.get("check_expression") or "")
        if not expression:
            return None

        def run_expression(answers: dict[str, Any]) -> _Tried:
            if not self.engine._evaluate_rule(data, answers, "pretest"):
                # Not flagged, or an answer it needs was missing: it doesn't say which.
                return _Tried(1, 0, None)
            return _Tried(1, 1, {name: find_answer(answers, name)[0] for name in involved})

        # Written without ${}: name its questions, for the values worth trying on them.
        logic = f"{' '.join(f'${{{name}}}' for name in involved)} {expression}"
        return _Check(tuple(name.rsplit("/", 1)[-1] for name in involved), logic, run_expression)

    def _hunt(self, check: _Check, result: Callable[..., CheckResult]) -> CheckResult:
        could_judge = False
        settled = False

        def flags(walk: Walk) -> bool:
            nonlocal could_judge
            tried = check.run(walk.data)
            could_judge = could_judge or tried.judged > 0
            return tried.flagged > 0

        for enforce in (True, False):
            found, settled = self._settle(
                check.names, flags, extra=[check.logic], enforce=enforce, blanks=0.2
            )
            if found is not None:
                example = check.run(found.data).example
                if enforce:
                    return result(FIRES, "The check flags the problem described.", example)
                return result(
                    PREVENTED, "The form already refuses the answers this check looks for.", example
                )
        if self.clock.ran_out:
            return result(NOT_TESTED, "The pre-test ran out of time.")
        if self.logic_missing and _LOOKS_FOR_BLANKS.search(check.logic):
            return result(
                NOT_TESTED, "The check needs the form's skip logic, which couldn't be read."
            )
        if not settled:
            return result(
                NOT_TESTED,
                "No simulated interview made the check flag. Real answers may still do so.",
            )
        if not could_judge:
            return result(
                NEVER,
                "No interview had all the answers this check needs. Check the skip logic of "
                "the questions in the formula.",
            )
        return result(NEVER, "No answers to this form can make the check flag. Review the formula.")

    def _built_in(self, walks: list[Walk]) -> list[CheckResult]:
        """Each built-in check that is on, given an interview with the problem it looks for."""
        if not walks:
            return []
        longest = max(walks[:INTERVIEWS], key=lambda walk: walk.asked)
        tests: dict[str, Callable[[dict[str, Any]], CheckResult]] = {
            "date_out_of_range": self._out_of_period,
            "interview_on_weekend": self._weekend,
            "interview_out_of_office_hours": self._office_hours,
            "duration_too_short": self._too_short,
            "duration_too_long": self._too_long,
            "dk_percentage_high": self._dont_knows,
            "empty_percentage_high": self._blanks,
        }
        results: list[CheckResult] = []
        for key, on in built_in_checks(self.config):
            if not on:
                continue
            if key == "outliers":
                results += [self._outlier(name) for name in self.engine.outlier_variables or []]
            elif key in tests:
                results.append(tests[key](copy.deepcopy(longest.data)))
            else:
                why = {
                    "sampling": "Simulated answers can't stand in for your sampling frame.",
                    "ai_review": "The AI review reads real answers.",
                }
                results.append(CheckResult(key, True, NOT_TESTED, why.get(key, "")))
        return results

    def _planted(self, key: str, data: dict[str, Any], needs: Sequence[str | None]) -> CheckResult:
        """The engine's own verdict on an interview with the problem planted in it."""
        for name in needs:
            if not name:
                return CheckResult(
                    key, True, BROKEN, "The survey's settings don't say which question to check."
                )
            if self.schema.get(name) is None:
                return CheckResult(
                    key, True, BROKEN, f"The form has no question `{name}`, which this check needs."
                )
        issues = self.engine.run_checks(data, "pretest")
        found = next((issue for issue in issues if issue.check == key), None)
        if found is not None:
            return CheckResult(key, True, FIRES, found.message)
        return CheckResult(key, True, NEVER, "An interview with this problem was not flagged.")

    def _put(self, data: dict[str, Any], name: str | None, value: str) -> dict[str, Any]:
        _, key = find_answer(data, name)
        if name:
            data[key or name] = value
        return data

    def _dated(self, key: str, data: dict[str, Any], day: date) -> CheckResult:
        name = self.engine.date_interview_field
        value, _ = find_answer(data, name)
        # A `start` time read for its date keeps its time of day.
        self._put(data, name, day.isoformat() + str(value or "")[10:])
        return self._planted(key, data, [name])

    def _out_of_period(self, data: dict[str, Any]) -> CheckResult:
        key = "date_out_of_range"
        if start := _day(self.engine.data_collection_start_date):
            return self._dated(key, data, start - timedelta(days=1))
        if end := _day(self.engine.data_collection_end_date):
            return self._dated(key, data, end + timedelta(days=1))
        return CheckResult(key, True, BROKEN, "The survey has no collection dates to compare with.")

    def _weekend(self, data: dict[str, Any]) -> CheckResult:
        key, off = "interview_on_weekend", self.engine.weekend_days or []
        days = [self.today + timedelta(days=number) for number in range(7)]
        day = next((day for day in days if day.weekday() in off), None)
        if day is None:
            return CheckResult(key, True, BROKEN, "No day is set as a weekend day.")
        return self._dated(key, data, day)

    def _office_hours(self, data: dict[str, Any]) -> CheckResult:
        key, name = "interview_out_of_office_hours", self.engine.start_time_field
        opens = self.engine.office_hours_start or ""
        closes = self.engine.office_hours_end or ""
        clock = next((c for c in ("03:00", "23:30", "12:00") if not opens <= c <= closes), None)
        if clock is None:
            return CheckResult(key, True, BROKEN, "The office hours cover the whole day.")
        self._put(data, name, f"{self.today.isoformat()}T{clock}:00.000+00:00")
        return self._planted(key, data, [name])

    def _lasting(self, key: str, data: dict[str, Any], minutes: float) -> CheckResult:
        engine = self.engine
        start = datetime.fromisoformat(f"{self.today.isoformat()}T10:00:00+00:00")
        self._put(data, engine.start_time_field, start.isoformat())
        self._put(data, engine.end_time_field, (start + timedelta(minutes=minutes)).isoformat())
        return self._planted(key, data, [engine.start_time_field, engine.end_time_field])

    def _too_short(self, data: dict[str, Any]) -> CheckResult:
        limit = self.engine.min_survey_duration_minutes or 0
        return self._lasting("duration_too_short", data, limit / 2)

    def _too_long(self, data: dict[str, Any]) -> CheckResult:
        limit = self.engine.max_survey_duration_minutes or 0
        return self._lasting("duration_too_long", data, limit + 30)

    def _dont_knows(self, data: dict[str, Any]) -> CheckResult:
        """Every question that takes a don't-know answer, answered with it."""
        special = self.config.get("special_values") or {}
        numbers = [str(code) for code in dk_numeric_codes(special)]
        codes = [*sorted(dk_string_tokens(special)), *numbers]
        planted: dict[str, str] = {}  # by key in a submission
        for item in self.form.items.values():
            if item.choices:
                code = next((c.name for c in item.choices if c.name.strip().lower() in codes), None)
            else:
                takes = {
                    "integer": numbers,
                    "decimal": numbers,
                    "text": [*codes, *sorted(dk_text_answers(special))],
                }
                tries = takes.get(item.question.type, [])
                code = next((c for c in tries if self.interviewer.accepts(item.name, c)), None)
            if code is not None:
                planted[item.key] = code

        def plant(answers: dict[str, Any]) -> None:
            for key, value in answers.items():
                if isinstance(value, list):  # a repeat's entries
                    for entry in value:
                        plant(entry)
                elif key in planted:
                    answers[key] = planted[key]

        plant(data)
        result = self._planted("dk_percentage_high", data, [])
        if result.status == NEVER:
            return CheckResult(
                result.name,
                True,
                NEVER,
                "Too few questions take a “don't know” answer to pass the limit of "
                f"{self.engine.dk_percentage_threshold:g}%, even when all of them get one.",
            )
        return result

    def _blanks(self, data: dict[str, Any]) -> CheckResult:
        if self.logic_missing:
            why = "The check needs the form's skip logic, which couldn't be read."
            return CheckResult("empty_percentage_high", True, NOT_TESTED, why)
        for item in self.form.items.values():
            if item.is_asked and not item.question.required:
                data.pop(item.key, None)
        result = self._planted("empty_percentage_high", data, [])
        if result.status == NEVER:
            return CheckResult(
                result.name,
                True,
                PREVENTED,
                "Too few questions are optional to pass the limit of "
                f"{self.engine.empty_percentage_threshold:g}%.",
            )
        return result

    def _outlier(self, name: str) -> CheckResult:
        title = f"outlier_{name}"
        if self.schema.get(name) is None:
            return CheckResult(title, True, BROKEN, f"The form has no question `{name}`.")
        return CheckResult(
            title,
            True,
            NOT_TESTED,
            "Outliers need at least 30 answers to compare.",
        )
