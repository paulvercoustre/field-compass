"""
Collection progress and field-team performance, from a survey's submissions.

Pure functions over submissions already loaded and the survey's config; which
submissions count is the caller's choice (routers/progress.py). Targets come
from services/survey_config.py in whichever of its modes the survey uses.
"""

from collections import Counter, defaultdict
from collections.abc import Callable, Hashable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from database.models import SubmissionCurrent
from forms.answers import answer_value
from schemas import (
    DetailedProgress,
    EnumeratorSummary,
    OverallProgress,
    PerformanceData,
    ProgressByColumn,
    ProgressData,
    ProgressDay,
    UnavailableCapability,
)
from services.metrics import durations, is_not_approved, summarise
from services.review_queue import REVIEWED, review_state
from services.submission_filters import answer_text
from services.survey_config import (
    CAPABILITY_ENUMERATOR_PERFORMANCE,
    SAMPLING_MODE_BY_VARIABLE,
    SAMPLING_MODE_TOTAL,
    SAMPLING_MODE_UPLOADED,
    built_in_checks,
    get_enumerator_field,
    get_frame_data,
    get_global_parameters,
    get_sampling_cols,
    get_sampling_mode,
    get_sampling_variable,
    get_targets_by_value,
    get_total_target,
    has_targets,
    unavailable_capabilities,
)

# Target column names that don't need to match Kobo variables
TARGET_COLUMN_NAMES = [
    "target",
    "target_interviews",
    "target_interview",
    "target_count",
    "target_number",
    "interviews_target",
    "interview_target",
    "total_target",
    "expected_interviews",
    "expected_count",
    "sample_size",
    "sample_size_target",
]


def _is_target_column(column_name: str) -> bool:
    """Check if a column name is a target column."""
    normalized = column_name.lower().strip()
    return any(name in normalized for name in TARGET_COLUMN_NAMES)


def _percentage(conducted: int, target: int | None) -> float | None:
    """
    Percent of target conducted, or None when there is nothing to divide by.

    None, not 0 and not 100. The old code read
    `100.0 if target == 0 else ...`, so a survey with no targets divided by a
    total of zero and reported **100% complete** on its first submission --
    "nothing planned" rendering as "everything done". A target of zero is
    equally undividable, and gets the same answer: we do not know.
    """
    if not target or target <= 0:
        return None
    return round((conducted / target) * 100, 1)


def _collection_rate(submissions: list[SubmissionCurrent]) -> tuple[int, float | None]:
    """
    Days of collection so far, and the mean submissions per day.

    This is what a survey with no targets can honestly report instead of a
    percentage: not how much of a plan is done, but how fast data is arriving.

    Spans the first submission to the most recent inclusive, so a single day of
    collection is 1 day and not 0 -- which would divide by zero, and is also
    just wrong.
    """
    times = [sub._submission_time for sub in submissions if sub._submission_time is not None]
    if not times:
        return 0, None

    span_days = (max(times).date() - min(times).date()).days + 1
    return span_days, round(len(submissions) / span_days, 1)


# The pace: submissions counted over the last week, today included.
PACE_DAYS = 7


def _value(sub: SubmissionCurrent, column: str) -> str:
    """A submission's answer to a sampling column, as the breakdown groups it."""
    return str(answer_value(sub.submission_data, column) or "Unknown")


def _sent_since(sub: SubmissionCurrent, first_day: date) -> bool:
    return sub._submission_time is not None and sub._submission_time.date() >= first_day


# Where a counted submission stands in review, the most settled first: the
# order a group's submissions fill its target in, so the review split of what
# counts toward it is the surest it can be.
_SETTLED = ("approved", "clean", "on_hold", "needs_review")


def _state(sub: SubmissionCurrent) -> str:
    """Approved, clean, on hold or needs review: counted, so never Not approved."""
    state = review_state(sub)
    return "approved" if state == REVIEWED else state


def _counts_by(
    counted: list[SubmissionCurrent],
    left_out: list[SubmissionCurrent],
    key: Callable[[SubmissionCurrent], Hashable],
    week_start: date,
) -> dict[Any, dict[str, int]]:
    """Per group: its review split, the last 7 days, and the Not approved left out."""
    rows: dict[Any, dict[str, int]] = defaultdict(
        lambda: dict.fromkeys((*_SETTLED, "last_7_days", "not_approved"), 0)
    )
    for sub in counted:
        row = rows[key(sub)]
        row[_state(sub)] += 1
        row["last_7_days"] += 1 if _sent_since(sub, week_start) else 0
    for sub in left_out:
        rows[key(sub)]["not_approved"] += 1
    return rows


