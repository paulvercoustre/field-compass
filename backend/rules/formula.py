"""
Custom checks written as XLSForm formulas.

A check is a formula in the same language as a Kobo ``relevant`` or
``constraint`` -- ``${a} > 5``, ``selected(${b}, 'x')``, ``and``/``or``,
arithmetic -- that describes the *problem*: when it is true, the submission
is flagged. (A Kobo constraint describes the opposite, a valid answer.)

What differs from Kobo is the answer nobody gave. A check never fires on a
question that was not asked, was left blank or was answered "don't know":
any comparison, sum or function that needs that answer is *unknown*, and
unknown is not a flag. ``and``/``or``/``not`` follow three-valued logic, so
``${a} > 5 or ${b} > 5`` still fires on ``b`` when ``a`` was skipped, and
``not(...)`` of something unknown stays unknown. A check that wants to look
at the missing answer says so: ``${q} = ''``, ``is-blank(${q})`` (shown to the
respondent and left empty) or ``dont-know(${q})``.

Formulas are evaluated by a small tree walker over a whitelist of Python
nodes, not by simpleeval: the three-valued logic needs control over every
comparison and boolean operator, and the walker is the whole of what the
language can do.
"""

from __future__ import annotations

import ast
import functools
import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

import regex as safe_regex

from etl.dk_utils import is_dk_value
from forms.answers import find_answer
from forms.xpath import references, to_python

SYNTAX = "xlsform"
MAX_FORMULA_LENGTH = 4000
_MAX_AST_DEPTH = 60
_MAX_AST_NODES = 600

# Python name of a function -> how the formula writes it, for messages.
_SPELLING = {
    "count_selected": "count-selected",
    "string_length": "string-length",
    "starts_with": "starts-with",
    "ends_with": "ends-with",
    "dont_know": "dont-know",
    "is_blank": "is-blank",
    "if_": "if",
}
# Functions whose arguments may be a whole repeat's answers.
AGGREGATES = frozenset({"sum", "count", "min", "max", "dont_know"})

_MAX_REGEX = 200
_MAX_REGEX_INPUT = 2000
# A pattern that backtracks without end ((a|aa)+$) is stopped, not waited for.
_REGEX_TIMEOUT_SECONDS = 0.05
# How much of a question's answers a message shows, as labels.
_MAX_LABELS = 200
_ISO_DATE = re.compile(r"^\s*(\d{4}-\d{2}-\d{2})")


def is_formula_rule(rule_data: Mapping[str, Any] | None) -> bool:
    return bool(rule_data) and rule_data.get("syntax") == SYNTAX


class FormulaError(ValueError):
    """A formula (or message template) that cannot be read."""


class FormulaTimeoutError(FormulaError):
    """A formula evaluation (such as catastrophic regex backtracking) that ran out of time."""


class _Unknown:
    """The value of anything that needs an answer nobody gave."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "UNKNOWN"

    def __bool__(self) -> bool:  # a code path that forgot three-valued logic
        raise TypeError("an unknown value has no truth value")


UNKNOWN: Any = _Unknown()


@dataclass(frozen=True, slots=True)
class Answer:
    """One submitted answer. ``text`` is empty when blank or don't know."""

    name: str
    raw: Any
    text: str
    dk: bool = False

    @property
    def missing(self) -> bool:
        return self.text == ""


@dataclass(frozen=True, slots=True)
class Repeat:
    """
    Every answer to a question inside a repeat, or the repeat's entries.

    Only the aggregate functions read one; anything else treats it as unknown.
    """

    name: str
    items: tuple[Any, ...]  # Answer per entry, or the entries themselves (dicts)


@dataclass
class Context:
    """What a formula needs beyond the answers."""

    dk_codes: list[Any] = field(default_factory=list)
    dk_tokens: set[str] = field(default_factory=set)
    # Typed answers that mean don't know, and the text questions they are read in.
    dk_text_answers: set[str] = field(default_factory=set)
    text_questions: frozenset[str] = frozenset()
    # Whether a question was shown by skip logic; None when it can't be told.
    shown: Callable[[str], bool | None] | None = None
    # Names of the questions that live inside a repeat, from the form.
    repeat_questions: frozenset[str] = frozenset()
    # Question name -> the repeat it lives directly inside, from the form.
    question_repeats: Mapping[str, str] = field(default_factory=dict)
    today: date = field(default_factory=date.today)
    # Each choice question's options, code -> label, for the messages.
    choice_labels: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    # Shows an answer in a message its own way; None leaves it as it is. The
    # preview redacts free text with it.
    display: Callable[[Answer], str | None] | None = None
    # Whether a question's answer is safe to expose verbatim in redacted previews.
    is_safe: Callable[[str, Any], bool] | None = None


