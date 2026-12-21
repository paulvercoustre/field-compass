"""
Data quality by question (services/questions.py): how often each question was
asked, answered "don't know" or "Other", flagged and corrected, and which to
look at first.
"""

from datetime import UTC, datetime
from uuid import uuid4

from database.models import SubmissionCurrent, SubmissionHistory, SurveyConfig
from services.questions import by_question

KOBO_TOOL = {
    "survey": [
        {"type": "select_one yesno", "name": "consent", "label": "Consent?"},
        {
            "type": "begin_group",
            "name": "hh",
            "label": "Household",
            "relevant": "${consent} = 'yes'",
        },
        {"type": "integer", "name": "hh_size", "label": "Household size"},
        {"type": "select_one water", "name": "water", "label": "Water source"},
        {
            "type": "text",
            "name": "water_other",
            "label": "Other source",
            "relevant": "${water} = 'other'",
        },
        {"type": "select_one yesno_dk", "name": "remit", "label": "Remittances?"},
        {
            "type": "integer",
            "name": "remit_months",
            "label": "Months",
            "relevant": "${remit} = 'yes'",
        },
        # `maybe` is not on the yesno_dk list: Form check says it can never be shown.
        {
            "type": "integer",
            "name": "school_fees",
            "label": "Fees",
            "relevant": "${remit} = 'maybe'",
        },
        {"type": "end_group", "name": "hh"},
    ],
    "choices": [
        {"list_name": "yesno", "name": "yes", "label": "Yes"},
        {"list_name": "yesno", "name": "no", "label": "No"},
        {"list_name": "yesno_dk", "name": "yes", "label": "Yes"},
        {"list_name": "yesno_dk", "name": "no", "label": "No"},
        {"list_name": "yesno_dk", "name": "dk", "label": "Don't know"},
        {"list_name": "water", "name": "piped", "label": "Piped"},
        {"list_name": "water", "name": "well", "label": "Well"},
        {"list_name": "water", "name": "other", "label": "Other"},
    ],
}

CONFIG = {
    "kobo_tool": KOBO_TOOL,
    "core_identifiers": {"uuid": "_uuid", "enumerator": "enum"},
    "special_values": {"dk_value": -99, "dk_string_value": "dk"},
}


def _sub(_id, enum, answers, issues=()):
    return SubmissionCurrent(
        _id=_id,
        submission_data={"enum": enum, **answers},
        data_quality_issues=list(issues),
    )


def _subs():
    household = [
        (
            "e1",
            {
                "hh/hh_size": "5",
                "hh/water": "other",
                "hh/water_other": "tanker truck",
                "hh/remit": "dk",
            },
        ),
        (
            "e1",
            {
                "hh/hh_size": "-99",
                "hh/water": "other",
                "hh/water_other": "Tanker truck ",
                "hh/remit": "no",
            },
        ),
        ("e2", {"hh/hh_size": "4", "hh/water": "piped", "hh/remit": "yes", "hh/remit_months": "3"}),
        (
            "e2",
            {"hh/hh_size": "6", "hh/water": "other", "hh/water_other": "river", "hh/remit": "dk"},
        ),
        ("e3", {"hh/hh_size": "3", "hh/water": "well", "hh/remit": "no"}),
    ]
    subs = [
        _sub(i + 1, enum, {"consent": "yes", **answers})
        for i, (enum, answers) in enumerate(household)
    ]
    # Six more who declined: the household group was never shown to them.
    subs += [_sub(10 + i, "e3", {"consent": "no"}) for i in range(6)]
    subs[0].data_quality_issues = [{"check": "outlier_hh_size", "field": "hh/hh_size"}]
    subs[1].data_quality_issues = [{"check": "dk_percentage_high", "field": "submission"}]
    return subs


