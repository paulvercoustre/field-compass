"""
A number question's answers as bars, with the outlier limits among them, for the
settings page. Worked out here, places included, so the page only draws it.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from etl.hfc_engine import signed_log1p, signed_log1p_inverse
from services.questions import nice_step

# At most: a plain scale takes round bars, so mostly fewer.
BARS = 40
LOG_BARS = 30
TICKS = 4
# A limit further from the answers than this many times their range is left
# out: shown, it would squeeze them into a corner.
LIMIT_REACH = 1.5
# The same for a flagged answer, against the range with the limits in it.
FLAGGED_REACH = 1.0


def _round_values(lo: float, hi: float, multiples: tuple[int, ...]) -> list[float]:
    """0 and the multiples of powers of ten from lo to hi, either side of 0."""
    top = max(abs(lo), abs(hi), 1.0)
    sizes = [
        float(m * 10**power) for power in range(math.floor(math.log10(top)) + 1) for m in multiples
    ]
    values = sorted({0.0, *sizes, *(-size for size in sizes)})
    return [v for v in values if lo <= v <= hi]


def _ticks(lo: float, hi: float, log: bool, whole: bool) -> list[float]:
    """A few round answers from lo to hi, to label the axis with."""
    if log:
        for multiples in ((1,), (1, 2, 5)):
            values = _round_values(lo, hi, multiples)
            if len(values) >= 2:
                return values[:: math.ceil(len(values) / (TICKS + 1))]
    step = nice_step((hi - lo) / TICKS)
    if whole:
        step = float(math.ceil(step))
    first = math.ceil(lo / step)
    return [n * step for n in range(first, math.floor(hi / step) + 1)]


def answer_chart(
    answers: list[tuple[float, bool]], lower: float | None, upper: float | None, *, log: bool
) -> dict[str, Any] | None:
    """
    ``answers``: each answer, and whether it is flagged. On a plain scale the
    flagged ones far past the limits are counted apart, so that one
    950,000 doesn't flatten every other bar; on a log scale all are drawn.
    Places (``lower``, ``upper``, ticks' ``at``) are shares of the width.
    """
    if not answers:
        return None
    scale: Callable[[float], float] = signed_log1p if log else float
    unscale: Callable[[float], float] = signed_log1p_inverse if log else float
    whole = all(value.is_integer() for value, _ in answers)
    placed = [(scale(value), flagged) for value, flagged in answers]
    drawn = [x for x, flagged in placed if log or not flagged] or [x for x, _ in placed]
    lo, hi = min(drawn), max(drawn)
    reach = LIMIT_REACH * ((hi - lo) or 1.0)
    if lower is not None and scale(lower) >= lo - reach:
        lo = min(lo, scale(lower))
    if upper is not None and scale(upper) <= hi + reach:
        hi = max(hi, scale(upper))
    reach = FLAGGED_REACH * ((hi - lo) or 1.0)
    near = [x for x, _ in placed if lo - reach <= x <= hi + reach]
    lo, hi = min(lo, *near), max(hi, *near)

    if log:
        # Room outside a limit at the edge; a plain scale has it from its round bars.
        margin = 0.03 * ((hi - lo) or 1.0)
        lo -= margin if lower is not None and scale(lower) == lo else 0
        hi += margin if upper is not None and scale(upper) == hi else 0
        width = ((hi - lo) or 1.0) / LOG_BARS
        start = lo
    else:
        width = nice_step((hi - lo) / BARS)
        if whole:
            # Bars of 2.5 would hold two whole numbers and three in turn.
            width = 5.0 if width == 2.5 else max(1.0, width)
        # A bar per whole number has it in its middle.
        start = lo - 0.5 if whole and width == 1 else math.floor(lo / width) * width
    count = min(BARS + 2, int((hi - start) / width + 1e-9) + 1)
    if log:
        count = LOG_BARS
    end = start + count * width

    counts, flagged_counts = [0] * count, [0] * count
    below: list[float] = []
    above: list[float] = []
    for (value, flagged), (x, _) in zip(answers, placed, strict=True):
        if x < start:
            below.append(value)
        elif x > end:
            above.append(value)
        else:
            index = min(count - 1, int((x - start) / width))
            counts[index] += 1
            flagged_counts[index] += flagged

    def place(value: float | None) -> float | None:
        if value is None or not start <= scale(value) <= end:
            return None
        return (scale(value) - start) / (end - start)

    def bar(index: int) -> dict[str, float]:
        first, last = (unscale(start + n * width) for n in (index, index + 1))
        if whole:
            first, last = math.ceil(round(first, 6)), math.ceil(round(last, 6)) - 1
            last = max(first, last)
        return {
            "from": first,
            "to": last,
            "count": counts[index],
            "flagged": flagged_counts[index],
        }

    return {
        "bars": [bar(index) for index in range(count)],
        "lower": place(lower),
        "upper": place(upper),
        "ticks": [
            {"at": place(value), "value": value}
            for value in _ticks(unscale(start), unscale(end), log, whole)
            if place(value) is not None
        ],
        # The answers not drawn, too far from the rest.
        "below": {"count": len(below), "furthest": min(below)} if below else None,
        "above": {"count": len(above), "furthest": max(above)} if above else None,
    }