# --------------------------------------------------------------------------
# Compiling
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Formula:
    source: str
    tree: ast.Expression
    aliases: dict[str, str]  # _ref0 -> question name
    names: tuple[str, ...]  # question names, in order of first use


_COMPARE_OPS = (ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE)
_ARITHMETIC = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod)


def compile_formula(source: str) -> Formula:
    """Read a formula once; raise FormulaError saying what is wrong."""
    if not isinstance(source, str):
        raise FormulaError("The formula must be text.")
    if not source or not source.strip():
        raise FormulaError("The formula is empty.")
    if len(source) > MAX_FORMULA_LENGTH:
        raise FormulaError(f"The formula is too long (over {MAX_FORMULA_LENGTH} characters).")
    _check_balance(source)
    refs: dict[str, str] = {}
    python = to_python(source, refs)
    python = re.sub(r"[\r\n\t]+", " ", python).strip()
    aliases = {alias: name for name, alias in refs.items()}
    try:
        tree = ast.parse(python, mode="eval")
    except SyntaxError as exc:
        raise FormulaError(_syntax_message(python, exc, aliases)) from None
    except (RecursionError, MemoryError):
        raise FormulaError("The formula is too deeply nested: simplify it.") from None
    _check_nodes(tree, aliases)
    return Formula(source=source, tree=tree, aliases=aliases, names=tuple(refs))


def _check_balance(source: str) -> None:
    depth = 0
    quote: str | None = None
    index = 0
    while index < len(source):
        char = source[index]
        if quote:
            if char == quote:
                quote = None
        elif char in "'\"":
            quote = char
        elif source.startswith("${", index):
            end = source.find("}", index)
            if end == -1:
                raise FormulaError("A `${` is never closed: write `${question_name}`.")
            if not source[index + 2 : end].strip():
                raise FormulaError("The formula has an empty `${}`.")
            index = end
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                raise FormulaError("There is a `)` with no `(` before it.")
        index += 1
    if quote:
        raise FormulaError(f"A {quote} quote is never closed.")
    if depth > 0:
        raise FormulaError("A `(` is never closed.")


def _back_to_source(text: str, aliases: dict[str, str]) -> str:
    def name(match: re.Match[str]) -> str:
        alias = match.group(0)
        return "${" + aliases[alias] + "}" if alias in aliases else alias

    text = re.sub(r"\b_ref\d+\b", name, text)
    for python_name, spelling in _SPELLING.items():
        text = re.sub(rf"\b{python_name}\(", f"{spelling}(", text)
    return text.replace("==", "=")


def _syntax_message(python: str, exc: SyntaxError, aliases: dict[str, str]) -> str:
    for token, advice in (("&&", "write `and`"), ("||", "write `or`")):
        if token in python:
            return f"`{token}` isn't XLSForm: {advice}."
    offset = max((exc.offset or 1) - 1, 0)
    near = _back_to_source(python[max(offset - 20, 0) : offset + 20], aliases).strip()
    return f"Couldn't read the formula near `{near}`." if near else "Couldn't read the formula."


