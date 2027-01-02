"""
High-Frequency Check (HFC) Engine
Performs data quality checks on submissions based on validation rules.
"""

import logging
import math
import re
import statistics
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any

from simpleeval import DEFAULT_FUNCTIONS, SimpleEval
from sqlalchemy import or_
from sqlalchemy.orm import Session

from database.models import SubmissionCurrent, SurveyConfig, ValidationRule
from etl.dk_utils import (
    build_eligible_dk_question_index,
    dk_numeric_codes,
    dk_string_tokens,
    dk_text_answers,
    is_dk_value,
    text_question_names,
)
from etl.dk_utils import (
    compute_dk_metrics as compute_submission_dk_metrics,
)
from etl.duration import AUDIT, interview_minutes, interview_time_fields
from etl.relevance import is_shown
from forms.answers import find_answer
from forms.schema import Question, load_form_schema
from linter.auto_rules import LINTER_SOURCE
from linter.form_source import SurveyForm, load_survey_form, schema_from_payload
from linter.models import choice_label_language
from linter.questions import iter_answerable
from rules.check import CheckRun, CompiledCheck, compile_check, run_check
from rules.formula import Context as FormulaContext
from rules.formula import FormulaError, is_formula_rule
from rules.validate import choice_labels, repeat_of
from schemas import QualityIssue
from services.survey_config import (
    DEFAULT_LLM_CHECK_TYPES,
    SAMPLING_MODE_BY_VARIABLE,
    SAMPLING_MODE_UPLOADED,
    get_core_identifier,
    get_frame_data,
    get_global_parameters,
    get_quality_checks,
    get_sampling_cols,
    get_sampling_mode,
    get_sampling_variable,
)
from utils.rule_versioning import (
    generate_llm_input_hash,
    generate_llm_rules_hash,
    should_enqueue_llm_check,
)

logger = logging.getLogger(__name__)


class _BlankState:
    """What a rule sees for a question that has no answer."""

    def __init__(self, label: str):
        self.label = label

    def __repr__(self) -> str:
        return f"<{self.label}>"


# Shown to the respondent and left without an answer.
_BLANK = _BlankState("blank")
# Hidden by skip logic -- or we could not tell. Neither is a missing answer.
_NOT_ASKED = _BlankState("not asked")

# `is_empty(comments)` / `is_not_empty(comments)` in a rule expression.
_BLANK_CALL = re.compile(r"\b(?:is_empty|is_not_empty)\s*\(\s*([A-Za-z_]\w*)\s*\)")
# Quoted values in a rule expression: `status == "comments"` names no variable.
_STRING_LITERAL = re.compile(r"\"[^\"]*\"|'[^']*'")

# The parts of a survey's config_data the checks read, each in the validation
# hash whole: a setting added to one of them re-checks every submission when it
# changes, without anyone having to list it. ``kobo_tool`` is the stored form: a
# new version from Kobo can change what any check reads (skip logic, choices,
# the labels in their messages).
CHECKED_SECTIONS = (
    "core_identifiers",
    "special_values",
    "global_parameters",
    "quality_checks",
    "sampling_frame",
    "kobo_tool",
)

_AI_REVIEW = "the AI review's, with a hash of its own (utils/rule_versioning.py)"
_TARGETS = "a collection target: Progress reads it, no check does"

# Settings in those sections that no check reads, and why: changing one must not
# re-check every submission. config_data's other keys (MCP access, the AI review
# and translation settings, audio transcription) are outside the sections.
UNCHECKED_SETTINGS: dict[tuple[str, str], str] = {
    ("quality_checks", "flag_llm_qualitative"): _AI_REVIEW,
    ("quality_checks", "llm_qualitative_fields"): _AI_REVIEW,
    ("quality_checks", "llm_check_types"): _AI_REVIEW,
    ("quality_checks", "llm_prompt_template_version"): _AI_REVIEW,
    ("quality_checks", "llm_response_schema_version"): _AI_REVIEW,
    ("quality_checks", "llm_dk_policy_version"): _AI_REVIEW,
    ("sampling_frame", "total_target"): _TARGETS,
    ("sampling_frame", "targets_by_value"): _TARGETS,
}


def checked_settings(config_data: dict[str, Any] | None) -> dict[str, Any]:
    """What of a survey's config the checks read, as the validation hash takes it."""
    checked: dict[str, Any] = {}
    for section in CHECKED_SECTIONS:
        value = (config_data or {}).get(section)
        if isinstance(value, dict):
            value = {
                key: item for key, item in value.items() if (section, key) not in UNCHECKED_SETTINGS
            }
        checked[section] = value
    return checked


_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y")

# One slow regex() costs 50 ms (rules/formula.py). A check that runs out of time
# on this many submissions of a pull (5 s) leaves the rest for the next one.
_MAX_RULE_TIMEOUTS = 100

# A question's outlier limits are worked out from this many answers at least.
# From a handful, the quartiles move with every new submission and the first
# few dozen interviews flag each other; 30 is the usual rule of thumb for a
# distribution to settle. Below it the question is not checked yet.
MIN_OUTLIER_ANSWERS = 30

# --- Automatic outlier limits ("auto") --------------------------------------------
#
# IQR × 3, Tukey's "far out", unless it flags more than 3% of a question's
# answers. Then the answers have a long tail (incomes, asset values, staff
# counts) and the rule mostly flags ordinary large ones, so the limits are drawn
# on a log scale instead, at IQR × 2: × 3 there is wide enough to let extra
# zeros through. 3% comes from real surveys (2026-12): ages, years and household
# sizes stayed at 2.8% or below, incomes, assets and staff counts were at 3.8%
# or above.
AUTO_IQR_MULTIPLIER = 3
AUTO_MAX_SHARE = 0.03
AUTO_LOG_IQR_MULTIPLIER = 2
# Which of the two a question gets is looked at when it has 30 answers, 60, 120
# and so on, in the order they came in, and a long tail found once is kept.
# Looked at afresh on every pull, a question near 3% would go back and forth,
# and its limit jump several-fold each time. Nothing is stored for it: the same
# answers always give the same limits, on the settings page as in a pull. One
# answer alone never makes a tail: at 30 answers it is over 3%.
#
# Limits from fewer answers than this can still move a lot: the settings page
# says so.
EARLY_OUTLIER_ANSWERS = 100


@dataclass(frozen=True)
class OutlierLimits:
    lower: float
    upper: float
    # Drawn on a log scale. Zero is then never an outlier: "none" is an
    # ordinary answer about money or staff, however far it is on that scale.
    long_tailed: bool = False

    def flags(self, value: float) -> bool:
        if self.long_tailed and value == 0:
            return False
        return value < self.lower or value > self.upper


def _quartiles(values_sorted: list[float]) -> tuple[float, float]:
    n = len(values_sorted)
    return values_sorted[int(n * 0.25)], values_sorted[int(n * 0.75)]


def _plain_limits(values: list[float]) -> OutlierLimits | None:
    q1, q3 = _quartiles(sorted(values))
    if q3 <= q1:
        return None
    reach = AUTO_IQR_MULTIPLIER * (q3 - q1)
    return OutlierLimits(q1 - reach, q3 + reach)


def _has_long_tail(values: list[float]) -> bool:
    """Whether the answers had a long tail at any of the counts it is looked at."""
    count = MIN_OUTLIER_ANSWERS
    while count <= len(values):
        first = values[:count]
        plain = _plain_limits(first)
        far_out = sum(map(plain.flags, first)) if plain is not None and min(first) >= 0 else 0
        if far_out > max(1, AUTO_MAX_SHARE * count):
            return True
        count *= 2
    return False


def automatic_outlier_limits(values: list[float]) -> OutlierLimits | None:
    """
    The limits of a question's answers, given oldest first; None when the middle half are all the
    same, which leaves nothing to measure distance by.
    """
    if not values:
        return None
    plain = _plain_limits(values)
    if plain is None or not _has_long_tail(values):
        return plain
    q1, q3 = _quartiles(sorted(values))
    low, high = signed_log1p(q1), signed_log1p(q3)
    reach = AUTO_LOG_IQR_MULTIPLIER * (high - low)
    try:
        return OutlierLimits(
            signed_log1p_inverse(low - reach), signed_log1p_inverse(high + reach), long_tailed=True
        )
    except OverflowError:
        return plain


def _rule_fingerprint(rule: ValidationRule) -> dict[str, str]:
    """What of a check decides its flags, for the validation hash."""
    data = rule.rule_data or {}
    entry = {
        "id": str(rule.rule_id),
        "expression": data.get("check_expression", ""),
        "updated_at": rule.updated_at.isoformat() if rule.updated_at else "",
    }
    # Only formula checks carry these: adding keys to every rule would change
    # every survey's hash and revalidate every submission on the next pull.
    if data.get("syntax"):
        entry["syntax"] = str(data["syntax"])
        if data.get("issue"):
            entry["issue"] = str(data["issue"])
        if data.get("roster_name"):
            entry["roster_name"] = str(data["roster_name"])
    return entry


