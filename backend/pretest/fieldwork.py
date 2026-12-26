"""
A survey's data collection, made up: about a hundred interviews by a few
enumerators over two and a half weeks, for a test copy of the survey
(``services/test_copies.py``).

Unlike a pre-test's other interviews, which hunt for what the form gets wrong,
these are meant to look like fieldwork. When Field Compass's AI wrote people
(``pretest/writer.py``), each interview starts from one of them, so its answers
agree with one another, and varies what can vary. Without them the answers fit
each question, and nothing more.

An enumerator can't send an interview the form refuses, so where the form
refuses an answer they type another. What it refused is for the pre-test's
report. Two problems are planted, the kind a field team makes: one enumerator
rushes, and two large numbers get extra zeros.
"""

from __future__ import annotations

import random
import re
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from forms.schema import Choice, FormSchema
from linter.dk import DONT_KNOW, NONE, NOT_APPLICABLE, REFUSED, classify_choice
from pretest.expressions import Unreadable, constants, holds, names_read
from pretest.interview import Asked, Form, Interviewer, Item, Roster, TooLong, Walk, Where
from pretest.played import Person
from pretest.respondents import MadeUp, Played
from services.survey_config import (
    get_core_identifier,
    get_frame_data,
    get_global_parameters,
    get_quality_checks,
    get_sampling_cols,
)

INTERVIEWS = 100
ENUMERATORS = 6
DAYS = 12
SEED = 2026
# One of them hurries through a good part of theirs.
_RUSHES = 2
_RUSHED = 7  # few enough that the check for it still looks worth having
# Tries at an interview the form can't be got through, before it is left incomplete.
_TRIES = 3
SECONDS = 30.0
# The first people written are the ordinary ones: they come up most.
_ORDINARY, _ORDINARY_WEIGHT = 3, 4
# A question that decides whether this much of the form is asked is a way in, such as consent.
_WAY_IN = 0.3
_WAYS_IN = 0.96

_NUMERIC = frozenset({"integer", "decimal", "range"})
_MEDIA = frozenset({"image", "photo", "audio", "video", "file"})
_AGE = re.compile(r"(?:^|[^a-z])(?:age|âge|edad|idade)(?:$|[^a-z])", re.I)
_MONEY = re.compile(
    r"income|price|cost|amount|expen|spen[dt]|salary|wage|debt|loan|revenu|prix|dépense|depense"
    r"|montant|salaire|dette|ingreso|precio|costo|gasto|monto|deuda",
    re.I,
)
_RARE = {DONT_KNOW: 0.04, REFUSED: 0.03, NOT_APPLICABLE: 0.04, NONE: 0.3}


@dataclass
class Visit:
    """Who interviews, when, and for how long."""

    enumerator: int
    start: datetime
    minutes: float

    @property
    def end(self) -> datetime:
        return self.start + timedelta(minutes=self.minutes)


@dataclass
class Made:
    """An interview, keyed as Kobo keys a submission."""

    visit: Visit
    data: dict[str, Any] = field(default_factory=dict)


