"""Tests for the form linter engine, check packs, and rule adoption."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database.models import ValidationRule
from etl.hfc_engine import HFCEngine
from forms.schema import DEFAULT_LANGUAGE, DIALECT_API, Choice, load_form_schema
from linter.adopt import adopt_findings
from linter.auto_rules import rule_name_for
from linter.dk import (
    DONT_KNOW,
    NONE,
    NOT_APPLICABLE,
    REFUSED,
    classify_choice,
    classify_text,
    convention_for,
    dont_know_codes,
    iter_special_occurrences,
)
from linter.engine import run_lint
from linter.form_source import load_survey_form, schema_from_payload
from linter.models import LintContext, language_from_label_column
from linter.registry import registered_ids
from tests.lint_forms import (
    BROKEN_CALC,
    CONSENT_GATED,
    CONSENT_UNGATED,
    DK_AND_NONE_NOT_EXCLUSIVE,
    DK_AND_REFUSED,
    DK_EXCLUSIVE_REFUSED_NOT,
    DK_NOT_EXCLUSIVE,
    DK_PREFIXED_CODE,
    DK_SHARED,
    ENUMERATOR_BY_CONFIG,
    ENUMERATOR_BY_USERNAME,
    GROUPED_API,
    GROUPED_STORED,
    HEALTHY,
    INCONSISTENT_DK,
    LEGACY_STORED,
    MISSING_CHOICE_NEGATED,
    MISSING_REQUIRED,
    MIXED_SPECIAL_VALUES,
    NO_AUDIT,
    NO_AUDIT_API,
    NO_ENUMERATOR,
    NO_INTERVIEW_DATE,
    ORPHAN_LIST,
    TODAY_IN_LABEL_ONLY,
    TRANSLATED,
    TRANSLATED_UNBOUNDED,
    UNBOUNDED_AGE,
    UNBOUNDED_DATE,
    UNREACHABLE,
    UNREACHABLE_FILTERED,
    UNTRANSLATED,
    _q,
)


def _ids(report, check_id):
    return [finding.check_id for finding in report.findings if finding.check_id == check_id]


def _finding(report, check_id):
    matches = [finding for finding in report.findings if finding.check_id == check_id]
    assert matches, f"expected {check_id} in {[f.check_id for f in report.findings]}"
    return matches[0]


class TestRegistry:
    def test_checks_register_without_a_manual_list(self):
        ids = registered_ids()
        assert "sampling_var_not_select" not in ids
        for check_id in (
            "audit_not_enabled",
            "inconsistent_dk_coding",
            "no_enumerator_field",
            "no_interview_date",
            "dk_not_exclusive",
            "unbounded_numeric",
            "unbounded_date",
            "missing_required",
            "unreachable_question",
            "condition_missing_choice",
            "orphan_choice_list",
            "broken_calculation",
            "missing_translations",
            "consent_does_not_gate",
        ):
            assert check_id in ids

    def test_one_failing_check_does_not_abort_the_run(self):
        from linter.models import RegisteredCheck
        from linter.registry import _CHECKS

        original = _CHECKS["orphan_choice_list"]

        def boom(schema, ctx):
            raise RuntimeError("boom")

        _CHECKS["orphan_choice_list"] = RegisteredCheck(
            check_id=original.check_id,
            severity=original.severity,
            tags=original.tags,
            func=boom,
        )
        try:
            report = run_lint(load_form_schema(HEALTHY))
        finally:
            _CHECKS["orphan_choice_list"] = original

        assert "orphan_choice_list" in report.checks_failed
        assert "no_enumerator_field" in report.checks_run
        assert all(finding.check_id != "orphan_choice_list" for finding in report.findings)

    def test_findings_are_deterministically_ordered(self):
        report = run_lint(load_form_schema(UNBOUNDED_AGE))
        keys = [finding.sort_key() for finding in report.findings]
        assert keys == sorted(keys)

    def test_the_healthy_form_reports_nothing(self):
        """Every new check has to leave a well-built form alone."""
        report = run_lint(load_form_schema(HEALTHY))
        assert report.findings == [], [finding.message for finding in report.findings]


class TestAuditNotEnabled:
    def test_api_dialect_without_audit_is_an_error(self):
        schema = load_form_schema(NO_AUDIT_API)
        assert schema.dialect == DIALECT_API
        assert schema.has_audit is False
        report = run_lint(schema)
        finding = _finding(report, "audit_not_enabled")
        assert finding.severity == "error"
        assert "audit log" in finding.why_it_matters.lower()
        assert "type `audit`" in finding.suggested_fix

    def test_xlsx_without_audit_row_is_a_note_not_a_false_error(self):
        # Stored kobo_tool cannot prove absence; see forms.schema._resolve_has_audit.
        # #32: say "cannot determine" rather than nothing, which reads as "fine".
        report = run_lint(load_form_schema(NO_AUDIT))
        finding = _finding(report, "audit_not_enabled")
        assert finding.severity == "info"
        assert "could not tell" in finding.details.lower()

    def test_recorded_audit_status_is_used_for_stored_rows(self):
        assert (
            _finding(
                run_lint(schema_from_payload({**NO_AUDIT, "has_audit": False})), "audit_not_enabled"
            ).severity
            == "error"
        )
        report = run_lint(schema_from_payload({**NO_AUDIT, "has_audit": True}))
        assert _ids(report, "audit_not_enabled") == []

    def test_healthy_form_is_silent(self):
        report = run_lint(load_form_schema(HEALTHY))
        assert _ids(report, "audit_not_enabled") == []


class TestInconsistentDk:
    def test_two_conventions_are_a_warning(self):
        report = run_lint(load_form_schema(INCONSISTENT_DK))
        finding = _finding(report, "inconsistent_dk_coding")
        assert finding.severity == "warning"
        assert "dk" in finding.details.lower()
        assert "-99" in finding.details
        assert finding.details.startswith("Select questions use more than one code")
        # Each code names the questions that use it.
        assert "`-99` (q2)" in finding.details and "`dk` (q1)" in finding.details
        assert "don't-know rate" in finding.why_it_matters.lower()

    def test_single_convention_is_silent(self):
        report = run_lint(load_form_schema(HEALTHY))
        assert _ids(report, "inconsistent_dk_coding") == []

    def test_different_meanings_are_not_an_inconsistency(self):
        # `dk`, `none` and `no` on one list is three answers, coded once each.
        report = run_lint(load_form_schema(MIXED_SPECIAL_VALUES))
        assert _ids(report, "inconsistent_dk_coding") == []

    def test_prefixed_dk_code_counts_as_a_second_convention(self):
        report = run_lint(load_form_schema(DK_PREFIXED_CODE))
        finding = _finding(report, "inconsistent_dk_coding")
        assert "dk_income" in finding.details
        assert "don't know" in finding.details


class TestSpecialValueClassification:
    def test_keywords_and_numeric_sentinels(self):
        for value, expected in (
            ("dk", DONT_KNOW),
            ("-99", DONT_KNOW),
            ("999", DONT_KNOW),
            ("Don't know", DONT_KNOW),
            ("Ne sais pas", DONT_KNOW),
            ("refused", REFUSED),
            ("Prefer not to say", REFUSED),
            ("n/a", NOT_APPLICABLE),
            ("Not applicable", NOT_APPLICABLE),
            ("none", NONE),
            ("None of the above", NONE),
        ):
            assert classify_text(value) == expected, value

    def test_the_code_can_be_glued_to_a_question_name(self):
        assert classify_text("dk_smtg") == DONT_KNOW
        assert classify_text("hh_size_dk") == DONT_KNOW
        assert classify_text("income_na") == NOT_APPLICABLE

    def test_two_coded_edges_settle_in_category_order(self):
        """Not by set order, which changes with each process's hash seed."""
        assert classify_text("dk_na") == DONT_KNOW
        assert classify_text("na_dk") == DONT_KNOW

    def test_typos_still_classify(self):
        assert classify_text("refusd") == REFUSED
        assert classify_text("dont knwo") == DONT_KNOW
        assert classify_text("nothng") == NONE

    def test_real_answers_are_left_alone(self):
        for value in (
            "yes",
            "no",
            "other",
            "maize",
            "refugee",
            "nine",
            "never",
            "no_school",
            "not_at_all",
            # Short codes only count on their own or on a token edge, or these
            # would read as not-applicable.
            "national",
            "nap_time",
            "1",
            "0",
        ):
            assert classify_text(value) is None, value

    def test_a_label_only_match_still_reports_the_stored_code(self):
        choice = Choice(list_name="yn", name="3", label={"en": "Don't know"}, raw={})
        assert classify_choice(choice) == DONT_KNOW
        assert convention_for(choice) == "3"