def _parse_date(value: Any) -> date | None:
    """A date from an answer or a setting: ISO 8601 first, then three common forms."""
    if isinstance(value, datetime):
        return value.date()
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def _parse_time(value: Any) -> time | None:
    """The time of day of an ISO 8601 timestamp (Kobo's `start`)."""
    if isinstance(value, datetime):
        return value.time()
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).time()
    except ValueError:
        return None


def _parse_clock(value: Any) -> time | None:
    """An office-hours setting, "HH:MM"."""
    try:
        return datetime.strptime(value, "%H:%M").time()
    except (ValueError, TypeError):
        return None


def _float_or_none(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (ValueError, TypeError):
        return None


def _is_empty(value: Any) -> bool:
    if value is _BLANK or value is None:
        return True
    return isinstance(value, str) and not value.strip()


def _is_not_empty(value: Any) -> bool:
    return value is not _NOT_ASKED and not _is_empty(value)


_RULE_FUNCTIONS = {**DEFAULT_FUNCTIONS, "is_empty": _is_empty, "is_not_empty": _is_not_empty}


def blank_checked_only(expression: str, variables: list[str]) -> set[str]:
    """
    Variables the expression reads only through `is_empty()` / `is_not_empty()`.

    Kobo leaves a blank answer out of the submission, so these are the
    variables a rule may still run without. One that is also compared
    (`x == "a" | is_empty(x)`) keeps the usual skip-when-absent behaviour.
    """
    unquoted = _STRING_LITERAL.sub('""', expression)
    called = set(_BLANK_CALL.findall(unquoted))
    if not called:
        return set()
    rest = _BLANK_CALL.sub("", unquoted)
    return {
        var for var in variables if var in called and not re.search(rf"\b{re.escape(var)}\b", rest)
    }


def signed_log1p(x: float) -> float:
    """sign(x) * log(1 + |x|): compresses a long tail, keeps zero and the sign."""
    return (1 if x > 0 else -1 if x < 0 else 0) * math.log(1 + abs(x))


def signed_log1p_inverse(y: float) -> float:
    """The inverse of signed_log1p, to show bounds on the raw scale."""
    if y >= 0:
        return math.exp(y) - 1
    return 1 - math.exp(-y)


class HFCEngine:
    """High-Frequency Check engine for data quality validation."""

    def __init__(
        self,
        db: Session,
        survey_config: SurveyConfig,
        fetch_live_form: Callable[[str], Any] | None = None,
    ):
        """
        Initialize HFC engine.

        Args:
            db: Database session
            survey_config: Survey configuration object
            fetch_live_form: Optional; takes the Kobo asset UID and returns the
                asset payload. Used only when the stored form has no skip
                logic and a rule needs to know whether a question was shown.
        """
        self.db = db
        self.survey_config = survey_config
        self.config_data = survey_config.config_data
        self._fetch_live_form = fetch_live_form
        self._relevance_form: SurveyForm | None = None
        self._relevance_form_loaded = False
        self._empty_eligible: list[Question] | None = None
        # Custom checks, read once per pull when preloaded: see preload_rules.
        self._rules: list[ValidationRule] | None = None
        self._compiled: dict[tuple[Any, ...], CompiledCheck | None] = {}
        self._logged_errors: set[str] = set()
        # How often each formula check ran out of time, and the checks the last
        # run_checks left out because they had: see _run_formula_rule.
        self._rule_timeouts: Counter[str] = Counter()
        self.skipped_rules: set[str] = set()
        self._repeat_names: frozenset[str] | None = None
        self._question_repeat_map: dict[str, str] | None = None
        self._choice_labels: dict[str, dict[str, str]] = {}
        self._relevance_cache: dict[tuple[str, tuple[Any, ...]], bool | None] = {}
        self._today: date = date.today()

        # Extract configuration - handle nested structure
        core_identifiers = self.config_data.get("core_identifiers", {})
        special_values = self.config_data.get("special_values", {})

        # Core identifiers
        self.uuid_field = core_identifiers.get("uuid", "_uuid")
        # Optional: a survey may have no enumerator question at all. Never
        # substitute a default -- see services/survey_config.py.
        self.enumerator_field = get_core_identifier(self.config_data, "enumerator")
        self.date_interview_field = get_core_identifier(self.config_data, "date_interview")
        self.start_time_field, self.end_time_field = interview_time_fields(self.config_data)

        # Special values
        self.special_values = special_values
        self.dk_codes = dk_numeric_codes(special_values)
        self.dk_string_value = special_values.get("dk_string_value", "dk")
        # `dk_string_value` may be one string or a list; compare against this.
        self.dk_tokens = dk_string_tokens({"dk_string_value": self.dk_string_value})
        # What means don't know when typed in a text question, and those questions.
        self.dk_text_answers = dk_text_answers(special_values)
        self.text_questions = text_question_names(self.config_data)

        # Defaults and types: services/survey_config.py.
        gp = get_global_parameters(self.config_data)
        qc = get_quality_checks(self.config_data)

        self.data_collection_start_date = gp.data_collection_start_date
        self.data_collection_end_date = gp.data_collection_end_date
        # Numbers or None: an unreadable limit is no limit.
        self.min_survey_duration_minutes = _float_or_none(gp.min_survey_duration_minutes)
        self.max_survey_duration_minutes = _float_or_none(gp.max_survey_duration_minutes)

        # Parsed once here rather than per submission; unreadable means unchecked.
        self._period_start = _parse_date(self.data_collection_start_date)
        self._period_end = _parse_date(self.data_collection_end_date)

        self.flag_out_of_period = qc.flag_out_of_period
        self.flag_weekend = qc.flag_weekend
        self.weekend_days = qc.weekend_days
        self.flag_office_hours = qc.flag_office_hours
        self.office_hours_start = qc.office_hours_start
        self.office_hours_end = qc.office_hours_end
        self._office_start = _parse_clock(self.office_hours_start)
        self._office_end = _parse_clock(self.office_hours_end)
        self.flag_sampling_frame = qc.flag_sampling_frame

        self.flag_outliers = qc.flag_outliers
        self.outlier_variables = qc.outlier_variables
        self.outlier_log_transform_variables = [
            v
            for v in qc.outlier_log_transform_variables or []
            if v in (self.outlier_variables or [])
        ]
        self.outlier_method = qc.outlier_method
        self.outlier_threshold = qc.outlier_threshold
        self.flag_dk_percentage = qc.flag_dk_percentage
        self.dk_percentage_threshold = qc.dk_percentage_threshold
        self.flag_empty_percentage = qc.flag_empty_percentage
        self.empty_percentage_threshold = qc.empty_percentage_threshold
        self.flag_llm_qualitative = qc.flag_llm_qualitative
        self.llm_qualitative_fields = qc.llm_qualitative_fields or []
        self.llm_check_types = qc.llm_check_types or DEFAULT_LLM_CHECK_TYPES

        # Statistics cache for outlier detection - computed once per ETL run
        self._outlier_stats_cache: dict[str, dict[str, float]] = {}
        # The limits of each question under the "auto" method.
        self._automatic_limits: dict[str, OutlierLimits] = {}

        # Collection targets configuration. Read through services.survey_config
        # so the mode is derived in one place -- four call sites used to reach
        # into `sampling_frame` directly and each could disagree about what a
        # missing key meant.
        self.sampling_mode = get_sampling_mode(self.config_data)
        self.sampling_cols = get_sampling_cols(self.config_data)
        self.frame_data = get_frame_data(self.config_data)
        self.sampling_variable = get_sampling_variable(self.config_data)
        # Resolved lazily and cached for the run, including the "cannot check"
        # answer -- otherwise a survey whose strata question is missing from the
        # stored form would re-parse the whole form once per submission.
        self._strata_values_loaded = False
        self._strata_choice_values: set[str] | None = None
        self.dk_eligible_index = build_eligible_dk_question_index(self.config_data)

    def precompute_outlier_statistics(
        self, answers: Iterable[dict[str, Any]] | None = None
    ) -> None:
        """
        Pre-compute statistics for all configured outlier variables.
        This should be called once at the beginning of an ETL run to ensure
        consistent statistics across all submissions.

        ``answers``: the submissions' answers to compute them from, oldest
        first, already read by the caller (suggested checks); by default every stored
        submission that is not Not Approved, as a pull reads them.
        """
        if not self.flag_outliers or not self.outlier_variables:
            return
        if answers is not None:
            self._outlier_statistics_from(list(answers))
            return

        logger.info(f"Pre-computing outlier statistics for variables: {self.outlier_variables}")

        # Get all existing submissions for this survey, excluding "Not Approved"
        # (NULL != 'Not Approved' is unknown in SQL, so we explicitly include NULL)
        submissions = (
            self.db.query(SubmissionCurrent)
            .filter(
                SubmissionCurrent.survey_id == self.survey_config.survey_id,
                or_(
                    SubmissionCurrent.kobo_validation_status.is_(None),
                    SubmissionCurrent.kobo_validation_status != "Not Approved",
                ),
            )
            .order_by(SubmissionCurrent._submission_time, SubmissionCurrent._id)
            .all()
        )
        logger.debug(f"Outlier baseline: {len(submissions)} submissions (excluding Not Approved)")
        self._outlier_statistics_from([submission.submission_data for submission in submissions])

    def _outlier_statistics_from(self, answers: list[dict[str, Any]]) -> None:
        for variable in self.outlier_variables or []:
            try:
                # Extract raw values for this variable from all submissions
                raw_values: list[float] = []
                for submission_data in answers:
                    answer = self.number_answered(submission_data, variable)
                    if answer is not None:
                        raw_values.append(answer)

                if len(raw_values) < MIN_OUTLIER_ANSWERS:
                    logger.info(
                        "Outliers on %s wait for %s answers (%s so far)",
                        variable,
                        MIN_OUTLIER_ANSWERS,
                        len(raw_values),
                    )
                    continue

                # Build detection values: transformed when configured, else raw
                use_log_transform = variable in self.outlier_log_transform_variables
                detection_values = (
                    [signed_log1p(v) for v in raw_values] if use_log_transform else raw_values
                )

                # Compute detection stats (for IQR/MAD/Z-score) from detection values
                detection_stats = self._compute_statistics_from_values(detection_values)
                if not detection_stats:
                    logger.warning(f"Failed to compute statistics for variable {variable}")
                    continue

                # Display stats (mean, median) always from raw values
                raw_mean = statistics.mean(raw_values)
                raw_median = statistics.median(raw_values)

                # Merge: detection stats for outlier logic, raw mean/median for user display
                stats = {
                    **detection_stats,
                    "raw_mean": raw_mean,
                    "raw_median": raw_median,
                    "raw_min": min(raw_values),
                }
                self._outlier_stats_cache[variable] = stats
                if self.outlier_method == "auto" and (
                    limits := automatic_outlier_limits(raw_values)
                ):
                    self._automatic_limits[variable] = limits
                logger.debug(
                    f"Pre-computed stats for {variable}: mean={raw_mean:.3f}, count={stats['count']}"
                )

            except Exception as e:
                logger.error(
                    f"Error pre-computing statistics for variable {variable}: {e}", exc_info=True
                )

    def _compute_statistics_from_values(self, values: list[float]) -> dict[str, float] | None:
        """
        Compute statistics from a list of values.

        Args:
            values: List of numeric values

        Returns:
            Dictionary with statistics or None if computation fails
        """
        try:
            values_sorted = sorted(values)
            n = len(values_sorted)

            # Basic statistics
            mean = statistics.mean(values)
            median = statistics.median(values)

            # Standard deviation
            std = statistics.stdev(values) if n > 1 else 0.0

            # Quartiles for IQR
            q1, q3 = _quartiles(values_sorted)
            iqr = q3 - q1 if q3 > q1 else 0.0

            # Median Absolute Deviation (MAD)
            deviations = [abs(v - median) for v in values]
            mad = statistics.median(deviations) if deviations else 0.0
            # Modified Z-score uses 1.4826 * MAD to approximate standard deviation
            mad_std = 1.4826 * mad if mad > 0 else 0.0

            return {
                "mean": mean,
                "median": median,
                "std": std,
                "q1": q1,
                "q3": q3,
                "iqr": iqr,
                "mad": mad,
                "mad_std": mad_std,
                "count": n,
            }
        except Exception as e:
            logger.error(f"Error computing statistics from values: {e}", exc_info=True)
            return None

    def _convert_value_type(self, value: Any) -> Any:
        """
        Convert string numeric values to appropriate numeric types.

        This handles the case where Kobo API returns numeric values as strings.
        Attempts to convert strings that look like numbers to int/float.

        Args:
            value: The value to potentially convert

        Returns:
            The converted value (int, float, or original value if conversion fails)
        """
        if not isinstance(value, str):
            # Already a non-string type, return as-is
            return value

        # Skip empty strings and strings that are clearly not numbers
        if not value.strip() or value.lower() in ["dk", "n/a", "na", "none", "null"]:
            return value

        # Try to convert to int first
        try:
            # Check if it's a whole number by converting to float first
            float_val = float(value)
            if float_val == int(float_val):
                return int(float_val)
            return float_val
        except (ValueError, TypeError):
            # Not a numeric string, return original value
            return value

    def run_checks(
        self,
        submission_data: dict[str, Any],
        submission_uuid: str,
    ) -> list[QualityIssue]:
        """
        Run all HFC checks on a submission.

        Args:
            submission_data: Submission data dictionary
            submission_uuid: UUID of the submission

        Returns:
            List of QualityIssue objects

        Note:
            Duration checks use audit logs (active_interview_time) or form fields (start/end).
            Metadata timestamps are NOT used for duration calculation.
            ``skipped_rules`` then names the custom checks that were not run on it.
        """
        issues = []
        self.skipped_rules = set()

        # Run basic checks
        issues.extend(self._run_basic_checks(submission_data, submission_uuid))

        # Run custom validation rules from database
        found = self._run_custom_rules(submission_data, submission_uuid)
        for rule, rule_issues in found:
            same = self._same_finding(rule, issues, found, submission_data)
            if same is None:
                issues.extend(rule_issues)
            else:
                # Said once, with a note of the check that found it too.
                metadata = same.metadata or {}
                same.metadata = {
                    **metadata,
                    "also": [*metadata.get("also", []), rule_issues[0].check],
                }

        return issues

    def compute_dk_metrics(self, submission_data: dict[str, Any]) -> tuple[int, int, float | None]:
        """
        Compute DK metrics for one submission.

        Returns:
            (dk_count, dk_eligible_count, dk_percentage_or_none)
        """
        return compute_submission_dk_metrics(
            submission_data=submission_data,
            eligible_index=self.dk_eligible_index,
            special_values=self.special_values,
        )

    def compute_validation_hash(self) -> str:
        """
        Fingerprint of everything the checks read besides the submission.

        A submission checked under another fingerprint is checked again at the
        next pull (needs_validation). It covers:
        - the active checks, as each was last saved
        - the config sections the checks read, whole (CHECKED_SECTIONS), the
          stored form included, less the settings no check reads
          (UNCHECKED_SETTINGS)
        - today's date: every submission is checked again once a day, for the
          checks that read today() and the outlier limits, which follow the
          data as it comes in

        Returns:
            SHA256 hash (first 16 chars for storage efficiency)
        """
        import hashlib
        import json

        # Fetch all active validation rules (reusing preloaded rules when available)
        rules = (
            sorted(self._rules, key=lambda r: r.rule_id)
            if self._rules is not None
            else (
                self.db.query(ValidationRule)
                .filter(
                    ValidationRule.survey_id == self.survey_config.survey_id,
                    ValidationRule.is_active == True,  # noqa: E712 - SQLAlchemy needs `== True`; `is True` on a Column is a plain False
                )
                .order_by(ValidationRule.rule_id)
                .all()
            )
        )

        config = {
            "rules": [_rule_fingerprint(rule) for rule in rules],
            "settings": checked_settings(self.config_data),
            "today": self._today.isoformat(),
        }

        # Convert to JSON string (sorted keys for consistency)
        config_json = json.dumps(config, sort_keys=True, default=str)

        # Compute SHA256 hash, truncate to 16 characters for efficiency
        return hashlib.sha256(config_json.encode()).hexdigest()[:16]

    def needs_validation(
        self, submission: SubmissionCurrent, current_rule_hash: str
    ) -> tuple[bool, str]:
        """
        Determine if a submission needs validation checks rerun.

        This method enables incremental validation by checking if any conditions
        require revalidation. This avoids unnecessary revalidation and saves
        computation time and API costs (especially for expensive LLM checks).

        Args:
            submission: SubmissionCurrent ORM object
            current_rule_hash: Hash of current validation configuration

        Returns:
            Tuple of (needs_check: bool, reason: str)

        Reasons for revalidation:
        - never_validated: Submission has never been validated
        - rules_changed: Validation rules have been added/modified/deleted
        - submission_edited: Submission was edited in Kobo after last validation
        - data_updated: Kobo's copy changed after last validation without an
          edit (its validation status, answers Kobo changed itself)
        - up_to_date: No revalidation needed
        """
        # Never validated
        if submission.last_validated_at is None:
            return (True, "never_validated")

        # Rules changed (most important check for correctness)
        if submission.validation_rule_hash != current_rule_hash:
            return (True, "rules_changed")

        # Kobo's copy changed after the last validation. Not updated_at: every
        # write to the row moves that, this validation's own, an AI review's
        # and a reviewer's note included.
        changed_at = submission.kobo_changed_at
        if changed_at is None or changed_at <= submission.last_validated_at:
            return (False, "up_to_date")

        # Edited in Kobo (is_edited), or changed without an edit: answers
        # Kobo changed itself, its validation status
        if submission.is_edited:
            return (True, "submission_edited")
        return (True, "data_updated")

    def compute_llm_rules_hash(self, qualitative_model: str) -> str:
        """Compute a dedicated hash for qualitative LLM checks."""
        return generate_llm_rules_hash(self.config_data, qualitative_model)

    def compute_llm_input_hash(self, submission_data: dict[str, Any]) -> str:
        """Compute hash for monitored qualitative text inputs."""
        return generate_llm_input_hash(
            submission_data=submission_data,
            llm_fields=self.llm_qualitative_fields,
            dk_string_value=self.dk_string_value,
            text_answers=self.dk_text_answers,
            text_questions=self.text_questions,
        )

    def needs_llm_qualitative_check(
        self,
        submission: SubmissionCurrent,
        llm_rules_hash: str,
        llm_input_hash: str,
    ) -> tuple[bool, str]:
        """Determine if a submission needs (re)running qualitative LLM checks."""
        if not self.flag_llm_qualitative:
            return False, "llm_disabled"

        if not self.llm_qualitative_fields:
            return False, "no_llm_fields"

        return should_enqueue_llm_check(
            llm_check_status=submission.llm_check_status,
            previous_rules_hash=submission.llm_rules_hash,
            previous_input_hash=submission.llm_input_hash,
            current_rules_hash=llm_rules_hash,
            current_input_hash=llm_input_hash,
        )

    def _run_basic_checks(
        self,
        submission_data: dict[str, Any],
        submission_uuid: str,
    ) -> list[QualityIssue]:
        """Run the built-in checks the survey's settings switch on."""
        issues = []

        # 1. Check for missing UUID
        if not submission_uuid or submission_uuid.strip() == "":
            issues.append(
                QualityIssue(
                    check="missing_uuid", field=self.uuid_field, value=None, message="Missing UUID"
                )
            )

        # 2. Check for missing enumerator ID.
        # Only meaningful once the survey says which field holds it. With no
        # enumerator configured every submission would otherwise be flagged,
        # which is the app telling a new user that all of their data is bad.
        enumerator_id, enumerator_field_path = (
            find_answer(submission_data, self.enumerator_field)
            if self.enumerator_field
            else (None, None)
        )
        if self.enumerator_field and (
            not enumerator_id or (isinstance(enumerator_id, str) and enumerator_id.strip() == "")
        ):
            issues.append(
                QualityIssue(
                    check="missing_enumerator",
                    field=enumerator_field_path or self.enumerator_field,
                    value=enumerator_id,
                    message=f"Missing enumerator ID in field '{enumerator_field_path or self.enumerator_field}'",
                )
            )

        # 3. Interview date: inside the collection period, and not on a weekend.
        date_value, date_field_path = find_answer(submission_data, self.date_interview_field)
        interview_date = _parse_date(date_value)
        date_field = date_field_path or self.date_interview_field or ""
        if interview_date and self.flag_out_of_period:
            if self._period_start and interview_date < self._period_start:
                issues.append(
                    QualityIssue(
                        check="date_out_of_range",
                        field=date_field,
                        value=str(interview_date),
                        message=f"Interview date {interview_date} is before allowed start date {self._period_start}",
                    )
                )
            if self._period_end and interview_date > self._period_end:
                issues.append(
                    QualityIssue(
                        check="date_out_of_range",
                        field=date_field,
                        value=str(interview_date),
                        message=f"Interview date {interview_date} is after allowed end date {self._period_end}",
                    )
                )
        if (
            interview_date
            and self.flag_weekend
            and interview_date.weekday() in (self.weekend_days or [])
        ):
            issues.append(
                QualityIssue(
                    check="interview_on_weekend",
                    field=date_field,
                    value=str(interview_date),
                    message=f"Interview conducted on weekend: {interview_date.strftime('%A')}",
                )
            )

        # Office hours, from the time the interview started.
        start_time_value, start_time_path = find_answer(submission_data, self.start_time_field)
        started = _parse_time(start_time_value)
        if (
            self.flag_office_hours
            and started
            and self._office_start
            and self._office_end
            and (started < self._office_start or started > self._office_end)
        ):
            issues.append(
                QualityIssue(
                    check="interview_out_of_office_hours",
                    field=start_time_path or self.start_time_field,
                    value=str(started),
                    message=f"Interview started outside office hours ({self.office_hours_start} - {self.office_hours_end}): {started}",
                )
            )

        # 4. Check strata (if flag is enabled). Two different questions, each
        # answerable in only one mode: whether a combination was one we meant to
        # sample (uploaded frame), and whether a value is a legal answer at all
        # (the form's own choice list). Neither can stand in for the other.
        if self.flag_sampling_frame:
            issues.extend(self._check_sampling_frame(submission_data))
            issues.extend(self._check_strata_value_in_form(submission_data))

        # 5. Check survey duration
        # Note: start_time/end_time are not used - duration check uses audit logs or form fields only
        duration_issues = self._check_duration(submission_data)
        issues.extend(duration_issues)

        # 6. Check for outliers (if flag is enabled)
        if self.flag_outliers and self.outlier_variables:
            outlier_issues = self._check_outliers(submission_data, submission_uuid)
            issues.extend(outlier_issues)

        # 7. Check DK percentage (if flag is enabled)
        if self.flag_dk_percentage:
            dk_percentage_issues = self._check_dk_percentage(submission_data)
            issues.extend(dk_percentage_issues)

        # 8. Check empty-answer percentage (if flag is enabled)
        if self.flag_empty_percentage:
            issues.extend(self._check_empty_percentage(submission_data))

        return issues

    def _check_dk_percentage(self, submission_data: dict[str, Any]) -> list[QualityIssue]:
        """Flag submission when DK percentage exceeds configured threshold."""
        issues: list[QualityIssue] = []

        dk_count, dk_eligible_count, dk_percentage = self.compute_dk_metrics(submission_data)

        # A threshold set to null in the stored config means no threshold.
        if dk_percentage is None or self.dk_percentage_threshold is None:
            return issues

        if dk_percentage >= self.dk_percentage_threshold:
            issues.append(
                QualityIssue(
                    check="dk_percentage_high",
                    field="submission",
                    value=round(dk_percentage, 2),
                    message=(
                        f"Don't know percentage is high ({dk_count}/{dk_eligible_count} = "
                        f"{dk_percentage:.2f}%), above threshold {self.dk_percentage_threshold}%"
                    ),
                    metadata={
                        "dk_count": dk_count,
                        "dk_eligible_count": dk_eligible_count,
                        "dk_percentage": round(dk_percentage, 2),
                        "threshold": self.dk_percentage_threshold,
                    },
                )
            )

        return issues

    def _empty_eligible_questions(self) -> list[Question]:
        """
        Questions an empty-answer rate counts: ones a respondent fills in,
        outside repeats (whether a repeat question was shown is per instance).
        """
        if self._empty_eligible is None:
            form = self._form_for_relevance()
            self._empty_eligible = (
                [
                    question
                    for question in iter_answerable(form.schema)
                    if not question.repeat_name and not (question.raw or {}).get("roster_name")
                ]
                if form is not None
                else []
            )
        return self._empty_eligible

    def compute_empty_metrics(
        self, submission_data: dict[str, Any]
    ) -> tuple[int, int, float | None]:
        """
        (empty_count, shown_count, percentage) for one submission.

        Only questions the form's skip logic showed are counted, and only
        those whose skip logic could be read: a question hidden from the
        respondent was never theirs to leave empty. None without the form's
        skip logic, rather than a rate that counts every hidden question.
        """
        form = self._form_for_relevance()
        if form is None:
            return (0, 0, None)

        def lookup(name: str) -> Any:
            return find_answer(submission_data, name)[0]

        empty_count = shown_count = 0
        for question in self._empty_eligible_questions():
            if is_shown(form.schema, question, lookup) is not True:
                continue
            shown_count += 1
            if _is_empty(lookup(question.name)):
                empty_count += 1

        if shown_count == 0:
            return (0, 0, None)
        return (empty_count, shown_count, empty_count / shown_count * 100.0)

    def _check_empty_percentage(self, submission_data: dict[str, Any]) -> list[QualityIssue]:
        """Flag submission when the share of shown questions left empty exceeds the threshold."""
        empty_count, shown_count, empty_percentage = self.compute_empty_metrics(submission_data)
        threshold = self.empty_percentage_threshold
        if empty_percentage is None or threshold is None or empty_percentage < threshold:
            return []

        return [
            QualityIssue(
                check="empty_percentage_high",
                field="submission",
                value=round(empty_percentage, 2),
                message=(
                    f"Empty answer percentage is high ({empty_count}/{shown_count} = "
                    f"{empty_percentage:.2f}%), above threshold {self.empty_percentage_threshold}%"
                ),
                metadata={
                    "empty_count": empty_count,
                    "shown_count": shown_count,
                    "empty_percentage": round(empty_percentage, 2),
                    "threshold": self.empty_percentage_threshold,
                },
            )
        ]

    def _check_duration(self, submission_data: dict[str, Any]) -> list[QualityIssue]:
        """
        Check the interview's length against the min/max limits.

        The length is measured as every screen measures it (etl/duration.py):
        active time from the audit log, else the start and end questions.
        Kobo's submission and upload times are never used.
        """
        minutes, source = interview_minutes(
            submission_data, self.start_time_field, self.end_time_field
        )
        if minutes is None:
            logger.debug("No audit time and no start/end answers: cannot measure duration")
            return []

        from_audit = source == AUDIT
        field = "active_interview_time" if from_audit else "duration_minutes"
        what = "Active survey duration" if from_audit else "Survey duration"
        issues = []
        if (
            self.min_survey_duration_minutes is not None
            and minutes < self.min_survey_duration_minutes
        ):
            issues.append(
                QualityIssue(
                    check="duration_too_short",
                    field=field,
                    value=minutes,
                    message=f"{what} too short ({minutes:.2f} min < {self.min_survey_duration_minutes} min)",
                )
            )
        if (
            self.max_survey_duration_minutes is not None
            and minutes > self.max_survey_duration_minutes
        ):
            issues.append(
                QualityIssue(
                    check="duration_too_long",
                    field=field,
                    value=minutes,
                    message=f"{what} too long ({minutes:.2f} min > {self.max_survey_duration_minutes} min)",
                )
            )
        return issues

    def _check_sampling_frame(self, submission_data: dict[str, Any]) -> list[QualityIssue]:
        """
        Check if submission's sampling column values match the sampling frame.

        If the combination of sampling column values from the submission doesn't exist
        in the sampling frame, this creates a quality issue.

        Args:
            submission_data: Submission data dictionary

        Returns:
            List of QualityIssue objects (empty if no issues found)
        """
        issues = []

        # This check asks whether a submission's combination of values is one
        # the survey intended to sample, and only an uploaded file says which
        # combinations those are. Every other mode has nothing to compare
        # against -- not a degraded check, an inapplicable one.
        #
        # Validity against the form's own choice lists is a different question
        # ("is this even a legal answer") and needs a way to declare strata
        # without a file, which arrives with by_variable mode in #30.
        if self.sampling_mode != SAMPLING_MODE_UPLOADED:
            logger.debug(
                "Sampling frame check skipped: mode is %s, which supplies no "
                "combinations to check against",
                self.sampling_mode,
            )
            return issues

        if not self.sampling_cols or not self.frame_data:
            logger.debug("Sampling frame check skipped: no sampling_cols or frame_data configured")
            return issues

        # Extract sampling column values from submission
        submission_values = {}
        missing_cols = []

        for col in self.sampling_cols:
            value, field_path = find_answer(submission_data, col)
            if value is None and field_path is None:
                missing_cols.append(col)
            else:
                # Convert to string for comparison (handle None values)
                submission_values[col] = str(value) if value is not None else "Unknown"

        # If any required sampling columns are missing, skip the check
        if missing_cols:
            logger.debug(
                f"Sampling frame check skipped: missing columns {missing_cols} in submission"
            )
            return issues

        # Build a set of valid combinations from frame_data
        # Each combination is a tuple of (col1_value, col2_value, ...)
        valid_combinations = set()
        for row in self.frame_data:
            combo = tuple(
                str(row.get(col, "Unknown")) if row.get(col) is not None else "Unknown"
                for col in self.sampling_cols
            )
            valid_combinations.add(combo)

        # Check if submission's combination exists in frame
        submission_combo = tuple(submission_values[col] for col in self.sampling_cols)

        if submission_combo not in valid_combinations:
            # Build a descriptive message showing the values
            combo_description = ", ".join(
                f"{col}={submission_values[col]}" for col in self.sampling_cols
            )

            issues.append(
                QualityIssue(
                    check="sampling_frame_mismatch",
                    field=", ".join(self.sampling_cols),
                    value=combo_description,
                    message=f"Submission sampling combination not in sampling frame: {combo_description}",
                )
            )
            logger.debug(
                f"Sampling frame check failed: combination {submission_combo} not found in frame"
            )
        else:
            logger.debug(
                f"Sampling frame check passed: combination {submission_combo} found in frame"
            )

        return issues

    def _strata_values_from_form(self) -> set[str] | None:
        """
        Legal answers for the strata question, from the form's own choice list.

        Returns None when the form cannot answer -- no stored form, the question
        is absent, or it has no choice list. None means "cannot check", which is
        deliberately different from an empty set ("nothing is legal"): the first
        must skip, the second would flag every submission.

        Cached per engine instance. An ETL run calls this once per submission
        and the form does not change underneath a run.
        """
        if self._strata_values_loaded:
            return self._strata_choice_values

        self._strata_values_loaded = True
        self._strata_choice_values = None

        kobo_tool = (self.config_data or {}).get("kobo_tool")
        if not kobo_tool or not self.sampling_variable:
            return None

        try:
            schema = load_form_schema(kobo_tool)
        except Exception as exc:  # noqa: BLE001 -- any malformed stored form
            # A malformed stored form is a configuration problem, not evidence
            # about this submission. Say so and check nothing.
            logger.warning("Could not read the stored form for strata validity: %s", exc)
            return None

        question = schema.get(self.sampling_variable)
        if question is None:
            return None

        values = {choice.name for choice in schema.choices_for(question) if choice.name}
        self._strata_choice_values = values or None
        return self._strata_choice_values

    def _check_strata_value_in_form(self, submission_data: dict[str, Any]) -> list[QualityIssue]:
        """
        Check the strata value against the choice list the form itself defines.

        A different question from `_check_sampling_frame`, which asks whether a
        *combination* is one the survey meant to sample. This asks whether the
        value is a legal answer at all -- and it carries its own check id for
        that reason. Reusing `sampling_frame_mismatch` would make stored issues
        ambiguous and label this "Sampling Frame Mismatch" on a survey that has
        no frame.

        Only `by_variable` mode can run it: that is the one mode where strata
        are declared by picking a question rather than by uploading a file, so
        it is the only one where a choice list is known to be the authority.

        This will not fire often on a well-behaved select_one -- Kobo constrains
        what an enumerator can pick. It catches the cases that matter anyway:
        submissions collected on an older form version whose choice list has
        since changed (#47), and a strata variable pointed at a text or
        calculated field where anything can arrive.
        """
        issues: list[QualityIssue] = []

        if self.sampling_mode != SAMPLING_MODE_BY_VARIABLE or not self.sampling_variable:
            return issues

        legal_values = self._strata_values_from_form()
        if legal_values is None:
            logger.debug(
                "Strata validity check skipped: no choice list for %s", self.sampling_variable
            )
            return issues

        value, field_path = find_answer(submission_data, self.sampling_variable)
        if value is None and field_path is None:
            # The submission never answered. That is a missing answer, not an
            # illegal one, and blaming the enumerator for it would be wrong.
            return issues

        observed = str(value) if value is not None else ""
        if not observed or observed in legal_values:
            return issues

        issues.append(
            QualityIssue(
                check="strata_value_not_in_form",
                field=self.sampling_variable,
                value=observed,
                message=(
                    f"'{observed}' is not one of the answers {self.sampling_variable} "
                    "offers in the form"
                ),
            )
        )
        return issues

    def _check_outliers(
        self, submission_data: dict[str, Any], submission_uuid: str
    ) -> list[QualityIssue]:
        """
        Check for outliers in specified variables using the configured method.

        Args:
            submission_data: Submission data dictionary
            submission_uuid: UUID of the current submission (to exclude from stats computation)

        Returns:
            List of QualityIssue objects (empty if no outliers found)
        """
        issues = []

        if not self.outlier_variables:
            return issues
        # Null in the stored config: the model's defaults. The attributes stay as
        # stored, since the rules hash is computed from them.
        method = self.outlier_method or "iqr"
        threshold = self.outlier_threshold if self.outlier_threshold is not None else 1.5

        # Compute statistics for each variable from all existing submissions
        for variable in self.outlier_variables:
            try:
                # Get value for this variable from current submission
                value, field_path = find_answer(submission_data, variable)

                # Skip if value is missing or is a special value (DK/NA)
                if value is None:
                    continue

                # Convert to numeric if possible
                numeric_value = self._convert_value_type(value)
                if not isinstance(numeric_value, int | float):
                    continue  # Skip non-numeric values

                # Check for DK values
                if numeric_value in self.dk_codes:
                    continue

                # Get cached statistics for this variable
                stats = self._outlier_stats_cache.get(variable)

                if stats is None:
                    logger.debug(
                        f"Outlier check skipped for '{variable}': no cached statistics available"
                    )
                    continue

                # Check for small datasets and provide warning context
                sample_size_warning = ""
                if stats["count"] < 5:
                    sample_size_warning = "WARNING: Very small sample size"
                elif stats["count"] < 10:
                    sample_size_warning = "NOTE: Small sample size"

                raw_value = float(numeric_value)
                if method == "auto":
                    limits = self._automatic_limits.get(variable)
                    if limits is not None and limits.flags(raw_value):
                        issues.append(
                            self._automatic_outlier(
                                variable, field_path or variable, raw_value, limits, stats
                            )
                        )
                    continue

                # Keep raw value for display; use transformed value only for detection
                use_log_transform = variable in self.outlier_log_transform_variables
                value_for_detection = signed_log1p(raw_value) if use_log_transform else raw_value

                # Check if value is an outlier using the configured method
                is_outlier = self._is_outlier(value_for_detection, stats, method, threshold)

                if is_outlier:
                    method_name = method.upper()

                    # Calculate bounds for display (inverse-transform to raw space when needed)
                    bounds_info = self._get_outlier_bounds(
                        value_for_detection,
                        stats,
                        method,
                        threshold,
                        log_transform=use_log_transform,
                    )

                    # Display stats: always raw scale (raw_mean, raw_median)
                    display_mean = stats.get("raw_mean", stats["mean"])
                    display_median = stats.get("raw_median", stats["median"])

                    # Include statistical context in metadata
                    metadata: dict[str, Any] = {
                        "method": self.outlier_method,
                        "threshold": self.outlier_threshold,
                        "bounds": bounds_info,
                        "statistics": {
                            "mean": round(display_mean, 3),
                            "median": round(display_median, 3),
                            "count": stats["count"],
                        },
                    }
                    if use_log_transform:
                        metadata["log_transformed"] = True
                        metadata["transformation"] = "signed_log1p"

                    # Add sample size warning if applicable
                    if sample_size_warning:
                        metadata["sample_size_warning"] = sample_size_warning

                    issues.append(
                        QualityIssue(
                            check=f"outlier_{variable}",
                            field=field_path or variable,
                            value=raw_value,
                            message=f"Value {raw_value} is an outlier ({method_name} method, threshold: {self.outlier_threshold})",
                            metadata=metadata,
                        )
                    )
                    logger.debug(
                        f"Outlier detected: {variable}={raw_value} using {self.outlier_method}"
                    )

            except Exception as e:
                logger.warning(
                    f"Error checking outlier for variable '{variable}': {e}", exc_info=True
                )
                continue

        return issues

    @staticmethod
    def _automatic_outlier(
        variable: str, field: str, value: float, limits: OutlierLimits, stats: dict[str, float]
    ) -> QualityIssue:
        lower, upper = round(limits.lower, 3), round(limits.upper, 3)
        side = f"below {lower}" if value < limits.lower else f"above {upper}"
        return QualityIssue(
            check=f"outlier_{variable}",
            field=field,
            value=value,
            message=f"Value {value} is an outlier ({side}, the limit set from the other answers)",
            metadata={
                "method": "auto",
                "long_tailed": limits.long_tailed,
                "bounds": {"lower_bound": lower, "upper_bound": upper},
                "statistics": {
                    "mean": round(stats["raw_mean"], 3),
                    "median": round(stats["raw_median"], 3),
                    "count": stats["count"],
                },
            },
        )

    def outlier_limits(self, variable: str) -> OutlierLimits | None:
        """
        The limits an answer to this question is checked against, on the scale
        of the answers. None before there are enough answers, or when they vary
        too little. Call after ``precompute_outlier_statistics``.
        """
        method = self.outlier_method or "iqr"
        if method == "auto":
            return self._automatic_limits.get(variable)
        stats = self._outlier_stats_cache.get(variable)
        if stats is None:
            return None
        threshold = self.outlier_threshold if self.outlier_threshold is not None else 1.5
        log = variable in self.outlier_log_transform_variables
        try:
            bounds = self._get_outlier_bounds(0, stats, method, threshold, log_transform=log)
        except OverflowError:  # a threshold so wide, on a log scale, that nothing is outside it
            return None
        if "note" in bounds:
            return None
        return OutlierLimits(bounds["lower_bound"], bounds["upper_bound"])

    def number_answered(self, submission_data: dict[str, Any], variable: str) -> float | None:
        """The answer to a number question; None for no answer, or a "don't know" code."""
        value, _ = find_answer(submission_data, variable)
        if value is None:
            return None
        number = self._convert_value_type(value)
        if not isinstance(number, int | float) or number in self.dk_codes:
            return None
        return float(number)

    def outlier_answers(self, variable: str) -> int:
        """How many answers the limits are drawn from; 0 before there are enough."""
        stats = self._outlier_stats_cache.get(variable)
        return int(stats["count"]) if stats else 0

    def smallest_answer(self, variable: str) -> float | None:
        """The smallest answer the limits are drawn from; None before there are enough."""
        stats = self._outlier_stats_cache.get(variable)
        return stats["raw_min"] if stats else None

    def outliers_in(self, submission_data: dict[str, Any]) -> list[str]:
        """The questions whose answer in this submission is an outlier."""
        found = self._check_outliers(submission_data, "")
        return [issue.check.removeprefix("outlier_") for issue in found]

    def _is_outlier(
        self, value: float, stats: dict[str, float], method: str, threshold: float
    ) -> bool:
        """
        Check if a value is an outlier using the specified method.

        Args:
            value: Value to check
            stats: Statistics dictionary from _compute_variable_statistics
            method: Method to use ('iqr', 'mad', or 'zscore')
            threshold: Threshold value (multiplier for IQR/MAD, or z-score threshold)

        Returns:
            True if value is an outlier, False otherwise
        """
        if method == "iqr":
            # IQR method: outlier if value < Q1 - threshold*IQR or value > Q3 + threshold*IQR
            q1 = stats["q1"]
            q3 = stats["q3"]
            iqr = stats["iqr"]

            if iqr == 0:
                return False  # Can't detect outliers if IQR is 0

            lower_bound = q1 - threshold * iqr
            upper_bound = q3 + threshold * iqr

            return value < lower_bound or value > upper_bound

        if method == "mad":
            # Modified Z-score using MAD: outlier if |modified_z_score| > threshold
            # Formula: M = 0.6745 * (x - median) / MAD
            median = stats["median"]
            mad = stats["mad"]

            if mad == 0:
                return False  # Can't detect outliers if MAD is 0

            modified_z_score = 0.6745 * (value - median) / mad

            return abs(modified_z_score) > threshold

        if method == "zscore":
            # Z-score method: outlier if |z_score| > threshold
            mean = stats["mean"]
            std = stats["std"]

            if std == 0:
                return False  # Can't detect outliers if std is 0

            z_score = (value - mean) / std

            return abs(z_score) > threshold

        logger.warning(f"Unknown outlier method: {method}")
        return False

    def _get_outlier_bounds(
        self,
        value: float,
        stats: dict[str, float],
        method: str,
        threshold: float,
        log_transform: bool = False,
    ) -> dict[str, Any]:
        """
        Calculate the upper and lower bounds for an outlier based on the detection method.

        Args:
            value: The outlier value (for context)
            stats: Statistics dictionary
            method: Detection method ('iqr', 'mad', or 'zscore')
            threshold: Threshold value
            log_transform: If True, inverse-transform bounds to raw space for display

        Returns:
            Dictionary with lower_bound and upper_bound (in raw space when log_transform=True)
        """
        if method == "iqr":
            q1 = stats["q1"]
            q3 = stats["q3"]
            iqr = stats["iqr"]

            if iqr == 0:
                result = {"lower_bound": q1, "upper_bound": q3, "note": "No variation in data"}
            else:
                lower_bound = q1 - threshold * iqr
                upper_bound = q3 + threshold * iqr
                result = {
                    "lower_bound": round(lower_bound, 3),
                    "upper_bound": round(upper_bound, 3),
                }

        elif method == "mad":
            median = stats["median"]
            mad = stats["mad"]

            if mad == 0:
                result = {
                    "lower_bound": median,
                    "upper_bound": median,
                    "note": "No variation in data",
                }
            else:
                bound_distance = (threshold * mad) / 0.6745
                lower_bound = median - bound_distance
                upper_bound = median + bound_distance
                result = {
                    "lower_bound": round(lower_bound, 3),
                    "upper_bound": round(upper_bound, 3),
                }

        elif method == "zscore":
            mean = stats["mean"]
            std = stats["std"]

            if std == 0:
                result = {"lower_bound": mean, "upper_bound": mean, "note": "No variation in data"}
            else:
                lower_bound = mean - threshold * std
                upper_bound = mean + threshold * std
                result = {
                    "lower_bound": round(lower_bound, 3),
                    "upper_bound": round(upper_bound, 3),
                }

        else:
            result = {"lower_bound": 0, "upper_bound": 0, "note": "Unknown method"}

        # Inverse-transform bounds to raw space when detection used log transform
        if log_transform and "note" not in result:
            lb = result.get("lower_bound")
            ub = result.get("upper_bound")
            if lb is not None and ub is not None:
                result["lower_bound"] = round(signed_log1p_inverse(lb), 3)
                result["upper_bound"] = round(signed_log1p_inverse(ub), 3)

        return result

    def preload_rules(self) -> None:
        """
        Read the active checks once, for a caller about to check many
        submissions (a pull). Without it each submission reads them afresh,
        which an engine kept across rule changes relies on.
        """
        self._rules = self._query_active_rules()

    def use_rules(self, rules: list[ValidationRule]) -> None:
        """Check with these rules instead of the survey's own: checks not saved yet."""
        self._rules = list(rules)

    def _query_active_rules(self) -> list[ValidationRule]:
        return (
            self.db.query(ValidationRule)
            .filter(
                ValidationRule.survey_id == self.survey_config.survey_id,
                ValidationRule.is_active == True,  # noqa: E712 - SQLAlchemy needs `== True`; `is True` on a Column is a plain False
            )
            .order_by(ValidationRule.created_at, ValidationRule.rule_id)
            .all()
        )

    def _active_rules(self) -> list[ValidationRule]:
        return self._rules if self._rules is not None else self._query_active_rules()

    def _run_custom_rules(
        self, submission_data: dict[str, Any], submission_uuid: str
    ) -> list[tuple[ValidationRule, list[QualityIssue]]]:
        """
        Run the survey's custom checks: formula checks, and older expression
        rules. Each check that found something, with what it found.
        """
        found: list[tuple[ValidationRule, list[QualityIssue]]] = []
        for rule in self._active_rules():
            rule_data = rule.rule_data or {}
            try:
                if is_formula_rule(rule_data):
                    rule_issues = self._run_formula_rule(rule, submission_data)
                else:
                    rule_issues = self._evaluate_rule(rule_data, submission_data, submission_uuid)
                if rule_issues:
                    found.append((rule, rule_issues))
            except Exception as e:
                logger.error(f"Error evaluating rule '{rule.rule_name}': {e}", exc_info=True)
                continue

        return found

    def _same_finding(
        self,
        rule: ValidationRule,
        built_in: list[QualityIssue],
        custom: list[tuple[ValidationRule, list[QualityIssue]]],
        submission_data: dict[str, Any],
    ) -> QualityIssue | None:
        """
        The finding that already says what a check adopted from the form found:
        one problem gives one finding. None when this one says something more.
        """
        data = rule.rule_data or {}
        if data.get("source") != LINTER_SOURCE or data.get("roster_name"):
            return None
        question = str(data.get("linter_question_path") or "").rsplit("/", 1)[-1]
        if data.get("linter_check_id") == "missing_required":
            enumerator = (self.enumerator_field or "").rsplit("/", 1)[-1]
            if question != enumerator:
                return None
            return next((i for i in built_in if i.check == "missing_enumerator"), None)
        if data.get("linter_check_id") == "dk_not_exclusive":
            codes = set(re.findall(r'!= "([^"]*)"', str(data.get("check_expression"))))
            for other, issues in custom:
                if is_formula_rule(other.rule_data or {}) and self._is_about_the_mix(
                    other, question, codes, submission_data
                ):
                    return issues[0]
        return None

    def _is_about_the_mix(
        self, rule: ValidationRule, question: str, codes: set[str], submission_data: dict[str, Any]
    ) -> bool:
        """
        Whether a formula check that fired did so because "none" or "don't
        know" is ticked along with other answers: it reads that question only,
        names one of those options, and finds nothing wrong with either part of
        the answer by itself.
        """
        check = self.compiled_check(rule)
        answer, path = find_answer(submission_data, question)
        if check is None or set(check.names) != {question} or path not in submission_data:
            return False
        ticked = str(answer).split()
        exclusive = [name for name in ticked if name in codes]
        rest = [name for name in ticked if name not in codes]
        expression = str((rule.rule_data or {}).get("check_expression"))
        if not any(f"'{name}'" in expression or f'"{name}"' in expression for name in exclusive):
            return False
        for part in [*exclusive, " ".join(rest)]:
            run = self.run_formula_check(check, {**submission_data, path: part})
            if run.hits or run.unknown or run.error or run.timed_out:
                return False
        return True

    # ------------------------------------------------------------------
    # Formula checks (rules/)
    # ------------------------------------------------------------------

    def compiled_check(self, rule: ValidationRule) -> CompiledCheck | None:
        """A formula check read once per engine; None (logged once) when unreadable."""
        data = rule.rule_data or {}
        key = (
            str(rule.rule_id),
            rule.updated_at,
            data.get("check_expression"),
            data.get("issue"),
            data.get("roster_name"),
            rule.rule_name,
        )
        if key not in self._compiled:
            try:
                self._compiled[key] = compile_check(data, rule.rule_name)
            except FormulaError as exc:
                logger.warning("Check '%s' can't be read and is skipped: %s", rule.rule_name, exc)
                self._compiled[key] = None
        return self._compiled[key]

    def formula_context(self, submission_data: dict[str, Any]) -> FormulaContext:
        """What a formula needs besides the answers, for one submission."""
        repeat_questions, question_repeats = self._read_form()
        return FormulaContext(
            dk_codes=list(self.dk_codes or []),
            dk_tokens=set(self.dk_tokens),
            dk_text_answers=self.dk_text_answers,
            text_questions=self.text_questions,
            shown=lambda name: self._question_shown(name, submission_data),
            repeat_questions=repeat_questions,
            question_repeats=question_repeats,
            choice_labels=self._choice_labels,
            today=self._today,
        )

    def _read_form(self) -> tuple[frozenset[str], dict[str, str]]:
        """The form's repeat questions, and each one's repeat. Reads the options' labels too."""
        if self._repeat_names is None or self._question_repeat_map is None:
            schema = schema_from_payload((self.config_data or {}).get("kobo_tool"))
            mapping = {
                q.name: roster for q in schema.questions if q.name and (roster := repeat_of(q))
            }
            self._question_repeat_map = mapping
            self._choice_labels = choice_labels(
                schema, choice_label_language(self.config_data, schema.languages)
            )
            self._repeat_names = frozenset(mapping)
        return self._repeat_names, self._question_repeat_map

    def run_formula_check(self, check: CompiledCheck, submission_data: dict[str, Any]) -> CheckRun:
        return run_check(check, submission_data, self.formula_context(submission_data))

    def _run_formula_rule(
        self, rule: ValidationRule, submission_data: dict[str, Any]
    ) -> list[QualityIssue]:
        rule_key = str(rule.rule_id)
        check = self.compiled_check(rule)
        if check is None:
            return []
        if self._rule_timeouts[rule_key] >= _MAX_RULE_TIMEOUTS:
            self.skipped_rules.add(rule_key)
            return []
        run = self.run_formula_check(check, submission_data)
        if run.timed_out:
            self._rule_timeouts[rule_key] += 1
            if self._rule_timeouts[rule_key] == _MAX_RULE_TIMEOUTS:
                logger.warning(
                    "Check '%s' ran out of time on %s submissions: the rest wait for the next pull",
                    rule.rule_name,
                    _MAX_RULE_TIMEOUTS,
                )
        if run.error and rule_key not in self._logged_errors:
            self._logged_errors.add(rule_key)
            logger.warning("Check '%s' failed on a submission: %s", rule.rule_name, run.error)
        return [
            QualityIssue(
                check=check.check_id,
                field=hit.field,
                value=hit.value,
                message=hit.message,
                metadata={
                    "rule_id": rule_key,
                    "values": hit.values,
                    **({"entry": hit.entry} if hit.entry is not None else {}),
                },
            )
            for hit in run.hits
        ]

    def _evaluate_rule(
        self, rule_data: dict[str, Any], submission_data: dict[str, Any], submission_uuid: str
    ) -> list[QualityIssue]:
        """
        Evaluate a single validation rule.

        Rule format:
        {
            "check_id": "outlier_age",
            "issue": "Age is an outlier",
            "check_expression": "age > 90",
            "variables_involved": ["age"],
            "roster_name": null  # or name of roster if checking roster data
        }
        """
        issues = []

        check_id = rule_data.get("check_id", "unknown")
        issue_message = rule_data.get("issue", "Validation rule failed")
        check_expression = rule_data.get("check_expression")
        variables_involved = rule_data.get("variables_involved", [])

        if not check_expression:
            return issues

        # Variables read only through is_empty()/is_not_empty() may be absent:
        # that is what a blank answer looks like.
        blank_checked = blank_checked_only(check_expression, variables_involved)

        # Check if all required variables exist (using path-based lookup)
        missing_vars = []
        var_values = {}
        for var in variables_involved:
            value, field_path = find_answer(submission_data, var)
            if value is None and field_path is None and var not in blank_checked:
                missing_vars.append(var)
            else:
                var_values[var] = (value, field_path or var)

        if missing_vars:
            logger.debug(
                f"Rule '{check_id}' skipped: missing variables {missing_vars} in submission {submission_uuid}"
            )
            return issues

        # Filter out rows with NA or DK values in relevant columns
        for var in variables_involved:
            if var in blank_checked:
                continue  # Its presence is the question, not its value.
            value, field_path = var_values[var]
            if value is None:
                return issues  # Skip if any required variable is None

            # Skip DK answers. Kobo sends numbers as text, so `"-99"` has to
            # match the numeric codes too. Whole answers only: `"dk rice"` is what a
            # dk_not_exclusive rule exists to flag.
            if is_dk_value(
                value,
                self.dk_codes,
                self.dk_tokens,
                split_multiple=False,
                text_answers=self.dk_text_answers if var in self.text_questions else (),
            ):
                return issues

        # Evaluate the check expression
        try:
            # Create a safe evaluation context using the found field paths
            eval_context = {}
            for var in variables_involved:
                value, field_path = var_values[var]
                if var in blank_checked and _is_empty(value):
                    shown = self._question_shown(var, submission_data)
                    eval_context[var] = _BLANK if shown else _NOT_ASKED
                    continue
                # Convert string numeric values to appropriate types (handles Kobo API string numbers)
                converted_value = self._convert_value_type(value)
                # Use the variable name from config in the expression, but get value from actual path
                eval_context[var] = converted_value
                logger.debug(
                    f"Rule '{check_id}': variable '{var}' = {converted_value} (converted from {value!r}, from field '{field_path}')"
                )

            logger.debug(
                f"Rule '{check_id}': evaluating expression '{check_expression}' with context {eval_context}"
            )

            # Replace common operators and functions for safety
            # This is a simplified version - in production, consider using a proper expression evaluator
            result = self._safe_eval(check_expression, eval_context)

            logger.debug(f"Rule '{check_id}': expression result = {result}")

            if result:
                # Rule failed - create issue
                field = variables_involved[0] if variables_involved else "unknown"
                value, field_path = var_values.get(
                    field, (submission_data.get(field, "N/A"), field)
                )
                actual_field = field_path if field_path else field

                issues.append(
                    QualityIssue(
                        check=check_id, field=actual_field, value=value, message=issue_message
                    )
                )
        except Exception as e:
            logger.warning(
                f"Error evaluating expression '{check_expression}' for rule '{check_id}': {e}",
                exc_info=True,
            )

        return issues

    def use_form(self, form: SurveyForm) -> None:
        """Take skip logic from a form the caller has read, instead of reading it again."""
        self._relevance_form = None if form.logic_missing else form
        self._relevance_form_loaded = True

    def _form_for_relevance(self) -> SurveyForm | None:
        """
        The form whose skip logic decides whether a question was shown.

        Loaded once, on first need. A survey stored before logic columns were
        kept is read live from Kobo when a fetcher was given; with no logic to
        go on, None -- and no blank is flagged, since every question would
        look as if it had been asked.
        """
        if not self._relevance_form_loaded:
            self._relevance_form_loaded = True
            try:
                form = load_survey_form(self.survey_config, self._fetch_live_form)
            except Exception as exc:  # noqa: BLE001 -- stored form or a live Kobo fetch
                logger.warning("Could not read the form for skip logic: %s", exc)
                form = None
            if form is not None and (form.logic_missing or form.schema.is_empty):
                logger.warning(
                    "Survey %s: the stored form has no skip logic and the live form "
                    "could not be read, so is_empty() rules will not flag anything. "
                    "Refresh the form from the Kobo project in Survey Settings.",
                    self.survey_config.survey_id,
                )
                form = None
            self._relevance_form = form
        return self._relevance_form

    def _question_shown(self, variable: str, submission_data: dict[str, Any]) -> bool:
        """
        Whether the form showed ``variable`` for this submission.

        False when it was hidden and also when that cannot be worked out --
        an unknown question, logic this cannot evaluate, a repeat -- so a
        blank check only fires on a question that was certainly asked.
        """
        form = self._form_for_relevance()
        if form is None:
            return False
        question = form.schema.get(variable)
        if question is None:
            return False

        def lookup(name: str) -> Any:
            return find_answer(submission_data, name)[0]

        return is_shown(form.schema, question, lookup, self._relevance_cache) is True

    def _safe_eval(self, expression: str, context: dict[str, Any]) -> bool:
        """
        Safely evaluate a boolean expression using simpleeval.

        Uses the simpleeval library which provides a safe expression evaluator
        that prevents code injection attacks while supporting common Python
        expressions and operators.

        Args:
            expression: Expression string to evaluate (e.g., "age > 90")
            context: Dictionary of variable names to values

        Returns:
            Boolean result of the expression evaluation
        """
        try:
            # Convert logical operators from frontend format to Python format
            # Frontend uses & and |, Python uses 'and' and 'or'
            # Need to be careful: & and | can appear in other contexts (like & in "&" string)
            # So we replace them only when they're standalone operators (with spaces around them)
            expression = re.sub(r"\s+&\s+", " and ", expression)
            expression = re.sub(r"\s+\|\s+", " or ", expression)

            logger.debug(f"After operator conversion: {expression}")

            # Prepare names dictionary for simpleeval (exclude __builtins__)
            names = {k: v for k, v in context.items() if k != "__builtins__"}

            logger.debug(f"Evaluating expression '{expression}' with names: {list(names.keys())}")

            # Create SimpleEval instance with names from context
            # SimpleEval is safe by default - it doesn't allow dangerous operations
            evaluator = SimpleEval(names=names, functions=_RULE_FUNCTIONS)

            # Evaluate the expression
            result = evaluator.eval(expression)

            logger.debug(f"Expression result: {result}")

            # Convert result to boolean
            return bool(result)

        except Exception as e:
            logger.warning(f"Error evaluating expression '{expression}': {e}", exc_info=True)
            return False

    def determine_qa_status(
        self,
        issues: Sequence[QualityIssue | dict[str, Any]] | None,
        kobo_validation_status: str | None = None,
    ) -> str | None:
        """
        Determine QA status based on HFC issues and Kobo validation status.

        Status priority:
        1. If Kobo = "Not Approved" or "Flagged for Removal" → REJECTED (highest priority)
        2. If Kobo = "On Hold" → Don't change (keep current status)
        3. If Kobo = "Approved" → APPROVED (Kobo is source of truth even if HFC finds issues)
        4. If HFC finds issues → FLAGGED (when Kobo hasn't approved and submission isn't rejected)
        5. If no Kobo status and no HFC issues → PENDING_APPROVAL

        Args:
            issues: List of quality issues from HFC checks
            kobo_validation_status: Kobo's validation status (Approved, Not Approved, On Hold, etc.)

        Returns:
            QA status string: PENDING_APPROVAL, FLAGGED, APPROVED, or REJECTED
        """
        # First check Kobo validation status (rejection takes highest priority)
        if kobo_validation_status:
            kobo_status_lower = kobo_validation_status.lower().strip()

            # Rejection in Kobo takes priority over everything
            if kobo_status_lower in ["not approved", "flagged for removal"]:
                return "REJECTED"

            # On Hold doesn't change status
            if kobo_status_lower == "on hold":
                # Don't change status if On Hold - return None to indicate no change
                # This will be handled by the caller
                return None

            # If Kobo says Approved, Kobo remains source of truth regardless of HFC issues
            if kobo_status_lower == "approved":
                return "APPROVED"

        # If HFC finds issues, flag (unless already rejected in Kobo, which we checked above)
        if issues:
            return "FLAGGED"

        # No Kobo status and no HFC issues = ready for approval
        return "PENDING_APPROVAL"