class _Household(MadeUp):
    """
    Someone interviewed in the field. ``person``: who they are, when the AI
    wrote them. ``words``: other answers to the open questions, by name.
    """

    def __init__(
        self,
        rng: random.Random,
        today: date,
        survey: Fieldwork,
        person: Person | None,
        fixed: Mapping[str, str],
    ):
        super().__init__(rng, today, fixed=fixed)
        self.survey = survey
        # The first count they give is usually the household; the next ones are often part of it.
        self.counted: int | None = None
        self.played = Played(person.answers) if person else None

    def entries(self, roster: Roster, where: Where) -> int:
        given = self.played.entries(roster, where) if self.played else 0
        return given or self.rng.choice((1, 2, 2, 3))

    def answers(self, asked: Asked) -> Iterable[str]:
        item, rng = asked.item, self.rng
        if item.name in self.fixed:
            yield from super().answers(asked)
            return
        required = item.question.required
        kind = item.question.type
        if kind in _MEDIA and not required:
            return  # there is no file to show
        given = next(iter(self.played.answers(asked)), None) if self.played else None
        if given is not None:
            yield self._varied(asked, given)
            yield given
        elif not required and rng.random() < (0.9 if self.played else 0.06):
            return
        yield from self._likely(asked)
        yield from self._candidates(asked)

    def _varied(self, asked: Asked, given: str) -> str:
        """Their answer, or one like it: a hundred interviews come from a dozen people."""
        item, rng = asked.item, self.rng
        kind = item.question.type
        if item.choices:
            # An answer the form's logic reads holds others up: it stays.
            if kind == "select_one" and item.name not in self.survey.read and rng.random() < 0.25:
                return self._choice(item, asked.options)
            return given
        if kind in _NUMERIC:
            number = float(given)
            # Small numbers count people and things, and agree with one another.
            if number < 20 or item.name in self.survey.read:
                return given
            if _is_age(item):
                return str(int(number) + rng.randint(-3, 3))
            step = _step(given)
            moved = round(number * rng.uniform(0.75, 1.3) / step) * step
            return str(int(moved)) if float(moved).is_integer() else f"{moved:.2f}"
        words = self.survey.words.get(item.name)
        if words and kind == "text":
            return self.survey.next_words(item.name, words)
        return given

    def _likely(self, asked: Asked) -> Iterable[str]:
        """An answer that looks like one given in the field."""
        item, rng = asked.item, self.rng
        kind = item.question.type
        if item.choices:
            if kind == "select_one":
                yield self._choice(item, asked.options)
            elif kind == "select_multiple":
                for _ in range(3):
                    yield self._choices_ticked(item, asked.options)
        elif kind in _NUMERIC:
            for _ in range(6):
                number = self._number(item, asked.referenced)
                yield str(int(number)) if kind != "decimal" else f"{number:g}"
        elif kind in ("date", "datetime"):
            day = self.today - timedelta(days=int(rng.triangular(0, 365, 20)))
            yield day.isoformat() if kind == "date" else f"{day.isoformat()}T10:00:00.000+00:00"
        elif kind == "geopoint":
            yield f"{rng.uniform(0, 0.2):.5f} {rng.uniform(0, 0.2):.5f} 0 {rng.randint(3, 12)}"
        elif kind == "text" and not item.question.constraint:
            words = self.survey.words.get(item.name)
            yield self.survey.next_words(item.name, words) if words else "Made-up answer"

    def _weights(self, item: Item, options: Sequence[Choice]) -> list[float]:
        favoured = self.survey.ways_in.get(item.name)
        if favoured and any(option.name in favoured for option in options):
            inside = sum(option.name in favoured for option in options)
            outside = max(len(options) - inside, 1)
            return [
                _WAYS_IN / inside if option.name in favoured else (1 - _WAYS_IN) / outside
                for option in options
            ]
        return [self.survey.weight(item, option) for option in options]

    def _choice(self, item: Item, options: Sequence[Choice]) -> str:
        return self.rng.choices(options, weights=self._weights(item, options))[0].name

    def _choices_ticked(self, item: Item, options: Sequence[Choice]) -> str:
        first = self.rng.choices(options, weights=self._weights(item, options))[0]
        # "None" and "don't know" are ticked alone.
        rest = [o for o in options if o is not first and classify_choice(o) is None]
        if classify_choice(first) is not None or not rest:
            return first.name
        more = self.rng.sample(rest, min(self.rng.choice((0, 0, 1, 1, 2)), len(rest)))
        return " ".join(option.name for option in options if option in [first, *more])

    def _number(self, item: Item, referenced: Sequence[str]) -> float:
        rng = self.rng
        named = [
            n
            for text in constants(item.question.constraint or "")
            if (n := _float(text)) is not None
        ]
        limits = sorted({n for n in named if n >= 0})
        others = [n for text in referenced if (n := _float(text)) is not None and n >= 0]
        if _is_age(item):
            return min(max(int(rng.gauss(41, 14)), 18), 85)
        if others:
            return rng.randint(0, int(min(others)))
        if len(limits) >= 2:
            low, high = limits[0], limits[-1]
            # A wide limit is there to stop typing mistakes: most answers sit low in it.
            return float(int(rng.triangular(low, high, low + (high - low) * 0.15)))
        if limits and limits[0] > 1:
            return float(int(rng.triangular(0, limits[0], limits[0] * 0.3)))
        if _MONEY.search(item.name):
            return float(max(int(rng.lognormvariate(4.9, 0.6) / 5), 1) * 5)
        if self.counted is None:
            self.counted = rng.choices(range(1, 10), weights=(5, 9, 14, 16, 14, 11, 7, 4, 2))[0]
            return float(self.counted)
        return float(rng.randint(0, self.counted))


