"""
Checking a formula check against the form before it is saved.

Errors stop a save: a formula that can't be read, a question the form doesn't
have, a choice its list doesn't have (``'dk'`` where the list says
``dont_know``), a repeat question read outside its repeat. Warnings don't:
``=`` on a select_multiple, arithmetic on a question that isn't a number.
Every message says what to write instead, for a person in the editor and for
an assistant writing checks over MCP alike.
"""

from __future__ import annotations

import ast
import difflib
from dataclasses import dataclass, field
from typing import Any

from forms.schema import FormSchema, Question
from rules.formula import AGGREGATES, Formula, FormulaError, compile_formula, compile_regex_pattern
from rules.messages import Template, compile_template

NUMERIC_TYPES = frozenset({"integer", "decimal", "range", "calculate"})
DATE_TYPES = frozenset({"date", "datetime", "today", "start", "end"})
SELECT_TYPES = frozenset(
    {"select_one", "select_multiple", "rank", "select_one_from_file", "select_multiple_from_file"}
)
MULTI_SELECT_TYPES = frozenset({"select_multiple", "select_multiple_from_file"})
MAX_ROSTER_LENGTH = 255
_MAX_LISTED = 12


@dataclass
class Problem:
    message: str
    where: str = "formula"  # formula | message | roster_name

    def as_dict(self) -> dict[str, str]:
        return {"message": self.message, "where": self.where}


@dataclass
class Report:
    errors: list[Problem] = field(default_factory=list)
    warnings: list[Problem] = field(default_factory=list)
    references: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "errors": [problem.as_dict() for problem in self.errors],
            "warnings": [problem.as_dict() for problem in self.warnings],
            "references": self.references,
        }


def repeat_of(question: Question) -> str | None:
    """The repeat a question sits in; stored sheet rows keep it as `roster_name`."""
    roster = question.repeat_name or (question.raw or {}).get("roster_name")
    return str(roster) if roster else None


def repeat_names(schema: FormSchema) -> set[str]:
    names = {q.name for q in schema.questions if q.type == "begin_repeat" and q.name}
    names.update(r for q in schema.questions if (r := repeat_of(q)))
    return names


def choice_labels(schema: FormSchema, language: str | None) -> dict[str, dict[str, str]]:
    """Each choice question's options, code -> label, for the messages."""
    by_list = {
        name: {c.name: " ".join(c.label_for(language).split()) for c in choices}
        for name, choices in schema.choices_by_list.items()
    }
    return {
        q.name: by_list[q.list_name]
        for q in reversed(schema.questions)  # the first of two questions with one name wins
        if q.name and q.type in SELECT_TYPES and q.list_name in by_list
    }


def _choices(schema: FormSchema, question: Question) -> list[str] | None:
    if question.type not in SELECT_TYPES or not question.list_name:
        return None
    choices = schema.choices_for(question)
    if not choices:
        return None
    codes = [choice.name for choice in choices]
    if question.or_other and "other" not in codes:
        codes.append("other")
    return codes


def _listed(codes: list[str]) -> str:
    shown = ", ".join(f"'{code}'" for code in codes[:_MAX_LISTED])
    return shown + (f" and {len(codes) - _MAX_LISTED} more" if len(codes) > _MAX_LISTED else "")


def validate_check(
    formula: str,
    message: str | None,
    roster_name: str | None,
    schema: FormSchema | None,
) -> Report:
    report = Report()
    if roster_name is not None and not isinstance(roster_name, str):
        report.errors.append(Problem("The repeat name must be text.", "roster_name"))
        roster_name = None
    elif isinstance(roster_name, str):
        roster_name = roster_name.strip() or None
        if roster_name and len(roster_name) > MAX_ROSTER_LENGTH:
            report.errors.append(
                Problem(
                    f"The repeat name is too long (over {MAX_ROSTER_LENGTH} characters).",
                    "roster_name",
                )
            )
            roster_name = None

    try:
        compiled = compile_formula(formula)
    except FormulaError as exc:
        report.errors.append(Problem(str(exc)))
        return report

    template: Template | None = None
    message_names: list[str] = []
    try:
        template = compile_template(message)
        message_names = list(template.names)
    except FormulaError as exc:
        report.errors.append(Problem(str(exc), "message"))

    references = list(compiled.names)
    for name in message_names:
        if name not in references:
            references.append(name)
    report.references = references

    if not compiled.names:
        report.warnings.append(
            Problem("The formula reads no question, so it flags every submission or none.")
        )
    if message is None or (isinstance(message, str) and not message.strip()):
        report.warnings.append(
            Problem("Add a message so reviewers know what to look at.", "message")
        )

    if schema is None or schema.is_empty:
        report.warnings.append(
            Problem(
                "Couldn't check question names and choices: the survey has no stored form. "
                "Refresh the form from Kobo in Survey Settings."
            )
        )
        return report

    _check_roster(schema, roster_name, report)
    for name in references:
        where = "formula" if name in compiled.names else "message"
        _check_reference(schema, name, where, report)
    _check_usage(schema, compiled.tree, compiled.aliases, roster_name, report, where="formula")
    if template is not None:
        _check_template_usage(schema, template, roster_name, report)
    return report