def _toward_targets(
    counted: list[SubmissionCurrent],
    key: Callable[[SubmissionCurrent], Hashable],
    targets: dict[Any, int],
) -> tuple[Counter[str], Counter[date], int, int]:
    """
    What the sampling plan counts: each group's submissions up to its target.
    Extra interviews in one group don't make up for another's shortfall.

    Returns the review split of what counts, what counts by the day it was
    sent, and how many are beyond a group's target or in a group with none.
    Which submissions fill a target: for the split, the most settled first;
    for the days, the first sent, so a group's line stops once it is full.
    """
    groups: dict[Any, list[SubmissionCurrent]] = defaultdict(list)
    for sub in counted:
        groups[key(sub)].append(sub)
    split: Counter[str] = Counter()
    by_day: Counter[date] = Counter()
    over = no_target = 0
    for group, subs in groups.items():
        target = targets.get(group)
        if target is None:
            no_target += len(subs)
            continue
        settled = sorted(subs, key=lambda sub: _SETTLED.index(_state(sub)))
        split.update(_state(sub) for sub in settled[:target])
        over += max(0, len(subs) - target)
        sent = sorted(
            (sub for sub in subs if sub._submission_time is not None),
            key=lambda sub: sub._submission_time,
        )
        by_day.update(sub._submission_time.date() for sub in sent[:target])
    return split, by_day, over, no_target


def _planned_end(config: dict[str, Any] | None) -> str | None:
    """The survey's planned last day of collection, when it sets a readable one."""
    try:
        end = get_global_parameters(config).data_collection_end_date
        return date.fromisoformat(end).isoformat() if end else None
    except ValueError:
        return None


def _calculate_targets_from_frame(
    frame_data: list[dict[str, Any]], sampling_cols: list[str], target_column: str | None = None
) -> tuple[
    int,
    dict[str, dict[str, int]],
    dict[tuple[str, ...], int],
    dict[tuple[str, ...], dict[str, str]],
]:
    """
    Calculate targets from sampling frame data.

    Returns:
        - total_target: Sum of all target values
        - targets_by_col: Dict mapping column_name -> value -> target count
        - targets_by_combo: Dict mapping (col1_value, col2_value, ...) -> target count
        - combo_values_map: Dict mapping combo tuple to dict of column -> value
    """
    total_target = 0
    targets_by_col: dict[str, dict[str, int]] = {col: defaultdict(int) for col in sampling_cols}
    targets_by_combo: dict[tuple[str, ...], int] = defaultdict(int)
    combo_values_map: dict[tuple[str, ...], dict[str, str]] = {}

    if not frame_data:
        return (
            total_target,
            {col: dict(targets_by_col[col]) for col in sampling_cols},
            dict(targets_by_combo),
            combo_values_map,
        )

    # Find target column if not provided
    if not target_column and frame_data:
        frame_headers = list(frame_data[0].keys())
        for header in frame_headers:
            if _is_target_column(header):
                target_column = header
                break

    # Aggregate targets from frame data
    for row in frame_data:
        # Get target value (default to 1 if no target column)
        target_value = 1
        if target_column and target_column in row:
            try:
                target_value = int(float(row[target_column]))  # Handle numeric strings
            except (ValueError, TypeError):
                target_value = 1

        total_target += target_value

        # Aggregate by each sampling column
        for col in sampling_cols:
            if col in row:
                col_value = str(row[col]) if row[col] is not None else "Unknown"
                targets_by_col[col][col_value] += target_value
            else:
                targets_by_col[col]["Unknown"] += target_value

        # Aggregate by combination of all sampling columns
        combo_key = tuple(
            str(row.get(col, "Unknown")) if row.get(col) is not None else "Unknown"
            for col in sampling_cols
        )
        targets_by_combo[combo_key] += target_value
        combo_values_map[combo_key] = {
            col: (str(row.get(col)) if row.get(col) is not None else "Unknown")
            for col in sampling_cols
        }

    return (
        total_target,
        {col: dict(targets_by_col[col]) for col in sampling_cols},
        dict(targets_by_combo),
        combo_values_map,
    )


def targets_by_combination(config: dict[str, Any] | None) -> list[tuple[dict[str, str], int]]:
    """An uploaded file's groups and their targets, as progress counts them."""
    _, _, targets, groups = _calculate_targets_from_frame(
        get_frame_data(config), get_sampling_cols(config)
    )
    return [(groups[key], target) for key, target in targets.items()]


