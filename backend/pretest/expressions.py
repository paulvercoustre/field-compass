"""
A form's own expressions, evaluated while an interview is under way.

``etl/relevance.py`` reads skip logic after the fact and says "unknown" for
anything unusual, which is right for judging a real submission. A pre-test
plays the form, so it needs more of the language: ``.`` for the answer being
given, dates, ``regex()``, repeats, and choice filters. The values compare the
same way in both (``relevance.Answer``).

An expression that uses anything else raises ``Unreadable``: the pre-test
lists it as not tested rather than guess.
"""

from __future__ import annotations

import ast
import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Any

from simpleeval import DEFAULT_OPERATORS, SimpleEval

from etl.relevance import _FUNCTIONS as RELEVANCE_FUNCTIONS
from etl.relevance import Answer, _as_number, _text
from forms.xpath import LITERAL, REF, references, to_python
from rules.formula import compile_regex_pattern

# The name `.` (the answer being given) is looked up under.
SELF = "."
_EPOCH = date(1970, 1, 1)
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}")
# A `.` on its own: not in a number, a name, a path or `..`.
_CURRENT = re.compile(r"(?<![\w.$}/])\.(?![\w./])")
_POSITION = re.compile(r"\bposition\s*\(\s*\.\.\s*\)")
# Functions whose names aren't Python's: `selected-at(`, `jr:choice-name(`.
_NAMED = re.compile(
    r"\b(selected-at|normalize-space|count-non-empty|indexed-repeat|format-date-time|format-date"
    r"|decimal-date-time|decimal-time|substring-before|substring-after|jr:choice-name"
    r"|boolean-from-string)\s*\("
)
_CLOCK = re.compile(r"^\d{1,2}:\d{2}")
_NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])")
_REGEX_TIMEOUT_SECONDS = 0.05
# Calculations that join each other double in length at every step.
_MAX_TEXT = 100_000

Lookup = Callable[[str], Any]


class Unreadable(ValueError):
    """An expression the pre-test can't evaluate."""


class Value(Answer):
    """An answer in a form: as ``Answer``, and a date counts as its day number, as in ODK."""

    __slots__ = ()

    def number(self) -> float:
        if _ISO.match(self.text):
            try:
                moment = datetime.fromisoformat(self.text)
            except ValueError:
                return math.nan
            day = float((moment.date() - _EPOCH).days)
            return day + (moment.hour * 60 + moment.minute) / 1440
        return super().number()

    # `. >= '05:00'` and `. > '2020-01-01'`: Collect and the web form don't agree
    # on what a time or a date in quotes is worth, so neither is guessed at.

    def __lt__(self, other: Any) -> bool:
        return super().__lt__(_comparable(self, other))

    def __le__(self, other: Any) -> bool:
        return super().__le__(_comparable(self, other))

    def __gt__(self, other: Any) -> bool:
        return super().__gt__(_comparable(self, other))

    def __ge__(self, other: Any) -> bool:
        return super().__ge__(_comparable(self, other))


def _comparable(value: Value, other: Any) -> Any:
    quoted = isinstance(other, str) and _ISO.match(other)
    if quoted or _CLOCK.match(value.text) or _CLOCK.match(_text(other)):
        raise Unreadable("a time or a date in quotes, compared")
    return other


