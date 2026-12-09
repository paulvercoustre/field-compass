"""
Running one formula check on one submission.

A check reads its formula, its message and, for a check on a repeat, the
repeat it runs once per entry of. ``run_check`` returns every hit (one per
flagged entry, or one for the submission) with the values it read, plus how
often the answer was "can't tell" -- so a preview can say how many
submissions a check could not judge.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from forms.answers import find_answer
from rules.formula import (
    UNKNOWN,
    Context,
    Formula,
    FormulaError,
    FormulaTimeoutError,
    bind,
    compile_formula,
    evaluate_truth,
    raw_value,
)
from rules.messages import Template, compile_template, render


@dataclass(frozen=True)
class CompiledCheck:
    check_id: str
    name: str
    formula: Formula
    message: Template
    roster_name: str | None
    names: tuple[str, ...]  # every question the formula and message read


@dataclass
class Hit:
    field: str
    value: Any
    message: str
    values: dict[str, Any]
    entry: int | None = None  # 1-based repeat entry


@dataclass
class CheckRun:
    hits: list[Hit] = field(default_factory=list)
    unknown: int = 0  # evaluations that couldn't tell
    evaluated: int = 0
    error: str | None = None
    timed_out: bool = False


def compile_check(rule_data: Mapping[str, Any], name: str = "") -> CompiledCheck:
    """Raises FormulaError when the formula or the message can't be read."""
    raw_expr = rule_data.get("check_expression")
    if raw_expr is not None and not isinstance(raw_expr, str):
        raise FormulaError("The formula must be text.")
    formula = compile_formula(raw_expr or "")
    message = compile_template(rule_data.get("issue"))
    roster = rule_data.get("roster_name")
    if roster is not None and not isinstance(roster, str):
        raise FormulaError("The repeat name must be text.")
    names = list(formula.names)
    for ref in message.names:
        if ref not in names:
            names.append(ref)
    return CompiledCheck(
        check_id=str(rule_data.get("check_id") or name or "custom_check"),
        name=name,
        formula=formula,
        message=message,
        roster_name=roster.strip() if isinstance(roster, str) and roster.strip() else None,
        names=tuple(names),
    )


def _find_roster_entries(
    data: Mapping[str, Any], roster_name: str
) -> tuple[list[dict[str, Any]], str | None]:
    entries, key = find_answer(data, roster_name)
    if isinstance(entries, list):
        return [item for item in entries if isinstance(item, dict)], key
    nested: list[dict[str, Any]] = []
    found_key: str | None = None
    for list_key, value in data.items():
        if list_key.startswith("_") or not isinstance(value, list):
            continue
        for item in value:
            if not isinstance(item, dict):
                continue
            sub_entries, sub_key = _find_roster_entries(item, roster_name)
            if sub_entries or sub_key is not None:
                nested.extend(sub_entries)
                found_key = found_key or sub_key
    return nested, found_key


def run_check(check: CompiledCheck, submission: Mapping[str, Any], context: Context) -> CheckRun:
    run = CheckRun()
    if check.roster_name:
        entries, roster_key = _find_roster_entries(submission, check.roster_name)
        for index, entry in enumerate(entries, start=1):
            _run_once(
                check,
                submission,
                context,
                run,
                entry=entry,
                number=index,
                roster_key=roster_key,
            )
            if run.timed_out:
                break
    else:
        _run_once(check, submission, context, run)
    return run


def _run_once(
    check: CompiledCheck,
    submission: Mapping[str, Any],
    context: Context,
    run: CheckRun,
    entry: Mapping[str, Any] | None = None,
    number: int | None = None,
    roster_key: str | None = None,
) -> None:
    run.evaluated += 1
    bound: dict[str, Any] = {}
    keys: dict[str, str | None] = {}
    for name in check.names:
        bound[name], keys[name] = bind(
            name,
            submission,
            context,
            entry,
            roster_name=check.roster_name,
            roster_key=roster_key,
        )
    aliases = {alias: bound[name] for alias, name in check.formula.aliases.items()}
    try:
        truth = evaluate_truth(check.formula, aliases, context)
    except FormulaTimeoutError as exc:
        run.timed_out = True
        run.error = str(exc)
        return
    except FormulaError as exc:
        run.error = str(exc)
        return
    except Exception as exc:  # noqa: BLE001 -- one bad check never stops the others
        run.error = f"{type(exc).__name__}: {exc}"
        return
    if truth is UNKNOWN:
        run.unknown += 1
        return
    if truth is not True:
        return

    message = render(check.message, bound, context) or check.name or "Check failed"
    if number is not None:
        message = f"Entry {number}: {message}"
    first = check.formula.names[0] if check.formula.names else None
    field_key = (keys.get(first) if first else None) or first or check.roster_name or "formula"
    run.hits.append(
        Hit(
            field=field_key,
            value=raw_value(bound[first]) if first else None,
            message=message,
            values={name: raw_value(bound[name]) for name in check.names},
            entry=number,
        )
    )