class TestMissingTranslations:
    def test_untranslated_rows_are_a_warning(self):
        report = run_lint(load_form_schema(UNTRANSLATED))
        finding = _finding(report, "missing_translations")
        assert finding.severity == "warning"
        assert "French (fr)" in finding.details
        assert "1 question and 1 answer option" in finding.details
        assert "age" in finding.suggested_fix
        assert "yn/no" in finding.suggested_fix

    def test_a_fully_translated_form_is_silent(self):
        report = run_lint(load_form_schema(TRANSLATED))
        assert _ids(report, "missing_translations") == []

    def test_a_single_language_form_is_silent(self):
        report = run_lint(load_form_schema(HEALTHY))
        assert _ids(report, "missing_translations") == []


class TestConsentGating:
    def test_ungated_consent_is_an_error(self):
        report = run_lint(load_form_schema(CONSENT_UNGATED))
        finding = _finding(report, "consent_does_not_gate")
        assert finding.severity == "error"
        assert finding.question_path == "consent"
        assert "full_name" in finding.details
        assert "relevant" in finding.suggested_fix

    def test_gated_consent_is_silent(self):
        report = run_lint(load_form_schema(CONSENT_GATED))
        assert _ids(report, "consent_does_not_gate") == []

    @pytest.mark.parametrize(
        ("label", "reported"),
        [
            ("What is your opinion of the services?", True),
            ("What comments do you have on the aid you received?", True),
            ("Please describe your household", True),
            ("Any other comments", False),
            ("Interviewer: write what you observed", False),
        ],
    )
    def test_only_the_enumerators_own_notes_are_left_out(self, label, reported):
        ungated = {
            **CONSENT_GATED,
            "survey": [*CONSENT_GATED["survey"], _q("text", "q9", label=label)],
        }
        found = _ids(run_lint(load_form_schema(ungated)), "consent_does_not_gate")
        assert bool(found) is reported


