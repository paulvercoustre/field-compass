"""
What reading the form finds (``linter/``), to go with what the simulated
interviews of ``pretest_form`` ran into. To users the two are one check with one
list of what to fix (docs/PRODUCT.md), put together in the app by
frontend/utils/formFixes.ts.
"""

from __future__ import annotations

from typing import Any

from database.models import SurveyConfig
from linter.engine import run_lint
from linter.form_source import SurveyForm
from linter.models import LintContext, LintFinding, survey_label_language

# Two ways of meeting one problem with a question's skip logic: what reading the
# form calls it, by what the interviews call it (SAME in formFixes.ts).
_SAME = {
    "never_shown": {"unreachable_question", "condition_missing_choice"},
    "always_shown": {"condition_missing_choice"},
}


def _name(finding: LintFinding) -> str | None:
    return finding.question_path.rsplit("/", 1)[-1] if finding.question_path else None


def _causes(read: list[LintFinding], tried: dict[str, Any]) -> list[LintFinding]:
    same = _SAME.get(tried["kind"], set())
    return [f for f in read if f.check_id in same and _name(f) in tried["questions"]]


def _grouped(read: list[LintFinding]) -> list[dict[str, Any]]:
    """The same slip on many questions once, with the questions it is on."""
    problems: dict[tuple[str, ...], dict[str, Any]] = {}
    for finding in read:
        # A message names its question: apart from that, a check says the same of each.
        problem = problems.setdefault(
            (finding.check_id, finding.severity, finding.why_it_matters),
            {
                "problem": finding.check_id,
                "severity": finding.severity,
                "why": finding.why_it_matters,
                "found": [],
            },
        )
        problem["found"].append(
            {
                "question": _name(finding),
                "message": finding.message,
                "details": finding.details,
                "fix": finding.suggested_fix,
            }
        )
    return list(problems.values())


def with_form_check(report: dict[str, Any], survey: SurveyConfig, form: SurveyForm) -> None:
    """Add what reading the form finds to a pre-test's report, each problem in it once."""
    lint = run_lint(
        form.schema,
        ctx=LintContext(
            config_data=survey.config_data,
            language=survey_label_language(survey.config_data, form.schema.languages),
        ),
        form_logic_missing=form.logic_missing,
    )
    read = lint.findings
    for tried in report["findings"]:
        if causes := _causes(read, tried):
            # Reading the form names the cause; the interviews show that it bites.
            tried["cause"] = causes[0].details or causes[0].message
            tried["fix"] = causes[0].suggested_fix
            read = [f for f in read if f not in causes]
    report["form_problems"] = _grouped(read)
    if lint.checks_failed:
        report["could_not_check"] = lint.checks_failed
