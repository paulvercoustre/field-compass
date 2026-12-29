"""
One interview, the way Kobo runs a form: question by question, with skip
logic, choice filters, constraints, calculations and repeats, answered by a
respondent (``pretest/respondents.py``).

The answers come out keyed as Kobo keys a submission, so the quality checks
read them as they would a real one.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol

from forms.schema import Choice, FormSchema, Question
from linter.questions import enclosing_relevants, is_answerable
from pretest.expressions import Unreadable, as_text, constants, evaluate, holds, names_read
from rules.validate import repeat_of

# Filled in by the phone. The interview's own times are set by the report.
_FILLED = {
    "start": "{today}T10:00:00.000+00:00",
    "end": "{today}T10:40:00.000+00:00",
    "today": "{today}",
    "username": "pretest",
    "deviceid": "pretest",
    "phonenumber": "0000000000",
    "email": "pretest@example.org",
}
# Of those, what no interview here can tell: conditions on them aren't judged.
_UNKNOWABLE = frozenset(
    {"username", "deviceid", "subscriberid", "simserial", "phonenumber", "email", "hidden"}
    | {"start", "end", "start-geopoint", "background-geopoint"}
)
MAX_ENTRIES = 3
# Entries asked of a repeat whose form sets how many, however many that is.
_MAX_COUNTED = 50


class TooLong(Exception):
    """An interview was still going at the interviewer's deadline."""


@dataclass(frozen=True)
class Item:
    """A question with everything the interview reads about it."""

    question: Question
    key: str  # its key in a submission
    group_gates: tuple[str, ...]
    choices: tuple[Choice, ...]
    choice_filter: str | None

    @property
    def name(self) -> str:
        return self.question.name

    @property
    def gates(self) -> tuple[str, ...]:
        own = self.question.relevant
        return (*self.group_gates, own) if own else self.group_gates

    @property
    def expressions(self) -> tuple[str, ...]:
        rest = (self.question.constraint, self.question.calculation, self.choice_filter)
        return (*self.gates, *(text for text in rest if text))

    @property
    def is_calculated(self) -> bool:
        return self.question.type == "calculate"

    @property
    def is_unknowable(self) -> bool:
        """Its value comes from a phone, an account or a file this doesn't have."""
        kind = self.question.type
        return kind.endswith("_from_file") or (
            kind in _UNKNOWABLE and not self.question.calculation
        )

    @property
    def is_asked(self) -> bool:
        """Someone gives an answer to it."""
        return is_answerable(self.question) or self.question.type == "acknowledge"


@dataclass
class Roster:
    """A repeat, and what is asked for each of its entries."""

    name: str
    key: str
    items: list[Item | Roster] = field(default_factory=list)
    count: str | None = None  # how many entries the form asks for, when it says

    def questions(self) -> Iterator[Item]:
        for item in self.items:
            if isinstance(item, Roster):
                yield from item.questions()
            else:
                yield item