def _check_nodes(tree: ast.Expression, aliases: dict[str, str]) -> None:
    nodes: list[ast.AST] = []
    callees: set[int] = set()
    stack: list[tuple[ast.AST, int]] = [(tree, 0)]
    while stack:
        current, depth = stack.pop()
        if depth > _MAX_AST_DEPTH or len(nodes) >= _MAX_AST_NODES:
            raise FormulaError(
                "The formula is too deeply nested or has too many parts: split it into smaller checks."
            )
        nodes.append(current)
        if isinstance(current, ast.Call) and isinstance(current.func, ast.Name):
            callees.add(id(current.func))
        stack.extend((child, depth + 1) for child in ast.iter_child_nodes(current))

    for node in nodes:
        if isinstance(node, ast.Expression | ast.Load | ast.And | ast.Or | ast.Not):
            continue
        if id(node) in callees:
            continue  # checked with its call
        if isinstance(node, ast.USub | ast.UAdd | ast.BoolOp | ast.UnaryOp | ast.BinOp):
            if isinstance(node, ast.BinOp) and not isinstance(node.op, _ARITHMETIC):
                raise FormulaError("Only +, -, *, div and mod are allowed in arithmetic.")
            if isinstance(node, ast.UnaryOp) and not isinstance(
                node.op, ast.Not | ast.USub | ast.UAdd
            ):
                raise FormulaError("That operator isn't part of XLSForm.")
            continue
        if isinstance(node, _ARITHMETIC + _COMPARE_OPS):
            continue
        if isinstance(node, ast.Compare):
            if len(node.ops) != 1:
                raise FormulaError("Compare two values at a time: write `a < b and b < c`.")
            continue
        if isinstance(node, ast.Constant):
            if not isinstance(node.value, str | int | float | bool):
                raise FormulaError(f"`{node.value!r}` isn't a value XLSForm knows.")
            continue
        if isinstance(node, ast.Name):
            if node.id in aliases:
                continue
            if node.id in KNOWN_FUNCTIONS:
                raise FormulaError(f"`{_SPELLING.get(node.id, node.id)}` needs brackets: `(…)`.")
            raise FormulaError(
                f"`{node.id}` isn't a question reference: write `${{{node.id}}}` for a question,"
                f" or '{node.id}' in quotes for a choice."
            )
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.keywords:
                raise FormulaError("Only plain function calls such as `selected(…)` are allowed.")
            if node.func.id not in KNOWN_FUNCTIONS:
                raise FormulaError(
                    f"`{_SPELLING.get(node.func.id, node.func.id)}()` isn't a function checks know."
                    f" Available: {', '.join(sorted(_SPELLING.get(f, f) for f in KNOWN_FUNCTIONS))}."
                )
            arity = _ARITY[node.func.id]
            if not arity[0] <= len(node.args) <= arity[1]:
                spelled = _SPELLING.get(node.func.id, node.func.id)
                raise FormulaError(f"`{spelled}()` takes {_describe_arity(arity)}.")
            continue
        raise FormulaError("The formula uses something XLSForm checks can't do.")


def _describe_arity(arity: tuple[int, float]) -> str:
    low, high = arity
    if high == math.inf:
        return f"{low} or more values"
    if low == high:
        return "no values" if low == 0 else f"{low} value{'s' if low > 1 else ''}"
    return f"{low} to {int(high)} values"


# --------------------------------------------------------------------------
# Values
# --------------------------------------------------------------------------

_EPOCH = date(1970, 1, 1)


def _parse_number(text: str) -> Any:
    try:
        number = float(text.strip())
    except ValueError:
        return UNKNOWN
    return number if math.isfinite(number) else UNKNOWN


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = value.text if isinstance(value, Answer) else value
    if isinstance(text, str):
        match = _ISO_DATE.match(text)
        if match:
            try:
                return date.fromisoformat(match.group(1))
            except ValueError:
                return None
    return None


def to_number(value: Any) -> Any:
    """A float, or UNKNOWN for anything that isn't one."""
    if value is UNKNOWN or isinstance(value, Repeat):
        return UNKNOWN
    if isinstance(value, Answer):
        return UNKNOWN if value.missing else _parse_number(value.text)
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, int | float):
        try:
            number = float(value)
        except OverflowError:
            return UNKNOWN
        return number if not math.isnan(number) else UNKNOWN
    if isinstance(value, date):
        return float((_as_date(value) - _EPOCH).days)  # type: ignore[operator]
    if isinstance(value, str):
        return _parse_number(value) if value.strip() else UNKNOWN
    return UNKNOWN


def to_bool(value: Any) -> Any:
    """True, False or UNKNOWN, XPath's boolean() with blanks unknown."""
    if value is UNKNOWN:
        return UNKNOWN
    if isinstance(value, bool):
        return value
    if isinstance(value, Answer):
        return UNKNOWN if value.missing else True
    if isinstance(value, Repeat):
        return bool(value.items)
    if isinstance(value, int | float):
        return value != 0 and not math.isnan(value)
    if isinstance(value, str):
        return value != ""
    if isinstance(value, date):
        return True
    return UNKNOWN