def _history():
    return [
        SubmissionHistory(
            kobo_id=kobo_id,
            timestamp=datetime(2026, 10, day, tzinfo=UTC),
            deprecated_uuid=str(uuid4()),
            data_delta=[
                {"op": "replace", "path": "/hh~1hh_size", "old": "50", "value": "5"},
                {"op": "replace", "path": "/_validation_status", "old": {}, "value": {}},
            ],
        )
        for kobo_id, day in ((1, 2), (3, 3), (4, 4))
    ]


def _rows():
    survey = SurveyConfig(survey_id=uuid4(), config_data=CONFIG)
    response = by_question(_subs(), survey, _history())
    return response, {row.name: row for row in response.questions}


def test_asked_from_the_question_s_condition_and_its_group_s():
    response, rows = _rows()
    assert response.submissions == 11
    assert (rows["consent"].asked, rows["consent"].condition) == (11, None)
    assert (rows["hh_size"].asked, rows["hh_size"].condition) == (5, "consent = 'yes'")
    assert rows["remit_months"].condition == "consent = 'yes' and remit = 'yes'"
    assert rows["hh_size"].group == "Household"
    # 1 of 11: under a condition, and rarely asked.
    assert rows["remit_months"].asked == 1
    assert "rarely_asked" in rows["remit_months"].attention


def test_dont_know_out_of_answers_and_who_records_it():
    _, rows = _rows()
    size = rows["hh_size"]
    assert (size.answered, size.dk, size.dk_enumerators, size.answer_enumerators) == (5, 1, 1, 3)
    assert "many_dk" in size.attention
    assert [(e.id, e.dk, e.answers) for e in size.dk_by_enumerator] == [
        ("e1", 1, 2),
        ("e2", 0, 2),
        ("e3", 0, 1),
    ]
    # Don't-know answers are left out of the numbers.
    assert size.numbers is not None and size.numbers.median == 4.5
    # A choice question allows don't-know only when its list has the option.
    assert (rows["remit"].dk_allowed, rows["remit"].dk) == (True, 2)
    assert rows["water"].dk_allowed is False


def test_a_typed_dont_know_counts_in_text_questions():
    config = {
        **CONFIG,
        "special_values": {"dk_value": [], "dk_string_value": [], "dk_text_values": ["River"]},
    }
    survey = SurveyConfig(survey_id=uuid4(), config_data=config)
    rows = {row.name: row for row in by_question(_subs(), survey, _history()).questions}
    assert (rows["water_other"].dk_allowed, rows["water_other"].dk) == (True, 1)
    # Nothing set means don't know in the other questions.
    assert rows["hh_size"].dk_allowed is False


def test_other_and_the_question_that_specifies_it():
    _, rows = _rows()
    water = rows["water"]
    assert water.other == 3 and "often_other" in water.attention
    assert rows["remit"].other is None
    # Asked when "Other" is chosen: covered by water's "Other" share.
    assert rows["water_other"].specifies == "water"
    assert rows["remit_months"].specifies is None


def test_a_specify_question_is_found_by_its_name_without_a_condition():
    tool = {
        **KOBO_TOOL,
        "survey": [
            {"type": "select_one water", "name": "water", "label": "Water source"},
            {"type": "text", "name": "water_specify", "label": "Which?"},
            {"type": "text", "name": "remit_other", "label": "Not a choice question's"},
            {
                "type": "text",
                "name": "why_no",
                "label": "Why not?",
                "relevant": "${water} = 'piped'",
            },
        ],
    }
    survey = SurveyConfig(survey_id=uuid4(), config_data={**CONFIG, "kobo_tool": tool})
    rows = {row.name: row for row in by_question(_subs(), survey, []).questions}
    assert rows["water_specify"].specifies == "water"
    assert rows["remit_other"].specifies is None
    assert rows["why_no"].specifies is None


def test_findings_corrections_and_form_check():
    response, rows = _rows()
    size = rows["hh_size"]
    # The submission-wide finding belongs to no question.
    assert (size.flagged, size.flagged_by) == (1, {"outlier_hh_size": 1})
    assert size.corrected == 3 and "often_corrected" in size.attention
    assert (
        size.corrections[0].submission_id,
        size.corrections[0].old,
        size.corrections[0].new,
    ) == (
        4,
        "50",
        "5",
    )
    fees = rows["school_fees"]
    assert "unreachable_question" in [f.check_id for f in fees.form_findings]
    assert fees.attention == ["never_shown"]
    assert response.form_findings >= 1