def as_text(value: Any) -> str:
    """A calculated value as the form stores it."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if math.isnan(value):
            return ""
        if value.is_integer():
            return str(int(value))
    return _text(value)


def _truth(value: Any) -> bool:
    if isinstance(value, float) and math.isnan(value):
        return False
    return bool(value)


def _numbers(values: tuple[Any, ...]) -> list[float]:
    flat: list[Any] = []
    for value in values:
        flat.extend(value if isinstance(value, list) else [value])
    return [_as_number(value) for value in flat if as_text(value) != ""]


def _date(value: Any) -> Value:
    if isinstance(value, int | float):
        return Value((_EPOCH + timedelta(days=int(value))).isoformat())
    return Value(_text(value)[:10])


def _regex(value: Any, pattern: Any) -> bool:
    compiled = compile_regex_pattern(_text(pattern))
    return compiled.fullmatch(_text(value), timeout=_REGEX_TIMEOUT_SECONDS) is not None


def _round(value: Any, digits: Any = 0) -> float:
    number = _as_number(value)
    factor = 10.0 ** int(_as_number(digits))
    return math.floor(number * factor + 0.5) / factor if math.isfinite(number) else math.nan


def _int(value: Any) -> float:
    number = _as_number(value)
    return float(math.trunc(number)) if math.isfinite(number) else math.nan


def _concat(*values: Any) -> str:
    texts = [as_text(value) for value in values]
    if sum(map(len, texts)) > _MAX_TEXT:
        raise ValueError("text too long")
    return "".join(texts)


def _count(value: Any) -> float:
    if isinstance(value, list):
        return float(sum(1 for item in value if isinstance(item, dict) or as_text(item) != ""))
    return 0.0 if as_text(value) == "" else 1.0


def _selected_at(answer: Any, place: Any) -> str:
    codes, number = _text(answer).split(), _as_number(place)
    return codes[int(number)] if 0 <= number < len(codes) else ""


def _substr(text: Any, start: Any, end: Any = None) -> str:
    whole = as_text(text)
    first = max(int(_as_number(start)), 0)
    return whole[first:] if end is None else whole[first : max(int(_as_number(end)), 0)]


# The directives of format-date(), as strftime's.
_DATE_PARTS = {"Y": "%Y", "y": "%y", "m": "%m", "n": "%-m", "b": "%b", "d": "%d", "e": "%-d"}
_DATE_PARTS |= {"H": "%H", "h": "%-H", "M": "%M", "S": "%S", "3": "000", "a": "%a", "W": "%V"}


def _format_date(value: Any, pattern: Any) -> str:
    text = _text(value) if not isinstance(value, int | float) else str(_date(value))
    if not text:
        return ""
    moment = datetime.fromisoformat(text)
    return re.sub(
        r"%(\w)", lambda part: moment.strftime(_DATE_PARTS[part.group(1)]), _text(pattern)
    )


def _decimal_date(value: Any) -> float:
    return value.number() if isinstance(value, Value) else Value(_text(value)).number()


_FUNCTIONS: dict[str, Callable[..., Any]] = {
    **RELEVANCE_FUNCTIONS,
    "if_": lambda condition, yes, no: yes if _truth(condition) else no,
    "int": _int,
    "round": _round,
    "abs": lambda value: abs(_as_number(value)),
    "pow": lambda base, power: _as_number(base) ** _as_number(power),
    "min": lambda *values: min(_numbers(values), default=math.nan),
    "max": lambda *values: max(_numbers(values), default=math.nan),
    "sum": lambda *values: float(sum(_numbers(values))),
    "count": _count,
    "concat": _concat,
    "contains": lambda text, part: _text(part) in _text(text),
    "starts_with": lambda text, part: _text(text).startswith(_text(part)),
    "ends_with": lambda text, part: _text(text).endswith(_text(part)),
    "regex": _regex,
    "date": _date,
    "date_time": lambda value: Value(_text(value)),
    "once": lambda value: value,
    "selected_at": _selected_at,
    "normalize_space": lambda value: " ".join(as_text(value).split()),
    "count_non_empty": _count,
    "substr": _substr,
    "substring_before": lambda text, part: (
        _text(text).partition(_text(part))[0] if _text(part) in _text(text) else ""
    ),
    "substring_after": lambda text, part: _text(text).partition(_text(part))[2],
    "translate": lambda text, old, new: _text(text).translate(
        {ord(c): (_text(new)[n] if n < len(_text(new)) else None) for n, c in enumerate(_text(old))}
    ),
    "format_date": _format_date,
    "format_date_time": _format_date,
    "decimal_date_time": _decimal_date,
    # Any one will do: what matters is that there is one.
    "uuid": lambda *_: "0f8fad5b-d9cb-469f-a165-70867728950e",
    "random": lambda: 0.5,
}


def _divide(a: Any, b: Any) -> float:
    top, bottom = _as_number(a), _as_number(b)
    if bottom == 0:
        return math.nan if top == 0 or math.isnan(top) else math.copysign(math.inf, top)
    return top / bottom


def _modulo(a: Any, b: Any) -> float:
    top, bottom = _as_number(a), _as_number(b)
    return math.nan if bottom == 0 or math.isnan(top + bottom) else math.fmod(top, bottom)


_OPERATORS = {**DEFAULT_OPERATORS, ast.Div: _divide, ast.Mod: _modulo}


@dataclass(frozen=True)
class Parsed:
    python: str
    tree: Any
    aliases: tuple[tuple[str, str], ...]  # (_ref0, question name)
    bare: frozenset[str]  # names written without ${}: a choice filter's columns


def _outside_quotes(expression: str, rewrite: Callable[[str], str]) -> str:
    return "".join(
        piece if index % 2 else rewrite(piece)
        for index, piece in enumerate(LITERAL.split(expression))
    )


@lru_cache(maxsize=4096)
def parse(expression: str) -> Parsed:
    text = _POSITION.sub("position()", expression)
    text = _outside_quotes(
        text,
        lambda piece: _NAMED.sub(
            lambda name: name.group(1).removeprefix("jr:").replace("-", "_") + "(", piece
        ),
    )
    text = _outside_quotes(text, lambda piece: _CURRENT.sub("${" + SELF + "}", piece))
    refs: dict[str, str] = {}
    python = " ".join(to_python(text, refs).split())
    try:
        tree = SimpleEval.parse(python)
        nodes = list(ast.walk(tree))
    except Exception as exc:  # noqa: BLE001 -- not something this reads
        raise Unreadable(str(exc)) from None
    called = {
        node.func.id
        for node in nodes
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    names = {node.id for node in nodes if isinstance(node, ast.Name)}
    return Parsed(
        python=python,
        tree=tree,
        aliases=tuple((alias, name) for name, alias in refs.items()),
        bare=frozenset(names - called - set(refs.values())),
    )


@lru_cache(maxsize=4096)
def names_read(expression: str) -> tuple[str, ...]:
    """The questions an expression reads, by name even when written with their group's path."""
    return tuple(dict.fromkeys(name.rsplit("/", 1)[-1] for name in references(expression)))