def _as_bool_literal(value: Any) -> Any:
    """Boolean meaning of an answer or value when compared with true() or false()."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        if math.isnan(value):
            return UNKNOWN
        if value == 1:
            return True
        if value == 0:
            return False
        return UNKNOWN
    if isinstance(value, Answer | str):
        if isinstance(value, Answer) and value.missing:
            return UNKNOWN
        text = (value.text if isinstance(value, Answer) else value).strip().lower()
        if text in ("true", "1", "yes"):
            return True
        if text in ("false", "0", "no"):
            return False
        return UNKNOWN
    return UNKNOWN


def _matches_dk_literal(raw: Any, literal: Any) -> bool:
    if literal is UNKNOWN or isinstance(literal, bool | Answer | Repeat):
        return False
    raw_text = str(raw).strip()
    lit_text = str(literal).strip()
    if not raw_text or not lit_text:
        return False
    if raw_text.lower() == lit_text.lower():
        return True
    raw_num, lit_num = _parse_number(raw_text), _parse_number(lit_text)
    if raw_num is not UNKNOWN and lit_num is not UNKNOWN:
        return bool(raw_num == lit_num)
    return False


def to_text(value: Any) -> Any:
    if value is UNKNOWN or isinstance(value, Repeat):
        return UNKNOWN
    if isinstance(value, Answer):
        return UNKNOWN if value.missing else value.text
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return str(int(value))
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _is_texty(value: Any) -> bool:
    return isinstance(value, Answer | str)


def _compare(op: ast.cmpop, left: Any, right: Any) -> Any:
    if left is UNKNOWN or right is UNKNOWN:
        return UNKNOWN
    if isinstance(left, Repeat) or isinstance(right, Repeat):
        return UNKNOWN
    # `${q} = ''` / `${q} != ''`: the one comparison that reads a blank.
    for answer, other in ((left, right), (right, left)):
        is_empty_text = isinstance(other, str) and other == ""
        if isinstance(answer, Answer) and is_empty_text and isinstance(op, ast.Eq | ast.NotEq):
            empty = answer.missing and not answer.dk
            return empty if isinstance(op, ast.Eq) else not empty
        # An explicit `${q} = 'dont_know'` (or `= -99`) matches that DK choice;
        # every other comparison with a DK answer stays UNKNOWN.
        if (
            isinstance(answer, Answer)
            and answer.dk
            and isinstance(op, ast.Eq)
            and _matches_dk_literal(answer.raw, other)
        ):
            return True
    if any(isinstance(side, Answer) and side.missing for side in (left, right)):
        return UNKNOWN

    if isinstance(left, bool) or isinstance(right, bool):
        a, b = _as_bool_literal(left), _as_bool_literal(right)
        if a is UNKNOWN or b is UNKNOWN or not isinstance(op, ast.Eq | ast.NotEq):
            return UNKNOWN
        return (a == b) if isinstance(op, ast.Eq) else (a != b)

    if isinstance(left, date) or isinstance(right, date):
        a_date, b_date = _as_date(left), _as_date(right)
        if a_date is None or b_date is None:
            return UNKNOWN
        return _apply(op, a_date, b_date)

    if isinstance(left, int | float) or isinstance(right, int | float):
        a, b = to_number(left), to_number(right)
        if a is UNKNOWN or b is UNKNOWN:
            return UNKNOWN
        return _apply(op, a, b)

    if _is_texty(left) and _is_texty(right):
        a_text, b_text = to_text(left).strip(), to_text(right).strip()
        a, b = _parse_number(a_text), _parse_number(b_text)
        if a is not UNKNOWN and b is not UNKNOWN:
            return _apply(op, a, b)
        if isinstance(op, ast.Eq | ast.NotEq):
            return _apply(op, a_text, b_text)
        a_date, b_date = _as_date(a_text), _as_date(b_text)
        if a_date is not None and b_date is not None:
            return _apply(op, a_date, b_date)
        return UNKNOWN
    return UNKNOWN


def _apply(op: ast.cmpop, a: Any, b: Any) -> bool:
    if isinstance(op, ast.Eq):
        return bool(a == b)
    if isinstance(op, ast.NotEq):
        return bool(a != b)
    if isinstance(op, ast.Lt):
        return bool(a < b)
    if isinstance(op, ast.LtE):
        return bool(a <= b)
    if isinstance(op, ast.Gt):
        return bool(a > b)
    return bool(a >= b)


def _days(value: Any) -> Any:
    """A date answer as a day number, next to a date: `today() - ${visit_date}`."""
    if isinstance(value, Answer) and value.missing:
        return value
    parsed = _as_date(value)
    return parsed if parsed is not None else value


def _arithmetic(op: ast.operator, left: Any, right: Any) -> Any:
    if left is UNKNOWN or right is UNKNOWN:
        return UNKNOWN
    if isinstance(left, Repeat) or isinstance(right, Repeat):
        return UNKNOWN
    if any(isinstance(side, Answer) and side.missing for side in (left, right)):
        return UNKNOWN

    left_date, right_date = _as_date(left), _as_date(right)
    if isinstance(op, ast.Sub) and left_date is not None and right_date is not None:
        return float((left_date - right_date).days)
    if isinstance(op, ast.Add | ast.Sub) and (isinstance(left, date) or isinstance(right, date)):
        if isinstance(left, date) and right_date is None:
            delta = to_number(right)
            if delta is UNKNOWN or not math.isfinite(delta):
                return UNKNOWN
            offset = delta if isinstance(op, ast.Add) else -delta
            try:
                return left + timedelta(days=round(offset))
            except (OverflowError, ValueError):
                return UNKNOWN
        if isinstance(right, date) and isinstance(op, ast.Add) and left_date is None:
            delta = to_number(left)
            if delta is UNKNOWN or not math.isfinite(delta):
                return UNKNOWN
            try:
                return right + timedelta(days=round(delta))
            except (OverflowError, ValueError):
                return UNKNOWN

    if isinstance(left, date) or isinstance(right, date):
        left, right = _days(left), _days(right)
    a, b = to_number(left), to_number(right)
    if a is UNKNOWN or b is UNKNOWN:
        return UNKNOWN
    try:
        if isinstance(op, ast.Add):
            result = a + b
        elif isinstance(op, ast.Sub):
            result = a - b
        elif isinstance(op, ast.Mult):
            result = a * b
        elif isinstance(op, ast.Div):
            if b == 0:  # XPath: x div 0 is +/- infinity, 0 div 0 is NaN
                return UNKNOWN if a == 0 else math.copysign(math.inf, a)
            result = a / b
        else:
            if b == 0 or not math.isfinite(a):
                return UNKNOWN
            result = a if not math.isfinite(b) else math.fmod(a, b)  # XPath mod keeps dividend sign
    except OverflowError:
        return UNKNOWN
    return UNKNOWN if math.isnan(result) else result


# --------------------------------------------------------------------------
# Functions
# --------------------------------------------------------------------------


def _items(value: Any) -> list[Any] | None:
    """The answers an aggregate reads, or None if one of them is unknown."""
    if isinstance(value, Repeat):
        if any(isinstance(item, Answer) and item.dk for item in value.items):
            return None
        return [item for item in value.items if not (isinstance(item, Answer) and item.missing)]
    if value is UNKNOWN or (isinstance(value, Answer) and value.missing):
        return None
    return [value]


def _selected(answer: Any, choice: Any) -> Any:
    code = to_text(choice)
    if code is UNKNOWN:
        return UNKNOWN
    if isinstance(answer, Answer) and answer.dk:
        tokens = str(answer.raw).strip().lower().split()
        return True if code.strip().lower() in tokens else UNKNOWN
    text = to_text(answer)
    if text is UNKNOWN:
        return UNKNOWN
    return code.strip() in text.split()


def _count_selected(answer: Any) -> Any:
    text = to_text(answer)
    return UNKNOWN if text is UNKNOWN else float(len(text.split()))


def _if(condition: Any, when_true: Any, when_false: Any) -> Any:
    truth = to_bool(condition)
    if truth is UNKNOWN:
        return UNKNOWN
    return when_true if truth else when_false


def _coalesce(*values: Any) -> Any:
    for value in values:
        if value is UNKNOWN or (isinstance(value, Answer) and value.missing and not value.dk):
            continue
        if isinstance(value, str) and value == "":
            continue
        return value
    return values[-1]


def _round(value: Any, digits: Any = 0) -> Any:
    number, places = to_number(value), to_number(digits)
    if number is UNKNOWN or places is UNKNOWN or not math.isfinite(places):
        return UNKNOWN
    if not math.isfinite(number):
        return number
    places_int = int(places)
    if places_int < -15 or places_int > 15:
        return UNKNOWN
    try:
        factor = 10.0**places_int
        scaled = number * factor
        if not math.isfinite(scaled):
            return UNKNOWN
        return math.floor(scaled + 0.5) / factor  # XPath rounds half up
    except (OverflowError, ZeroDivisionError):
        return UNKNOWN


def _unary(fn: Callable[[float], float]) -> Callable[[Any], Any]:
    def apply(value: Any) -> Any:
        number = to_number(value)
        return UNKNOWN if number is UNKNOWN else fn(number)

    return apply


def _extreme(pick: Callable[..., float]) -> Callable[..., Any]:
    def apply(*values: Any) -> Any:
        numbers: list[float] = []
        for value in values:
            items = _items(value)
            if items is None:
                return UNKNOWN
            for item in items:
                number = to_number(item)
                if number is UNKNOWN:
                    return UNKNOWN
                numbers.append(number)
        return pick(numbers) if numbers else UNKNOWN

    return apply


def _sum(value: Any) -> Any:
    items = _items(value)
    if items is None:
        return UNKNOWN
    total = 0.0
    for item in items:
        number = to_number(item)
        if number is UNKNOWN:
            return UNKNOWN
        total += number
    return total


def _count(value: Any) -> Any:
    if isinstance(value, Repeat):
        return float(
            sum(1 for item in value.items if not (isinstance(item, Answer) and item.missing))
        )
    if value is UNKNOWN:
        return UNKNOWN
    return 0.0 if isinstance(value, Answer) and value.missing else 1.0


def _string_length(value: Any) -> Any:
    text = to_text(value)
    return UNKNOWN if text is UNKNOWN else float(len(text))


def _text_test(test: Callable[[str, str], bool]) -> Callable[[Any, Any], Any]:
    def apply(value: Any, part: Any) -> Any:
        text, piece = to_text(value), to_text(part)
        if text is UNKNOWN or piece is UNKNOWN:
            return UNKNOWN
        return test(text, piece)

    return apply


@functools.lru_cache(maxsize=256)
def compile_regex_pattern(source: str) -> Any:
    if len(source) > _MAX_REGEX:
        raise FormulaError(f"regex() patterns are limited to {_MAX_REGEX} characters.")
    try:
        return safe_regex.compile(source)
    except safe_regex.error as exc:
        raise FormulaError(f"regex() can't read the pattern: {exc}") from None


def _regex(value: Any, pattern: Any) -> Any:
    """
    The `regex` module, not `re`: it takes a timeout, so one pattern that
    backtracks without end can't stall a pull or a preview.
    """
    text, source = to_text(value), to_text(pattern)
    if text is UNKNOWN or source is UNKNOWN:
        return UNKNOWN
    compiled = compile_regex_pattern(source)
    try:
        return compiled.search(text[:_MAX_REGEX_INPUT], timeout=_REGEX_TIMEOUT_SECONDS) is not None
    except TimeoutError:
        raise FormulaTimeoutError(
            "regex() took too long on an answer: simplify the pattern (nested repeats such as "
            "(a|aa)+ make it backtrack)."
        ) from None


def _date(value: Any) -> Any:
    if isinstance(value, Answer) and value.missing:
        return UNKNOWN
    parsed = _as_date(value)
    return UNKNOWN if parsed is None else parsed


def _number(value: Any) -> Any:
    return to_number(value)


def _int(value: Any) -> Any:
    number = to_number(value)
    if number is UNKNOWN or not math.isfinite(number):
        return UNKNOWN
    return float(math.trunc(number))


FUNCTIONS: dict[str, Callable[..., Any]] = {
    "selected": _selected,
    "count_selected": _count_selected,
    "if_": _if,
    "coalesce": _coalesce,
    "number": _number,
    "int": _int,
    "round": _round,
    "abs": _unary(abs),
    "min": _extreme(min),
    "max": _extreme(max),
    "sum": _sum,
    "count": _count,
    "string_length": _string_length,
    "contains": _text_test(lambda text, part: part in text),
    "starts_with": _text_test(lambda text, part: text.startswith(part)),
    "ends_with": _text_test(lambda text, part: text.endswith(part)),
    "regex": _regex,
    "date": _date,
}
# Functions that read the evaluation context: see _Walker._call.
CONTEXT_FUNCTIONS = frozenset({"today", "dont_know", "is_blank"})
KNOWN_FUNCTIONS = frozenset(FUNCTIONS) | CONTEXT_FUNCTIONS
_ARITY: dict[str, tuple[int, float]] = {
    "selected": (2, 2),
    "count_selected": (1, 1),
    "if_": (3, 3),
    "coalesce": (2, math.inf),
    "number": (1, 1),
    "int": (1, 1),
    "round": (1, 2),
    "abs": (1, 1),
    "min": (1, math.inf),
    "max": (1, math.inf),
    "sum": (1, 1),
    "count": (1, 1),
    "string_length": (1, 1),
    "contains": (2, 2),
    "starts_with": (2, 2),
    "ends_with": (2, 2),
    "regex": (2, 2),
    "date": (1, 1),
    "today": (0, 0),
    "dont_know": (1, 1),
    "is_blank": (1, 1),
}


# --------------------------------------------------------------------------
# Evaluating
# --------------------------------------------------------------------------


class _Walker:
    def __init__(self, names: Mapping[str, Any], context: Context):
        self.names = names
        self.context = context

    def value(self, node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return self.value(node.body)
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            return self.names[node.id]
        if isinstance(node, ast.BoolOp):
            return self._boolop(node)
        if isinstance(node, ast.UnaryOp):
            operand = self.value(node.operand)
            if isinstance(node.op, ast.Not):
                truth = to_bool(operand)
                return UNKNOWN if truth is UNKNOWN else not truth
            number = to_number(operand)
            if number is UNKNOWN:
                return UNKNOWN
            return -number if isinstance(node.op, ast.USub) else number
        if isinstance(node, ast.BinOp):
            return _arithmetic(node.op, self.value(node.left), self.value(node.right))
        if isinstance(node, ast.Compare):
            return _compare(node.ops[0], self.value(node.left), self.value(node.comparators[0]))
        if isinstance(node, ast.Call):
            assert isinstance(node.func, ast.Name)
            func_name = node.func.id
            if func_name == "if_":
                truth = to_bool(self.value(node.args[0]))
                if truth is UNKNOWN:
                    return UNKNOWN
                return self.value(node.args[1] if truth else node.args[2])
            if func_name == "coalesce":
                last: Any = UNKNOWN
                for arg in node.args:
                    last = self.value(arg)
                    if last is UNKNOWN or (
                        isinstance(last, Answer) and last.missing and not last.dk
                    ):
                        continue
                    if isinstance(last, str) and last == "":
                        continue
                    return last
                return last
            args = [self.value(arg) for arg in node.args]
            return self._call(func_name, args)
        raise FormulaError("The formula uses something XLSForm checks can't do.")

    def _boolop(self, node: ast.BoolOp) -> Any:
        is_and = isinstance(node.op, ast.And)
        result: Any = is_and  # and: True until proven otherwise; or: False
        for operand in node.values:
            truth = to_bool(self.value(operand))
            if truth is UNKNOWN:
                result = UNKNOWN
            elif truth is not is_and:  # a False in `and`, a True in `or` decides it
                return truth
        return result

    def _call(self, name: str, args: list[Any]) -> Any:
        if name == "today":
            return self.context.today
        if name == "dont_know":
            return _dont_know(args[0])
        if name == "is_blank":
            return self._is_blank(args[0])
        return FUNCTIONS[name](*args)

    def _is_blank(self, value: Any) -> Any:
        if not isinstance(value, Answer):
            return UNKNOWN
        if not value.missing or value.dk:
            return False
        shown = self.context.shown(value.name) if self.context.shown else None
        return shown is True  # can't tell whether it was asked: not blank


def _dont_know(value: Any) -> Any:
    if isinstance(value, Answer):
        return value.dk
    if isinstance(value, Repeat):
        return any(isinstance(item, Answer) and item.dk for item in value.items)
    return UNKNOWN


def evaluate_value(formula: Formula, names: Mapping[str, Any], context: Context) -> Any:
    """A formula's value with question names already bound (alias -> value)."""
    return _Walker(names, context).value(formula.tree)


