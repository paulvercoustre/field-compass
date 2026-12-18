"""
A Kobo form as a survey stores it, in ``config_data["kobo_tool"]``.

The stored shape is XLSForm sheet rows: one per question, translations in
``label::<language>`` columns, the way an uploaded XLSForm used to arrive.
Group and repeat rows are not kept; what the app needs from them travels on
each question instead: the group's path, the conditions it puts on the
question, and its label.

Built here for both ways a form arrives: the Kobo form endpoint, whose rows
the create and settings screens save, and every pull, which keeps the stored
copy in step with the form in Kobo.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from database.models import SurveyConfig
from forms import DEFAULT_LANGUAGE, FormSchema, load_form_schema
from forms.schema import GROUP_OPEN_TYPES
from linter.questions import enclosing_relevants
from services.form_changes import record_form_change

logger = logging.getLogger(__name__)


# On a stored form when the survey was linked to another Kobo project since:
# the next form read replaces it, and is not a change to it.
OTHER_PROJECT = "other_project"


def project_changed(survey: SurveyConfig) -> None:
    """The survey reads another Kobo project from now on: its stored form is the old one's."""
    config = dict(survey.config_data or {})
    tool = config.get("kobo_tool")
    if isinstance(tool, dict):
        config["kobo_tool"] = {**tool, OTHER_PROJECT: True}
        survey.config_data = config


def _is_draft(asset: Any) -> bool:
    """Whether Kobo's form holds edits saved after its last deployment."""
    if not isinstance(asset, dict):
        return False
    latest, deployed = asset.get("version_id"), asset.get("deployed_version_id")
    return bool(latest and deployed and latest != deployed)


def label_column(language: str, prefix: str = "label") -> str:
    """The column a translation is stored in: ``label::English (en)``, or ``label`` for an untranslated form."""
    return prefix if not language or language == DEFAULT_LANGUAGE else f"{prefix}::{language}"


def _label_columns(labels: dict[str, str], prefix: str = "label") -> dict[str, str]:
    return {label_column(language, prefix): text for language, text in labels.items()}


def stored_form(schema: FormSchema) -> dict[str, Any]:
    """The form's question and choice rows, and whether it keeps an audit log."""
    group_labels = {
        row.path: row.label for row in schema.questions if row.type in GROUP_OPEN_TYPES and row.path
    }

    survey: list[dict[str, Any]] = []
    for question in schema.questions:
        # Notes are kept: a submission's answers show them where the
        # enumerator saw them.
        if not question.name or question.is_structural:
            continue
        row: dict[str, Any] = {
            "type": question.type,
            "name": question.name,
            **_label_columns(question.label),
            "roster_name": question.repeat_name,
            "list_name": question.list_name,
        }
        optional = {
            "required": "yes" if question.required else None,
            "constraint": question.constraint,
            "relevant": question.relevant,
            "calculation": question.calculation,
            "choice_filter": (question.raw or {}).get("choice_filter") or None,
            # The groups around the question: their path, and the conditions
            # they put on it (a consent gate, usually), which the checks'
            # skip logic and the linter read.
            "group_path": question.group_path or None,
            "group_relevant": enclosing_relevants(schema, question),
        }
        row.update({key: value for key, value in optional.items() if value})
        # `group_label::English (en)`: the title of the group it sits in.
        row.update(_label_columns(group_labels.get(question.group_path, {}), "group_label"))
        survey.append(row)

    choices = [
        # The form's own columns first, so they can never replace the name or a label.
        {
            **choice.columns(),
            "list_name": list_name,
            "name": choice.name,
            **_label_columns(choice.label),
        }
        for list_name, list_choices in schema.choices_by_list.items()
        for choice in list_choices
    ]
    return {"survey": survey, "choices": choices, "has_audit": schema.has_audit}


def refresh_stored_form(
    survey: SurveyConfig,
    fetch_asset: Callable[[str], Any],
    db: Session | None = None,
    *,
    source: str = "pull",
) -> bool:
    """
    Bring the survey's stored form in step with its Kobo project; True when
    it changed. The label language chosen in Settings is kept.

    When ``db`` is provided and the form changed after an earlier version was
    already stored, records a ``FormChange`` diff for the Form > Changes log.

    Best effort: when Kobo can't be read, or has no form, the stored copy
    stays as it is and the pull goes on with it.
    """
    if not survey.kobo_asset_id:
        return False
    try:
        asset = fetch_asset(survey.kobo_asset_id)
        schema = load_form_schema(asset)
    except Exception as exc:  # noqa: BLE001 -- a stale form must not stop a pull
        logger.warning("Could not read the form of %s from Kobo: %s", survey.kobo_asset_id, exc)
        return False
    if schema.is_empty:
        return False

    fresh = stored_form(schema)
    kobo_version_id = (
        (asset.get("deployed_version_id") or asset.get("version_id"))
        if isinstance(asset, dict)
        else None
    )
    config = dict(survey.config_data or {})
    stored = config.get("kobo_tool") or {}
    other_project = bool(stored.get(OTHER_PROJECT))
    if all(stored.get(key) == value for key, value in fresh.items()) and not other_project:
        # The same form under another version (redeployed, or a draft stored by an
        # earlier pull and deployed since): its name only, not a form change.
        if kobo_version_id and kobo_version_id != stored.get("version_id"):
            config["kobo_tool"] = {**stored, "version_id": kobo_version_id}
            survey.config_data = config
        return False

    previous_version_id = stored.get("version_id")
    # Not a change to the form people collect with: edits saved in Kobo and not
    # deployed yet (its deployment is recorded when it comes, from Kobo's
    # history), or the form of the project the survey was linked to before.
    if db is not None and not _is_draft(asset) and not other_project:
        record_form_change(
            db,
            survey,
            stored,
            fresh,
            source=source,
            kobo_version_id=kobo_version_id,
            previous_version_id=previous_version_id,
        )

    # An old nested copy (`{"content": {...}}`) would be read before the rows.
    kept = {key: value for key, value in stored.items() if key not in ("content", OTHER_PROJECT)}
    updated_tool = {**kept, **fresh}
    if kobo_version_id:
        updated_tool["version_id"] = kobo_version_id
    config["kobo_tool"] = updated_tool
    survey.config_data = config
    return True
