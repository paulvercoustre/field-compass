"""Unit tests for Kobo form change detection and impact analysis."""

from types import SimpleNamespace

from services.form_changes import diff_forms, find_affected_checks


def _base_form():
    return {
        "has_audit": True,
        "survey": [
            {
                "name": "enumerator",
                "type": "select_one",
                "list_name": "enums",
                "label::English (en)": "Enumerator",
            },
            {
                "name": "income",
                "type": "integer",
                "label::English (en)": "Monthly income",
                "relevant": "${consent} = 'yes'",
                "constraint": ". >= 0",
            },
            {
                "name": "water",
                "type": "select_one",
                "list_name": "water_sources",
                "label::English (en)": "Main water source",
            },
        ],
        "choices": [
            {"list_name": "water_sources", "name": "piped", "label::English (en)": "Piped water"},
            {"list_name": "water_sources", "name": "well", "label::English (en)": "Protected well"},
        ],
    }


def test_diff_forms_identical_returns_empty():
    form = _base_form()
    changes, summary = diff_forms(form, form)
    assert changes == []
    assert summary == {
        "questions_added": 0,
        "questions_removed": 0,
        "questions_modified": 0,
        "choices_changed": 0,
        "audit_changed": False,
        "affected_checks": 0,
    }


def test_diff_forms_detects_question_choice_and_audit_changes():
    old_form = _base_form()
    new_form = {
        "has_audit": False,
        "survey": [
            {
                "name": "enumerator",
                "type": "select_one",
                "list_name": "enums",
                "label::English (en)": "Enumerator",
            },
            {
                "name": "income",
                "type": "text",
                "label::English (en)": "Household monthly income",
                "relevant": "${consent} = 'yes' and ${adult} = '1'",
                "constraint": ". >= 0",
            },
            {"name": "gps_note", "type": "text", "label::English (en)": "GPS note"},
        ],
        "choices": [
            {
                "list_name": "water_sources",
                "name": "piped",
                "label::English (en)": "Tap / piped water",
            },
            {"list_name": "water_sources", "name": "borehole", "label::English (en)": "Borehole"},
        ],
    }

    changes, summary = diff_forms(old_form, new_form, preferred_label_col="label::English (en)")

    assert summary["questions_removed"] == 1
    assert summary["questions_added"] == 1
    assert summary["questions_modified"] == 1
    assert summary["choices_changed"] == 3  # well removed, borehole added, piped renamed
    assert summary["audit_changed"] is True

    kinds = {(c["kind"], c["name"], c.get("field")) for c in changes}
    assert ("question_removed", "water", None) in kinds
    assert ("question_added", "gps_note", None) in kinds
    assert ("question_modified", "income", "type") in kinds
    assert ("question_modified", "income", "relevant") in kinds
    assert ("question_modified", "income", "label") in kinds
    assert ("choice_removed", "well", None) in kinds
    assert ("choice_added", "borehole", None) in kinds
    assert ("choice_modified", "piped", "label") in kinds
    assert ("audit_changed", "audit", "has_audit") in kinds

    # Breaking changes sort before warning and info.
    severities = [c["severity"] for c in changes]
    rank = {"breaking": 0, "warning": 1, "info": 2}
    assert [rank[s] for s in severities] == sorted(rank[s] for s in severities)


