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


def compile_check(rule_data: Mapping[str, Any], name: str = "") -> CompiledCheck:
    """Raises FormulaError when the formula or the message can't be read."""
    formula = compile_formula(str(rule_data.get("check_expression") or ""))
    message = compile_template(rule_data.get("issue"))
    names = list(formula.names)
    for ref in message.names:
        if ref not in names:
            names.append(ref)
    roster = rule_data.get("roster_name") or None
    return CompiledCheck(
        check_id=str(rule_data.get("check_id") or name or "custom_check"),
        name=name,
        formula=formula,
        message=message,
        roster_name=str(roster) if roster else None,
        names=tuple(names),
    )


def run_check(check: CompiledCheck, submission: Mapping[str, Any], context: Context) -> CheckRun:
    run = CheckRun()
    if check.roster_name:
        entries, _ = find_answer(submission, check.roster_name)
        if not isinstance(entries, list):
            return run
        for index, entry in enumerate(entries, start=1):
            if isinstance(entry, dict):
                _run_once(check, submission, context, run, entry=entry, number=index)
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
) -> None:
    run.evaluated += 1
    bound: dict[str, Any] = {}
    keys: dict[str, str | None] = {}
    for name in check.names:
        bound[name], keys[name] = bind(name, submission, context, entry)
    aliases = {alias: bound[name] for alias, name in check.formula.aliases.items()}
    try:
        truth = evaluate_truth(check.formula, aliases, context)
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
