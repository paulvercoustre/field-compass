"""The outlier settings' charts (services/answer_chart.py)."""

import pytest

from services.answer_chart import answer_chart


def _chart(values, flagged=(), lower=None, upper=None, log=False):
    answers = [(float(v), False) for v in values] + [(float(v), True) for v in flagged]
    chart = answer_chart(answers, lower, upper, log=log)
    drawn = sum(b["count"] for b in chart["bars"])
    apart = sum(side["count"] for side in (chart["below"], chart["above"]) if side)
    assert drawn + apart == len(answers)
    return chart


def test_ages_with_their_limit_and_a_typo_apart():
    chart = _chart([20 + n % 40 for n in range(200)], [3645], upper=110)
    assert chart["above"] == {"count": 1, "furthest": 3645}
    assert chart["below"] is None
    # The limit is drawn, past the last answer.
    assert 0.9 < chart["upper"] < 1
    assert [t["value"] for t in chart["ticks"]] == [25, 50, 75, 100]
    first = chart["bars"][0]
    assert (first["from"], first["to"]) == (20, 24)


def test_a_log_scale_draws_every_answer():
    chart = _chart([0, 90, 150, 400, 900, 2000], [1, 950_000], lower=10, upper=20_000, log=True)
    assert chart["above"] is chart["below"] is None
    assert 0 < chart["lower"] < chart["upper"] < 1
    assert [t["value"] for t in chart["ticks"]] == [0, 10, 1000, 100_000]
    assert sum(b["flagged"] for b in chart["bars"]) == 2


def test_a_bar_per_whole_number_over_a_small_range():
    chart = _chart([1, 2, 2, 3, 5], upper=8)
    assert [(b["from"], b["to"], b["count"]) for b in chart["bars"]][:3] == [
        (1, 1, 1),
        (2, 2, 2),
        (3, 3, 1),
    ]


def test_a_flagged_answer_near_the_limit_is_drawn():
    chart = _chart(range(2, 10), [24], upper=16)
    assert chart["above"] is None
    assert chart["bars"][-1]["flagged"] == 1


def test_a_limit_far_from_the_answers_is_left_out():
    assert _chart(range(100), upper=1_000_000)["upper"] is None


@pytest.mark.parametrize("log", [False, True])
@pytest.mark.parametrize(
    "values",
    [[7], [0], [0.3] * 5, [-50, -3, 0, 4, 900], [1e15, 2e15 + 1], [0.001, 0.002, 0.0035], [61, 78]],
)
def test_any_answers_make_a_chart(values, log):
    chart = _chart(values, log=log)
    assert 1 <= len(chart["bars"]) <= 42
    assert len(chart["ticks"]) <= 8
    assert all(0 <= t["at"] <= 1 for t in chart["ticks"])


def test_no_answers_no_chart():
    assert answer_chart([], None, None, log=False) is None