def compute_progress(
    all_submissions: list[SubmissionCurrent],
    config: dict[str, Any] | None,
    today: date | None = None,
) -> ProgressData:
    """
    Overall progress, progress per sampling column value, and per combination.

    Every submission except Not approved counts (decided 2026-10-09), and
    toward the targets as the sampling plan counts them: each group up to its
    target (decided 2026-10-10). Beside each count, its review split, how many
    came in the last 7 days, and how many Not approved were left out.
    """
    today = today or datetime.now(UTC).date()
    week_start = today - timedelta(days=PACE_DAYS - 1)
    left_out = [sub for sub in all_submissions if is_not_approved(sub)]
    submissions = [sub for sub in all_submissions if not is_not_approved(sub)]

    mode = get_sampling_mode(config)
    sampling_cols = get_sampling_cols(config)
    sampling_variable = get_sampling_variable(config)
    frame_data = get_frame_data(config)
    targets_available = has_targets(config)

    # Calculate targets from sampling frame. In every mode but `uploaded` this
    # returns empty structures, which is what makes the per-column and detailed
    # sections below fall through to describing what was collected.
    (
        frame_total_target,
        targets_by_col,
        targets_by_combo,
        targets_combo_values,
    ) = _calculate_targets_from_frame(frame_data, sampling_cols)

    total_conducted = len(submissions)

    # Per-value targets, in the one mode that has them without a file. Read
    # once here rather than per column: the same dict answers the overall
    # total, the per-value rows and the detailed rows.
    targets_by_value = get_targets_by_value(config) if mode == SAMPLING_MODE_BY_VARIABLE else {}

    if not targets_available:
        total_target = None
    elif mode == SAMPLING_MODE_TOTAL:
        total_target = get_total_target(config)
    elif mode == SAMPLING_MODE_BY_VARIABLE:
        total_target = sum(targets_by_value.values())
    else:
        total_target = frame_total_target

    days_active, submissions_per_day = _collection_rate(submissions)

    # The sampling plan's groups and their targets: one for a single total,
    # each value of the sampling variable, or each combination in the file.
    strata: tuple[Callable[[SubmissionCurrent], Hashable], dict[Any, int]] | None = None
    if total_target and mode == SAMPLING_MODE_BY_VARIABLE and sampling_variable:
        strata = (lambda sub: _value(sub, sampling_variable), targets_by_value)
    elif total_target and mode == SAMPLING_MODE_UPLOADED and sampling_cols:
        strata = (lambda sub: tuple(_value(sub, col) for col in sampling_cols), targets_by_combo)
    elif total_target:
        strata = (lambda sub: (), {(): total_target})

    if strata:
        split, toward_by_day, over_target, no_target = _toward_targets(submissions, *strata)
        toward: int | None = sum(split.values())
    else:
        split = Counter(_state(sub) for sub in submissions)
        toward_by_day = Counter(
            sub._submission_time.date() for sub in submissions if sub._submission_time is not None
        )
        over_target = no_target = 0
        toward = None

    overall = OverallProgress(
        conducted=total_conducted,
        target=total_target,
        toward_target=toward,
        over_target=over_target,
        no_target=no_target,
        progress=_percentage(toward, total_target) if toward is not None else None,
        days_active=days_active,
        submissions_per_day=submissions_per_day,
        last_7_days=sum(n for day, n in toward_by_day.items() if day >= week_start),
        **{state: split[state] for state in _SETTLED},
    )

    # Group by each sampling column dynamically
    by_column: dict[str, list[ProgressByColumn]] = {}

    for col in sampling_cols:
        col_counts: Counter[str] = Counter(_value(sub, col) for sub in submissions)
        col_extras = _counts_by(
            submissions, left_out, lambda sub, col=col: _value(sub, col), week_start
        )

        # Where this column's targets come from. A single total cannot be split
        # across values without inventing an allocation, so `total` mode
        # contributes none -- the overall percentage is the honest limit of what
        # one number supports.
        if mode == SAMPLING_MODE_UPLOADED:
            col_targets = targets_by_col.get(col, {})
        elif mode == SAMPLING_MODE_BY_VARIABLE and col == sampling_variable:
            col_targets = targets_by_value
        else:
            col_targets = {}

        # Build progress list for this column ensuring targets with zero conducted are included
        all_values = set(col_counts) | set(col_targets) | set(col_extras)
        column_progress = []
        for col_value in sorted(all_values):
            conducted = col_counts.get(col_value, 0)
            target = col_targets.get(col_value) if col_targets else None
            column_progress.append(
                ProgressByColumn(
                    value=str(col_value),
                    conducted=conducted,
                    target=target,
                    progress=_percentage(conducted, target),
                    share=_percentage(conducted, total_conducted),
                    **col_extras.get(col_value, {}),
                )
            )

        by_column[col] = column_progress

    # Detailed breakdown (all sampling columns combined)
    detailed = []
    if sampling_cols and len(sampling_cols) > 0:
        combo_counts: Counter[tuple[str, ...]] = Counter()
        combo_values_map: dict[tuple[str, ...], dict[str, str]] = {}

        def combo_of(sub: SubmissionCurrent) -> tuple[str, ...]:
            return tuple(_value(sub, col) for col in sampling_cols)

        # Group submissions by all sampling column values; the Not approved
        # name their combination too, so a row can say what it leaves out.
        for sub in [*submissions, *left_out]:
            combo_values_map.setdefault(
                combo_of(sub), dict(zip(sampling_cols, combo_of(sub), strict=True))
            )
        for sub in submissions:
            combo_counts[combo_of(sub)] += 1
        combo_extras = _counts_by(submissions, left_out, combo_of, week_start)

        # Include combinations from frame even if no submissions. Without a
        # frame there is nothing to add: the observed combinations are the
        # whole story, and a row for a combination nobody planned would be
        # invented.
        frame_combos: dict[tuple[str, ...], int]
        if mode == SAMPLING_MODE_UPLOADED:
            frame_combos = targets_by_combo
        elif mode == SAMPLING_MODE_BY_VARIABLE:
            # One sampling column, so a "combination" is a single value.
            frame_combos = {(value,): target for value, target in targets_by_value.items()}
        else:
            frame_combos = {}
        all_combo_keys = set(combo_counts) | set(frame_combos) | set(combo_extras)

        # Build detailed progress entries
        for combo_key in sorted(all_combo_keys):
            conducted = combo_counts.get(combo_key, 0)
            target = frame_combos.get(combo_key) if frame_combos else None

            # Get the values dict for this combination
            # `targets_combo_values` is built from an uploaded frame. In
            # by_variable mode the combination is a single choice value, so it
            # maps back to the one sampling column directly -- without this a
            # value that has a target but no submissions yet would render as
            # "Unknown" rather than by its own name.
            by_variable_values = (
                {sampling_variable: combo_key[0]}
                if mode == SAMPLING_MODE_BY_VARIABLE and sampling_variable and combo_key
                else None
            )
            values_dict = (
                combo_values_map.get(combo_key)
                or targets_combo_values.get(combo_key)
                or by_variable_values
                or dict.fromkeys(sampling_cols, "Unknown")
            )

            detailed.append(
                DetailedProgress(
                    values=values_dict,
                    conducted=conducted,
                    target=target,
                    progress=_percentage(conducted, target),
                    **combo_extras.get(combo_key, {}),
                )
            )

    per_day = Counter(
        sub._submission_time.date() for sub in submissions if sub._submission_time is not None
    )
    return ProgressData(
        mode=mode,
        overall=overall,
        byColumn=by_column,
        detailed=detailed,
        samplingColumns=sampling_cols,
        not_approved=len(left_out),
        daily=[
            ProgressDay(day=day.isoformat(), counted=per_day[day], toward=toward_by_day[day])
            for day in sorted(per_day)
        ],
        planned_end=_planned_end(config),
        today=today.isoformat(),
    )


