"""
Who answers a pre-test's interviews.

``MadeUp`` gives answers that fit the question, leaning on the values the
form's own logic names: ``${age} >= 60`` makes 59, 60 and 61 worth trying.
``Played`` gives the answers an AI assistant wrote for a person it plays.
"""

from __future__ import annotations

import random
import re
from collections.abc import Collection, Iterable, Mapping
from datetime import date, timedelta
from typing import Any

from pretest.expressions import constants
from pretest.interview import MAX_ENTRIES, Asked, Roster, Where

_REGEX_LITERAL = re.compile(r"regex\s*\(\s*\.\s*,\s*('[^']*'|\"[^\"]*\")\s*\)")
_NUMERIC = frozenset({"integer", "decimal", "range"})
_MANY = frozenset({"select_multiple", "rank"})
_TIME = "10:00:00.000+00:00"
# Answers whose content no form logic reads: any will do.
_PLACEHOLDER = {
    "geopoint": "0.0 0.0 0 0",
    "geotrace": "0.0 0.0 0 0; 0.1 0.1 0 0",
    "geoshape": "0.0 0.0 0 0; 0.1 0.1 0 0; 0.1 0.0 0 0; 0.0 0.0 0 0",
    "image": "pretest.jpg",
    "photo": "pretest.jpg",
    "audio": "pretest.m4a",
    "video": "pretest.mp4",
    "file": "pretest.pdf",
    "barcode": "0123456789",
    "acknowledge": "OK",
}


