"""
Which question is likely the enumerator ID, the interview date, the start and
end times, and consent: the one guess the survey screens and an assistant's
new survey share (services/identifier_suggestions.py).
"""

import pytest

from services.identifier_suggestions import suggest


def _rows(*questions):
    return [{"type": kind, "name": name} for kind, name in questions]


@pytest.mark.parametrize(
    ("questions", "suggested", "filled"),
    [
        ([("select_one enums", "enumerator_id")], ["enumerator_id"], "enumerator_id"),
        # Several usual names: all offered, in the usual order, none filled in.
        (
            [("text", "enum_name"), ("select_one enums", "enumerator_id")],
            ["enumerator_id", "enum_name"],
            None,
        ),
        # Exact names only: a name that merely starts like one is not offered.
        ([("text", "enumerator_id_check")], [], None),
        # Only questions the pickers list: a note is not an enumerator.
        ([("note", "enumerator")], [], None),
        ([], [], None),
    ],
)
def test_one_usual_name_is_filled_in_and_several_are_offered(questions, suggested, filled):
    found = suggest(_rows(*questions))["enumerator"]
    assert found == {"suggested": suggested, "filled": filled}


def test_metadata_and_every_identifier():
    found = suggest(
        _rows(
            ("start", "start"),
            ("end", "end"),
            ("today", "today"),
            ("select_one yn", "consent"),
            ("select_one yn", "informed_consent"),
            # A group's closing row is not the end time.
            ("end_group", "end_time"),
        )
    )
    assert {field: value["filled"] for field, value in found.items()} == {
        "enumerator": None,
        "consent": None,
        "date_interview": "today",
        "start_time": "start",
        "end_time": "end",
    }
    assert found["consent"]["suggested"] == ["consent", "informed_consent"]


def test_rows_that_are_not_questions_are_skipped():
    assert suggest([None, "text", {"type": "text"}, {"name": "today"}])["date_interview"] == {
        "suggested": [],
        "filled": None,
    }
