"""
Reading XLSForm (XPath) expressions as Python expressions.

Two things in Field Compass are written in the XLSForm expression language:
a form's own ``relevant`` (read by ``etl/relevance.py`` to tell "left blank"
from "never asked") and a custom check's formula (``rules/formula.py``).
Both rewrite the expression the same way, here, and differ only in what the
values and functions mean.

``${name}`` becomes an alias (``_ref0``) recorded in ``refs``, since a
question name may hold characters Python names cannot. Quoted literals keep
their exact XPath characters (XPath has no backslash escape sequences).
"""

import re

# `${name}` in an expression.
REF = re.compile(r"\$\{([^}]+)\}")
# Quoted literals keep their exact characters; everything else is rewritten.
LITERAL = re.compile(r"('[^']*'|\"[^\"]*\")")
# A lone `=` is XPath equality; `!=`, `<=`, `>=` are left alone.
_EQUALS = re.compile(r"(?<![!<>=])=(?!=)")

# XPath spellings that are not valid Python, in the order they are applied.
# Hyphenated names are listed one by one: a general `a-b(` rule would also
# rewrite a subtraction such as `${total}-abs(${x})`.
_HYPHENATED = (
    "count-selected",
    "string-length",
    "starts-with",
    "ends-with",
    "dont-know",
    "is-blank",
)
REWRITES: tuple[tuple[re.Pattern[str], str], ...] = (
    *(
        (re.compile(rf"\b{re.escape(name)}\s*\("), name.replace("-", "_") + "(")
        for name in _HYPHENATED
    ),
    (re.compile(r"\bif\s*\("), "if_("),
    (re.compile(r"\btrue\s*\(\s*\)"), "True"),
    (re.compile(r"\bfalse\s*\(\s*\)"), "False"),
    (re.compile(r"\bdiv\b"), "/"),
    (re.compile(r"\bmod\b"), "%"),
)


def to_python(expression: str, refs: dict[str, str]) -> str:
    """Rewrite one XLSForm expression as Python syntax, recording each ${ref} in ``refs``."""
    next_index = len(refs)

    def ref_name(match: re.Match[str]) -> str:
        nonlocal next_index
        name = match.group(1).strip()
        if name in refs:
            return refs[name]
        while f"_ref{next_index}" in expression:
            next_index += 1
        alias = f"_ref{next_index}"
        next_index += 1
        refs[name] = alias
        return alias

    parts = []
    for index, piece in enumerate(LITERAL.split(expression)):
        if index % 2:  # a quoted literal: XPath has no backslash escapes
            parts.append(repr(piece[1:-1]))
            continue
        rewritten = _EQUALS.sub("==", REF.sub(ref_name, piece))
        for pattern, replacement in REWRITES:
            rewritten = pattern.sub(replacement, rewritten)
        parts.append(rewritten)
    return "".join(parts)


def references(expression: str) -> list[str]:
    """The question names an expression reads, in order of first use."""
    names: list[str] = []
    for index, piece in enumerate(LITERAL.split(expression or "")):
        if index % 2:
            continue
        for match in REF.finditer(piece):
            name = match.group(1).strip()
            if name not in names:
                names.append(name)
    return names