def test_a_finding_by_its_answer_key_belongs_to_the_stored_form_s_question():
    """A stored form keeps the group apart: `hh_size`, not `hh/hh_size`."""
    stored = {
        "survey": [
            {"type": "integer", "name": "hh_size", "label": "Household size", "group_path": "hh"}
        ],
        "choices": [],
    }
    survey = SurveyConfig(survey_id=uuid4(), config_data={**CONFIG, "kobo_tool": stored})
    row = by_question(_subs(), survey, []).questions[0]
    assert (row.flagged, row.flagged_by) == (1, {"outlier_hh_size": 1})


def test_answers_prove_form_check_wrong():
    subs = _subs()
    subs[0].submission_data["hh/school_fees"] = "100"
    response = by_question(subs, SurveyConfig(survey_id=uuid4(), config_data=CONFIG), [])
    fees = next(row for row in response.questions if row.name == "school_fees")
    assert fees.form_findings and "never_shown" not in fees.attention


def test_the_ones_to_look_at_first_come_first():
    """By the share of don't-know or flagged answers, then the rest."""
    response, _ = _rows()
    order = [row.name for row in response.questions]
    # hh_size: 1 don't-know and 1 flagged of 5; remit: 2 don't-know of 5.
    assert order[:2] == ["hh_size", "remit"]
    # Often "Other" or never shown, but nothing don't-know or flagged: after them.
    assert order.index("water") > order.index("remit")
    assert response.questions[-1].attention == []


def test_no_form_stored():
    survey = SurveyConfig(survey_id=uuid4(), config_data={})
    response = by_question(_subs(), survey, [])
    assert response.form_missing and response.questions == []


def test_a_stored_form_s_labels_and_groups():
    """Stored rows carry their group's label, in each language; English by default."""
    stored = {
        "survey": [
            {
                "type": "integer",
                "name": "hh_size",
                "group_path": "hh",
                "label::French (fr)": "Taille du ménage",
                "label::English (en)": "Household size",
                "group_label::French (fr)": "Ménage",
                "group_label::English (en)": "Household",
            }
        ],
        "choices": [],
    }
    survey = SurveyConfig(survey_id=uuid4(), config_data={**CONFIG, "kobo_tool": stored})
    row = by_question(_subs(), survey, []).questions[0]
    assert (row.label, row.group) == ("Household size", "Household")


def test_labels_follow_the_language_chosen_in_settings():
    """The language saved in Settings › Form; until then English, else the form's first."""
    from linter.models import survey_label_column, survey_label_language

    assert survey_label_language(
        {"kobo_tool": {"label_column_survey": "label::French (fr)"}}, []
    ) == ("French (fr)")
    assert survey_label_language({}, ["French (fr)", "English (en)"]) == "English (en)"
    assert survey_label_language({}, ["French (fr)", "Dari (prs)"]) == "French (fr)"
    assert survey_label_language({}, []) is None
    # The same choice as a sheet column, for code reading the stored rows.
    fr_dari = {"survey": [{"label::French (fr)": "A", "label::Dari (prs)": "B"}]}
    assert survey_label_column({"kobo_tool": fr_dari}) == "label::French (fr)"
    assert survey_label_column({}) == "label::English (en)"

    row = {
        "type": "integer",
        "name": "hh_size",
        "label::French (fr)": "Taille du ménage",
        "label::English (en)": "Household size",
    }
    tool = {"survey": [row], "choices": [], "label_column_survey": "label::French (fr)"}
    survey = SurveyConfig(survey_id=uuid4(), config_data={**CONFIG, "kobo_tool": tool})
    assert by_question(_subs(), survey, []).questions[0].label == "Taille du ménage"