class TestNoEnumerator:
    def test_missing_enumerator_is_an_error(self):
        report = run_lint(load_form_schema(NO_ENUMERATOR))
        finding = _finding(report, "no_enumerator_field")
        assert finding.severity == "error"
        assert "field team" in finding.why_it_matters.lower()

    def test_enumerator_id_is_recognised(self):
        report = run_lint(load_form_schema(HEALTHY))
        assert _ids(report, "no_enumerator_field") == []


class TestInterviewDate:
    def test_no_date_is_a_warning(self):
        report = run_lint(load_form_schema(NO_INTERVIEW_DATE))
        finding = _finding(report, "no_interview_date")
        assert finding.severity == "warning"
        assert "weekend" in finding.why_it_matters.lower()

    def test_today_metadata_counts(self):
        report = run_lint(load_form_schema(HEALTHY))
        assert _ids(report, "no_interview_date") == []


class TestDkNotExclusive:
    def test_select_multiple_without_constraint(self):
        report = run_lint(load_form_schema(DK_NOT_EXCLUSIVE))
        finding = _finding(report, "dk_not_exclusive")
        assert finding.severity == "error"
        assert "count-selected" in finding.suggested_fix
        assert finding.auto_rule is not None
        assert finding.auto_rule["source"] == "linter"

    def test_constraint_present_is_silent(self):
        report = run_lint(load_form_schema(HEALTHY))
        assert _ids(report, "dk_not_exclusive") == []

    def test_every_exclusive_option_is_covered_at_once(self):
        report = run_lint(load_form_schema(DK_AND_NONE_NOT_EXCLUSIVE))
        finding = _finding(report, "dk_not_exclusive")
        assert "don't know" in finding.details
        assert "none" in finding.details
        assert "selected(., 'dk') or selected(., 'none')" in finding.suggested_fix


