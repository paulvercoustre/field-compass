"""
The validation hash covers every setting the checks read, and only those;
neither hash moves when only the code reading the config changes.

Every submission stores the hash it was checked under; a different hash on
the next pull re-checks the whole survey. The expected values were computed
when the validation hash took the checked config sections whole (2026-12-13):
the AI-rules hash still has the values it had before the quality-check
settings were typed (services/survey_config.py).
"""

from datetime import date
from uuid import uuid4

import pytest

from database.models import SurveyConfig
from etl.hfc_engine import CHECKED_SECTIONS, UNCHECKED_SETTINGS, HFCEngine
from services.survey_config import GlobalParameters, QualityChecks
from utils.rule_versioning import generate_llm_rules_hash

CONFIGS = {
    "empty": {},
    "typical": {
        "core_identifiers": {"enumerator": "enum", "date_interview": "today"},
        "special_values": {"dk_value": [-99, -98], "dk_string_value": ["dk", "refused"]},
        "global_parameters": {
            "data_collection_start_date": "2026-01-01",
            "data_collection_end_date": "2026-03-31",
            "min_survey_duration_minutes": 10,
            "max_survey_duration_minutes": 90.5,
        },
        "quality_checks": {
            "flag_out_of_period": True,
            "flag_weekend": True,
            "weekend_days": [4, 5],
            "flag_office_hours": True,
            "office_hours_start": "07:30",
            "office_hours_end": "18:00",
            "flag_outliers": True,
            "outlier_variables": ["income", "age"],
            "outlier_method": "mad",
            "outlier_threshold": 3,
            "flag_dk_percentage": True,
            "dk_percentage_threshold": 40,
            "flag_empty_percentage": True,
            "empty_percentage_threshold": 25.5,
            "flag_llm_qualitative": True,
            "llm_qualitative_fields": ["comments", "other"],
            "llm_check_types": ["relevance"],
        },
    },
    "explicit_nulls": {
        "global_parameters": {"min_survey_duration_minutes": None},
        "quality_checks": {
            "outlier_threshold": None,
            "outlier_variables": None,
            "dk_percentage_threshold": None,
            "llm_qualitative_fields": None,
            "llm_check_types": None,
        },
    },
    "wrong_types": {
        "global_parameters": {"min_survey_duration_minutes": "ten"},
        "quality_checks": {
            "flag_outliers": 1,
            "outlier_threshold": "2.5",
            "dk_percentage_threshold": "50",
            "outlier_variables": "income",
        },
    },
}

EXPECTED = {
    "empty": (
        "9066d58712016045",
        "f5233191f8362a14822d4481b2a6f4e5e57e98ade5678162e4833ab3577faf64",
    ),
    "explicit_nulls": (
        "a752a94948cc6cdd",
        "a4e63fad2587920964e5130300da231f1a3609197a4b8ac98409745a8da4d464",
    ),
    "typical": (
        "6e97b4be6a759a07",
        "35c5048adc7dfae41f68f8587387851e84f4007d26c098dc226ed62ffb28aab5",
    ),
    "wrong_types": (
        "32449ccfddbcf87b",
        "f5233191f8362a14822d4481b2a6f4e5e57e98ade5678162e4833ab3577faf64",
    ),
}

DAY = date(2026, 12, 13)


def _validation_hash(db, config_data, day=DAY):
    survey = SurveyConfig(survey_id=uuid4(), survey_name="Hash", config_data=config_data)
    db.add(survey)
    db.commit()
    engine = HFCEngine(db, survey)
    engine._today = day
    return engine.compute_validation_hash()


@pytest.mark.parametrize("name", sorted(CONFIGS))
def test_hashes_are_stable(test_db, name):
    validation = _validation_hash(test_db, CONFIGS[name])
    llm = generate_llm_rules_hash(CONFIGS[name], "gpt-test")
    assert (validation, llm) == EXPECTED[name]


# --- Every setting the checks read ------------------------------------------------

CORE_IDENTIFIERS = ("uuid", "enumerator", "date_interview", "start_time", "end_time")
SPECIAL_VALUES = ("dk_value", "dk_string_value")
SAMPLING = ("mode", "sampling_cols", "frame_data", "variable", "total_target", "targets_by_value")


def _settings():
    """(section, key, a value) for every setting a survey can have in the checked sections."""
    for section, model in (
        ("global_parameters", GlobalParameters),
        ("quality_checks", QualityChecks),
    ):
        for key, field in model.model_fields.items():
            yield section, key, field.default
    yield from (("core_identifiers", key, None) for key in CORE_IDENTIFIERS)
    yield from (("special_values", key, None) for key in SPECIAL_VALUES)
    yield from (("sampling_frame", key, None) for key in SAMPLING)


def _another(value):
    if isinstance(value, bool):
        return not value
    if isinstance(value, int | float):
        return value + 1
    if isinstance(value, str):
        return value + "x"
    if isinstance(value, list):
        return [*value, 99]
    return "x"


@pytest.mark.parametrize(("section", "key", "value"), list(_settings()))
def test_every_setting_the_checks_read_moves_the_hash(test_db, section, key, value):
    """
    A setting added to a section is in the hash unless it is named in
    UNCHECKED_SETTINGS, with the reason no check reads it.
    """
    before = _validation_hash(test_db, {section: {key: value}})
    after = _validation_hash(test_db, {section: {key: _another(value)}})

    if (section, key) in UNCHECKED_SETTINGS:
        assert after == before, f"{section}.{key} is listed as read by no check"
    else:
        assert after != before, (
            f"saving {section}.{key} would not re-check the submissions already in"
        )


def test_the_unchecked_settings_are_in_checked_sections():
    assert {section for section, _ in UNCHECKED_SETTINGS} <= set(CHECKED_SECTIONS)
    assert all(reason for reason in UNCHECKED_SETTINGS.values())


@pytest.mark.parametrize(
    "key", ["mcp_access_enabled", "audio_transcription", "translation", "ai_review", "open_answers"]
)
def test_settings_outside_the_checks_keep_the_hash(test_db, key):
    config = CONFIGS["typical"]
    assert _validation_hash(test_db, {**config, key: {"anything": 1}}) == _validation_hash(
        test_db, config
    )


def test_a_new_form_version_moves_the_hash(test_db):
    form = {"survey": [{"name": "age", "type": "integer", "label::English (en)": "Age"}]}
    relabelled = {"survey": [{"name": "age", "type": "integer", "label::English (en)": "Age?"}]}

    assert _validation_hash(test_db, {"kobo_tool": form}) != _validation_hash(
        test_db, {"kobo_tool": relabelled}
    )


def test_every_submission_is_checked_again_each_day(test_db):
    config = CONFIGS["typical"]
    today = _validation_hash(test_db, config)

    assert _validation_hash(test_db, config) == today
    assert _validation_hash(test_db, config, day=date(2026, 12, 14)) != today