def test_every_option_is_counted_with_don_t_know_and_other_marked():
    _, rows = _rows()
    assert [(c.name, c.count, c.kind) for c in rows["water"].choices] == [
        ("piped", 1, None),
        ("well", 1, None),
        ("other", 3, "other"),
    ]
    assert [(c.name, c.count, c.kind) for c in rows["remit"].choices] == [
        ("yes", 1, None),
        ("no", 2, None),
        ("dk", 2, "dk"),
    ]
    # Even spread is 1; these lean on one or two options.
    assert (rows["remit"].variety, rows["water"].variety) == (0.96, 0.86)
    assert rows["hh_size"].variety is None


def test_numbers_as_a_histogram_with_the_far_ones_apart():
    from services.questions import _histogram

    _, rows = _rows()
    size = rows["hh_size"].histogram
    # Don't-know (-99) is no number: one bar per household size, 3 to 6.
    assert size is not None
    assert (size.start, size.width, size.counts, size.below, size.above) == (
        3,
        1,
        [1, 1, 1, 1],
        0,
        0,
    )

    values = [float(v) for v in range(1000, 21000, 1000)] + [950000.0]
    income = _histogram([(v, i) for i, v in enumerate(values)], True, {0, 20})
    assert income is not None and income.above == 1 and sum(income.counts) == 20
    assert income.width == 2000 and len(income.counts) <= 13
    # Flagged outliers drawn are counted in their bar; 950,000 is not drawn.
    assert sum(income.outliers) == 1 and income.outliers[0] == 1


def _numbers_survey(**checks):
    tool = {
        "survey": [{"type": "decimal", "name": "income", "label": "Income"}],
        "choices": [],
    }
    config = {**CONFIG, "kobo_tool": tool, "quality_checks": checks}
    values = [10, 10, 11, 11, 11, 12, 12, 12, 13, 17, 400]
    subs = [_sub(i + 1, "e1", {"income": str(v)}) for i, v in enumerate(values)]
    return subs, SurveyConfig(survey_id=uuid4(), config_data=config)


def test_outliers_are_the_outlier_check_s_flags_only():
    subs, survey = _numbers_survey()
    row = by_question(subs, survey, []).questions[0]
    # The check is off for it: nothing worked out here, just the way to turn it on.
    assert row.outlier_check is False and row.flagged == 0
    assert row.histogram is not None and sum(row.histogram.outliers) == 0

    subs, survey = _numbers_survey(flag_outliers=True, outlier_variables=["income"])
    subs[9].data_quality_issues = [{"check": "outlier_income", "field": "income"}]
    row = by_question(subs, survey, []).questions[0]
    assert row.outlier_check is True
    assert (row.flagged, row.flagged_by) == (1, {"outlier_income": 1})
    # 17 is drawn, flagged; 400 is too far out to share the scale.
    assert row.histogram is not None and sum(row.histogram.outliers) == 1
    assert row.histogram.above == 1


def test_flags_and_asked_over_the_last_14_days():
    subs = _subs()
    for sub, day in zip(subs[:5], (1, 1, 2, 2, 2), strict=True):
        sub._submission_time = datetime(2026, 10, day, 9, tzinfo=UTC)
    response = by_question(subs, SurveyConfig(survey_id=uuid4(), config_data=CONFIG), [])
    size = next(row for row in response.questions if row.name == "hh_size")
    assert (size.asked_days[-2:], size.flagged_days[-2:]) == ([2, 3], [1, 0])
    assert len(size.asked_days) == 14