class TestUnboundedNumeric:
    def test_age_without_constraint(self):
        report = run_lint(load_form_schema(UNBOUNDED_AGE))
        finding = _finding(report, "unbounded_numeric")
        assert finding.severity == "warning"
        assert (
            "0–120" in finding.message
            or "0-120" in finding.message
            or "120" in finding.suggested_fix
        )
        assert finding.auto_rule["check_expression"] == "age > 120"

    def test_constrained_age_is_silent(self):
        report = run_lint(load_form_schema(HEALTHY))
        assert _ids(report, "unbounded_numeric") == []


class TestUnboundedDate:
    def test_birthdate_without_constraint(self):
        report = run_lint(load_form_schema(UNBOUNDED_DATE))
        finding = _finding(report, "unbounded_date")
        assert finding.suggested_fix == ". <= today()"
        assert finding.auto_rule is not None

    def test_no_false_positive_on_healthy(self):
        report = run_lint(load_form_schema(HEALTHY))
        assert _ids(report, "unbounded_date") == []


class TestMissingRequired:
    def test_consent_not_required(self):
        report = run_lint(load_form_schema(MISSING_REQUIRED))
        consent = [
            finding
            for finding in report.findings
            if finding.check_id == "missing_required" and finding.question_path == "consent"
        ]
        assert consent
        assert "required" in consent[0].suggested_fix.lower()

    def test_required_consent_is_silent(self):
        report = run_lint(load_form_schema(HEALTHY))
        # enumerator_id and consent are required on HEALTHY
        consent = [
            f
            for f in report.findings
            if f.check_id == "missing_required" and f.question_path == "consent"
        ]
        assert consent == []


class TestUnreachable:
    def test_relevant_on_missing_choice(self):
        report = run_lint(load_form_schema(UNREACHABLE))
        finding = _finding(report, "unreachable_question")
        assert finding.question_path == "child_age"
        assert "yess" in finding.details

    def test_choice_filter_is_skipped(self):
        report = run_lint(load_form_schema(UNREACHABLE_FILTERED))
        assert _ids(report, "unreachable_question") == []

    def test_only_a_required_comparison_makes_it_unreachable(self):
        report = run_lint(load_form_schema(MISSING_CHOICE_NEGATED))
        unreachable = [
            f.question_path for f in report.findings if f.check_id == "unreachable_question"
        ]
        # `and (… and ${consent} = 'maybe')` cannot hold; the rest still can.
        assert unreachable == ["nested"]
        missing = {
            f.question_path: f for f in report.findings if f.check_id == "condition_missing_choice"
        }
        # not(selected(…, 'no_difficulties')) is always true: shown every time.
        assert set(missing) == {"skill_impact", "either"}
        assert "no_difficulties" in missing["skill_impact"].details
        assert missing["skill_impact"].message == (
            "“Impact of missing skills” has a condition on a missing choice"
        )

    def test_or_other_adds_the_other_choice(self):
        report = run_lint(load_form_schema(MISSING_CHOICE_NEGATED))
        paths = {
            f.question_path
            for f in report.findings
            if f.check_id in ("unreachable_question", "condition_missing_choice")
        }
        assert "work_other" not in paths