def evaluate_truth(formula: Formula, names: Mapping[str, Any], context: Context) -> Any:
    """True, False or UNKNOWN."""
    return to_bool(evaluate_value(formula, names, context))


# --------------------------------------------------------------------------
# Answers
# --------------------------------------------------------------------------


def make_answer(name: str, raw: Any, context: Context) -> Answer:
    if raw is None or isinstance(raw, dict | list):
        return Answer(name=name, raw=raw, text="")
    text = ("true" if raw else "false") if isinstance(raw, bool) else str(raw).strip()
    if text and is_dk_value(
        raw,
        context.dk_codes,
        context.dk_tokens,
        split_multiple=False,
        text_answers=context.dk_text_answers if name in context.text_questions else (),
    ):
        return Answer(name=name, raw=raw, text="", dk=True)
    return Answer(name=name, raw=raw, text=text)


def _collect(
    data: Mapping[str, Any], name: str, *, skip_key: str | None = None
) -> list[Any] | None:
    """Every answer to ``name`` inside the repeats under ``data``; None if none hold it."""
    found: list[Any] | None = None
    for list_key, value in data.items():
        if list_key.startswith("_") or (skip_key is not None and list_key == skip_key):
            continue
        if not isinstance(value, list):
            continue
        for entry in value:
            if not isinstance(entry, dict):
                continue
            answer, key = find_answer(entry, name)
            if key is not None and not isinstance(answer, list):
                found = (found or []) + [answer]
                continue
            nested = _collect(entry, name, skip_key=skip_key)
            if nested is not None:
                found = (found or []) + nested
    return found