def _timed_survey():
    """Seconds on each question from audit logs; the fcs group is one field-list screen."""
    tool = {
        "survey": [
            {
                "type": "select_one yesno",
                "name": "consent",
                "label": "Did you explain the purpose and get consent?",
            },
            {
                "type": "integer",
                "name": "income",
                "label": "Total household income last month",
                "group_path": "hh",
            },
            {"type": "integer", "name": "rooms", "label": "Rooms"},
            {"type": "integer", "name": "fcs_a", "label": "Days ate cereals", "group_path": "fcs"},
            {"type": "integer", "name": "fcs_b", "label": "Days ate pulses", "group_path": "fcs"},
            {"type": "text", "name": "note", "label": "Any comment on the interview"},
        ],
        "choices": KOBO_TOOL["choices"],
    }
    consent = [1, 1, 1, 8, 9, 10, 10, 11, 12, 12]
    subs = []
    for i, seconds in enumerate(consent):
        sub = _sub(
            i + 1,
            "e1",
            {
                "consent": "yes",
                "hh/income": "100",
                "fcs/fcs_a": "3",
                "fcs/fcs_b": "2",
                "note": "ok",
            },
        )
        sub.question_seconds = {
            "consent": seconds,
            "hh/income": 30,
            "fcs": 40,
            "note": 5,
            "rooms": 9,
        }
        subs.append(sub)
    for sub in subs[:2]:
        sub.data_quality_issues = [{"check": "income_rule", "field": "hh/income"}]
    survey = SurveyConfig(survey_id=uuid4(), config_data={**CONFIG, "kobo_tool": tool})
    return by_question(subs, survey, [])


def test_time_on_each_question_from_the_audit_logs():
    response = _timed_survey()
    rows = {row.name: row for row in response.questions}
    assert response.timed_submissions == 10
    consent = rows["consent"].time
    assert consent is not None
    # Median 9.5 s: under 3.2 s is too quick to have been read out.
    assert (consent.timed, consent.median_seconds, consent.rushed, consent.rushed_under) == (
        10,
        9.5,
        3,
        3.2,
    )
    assert sum(consent.bins) == 10 and sum(consent.rushed_bins) == 3
    assert "rushed" in rows["consent"].attention


def test_pace_against_the_form_s_usual_seconds_per_word():
    response = _timed_survey()
    rows = {row.name: row for row in response.questions}
    # Non-text seconds per word: consent 9.5/8 (1.19), income 30/5 (6.0); median is 3.59.
    assert response.form_pace == 3.59
    assert (rows["consent"].time.pace, rows["consent"].time.pace_basis) == (0.3, "form")
    assert (rows["income"].time.pace, rows["income"].time.pace_basis) == (1.7, "form")
    # Single text question has no text peer to compare against, so no false slow flag.
    assert rows["note"].time.pace is None
    assert rows["note"].time.median_words == 1
    assert "slow" not in rows["note"].attention
    # One word: its time is the answering, so no pace.
    assert rows["rooms"].time.pace is None