class TestOrphanAndBroken:
    def test_orphan_list_is_info(self):
        report = run_lint(load_form_schema(ORPHAN_LIST))
        finding = _finding(report, "orphan_choice_list")
        assert finding.severity == "info"
        assert "unused_list" in finding.message

    def test_broken_calculation_is_an_error(self):
        report = run_lint(load_form_schema(BROKEN_CALC))
        finding = _finding(report, "broken_calculation")
        assert finding.severity == "error"
        assert "missing_question" in finding.details

    def test_valid_calculation_is_silent(self):
        report = run_lint(load_form_schema(HEALTHY))
        assert _ids(report, "broken_calculation") == []


class TestAdoptRules:
    def test_generated_rule_evaluates_through_hfc(self, test_db, test_survey_config):
        schema = load_form_schema(UNBOUNDED_AGE)
        report = run_lint(schema)
        finding = _finding(report, "unbounded_numeric")
        rules = adopt_findings(test_db, test_survey_config.survey_id, [finding])
        assert len(rules) == 1
        assert rules[0].rule_name == rule_name_for("unbounded_numeric", "age")
        assert rules[0].rule_data["source"] == "linter"

        engine = HFCEngine(test_db, test_survey_config)
        issues = engine.run_checks({"age": 200, "enumerator_id": "E01", "_uuid": "u1"}, "u1")
        linter_issues = [i for i in issues if i.check.startswith("linter_unbounded_numeric")]
        assert len(linter_issues) == 1

        issues_ok = engine.run_checks({"age": 40, "enumerator_id": "E01", "_uuid": "u2"}, "u2")
        assert [i for i in issues_ok if i.check.startswith("linter_unbounded_numeric")] == []

    def test_adopting_twice_is_a_noop(self, test_db, test_survey_config):
        report = run_lint(load_form_schema(UNBOUNDED_AGE))
        finding = _finding(report, "unbounded_numeric")
        first = adopt_findings(test_db, test_survey_config.survey_id, [finding])
        second = adopt_findings(test_db, test_survey_config.survey_id, [finding])
        assert first[0].rule_id == second[0].rule_id
        count = (
            test_db.query(ValidationRule)
            .filter(ValidationRule.survey_id == test_survey_config.survey_id)
            .count()
        )
        assert count == 1

    def test_dk_not_exclusive_rule_flags_combined_answers(self, test_db, test_survey_config):
        report = run_lint(load_form_schema(DK_NOT_EXCLUSIVE))
        finding = _finding(report, "dk_not_exclusive")
        adopt_findings(test_db, test_survey_config.survey_id, [finding])
        engine = HFCEngine(test_db, test_survey_config)

        combined = engine.run_checks(
            {"foods": "dk rice", "enumerator_id": "E01", "_uuid": "u1"}, "u1"
        )
        assert [i for i in combined if "dk_not_exclusive" in i.check]

        exclusive = engine.run_checks({"foods": "dk", "enumerator_id": "E01", "_uuid": "u2"}, "u2")
        assert [i for i in exclusive if "dk_not_exclusive" in i.check] == []

    def test_one_adopted_rule_covers_dk_and_none(self, test_db, test_survey_config):
        report = run_lint(load_form_schema(DK_AND_NONE_NOT_EXCLUSIVE))
        finding = _finding(report, "dk_not_exclusive")
        assert len(adopt_findings(test_db, test_survey_config.survey_id, [finding])) == 1
        engine = HFCEngine(test_db, test_survey_config)

        for index, answer in enumerate(("dk rice", "rice none")):
            uuid = f"u{index}"
            issues = engine.run_checks(
                {"foods": answer, "enumerator_id": "E01", "_uuid": uuid}, uuid
            )
            assert [i for i in issues if "dk_not_exclusive" in i.check], answer

        clean = engine.run_checks({"foods": "none", "enumerator_id": "E01", "_uuid": "ok"}, "ok")
        assert [i for i in clean if "dk_not_exclusive" in i.check] == []