class Form:
    """A form laid out for interviewing, from either way it is stored."""

    def __init__(self, schema: FormSchema):
        self.root = Roster(name="", key="")
        self.items: dict[str, Item] = {}
        self.rosters: dict[str, Roster] = {}
        self.parents: dict[str, tuple[str, ...]] = {}  # question or repeat -> repeats around it
        # Only a form with its repeat rows says so: a survey's stored copy leaves them out.
        counts = {
            q.name: str(count)
            for q in schema.questions
            if q.type == "begin_repeat"
            and (count := (q.raw or {}).get("repeat_count")) not in (None, "")
        }
        repeats = {name for q in schema.questions if (name := repeat_of(q))}
        for question in schema.questions:
            if not question.name or question.is_structural or question.name in self.items:
                continue
            path = question.group_path or str((question.raw or {}).get("group_path") or "")
            parts = [part for part in path.split("/") if part]
            chain = [part for part in parts if part in repeats]
            inner = repeat_of(question)
            if inner and inner not in chain:
                chain.append(inner)
            holder = self.root
            for depth, name in enumerate(chain):
                roster = self.rosters.get(name)
                if roster is None:
                    key = "/".join(parts[: parts.index(name) + 1]) if name in parts else name
                    roster = self.rosters[name] = Roster(name=name, key=key, count=counts.get(name))
                    self.parents[name] = tuple(chain[:depth])
                    holder.items.append(roster)
                holder = roster
            item = Item(
                question=question,
                key="/".join([*parts, question.name]),
                group_gates=tuple(dict.fromkeys(enclosing_relevants(schema, question))),
                choices=tuple(schema.choices_for(question)),
                choice_filter=(question.raw or {}).get("choice_filter") or None,
            )
            holder.items.append(item)
            self.items[question.name] = item
            self.parents[question.name] = tuple(chain)

    def closure(self, names: Iterable[str]) -> set[str]:
        """These questions, and every one that decides whether or how they are asked."""
        found: set[str] = set()
        waiting = list(names)
        while waiting:
            name = waiting.pop()
            if name in found:
                continue
            found.add(name)
            for around in (name, *self.parents.get(name, ())):
                if around in self.rosters:
                    waiting.extend(names_read(self.rosters[around].count or ""))
            if name in self.rosters:
                waiting.extend(item.name for item in self.rosters[name].questions())
            elif name in self.items:
                for expression in self.items[name].expressions:
                    waiting.extend(names_read(expression))
        return found

    def mentions(self, names: Iterable[str], extra: Iterable[str] = ()) -> dict[str, list[str]]:
        """For each question, the values the logic of ``names`` (and ``extra``) names with it."""
        found: dict[str, dict[str, None]] = {}
        for name in names:
            item = self.items.get(name)
            for expression in item.expressions if item else ():
                self._mention(found, expression, name)
        for expression in extra:
            self._mention(found, expression, None)
        # A value compared with a calculation matters to the answers it is worked out from.
        calculated = [n for n in found if n in self.items and self.items[n].question.calculation]
        for _ in range(len(calculated)):
            before = sum(map(len, found.values()))
            for name in calculated:
                for read in names_read(self.items[name].question.calculation or ""):
                    found.setdefault(read, {}).update(found[name])
            if sum(map(len, found.values())) == before:
                break
        return {name: list(values) for name, values in found.items()}

    def _mention(self, found: dict[str, dict[str, None]], expression: str, own: str | None) -> None:
        values = dict.fromkeys(constants(expression))
        for name in {*names_read(expression), *([own] if own else [])}:
            found.setdefault(name, {}).update(values)


# The repeat entries around a question, outermost first: (repeat, 1-based entry).
Where = tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class Asked:
    """What a respondent is told when asked."""

    item: Item
    options: tuple[Choice, ...]
    where: Where
    referenced: tuple[str, ...]  # the answers its constraint compares with


class Respondent(Protocol):
    # Whether a refused answer is still what later questions go by.
    insists: bool

    def entries(self, roster: Roster, where: Where) -> int: ...

    def answers(self, asked: Asked) -> Iterable[str]:
        """
        The answers they would give, best first: the form takes the first it
        accepts. None at all leaves the question blank.
        """
        ...


@dataclass(frozen=True)
class Refusal:
    """A question the interview couldn't get past, or an answer the form refused."""

    name: str
    answer: str  # the last one tried
    given: tuple[tuple[str, str], ...]  # the earlier answers its logic read


@dataclass
class Walk:
    """What happened in one interview."""

    data: dict[str, Any] = field(default_factory=dict)
    values: dict[str, str] = field(default_factory=dict)  # by name, the first entry's in a repeat
    shown: set[str] = field(default_factory=set)
    # Whose own condition was false, whether or not the group around them was shown.
    skipped: set[str] = field(default_factory=set)
    blank: list[str] = field(default_factory=list)  # shown, required and not answered
    refused: list[Refusal] = field(default_factory=list)
    no_options: list[Refusal] = field(default_factory=list)
    asked: int = 0


class _Scope:
    """Where a ``${name}`` is looked up: the entry under way, then what is around it."""

    def __init__(self, parent: _Scope | None = None, where: Where = ()):
        self.parent = parent
        self.where = where
        self.values: dict[str, str] = {}
        self.entries: dict[str, list[_Scope]] = {}

    @property
    def entry(self) -> int:
        return self.where[-1][1] if self.where else 1

    def find(self, name: str) -> tuple[bool, str]:
        scope: _Scope | None = self
        while scope is not None:
            if name in scope.values:
                return True, scope.values[name]
            scope = scope.parent
        return False, ""

    def roster(self, name: str) -> list[_Scope]:
        scope: _Scope | None = self
        while scope is not None:
            if name in scope.entries:
                return scope.entries[name]
            scope = scope.parent
        return []