def test_text_questions_compare_against_written_pace_and_cap_rushed():
    tool = {
        "survey": [
            {"type": "select_one yesno", "name": "consent", "label": "Did you get consent today?"},
            {"type": "text", "name": "first_name", "label": "Respondent first name"},
            {"type": "text", "name": "village", "label": "Name of the village"},
            {"type": "text", "name": "challenge", "label": "What challenge did you face?"},
            {"type": "text", "name": "credit", "label": "Explain the credit terms"},
            {"type": "audio", "name": "recording", "label": "Record the interview summary"},
        ],
        "choices": KOBO_TOOL["choices"],
    }
    subs = []
    for i in range(10):
        enum_id = "e1" if i < 3 else "e2"
        sub = _sub(
            i + 1,
            enum_id,
            {
                "consent": "yes",
                "first_name": "Ali",
                "village": "Bama",
                "challenge": "We struggled to find buyers for our harvest because the road was flooded for months",
                "credit": "No idea",
                "recording": "rec.m4a",
            },
        )
        sub.question_seconds = {
            "consent": 2,
            # 18 s for 1 word (4 total words -> 4.5 s/word); 3 rushed under 5 s by e1
            "first_name": 4 if i < 3 else 18,
            # 12 s for 1 word (5 total words -> 2.4 s/word)
            "village": 12,
            # 45 s for 15 words (20 total words -> 2.25 s/word) — long answer, normal!
            "challenge": 45,
            # 60 s for 2 words (6 total words -> 10.0 s/word) — slow for how little is written!
            "credit": 60,
            # Capture-heavy type: never flagged as slow against reading pace.
            "recording": 90,
        }
        subs.append(sub)
    survey = SurveyConfig(survey_id=uuid4(), config_data={**CONFIG, "kobo_tool": tool})
    rows = {row.name: row for row in by_question(subs, survey, []).questions}

    # Long open-ended answer taking 45 s is NOT flagged as slow.
    assert rows["challenge"].time.median_words == 15
    assert rows["challenge"].time.pace_basis == "text"
    assert "slow" not in rows["challenge"].attention

    # Short written answer taking 60 s IS flagged as slow against written pace.
    assert rows["credit"].time.median_words == 2
    assert rows["credit"].time.pace_basis == "text"
    assert rows["credit"].time.pace >= 2.0
    assert "slow" in rows["credit"].attention

    # Text rushed threshold is capped at 5 s (not 18/3 = 6 s), and tracks enumerators.
    assert rows["first_name"].time.rushed_under == 5.0
    assert (rows["first_name"].time.rushed, rows["first_name"].time.rushed_enumerators) == (3, 1)
    assert rows["first_name"].time.timed_enumerators == 2

    # Audio capture is never compared to word pace.
    assert rows["recording"].time.pace is None
    assert "slow" not in rows["recording"].attention


def test_a_field_list_screen_is_timed_as_one():
    rows = {row.name: row for row in _timed_survey().questions}
    fcs = rows["fcs_a"].time
    assert fcs is not None and (fcs.median_seconds, fcs.screen_with, fcs.pace) == (40, 1, None)
    assert rows["fcs_a"].attention == []


def test_often_flagged_and_rushed_count_among_the_ones_to_look_at_first():
    response = _timed_survey()
    rows = {row.name: row for row in response.questions}
    # Flagged in 2 of 10: often flagged; consent's 3 rushed of 10 still come first.
    assert "often_flagged" in rows["income"].attention
    assert [row.name for row in response.questions][:2] == ["consent", "income"]
    assert [row.order for row in response.questions if row.name == "fcs_b"] == [4]


def test_no_audit_logs_no_time():
    _, rows = _rows()
    assert rows["hh_size"].time is None


def _two_written_questions(times, answers=lambda i: {"why": "No idea", "village": "Bama"}):
    """Ten submissions of a form with two written questions, and the seconds on each."""
    tool = {
        "survey": [
            {"type": "text", "name": "why", "label": "Explain the credit terms"},
            {"type": "text", "name": "village", "label": "Name of the village"},
        ],
        "choices": [],
    }
    subs = []
    for i in range(10):
        sub = _sub(i + 1, "e1", answers(i))
        sub.question_seconds = times(i)
        subs.append(sub)
    survey = SurveyConfig(survey_id=uuid4(), config_data={**CONFIG, "kobo_tool": tool})
    return {row.name: row for row in by_question(subs, survey, []).questions}


def test_one_of_two_written_questions_can_be_slow():
    """Each against the other: with itself in the usual pace, none could reach twice it."""
    # 60 s for 6 words against 10 s for 5: five times the other's pace.
    rows = _two_written_questions(lambda i: {"why": 60, "village": 10})
    assert (rows["why"].time.pace, rows["village"].time.pace) == (5.0, 0.2)
    assert "slow" in rows["why"].attention
    assert "slow" not in rows["village"].attention


def test_words_written_are_counted_in_the_timed_submissions():
    """Half the team keeps an audit log, and writes at length."""
    rows = _two_written_questions(
        lambda i: {"why": 60, "village": 10} if i < 5 else None,
        lambda i: {"why": "word " * 20 if i < 5 else "No", "village": "Bama"},
    )
    assert rows["why"].time.timed == 5
    assert rows["why"].time.median_words == 20
    assert "slow" not in rows["why"].attention  # 60 s for 24 words