class TestReviewRegressions:
    def test_numeric_code_labelled_refused_is_not_dont_know(self):
        report = run_lint(load_form_schema(DK_AND_REFUSED))
        findings = [f for f in report.findings if f.check_id == "inconsistent_dk_coding"]
        # `98 = Refused` next to `refused` is two codes for refusal, not a
        # second don't-know code: one finding, about refusal only.
        assert len(findings) == 1
        assert "“refused”" in findings[0].details and "98" in findings[0].details
        assert "don't know" not in findings[0].details

    def test_constraint_on_dk_does_not_cover_refused(self):
        report = run_lint(load_form_schema(DK_EXCLUSIVE_REFUSED_NOT))
        finding = _finding(report, "dk_not_exclusive")
        assert "refused" in finding.details
        assert "'refused'" in finding.suggested_fix

    def test_missing_required_offers_a_blank_check(self):
        """The engine now runs `is_empty()` on an absent answer, so the rule can fire."""
        report = run_lint(load_form_schema(MISSING_REQUIRED))
        finding = _finding(report, "missing_required")
        assert finding.auto_rule is not None
        question = finding.auto_rule["variables_involved"][0]
        assert finding.auto_rule["check_expression"] == f"is_empty({question})"

    def test_today_in_a_label_is_not_an_interview_date(self):
        report = run_lint(load_form_schema(TODAY_IN_LABEL_ONLY))
        assert _ids(report, "no_interview_date") == ["no_interview_date"]

    def test_repeat_reference_is_not_a_broken_calculation(self):
        for payload in (GROUPED_API, GROUPED_STORED):
            report = run_lint(load_form_schema(payload))
            assert _ids(report, "broken_calculation") == []

    def test_legacy_form_skips_logic_checks(self):
        report = run_lint(load_form_schema(LEGACY_STORED), form_logic_missing=True)
        assert report.form_logic_missing is True
        for check_id in ("unbounded_numeric", "unbounded_date", "missing_required"):
            assert _ids(report, check_id) == []
        assert "no_enumerator_field" in report.checks_run
        assert report.as_dict()["form_logic_missing"] is True


class TestLoadSurveyForm:
    def _survey(self, form):
        return SimpleNamespace(config_data={"kobo_tool": form}, kobo_asset_id="aAsset1234567")

    def test_stored_form_with_logic_is_used_as_is(self):
        fetch = Mock()
        result = load_survey_form(self._survey(UNBOUNDED_AGE), fetch)
        assert result.logic_missing is False
        fetch.assert_not_called()

    def test_legacy_form_is_re_read_from_kobo(self):
        fetch = Mock(return_value={"content": GROUPED_API})
        result = load_survey_form(self._survey(LEGACY_STORED), fetch)
        fetch.assert_called_once_with("aAsset1234567")
        assert result.logic_missing is False
        assert result.schema.get("hh_count") is not None

    def test_legacy_form_without_kobo_access_is_flagged(self):
        result = load_survey_form(self._survey(LEGACY_STORED), None)
        assert result.logic_missing is True

    def test_failed_fetch_falls_back_to_flagged_stored_form(self):
        fetch = Mock(side_effect=RuntimeError("down"))
        result = load_survey_form(self._survey(LEGACY_STORED), fetch)
        assert result.logic_missing is True
        assert result.schema.get("age") is not None


class TestSharedDontKnowCodes:
    """The survey screens pre-fill from `dont_know_codes`; the check reads the same."""

    def test_codes_found_by_name_label_and_prefix_but_not_refusals(self):
        codes = dont_know_codes(load_form_schema(DK_SHARED))
        assert [code.name for code in codes] == ["dk", "dont_know_answer", "88", "dk_income"]
        assert codes[0].lists == ("yn", "src")

    def test_prefill_matches_what_the_consistency_check_reads(self):
        schema = load_form_schema(DK_SHARED)
        checked = {
            occurrence.choice_name
            for occurrence in iter_special_occurrences(schema)
            if occurrence.category == DONT_KNOW
        }
        assert {code.name for code in dont_know_codes(schema)} == checked

    def test_list_no_question_uses_is_not_prefilled(self):
        orphan = {
            **DK_SHARED,
            "choices": [
                *DK_SHARED["choices"],
                {"list_name": "unused", "name": "nsp", "label::English (en)": "Ne sais pas"},
            ],
        }
        assert "nsp" not in {code.name for code in dont_know_codes(load_form_schema(orphan))}


