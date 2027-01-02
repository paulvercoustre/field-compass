"""
One plain name for each check, wherever it is written: the app, the quality
report and a connected assistant's tools.

Built-in names are the ones in frontend/utils/issueNames.ts; a test keeps the
two alike. A check adopted from the form is stored under a technical name
(``linter:missing_required:household/age``), which never changes because it is
how adopting again finds it: here it gets the name people read.
"""

from __future__ import annotations

from collections.abc import Iterable
from functools import cached_property
from typing import Any

from database.models import ValidationRule
from forms.schema import FormSchema
from linter.auto_rules import LINTER_SOURCE
from linter.form_source import schema_from_payload
from linter.models import survey_label_language
from linter.questions import headline_label

OUTLIER_NAME = "Number far from the rest"

BUILT_IN_NAMES: dict[str, str] = {
    "missing_uuid": "Missing submission ID",
    "missing_enumerator": "Missing enumerator",
    "date_out_of_range": "Interview date outside collection period",
    "interview_on_weekend": "Interview on a weekend",
    "interview_out_of_office_hours": "Interview outside office hours",
    "dk_percentage_high": "Many “don’t know” answers",  # noqa: RUF001
    "empty_percentage_high": "Many empty answers",
    "duration_too_short": "Interview too short",
    "duration_too_long": "Interview too long",
    "outliers": OUTLIER_NAME,
    "sampling": "Outside the collection targets",
    "ai_review": "AI review",
}

# The checks adopted from the form, by what the form check found.
FORM_CHECK_NAMES: dict[str, str] = {
    "missing_required": "Left blank",
    "unbounded_numeric": "Number above a sensible maximum",
    "unbounded_date": "Date far in the future",
    "dk_not_exclusive": "“Don’t know” or “None” ticked with other answers",  # noqa: RUF001
}


def rule_key(rule: ValidationRule) -> str:
    """What a custom check's findings carry."""
    return str((rule.rule_data or {}).get("check_id") or rule.rule_name)


class CheckNames:
    """A survey's custom checks by the names people read. The form is read once, when needed."""

    def __init__(self, config_data: dict[str, Any] | None) -> None:
        self._config = config_data or {}

    @cached_property
    def _schema(self) -> FormSchema:
        return schema_from_payload(self._config.get("kobo_tool"))

    def question(self, name: str) -> str:
        """
        A question, by its name or its path, as its label in the language the
        app shows; its name when it has none. Two groups can hold questions of
        the same name: only the path tells them apart.
        """
        leaf = name.rsplit("/", 1)[-1]
        question = self._schema.get(name) or self._schema.get(leaf)
        if question is None:
            return leaf
        return headline_label(question, survey_label_language(self._config, self._schema.languages))

    def outlier(self, name: str) -> str:
        return f"{OUTLIER_NAME} · {self.question(name)}"

    def rule(self, rule: ValidationRule) -> str:
        data = rule.rule_data or {}
        prefix, _, rest = rule.rule_name.partition(":")
        if prefix != LINTER_SOURCE or data.get("source", LINTER_SOURCE) != LINTER_SOURCE:
            return rule.rule_name
        kind, _, path = rest.partition(":")
        name = FORM_CHECK_NAMES.get(kind) or kind.replace("_", " ").capitalize()
        return name if path in ("", "_form") else f"{name} · {self.question(path)}"

    def by_key(self, rules: Iterable[ValidationRule]) -> dict[str, str]:
        return {rule_key(rule): self.rule(rule) for rule in rules}
