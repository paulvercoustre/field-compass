"""One plain name for each check (services/check_names.py)."""

import re
from pathlib import Path
from types import SimpleNamespace

from etl.hfc_engine import HFCEngine
from forms.schema import load_form_schema
from linter.auto_rules import dk_not_exclusive_rule, missing_required_rule, rule_name_for
from services.check_names import BUILT_IN_NAMES, OUTLIER_NAME, CheckNames

FORM = {
    "translations": [None],
    "survey": [
        {"type": "text", "name": "enum_id", "label": ["Enumerator"]},
        {"type": "text", "name": "village", "label": ["Village"]},
        # Skip logic, so "left blank" can tell a blank from a question never asked.
        {"type": "text", "name": "road", "label": ["Road"], "relevant": "${village} != ''"},
        {"type": "select_multiple s", "name": "shocks", "label": ["Shocks this year"]},
    ],
    "choices": [
        {"list_name": "s", "name": "none", "label": ["None"]},
        {"list_name": "s", "name": "dont_know", "label": ["Don't know"]},
        {"list_name": "s", "name": "drought", "label": ["Drought"]},
        {"list_name": "s", "name": "flood", "label": ["Flood"]},
    ],
}
CONFIG = {"kobo_tool": {"content": FORM}, "core_identifiers": {"enumerator": "enum_id"}}
SCHEMA = load_form_schema(FORM)


def _rule(name, data):
    return SimpleNamespace(
        rule_id=f"id-{name}", rule_name=name, rule_data=data, is_active=True, updated_at=None
    )


def _left_blank(question):
    return _rule(
        rule_name_for("missing_required", question), missing_required_rule(SCHEMA.get(question))
    )


def _mixed():
    choices = [c for c in SCHEMA.choices_by_list["s"] if c.name in ("none", "dont_know")]
    return _rule(
        rule_name_for("dk_not_exclusive", "shocks"),
        dk_not_exclusive_rule(SCHEMA.get("shocks"), choices),
    )


def _formula(expression, name="Mine"):
    data = {"syntax": "xlsform", "check_expression": expression, "issue": "Look", "check_id": name}
    return _rule(name, data)


def _found(test_db, rules, **answers):
    engine = HFCEngine(test_db, SimpleNamespace(survey_id="s", config_data=CONFIG))
    engine.use_rules(rules)
    issues = engine.run_checks({"_uuid": "u", "enum_id": "E1", "village": "V", **answers}, "u")
    return [(i.check, (i.metadata or {}).get("also")) for i in issues]


def test_the_app_and_the_server_name_a_built_in_check_alike():
    source = Path(__file__).parents[2] / "frontend" / "utils" / "issueNames.ts"
    text = source.read_text(encoding="utf-8")
    shown = dict(re.findall(r"^  (\w+): '([^']+)',$", text, re.MULTILINE))
    for check, name in BUILT_IN_NAMES.items():
        assert shown.get(check, OUTLIER_NAME) == name
    assert f"'{OUTLIER_NAME}'" in text


def test_a_check_from_the_form_is_named_in_words():
    names = CheckNames(CONFIG)
    assert names.rule(_left_blank("village")) == "Left blank · Village"
    assert names.rule(_mixed()).endswith("ticked with other answers · Shocks this year")
    assert names.rule(_formula("${village} = ''")) == "Mine"
    assert "“None” or “Don't know” ticked with other answers" in _mixed().rule_data["issue"]


def test_questions_of_the_same_name_keep_their_own_label():
    rows = []
    for group in ("head", "spouse"):
        rows += [
            {"type": "begin_group", "name": group},
            {"type": "integer", "name": "age", "label": [f"Age of the {group}"]},
            {"type": "end_group"},
        ]
    names = CheckNames({"kobo_tool": {"content": {"translations": [None], "survey": rows}}})
    for group in ("head", "spouse"):
        rule = _rule(f"linter:missing_required:{group}/age", {"source": "linter"})
        assert names.rule(rule) == f"Left blank · Age of the {group}"


def test_a_blank_enumerator_is_one_finding(test_db):
    rules = [_left_blank("enum_id"), _left_blank("village")]
    assert _found(test_db, rules, enum_id="", village="") == [
        ("missing_enumerator", ["linter_missing_required_enum_id"]),
        ("linter_missing_required_village", None),
    ]


MIX = "selected(${shocks}, 'none') and count-selected(${shocks}) > 1"


def test_a_wrong_tick_is_one_finding_whichever_check_runs_first(test_db):
    for rules in ([_mixed(), _formula(MIX)], [_formula(MIX), _mixed()]):
        assert _found(test_db, rules, shocks="none drought") == [
            ("Mine", ["linter_dk_not_exclusive_shocks"])
        ]


def test_two_problems_stay_two_findings(test_db):
    both = {"Mine", "linter_dk_not_exclusive_shocks"}
    for expression, answer in [
        # "None" by itself is already flagged: it is about something else.
        ("selected(${shocks}, 'none')", "none drought"),
        # So are too many shocks.
        ("count-selected(${shocks}) > 1", "none drought flood"),
        # Names one option, and the answer mixes the other.
        ("not(selected(${shocks}, 'none')) and count-selected(${shocks}) > 1", "dont_know flood"),
        # Reads another question too.
        (MIX + " and ${village} = 'V'", "none drought"),
    ]:
        found = _found(test_db, [_mixed(), _formula(expression)], shocks=answer)
        assert {check for check, _ in found} == both, expression
        assert all(also is None for _, also in found)


def test_the_form_check_speaks_when_the_other_says_nothing(test_db):
    assert _found(test_db, [_mixed(), _formula(MIX)], shocks="dont_know flood") == [
        ("linter_dk_not_exclusive_shocks", None)
    ]