def test_find_affected_checks_flags_removed_and_retyped_variables():
    changes = [
        {"kind": "question_removed", "severity": "breaking", "name": "water", "field": None},
        {
            "kind": "question_modified",
            "severity": "breaking",
            "name": "income",
            "field": "type",
            "before": "integer",
            "after": "text",
        },
        {"kind": "question_modified", "severity": "info", "name": "enumerator", "field": "label"},
    ]
    config_data = {
        "core_identifiers": {"enumerator": "enumerator", "consent": "water"},
        "quality_checks": {"outlier_variables": ["income", "hh_size"]},
        "open_answers": {
            "enabled": True,
            "questions": [{"path": "section/water", "translate": True, "review": True}],
        },
    }
    rules = [
        SimpleNamespace(
            is_active=True,
            rule_name="High income check",
            rule_data={"variables_involved": ["income"], "check_expression": "income > 100000"},
        ),
        SimpleNamespace(
            is_active=False,
            rule_name="Inactive water check",
            rule_data={"variables_involved": ["water"], "check_expression": "water == 'other'"},
        ),
    ]

    affected = find_affected_checks(changes, config_data, rules)
    kinds_and_vars = {(a["kind"], a["variable"]) for a in affected}
    assert ("core_identifier", "water") in kinds_and_vars
    assert ("outlier_variable", "income") in kinds_and_vars
    assert ("open_answer", "water") in kinds_and_vars
    assert ("custom_check", "income") in kinds_and_vars
    # Inactive rule and label-only edit should not be flagged.
    assert not any(a["name"] == "Inactive water check" for a in affected)
    assert not any(a["variable"] == "enumerator" for a in affected)


def test_record_form_change_uses_configured_survey_and_choice_label_columns(
    test_db, test_survey_config
):
    from services.form_changes import record_form_change

    old_form = {
        "survey": [
            {
                "name": "water",
                "type": "select_one",
                "list_name": "water_sources",
                "label::English (en)": "Water source",
                "label::French (fr)": "Source d'eau",
            }
        ],
        "choices": [
            {
                "list_name": "water_sources",
                "name": "well",
                "label::English (en)": "Well",
                "label::French (fr)": "Puits",
            }
        ],
    }
    new_form = {
        "survey": [
            {
                "name": "water",
                "type": "select_one",
                "list_name": "water_sources",
                "label::English (en)": "Water source",
                "label::French (fr)": "Source d'eau potable",
            }
        ],
        "choices": [
            {
                "list_name": "water_sources",
                "name": "well",
                "label::English (en)": "Well",
                "label::French (fr)": "Puits protégé",
            }
        ],
    }

    test_survey_config.config_data = {
        "kobo_tool": {
            **old_form,
            "label_column_survey": "label::French (fr)",
            "label_column_choices": "label::French (fr)",
        }
    }
    test_db.flush()

    row = record_form_change(test_db, test_survey_config, old_form, new_form)
    assert row is not None
    by_kind = {c["kind"]: c for c in row.changes}
    assert by_kind["question_modified"]["before"] == "Source d'eau"
    assert by_kind["question_modified"]["after"] == "Source d'eau potable"
    assert by_kind["choice_modified"]["before"] == "Puits"
    assert by_kind["choice_modified"]["after"] == "Puits protégé"


