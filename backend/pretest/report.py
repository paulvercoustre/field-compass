"""
Pre-testing a survey: many made-up interviews through its form, and what they
found about its skip logic, constraints and quality checks.

A question or a check that no ordinary interview reaches is searched for: short
interviews that ask only what decides it, with the values its logic names. What
the search doesn't find is reported as "never, in the tries made", not as
impossible.

The same made-up interviews every time (``SEED``), so a fixed form shows as a
fixed form.
"""

from __future__ import annotations

import copy
import random
import re
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from database.models import SurveyConfig, ValidationRule
from etl.dk_utils import dk_numeric_codes, dk_string_tokens, dk_text_answers
from etl.hfc_engine import HFCEngine
from forms.answers import find_answer
from forms.schema import FormSchema
from linter.form_source import SurveyForm
from linter.models import survey_label_language
from linter.questions import headline_label
from pretest.expressions import names_read
from pretest.interview import Form, Interviewer, Refusal, Walk
from pretest.respondents import MadeUp
from rules.formula import is_formula_rule
from services.survey_config import built_in_checks

SEED = 2026
INTERVIEWS = 60
TRIES = 200
SECONDS = 12.0
# A check that flags every interview, once this many could be judged.
_ALWAYS_FROM = 10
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
        self.interviewer = Interviewer(self.form, self.today)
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
                fixed=fixed,
                blanks=blanks,
                skip_required=not enforce,
            )
            walk = self.interviewer.run(who, only=only, enforce=enforce)
            if goal(walk):
                return walk
        return None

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
            found = self._search([name], lambda walk, name=name: name in walk.shown)
            if found is not None:
                walks.append(found)
                shown |= found.shown
                self._note_ways(found)
            elif self.clock.ran_out:
                break
            else:
                never.append(name)
        report.questions_reached = len(shown.intersection(asked))
        report.findings += self._never_shown(never)
        report.findings += self._always_shown(asked, shown, walks)
        report.findings += self._stuck(walks)
        report.findings += self._empty_lists(walks)
        report.checks = [*self._built_in(walks), *self._custom(walks)]
        report.not_tested = self.untested()
        report.findings.sort(key=lambda finding: _ORDER[finding.severity])
        report.complete = not self.clock.ran_out
        return report

    def label(self, name: str) -> str:
        item = self.form.items.get(name)
        return f"“{headline_label(item.question, self.language)}”" if item else f"“{name}”"

    def _never_shown(self, never: list[str]) -> list[Finding]:
        """One finding per condition: a group nobody reaches is one problem, not twenty."""
        by_gates: dict[tuple[str, ...], list[str]] = {}
        unknown = {name for name, _ in self.interviewer.unreadable}
        for name in never:
            item = self.form.items[name]
            if name in unknown:
                continue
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
                f" {_count(following, 'more question')} can't be reached because of it."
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
                    f"No interview met the condition {' and '.join(f'`{g}`' for g in gates)}, "
                    f"in {TRIES} tries aimed at it with the values it names.{more}",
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
            if (name, "skip logic") in self.interviewer.unreadable:
                continue
            if self._search([name], lambda walk, name=name: name in walk.skipped) is not None:
                continue
            if self.clock.ran_out:
                break
            findings.append(
                Finding(
                    "always_shown",
                    WARNING,
                    f"{self.label(name)} is never skipped",
                    f"Its condition `{own}` was true every time, in {TRIES} tries aimed at making "
                    "it false. Check that it tests what you meant.",
                    [name],
                )
            )
        return findings

    def _given(self, refusal: Refusal) -> str:
        given = [f"`{name}` = {value or 'blank'}" for name, value in refusal.given]
        return f" with {', '.join(given)}" if given else ""

    def _stuck(self, walks: list[Walk]) -> list[Finding]:
        refusals: dict[str, list[Refusal]] = {}
        accepted: set[str] = set()
        for walk in walks:
            accepted.update(walk.values)
            for refusal in walk.refused:
                refusals.setdefault(refusal.name, []).append(refusal)
        findings = []
        for name, found in refusals.items():
            item = self.form.items[name]
            if (name, "constraint") in self.interviewer.unreadable:
                continue
            rule = f"`{item.question.constraint}`"
            kind = item.question.type
            if name not in accepted and kind != "text":
                findings.append(
                    Finding(
                        "refuses_all",
                        ERROR if item.question.required else WARNING,
                        f"{self.label(name)} refused every answer",
                        f"Its constraint {rule} accepted none of the answers tried."
                        + (
                            " The question is required, so the interview stops there."
                            if item.question.required
                            else ""
                        ),
                        [name],
                    )
                )
            elif name in accepted and kind != "text" and found[0].given:
                findings.append(
                    Finding(
                        "sometimes_refuses_all",
                        WARNING,
                        f"{self.label(name)} can leave the interview stuck",
                        f"Its constraint {rule} accepted none of the answers tried"
                        f"{self._given(found[0])}. Check that those earlier answers should be "
                        "allowed together.",
                        [name],
                    )
                )
        return findings

    def _empty_lists(self, walks: list[Walk]) -> list[Finding]:
        findings, seen = [], set()
        for walk in walks:
            for refusal in walk.no_options:
                if refusal.name in seen:
                    continue
                # A blank it filters on is a blank question's doing, not the list's.
                if any(value == "" for _, value in refusal.given):
                    continue
                seen.add(refusal.name)
                item = self.form.items[refusal.name]
                findings.append(
                    Finding(
                        "no_options",
                        ERROR if item.question.required else WARNING,
                        f"{self.label(refusal.name)} can have no options to choose from",
                        f"Its choice filter `{item.choice_filter}` leaves nothing on the list"
                        f"{self._given(refusal)}.",
                        [refusal.name],
                    )
                )
        return findings

    def untested(self) -> list[dict[str, str]]:
        listed = [
            {
                "question": name,
                "what": what,
                "why": f"Uses something the pre-test can't work out: `{expression}`",
            }
            for (name, what), expression in self.interviewer.unreadable.items()
        ]
        for name, item in self.form.items.items():
            if item.question.type.endswith("_from_file"):
                listed.append(
                    {"question": name, "what": "options", "why": "Its options are in a file"}
                )
        return listed

    # --- quality checks ---------------------------------------------------

    def _custom(self, walks: list[Walk]) -> list[CheckResult]:
        return [self._custom_check(rule, walks) for rule in self.rules]

    def _custom_check(self, rule: ValidationRule, walks: list[Walk]) -> CheckResult:
        def result(status: str, details: str, example: dict[str, Any] | None = None) -> CheckResult:
            return CheckResult(rule.rule_name, False, status, details, example)

        check = self._runnable(rule)
        if check is None:
            return result(BROKEN, "Its formula can't be read.")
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
            if judged >= _ALWAYS_FROM and flagged == judged:
                return result(
                    ALWAYS,
                    f"It flagged all {judged} times it could be judged. A check describes the "
                    "problem, not the valid answer: its formula may be the wrong way round.",
                    example,
                )
            return result(FIRES, "It flags the problem it describes.", example)
        return self._hunt(check, result)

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

        def flags(walk: Walk) -> bool:
            nonlocal could_judge
            tried = check.run(walk.data)
            could_judge = could_judge or tried.judged > 0
            return tried.flagged > 0

        for enforce in (True, False):
            found = self._search(
                check.names, flags, extra=[check.logic], enforce=enforce, blanks=0.2
            )
            if found is not None:
                example = check.run(found.data).example
                if enforce:
                    return result(FIRES, "It flags the problem it describes.", example)
                return result(
                    PREVENTED, "The form already refuses the answers it looks for.", example
                )
        if self.clock.ran_out:
            return result(NOT_TESTED, "The pre-test ran out of time.")
        if self.logic_missing and _LOOKS_FOR_BLANKS.search(check.logic):
            return result(NOT_TESTED, "It needs the form's skip logic, which couldn't be read.")
        if not could_judge:
            return result(
                NEVER,
                "It could never be judged: the answers it needs were never given in the same "
                "interview. Check the skip logic of the questions it reads.",
            )
        return result(
            NEVER,
            f"No simulated answers made it flag, in {TRIES} tries aimed at it. Check its formula.",
        )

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
                    key, True, BROKEN, "The survey's settings don't say which question it reads."
                )
            if self.schema.get(name) is None:
                return CheckResult(
                    key, True, BROKEN, f"The form has no question `{name}`, which it reads."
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
            why = "It needs the form's skip logic, which couldn't be read."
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
            "It compares each answer with the others, so one test interview can't show it. It starts once 30 are in.",
        )