def _check_template_usage(
    schema: FormSchema, template: Template, roster_name: str | None, report: Report
) -> None:
    seen: set[str] = set()

    def once(key: str, problem: Problem, errors: bool) -> None:
        if key in seen:
            return
        seen.add(key)
        problem.where = "message"
        (report.errors if errors else report.warnings).append(problem)

    for part in template.parts:
        if isinstance(part, str):
            continue
        kind, payload = part
        if kind == "ref":
            target = schema.get(payload)
            if target is not None:
                _check_repeat_use(target, roster_name, once)
        elif kind == "calc":
            calc: Formula = payload
            _check_usage(schema, calc.tree, calc.aliases, roster_name, report, where="message")


def _all_names(schema: FormSchema) -> list[str]:
    return [q.name for q in schema.questions if q.name]


def _check_roster(schema: FormSchema, roster_name: str | None, report: Report) -> None:
    if not roster_name:
        return
    repeats = repeat_names(schema)
    if roster_name not in repeats:
        hint = difflib.get_close_matches(roster_name, sorted(repeats), n=1)
        known = f" The form's repeats are: {', '.join(sorted(repeats))}." if repeats else ""
        guess = f" Did you mean `{hint[0]}`?" if hint else ""
        report.errors.append(
            Problem(f"`{roster_name}` isn't a repeat in this form.{guess}{known}", "roster_name")
        )


def _check_reference(schema: FormSchema, name: str, where: str, report: Report) -> None:
    question = schema.get(name)
    if question is None and name in repeat_names(schema):
        return  # a repeat stored without its begin_repeat row: count(${name}) reads it
    if question is None:
        guess = difflib.get_close_matches(name, _all_names(schema), n=1, cutoff=0.6)
        hint = f" Did you mean `${{{guess[0]}}}`?" if guess else ""
        report.errors.append(Problem(f"The form has no question `{name}`.{hint}", where))
        return
    if question.type == "begin_group":
        report.errors.append(
            Problem(f"`{name}` is a group, not a question: refer to a question inside it.", where)
        )


def _check_call(
    node: ast.Call,
    function: str,
    schema: FormSchema,
    aliases: dict[str, str],
    question: Any,
    once: Any,
) -> None:
    if function == "selected" and len(node.args) == 2:
        _check_choice(node.args[0], node.args[1], "selected", question, once, schema)
    if function in ("selected", "count_selected") and node.args:
        target = question(node.args[0])
        if target is not None and target.type not in SELECT_TYPES:
            once(
                f"select:{target.name}",
                Problem(
                    f"`{target.name}` is a {target.type or 'question'}, not a select "
                    f"question; selected() and count-selected() read ticked options."
                ),
                errors=False,
            )
    if (
        function == "regex"
        and len(node.args) == 2
        and isinstance(node.args[1], ast.Constant)
        and isinstance(node.args[1].value, str)
    ):
        try:
            compile_regex_pattern(node.args[1].value)
        except FormulaError as exc:
            once(f"regex:{node.args[1].value[:40]}", Problem(str(exc)), errors=True)
    if function == "is_blank" and node.args:
        target = question(node.args[0])
        if target is not None and repeat_of(target):
            once(
                f"blank_repeat:{target.name}",
                Problem(
                    f"`{target.name}` is inside a repeat, where skip logic can't be "
                    f"checked; write `${{{target.name}}} = ''` to test for an empty answer."
                ),
                errors=False,
            )
    if function in AGGREGATES and function != "count":
        repeats = repeat_names(schema)
        for arg in node.args:
            target = question(arg)
            bad_name = (
                target.name
                if target is not None and target.type == "begin_repeat"
                else (
                    aliases[arg.id]
                    if target is None
                    and isinstance(arg, ast.Name)
                    and arg.id in aliases
                    and aliases[arg.id] in repeats
                    else None
                )
            )
            if bad_name:
                once(
                    f"repeat_agg:{bad_name}",
                    Problem(
                        f"`{bad_name}` is a repeat: count its entries with "
                        f"count(${{{bad_name}}}), or aggregate a question inside it."
                    ),
                    errors=True,
                )


