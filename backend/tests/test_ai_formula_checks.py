"""The in-app AI writes formula checks, checked against the form, with one repair."""

import pytest

from forms.schema import load_form_schema
from rules.guide import syntax_guide
from rules.validate import validate_check
from services.ai_service import AIService
from tests.market_actors_form import MARKET_ACTORS

SCHEMA = load_form_schema(MARKET_ACTORS)
PROVIDER = object()  # the survey's own provider: no operator key needed


def validate(check):
    return validate_check(check["formula"], check["message"], check["roster_name"], SCHEMA)


class ScriptedAI:
    """Answers each call with the next reply, and keeps what it was asked."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def complete_json(self, provider, **kwargs):
        self.calls.append(kwargs)
        return self.replies.pop(0)


def _service(*replies):
    service = AIService()
    service.ai = ScriptedAI(*replies)
    return service


def _check(formula, name="Check", message="Look at it", roster=None):
    return {"name": name, "message": message, "formula": formula, "roster_name": roster}


VARIABLES = [
    {
        "name": "activities",
        "type": "select_multiple",
        "label": "What the business does",
        "choices": [
            {"name": "grow", "label": "Grows roses"},
            {"name": "distil", "label": "Distils"},
        ],
    },
    {
        "name": "sampling_category",
        "type": "select_one",
        "label": "Sampling category",
        "choices": [{"name": "processor", "label": "Processor"}],
    },
]


def test_a_valid_check_comes_back_with_its_warnings():
    service = _service(_check("${activities} = 'grow'", name="Grower only"))
    check = service.generate_rule_from_text(
        "flag growers", VARIABLES, provider=PROVIDER, validate=validate
    )
    assert check["formula"] == "${activities} = 'grow'"
    assert "selected(${activities}, 'grow')" in check["warnings"][0]
    assert len(service.ai.calls) == 1


def test_the_prompt_carries_the_guide_and_the_choice_codes():
    service = _service(_check("${sampling_category} = 'processor'"))
    service.generate_rule_from_text("processors", VARIABLES, provider=PROVIDER, validate=validate)
    call = service.ai.calls[0]
    assert syntax_guide() in call["system"]
    assert "activities: select_multiple" in call["user"]
    assert "grow=Grows roses" in call["user"]
    assert call["user"].endswith("WRITE ONE CHECK FOR: processors")


def test_a_refused_check_is_sent_back_once_with_what_is_wrong():
    service = _service(
        _check("selected(${activities}, 'distill')"),
        _check("not(selected(${activities}, 'distil'))"),
    )
    check = service.generate_rule_from_text(
        "no distil", VARIABLES, provider=PROVIDER, validate=validate
    )
    assert check["formula"] == "not(selected(${activities}, 'distil'))"
    repair = service.ai.calls[1]["user"]
    assert "Did you mean 'distil'?" in repair


def test_a_check_refused_twice_is_an_error():
    service = _service(_check("${nope} > 1"), _check("${still_nope} > 1"))
    with pytest.raises(ValueError, match="doesn't allow"):
        service.generate_rule_from_text("x", VARIABLES, provider=PROVIDER, validate=validate)


def test_suggestions_keep_the_good_repair_the_refused_and_drop_the_rest():
    service = _service(
        {
            "rules": [
                _check(
                    "${sampling_category} = 'processor' and not(selected(${activities}, 'distil'))",
                    name="A",
                ),
                _check("${revenue_2027} > 0", name="B"),
                _check("${nope} > 0", name="C"),
                {"name": "no formula"},
            ]
        },
        {"rules": [_check("${revenue_2026} > 0", name="B"), _check("${still_nope} > 0", name="C")]},
    )
    checks = service.suggest_rules(VARIABLES, provider=PROVIDER, validate=validate)
    assert [check["name"] for check in checks] == ["A", "B"]
    assert "revenue_2027" in service.ai.calls[1]["user"]


def test_every_question_and_choice_reaches_the_model():
    many = [{"name": f"q{i}", "type": "integer", "label": f"Question {i}"} for i in range(150)]
    many.append(
        {"name": "crops", "type": "select_one", "choices": [{"name": f"c{i}"} for i in range(30)]}
    )
    service = _service(_check("${q149} > 1"))
    service.generate_rule_from_text("x", many, provider=PROVIDER)
    user = service.ai.calls[0]["user"]
    assert "q149: integer" in user and "c29" in user


def test_shared_choice_lists_are_deduplicated_in_prompt():
    shared = [{"name": "yes", "label": "Yes"}, {"name": "no", "label": "No"}]
    variables = [
        {
            "name": f"q{i}",
            "type": "select_one yes_no",
            "list_name": "yes_no",
            "choices": shared,
        }
        for i in range(4)
    ]
    service = _service(_check("${q0} = 'yes'"))
    service.generate_rule_from_text("x", variables, provider=PROVIDER)
    user = service.ai.calls[0]["user"]
    assert "CHOICE LISTS:" in user
    assert user.count("yes=Yes; no=No") == 1
    assert user.count("[choices: @yes_no]") == 4


def test_suggestions_deduplicate_repairs_and_include_message_and_roster_in_repair():
    service = _service(
        {
            "rules": [
                _check(
                    "${sampling_category} = 'processor' and not(selected(${activities}, 'distil'))",
                    name="A",
                ),
                _check(
                    "${nope} > 0",
                    name="B",
                    message="Says ${also_nope}",
                    roster="buyers",
                ),
            ]
        },
        {
            "rules": [
                _check("${sampling_category} = 'processor'", name="A"),  # duplicate name
                _check(
                    "${sampling_category} = 'processor' and not(selected(${activities}, 'distil'))",
                    name="A2",
                ),  # duplicate formula
                _check("${buyer_share_pct} > 50", name="B", roster="buyers"),
            ]
        },
    )
    checks = service.suggest_rules(VARIABLES, provider=PROVIDER, validate=validate)
    assert [check["name"] for check in checks] == ["A", "B"]
    repair = service.ai.calls[1]["user"]
    assert "[roster_name: buyers]" in repair
    assert 'message="Says ${also_nope}"' in repair


def test_suggestions_raise_when_nothing_accepted_and_repair_fails():
    from services.ai_errors import AIError

    class FailingRepairAI(ScriptedAI):
        def complete_json(self, provider, **kwargs):
            if self.calls:
                self.calls.append(kwargs)
                raise AIError("timeout", "Timed out")
            return super().complete_json(provider, **kwargs)

    service = AIService()
    service.ai = FailingRepairAI({"rules": [_check("${nope} > 0", name="Bad")]})
    with pytest.raises(ValueError, match="Timed out"):
        service.suggest_rules(VARIABLES, provider=PROVIDER, validate=validate)


def test_usage_recorder_merges_retries_into_one_row():
    from uuid import uuid4

    from database.models import AIUsage, Base, SurveyConfig, User
    from services.ai_client import CallUsage
    from services.ai_usage import RULE_GENERATION, usage_recorder
    from tests.test_api_endpoints import TEST_USER_ID, TestingSessionLocal, engine

    Base.metadata.create_all(bind=engine)
    try:
        with TestingSessionLocal() as db:
            db.add(
                User(
                    user_id=TEST_USER_ID,
                    email="u@example.invalid",
                    username="u",
                    password_hash="x",
                )
            )
            survey_id = uuid4()
            db.add(
                SurveyConfig(
                    survey_id=survey_id,
                    survey_name="Test",
                    user_id=TEST_USER_ID,
                    config_data={},
                )
            )
            db.commit()
            record = usage_recorder(
                db,
                survey_id,
                RULE_GENERATION,
                user_id=TEST_USER_ID,
                billed_user_id=TEST_USER_ID,
                merge_retries=True,
            )
            record(CallUsage(model="gpt-5-mini", outcome="ok", input_tokens=100, output_tokens=40))
            record(CallUsage(model="gpt-5-mini", outcome="ok", input_tokens=150, output_tokens=60))
            rows = db.query(AIUsage).filter(AIUsage.survey_id == survey_id).all()
            assert len(rows) == 1
            assert (rows[0].input_tokens, rows[0].output_tokens) == (250, 100)
    finally:
        Base.metadata.drop_all(bind=engine)
