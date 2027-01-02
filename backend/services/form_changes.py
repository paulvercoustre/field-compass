"""
Detect, diff, and record Kobo form changes during collection.

Whenever a survey's stored Kobo form changes (on an automatic/manual pull or a
manual "Refresh form" in the UI), we compute a structured diff of questions,
choices, and audit settings, check whether any active Field Compass rules or
settings reference a removed or type-changed question, and store a `FormChange`
row so the Form > Changes view, pull alert banner, and quality report can show
exactly what changed and when.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session

from database.models import FormChange, SubmissionCurrent, SurveyConfig, ValidationRule
from services.check_names import OUTLIER_NAME, CheckNames

logger = logging.getLogger(__name__)

# Where a change was read from: Kobo's own deployment history, rather than the
# difference a pull or a refresh noticed ("pull", "manual_refresh").
KOBO_HISTORY = "kobo_history"

# Question attributes we track when a question stays in the form.
_TRACKED_FIELDS: list[tuple[str, str, str]] = [
    ("type", "breaking", "Question type"),
    ("list_name", "breaking", "Choice list"),
    ("relevant", "warning", "Skip logic"),
    ("group_relevant", "warning", "Group skip logic"),
    ("constraint", "warning", "Constraint"),
    ("required", "warning", "Required"),
    ("calculation", "warning", "Calculation"),
    ("choice_filter", "warning", "Choice filter"),
]


def _primary_label(row: dict[str, Any], preferred_col: str | None = None) -> str:
    """Best human-readable label for a stored XLSForm question or choice row."""
    if preferred_col and row.get(preferred_col):
        return str(row[preferred_col])
    if row.get("label"):
        return str(row["label"])
    for key in sorted(row.keys()):
        if key.startswith("label::") and row[key]:
            return str(row[key])
    return str(row.get("name") or "")


def _normalize_val(val: Any) -> str | None:
    if val is None or val == "":
        return None
    return str(val).strip() or None


def diff_forms(
    old_form: dict[str, Any],
    new_form: dict[str, Any],
    preferred_label_col: str | None = None,
    preferred_choice_label_col: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """
    Compare two stored `kobo_tool` dicts (`survey`, `choices`, `has_audit`).

    Returns `(changes, summary)`.
    """
    choice_label_col = preferred_choice_label_col or preferred_label_col
    old_questions = {
        str(q["name"]): q
        for q in (old_form.get("survey") or [])
        if isinstance(q, dict) and q.get("name")
    }
    new_questions = {
        str(q["name"]): q
        for q in (new_form.get("survey") or [])
        if isinstance(q, dict) and q.get("name")
    }

    changes: list[dict[str, Any]] = []
    questions_added = 0
    questions_removed = 0
    modified_names: set[str] = set()
    choices_changed = 0

    # 1. Removed questions (breaking)
    for name, old_q in old_questions.items():
        if name not in new_questions:
            questions_removed += 1
            changes.append(
                {
                    "kind": "question_removed",
                    "severity": "breaking",
                    "name": name,
                    "label": _primary_label(old_q, preferred_label_col),
                    "field": None,
                    "before": old_q.get("type"),
                    "after": None,
                }
            )

    # 2. Added questions (info)
    for name, new_q in new_questions.items():
        if name not in old_questions:
            questions_added += 1
            changes.append(
                {
                    "kind": "question_added",
                    "severity": "info",
                    "name": name,
                    "label": _primary_label(new_q, preferred_label_col),
                    "field": None,
                    "before": None,
                    "after": new_q.get("type"),
                }
            )

    # 3. Modified questions
    for name, new_q in new_questions.items():
        old_q = old_questions.get(name)
        if old_q is None:
            continue
        label = _primary_label(new_q, preferred_label_col)

        for field, severity, _desc in _TRACKED_FIELDS:
            before = _normalize_val(old_q.get(field))
            after = _normalize_val(new_q.get(field))
            if before != after:
                modified_names.add(name)
                changes.append(
                    {
                        "kind": "question_modified",
                        "severity": severity,
                        "name": name,
                        "label": label,
                        "field": field,
                        "before": before,
                        "after": after,
                    }
                )

        old_label = _primary_label(old_q, preferred_label_col)
        new_label = _primary_label(new_q, preferred_label_col)
        if old_label != new_label:
            modified_names.add(name)
            changes.append(
                {
                    "kind": "question_modified",
                    "severity": "info",
                    "name": name,
                    "label": new_label,
                    "field": "label",
                    "before": old_label,
                    "after": new_label,
                }
            )

    # 4. Choice list changes
    def _choice_map(form: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
        out: dict[tuple[str, str], dict[str, Any]] = {}
        for c in form.get("choices") or []:
            if isinstance(c, dict) and c.get("list_name") and c.get("name") is not None:
                out[(str(c["list_name"]), str(c["name"]))] = c
        return out

    old_choices = _choice_map(old_form)
    new_choices = _choice_map(new_form)

    for key, old_c in old_choices.items():
        if key not in new_choices:
            choices_changed += 1
            list_name, code = key
            changes.append(
                {
                    "kind": "choice_removed",
                    "severity": "breaking",
                    "name": code,
                    "list_name": list_name,
                    "label": _primary_label(old_c, choice_label_col),
                    "field": None,
                    "before": _primary_label(old_c, choice_label_col),
                    "after": None,
                }
            )

    for key, new_c in new_choices.items():
        list_name, code = key
        if key not in old_choices:
            choices_changed += 1
            changes.append(
                {
                    "kind": "choice_added",
                    "severity": "info",
                    "name": code,
                    "list_name": list_name,
                    "label": _primary_label(new_c, choice_label_col),
                    "field": None,
                    "before": None,
                    "after": _primary_label(new_c, choice_label_col),
                }
            )
        else:
            old_lbl = _primary_label(old_choices[key], choice_label_col)
            new_lbl = _primary_label(new_c, choice_label_col)
            if old_lbl != new_lbl:
                choices_changed += 1
                changes.append(
                    {
                        "kind": "choice_modified",
                        "severity": "info",
                        "name": code,
                        "list_name": list_name,
                        "label": new_lbl,
                        "field": "label",
                        "before": old_lbl,
                        "after": new_lbl,
                    }
                )

    # 5. Audit log setting changed
    old_audit = old_form.get("has_audit")
    new_audit = new_form.get("has_audit")
    audit_changed = (
        old_audit is not None and new_audit is not None and bool(old_audit) != bool(new_audit)
    )
    if audit_changed:
        changes.append(
            {
                "kind": "audit_changed",
                "severity": "warning",
                "name": "audit",
                "label": "Kobo audit log",
                "field": "has_audit",
                "before": "enabled" if old_audit else "disabled",
                "after": "enabled" if new_audit else "disabled",
            }
        )

    # Sort breaking first, then warning, then info.
    rank = {"breaking": 0, "warning": 1, "info": 2}
    changes.sort(key=lambda item: (rank.get(item.get("severity", "info"), 3), item.get("name", "")))

    summary = {
        "questions_added": questions_added,
        "questions_removed": questions_removed,
        "questions_modified": len(modified_names),
        "choices_changed": choices_changed,
        "audit_changed": audit_changed,
        "affected_checks": 0,
    }
    return changes, summary


def _open_answer_questions(config: dict[str, Any]) -> list[str]:
    """The questions whose answers are transcribed, translated or reviewed, each once."""
    from etl.audio import transcription_settings
    from etl.translation import translation_settings
    from services.survey_config import get_quality_checks

    transcription = transcription_settings(config)
    translation = translation_settings(config)
    checks = get_quality_checks(config)
    paths = [
        *(transcription.questions if transcription.enabled else ()),
        *(translation.questions if translation.enabled else ()),
    ]
    # The AI review names its questions without their group.
    named = {path.rsplit("/", 1)[-1] for path in paths}
    if checks.flag_llm_qualitative:
        paths.extend(name for name in checks.llm_qualitative_fields or [] if name not in named)
    return list(dict.fromkeys(paths))


def find_affected_checks(
    changes: list[dict[str, Any]],
    config_data: dict[str, Any] | None,
    custom_rules: list[ValidationRule],
) -> list[dict[str, Any]]:
    """
    Identify active Field Compass checks or settings that reference a question
    that was removed or whose type changed.
    """
    broken_reasons: dict[str, str] = {}
    for ch in changes:
        name = ch.get("name")
        if not name:
            continue
        if ch.get("kind") == "question_removed":
            broken_reasons[name] = "Question was removed from the form"
        elif ch.get("kind") == "question_modified" and ch.get("field") == "type":
            broken_reasons[name] = (
                f"Question type changed from {ch.get('before') or 'unknown'} to {ch.get('after') or 'unknown'}"
            )

    if not broken_reasons:
        return []

    affected: list[dict[str, Any]] = []
    config = config_data or {}

    # 1. Core identifiers (enumerator, date_interview, consent, etc.)
    core = config.get("core_identifiers") or {}
    if isinstance(core, dict):
        for role, var in core.items():
            if isinstance(var, str) and var in broken_reasons:
                affected.append(
                    {
                        "kind": "core_identifier",
                        "name": f"Core identifier ({role})",
                        "variable": var,
                        "reason": broken_reasons[var],
                    }
                )

    # 2. Outlier variables
    qc = config.get("quality_checks") or {}
    if isinstance(qc, dict):
        affected.extend(
            {
                "kind": "outlier_variable",
                "name": f"{OUTLIER_NAME}: {var}",
                "variable": var,
                "reason": broken_reasons[var],
            }
            for var in qc.get("outlier_variables") or []
            if isinstance(var, str) and var in broken_reasons
        )

    # 3. Open-answer questions (transcription / translation / AI review), from
    # the three features' own settings: services/open_answers.py keeps no list.
    affected.extend(
        {
            "kind": "open_answer",
            "name": f"Open answers ({path})",
            "variable": leaf,
            "reason": broken_reasons[leaf],
        }
        for path in _open_answer_questions(config)
        if (leaf := path.rsplit("/", 1)[-1]) in broken_reasons
    )

    # 4. Active custom validation rules
    names = CheckNames(config_data)
    for rule in custom_rules:
        if not rule.is_active:
            continue
        rule_data = rule.rule_data or {}
        involved = set(rule_data.get("variables_involved") or [])
        expr = str(rule_data.get("check_expression") or "")
        for var, reason in broken_reasons.items():
            if var in involved or (expr and re.search(rf"\b{re.escape(var)}\b", expr)):
                affected.append(
                    {
                        "kind": "custom_check",
                        "name": names.rule(rule),
                        "variable": var,
                        "reason": reason,
                    }
                )
                break

    return affected


def record_form_change(
    db: Session,
    survey: SurveyConfig,
    old_form: dict[str, Any] | None,
    new_form: dict[str, Any] | None,
    *,
    source: str = "pull",
    kobo_version_id: str | None = None,
    previous_version_id: str | None = None,
) -> FormChange | None:
    """
    Diff `old_form` vs `new_form` and persist a `FormChange` row when the form
    meaningfully changed. Returns `None` on initial form load (no prior
    questions) or when there are no structural/label differences.
    """
    if not old_form or not (old_form.get("survey") or []):
        return None
    if not new_form or not (new_form.get("survey") or []):
        return None

    if kobo_version_id:
        already_recorded = (
            db.query(FormChange.change_id)
            .filter(
                FormChange.survey_id == survey.survey_id,
                FormChange.kobo_version_id == kobo_version_id,
            )
            .first()
        )
        if already_recorded is not None:
            return None

    kobo_tool_cfg = (survey.config_data or {}).get("kobo_tool") or {}
    preferred_col = kobo_tool_cfg.get("label_column_survey") or kobo_tool_cfg.get("label_column")
    preferred_choice_col = kobo_tool_cfg.get("label_column_choices") or preferred_col
    changes, summary = diff_forms(
        old_form,
        new_form,
        preferred_label_col=preferred_col,
        preferred_choice_label_col=preferred_choice_col,
    )
    if not changes:
        return None

    submissions_before = (
        db.query(func.count(SubmissionCurrent._id))
        .filter(SubmissionCurrent.survey_id == survey.survey_id)
        .scalar()
        or 0
    )

    custom_rules = (
        db.query(ValidationRule)
        .filter(ValidationRule.survey_id == survey.survey_id, ValidationRule.is_active.is_(True))
        .all()
    )
    affected = find_affected_checks(changes, survey.config_data, custom_rules)
    summary["affected_checks"] = len(affected)

    row = FormChange(
        survey_id=survey.survey_id,
        detected_at=datetime.utcnow(),
        source=source,
        kobo_version_id=kobo_version_id,
        previous_version_id=previous_version_id,
        submissions_before=int(submissions_before),
        summary=summary,
        changes=changes,
        affected_checks=affected,
        # Before collection: nothing to review (as in sync_kobo_form_history).
        acknowledged_at=None if submissions_before else datetime.utcnow(),
    )
    db.add(row)
    return row


def list_form_changes(
    db: Session,
    survey_id: UUID,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
) -> list[FormChange]:
    """
    Return recorded form changes for a survey, newest first. A deployment that
    changed nothing we track is recorded too, with no ``changes``, so it isn't
    read from Kobo again at every pull; it is not a change to show.
    """
    query = db.query(FormChange).filter(FormChange.survey_id == survey_id)
    if start_date:
        query = query.filter(FormChange.detected_at >= datetime.fromisoformat(start_date))
    if end_date:
        end_dt = datetime.fromisoformat(end_date)
        if len(end_date) == 10:
            end_dt = end_dt.replace(hour=23, minute=59, second=59)
        query = query.filter(FormChange.detected_at <= end_dt)
    rows = query.order_by(FormChange.detected_at.desc(), FormChange.change_id.desc()).all()
    return [row for row in rows if row.changes]


def _parse_kobo_dt(raw: Any) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _to_naive_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(UTC).replace(tzinfo=None)
    return dt


# The form version a submission was collected on, read in the database: a survey's
# answers are large, and the change list is asked for each time a survey is opened.
_VERSION = func.coalesce(
    func.nullif(SubmissionCurrent.submission_data["__version__"].as_string(), ""),
    func.nullif(SubmissionCurrent.submission_data["_version_"].as_string(), ""),
)


def submission_counts_by_version(db: Session, survey_id: UUID) -> dict[str, int]:
    """Count stored submissions by Kobo form version UID (`__version__` / `_version_`)."""
    versions = (
        db.query(_VERSION.label("version"))
        .filter(SubmissionCurrent.survey_id == survey_id)
        .subquery()
    )
    rows = (
        db.query(versions.c.version, func.count())
        .filter(versions.c.version.isnot(None))
        .group_by(versions.c.version)
        .all()
    )
    return {str(version): int(count) for version, count in rows}


def _read_versions(fetcher: Any, asset_uid: str, uids: list[str]) -> dict[str, dict[str, Any]]:
    """Each version's form as a survey stores it; a version Kobo can't give is left out."""
    from forms import load_form_schema
    from services.kobo_form import stored_form

    forms: dict[str, dict[str, Any]] = {}
    for uid in dict.fromkeys(uids):
        try:
            forms[uid] = stored_form(load_form_schema(fetcher.get_asset_version(asset_uid, uid)))
        except Exception as exc:  # noqa: BLE001 -- skip unreadable version
            logger.warning("Could not fetch Kobo version %s for %s: %s", uid, asset_uid, exc)
    return forms


def sync_kobo_form_history(
    db: Session,
    survey: SurveyConfig,
    fetcher: Any,
    *,
    asset_info: dict[str, Any] | None = None,
    max_versions: int = 30,
) -> int:
    """
    Bring ``form_changes`` in step with KoboToolbox's deployed version history.

    Even if a survey was added to Field Compass after collection started (or
    Field Compass was not pulling while deployments happened), Kobo retains
    every deployed form version. Each deployment is compared with the one
    before it, once, and recorded with Kobo's actual ``date_deployed`` and how
    many submissions came before it (``__version__`` metadata and
    ``_submission_time``).

    A change a pull or a refresh noticed first is corrected here: it was
    recorded when it was seen, against the form last stored, and before that
    pull's submissions were in. Its date, its count and the version it is
    compared with then become Kobo's; who reviewed it stays.

    A deployment with nothing we track changed is recorded without changes
    (see ``list_form_changes``), so a later sync reads no version from Kobo
    again. One Kobo couldn't give is tried again.

    Returns the number of changes added. Not committed.
    """
    if not survey.kobo_asset_id:
        return 0

    try:
        versions = fetcher.get_deployed_versions(
            survey.kobo_asset_id,
            asset_info=asset_info,
            max_versions=max_versions,
        )
    except Exception as exc:  # noqa: BLE001 -- best-effort history sync
        logger.warning(
            "Could not fetch Kobo deployed versions for %s: %s", survey.kobo_asset_id, exc
        )
        return 0

    recorded = {
        row.kobo_version_id: row
        for row in db.query(FormChange).filter(FormChange.survey_id == survey.survey_id)
        if row.kobo_version_id
    }
    due: list[int] = []
    for idx in range(1, len(versions)):
        before, after = versions[idx - 1], versions[idx]
        if not before.get("uid") or not after.get("uid"):
            continue
        row = recorded.get(str(after["uid"]))
        if row is not None:
            if row.source != KOBO_HISTORY:
                due.append(idx)
        elif not before.get("content_hash") or before["content_hash"] != after.get("content_hash"):
            due.append(idx)
    if not due:
        return 0

    forms = _read_versions(
        fetcher,
        survey.kobo_asset_id,
        [str(versions[i]["uid"]) for idx in due for i in (idx - 1, idx)],
    )
    collected = [
        (_to_naive_utc(sent), version)
        for sent, version in db.query(SubmissionCurrent._submission_time, _VERSION).filter(
            SubmissionCurrent.survey_id == survey.survey_id
        )
    ]
    custom_rules = (
        db.query(ValidationRule)
        .filter(ValidationRule.survey_id == survey.survey_id, ValidationRule.is_active.is_(True))
        .all()
    )
    kobo_tool_cfg = (survey.config_data or {}).get("kobo_tool") or {}
    preferred_col = kobo_tool_cfg.get("label_column_survey") or kobo_tool_cfg.get("label_column")
    preferred_choice_col = kobo_tool_cfg.get("label_column_choices") or preferred_col

    added = 0
    for idx in due:
        previous, uid = str(versions[idx - 1]["uid"]), str(versions[idx]["uid"])
        if previous not in forms or uid not in forms:
            continue
        changes, summary = diff_forms(
            forms[previous],
            forms[uid],
            preferred_label_col=preferred_col,
            preferred_choice_label_col=preferred_choice_col,
        )
        affected = find_affected_checks(changes, survey.config_data, custom_rules)
        summary["affected_checks"] = len(affected)

        deployed_at = (
            _parse_kobo_dt(versions[idx].get("date_deployed"))
            or _parse_kobo_dt(versions[idx].get("date_modified"))
            or datetime.now(UTC)
        )
        deployed = _to_naive_utc(deployed_at)
        earlier = {str(v["uid"]) for v in versions[:idx] if v.get("uid")}
        submissions_before = sum(
            1
            for sent, version in collected
            if version in earlier
            or (sent is not None and deployed is not None and sent < deployed and version != uid)
        )

        row = recorded.get(uid)
        if row is None:
            row = FormChange(survey_id=survey.survey_id, kobo_version_id=uid)
            db.add(row)
            added += bool(changes)
        row.source = KOBO_HISTORY
        row.detected_at = deployed_at
        row.previous_version_id = previous
        row.submissions_before = submissions_before
        row.summary = summary
        row.changes = changes
        row.affected_checks = affected
        if row.acknowledged_by is None:
            # Nobody reviewed it: there is nothing to review before collection,
            # or where nothing we track changed. A change first thought to come
            # before collection, and found not to, is shown.
            row.acknowledged_at = None if submissions_before and changes else deployed_at

    return added