def test_sync_kobo_form_history_backfills_pre_and_mid_collection_versions(
    test_db, test_survey_config
):
    from datetime import datetime

    from database.models import FormChange, SubmissionCurrent
    from services.form_changes import (
        list_form_changes,
        submission_counts_by_version,
        sync_kobo_form_history,
    )

    test_survey_config.kobo_asset_id = "aHist123"
    test_survey_config.config_data = {
        "quality_checks": {"outlier_variables": ["income"]},
        "kobo_tool": {"label_column_survey": "label::English (en)"},
    }
    test_db.flush()

    # Two submissions collected under v2 (before v3 was deployed), one under v3.
    test_db.add_all(
        [
            SubmissionCurrent(
                _id=1001,
                survey_id=test_survey_config.survey_id,
                _uuid="u-1001",
                _submission_time=datetime(2026, 10, 12, 10, 0, 0),
                end=datetime(2026, 10, 12, 9, 55, 0),
                submission_data={"__version__": "v2_uid", "income": 500},
            ),
            SubmissionCurrent(
                _id=1002,
                survey_id=test_survey_config.survey_id,
                _uuid="u-1002",
                _submission_time=datetime(2026, 10, 14, 10, 0, 0),
                end=datetime(2026, 10, 14, 9, 55, 0),
                submission_data={"__version__": "v2_uid", "income": 700},
            ),
            SubmissionCurrent(
                _id=1003,
                survey_id=test_survey_config.survey_id,
                _uuid="u-1003",
                _submission_time=datetime(2026, 10, 16, 10, 0, 0),
                end=datetime(2026, 10, 16, 9, 55, 0),
                submission_data={"__version__": "v3_uid", "income": "700"},
            ),
        ]
    )
    test_db.flush()

    v1_payload = {
        "uid": "v1_uid",
        "content": {
            "translations": ["English (en)"],
            "survey": [
                {"name": "income", "type": "integer", "label": ["Monthly income"]},
            ],
            "choices": [],
        },
    }
    v2_payload = {
        "uid": "v2_uid",
        "content": {
            "translations": ["English (en)"],
            "survey": [
                {"name": "income", "type": "integer", "label": ["Monthly income"]},
                {"name": "hh_size", "type": "integer", "label": ["Household size"]},
            ],
            "choices": [],
        },
    }
    v3_payload = {
        "uid": "v3_uid",
        "content": {
            "translations": ["English (en)"],
            "survey": [
                {"name": "income", "type": "text", "label": ["Monthly income"]},
                {"name": "hh_size", "type": "integer", "label": ["Household size"]},
            ],
            "choices": [],
        },
    }

    class FakeFetcher:
        def __init__(self):
            self.version_calls = []

        def get_deployed_versions(self, asset_uid, asset_info=None, max_versions=30):
            return [
                {"uid": "v1_uid", "date_deployed": "2026-10-01T08:00:00Z", "content_hash": "h1"},
                {"uid": "v2_uid", "date_deployed": "2026-10-05T08:00:00Z", "content_hash": "h2"},
                # Same content hash as v2: should be skipped without extra fetch
                {
                    "uid": "v2_dup_uid",
                    "date_deployed": "2026-10-06T08:00:00Z",
                    "content_hash": "h2",
                },
                {"uid": "v3_uid", "date_deployed": "2026-10-15T08:00:00Z", "content_hash": "h3"},
            ]

        def get_asset_version(self, asset_uid, version_uid):
            self.version_calls.append(version_uid)
            return {
                "v1_uid": v1_payload,
                "v2_uid": v2_payload,
                "v2_dup_uid": v2_payload,
                "v3_uid": v3_payload,
            }[version_uid]

    fetcher = FakeFetcher()
    added = sync_kobo_form_history(test_db, test_survey_config, fetcher)
    test_db.flush()

    assert added == 2
    rows = list_form_changes(test_db, test_survey_config.survey_id)
    assert len(rows) == 2

    # Newest first: v3 (mid-collection, 2 submissions before, outlier check affected)
    latest, earlier = rows[0], rows[1]
    assert latest.kobo_version_id == "v3_uid"
    assert latest.submissions_before == 2
    assert latest.acknowledged_at is None
    assert latest.summary["affected_checks"] == 1
    assert latest.affected_checks[0]["variable"] == "income"

    # Earlier: v2 (before collection, 0 submissions before, auto-acknowledged)
    assert earlier.kobo_version_id == "v2_uid"
    assert earlier.previous_version_id == "v1_uid"
    assert earlier.submissions_before == 0
    assert earlier.acknowledged_at is not None
    assert earlier.summary["questions_added"] == 1

    # Per-version submission counts
    counts = submission_counts_by_version(test_db, test_survey_config.survey_id)
    assert counts == {"v2_uid": 2, "v3_uid": 1}

    # Re-running sync is idempotent and makes no redundant version fetches.
    fetcher.version_calls.clear()
    added_again = sync_kobo_form_history(test_db, test_survey_config, fetcher)
    assert added_again == 0
    assert fetcher.version_calls == []
    assert (
        test_db.query(FormChange)
        .filter(FormChange.survey_id == test_survey_config.survey_id)
        .count()
        == 2
    )