def bind(
    name: str,
    submission: Mapping[str, Any],
    context: Context,
    entry: Mapping[str, Any] | None = None,
    *,
    roster_name: str | None = None,
    roster_key: str | None = None,
) -> tuple[Any, str | None]:
    """
    The value a ``${name}`` reads, and the submission key it came from.

    Inside a repeat entry, the entry's own answers come first. An answer that
    belongs to that repeat and was omitted from the entry is blank for that
    entry -- never borrowed from sibling entries. A name found nowhere at that
    level is looked for in repeats below (or other repeats): an answer per
    entry, for the aggregate functions.
    """
    if entry is not None:
        raw, key = find_answer(entry, name)
        if key is not None:
            if isinstance(raw, list):
                return Repeat(name, tuple(item for item in raw if isinstance(item, dict))), key
            return make_answer(name, raw, context), key
        if roster_name and context.question_repeats.get(name) == roster_name:
            return Answer(name=name, raw=None, text=""), None

    raw, key = find_answer(submission, name)
    if key is not None:
        if isinstance(raw, list):  # a repeat itself: its entries
            return Repeat(name, tuple(item for item in raw if isinstance(item, dict))), key
        return make_answer(name, raw, context), key

    if entry is not None:
        nested = _collect(entry, name)
        if nested is not None:
            return Repeat(name, tuple(make_answer(name, raw, context) for raw in nested)), None
        other_repeats = _collect(submission, name, skip_key=roster_key)
        if other_repeats is not None:
            return (
                Repeat(name, tuple(make_answer(name, raw, context) for raw in other_repeats)),
                None,
            )
        owner = context.question_repeats.get(name)
        if name in context.repeat_questions and owner is not None and owner != roster_name:
            return Repeat(name, ()), None
        return Answer(name=name, raw=None, text=""), None

    values = _collect(submission, name)
    if values is not None:
        return Repeat(name, tuple(make_answer(name, raw, context) for raw in values)), None
    if name in context.repeat_questions:
        return Repeat(name, ()), None
    return Answer(name=name, raw=None, text=""), None


