"""
Reproducible survey data quality report (Issue #37).

Generates a single, self-contained, print-friendly HTML document (no external
CSS, fonts, or scripts) from a survey's current state: metadata and date range,
validation rule hash, configuration and active rules, submission status counts,
issue frequency by check, enumerator performance table, duration and don't-know
distributions, and a methodology appendix.

Given the same survey state, submissions, rules, and generation timestamp, the
rendered HTML is byte-for-byte identical so it can be cited and reproduced.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from html import escape
from statistics import quantiles
from typing import Any

from database.models import (
    FormChange,
    SubmissionCurrent,
    SubmissionHistory,
    SurveyConfig,
    ValidationRule,
)
from services.check_names import BUILT_IN_NAMES, OUTLIER_NAME, CheckNames, rule_key
from services.metrics import durations, is_approved, is_not_approved
from services.progress import compute_performance
from services.quality import quality_overview
from services.review_queue import ON_HOLD, review_state
from services.submission_filters import answer_text
from services.survey_config import (
    built_in_checks,
    get_core_identifier,
    get_enumerator_field,
    get_global_parameters,
    get_quality_checks,
)

# Plain-language names and definitions for built-in checks (methodology appendix).
_CHECK_DEFINITIONS: dict[str, tuple[str, str]] = {
    "duration_too_short": (
        BUILT_IN_NAMES["duration_too_short"],
        "Flags interviews whose elapsed duration is below the configured minimum minutes.",
    ),
    "duration_too_long": (
        BUILT_IN_NAMES["duration_too_long"],
        "Flags interviews whose elapsed duration exceeds the configured maximum minutes.",
    ),
    "dk_percentage_high": (
        BUILT_IN_NAMES["dk_percentage_high"],
        "Flags submissions where the share of 'don't know' answers across eligible questions exceeds the configured percentage threshold.",
    ),
    "interview_on_weekend": (
        BUILT_IN_NAMES["interview_on_weekend"],
        "Flags interviews recorded on days configured as weekend days.",
    ),
    "interview_out_of_office_hours": (
        BUILT_IN_NAMES["interview_out_of_office_hours"],
        "Flags interviews whose start time falls outside the configured office-hours window.",
    ),
    "interview_outside_office_hours": (
        BUILT_IN_NAMES["interview_out_of_office_hours"],
        "Flags interviews whose start time falls outside the configured office-hours window.",
    ),
    "empty_percentage_high": (
        BUILT_IN_NAMES["empty_percentage_high"],
        "Flags submissions where the share of unanswered eligible questions exceeds the configured percentage threshold.",
    ),
    "sampling": (
        BUILT_IN_NAMES["sampling"],
        "Flags submissions whose geographic or demographic group does not match the configured collection targets.",
    ),
    "date_out_of_range": (
        BUILT_IN_NAMES["date_out_of_range"],
        "Flags interviews dated before the configured collection start date or after the end date.",
    ),
    "duplicate_uuid": (
        "Duplicate UUID",
        "Flags submissions sharing the same Kobo _uuid.",
    ),
    "duplicate_id": (
        "Duplicate respondent ID",
        "Flags submissions sharing the same configured unique identifier value.",
    ),
    "missing_values": (
        "Missing key values",
        "Flags submissions missing required core or monitored fields.",
    ),
    "outliers": (
        OUTLIER_NAME,
        "Flags numeric answers far from the other answers, outside limits set from them automatically or by the configured method (IQR, MAD or z-score), on monitored numeric questions.",
    ),
    "ai_review": (
        BUILT_IN_NAMES["ai_review"],
        "Flags typed or transcribed open answers that an AI review found off-topic, incomplete, or inconsistent with the question.",
    ),
    "llm_qualitative": (
        BUILT_IN_NAMES["ai_review"],
        "Flags typed or transcribed open answers that an AI review found off-topic, incomplete, or inconsistent with the question.",
    ),
}

_WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

_CSS = """
:root {
  --ink: #111827;
  --muted: #4b5563;
  --subtle: #6b7280;
  --line: #e5e7eb;
  --bg-soft: #f9fafb;
  --accent: #3730a3;
  --accent-soft: #eef2ff;
  --amber: #b45309;
  --amber-soft: #fffbeb;
  --green: #047857;
  --red: #b91c1c;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  padding: 2rem 1.5rem 3rem;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  color: var(--ink);
  background: #ffffff;
  line-height: 1.5;
  font-size: 14px;
}
main { max-width: 960px; margin: 0 auto; }
header.report-header {
  border-bottom: 2px solid var(--ink);
  padding-bottom: 1rem;
  margin-bottom: 1.5rem;
}
.header-top {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 1rem;
  flex-wrap: wrap;
}
.eyebrow {
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--accent);
  margin: 0 0 0.25rem;
}
h1 {
  font-size: 24px;
  line-height: 1.2;
  margin: 0;
  font-weight: 700;
}
.meta-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 0.5rem 1.25rem;
  margin-top: 0.9rem;
  padding: 0.75rem 1rem;
  background: var(--bg-soft);
  border: 1px solid var(--line);
  border-radius: 6px;
  font-size: 12px;
}
.meta-label { color: var(--subtle); display: block; font-size: 11px; }
.meta-value { font-weight: 600; color: var(--ink); word-break: break-word; }
code, .mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12px;
}
.print-btn {
  padding: 0.45rem 0.9rem;
  border: 1px solid var(--line);
  background: #ffffff;
  color: var(--ink);
  border-radius: 6px;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}
