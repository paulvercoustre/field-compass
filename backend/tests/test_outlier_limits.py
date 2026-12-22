"""Automatic outlier limits (etl/hfc_engine.py), and the settings page's view of them."""

import math
from datetime import datetime, timedelta
from random import Random
from statistics import NormalDist
from uuid import uuid4

import pytest

from database.models import SubmissionCurrent, SurveyConfig
from etl.hfc_engine import HFCEngine, automatic_outlier_limits
from services import outlier_limits
from services.survey_config import QualityChecks, outlier_method_to_turn_on

AGES = [20 + n % 40 for n in range(200)]
# Around 150,000, a few percent of them over a million: a long tail.
# In a mixed order, as answers come in.
INCOMES = [
    round(150_000 * math.exp(NormalDist(0, 1.2).inv_cdf((n + 0.5) / 200))) for n in range(200)
]
Random(0).shuffle(INCOMES)


def _store(db, answers, quality_checks, rejected=()):
    survey = SurveyConfig(
        survey_id=uuid4(),
        survey_name="Limits",
        kobo_asset_id=f"asset-{uuid4()}",
        config_data={
            "special_values": {"dk_value": [-99]},
            "quality_checks": quality_checks,
        },
    )
    db.add(survey)
    db.commit()
    for n, data in enumerate([*answers, *rejected]):
        db.add(
            SubmissionCurrent(
                _id=n + 1,
                _uuid=f"{survey.survey_id}-{n}",
                survey_id=survey.survey_id,
                end=datetime(2026, 12, 1),
                _submission_time=datetime(2026, 12, 1) + timedelta(minutes=n),
                submission_data=data,
                kobo_validation_status="Not Approved" if n >= len(answers) else None,
            )
        )
    db.commit()
    return survey


def _on(*questions, method="auto", **more):
    return {
        "flag_outliers": True,
        "outlier_variables": list(questions),
        "outlier_method": method,
        **more,
    }


class TestAutomaticLimits:
    def test_even_answers_keep_iqr_times_three(self):
        limits = automatic_outlier_limits([float(a) for a in AGES])
        assert limits is not None
        assert not limits.long_tailed
        assert (limits.lower, limits.upper) == (30 - 60, 50 + 60)

    def test_a_long_tail_is_measured_on_a_log_scale(self):
        limits = automatic_outlier_limits([float(i) for i in INCOMES])
        assert limits is not None
        assert limits.long_tailed
        assert not any(limits.flags(i) for i in INCOMES)
        assert limits.flags(max(INCOMES) * 100)
        assert limits.flags(15)
        assert not limits.flags(0)

    def test_a_few_mistakes_do_not_make_a_long_tail(self):
        values = [float(a) for a in AGES] + [3645.0] * 6  # 2.9%
        limits = automatic_outlier_limits(values)
        assert limits is not None
        assert not limits.long_tailed
        assert limits.flags(3645)

    def test_a_long_tail_found_once_is_kept(self):
        # A tail in the first answers, and then hundreds of ordinary ones.
        first = [float(a) for a in AGES[:26]] + [400.0] * 4
        later = [float(a) for a in AGES * 5]
        assert automatic_outlier_limits(first).long_tailed
        for count in range(30, 1000, 45):
            assert automatic_outlier_limits((first + later)[:count]).long_tailed
        # In the other order, there never was one.
        assert not automatic_outlier_limits(later + first).long_tailed

    def test_the_kind_of_limits_changes_at_most_once(self):
        random = Random(1)
        for _ in range(20):
            values = [math.exp(random.gauss(11, 1)) for _ in range(500)]
            kinds = [automatic_outlier_limits(values[:n]).long_tailed for n in range(30, 501, 10)]
            assert kinds == sorted(kinds)

    def test_one_answer_is_not_a_tail(self):
        assert not automatic_outlier_limits([*map(float, AGES[:29]), 3645.0]).long_tailed

    def test_answers_under_zero_stay_off_the_log_scale(self):
        limits = automatic_outlier_limits([-5.0, *map(float, INCOMES)])
        assert limits is not None
        assert not limits.long_tailed

    @pytest.mark.parametrize("values", [[], [3.0] * 50, [1.0] * 40 + [9.0] * 5])
    def test_no_limits_without_variation(self, values):
        assert automatic_outlier_limits(values) is None


