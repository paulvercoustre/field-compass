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