class Interviewer:
    def __init__(self, form: Form, today: date, language: str | None = None):
        self.form = form
        self.today = today
        self.language = language
        # (question, what about it) -> the expression that couldn't be read.
        self.unreadable: dict[tuple[str, str], str] = {}
        # A long list filtered by the same answers gives the same options.
        self._filtered: dict[tuple[Any, ...], tuple[Choice, ...]] = {}
        self._calculating: set[str] = set()
        # When to give up, by time.monotonic(): set for a form from someone we
        # don't know. Its calculations and repeats can make one interview endless.
        self.deadline: float | None = None

    def _check_time(self) -> None:
        if self.deadline is not None and time.monotonic() > self.deadline:
            raise TooLong

    def run(
        self,
        respondent: Respondent,
        *,
        only: Collection[str] | None = None,
        enforce: bool = True,
    ) -> Walk:
        """
        One interview. ``only``: ask just these questions, for a search that
        needs no others. ``enforce=False`` accepts answers a constraint refuses.
        """
        walk = Walk()
        self._ask_all(self.form.root, _Scope(), walk, walk.data, respondent, only, enforce)
        return walk

    def _ask_all(
        self,
        roster: Roster,
        scope: _Scope,
        walk: Walk,
        data: dict[str, Any],
        respondent: Respondent,
        only: Collection[str] | None,
        enforce: bool,
    ) -> None:
        for item in roster.items:
            self._check_time()
            if isinstance(item, Roster):
                if only is not None and not any(q.name in only for q in item.questions()):
                    continue
                entries: list[dict[str, Any]] = []
                scopes = scope.entries.setdefault(item.name, [])
                for number in range(1, self._entries(item, scope, respondent) + 1):
                    inner = _Scope(scope, (*scope.where, (item.name, number)))
                    scopes.append(inner)
                    entry: dict[str, Any] = {}
                    self._ask_all(item, inner, walk, entry, respondent, only, enforce)
                    if entry:
                        entries.append(entry)
                    else:
                        scopes.pop()  # nothing in it was asked
                if entries:
                    data[item.key] = entries
                continue
            if only is not None and item.name not in only:
                continue
            refusals = len(walk.refused)
            answer = self._ask(item, scope, walk, respondent, enforce)
            scope.values[item.name] = answer
            if respondent.insists and len(walk.refused) > refusals:
                # Later questions still go by what they said: one refusal isn't several.
                scope.values[item.name] = walk.refused[-1].answer
            if answer != "":
                data[item.key] = answer
                walk.values.setdefault(item.name, answer)

    def _entries(self, roster: Roster, scope: _Scope, respondent: Respondent) -> int:
        """How many entries of a repeat are filled in: the form's number when it sets one."""
        if roster.count is None:
            return respondent.entries(roster, scope.where)
        try:
            value = evaluate(
                roster.count,
                lambda name: self._lookup(name, scope),
                today=self.today,
                position=scope.entry,
            )
            counted = min(max(int(float(as_text(value) or 0)), 0), _MAX_COUNTED)
        except (Unreadable, ValueError, OverflowError):
            self.unreadable.setdefault((roster.name, "repeat count"), roster.count)
            return respondent.entries(roster, scope.where)
        # Entries a played person has nothing to say about are theirs, not the form's, to miss.
        return (
            min(counted, respondent.entries(roster, scope.where)) if respondent.insists else counted
        )

    def _ask(
        self, item: Item, scope: _Scope, walk: Walk, respondent: Respondent, enforce: bool
    ) -> str:
        kind = item.question.type
        if kind in _FILLED:
            return _FILLED[kind].format(today=self.today.isoformat())
        if not self._shown(item, scope, walk):
            return ""
        walk.shown.add(item.name)
        if item.is_calculated:
            return self._calculated(item, scope)
        if not item.is_asked:
            return ""
        walk.asked += 1

        if item.question.calculation:  # filled in by the form, for the enumerator to see
            return self._calculated(item, scope)

        # Whatever the form allows, when it isn't enforced: options it filtered out too.
        options = self._options(item, scope) if enforce else item.choices
        if item.choices and not options:
            walk.no_options.append(self._refusal(item, "", item.choice_filter, scope))
            if item.question.required:
                walk.blank.append(item.name)
            return ""
        constraint = item.question.constraint
        referenced = tuple(
            value
            for name in names_read(constraint or "")
            if isinstance(value := self._try_lookup(name, scope), str) and value
        )
        tried = None
        for answer in respondent.answers(Asked(item, options, scope.where, referenced)):
            tried = answer
            if not enforce or self._accepts(item, answer, scope):
                return answer
        if tried is not None:
            walk.refused.append(self._refusal(item, tried, constraint, scope))
        if item.question.required:
            walk.blank.append(item.name)
        return ""

    def _refusal(self, item: Item, answer: str, expression: str | None, scope: _Scope) -> Refusal:
        given = tuple(
            (name, value)
            for name in names_read(expression or "")
            if isinstance(value := self._try_lookup(name, scope), str)
        )
        return Refusal(item.name, answer, given)

    # --- the form's logic -------------------------------------------------

    def _shown(self, item: Item, scope: _Scope, walk: Walk | None = None) -> bool:
        own = item.question.relevant
        shown = not own or self._holds(item, "skip logic", own, scope)
        if not shown and walk is not None:
            walk.skipped.add(item.name)
        return shown and all(
            self._holds(item, "skip logic", gate, scope) for gate in item.group_gates
        )

    def _holds(self, item: Item, what: str, expression: str, scope: _Scope, **more: Any) -> bool:
        """An expression that can't be read is taken to hold, and noted."""
        self._check_time()
        try:
            return holds(
                expression,
                lambda name: self._lookup(name, scope),
                today=self.today,
                position=scope.entry,
                functions=self._functions(scope),
                **more,
            )
        except Unreadable:
            self.unreadable.setdefault((item.name, what), expression)
            return True

    def _functions(self, scope: _Scope) -> dict[str, Callable[..., Any]]:
        """The functions that read the form or the repeat under way."""

        def choice_name(code: Any, question: Any) -> str:
            name = str(question).strip().removeprefix("${").removesuffix("}").rsplit("/", 1)[-1]
            item = self.form.items.get(name)
            if item is None or not item.choices:
                raise Unreadable(f"no choices for {name}")
            return next(
                (c.label_for(self.language) for c in item.choices if c.name == str(code)), ""
            )

        def indexed_repeat(answers: Any, _roster: Any, number: Any) -> str:
            place = int(float(as_text(number)))
            if not isinstance(answers, list):
                raise Unreadable("indexed-repeat() of something that isn't in a repeat")
            return answers[place - 1] if 0 < place <= len(answers) else ""

        return {"choice_name": choice_name, "indexed_repeat": indexed_repeat}

    def accepts(self, name: str, answer: str) -> bool:
        """Whether a question's constraint takes this answer, with nothing else answered."""
        return self._accepts(self.form.items[name], answer, _Scope())

    def _accepts(self, item: Item, answer: str, scope: _Scope) -> bool:
        constraint = item.question.constraint
        if not constraint or answer == "":
            return True
        return self._holds(item, "constraint", constraint, scope, current=answer)

    def options_given(self, name: str, answers: dict[str, str]) -> tuple[Choice, ...]:
        """The options left on a question's list after these answers alone."""
        scope = _Scope()
        scope.values.update(answers)
        return self._options(self.form.items[name], scope)

    def _options(self, item: Item, scope: _Scope) -> tuple[Choice, ...]:
        rule = item.choice_filter
        if not rule or not item.choices:
            return item.choices
        read = [self._try_lookup(name, scope) for name in names_read(rule)]
        key = (item.name, *(value if isinstance(value, str) else None for value in read))
        if key in self._filtered:
            return self._filtered[key]
        kept = []
        for choice in item.choices:
            columns = {**choice.columns(), "name": choice.name}
            if self._holds(item, "choice filter", rule, scope, columns=columns):
                kept.append(choice)
            if (item.name, "choice filter") in self.unreadable:
                return item.choices
        self._filtered[key] = tuple(kept)
        return self._filtered[key]

    def _calculated(self, item: Item, scope: _Scope) -> str:
        expression = item.question.calculation
        if not expression:
            return ""
        self._check_time()
        try:
            return as_text(
                evaluate(
                    expression,
                    lambda name: self._lookup(name, scope),
                    today=self.today,
                    position=scope.entry,
                    functions=self._functions(scope),
                )
            )
        except Unreadable:
            self.unreadable.setdefault((item.name, "calculation"), expression)
            return ""

    def _try_lookup(self, name: str, scope: _Scope) -> Any:
        try:
            return self._lookup(name, scope)
        except Unreadable:
            return None

    def _lookup(self, name: str, scope: _Scope) -> Any:
        """An answer as text, or a list: a repeat's entries, or its answers read from outside."""
        name = name.rsplit("/", 1)[-1]
        found, value = scope.find(name)
        if found:
            return value
        if name in self.form.rosters:
            return [inner.values for inner in scope.roster(name)]
        item = self.form.items.get(name)
        if item is None:
            raise Unreadable(f"no question {name}")
        parents = self.form.parents[name]
        if parents and not self._inside(scope, parents[-1]):
            return [inner.find(name)[1] for inner in scope.roster(parents[-1])]
        # A calculation further down the form is worked out when it is read,
        # as the form keeps every calculation up to date.
        if item.is_calculated and name not in self._calculating:
            self._calculating.add(name)
            try:
                return self._calculated(item, scope) if self._shown(item, scope) else ""
            finally:
                self._calculating.discard(name)
        return ""  # not asked yet

    def _inside(self, scope: _Scope, roster: str) -> bool:
        current: _Scope | None = scope
        while current is not None and current.parent is not None:
            if current in current.parent.entries.get(roster, []):
                return True
            current = current.parent
        return False