def test_the_check_flags_outside_the_automatic_limits(test_db):
    survey = _store(
        test_db,
        [{"age": a, "income": i} for a, i in zip(AGES, INCOMES, strict=True)],
        _on("age", "income", outlier_log_transform_variables=["age"]),
    )
    engine = HFCEngine(test_db, survey)
    engine.precompute_outlier_statistics()

    def flags(**answers):
        return {i.check: i for i in engine.run_checks(answers, "x")}

    assert flags(age=35, income=0) == {}
    assert flags(age=35, income=-99) == {}
    found = flags(age=3645, income=90_000_000)
    assert set(found) == {"outlier_age", "outlier_income"}
    # The log transform list is for the other methods.
    assert found["outlier_age"].metadata["bounds"] == {"lower_bound": -30, "upper_bound": 110}
    assert found["outlier_income"].metadata["method"] == "auto"
    assert found["outlier_income"].metadata["long_tailed"] is True


class TestPreview:
    def _preview(self, db, survey, *questions, **settings):
        found = outlier_limits.preview(db, survey, _on(*questions, **settings))
        return {q["name"]: q for q in found["questions"]}

    def test_limits_and_counts_without_saving(self, test_db):
        answers = [{"age": a, "income": i} for a, i in zip(AGES, INCOMES, strict=True)]
        answers += [{"age": 900, "income": 0}, {"age": 30, "income": 15}]
        survey = _store(test_db, answers, {})
        found = self._preview(test_db, survey, "age", "income")

        # Under zero is no limit for ages.
        assert (found["age"]["lower"], found["age"]["flagged"]) == (None, 1)
        assert found["age"]["zero_allowed"] is False
        assert found["income"]["lower"] > 15
        assert found["income"]["early"] is False
        assert (found["income"]["flagged"], found["income"]["zero_allowed"]) == (1, True)
        assert survey.config_data["quality_checks"] == {}

    def test_charts_of_the_answers_on_both_scales(self, test_db):
        answers = [{"age": a, "income": i} for a, i in zip(AGES, INCOMES, strict=True)]
        answers += [{"age": 900, "income": -99}]
        survey = _store(test_db, answers, {})
        found = self._preview(test_db, survey, "age", "income")
        assert found["age"]["chart"]["above"] == {"count": 1, "furthest": 900}
        assert (found["age"]["log_scale"], found["income"]["log_scale"]) == (False, True)
        # A "don't know" code is not an answer.
        assert sum(b["count"] for b in found["income"]["log_chart"]["bars"]) == 200
        found = self._preview(
            test_db, survey, "age", method="iqr", outlier_log_transform_variables=["age"]
        )
        assert found["age"]["log_scale"] is True

    def test_how_many_submissions_in_all_and_early_limits(self, test_db):
        answers = [{"age": a, "size": a} for a in AGES[:50]] + [{"age": 900, "size": 900}]
        survey = _store(test_db, answers, {})
        found = outlier_limits.preview(test_db, survey, _on("age", "size"))
        # One submission, flagged on both questions.
        assert (found["submissions_flagged"], found["submissions"]) == (1, 51)
        assert all(q["early"] for q in found["questions"])

    def test_the_other_methods_as_they_run(self, test_db):
        survey = _store(test_db, [{"age": a} for a in AGES], {})
        found = self._preview(test_db, survey, "age", method="iqr", outlier_threshold=0.1)
        assert (found["age"]["lower"], found["age"]["upper"]) == (28, 52)
        assert found["age"]["flagged"] == sum(a < 28 or a > 52 for a in AGES)

    def test_says_why_there_are_no_limits(self, test_db):
        answers = [{"rooms": 2, **({"rare": n} if n < 10 else {})} for n in range(50)]
        survey = _store(test_db, answers, {})
        for method in ("auto", "iqr", "mad", "zscore"):
            found = self._preview(test_db, survey, "rooms", "rare", "gone", method=method)
            assert {name: q["no_limits"] for name, q in found.items()} == {
                "rooms": "same_answers",
                "rare": "few_answers",
                "gone": "few_answers",
            }

    def test_rejected_submissions_do_not_draw_the_limits(self, test_db):
        rejected = [{"age": 900}] * 100
        survey = _store(test_db, [{"age": a} for a in AGES], {}, rejected=rejected)
        found = self._preview(test_db, survey, "age")
        assert (found["age"]["upper"], found["age"]["flagged"]) == (110, 100)


@pytest.mark.parametrize(
    ("stored", "method"),
    [
        ({}, "auto"),
        ({"outlier_threshold": 3}, "auto"),
        ({"outlier_threshold": 4}, "iqr"),
        ({"outlier_method": "mad"}, "mad"),
        ({"outlier_log_transform_variables": ["income"]}, "iqr"),
        ({"flag_outliers": True}, "iqr"),
    ],
)
def test_the_method_a_check_turned_on_starts_from(stored, method):
    assert outlier_method_to_turn_on(QualityChecks(**stored)) == method
