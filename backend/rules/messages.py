"""
A check's message, with the answers and computed values it explains itself with.

``${q}`` is replaced by the answer to ``q``; ``{formula}`` by the formula's
value, so a reconciliation check can say what it compared::

    Sales add up to {${sold_kg} * ${price}} AFN but revenue is ${revenue} AFN

Numbers get thousands separators; an answer nobody gave reads "blank" or
"don't know", and a value that can't be computed reads "?".
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from rules.formula import (
    UNKNOWN,
    Context,
    Formula,
    FormulaError,
    compile_formula,
    evaluate_value,
    format_value,
)


@dataclass(frozen=True)
class Template:
    source: str
    # Literal text, ("ref", name) or ("calc", Formula).
    parts: tuple[str | tuple[str, Any], ...]
    names: tuple[str, ...]


def compile_template(source: str | None) -> Template:
    text = source or ""
    parts: list[str | tuple[str, Any]] = []
    names: list[str] = []
    literal: list[str] = []
    index = 0

    def flush() -> None:
        if literal:
            parts.append("".join(literal))
            literal.clear()

    while index < len(text):
        if text.startswith("${", index):
            end = text.find("}", index)
            if end == -1:
                raise FormulaError("A `${` in the message is never closed.")
            name = text[index + 2 : end].strip()
            if not name:
                raise FormulaError("The message has an empty `${}`.")
            flush()
            parts.append(("ref", name))
            if name not in names:
                names.append(name)
            index = end + 1
            continue
        if text[index] == "{":
            end = _matching_brace(text, index)
            inner = text[index + 1 : end].strip()
            try:
                formula = compile_formula(inner)
            except FormulaError as exc:
                raise FormulaError(f"In the message's {{{inner}}}: {exc}") from None
            flush()
            parts.append(("calc", formula))
            for name in formula.names:
                if name not in names:
                    names.append(name)
            index = end + 1
            continue
        literal.append(text[index])
        index += 1
    flush()
    return Template(source=text, parts=tuple(parts), names=tuple(names))


def _matching_brace(text: str, start: int) -> int:
    depth = 0
    index = start
    while index < len(text):
        if text.startswith("${", index):
            end = text.find("}", index)
            if end == -1:
                break
            index = end + 1
            continue
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    raise FormulaError("A `{` in the message is never closed.")


def render(
    template: Template,
    values: Mapping[str, Any],  # question name -> bound value
    context: Context,
) -> str:
    out: list[str] = []
    for part in template.parts:
        if isinstance(part, str):
            out.append(part)
            continue
        kind, payload = part
        if kind == "ref":
            out.append(format_value(values.get(payload, UNKNOWN), context))
            continue
        formula: Formula = payload
        names = {alias: values.get(name, UNKNOWN) for alias, name in formula.aliases.items()}
        try:
            result = evaluate_value(formula, names, context)
        except Exception:  # noqa: BLE001 -- a message never stops a flag
            result = UNKNOWN
        out.append(format_value(result, context))
    return "".join(out).strip()