@lru_cache(maxsize=4096)
def constants(expression: str) -> tuple[str, ...]:
    """The values an expression names: the answers worth trying on what it reads."""
    found: list[str] = []
    for index, piece in enumerate(LITERAL.split(expression)):
        if index % 2:
            found.append(piece[1:-1])
        else:
            for number in _NUMBER.findall(REF.sub(" ", piece)):
                found.extend((number, f"-{number}") if f"-{number}" in piece else (number,))
    return tuple(dict.fromkeys(value for value in found if value))


def evaluate(
    expression: str,
    lookup: Lookup,
    *,
    today: date,
    current: str | None = None,
    columns: Mapping[str, str] | None = None,
    position: int = 1,
    functions: Mapping[str, Callable[..., Any]] | None = None,
) -> Any:
    """
    The expression's value. ``columns``: the choice a choice filter is judging.
    ``functions``: the ones that need the form.
    """
    parsed = parse(expression)
    names: dict[str, Any] = {}
    for alias, name in parsed.aliases:
        value = current if name == SELF else lookup(name)
        names[alias] = value if isinstance(value, list) else Value(value)
    if parsed.bare:
        if columns is None:
            raise Unreadable(f"unknown name in {expression!r}")
        names.update({name: Value(columns.get(name)) for name in parsed.bare})
    known = {
        **_FUNCTIONS,
        **(functions or {}),
        "today": lambda: Value(today.isoformat()),
        "now": lambda: Value(f"{today.isoformat()}T12:00:00"),
        "position": lambda: float(position),
    }
    try:
        return SimpleEval(operators=_OPERATORS, functions=known, names=names).eval(
            parsed.python, previously_parsed=parsed.tree
        )
    except (OverflowError, ZeroDivisionError):
        return math.nan  # these answers have no result; the expression reads well
    except Exception as exc:  # noqa: BLE001 -- anything it can't work out is not tested
        raise Unreadable(str(exc)) from None


# What leaves an expression's result to a handful of answers: a number only matters by
# which side of the numbers it is compared with it falls.
_PLAIN_CALLS = frozenset(
    {"selected", "count_selected", "not", "if_", "today", "date", "once", "string", "number"}
    | {"is_blank", "is_empty", "dont_know", "position"}
)
_PLAIN_NODES = (
    ast.Expression, ast.Expr, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.USub,
    ast.Compare, ast.cmpop, ast.Name, ast.Load, ast.Constant, ast.Call,
)  # fmt: skip


@lru_cache(maxsize=4096)
def is_plain(expression: str) -> bool:
    """
    Whether trying the values around those it names is trying everything: only
    comparisons joined by and, or and not. No arithmetic, no text functions.
    """
    try:
        nodes = list(ast.walk(parse(expression).tree))
    except Unreadable:
        return False
    return all(
        isinstance(node, _PLAIN_NODES)
        and (
            not isinstance(node, ast.Call)
            or (isinstance(node.func, ast.Name) and node.func.id in _PLAIN_CALLS)
        )
        for node in nodes
    )


def holds(expression: str, lookup: Lookup, **options: Any) -> bool:
    return _truth(evaluate(expression, lookup, **options))