class Fieldwork:
    """Makes up a survey's data collection. ``today``: it ended the day before."""

    def __init__(
        self,
        schema: FormSchema,
        config: Mapping[str, Any],
        today: date,
        *,
        people: Sequence[Person] = (),
        words: Mapping[str, Sequence[str]] | None = None,
        seconds: float = SECONDS,
    ):
        self.config = dict(config)
        self.form = Form(schema)
        self.today = today
        self.people = list(people)
        self.words = {name: list(answers) for name, answers in (words or {}).items() if answers}
        self.deadline = time.monotonic() + seconds
        self.rng = random.Random(SEED)
        self._weight: dict[tuple[str, str], float] = {}
        self._said: dict[str, int] = {}
        self.read = {
            name
            for item in self.form.items.values()
            for expression in item.expressions
            for name in names_read(expression)
        }
        self.ways_in = self._ways_in()
        self.team = self._team()
        self.days = self._days()

    # --- what is likely -----------------------------------------------------

    def weight(self, item: Item, option: Choice) -> float:
        """How common an option is: the same through the survey, so its charts have a shape."""
        key = (item.name, option.name)
        if key not in self._weight:
            own = random.Random(f"{SEED}:{item.name}:{option.name}")
            special = classify_choice(option)
            if special is not None:
                self._weight[key] = _RARE[special]
            elif option.name.lower() in ("other", "autre", "otro", "outro"):
                self._weight[key] = 0.15
            else:
                self._weight[key] = 0.25 + own.expovariate(1.0)
        return self._weight[key]

    def next_words(self, name: str, words: Sequence[str]) -> str:
        """The answers to an open question in turn, so none comes back before the others."""
        said = self._said[name] = self._said.get(name, -1) + 1
        return words[said % len(words)]

    def _ways_in(self) -> dict[str, set[str]]:
        """
        Questions that decide whether much of the form is asked, such as
        consent, with the options that open the most of it.
        """
        gated: dict[str, list[tuple[str, ...]]] = {}
        for item in self.form.items.values():
            for name in {name for gate in item.gates for name in names_read(gate)}:
                gated.setdefault(name, []).append(item.gates)
        found = {}
        for name, gates in gated.items():
            item = self.form.items.get(name)
            if item is None or not item.choices or len(gates) < _WAY_IN * len(self.form.items):
                continue
            opened = {
                choice.name: sum(self._opens(name, choice.name, each) for each in gates)
                for choice in item.choices
            }
            most = max(opened.values())
            if most > min(opened.values()):
                found[name] = {option for option, count in opened.items() if count == most}
        return found

    def _opens(self, name: str, answer: str, gates: Iterable[str]) -> bool:
        for gate in gates:
            if name not in names_read(gate):
                continue
            try:
                if not holds(gate, lambda read: answer if read == name else "", today=self.today):
                    return False
            except Unreadable:
                continue
        return True

    # --- who, when ------------------------------------------------------------

    def _team(self) -> list[str]:
        """The enumerators, as the form's enumerator question takes them."""
        item = self.form.items.get(get_core_identifier(self.config, "enumerator") or "")
        if item is not None and item.choices:
            real = [c.name for c in item.choices if classify_choice(c) is None]
            return real[:ENUMERATORS] or [item.choices[0].name]
        if item is not None and item.question.type in _NUMERIC:
            return [str(number) for number in range(1, ENUMERATORS + 1)]
        return [f"Enumerator {number}" for number in range(1, ENUMERATORS + 1)]

    def _days(self) -> list[date]:
        """The last working days before today, oldest first."""
        off = set(get_quality_checks(self.config).weekend_days or [5, 6])
        if len(off) > 5:
            off = {5, 6}
        days: list[date] = []
        day = self.today - timedelta(days=1)
        while len(days) < DAYS:
            if day.weekday() not in off:
                days.append(day)
            day -= timedelta(days=1)
        return list(reversed(days))

    def _usual_minutes(self) -> tuple[float, float]:
        """How long an interview takes: by the form's length, inside the survey's own limits."""
        asked = sum(item.is_asked for item in self.form.items.values())
        middle = min(max(asked * 1.0, 30.0), 60.0)
        limits = get_global_parameters(self.config)
        low = limits.min_survey_duration_minutes or 0
        high = limits.max_survey_duration_minutes or 0
        if low:
            middle = max(middle, low * 1.6)
        if high > low:
            middle = min(middle, low + (high - low) * 0.6)
            # None too short or too long by the survey's own checks.
            room = min((high - low) * 0.1, 5)
            return max(middle * 0.75, low + room), min(middle * 1.3, high - room)
        return middle * 0.75, middle * 1.3

    def _visits(self) -> list[Visit]:
        low, high = self._usual_minutes()
        shortest = get_global_parameters(self.config).min_survey_duration_minutes
        team = len(self.team)
        visits: list[Visit] = []
        rushed = 0
        for number, day in enumerate(self.days):
            left = INTERVIEWS - len(visits)
            days = len(self.days) - number
            # The first days are slow, and no two are alike.
            today = left if days == 1 else round(left / days * self.rng.uniform(0.75, 1.15))
            order = self.rng.sample(range(team), team)
            # Each enumerator's interviews, spread over a working day.
            slot = max(480 / max(-(-today // team), 1), high * 1.1)
            for place in range(today):
                who = order[place % team]
                hurried = who == _RUSHES % team and rushed < _RUSHED and self.rng.random() < 0.5
                rushed += hurried
                minutes = self.rng.uniform(low, high)
                if hurried:
                    # Under the survey's own limit too, where it has one.
                    minutes = min(minutes * 0.2, (shortest or high) * self.rng.uniform(0.5, 0.9))
                begins = datetime.combine(day, datetime.min.time(), UTC) + timedelta(
                    hours=8, minutes=15 + (place // team) * slot + self.rng.uniform(0, slot - high)
                )
                visits.append(Visit(who, begins, minutes))
        return sorted(visits, key=lambda visit: visit.end)

    # --- the interviews ---------------------------------------------------------

    def run(self) -> list[Made]:
        """The interviews, in the order they came in. Fewer when a form takes too long."""
        made: list[Made] = []
        frame = self._frame()
        interviewers: dict[date, Interviewer] = {}
        for visit in self._visits():
            day = visit.start.date()
            interviewer = interviewers.setdefault(day, Interviewer(self.form, day))
            interviewer.deadline = self.deadline
            fixed = {**self._about(visit), **(self.rng.choice(frame) if frame else {})}
            try:
                walk = self._interview(interviewer, day, fixed)
            except TooLong:
                break
            data = dict(walk.data)
            self._stamp(data, visit)
            made.append(Made(visit, data))
        self._extra_zeros(made)
        return made

    def _interview(self, interviewer: Interviewer, day: date, fixed: Mapping[str, str]) -> Walk:
        """One that the form lets through; after a few tries, the one that got furthest."""
        person = None
        if self.people:
            weights = [
                _ORDINARY_WEIGHT if place < _ORDINARY else 1 for place in range(len(self.people))
            ]
            person = self.rng.choices(self.people, weights=weights)[0]
        best: Walk | None = None
        for _ in range(_TRIES):
            walk = interviewer.run(_Household(self.rng, day, self, person, fixed))
            if not walk.blank and not walk.refused:
                return walk
            if best is None or len(walk.blank) < len(best.blank):
                best = walk
        assert best is not None
        return best

    def _about(self, visit: Visit) -> dict[str, str]:
        """What the enumerator fills in about the interview itself."""
        found = {}
        name = get_core_identifier(self.config, "enumerator")
        if name:
            found[name] = self.team[visit.enumerator]
        for role, moment in (
            ("date_interview", visit.start),
            ("start_time", visit.start),
            ("end_time", visit.end),
        ):
            item = self.form.items.get(get_core_identifier(self.config, role) or "")
            if item is None:
                continue
            kind = item.question.type
            if kind == "date":
                found[item.name] = moment.date().isoformat()
            elif kind == "datetime":
                found[item.name] = _stamped(moment)
            elif kind == "time":
                found[item.name] = _stamped(moment).split("T")[1]
        return found

    def _frame(self) -> list[dict[str, str]]:
        """The places of an uploaded targets file, for the questions it is broken down by."""
        columns = [name for name in get_sampling_cols(self.config) if name in self.form.items]
        return [
            row
            for source in get_frame_data(self.config)
            if (row := {c: str(source[c]) for c in columns if source.get(c) not in (None, "")})
        ]

    def _stamp(self, data: dict[str, Any], visit: Visit) -> None:
        """What the phone fills in: the times, and whose phone it is."""
        by_kind = {
            "start": _stamped(visit.start),
            "end": _stamped(visit.end),
            "today": visit.start.date().isoformat(),
            "username": f"enumerator{visit.enumerator + 1}",
            "deviceid": f"test-phone-{visit.enumerator + 1}",
        }
        for item in self.form.items.values():
            if item.question.type in by_kind and item.key in data:
                data[item.key] = by_kind[item.question.type]

    def _extra_zeros(self, made: Sequence[Made]) -> None:
        """Two typing mistakes, in the numbers that are large to begin with."""
        for item in self.form.items.values():
            if (
                item.question.type not in ("integer", "decimal")
                or item.name in self.read
                or _is_age(item)
            ):
                continue
            large = [
                each
                for each in made
                if (_float(each.data.get(item.key)) or 0) >= 50
                and Interviewer(self.form, self.today).accepts(
                    item.name, f"{each.data[item.key]}00"
                )
                and "." not in each.data[item.key]
            ]
            if len(large) >= INTERVIEWS // 4:
                for each in (large[len(large) // 3], large[-len(large) // 4]):
                    each.data[item.key] += "00"
                return


def _stamped(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds")


def _float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _step(number: str) -> float:
    """What a number was rounded to: 100 for 1500, so one like it isn't 1623."""
    digits = number.split(".")[0]
    zeros = len(digits) - len(digits.rstrip("0"))
    return float(10**zeros) if zeros else 1.0


def _is_age(item: Item) -> bool:
    name = item.name.replace("_", " ")
    return bool(_AGE.search(name))
