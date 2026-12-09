"""The reference for writing checks: one text for the AI writer, MCP and in-app help."""

from functools import cache
from pathlib import Path


@cache
def syntax_guide() -> str:
    return Path(__file__).with_name("syntax_guide.md").read_text(encoding="utf-8")
