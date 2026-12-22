"""
Accessors for survey configuration.

Core identifiers are optional: a survey can be configured before its form is
final, and some forms genuinely have no enumerator question. Reading them
through this module rather than inline keeps one rule in one place --
**never substitute a value the user did not choose.**

Before this existed, `core_identifiers.get("enumerator", "enumerator_id")` was
duplicated across the HFC engine and three routers. Every copy silently
assumed a field name that may not exist in the form, which flagged every
submission as `missing_enumerator` and produced a phantom enumerator named
"Unknown" holding the entire dataset.
"""

import logging
from typing import TYPE_CHECKING, Any, Self

from pydantic import BaseModel, ConfigDict, ValidationError

if TYPE_CHECKING:
    from database.models import SurveyConfig

logger = logging.getLogger(__name__)

# Capability identifiers, so the client can branch on a stable string rather
# than parse prose.
CAPABILITY_ENUMERATOR_PERFORMANCE = "enumerator_performance"
CAPABILITY_ENUMERATOR_FILTER = "enumerator_filter"
CAPABILITY_DATE_CHECKS = "date_checks"

_CORE_IDENTIFIER_CAPABILITIES: dict[str, list[tuple[str, str]]] = {
    "enumerator": [
        (
            CAPABILITY_ENUMERATOR_PERFORMANCE,
            "Field team performance is grouped by enumerator.",
        ),
        (
            CAPABILITY_ENUMERATOR_FILTER,
            "Submissions cannot be filtered by enumerator.",
        ),
    ],
    "date_interview": [
        (
            CAPABILITY_DATE_CHECKS,
            "Date-range and weekend checks need the interview date.",
        ),
    ],
}


def get_core_identifier(config_data: dict[str, Any] | None, name: str) -> str | None:
    """
    Return a configured core identifier, or None when the user did not set one.

    Blank strings count as unset -- clearing the field in the UI stores `""`,
    and that has to mean the same thing as never having chosen.
    """
    core_identifiers = (config_data or {}).get("core_identifiers") or {}
    value = core_identifiers.get(name)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def get_enumerator_field(config_data: dict[str, Any] | None) -> str | None:
    """Field holding the enumerator identifier, or None when unset."""
    return get_core_identifier(config_data, "enumerator")


def unavailable_capabilities(config_data: dict[str, Any] | None) -> list[dict[str, str]]:
    """
    Features that cannot work under the current configuration, with reasons.

    Returned to clients so a view can explain itself instead of rendering an
    empty chart -- the same role the `mode` field plays for progress data.
    """
    unavailable: list[dict[str, str]] = []
    for identifier, capabilities in _CORE_IDENTIFIER_CAPABILITIES.items():
        if get_core_identifier(config_data, identifier) is not None:
            continue
        for capability, reason in capabilities:
            unavailable.append(
                {
                    "capability": capability,
                    "reason": reason,
                    "missing_setting": f"core_identifiers.{identifier}",
                }
            )
    return unavailable


# ---------------------------------------------------------------------------
# Collection targets
# ---------------------------------------------------------------------------
#
# User-facing copy says "collection targets", not "sampling frame". A sampling
# frame, methodologically, is the list of units you sample *from*; what this
# holds is the opposite end -- how many interviews you intend to *do* per group.
# One real frame file names its target column `interview_target`. The
# `sampling_frame` config key is kept as-is so nothing has to be migrated.

SAMPLING_MODE_NONE = "none"
SAMPLING_MODE_TOTAL = "total"
SAMPLING_MODE_BY_VARIABLE = "by_variable"
SAMPLING_MODE_UPLOADED = "uploaded"

SAMPLING_MODES = (
    SAMPLING_MODE_NONE,
    SAMPLING_MODE_TOTAL,
    SAMPLING_MODE_BY_VARIABLE,
    SAMPLING_MODE_UPLOADED,
)

# Modes that supply targets. Everything else can only describe what was
# collected, never what fraction of a plan it represents.
_MODES_WITH_TARGETS = frozenset(
    {SAMPLING_MODE_TOTAL, SAMPLING_MODE_BY_VARIABLE, SAMPLING_MODE_UPLOADED}
)


def _sampling_config(config_data: dict[str, Any] | None) -> dict[str, Any]:
    return (config_data or {}).get("sampling_frame") or {}


def get_sampling_cols(config_data: dict[str, Any] | None) -> list[str]:
    """Variables the survey is disaggregated by. Empty when none are declared."""
    cols = _sampling_config(config_data).get("sampling_cols") or []
    return [str(col) for col in cols if str(col).strip()]


