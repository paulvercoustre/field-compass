"""
A test copy of a survey, made from an assistant: the app's own
(services/test_copies.py), with the same limits and the same AI allowance. What
comes back is the copy's name and link; its simulated submissions are then read
with the other tools, like any survey's.
"""

from __future__ import annotations

from typing import Annotated, Any

from limits import parse
from pydantic import Field

from mcp_server.review_tools import _app_errors
from mcp_server.setup_tools import _survey_page
from mcp_server.tools import SurveyId, _caller, _session, _submission_counts, _survey
from routers.pretest import copy_for_testing

# As in the app: each one can have the AI write its respondents.
_COPIES = parse("20/hour")


def make_test_copy(
    survey_id: SurveyId,
    with_ai: Annotated[
        bool,
        Field(
            description="Have Field Compass's AI write the respondents and their open answers: more realistic, takes up to two minutes and uses one of the user's monthly AI requests, or the survey's own AI provider. False fills the form in by rules, at no cost"
        ),
    ] = True,
) -> dict[str, Any]:
    """Make a test copy of a survey before fieldwork: its form, settings and checks, filled with simulated interviews, to see how the survey will look with data in it. It is a survey of its own, owned by the user: the real one is left as it is, and nothing is sent to Kobo. Each call makes a new copy, so make one only when the user asks for it."""
    with _session() as db:
        user = _caller(db, _COPIES)
        survey = _survey(db, user, survey_id, "editor")
        with _app_errors():
            made = copy_for_testing(db, survey, user, with_ai=with_ai)
        counts, _ = _submission_counts(db, [made.survey_id])
        return {
            "survey_id": str(made.survey_id),
            "name": made.survey_name,
            "copy_of": survey.survey_name,
            "submissions": counts.get(made.survey_id, 0),
            "note": "Simulated interviews, not real answers. Its checks run in a few seconds; "
            "then the other tools read it like any survey. The user can delete it in its settings.",
            "link": _survey_page(made.survey_id),
        }