class TestEnumeratorSources:
    def test_username_metadata_identifies_the_enumerator(self):
        report = run_lint(load_form_schema(ENUMERATOR_BY_USERNAME))
        assert _ids(report, "no_enumerator_field") == []

    def test_configured_enumerator_field_is_accepted(self):
        config = {"core_identifiers": {"enumerator": "collector_code"}}
        report = run_lint(
            load_form_schema(ENUMERATOR_BY_CONFIG), ctx=LintContext(config_data=config)
        )
        assert _ids(report, "no_enumerator_field") == []
        # A configured name the form does not contain is no evidence at all.
        stale = {"core_identifiers": {"enumerator": "gone"}}
        report = run_lint(
            load_form_schema(ENUMERATOR_BY_CONFIG), ctx=LintContext(config_data=stale)
        )
        assert _ids(report, "no_enumerator_field") == ["no_enumerator_field"]


class TestHeadlines:
    """Headlines state the problem in a few words; the specifics are in `details`."""

    def test_headlines_are_short_and_carry_no_codes(self):
        cases = {
            "inconsistent_dk_coding": (
                INCONSISTENT_DK,
                "Some questions use a different code for the “Don't know” answer option",
            ),
            "unbounded_numeric": (UNBOUNDED_AGE, "“How old is the respondent?” accepts any number"),
            "unreachable_question": (UNREACHABLE, "“Age of child” can never be shown"),
            "no_enumerator_field": (NO_ENUMERATOR, "No enumerator question found"),
            "no_interview_date": (NO_INTERVIEW_DATE, "No interview date recorded"),
        }
        for check_id, (form, headline) in cases.items():
            finding = _finding(run_lint(load_form_schema(form)), check_id)
            assert finding.message == headline
            assert finding.details

    def test_every_finding_has_a_short_headline_and_details(self):
        forms = (
            INCONSISTENT_DK,
            UNBOUNDED_AGE,
            UNREACHABLE,
            NO_ENUMERATOR,
            BROKEN_CALC,
            ORPHAN_LIST,
        )
        for form in forms:
            for finding in run_lint(load_form_schema(form)).findings:
                assert len(finding.message) <= 90, finding.message
                assert not finding.message.endswith("."), finding.message
                assert finding.details, finding.check_id

    def test_long_labels_are_shortened(self):
        long_label = "How many " + "very " * 30 + "old"
        form = {
            **UNBOUNDED_AGE,
            "survey": [
                *UNBOUNDED_AGE["survey"][:-1],
                {"type": "integer", "name": "age", "label::English (en)": long_label},
            ],
        }
        finding = _finding(run_lint(load_form_schema(form)), "unbounded_numeric")
        assert "…" in finding.message and len(finding.message) < 90


class TestLabelLanguage:
    """Headlines and adopted-rule text quote labels in the survey's label language."""

    def test_headline_uses_the_chosen_language(self):
        schema = load_form_schema(TRANSLATED_UNBOUNDED)
        french = _finding(
            run_lint(schema, ctx=LintContext(language="French (fr)")), "unbounded_numeric"
        )
        assert french.message == "“Âge du répondant” accepts any number"
        english = _finding(
            run_lint(schema, ctx=LintContext(language="English (en)")), "unbounded_numeric"
        )
        assert english.message == "“Respondent age” accepts any number"

    def test_unknown_language_falls_back(self):
        schema = load_form_schema(TRANSLATED_UNBOUNDED)
        finding = _finding(
            run_lint(schema, ctx=LintContext(language="Dari (prs)")), "unbounded_numeric"
        )
        assert finding.message == "“Respondent age” accepts any number"

    def test_label_column_maps_to_a_language(self):
        assert language_from_label_column("label::French (fr)") == "French (fr)"
        assert language_from_label_column("label") == DEFAULT_LANGUAGE
        assert language_from_label_column("hint::French (fr)") is None
        assert language_from_label_column(None) is None