def raw_value(value: Any) -> Any:
    """What a bound value looked like in the submission, for a flag's record."""
    if isinstance(value, Answer):
        return value.raw
    if isinstance(value, Repeat):
        if all(isinstance(item, dict) for item in value.items):
            return f"{len(value.items)} entries"
        return [item.raw for item in value.items if isinstance(item, Answer)]
    return value


def format_number(number: float) -> str:
    if math.isinf(number):
        return "∞" if number > 0 else "-∞"
    rounded = round(number, 2)
    if rounded == int(rounded) and abs(rounded) < 1e15:
        return f"{int(rounded):,}"
    return f"{rounded:,.2f}".rstrip("0").rstrip(".")


def _choice_label(answer: Answer, labels: Mapping[str, str] | None) -> str | None:
    """The labels of the options picked; None when none of them is in the form."""
    if not labels:
        return None
    if answer.text in labels:
        return labels[answer.text]
    codes = answer.text.split()
    if not any(code in labels for code in codes):
        return None
    text = ", ".join(labels.get(code, code) for code in codes)
    return text if len(text) <= _MAX_LABELS else text[: _MAX_LABELS - 1] + "…"


def format_value(value: Any, context: Context | None = None) -> str:
    """An answer or computed value as a reviewer reads it in a message."""
    if value is UNKNOWN:
        return "?"
    if isinstance(value, Answer):
        if value.dk:
            return "don't know"
        if value.missing:
            return "blank"
        if context is not None:
            shown = context.display(value) if context.display is not None else None
            shown = shown or _choice_label(value, context.choice_labels.get(value.name))
            if shown is not None:
                return shown
        number = _parse_number(value.text)
        if number is not UNKNOWN and not _ISO_DATE.match(value.text):
            return format_number(number)
        return value.text if len(value.text) <= 80 else value.text[:77] + "…"
    if isinstance(value, Repeat):
        shown = [format_value(item, context) for item in value.items[:5]]
        if all(isinstance(item, dict) for item in value.items):
            return f"{len(value.items)} entries"
        more = f" (+{len(value.items) - 5} more)" if len(value.items) > 5 else ""
        return ", ".join(shown) + more if shown else "none"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int | float):
        try:
            number = float(value)
        except OverflowError:
            return "?"
        return "?" if math.isnan(number) else format_number(number)
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def names_of(expression: str) -> list[str]:
    return references(expression or "")