def performance_unavailable(config: dict[str, Any] | None) -> PerformanceData:
    """
    No enumerator configured: an empty result carrying the reason, rather than
    every submission bucketed under a phantom "Unknown" enumerator that reads
    as real data.
    """
    return PerformanceData(
        unavailable=[
            UnavailableCapability(**item)
            for item in unavailable_capabilities(config)
            if item["capability"] == CAPABILITY_ENUMERATOR_PERFORMANCE
        ],
    )


def compute_performance(
    submissions: list[SubmissionCurrent], config: dict[str, Any]
) -> PerformanceData:
    """
    The named counts and measurements per enumerator, for submissions with no
    enumerator recorded, and for the whole team (services/metrics.py). The
    team is every submission, so its figures are Data quality's exactly.
    """
    enumerator_field = get_enumerator_field(config)

    by_enumerator: dict[str, list[SubmissionCurrent]] = defaultdict(list)
    no_enumerator: list[SubmissionCurrent] = []
    for sub in submissions:
        enum_id = answer_text(sub.submission_data, enumerator_field) if enumerator_field else None
        if enum_id is None:
            # Not an enumerator called "Unknown": that would join the
            # enumerator count and the rankings as if it were someone.
            no_enumerator.append(sub)
            continue
        by_enumerator[enum_id].append(sub)

    checks = built_in_checks(config)
    return PerformanceData(
        team=summarise(submissions, config),
        enumerators=[
            EnumeratorSummary(
                id=enum_id,
                durations=[round(m, 1) for m in durations(subs, config)[0]],
                **summarise(subs, config).model_dump(),
            )
            for enum_id, subs in sorted(by_enumerator.items())
        ],
        no_enumerator=summarise(no_enumerator, config) if no_enumerator else None,
        checks_on=[key for key, on in checks if on],
        checks_off=[key for key, on in checks if not on],
    )
