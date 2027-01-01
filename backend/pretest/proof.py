"""
Whether a form can do something at all, by trying every answer that matters.

Random interviews show what a form does; not finding something shows nothing,
and a pre-test that calls it a fault sends someone to repair a sound form. So
"never" is only said where it can be shown. Logic that only compares answers
with values, or with one another, comes down to a few answers a question: the
options it names and one it doesn't, and the numbers on each side of those it
compares with. ``Everything`` goes through all of them, one interview each.

Logic with arithmetic or text functions, repeats of any length, or that reads something only
the phone or a file knows, isn't of that kind (``why_not``): nothing is claimed.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from datetime import date, timedelta
from itertools import combinations, pairwise

from forms.schema import Choice
from pretest.expressions import Unreadable, is_plain, names_read, parse
from pretest.interview import Asked, Form, Item, Roster, Where

# Interviews tried before giving up on trying them all.
MAX_INTERVIEWS = 3_000
_MAX_NAMED = 6  # options of a select_multiple combined in every way
_MAX_TICKED = 6

_NUMERIC = frozenset({"integer", "decimal", "range"})
_SELECTS = frozenset({"select_one", "select_multiple"})


def _number(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def _day(text: str) -> date | None:
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _written(number: float) -> str:
    return str(int(number)) if number.is_integer() else f"{number:g}"


def around(kind: str, named: Iterable[str], today: date) -> list[str]:
    """The numbers or dates on each side of the ones named: one for every way to compare."""
    if kind == "date":
        days = {today, *(day for text in named if (day := _day(text)))}
        near = {day + timedelta(days=step) for day in days for step in (-1, 0, 1)}
        return [day.isoformat() for day in sorted(near)]
    numbers = sorted({n for text in named if (n := _number(text)) is not None} or {1.0})
    if kind != "integer":
        middles = [(low + high) / 2 for low, high in pairwise(numbers)]
        return [_written(n) for n in [numbers[0] - 1, *numbers, *middles, numbers[-1] + 1]]
    near_numbers = {float(math.floor(n) + step) for n in numbers for step in (-1, 0, 1)}
    return [_written(n) for n in sorted(near_numbers)]


def _expressions(form: Form, names: Iterable[str]) -> Iterator[tuple[str, str]]:
    for name in names:
        if name in form.items:
            for expression in form.items[name].expressions:
                yield name, expression


def why_not(form: Form, names: set[str], extra: Sequence[str] = ()) -> str | None:
    """Why trying every answer to these questions would not settle anything, or None."""
    around_them = {roster for name in names for roster in form.parents.get(name, ())}
    counts = [form.rosters[roster].count for roster in around_them | (names & form.rosters.keys())]
    if None in counts:
        return "repeat"  # as many entries as people like
    for name in names:
        if name in form.rosters:
            continue
        item = form.items.get(name)
        if item is None or item.is_unknowable:
            return "unknown"
        kind = item.question.type
        if item.is_asked and kind not in _NUMERIC | _SELECTS and kind not in ("text", "date"):
            return "type"
    texts = [*(expression for _, expression in _expressions(form, names)), *extra]
    texts += [count for count in counts if count]
    return None if all(is_plain(text) for text in texts) else "logic"


class Everything:
    """
    Every respondent whose answers could make a difference to ``only``, one
    after another: ``next()`` after each interview, False once all have been.
    """

    insists = False

    def __init__(
        self, form: Form, today: date, only: Collection[str], extra: Sequence[str] = (), *,
        skip_required: bool = False,
    ):  # fmt: skip
        self.today = today
        self.skip_required = skip_required
        self._mentions = _values(form, only, extra)
        texts = [*(text for _, text in _expressions(form, only)), *extra]
        self._counts = any("count-selected" in text or "count_selected" in text for text in texts)
        # What a choice filter can tell options apart by: the columns it reads, the
        # answers those hold, and which of the filtered lists an option is on.
        narrowed = [form.items[n] for n in only if n in form.items and form.items[n].choice_filter]
        self._columns = sorted({c for item in narrowed for c in _columns(item)} - {"name"})
        self._lists = [{choice.name for choice in item.choices} for item in narrowed]
        self._held = {
            choice.columns().get(column)
            for item in narrowed
            for choice in item.choices
            for column in self._columns
        }
        self._path: list[tuple[int, int]] = []  # (answer taken, how many there are)
        self._step = 0

    def next(self) -> bool:
        while self._path:
            taken, of = self._path.pop()
            if taken + 1 < of:
                self._path.append((taken + 1, of))
                self._step = 0
                return True
        return False

    def entries(self, roster: Roster, where: Where) -> int:
        return 1

    def answers(self, asked: Asked) -> Iterable[str]:
        candidates = self._candidates(asked)
        if self.skip_required or not asked.item.question.required:
            candidates.append("")
        if self._step == len(self._path):
            self._path.append((0, len(candidates)))
        answer = candidates[self._path[self._step][0]]
        self._step += 1
        return [answer] if answer else []

    def _candidates(self, asked: Asked) -> list[str]:
        item, kind = asked.item, asked.item.question.type
        named = self._mentions.get(item.name, [])
        if item.choices:
            return self._options(item, asked.options, named)
        if kind in _NUMERIC or kind == "date":
            return around(kind, named, self.today)
        return [*named, "Pre-test answer"]

    def _options(self, item: Item, options: Sequence[Choice], named: Sequence[str]) -> list[str]:
        codes = list(dict.fromkeys(option.name for option in options))
        if item.question.or_other and "other" not in codes:
            codes.append("other")
        matter = self._matter(codes, named)
        kinds = self._kinds(options, matter)
        rest = [code for code in codes if code not in matter]
        if item.question.type != "select_multiple":
            return [*matter, *kinds.values()] or rest[:1]
        # Beyond that many, not every combination is tried: see `misses_some`.
        fill = range(min(len(rest), _MAX_TICKED if self._counts else 1) + 1)
        ways = [
            " ".join([*ticked, *rest[:more]])
            for size in range(min(len(matter), _MAX_NAMED) + 1)
            for ticked in combinations(matter, size)
            for more in fill
        ]
        return [way for way in ways if way] or codes[:1]

    def _matter(self, codes: Iterable[str], named: Collection[str]) -> list[str]:
        return [code for code in codes if code in named or code in self._held]

    def _kinds(
        self, options: Iterable[Choice], matter: Collection[str]
    ) -> dict[tuple[object, ...], str]:
        """One option of each kind the logic can't tell apart, among those it doesn't name."""
        kinds: dict[tuple[object, ...], str] = {}
        for option in options:
            if option.name not in matter:
                columns = option.columns()
                about = (
                    *(columns.get(column) for column in self._columns),
                    *(option.name in codes for codes in self._lists),
                )
                kinds.setdefault(about, option.name)
        return kinds

    def misses_some(self, form: Form, only: Collection[str]) -> bool:
        """Whether a list is too long for every combination that matters to be tried."""
        for name in only:
            item = form.items.get(name)
            if item is None or item.question.type != "select_multiple":
                continue
            named = self._mentions.get(name, [])
            matter = self._matter(dict.fromkeys(c.name for c in item.choices), named)
            if len(self._kinds(item.choices, matter)) > 1:
                return True
            most = max((n for text in named if (n := _number(text)) is not None), default=0)
            long = len(item.choices) > _MAX_TICKED and most >= _MAX_TICKED
            if len(matter) > _MAX_NAMED or (self._counts and long):
                return True
        return False


def _columns(item: Item) -> frozenset[str]:
    try:
        return parse(item.choice_filter or "").bare
    except Unreadable:
        return frozenset()


def _values(form: Form, only: Collection[str], extra: Sequence[str]) -> Mapping[str, list[str]]:
    """The values to try for each question: also those named for a question it is compared with."""
    found = {name: dict.fromkeys(values) for name, values in form.mentions(only, extra).items()}
    together = [
        {*names_read(text), *([name] if name else [])}
        for name, text in [*_expressions(form, only), *((None, text) for text in extra)]
    ]
    # `position(..) = 6` is about how many entries there are.
    together += [
        {name, *names_read(form.rosters[roster].count or "")}
        for name in only
        for roster in form.parents.get(name, ())
    ]
    for _ in range(len(found)):
        before = sum(map(len, found.values()))
        for names in together:
            shared = {v: None for name in names for v in found.get(name, {})}
            for name in names:
                found.setdefault(name, {}).update(shared)
        if sum(map(len, found.values())) == before:
            break
    return {name: list(values) for name, values in found.items()}