def get_frame_data(config_data: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Rows of an uploaded targets file. Empty when nothing was uploaded."""
    return _sampling_config(config_data).get("frame_data") or []


def get_sampling_mode(config_data: dict[str, Any] | None) -> str:
    """
    How this survey expresses its collection targets.

    A stored config with no `mode` predates the field, so it is inferred rather
    than defaulted to a constant: `uploaded` when frame rows are present,
    `none` when they are not. That is exactly what those configs already do, so
    every existing survey keeps its behaviour without being migrated.

    An unrecognised mode is treated the same way. A typo must not silently
    become "no targets" for a survey that has them.
    """
    mode = _sampling_config(config_data).get("mode")
    if mode in SAMPLING_MODES:
        return str(mode)
    return SAMPLING_MODE_UPLOADED if get_frame_data(config_data) else SAMPLING_MODE_NONE


def has_targets(config_data: dict[str, Any] | None) -> bool:
    """
    Whether a percentage can honestly be computed.

    Not the same as "has sampling columns": columns say how to disaggregate,
    targets say what to divide by.
    """
    mode = get_sampling_mode(config_data)
    if mode not in _MODES_WITH_TARGETS:
        return False
    if mode == SAMPLING_MODE_TOTAL:
        return get_total_target(config_data) is not None
    if mode == SAMPLING_MODE_UPLOADED:
        return bool(get_frame_data(config_data))
    return bool(get_targets_by_value(config_data))


def get_total_target(config_data: dict[str, Any] | None) -> int | None:
    """
    The single number in `total` mode, or None when it is unset or unusable.

    Zero is rejected along with negatives and junk: a target of nothing cannot
    produce a meaningful percentage, and treating it as one is how a survey
    with no targets came to report 100% complete.
    """
    return _positive_int(_sampling_config(config_data).get("total_target"))


def _positive_int(raw: Any) -> int | None:
    """A usable target, or None.

    Zero is rejected along with negatives and junk. A target of nothing cannot
    produce a meaningful percentage, and treating it as one is how a survey
    with no targets came to report 100% complete.
    """
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    try:
        value = int(float(raw))
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def get_sampling_variable(config_data: dict[str, Any] | None) -> str | None:
    """
    The question whose choice list defines the strata, in `by_variable` mode.

    `sampling_cols` mirrors this as a single-element list, so every existing
    consumer -- progress disaggregation, the submissions filter, the quality
    breakdown -- keeps working without knowing this mode exists. This accessor
    is for the places that need the *chosen* variable rather than "whatever we
    disaggregate by", such as looking its choice list up in the form.
    """
    variable = _sampling_config(config_data).get("variable")
    if variable is None:
        return None
    text = str(variable).strip()
    return text or None


def get_targets_by_value(config_data: dict[str, Any] | None) -> dict[str, int]:
    """
    Per-choice-value targets in `by_variable` mode.

    Unusable entries are dropped rather than defaulted, so a strata table half
    filled in yields targets for the values that have one and no target for the
    rest -- instead of a fabricated zero that would divide into a percentage.
    """
    raw = _sampling_config(config_data).get("targets_by_value")
    if not isinstance(raw, dict):
        return {}

    targets: dict[str, int] = {}
    for value, target in raw.items():
        parsed = _positive_int(target)
        if parsed is not None:
            targets[str(value)] = parsed
    return targets


# --- Global parameters and quality checks ---------------------------------------
#
# Typed views of two config sections, with every default in one place. They are
# faithful rather than corrective: a value of the right type is kept exactly as
# stored (50 stays 50, never 50.0), an explicit null stays null, and a value of
# the wrong type is passed through as it was. The validation hash is built from
# these values, and a hash that moved would revalidate every submission of every
# survey on its next pull (tests/test_config_hashes.py holds them still).

Number = int | float


class _Section(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)

    @classmethod
    def of(cls, config_data: dict[str, Any] | None, key: str) -> Self:
        raw = (config_data or {}).get(key)
        raw = raw if isinstance(raw, dict) else {}
        try:
            return cls.model_validate(raw)
        except ValidationError as exc:
            bad = {err["loc"][0] for err in exc.errors() if err["loc"]}
            logger.warning("Survey config %s: unexpected types for %s", key, sorted(map(str, bad)))
            valid = cls.model_validate({k: v for k, v in raw.items() if k not in bad})
            return valid.model_copy(update={k: raw[k] for k in bad if isinstance(k, str)})


class GlobalParameters(_Section):
    data_collection_start_date: str | None = None
    data_collection_end_date: str | None = None
    min_survey_duration_minutes: Number | None = None
    max_survey_duration_minutes: Number | None = None


DEFAULT_LLM_CHECK_TYPES = ["content_quality", "relevance", "completeness"]


class QualityChecks(_Section):
    flag_out_of_period: bool | None = False
    flag_weekend: bool | None = False
    # Surveys made before suggested checks; new ones: NEW_SURVEY_DEFAULTS.
    weekend_days: list[int] | None = [5, 6]  # Saturday, Sunday
    flag_office_hours: bool | None = False
    office_hours_start: str | None = "08:00"
    office_hours_end: str | None = "17:00"
    flag_sampling_frame: bool | None = False
    flag_outliers: bool | None = False
    outlier_variables: list[str] | None = []
    outlier_log_transform_variables: list[str] | None = []
    outlier_method: str | None = "iqr"  # 'auto', 'iqr', 'mad' or 'zscore'; new surveys: 'auto'
    outlier_threshold: Number | None = 1.5  # IQR/MAD multiplier, or z-score; new surveys: 3
    flag_dk_percentage: bool | None = False
    dk_percentage_threshold: Number | None = 50.0
    flag_empty_percentage: bool | None = False
    empty_percentage_threshold: Number | None = 50.0
    flag_llm_qualitative: bool | None = False
    llm_qualitative_fields: list[str] | None = []
    llm_check_types: list[str] | None = DEFAULT_LLM_CHECK_TYPES
    llm_prompt_template_version: str | None = "v1"
    llm_response_schema_version: str | None = "v1"
    llm_dk_policy_version: str | None = "v1"


def get_global_parameters(config_data: dict[str, Any] | None) -> GlobalParameters:
    return GlobalParameters.of(config_data, "global_parameters")


# Surveys made since suggested checks (services/suggested_checks.py) start
# from these instead. No weekend until the data says which days are off: it is
# Friday in Afghanistan, Friday and Saturday in much of the Middle East. And
# outlier limits set from each question's answers ("auto", etl/hfc_engine.py),
# or IQR × 3 when someone picks a method: far-out numbers rather than a few
# percent of any skewed answer. Surveys made before keep reading what they always did, so none of
# them changes, nor the hash their submissions were checked under: the
# settings page saves a check's values along with its switch, so one that is
# on has them stored anyway.
NEW_SURVEY_DEFAULTS: dict[str, Any] = {
    "weekend_days": [],
    "outlier_method": "auto",
    "outlier_threshold": 3,
}


def is_new_survey(config_data: dict[str, Any] | None) -> bool:
    """Made since suggested checks: it may turn them on by itself, and starts from new defaults."""
    state = (config_data or {}).get("suggested_checks")
    return isinstance(state, dict) and bool(state.get("auto"))


def get_quality_checks(config_data: dict[str, Any] | None) -> QualityChecks:
    checks = QualityChecks.of(config_data, "quality_checks")
    if not is_new_survey(config_data):
        return checks
    stored = (config_data or {}).get("quality_checks")
    stored = stored if isinstance(stored, dict) else {}
    return checks.model_copy(
        update={key: value for key, value in NEW_SURVEY_DEFAULTS.items() if key not in stored}
    )


def outlier_method_to_turn_on(checks: QualityChecks) -> str:
    """
    The method the outlier check uses when it is turned on without naming one:
    what was chosen before, or automatic limits when it is off and only has
    the defaults of before them (IQR × 1.5, then × 3). One that is on keeps its
    method. The settings page does the same (readQualityChecks).
    """
    method = checks.outlier_method or "iqr"
    untouched = (
        method == "iqr"
        and checks.outlier_threshold in (None, 1.5, 3)
        and not checks.outlier_log_transform_variables
    )
    return "auto" if untouched and not checks.flag_outliers else method


def built_in_checks(config_data: dict[str, Any] | None) -> list[tuple[str, bool]]:
    """
    The checks Field Compass runs when a survey turns them on, each with
    whether it is on. Keyed by the issue a check writes where it writes one;
    outliers, the sampling frame and AI review write several, so they have a
    key of their own. New surveys start with them off (decided 2026-10-09),
    so screens say how many are on rather than reading "no issues" as clean.
    """
    checks = get_quality_checks(config_data)
    params = get_global_parameters(config_data)
    return [
        ("date_out_of_range", bool(checks.flag_out_of_period)),
        ("interview_on_weekend", bool(checks.flag_weekend)),
        ("interview_out_of_office_hours", bool(checks.flag_office_hours)),
        ("duration_too_short", params.min_survey_duration_minutes is not None),
        ("duration_too_long", params.max_survey_duration_minutes is not None),
        ("dk_percentage_high", bool(checks.flag_dk_percentage)),
        ("empty_percentage_high", bool(checks.flag_empty_percentage)),
        ("outliers", bool(checks.flag_outliers and checks.outlier_variables)),
        ("sampling", bool(checks.flag_sampling_frame)),
        ("ai_review", bool(checks.flag_llm_qualitative and checks.llm_qualitative_fields)),
    ]


def custom_checks(survey: "SurveyConfig") -> int:
    """How many of the survey's own rules are active: checks on, besides the built-in ones."""
    return sum(1 for rule in survey.validation_rules if rule.is_active)


def has_checks_on(survey: "SurveyConfig") -> bool:
    """Whether anything checks the survey's submissions: without it, none can be flagged."""
    return any(on for _, on in built_in_checks(survey.config_data)) or custom_checks(survey) > 0


_SAMPLING_ISSUES = frozenset({"sampling_frame_mismatch", "strata_value_not_in_form"})
_BUILT_IN_KEYS = frozenset(key for key, _ in built_in_checks(None))


def built_in_check_of(issue_check: str) -> str | None:
    """
    The built-in check, keyed as built_in_checks keys it, that writes an issue;
    None for the survey's own rules and the checks that always run.
    """
    if issue_check.startswith("outlier_"):
        return "outliers"
    if issue_check.startswith("qual_"):
        return "ai_review"
    if issue_check in _SAMPLING_ISSUES:
        return "sampling"
    if issue_check in _BUILT_IN_KEYS:
        return issue_check
    return None