.print-btn:hover { background: var(--bg-soft); }
section { margin-top: 1.75rem; break-inside: avoid-page; }
h2 {
  font-size: 16px;
  font-weight: 700;
  margin: 0 0 0.65rem;
  padding-bottom: 0.35rem;
  border-bottom: 1px solid var(--line);
}
h3 { font-size: 13px; font-weight: 700; margin: 1rem 0 0.4rem; color: var(--muted); }
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 0.75rem;
}
.kpi {
  border: 1px solid var(--line);
  border-radius: 6px;
  padding: 0.75rem 0.9rem;
  background: #ffffff;
}
.kpi-value {
  font-size: 22px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  line-height: 1.2;
}
.kpi-label { font-size: 12px; color: var(--muted); margin-top: 0.15rem; }
.kpi-sub { font-size: 11px; color: var(--subtle); margin-top: 0.1rem; }
table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}
th, td {
  text-align: left;
  padding: 0.45rem 0.6rem;
  border-bottom: 1px solid var(--line);
  vertical-align: top;
}
th {
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--muted);
  background: var(--bg-soft);
  font-weight: 600;
}
td.num, th.num { text-align: right; white-space: nowrap; }
.badge {
  display: inline-block;
  padding: 0.1rem 0.45rem;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 600;
}
.badge-on { background: var(--accent-soft); color: var(--accent); }
.badge-off { background: var(--bg-soft); color: var(--subtle); }
.badge-warn { background: var(--amber-soft); color: var(--amber); }
.note {
  padding: 0.65rem 0.85rem;
  background: var(--bg-soft);
  border: 1px solid var(--line);
  border-radius: 6px;
  color: var(--muted);
  font-size: 13px;
  margin: 0.5rem 0;
}
.dist-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
  gap: 1.25rem;
}
.dist-card {
  border: 1px solid var(--line);
  border-radius: 6px;
  padding: 0.85rem 1rem;
}
.bar-list { list-style: none; padding: 0; margin: 0.5rem 0 0; }
.bar-row {
  display: grid;
  grid-template-columns: 7.5rem 1fr 4.5rem;
  align-items: center;
  gap: 0.5rem;
  font-size: 12px;
  margin-bottom: 0.35rem;
}
.bar-track {
  height: 10px;
  background: var(--bg-soft);
  border-radius: 4px;
  overflow: hidden;
  border: 1px solid var(--line);
}
.bar-fill {
  height: 100%;
  background: var(--accent);
  border-radius: 3px;
}
.bar-count { text-align: right; color: var(--muted); font-variant-numeric: tabular-nums; }
.kv-table td:first-child { width: 32%; color: var(--muted); font-weight: 600; }
.appendix-list { margin: 0.5rem 0 0; padding-left: 1.2rem; }
.appendix-list li { margin-bottom: 0.4rem; }
footer.report-footer {
  margin-top: 2rem;
  padding-top: 0.75rem;
  border-top: 1px solid var(--line);
  font-size: 11px;
  color: var(--subtle);
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.5rem;
}
@media print {
  body { padding: 0; font-size: 11pt; }
  main { max-width: none; }
  .no-print { display: none !important; }
  section { break-inside: avoid; }
  table { page-break-inside: auto; }
  tr { break-inside: avoid; page-break-inside: avoid; }
  thead { display: table-header-group; }
  .kpi, .dist-card, .meta-grid, .note { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
}
""".strip()


def _e(value: Any) -> str:
    return escape("" if value is None else str(value), quote=True)


def _pct(part: int, whole: int) -> str:
    if whole <= 0:
        return "0%"
    return f"{round(part / whole * 100, 1):.1f}%"


def _fmt_num(value: float | None, suffix: str = "") -> str:
    if value is None:
        return "—"
    text = f"{value:,.1f}".rstrip("0").rstrip(".")
    return f"{text}{suffix}"


class _CheckLabels:
    """Every check by the name the app shows."""

    def __init__(self, config: dict[str, Any], rules: list[ValidationRule]) -> None:
        self._names = CheckNames(config)
        self._rules = {rule_key(rule): rule for rule in rules}

    def __call__(self, check: str) -> str:
        if check in _CHECK_DEFINITIONS:
            return _CHECK_DEFINITIONS[check][0]
        if check.startswith("outlier_"):
            return self._names.outlier(check.removeprefix("outlier_"))
        if check in self._rules:
            return self.rule(self._rules[check])
        return BUILT_IN_NAMES.get(check) or check.replace("_", " ").capitalize()

    def rule(self, rule: ValidationRule) -> str:
        return self._names.rule(rule)


def _duration_buckets(values: list[float]) -> list[tuple[str, int]]:
    edges = [
        ("< 5 min", lambda m: m < 5),
        ("5–15 min", lambda m: 5 <= m < 15),
        ("15–30 min", lambda m: 15 <= m < 30),
        ("30–60 min", lambda m: 30 <= m < 60),
        ("60–120 min", lambda m: 60 <= m < 120),
        ("120+ min", lambda m: m >= 120),
    ]
    return [(label, sum(1 for v in values if pred(v))) for label, pred in edges]


def _dk_buckets(submissions: list[SubmissionCurrent]) -> tuple[list[tuple[str, int]], int]:
    rates = [
        (sub.dk_count or 0) / sub.dk_eligible_count * 100.0
        for sub in submissions
        if sub.dk_eligible_count and sub.dk_eligible_count > 0
    ]
    if not rates:
        return [], 0
    edges = [
        ("0%", lambda r: r == 0),
        ("> 0–5%", lambda r: 0 < r <= 5),
        ("5–10%", lambda r: 5 < r <= 10),
        ("10–20%", lambda r: 10 < r <= 20),
        ("20–50%", lambda r: 20 < r <= 50),
        ("50%+", lambda r: r > 50),
    ]
    return [(label, sum(1 for r in rates if pred(r))) for label, pred in edges], len(rates)


def _render_bars(buckets: list[tuple[str, int]], total: int) -> str:
    if not buckets or total <= 0:
        return '<p class="note">No data available for this distribution.</p>'
    peak = max((count for _, count in buckets), default=1) or 1
    rows = []
    for label, count in buckets:
        width = round(count / peak * 100, 1) if count else 0
        rows.append(
            f'<li class="bar-row">'
            f"<span>{_e(label)}</span>"
            f'<span class="bar-track"><span class="bar-fill" style="width:{width}%"></span></span>'
            f'<span class="bar-count">{count:,} ({_pct(count, total)})</span>'
            f"</li>"
        )
    return f'<ul class="bar-list">{"".join(rows)}</ul>'


def _format_rule_expression(rule: ValidationRule) -> str:
    data = rule.rule_data if isinstance(rule.rule_data, dict) else {}
    description = data.get("issue") or data.get("message")
    formula = data.get("check_expression")
    if description and formula:
        return f"{description} — {formula}"
    if description:
        return str(description)
    if formula:
        return str(formula)
    return "Custom validation rule"


_METADATA_FIELDS = frozenset(
    {
        "_id",
        "_uuid",
        "_version_",
        "__version__",
        "_submission_time",
        "_validation_status",
        "_notes",
        "_status",
        "_submitted_by",
        "_tags",
        "_attachments",
        "_geolocation",
        "_xform_id_string",
        "formhub/uuid",
        "meta/instanceID",
        "meta/deprecatedID",
        "meta/rootUuid",
    }
)
_MAX_CLEANING_ROWS = 1000


def _clean_field_path(raw_path: str) -> str:
    return raw_path.lstrip("/").replace("~1", "/").replace("~0", "~")


def _is_metadata_field(field_path: str) -> bool:
    if not field_path or field_path in _METADATA_FIELDS:
        return True
    if field_path.startswith("meta/"):
        return True
    leaf = field_path.rsplit("/", 1)[-1]
    return leaf in _METADATA_FIELDS


def _fmt_cell(value: Any) -> str:
    if value is None or value == "":
        return '<span style="color:var(--subtle)">(blank)</span>'
    text = str(value)
    if len(text) > 120:
        text = text[:117] + "…"
    return _e(text)


def _action_label(op: str) -> str:
    return {"replace": "Changed", "add": "Added", "remove": "Removed"}.get(
        op.lower(), op.capitalize() or "Changed"
    )


def _render_cleaning_log(
    submissions: list[SubmissionCurrent],
    history: list[SubmissionHistory],
    config: dict[str, Any],
    label: _CheckLabels,
) -> str:
    """Render field-level Kobo edits (SubmissionHistory) and review decisions/notes."""
    enumerator_field = get_enumerator_field(config)
    enum_of: dict[int, str] = {}
    for sub in submissions:
        enum_id = answer_text(sub.submission_data, enumerator_field) if enumerator_field else None
        if enum_id:
            enum_of[sub._id] = enum_id

    # 1. Field-level corrections from SubmissionHistory (chronological, deterministic).
    entries: list[tuple[str, int, str, str, Any, Any, str]] = []
    edited_submissions: set[int] = set()
    ordered_history = sorted(
        history,
        key=lambda h: (
            h.timestamp.isoformat() if h.timestamp else "",
            h.kobo_id,
            h.history_id or 0,
        ),
    )
    for item in ordered_history:
        ts = (
            item.timestamp.astimezone(UTC).strftime("%Y-%m-%d %H:%M")
            if item.timestamp and item.timestamp.tzinfo
            else item.timestamp.strftime("%Y-%m-%d %H:%M")
            if item.timestamp
            else "—"
        )
        for patch in item.data_delta or []:
            if not isinstance(patch, dict):
                continue
            field_path = _clean_field_path(str(patch.get("path") or ""))
            if _is_metadata_field(field_path):
                continue
            edited_submissions.add(item.kobo_id)
            entries.append(
                (
                    ts,
                    item.kobo_id,
                    enum_of.get(item.kobo_id, "—"),
                    field_path,
                    patch.get("old"),
                    patch.get("value"),
                    _action_label(str(patch.get("op") or "replace")),
                )
            )

    if entries:
        shown = entries[:_MAX_CLEANING_ROWS]
        edit_rows = "".join(
            f"<tr>"
            f"<td class='mono' style='white-space:nowrap'>{_e(ts)}</td>"
            f"<td class='mono'>#{kobo_id}</td>"
            f"<td>{_e(enum_id)}</td>"
            f"<td class='mono'>{_e(field_path)}</td>"
            f"<td>{_fmt_cell(old_val)}</td>"
            f"<td>{_fmt_cell(new_val)}</td>"
            f"<td><span class='badge badge-on'>{_e(action)}</span></td>"
            f"</tr>"
            for ts, kobo_id, enum_id, field_path, old_val, new_val, action in shown
        )
        cap_note = (
            f'<p class="note">Showing the first {_MAX_CLEANING_ROWS:,} of {len(entries):,} '
            f"field edits across {len(edited_submissions):,} submissions.</p>"
            if len(entries) > _MAX_CLEANING_ROWS
            else (
                f'<p style="font-size:12px;color:var(--muted);margin:0 0 0.5rem">'
                f"{len(entries):,} field edit{'s' if len(entries) != 1 else ''} recorded across "
                f"{len(edited_submissions):,} submission{'s' if len(edited_submissions) != 1 else ''}.</p>"
            )
        )
        edits_html = (
            "<h3>Field-level corrections (Kobo edit history)</h3>"
            f"{cap_note}"
            "<table><thead><tr>"
            "<th>Date (UTC)</th><th>Submission</th><th>Enumerator</th>"
            "<th>Question</th><th>Old value</th><th>New value</th><th>Action</th>"
            f"</tr></thead><tbody>{edit_rows}</tbody></table>"
        )
    else:
        edits_html = (
            '<h3>Field-level corrections (Kobo edit history)</h3><p class="note">'
            "No field-level corrections were recorded in Kobo for this period.</p>"
        )

    # 2. Review decisions (Not Approved, On Hold, or any submission carrying reviewer notes).
    decision_rows = []
    for sub in sorted(submissions, key=lambda s: s._id):
        state = review_state(sub)
        note = (sub.reviewer_notes or "").strip()
        rejected = is_not_approved(sub)
        on_hold = state == ON_HOLD
        if not (rejected or on_hold or note):
            continue
        decision = (
            '<span class="badge badge-warn">Not approved</span>'
            if rejected
            else '<span class="badge badge-off">On hold</span>'
            if on_hold
            else '<span class="badge badge-on">Approved</span>'
            if is_approved(sub)
            else '<span class="badge badge-off">Needs review</span>'
        )
        checks = sorted({str(i.get("check", "")) for i in (sub.data_quality_issues or []) if i})
        checks_text = ", ".join(label(c) for c in checks) if checks else "—"
        note_cell = _e(note) if note else '<span style="color:var(--subtle)">—</span>'
        decision_rows.append(
            f"<tr>"
            f"<td class='mono'>#{sub._id}</td>"
            f"<td>{_e(enum_of.get(sub._id, '—'))}</td>"
            f"<td>{decision}</td>"
            f"<td>{_e(checks_text)}</td>"
            f"<td>{note_cell}</td>"
            f"</tr>"
        )

    if decision_rows:
        decisions_html = (
            "<h3>Rejected, on-hold &amp; annotated submissions</h3>"
            "<table><thead><tr>"
            "<th>Submission</th><th>Enumerator</th><th>Decision</th>"
            "<th>Flagged checks</th><th>Reviewer note</th>"
            f"</tr></thead><tbody>{''.join(decision_rows)}</tbody></table>"
        )
    else:
        decisions_html = (
            '<h3>Rejected, on-hold &amp; annotated submissions</h3><p class="note">'
            "No submissions were rejected, placed on hold, or annotated in this period.</p>"
        )

    return edits_html + decisions_html


def _render_form_changes_log(form_changes: list[FormChange]) -> str:
    """Render Kobo form changes detected during collection."""
    if not form_changes:
        return (
            '<h3>Kobo form changes detected</h3><p class="note">'
            "No changes to the deployed Kobo form were detected in this period.</p>"
        )

    rows_html: list[str] = []
    for fc in form_changes:
        when = fc.detected_at.strftime("%Y-%m-%d %H:%M") if fc.detected_at else "—"
        phase = (
            f"Mid-collection (after {fc.submissions_before:,} submissions)"
            if fc.submissions_before > 0
            else "Before collection"
        )
        version = (
            f"{fc.previous_version_id[:8]} → {fc.kobo_version_id[:8]}"
            if fc.previous_version_id and fc.kobo_version_id
            else (fc.kobo_version_id[:8] if fc.kobo_version_id else "—")
        )
        s = fc.summary or {}
        parts = []
        if s.get("questions_removed"):
            parts.append(f"{s['questions_removed']} removed")
        if s.get("questions_added"):
            parts.append(f"{s['questions_added']} added")
        if s.get("questions_modified"):
            parts.append(f"{s['questions_modified']} edited")
        if s.get("choices_changed"):
            parts.append(f"{s['choices_changed']} choice change(s)")
        if s.get("audit_changed"):
            parts.append("audit log changed")
        summary_str = ", ".join(parts) or "Form updated"

        details = []
        for item in (fc.changes or [])[:8]:
            name = item.get("name", "")
            kind = item.get("kind", "")
            field = item.get("field")
            if kind == "question_removed":
                details.append(f"Removed {name}")
            elif kind == "question_added":
                details.append(f"Added {name}")
            elif kind == "question_modified" and field:
                details.append(f"{name} ({field})")
            elif kind.startswith("choice_"):
                details.append(f"Choice {item.get('list_name', '')}/{name}")
            elif kind == "audit_changed":
                details.append("Audit log toggled")
        extra = len(fc.changes or []) - len(details)
        if extra > 0:
            details.append(f"+{extra} more")

        affected_list = fc.affected_checks or []
        affected_str = (
            f"{len(affected_list)} affected: "
            + ", ".join(a.get("name", "") for a in affected_list[:3])
            if affected_list
            else "None"
        )
        rows_html.append(
            "<tr>"
            f"<td class='mono'>{_e(when)}</td>"
            f"<td>{_e(phase)}</td>"
            f"<td class='mono'>{_e(version)}</td>"
            f"<td><strong>{_e(summary_str)}</strong><br>"
            f"<span style='color:var(--muted);font-size:11px'>{_e('; '.join(details))}</span></td>"
            f"<td>{_e(affected_str)}</td>"
            "</tr>"
        )

    return (
        f"<h3>Kobo form changes detected ({len(form_changes):,})</h3>"
        "<table><thead><tr>"
        "<th>Detected (UTC)</th><th>Timing</th><th>Kobo version</th>"
        "<th>Changes</th><th>Checks affected</th>"
        f"</tr></thead><tbody>{''.join(rows_html)}</tbody></table>"
    )


def build_quality_report_html(
    *,
    survey: SurveyConfig,
    submissions: list[SubmissionCurrent],
    rules: list[ValidationRule],
    rule_hash: str,
    history: list[SubmissionHistory] | None = None,
    form_changes: list[FormChange] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    generated_at: datetime | None = None,
) -> str:
    """Render a self-contained, reproducible HTML data quality report."""
    config = survey.config_data or {}
    label = _CheckLabels(config, rules)
    stamp = (generated_at or datetime.now(UTC)).astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")

    overview = quality_overview(submissions, config)
    summary = overview.summary
    perf = compute_performance(submissions, config)
    minute_values, from_start_end = durations(submissions, config)
    cleaning_log_html = _render_cleaning_log(submissions, history or [], config, label)
    form_changes_html = _render_form_changes_log(form_changes or [])

    total = summary.submissions
    gp = get_global_parameters(config)
    qc = get_quality_checks(config)
    checks_status = built_in_checks(config)

    # Observed rule hashes recorded on submissions (helps spot unchecked / stale rows).
    sub_hashes = Counter(sub.validation_rule_hash or "(not yet checked)" for sub in submissions)

    # Date range string
    range_start = overview.date_range.get("start")
    range_end = overview.date_range.get("end")
    if start_date or end_date:
        period_label = f"{start_date or 'Beginning'} to {end_date or 'Present'}"
    elif range_start or range_end:
        period_label = f"{range_start or '—'} to {range_end or '—'}"
    else:
        period_label = "No submissions"

    # 1. Submission counts by status
    status_rows = [
        ("Approved", summary.approved),
        ("Not approved", summary.not_approved),
        ("Needs review", summary.needs_review),
        ("On hold", summary.on_hold),
        ("Clean (unreviewed)", summary.clean),
    ]
    status_table_rows = "".join(
        f"<tr><td>{_e(label)}</td><td class='num'>{count:,}</td>"
        f"<td class='num'>{_pct(count, total)}</td></tr>"
        for label, count in status_rows
    )

    # 2. Issue frequency by check
    flagged_checks = [row for row in overview.by_check if row.flagged > 0]
    quiet_on = [row for row in overview.by_check if row.flagged == 0 and row.on]
    if total == 0:
        checks_section_html = '<p class="note">No submissions in this period.</p>'
    elif not flagged_checks:
        quiet_names = ", ".join(label(r.check) for r in quiet_on)
        extra = (
            f" Active checks that ran with zero flags: {_e(quiet_names)}." if quiet_names else ""
        )
        checks_section_html = (
            f'<p class="note">No submissions were flagged by any check in this period.{extra}</p>'
        )
    else:
        rows_html = []
        for row in flagged_checks:
            status_badge = (
                '<span class="badge badge-on">Built-in</span>'
                if row.on is True
                else '<span class="badge badge-off">Off now</span>'
                if row.on is False
                else '<span class="badge badge-warn">Custom rule</span>'
            )
            top = (
                f"{_e(row.top_enumerator.id)} ({row.top_enumerator.flagged}/{row.top_enumerator.submissions})"
                if row.top_enumerator
                else "—"
            )
            rows_html.append(
                f"<tr>"
                f"<td><strong>{_e(label(row.check))}</strong><br>"
                f"<span class='mono' style='color:var(--subtle)'>{_e(row.check)}</span></td>"
                f"<td>{status_badge}</td>"
                f"<td class='num'>{row.flagged:,} ({_pct(row.flagged, total)})</td>"
                f"<td class='num'>{row.issues:,}</td>"
                f"<td class='num'>{row.needs_review:,}</td>"
                f"<td>{top}</td>"
                f"</tr>"
            )
        quiet_note = ""
        if quiet_on:
            quiet_names = ", ".join(_e(label(r.check)) for r in quiet_on)
            quiet_note = (
                f'<p class="note">Active checks with 0 flagged submissions: {quiet_names}.</p>'
            )
        checks_section_html = (
            "<table><thead><tr>"
            "<th>Check</th><th>Type</th><th class='num'>Flagged</th>"
            "<th class='num'>Issues</th><th class='num'>Needs review</th><th>Top enumerator</th>"
            f"</tr></thead><tbody>{''.join(rows_html)}</tbody></table>{quiet_note}"
        )

    # 3. Enumerator table
    if perf.unavailable:
        enum_section_html = f'<p class="note">{_e(perf.unavailable[0].reason)}</p>'
    elif not perf.enumerators and not perf.no_enumerator:
        enum_section_html = '<p class="note">No enumerator records in this period.</p>'
    else:
        enum_rows = [
            (
                f"<tr>"
                f"<td><strong>{_e(e.id)}</strong></td>"
                f"<td class='num'>{e.submissions:,}</td>"
                f"<td class='num'>{e.flagged:,} ({_pct(e.flagged, e.submissions)})</td>"
                f"<td class='num'>{e.approved:,} ({_pct(e.approved, e.submissions)})</td>"
                f"<td class='num'>{e.not_approved:,}</td>"
                f"<td class='num'>{e.needs_review:,}</td>"
                f"<td class='num'>{_fmt_num(e.duration_minutes, ' min')}</td>"
                f"<td class='num'>{_fmt_num(e.dk_rate, '%')}</td>"
                f"</tr>"
            )
            for e in sorted(
                perf.enumerators,
                key=lambda item: (
                    -item.flagged / item.submissions if item.submissions else 0,
                    item.id,
                ),
            )
        ]
        if perf.no_enumerator:
            ne = perf.no_enumerator
            enum_rows.append(
                f"<tr>"
                f"<td><em>No enumerator recorded</em></td>"
                f"<td class='num'>{ne.submissions:,}</td>"
                f"<td class='num'>{ne.flagged:,} ({_pct(ne.flagged, ne.submissions)})</td>"
                f"<td class='num'>{ne.approved:,} ({_pct(ne.approved, ne.submissions)})</td>"
                f"<td class='num'>{ne.not_approved:,}</td>"
                f"<td class='num'>{ne.needs_review:,}</td>"
                f"<td class='num'>{_fmt_num(ne.duration_minutes, ' min')}</td>"
                f"<td class='num'>{_fmt_num(ne.dk_rate, '%')}</td>"
                f"</tr>"
            )
        enum_section_html = (
            "<table><thead><tr>"
            "<th>Enumerator</th><th class='num'>Submissions</th><th class='num'>Flagged</th>"
            "<th class='num'>Approved</th><th class='num'>Not approved</th>"
            "<th class='num'>Needs review</th><th class='num'>Median duration</th>"
            "<th class='num'>DK rate</th>"
            f"</tr></thead><tbody>{''.join(enum_rows)}</tbody></table>"
        )

    # 4. Duration & DK distributions
    if minute_values:
        ordered_m = sorted(minute_values)
        q1, med, q3 = (
            quantiles(ordered_m, n=4, method="inclusive")
            if len(ordered_m) > 1
            else (ordered_m[0], ordered_m[0], ordered_m[0])
        )
        dur_stats = (
            f"<p style='font-size:12px;color:var(--muted);margin:0.25rem 0 0.5rem'>"
            f"Measured on {len(minute_values):,} submissions ({from_start_end:,} from start/end). "
            f"Min {_fmt_num(ordered_m[0], ' min')} · Q1 {_fmt_num(q1, ' min')} · "
            f"Median {_fmt_num(med, ' min')} · Q3 {_fmt_num(q3, ' min')} · "
            f"Max {_fmt_num(ordered_m[-1], ' min')}.</p>"
        )
        dur_html = dur_stats + _render_bars(_duration_buckets(minute_values), len(minute_values))
    else:
        dur_html = '<p class="note">No measurable interview durations in this period.</p>'

    dk_buckets, dk_measured = _dk_buckets(submissions)
    if dk_measured > 0:
        dk_stats = (
            f"<p style='font-size:12px;color:var(--muted);margin:0.25rem 0 0.5rem'>"
            f"Pooled don't-know rate: <strong>{_fmt_num(summary.dk_rate, '%')}</strong> "
            f"across {dk_measured:,} submissions with DK-eligible questions.</p>"
        )
        dk_html = dk_stats + _render_bars(dk_buckets, dk_measured)
    else:
        dk_html = '<p class="note">No don\'t-know eligible questions recorded in this period.</p>'

    # 5. Configuration & Active Rules
    weekend_str = ", ".join(
        _WEEKDAY_NAMES[d] for d in (qc.weekend_days or []) if isinstance(d, int) and 0 <= d < 7
    )
    outlier_limits = (
        "Automatic limits"
        if qc.outlier_method == "auto"
        else f"{(qc.outlier_method or 'iqr').upper()} × {qc.outlier_threshold}"
    )
    config_pairs = [
        ("Validation rule hash", f"<code>{_e(rule_hash)}</code>"),
        (
            "Core identifiers",
            _e(
                ", ".join(
                    f"{k}={v}"
                    for k in ("enumerator", "date_interview", "start_time", "end_time")
                    if (v := get_core_identifier(config, k))
                )
                or "Default / unset"
            ),
        ),
        (
            "Collection window",
            _e(
                f"{gp.data_collection_start_date or '—'} to {gp.data_collection_end_date or '—'}"
                if (gp.data_collection_start_date or gp.data_collection_end_date)
                else "Not set"
            ),
        ),
        (
            "Duration limits",
            _e(
                f"Min {gp.min_survey_duration_minutes} min / Max {gp.max_survey_duration_minutes} min"
                if (
                    gp.min_survey_duration_minutes is not None
                    or gp.max_survey_duration_minutes is not None
                )
                else "Not set"
            ),
        ),
        (
            "Don't-know threshold",
            _e(
                f"{qc.dk_percentage_threshold}%"
                if qc.flag_dk_percentage and qc.dk_percentage_threshold is not None
                else "Off"
            ),
        ),
        (
            "Office hours",
            _e(
                f"{qc.office_hours_start} – {qc.office_hours_end}"
                if qc.flag_office_hours and qc.office_hours_start and qc.office_hours_end
                else "Off"
            ),
        ),
        ("Weekend days", _e(weekend_str or "Off")),
        (
            "Outlier check",
            _e(
                f"{outlier_limits} on {len(qc.outlier_variables)} variable(s)"
                if qc.flag_outliers and qc.outlier_variables
                else "Off"
            ),
        ),
        (
            "Submission rule hashes observed",
            ", ".join(f"<code>{_e(h)}</code> ({c:,})" for h, c in sub_hashes.most_common())
            if sub_hashes
            else "—",
        ),
    ]
    config_table_html = (
        '<table class="kv-table"><tbody>'
        + "".join(f"<tr><td>{_e(k)}</td><td>{v}</td></tr>" for k, v in config_pairs)
        + "</tbody></table>"
    )

    active_rules = sorted(
        (r for r in rules if r.is_active),
        key=lambda r: (r.rule_name, str(r.rule_id)),
    )
    if active_rules:
        rule_rows = "".join(
            f"<tr><td><strong>{_e(label.rule(r))}</strong></td>"
            f"<td>{_e(_format_rule_expression(r))}</td>"
            f"<td class='mono'>{_e(str(r.rule_id)[:8])}</td></tr>"
            for r in active_rules
        )
        rules_html = (
            "<h3>Active custom validation rules</h3>"
            "<table><thead><tr><th>Rule name</th><th>Definition</th><th>ID</th></tr></thead>"
            f"<tbody>{rule_rows}</tbody></table>"
        )
    else:
        rules_html = (
            '<h3>Active custom validation rules</h3><p class="note">'
            "No custom validation rules are active for this survey.</p>"
        )

    # 6. Methodology appendix
    appendix_items = []
    for key, is_on in checks_status:
        title, definition = _CHECK_DEFINITIONS.get(
            key, (label(key), "Built-in survey quality check.")
        )
        state = (
            '<span class="badge badge-on">On</span>'
            if is_on
            else '<span class="badge badge-off">Off</span>'
        )
        appendix_items.append(f"<li>{state} <strong>{_e(title)}</strong>: {_e(definition)}</li>")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Data Quality Report — {_e(survey.survey_name)}</title>
  <style>{_CSS}</style>
</head>
<body>
<main>
  <header class="report-header">
    <div class="header-top">
      <div>
        <p class="eyebrow">Field Compass · Survey Data Quality Report</p>
        <h1>{_e(survey.survey_name)}</h1>
      </div>
      <button type="button" class="print-btn no-print" onclick="window.print()">Print / Save as PDF</button>
    </div>
    <div class="meta-grid">
      <div><span class="meta-label">Period covered</span><span class="meta-value">{_e(period_label)}</span></div>
      <div><span class="meta-label">Kobo project</span><span class="meta-value mono">{_e(survey.kobo_asset_id or "—")}</span></div>
      <div><span class="meta-label">Validation rule hash</span><span class="meta-value mono">{_e(rule_hash)}</span></div>
      <div><span class="meta-label">Generated</span><span class="meta-value">{_e(stamp)}</span></div>
    </div>
  </header>

  <section>
    <h2>1. Summary &amp; Submission Status</h2>
    <div class="kpi-grid">
      <div class="kpi">
        <div class="kpi-value">{total:,}</div>
        <div class="kpi-label">Submissions</div>
        <div class="kpi-sub">{summary.clean:,} clean · {summary.flagged:,} flagged</div>
      </div>
      <div class="kpi">
        <div class="kpi-value">{_pct(summary.flagged, total)}</div>
        <div class="kpi-label">Flagged rate</div>
        <div class="kpi-sub">{_fmt_num(summary.issues_per_submission)} issues / submission</div>
      </div>
      <div class="kpi">
        <div class="kpi-value">{_pct(summary.approved, total)}</div>
        <div class="kpi-label">Approved</div>
        <div class="kpi-sub">{summary.approved:,} approved · {summary.not_approved:,} not approved</div>
      </div>
      <div class="kpi">
        <div class="kpi-value">{_fmt_num(summary.duration_minutes, " min")}</div>
        <div class="kpi-label">Median duration</div>
        <div class="kpi-sub">{summary.duration_measured:,} measured</div>
      </div>
      <div class="kpi">
        <div class="kpi-value">{_fmt_num(summary.dk_rate, "%")}</div>
        <div class="kpi-label">Don't-know rate</div>
        <div class="kpi-sub">Pooled over eligible questions</div>
      </div>
    </div>
    <h3>Submissions by review status</h3>
    <table>
      <thead><tr><th>Status</th><th class="num">Count</th><th class="num">Share</th></tr></thead>
      <tbody>{status_table_rows}</tbody>
    </table>
  </section>

  <section>
    <h2>2. Issue Frequency by Check</h2>
    {checks_section_html}
  </section>

  <section>
    <h2>3. Enumerator Performance</h2>
    {enum_section_html}
  </section>

  <section>
    <h2>4. Duration &amp; Don't-Know Distributions</h2>
    <div class="dist-grid">
      <div class="dist-card">
        <h3 style="margin-top:0">Interview duration</h3>
        {dur_html}
      </div>
      <div class="dist-card">
        <h3 style="margin-top:0">Don't-know rate per submission</h3>
        {dk_html}
      </div>
    </div>
  </section>

  <section>
    <h2>5. Data Cleaning Log</h2>
    {cleaning_log_html}
    {form_changes_html}
  </section>

  <section>
    <h2>6. Configuration &amp; Rules Run</h2>
    {config_table_html}
    {rules_html}
  </section>

  <section>
    <h2>7. Methodology Appendix</h2>
    <p style="font-size:13px;color:var(--muted);margin:0 0 0.5rem">
      <strong>Metric definitions:</strong> <em>Flagged</em> counts submissions with at least one quality issue,
      regardless of review decision. <em>Don't-know rate</em> is pooled across questions that allow a don't-know
      answer (never across all fields). <em>Median duration</em> uses elapsed interview minutes between start and end
      timestamps (or audit logs when available).
    </p>
    <h3>Built-in checks</h3>
    <ul class="appendix-list">{"".join(appendix_items)}</ul>
  </section>

  <footer class="report-footer">
    <span>Survey ID: <code>{_e(survey.survey_id)}</code> · Rule hash: <code>{_e(rule_hash)}</code></span>
    <span>Generated by Field Compass on {_e(stamp)}</span>
  </footer>
</main>
</body>
</html>
"""