def _check_usage(
    schema: FormSchema,
    tree: ast.Expression,
    aliases: dict[str, str],
    roster_name: str | None,
    report: Report,
    *,
    where: str = "formula",
) -> None:
    def question(node: ast.AST) -> Question | None:
        if isinstance(node, ast.Name) and node.id in aliases:
            return schema.get(aliases[node.id])
        return None

    seen: set[str] = set()

    def once(key: str, problem: Problem, errors: bool) -> None:
        if key in seen:
            return
        seen.add(key)
        problem.where = where
        (report.errors if errors else report.warnings).append(problem)

    def visit(node: ast.AST, in_aggregate: bool) -> None:
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            function = node.func.id
            _check_call(node, function, schema, aliases, question, once)
            for arg in node.args:
                visit(arg, function in AGGREGATES and isinstance(arg, ast.Name))
            return
        if isinstance(node, ast.Compare) and isinstance(node.ops[0], ast.Eq | ast.NotEq):
            left, right = node.left, node.comparators[0]
            _check_choice(left, right, "compare", question, once, schema)
            _check_choice(right, left, "compare", question, once, schema)
        if isinstance(node, ast.BinOp):
            for side in (node.left, node.right):
                target = question(side)
                if target is None or not target.type or target.type in NUMERIC_TYPES:
                    continue
                if isinstance(node.op, ast.Sub) and target.type in DATE_TYPES:
                    continue
                once(
                    f"arith:{target.name}",
                    Problem(
                        f"`{target.name}` is a {target.type}, not a number: arithmetic "
                        f"reads its answer as one and can't tell when it isn't."
                    ),
                    errors=False,
                )
        target = question(node)
        if target is not None and not in_aggregate:
            _check_repeat_use(target, roster_name, once)
        for child in ast.iter_child_nodes(node):
            visit(child, False)

    visit(tree, False)


def _check_repeat_use(question: Question, roster_name: str | None, once: Any) -> None:
    is_repeat = question.type == "begin_repeat"
    inside = question.name if is_repeat else repeat_of(question)
    if not inside:
        return
    if not is_repeat and roster_name and inside == roster_name:
        return
    if is_repeat:
        message = (
            f"`{question.name}` is a repeat: count its entries with count(${{{question.name}}})."
        )
    else:
        message = (
            f"`{question.name}` is inside the repeat `{inside}`. Run the check once per "
            f"{inside} entry (set the repeat to `{inside}`), or read every entry with "
            f"sum(), count(), min() or max()."
        )
    once(f"repeat:{question.name}", Problem(message), errors=True)


_EXCLUSIVE_HINTS = ("none", "dont", "dk", "refus", "prefer_not", "not_sure", "nothing")


def _exclusive(code: str) -> bool:
    """Options a form makes exclusive, where `= 'code'` is the natural test."""
    lowered = code.lower()
    return lowered in ("no", "na", "n_a") or any(hint in lowered for hint in _EXCLUSIVE_HINTS)


def _check_choice(
    target_node: ast.AST,
    value_node: ast.AST,
    kind: str,
    question: Any,
    once: Any,
    schema: FormSchema,
) -> None:
    target = question(target_node)
    if target is None or not isinstance(value_node, ast.Constant):
        return
    code = value_node.value
    if not isinstance(code, str | int | float) or isinstance(code, bool):
        return
    code = str(code).strip()
    if code == "":
        return
    codes = _choices(schema, target)
    if codes is None:
        return
    if code not in codes:
        guess = difflib.get_close_matches(code, codes, n=1, cutoff=0.5)
        hint = f" Did you mean '{guess[0]}'?" if guess else ""
        once(
            f"choice:{target.name}:{code}",
            Problem(
                f"'{code}' isn't an option of `{target.name}`.{hint} "
                f"Its options are {_listed(codes)}."
            ),
            errors=True,
        )
        return
    if kind == "compare" and target.type in MULTI_SELECT_TYPES and not _exclusive(code):
        once(
            f"multi:{target.name}:{code}",
            Problem(
                f"`{target.name}` allows several answers, so `= '{code}'` only matches when "
                f"'{code}' is the only one ticked. To test whether it was ticked, write "
                f"selected(${{{target.name}}}, '{code}')."
            ),
            errors=False,
        )
