"""
Which question in a form is likely the enumerator ID, the interview date, the
start and end times, and consent.

The app cannot know what a form calls these: a form may name them anything,
or not ask them at all. What it can do is recognise the conventional names
when they are present, which covers most forms built from a template or by
someone who has built one before.

The one copy of this guess: the New survey page and Settings ask for it
(``POST /api/lint/identifier-suggestions``), and an assistant adding a survey
uses it directly (services/new_surveys.py), so the two never suggest
differently. Two rules keep a suggestion from becoming a wrong answer:

1. **Only names the form contains, matched exactly.** As a substring,
   ``consent`` would offer ``consent_witness_signature``, and a signature is
   not consent: the checks built on it would read the wrong question for the
   life of the survey.
2. **Filled in only when exactly one name matches.** A form with both
   ``consent`` and ``informed_consent`` gives no basis for choosing, and a
   field that already looks answered is one nobody re-reads. Both are offered
   at the top of the list instead, for the person to choose.
"""

from __future__ import annotations

from typing import Any

# Conventional names per identifier, most conventional first. Order is the
# whole value of the list: it is the order several matches are offered in.
CANDIDATES: dict[str, list[str]] = {
    "enumerator": [
        "enumerator_id",
        "enumerator",
        "enumerator_name",
        "enumerator_code",
        "enum_id",
        "enum_name",
        "interviewer_id",
        "interviewer",
        "interviewer_name",
    ],
    "consent": ["consent", "consent_given", "respondent_consent", "informed_consent"],
    "date_interview": ["today", "date", "interview_date", "date_interview"],
    "start_time": ["start", "start_time"],
    "end_time": ["end", "end_time"],
}

# The questions an identifier can be: the answer types the app's question
# pickers list (frontend/utils/koboDataUtils.ts), and the start, end and today
# metadata. Matched exactly, as `end` is a prefix of end_group and end_repeat.
_ANSWER_TYPES = (
    "select_one",
    "select_multiple",
    "integer",
    "decimal",
    "calculate",
    "text",
    "date",
    "datetime",
)
_METADATA_TYPES = ("start", "end", "today")


def _question_names(survey_rows: list[Any]) -> set[str]:
    names = set()
    for row in survey_rows:
        if not isinstance(row, dict) or not row.get("name"):
            continue
        kind = str(row.get("type") or "")
        if kind in _METADATA_TYPES or kind.startswith(_ANSWER_TYPES):
            names.add(str(row["name"]))
    return names


def suggest(survey_rows: list[Any]) -> dict[str, dict[str, Any]]:
    """
    For each identifier, every conventional name the form has, in candidate
    order (``suggested``), and the one to fill in (``filled``): the name when
    exactly one matches, else None.
    """
    present = _question_names(survey_rows)
    found = {}
    for field, candidates in CANDIDATES.items():
        suggested = [name for name in candidates if name in present]
        found[field] = {
            "suggested": suggested,
            "filled": suggested[0] if len(suggested) == 1 else None,
        }
    return found
