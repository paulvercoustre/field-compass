"""
A check's message, with the answers and computed values it explains itself with.

``${q}`` is replaced by the answer to ``q``; ``{formula}`` by the formula's
value, so a reconciliation check can say what it compared::

    Sales add up to {${sold_kg} * ${price}} AFN but revenue is ${revenue} AFN

Numbers get thousands separators; an answer nobody gave reads "blank" or
"don't know", and a value that can't be computed reads "?".
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from rules.formula import (
    UNKNOWN,
    Answer,
    Context,
    Formula,
    FormulaError,
    Repeat,
    compile_formula,
    evaluate_value,
    format_value,
)

MAX_MESSAGE_LENGTH = 1000


@dataclass(frozen=True)
class Template:
    source: str
    # Literal text, ("ref", name) or ("calc", Formula).
    parts: tuple[str | tuple[str, Any], ...]
    names: tuple[str, ...]


def compile_template(source: str | None) -> Template:
    if source is not None and not isinstance(source, str):
        raise FormulaError("The message must be text.")
    text = source or ""
    if len(text) > MAX_MESSAGE_LENGTH:
        raise FormulaError(f"The message is too long (over {MAX_MESSAGE_LENGTH} characters).")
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
    quote: str | None = None
    index = start
    while index < len(text):
        char = text[index]
        if quote:
            if char == quote:
                quote = None
            index += 1
            continue
        if char in "'\"":
            quote = char
            index += 1
            continue
        if text.startswith("${", index):
            end = text.find("}", index)
            if end == -1:
                break
            index = end + 1
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    raise FormulaError("A `{` in the message is never closed.")


def _calc_uses_unsafe_answer(
    formula: Formula,
    values: Mapping[str, Any],
    is_safe: Callable[[str, Any], bool],
) -> bool:
    for name in formula.names:
        bound = values.get(name, UNKNOWN)
        if isinstance(bound, Answer):
            if not is_safe(name, bound.raw):
                return True
        elif isinstance(bound, Repeat):
            if not bound.items and not is_safe(name, None):
                return True
            for item in bound.items:
                if isinstance(item, dict):
                    if not is_safe(name, f"{len(bound.items)} entries"):
                        return True
                    break
                raw = item.raw if isinstance(item, Answer) else item
                if not is_safe(name, raw):
                    return True
        elif not is_safe(name, bound):
            return True
    return False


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
        if context.is_safe is not None and _calc_uses_unsafe_answer(
            formula, values, context.is_safe
        ):
            out.append("(redacted)")
            continue
        names = {alias: values.get(name, UNKNOWN) for alias, name in formula.aliases.items()}
        try:
            result = evaluate_value(formula, names, context)
        except Exception:  # noqa: BLE001 -- a message never stops a flag
            result = UNKNOWN
        out.append(format_value(result, context))
    return "".join(out).strip()