def _number(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def _written(number: float) -> str:
    return str(int(number)) if number.is_integer() else f"{number:.2f}"


def _from_pattern(rng: random.Random, pattern: str) -> str | None:
    """Text that fits a simple pattern (digits, classes, counts), or None."""
    from re import _constants as c  # type: ignore[attr-defined]
    from re import _parser  # type: ignore[attr-defined]

    categories = {
        c.CATEGORY_DIGIT: "0123456789",
        c.CATEGORY_WORD: "abcdefghij0123456789",
        c.CATEGORY_SPACE: " ",
    }

    def pick(options: Any) -> str:
        pool = ""
        for op, value in options:
            if op is c.NEGATE:
                raise ValueError("negated class")
            if op is c.LITERAL:
                pool += chr(value)
            elif op is c.RANGE:
                pool += "".join(chr(code) for code in range(value[0], value[1] + 1))
            elif op is c.CATEGORY:
                pool += categories[value]
        return rng.choice(pool)

    def write(tokens: Any) -> str:
        out = ""
        for op, value in tokens:
            if op is c.LITERAL:
                out += chr(value)
            elif op is c.ANY:
                out += rng.choice("abcdefghij")
            elif op is c.IN:
                out += pick(value)
            elif op in (c.MAX_REPEAT, c.MIN_REPEAT):
                low, high, inner = value
                for _ in range(rng.randint(low, min(int(high), low + 4))):
                    out += write(inner)
            elif op is c.SUBPATTERN:
                out += write(value[3])
            elif op is c.BRANCH:
                out += write(rng.choice(value[1]))
            elif op is not c.AT:
                raise ValueError(f"not handled: {op}")
        return out

    try:
        return write(_parser.parse(pattern))
    except Exception:  # noqa: BLE001 -- a pattern this can't write for
        return None


class MadeUp:
    """
    Answers made up for each question. ``mentions``: the values the logic under
    test names, tried most of the time. ``fixed``: answers to give when the
    form allows them. ``blanks``: how often an optional question is left out;
    ``skip_required``: required ones too, which the form would not allow.
    """

    insists = False

    def __init__(
        self,
        rng: random.Random,
        today: date,
        *,
        mentions: Mapping[str, Collection[str]] | None = None,
        fixed: Mapping[str, str] | None = None,
        blanks: float = 0.0,
        skip_required: bool = False,
    ):
        self.rng = rng
        self.today = today
        self.mentions = mentions or {}
        self.fixed = fixed or {}
        self.blanks = blanks
        self.skip_required = skip_required

    def entries(self, roster: Roster, where: Where) -> int:
        return self.rng.randint(1, MAX_ENTRIES)

    def answers(self, asked: Asked) -> Iterable[str]:
        item = asked.item
        may_skip = self.skip_required or not item.question.required
        if may_skip and self.rng.random() < self.blanks:
            return
        fixed = self.fixed.get(item.name)
        if fixed is not None and _is_offered(asked, fixed):
            yield fixed
        yield from self._candidates(asked)

    def _candidates(self, asked: Asked) -> Iterable[str]:
        item, rng = asked.item, self.rng
        kind = item.question.type
        named = [
            *self.mentions.get(item.name, ()),
            *constants(item.question.constraint or ""),
        ]
        if item.choices:
            yield from self._choices(kind, _codes(asked), named)
        elif kind in _NUMERIC:
            yield from self._numbers(kind, named, asked.referenced)
        elif kind in ("date", "datetime"):
            yield from self._dates(kind, named, asked.referenced)
        elif kind == "time":
            yield _TIME
        elif kind in _PLACEHOLDER:
            yield _PLACEHOLDER[kind]
        else:
            patterns = _REGEX_LITERAL.findall(item.question.constraint or "")
            for pattern in patterns:
                for _ in range(5):
                    if (text := _from_pattern(rng, pattern[1:-1])) is not None:
                        yield text
            texts = [text for text in named if f"'{text}'" not in patterns]
            if texts and rng.random() < 0.5:
                yield rng.choice(texts)
            yield "Pre-test answer"
            yield from texts
            yield from ("5", "12345", "0123456789", "A")

    def _choices(self, kind: str, options: list[str], named: list[str]) -> Iterable[str]:
        rng = self.rng
        likely = [option for option in options if option in named]
        shuffled = rng.sample(options, len(options))
        if kind == "rank":
            for _ in range(5):
                yield " ".join(rng.sample(options, len(options)))
            return
        if kind == "select_multiple":
            for _ in range(3):
                pool = likely if likely and rng.random() < 0.7 else options
                if len(pool) > 1 and rng.random() < 0.6:
                    yield " ".join(rng.sample(pool, rng.randint(2, min(4, len(pool)))))
                else:
                    yield rng.choice(pool)
        elif likely and rng.random() < 0.7:
            yield rng.choice(likely)
        yield from shuffled
        if kind == "select_multiple":  # a constraint may want several
            for size in range(2, len(options) + 1):
                yield " ".join(rng.sample(options, size))

    def _numbers(self, kind: str, named: list[str], referenced: tuple[str, ...]) -> Iterable[str]:
        rng = self.rng
        around = [n for text in (*named, *referenced) if (n := _number(text)) is not None]
        values = [n for n in map(_number, referenced) if n is not None]
        # `. + ${a} <= ${b}`: what is left of one after another.
        around += [a - b for a in values for b in values if a is not b] + [sum(values)]
        near = [n + step for n in around for step in (-1, 0, 1)]
        common = [0, 1, 2, *(rng.randint(0, 10) for _ in range(3)), rng.randint(10, 100)]
        first = near if near and rng.random() < 0.7 else common
        candidates = [
            *rng.sample(first, len(first)),
            *rng.sample(near, len(near)),
            *common,
            rng.randint(100, 1000),
            rng.randint(1000, 100000),
            -1,
        ]
        for number in dict.fromkeys(float(n) for n in candidates):
            if kind != "integer" or number.is_integer():
                yield _written(number)

    def _dates(self, kind: str, named: list[str], referenced: tuple[str, ...]) -> Iterable[str]:
        rng = self.rng
        known = []
        for text in (*named, *referenced):
            try:
                known.append(date.fromisoformat(text[:10]))
            except ValueError:
                continue
        days = [day + timedelta(days=step) for day in known for step in (-1, 0, 1)]
        ago = [0, 1, 7, 30, 365, 365 * 6, 365 * rng.randint(18, 70), -1, -30]
        days += [self.today - timedelta(days=number) for number in ago]
        for day in rng.sample(days, len(days)):
            yield day.isoformat() if kind == "date" else f"{day.isoformat()}T{_TIME}"


def _codes(asked: Asked) -> list[str]:
    """The options on offer. ``or_other`` adds one the choice list doesn't carry."""
    codes = [choice.name for choice in asked.options]
    if asked.item.question.or_other and "other" not in codes:
        codes.append("other")
    return codes


def _is_offered(asked: Asked, answer: str) -> bool:
    if not asked.item.choices:
        return True
    offered = set(_codes(asked))
    return bool(answer.split()) and all(code in offered for code in answer.split())


class Played:
    """
    A person an assistant plays: their answers by question name, and for a
    repeat a list with the answers of each entry. ``not_offered`` keeps the
    answers that weren't among a question's options.
    """

    insists = True

    def __init__(self, answers: Mapping[str, Any]):
        self._answers = answers
        self.not_offered: dict[str, tuple[str, tuple[str, ...]]] = {}

    def _around(self, where: Where) -> list[Mapping[str, Any]]:
        """The answers in reach: the entry's own first, then what is around it."""
        reach: list[Mapping[str, Any]] = [self._answers]
        for roster, number in where:
            entries = _entries(reach[0].get(roster))
            if number > len(entries):
                break
            reach.insert(0, entries[number - 1])
        return reach

    def entries(self, roster: Roster, where: Where) -> int:
        return len(_entries(self._around(where)[0].get(roster.name)))

    def answers(self, asked: Asked) -> Iterable[str]:
        item = asked.item
        value = next(
            (answers[item.name] for answers in self._around(asked.where) if item.name in answers),
            None,
        )
        answer = _as_answer(value)
        if answer == "":
            return
        if asked.options:
            by_label = {
                label.strip().lower(): choice.name
                for choice in asked.options
                for label in choice.label.values()
            }
            if not _is_offered(asked, answer):
                answer = by_label.get(answer.lower(), answer)
            if not _is_offered(asked, answer):
                self.not_offered[item.name] = (answer, tuple(_codes(asked)))
                return
        elif item.question.type in _NUMERIC and _number(answer) is None:
            self.not_offered[item.name] = (answer, ())
            return
        yield answer

    def names(self) -> list[str]:
        """Every question answered, in repeats too."""
        return list(dict.fromkeys(_names(self._answers)))


def _entries(value: Any) -> list[Mapping[str, Any]]:
    return [entry for entry in value if isinstance(entry, dict)] if isinstance(value, list) else []


def _names(answers: Mapping[str, Any]) -> Iterable[str]:
    for name, value in answers.items():
        entries = _entries(value)
        for entry in entries:
            yield from _names(entry)
        if not entries and _as_answer(value) != "":
            yield name


def _as_answer(value: Any) -> str:
    if value is None or isinstance(value, dict):
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        return " ".join(str(part).strip() for part in value if not isinstance(part, dict))
    return str(value).strip()
