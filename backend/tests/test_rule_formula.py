"""Formula checks: reading XLSForm formulas and what they mean for one submission."""

from datetime import date

import pytest

from rules.check import compile_check, run_check
from rules.formula import Context, FormulaError, compile_formula
from rules.messages import compile_template

CONTEXT = Context(dk_codes=[-99, -98], dk_tokens={"dk", "dont_know"}, today=date(2026, 12, 9))


def _run(formula, answers, message="", roster=None, context=CONTEXT):
    check = compile_check(
        {"check_expression": formula, "issue": message, "check_id": "t", "roster_name": roster},
        "Test check",
    )
    return run_check(check, answers, context)


def _flags(formula, answers, **kwargs):
    return len(_run(formula, answers, **kwargs).hits)


class TestReading:
    @pytest.mark.parametrize(
        "formula",
        [
            "${a} = 'x'",
            "${a} != 'x' and (${b} > 1 or ${c} <= 2)",
            "selected(${a}, 'x') and count-selected(${a}) > 1",
            "not(selected(${a}, 'x'))",
            "${a} * ${b} div 100 - 3 mod 2 > -1",
            "if(${a} > 1, ${b}, ${c}) = 5",
            "string-length(${t}) < 3 or starts-with(${t}, 'x') or ends-with(${t}, 'y')",
            "today() - date(${d}) > 30",
            "dont-know(${a}) or is-blank(${b})",
            "${a} = true() or ${b} = false()",
            "\n  ${a} > 1\n  and ${b} > 2\n",
        ],
    )
    def test_valid_formulas_compile(self, formula):
        compile_formula(formula)

    @pytest.mark.parametrize(
        "formula, said",
        [
            ("", "empty"),
            ("${a} > ", "near"),
            ("${a} > 1 && ${b}", "`&&` isn't XLSForm"),
            ("${a} > 1 || ${b}", "`||` isn't XLSForm"),
            ("activities = 'x'", "write `${activities}`"),
            ("foo(${a})", "isn't a function"),
            ("selected(${a})", "takes 2 values"),
            ("1 < ${a} < 3", "two values at a time"),
            ("(${a} > 1", "never closed"),
            ("${a} > 1)", "no `(`"),
            ("${a > 1", "never closed"),
            ("${a} = 'x", "never closed"),
            ("${a}.upper() = 'X'", "Only plain function calls"),
            ("${a}[0] = 'x'", "can't do"),
            ("${a} ** 2 > 4", "+, -, *"),
            ("selected", "needs brackets"),
        ],
    )
    def test_invalid_formulas_say_what_is_wrong(self, formula, said):
        with pytest.raises(FormulaError) as exc:
            compile_formula(formula)
        assert said in str(exc.value)

    def test_question_names_are_kept_in_order(self):
        formula = compile_formula("${b} > ${a} and selected(${b}, 'x') and ${c-d} = '1'")
        assert formula.names == ("b", "a", "c-d")

    def test_a_quoted_reference_is_text(self):
        assert _flags("${a} = '${b}'", {"a": "${b}"}) == 1


class TestValues:
    def test_numbers_sent_as_text_compare_as_numbers(self):
        assert _flags("${a} > 9", {"a": "10"}) == 1
        assert _flags("${a} = 5", {"a": "5.0"}) == 1
        assert _flags("${a} = ${b}", {"a": "5", "b": "5.0"}) == 1

    def test_choice_codes_compare_as_text(self):
        assert _flags("${a} = 'yes'", {"a": "yes"}) == 1
        assert _flags("${a} != 'yes'", {"a": "no"}) == 1

    def test_selected_reads_space_separated_answers(self):
        assert _flags("selected(${a}, 'distil')", {"a": "grow distil"}) == 1
        assert _flags("selected(${a}, 'distil')", {"a": "grow distil_oil"}) == 0
        assert _flags("count-selected(${a}) = 3", {"a": "a b c"}) == 1

    def test_a_single_numeric_choice_still_reads_as_a_choice(self):
        assert _flags("selected(${a}, '3')", {"a": "3"}) == 1
        assert _flags("selected(${a}, 3)", {"a": "1 3"}) == 1

    def test_arithmetic(self):
        answers = {"kg": "1200", "price": "250", "revenue": "50000"}
        assert _flags("${kg} * ${price} > 1.5 * ${revenue}", answers) == 1
        assert _flags("${kg} div 4 = 300 and ${kg} mod 7 = 3", answers) == 1
        assert _flags("-${kg} < 0", answers) == 1

    def test_division_by_zero_is_infinite_not_an_error(self):
        run = _run("${a} div ${b} > 1000", {"a": "5", "b": "0"})
        assert len(run.hits) == 1 and run.error is None
        run = _run("${a} div ${b} > 1000", {"a": "0", "b": "0"})
        assert run.hits == [] and run.unknown == 1 and run.error is None

    def test_dates(self):
        assert _flags("${d} > today()", {"d": "2027-01-01"}) == 1
        assert _flags("${d} < date('2026-01-01')", {"d": "2025-12-31T10:00:00.000+04:30"}) == 1
        assert _flags("today() - ${d} > 30", {"d": "2026-10-01"}) == 1
        assert _flags("${start} > ${end}", {"start": "2026-03-02", "end": "2026-03-01"}) == 1

    def test_functions(self):
        assert _flags("if(${a} > 1, ${b}, ${c}) > 10", {"a": "2", "b": "20", "c": "1"}) == 1
        assert _flags("max(${a}, ${b}) > 10 and min(${a}, ${b}) < 2", {"a": "20", "b": "1"}) == 1
        assert _flags("round(${a} div 3, 1) = 3.3", {"a": "10"}) == 1
        assert _flags("abs(${a}) = 4 and int(${b}) = 2", {"a": "-4", "b": "2.9"}) == 1
        assert _flags("contains(${t}, 'bottle')", {"t": "we bottle it"}) == 1
        assert _flags("regex(${p}, '^07[0-9]{8}$')", {"p": "0712345678"}) == 1
        assert _flags("regex(${p}, '^07[0-9]{8}$')", {"p": "12345"}) == 0
        assert _flags("number(${a}) + 1 = 3", {"a": "2"}) == 1


class TestAnswersNobodyGave:
    """A check never fires on what wasn't asked, was left blank or was don't know."""

    def test_comparisons_with_a_missing_answer_are_unknown(self):
        run = _run("${a} != 'maize'", {})
        assert run.hits == [] and run.unknown == 1

    def test_or_still_fires_on_the_answer_that_was_given(self):
        assert _flags("${a} > 5 or ${b} > 5", {"b": "7"}) == 1
        assert _flags("${a} > 5 or ${b} > 5", {"b": "3"}) == 0

    def test_and_is_false_as_soon_as_one_side_is(self):
        run = _run("${a} > 5 and ${b} > 5", {"b": "3"})
        assert run.hits == [] and run.unknown == 0

    def test_not_of_unknown_stays_unknown(self):
        formula = "${cat} = 'processor' and not(selected(${activities}, 'distil'))"
        assert _flags(formula, {"cat": "processor", "activities": "grow"}) == 1
        assert _flags(formula, {"cat": "processor", "activities": "grow distil"}) == 0
        assert _flags(formula, {"cat": "processor"}) == 0

    def test_numeric_dont_know_codes_are_never_judged(self):
        assert _flags("${a} < ${b}", {"a": "-99", "b": "3"}) == 0
        assert _flags("${a} < 0", {"a": -98}) == 0
        assert _flags("${a} < 0", {"a": "-5"}) == 1

    def test_text_dont_know_codes_are_never_judged(self):
        assert _flags("${crop} != 'maize'", {"crop": "dont_know"}) == 0
        assert _flags("${crop} != 'maize'", {"crop": "DK"}) == 0

    def test_dont_know_among_other_options_is_an_answer(self):
        assert (
            _flags(
                "selected(${crops}, 'dk') and count-selected(${crops}) > 1", {"crops": "dk rice"}
            )
            == 1
        )

    def test_dont_know_is_testable(self):
        assert _flags("dont-know(${a})", {"a": "-99"}) == 1
        assert _flags("dont-know(${a})", {"a": "dont_know"}) == 1
        assert _flags("dont-know(${a})", {"a": "4"}) == 0

    def test_an_empty_answer_is_testable(self):
        assert _flags("${a} = ''", {}) == 1
        assert _flags("${a} = ''", {"a": ""}) == 1
        assert _flags("${a} = ''", {"a": "x"}) == 0
        assert _flags("${a} = ''", {"a": "-99"}) == 0  # don't know is an answer
        assert _flags("${a} != ''", {"a": "x"}) == 1

    def test_coalesce_gives_a_default(self):
        assert _flags("coalesce(${a}, 0) + ${b} > 10", {"b": "20"}) == 1
        assert _flags("coalesce(${a} * ${b}, 0) = 0", {"b": "20"}) == 1

    def test_arithmetic_with_a_missing_answer_is_unknown(self):
        run = _run("${a} + ${b} > 10", {"b": "20"})
        assert run.hits == [] and run.unknown == 1

    def test_is_blank_needs_the_question_to_have_been_shown(self):
        shown = Context(shown=lambda name: name == "asked")
        assert _flags("is-blank(${asked})", {}, context=shown) == 1
        assert _flags("is-blank(${hidden})", {}, context=shown) == 0
        assert _flags("is-blank(${asked})", {"asked": "x"}, context=shown) == 0
        assert _flags("is-blank(${asked})", {}) == 0  # can't tell: not blank


class TestRepeats:
    SUBMISSION = {
        "hh_size": "3",
        "members": [
            {"members/age": "30", "members/role": "head"},
            {"members/age": "140", "members/role": "child"},
            {"members/role": "other"},
        ],
    }

    def test_a_check_per_entry_flags_each_entry(self):
        run = _run("${age} > 100", self.SUBMISSION, message="Age is ${age}", roster="members")
        assert [hit.message for hit in run.hits] == ["Entry 2: Age is 140"]
        assert run.hits[0].entry == 2
        assert run.hits[0].field == "members/age"
        assert run.evaluated == 3 and run.unknown == 1

    def test_an_entry_reads_answers_outside_the_repeat(self):
        run = _run("${age} > ${hh_size} * 40", self.SUBMISSION, roster="members")
        assert [hit.entry for hit in run.hits] == [2]

    def test_aggregates_read_every_entry(self):
        assert _flags("sum(${age}) > 100", self.SUBMISSION) == 1
        assert _flags("count(${members}) = ${hh_size}", self.SUBMISSION) == 1
        assert _flags("count(${age}) = 2", self.SUBMISSION) == 1
        assert _flags("max(${age}) > 120 and min(${age}) = 30", self.SUBMISSION) == 1

    def test_a_repeat_with_no_entries(self):
        context = Context(repeat_questions=frozenset({"age"}))
        assert _flags("sum(${age}) = 0", {"members": []}, context=context) == 1
        assert _run("${age} > 1", {"members": []}, roster="members").evaluated == 0

    def test_a_repeat_question_outside_an_aggregate_is_unknown(self):
        run = _run("${age} > 100", self.SUBMISSION)
        assert run.hits == [] and run.unknown == 1


class TestMessages:
    def test_answers_and_computed_values(self):
        run = _run(
            "${kg} * ${price} > 1.5 * ${revenue}",
            {"kg": "1200", "price": "250", "revenue": "50000"},
            message="Sales add up to {${kg} * ${price}} AFN but revenue is ${revenue} AFN",
        )
        assert run.hits[0].message == "Sales add up to 300,000 AFN but revenue is 50,000 AFN"
        assert run.hits[0].values == {"kg": "1200", "price": "250", "revenue": "50000"}

    def test_missing_and_dont_know_answers_are_named(self):
        run = _run("${a} > 1", {"a": "2", "b": "-99"}, message="a=${a}, b=${b}, c=${c}, {${b} + 1}")
        assert run.hits[0].message == "a=2, b=don't know, c=blank, ?"

    def test_decimals_and_infinity(self):
        run = _run("${a} > 0", {"a": "2", "z": "0"}, message="{${a} div 3} and {${a} div ${z}}")
        assert run.hits[0].message == "0.67 and ∞"

    def test_message_reads_questions_the_formula_does_not(self):
        run = _run("${a} > 1", {"a": "2", "b": "x"}, message="b is ${b}")
        assert run.hits[0].values == {"a": "2", "b": "x"}

    def test_a_choice_shows_as_its_label(self):
        context = Context(
            dk_tokens={"dk"},
            choice_labels={
                "region": {"SO14": "Sool", "SO17": "Nugaal", "dk": "Don't know"},
                "year": {"2026": "2026"},
                "sex": {"1": "Female", "2": "Male"},
            },
        )

        def message(text, **answers):
            answers = {"a": "2", **answers}
            return _run("${a} > 1", answers, message=text, context=context).hits[0].message

        assert message("in ${region}", region="SO14") == "in Sool"
        assert message("in ${region}", region="SO14 SO17") == "in Sool, Nugaal"
        assert message("in ${region} {${region}}", region="SO14") == "in Sool Sool"
        # A code that is also a number is a code.
        assert message("${sex}, ${year}", sex="2", year="2026") == "Male, 2026"
        # An option the form no longer has, an answer typed instead, a question without options.
        assert message("in ${region}", region="SO99") == "in SO99"
        assert message("in ${region}", region="SO14 SO99") == "in Sool, SO99"
        assert message("in ${region}", region="near the sea") == "in near the sea"
        assert message("in ${place}", place="SO14") == "in SO14"
        assert message("in ${region}", region="dk") == "in don't know"

    def test_many_labels_are_cut_short(self):
        codes = {f"c{n}": f"A rather long option {n}" for n in range(20)}
        context = Context(choice_labels={"q": codes})
        shown = _run("${a} > 1", {"a": "2", "q": " ".join(codes)}, message="${q}", context=context)
        assert len(shown.hits[0].message) == 200 and shown.hits[0].message.endswith("…")

    def test_an_empty_message_falls_back_to_the_check_name(self):
        assert _run("${a} > 1", {"a": "2"}).hits[0].message == "Test check"

    @pytest.mark.parametrize("message", ["${a", "{${a} > ", "{foo(1)}", "value: {"])
    def test_broken_messages_are_refused(self, message):
        with pytest.raises(FormulaError):
            compile_template(message)


class TestFailures:
    def test_a_regex_that_is_too_long_is_an_error_not_a_flag(self):
        run = _run(f"regex(${{a}}, '{'a' * 300}')", {"a": "aaa"})
        assert run.hits == [] and "limited" in run.error

    def test_a_regex_that_backtracks_without_end_is_stopped(self):
        import time

        started = time.monotonic()
        run = _run("regex(${a}, '(a|aa)+$')", {"a": "a" * 60 + "b"})
        assert time.monotonic() - started < 1
        assert run.hits == [] and "took too long" in run.error

    def test_an_unreadable_regex_is_an_error_not_a_flag(self):
        run = _run("regex(${a}, '(')", {"a": "x"})
        assert run.hits == [] and "can't read the pattern" in run.error

    def test_deeply_nested_formulas_and_bad_references_are_refused(self):
        with pytest.raises(FormulaError, match=r"nested|many parts"):
            compile_formula("1+" * 1000 + "1")
        with pytest.raises(FormulaError, match="empty"):
            compile_formula("${   } = 'x'")
        with pytest.raises(FormulaError, match="question reference"):
            compile_formula("_ref0 = 'x' and ${a} = 'y'")

    def test_extreme_numbers_and_infinities_never_crash_or_hang(self):
        for formula in (
            "round(${a}, 100000000) > 0",
            "round(${a}, 400) > 0",
            "round(${a}, -400) > 0",
            "round(1 div 0, 0) > 0",
            "round(1, 1 div 0) > 0",
            "int(1 div 0) > 0",
            "(1 div 0) mod 2 > 0",
            f"${{a}} > {'9' * 310}",
        ):
            run = _run(formula, {"a": "1.5"})
            assert run.error is None

    def test_boolean_functions_compare_against_boolean_answers(self):
        assert _flags("${consent} = false()", {"consent": "false"}) == 1
        assert _flags("${consent} = false()", {"consent": False}) == 1
        assert _flags("${consent} = false()", {"consent": "true"}) == 0
        assert _flags("${consent} = true()", {"consent": "false"}) == 0
        assert _flags("${consent} = true()", {"consent": "true"}) == 1
        assert _flags("${consent} = true()", {"consent": True}) == 1
        assert _flags("${consent} = false()", {}) == 0

    def test_explicit_dont_know_choice_comparisons_match_without_judging_other_checks(self):
        assert _flags("${crop} = 'dont_know'", {"crop": "dont_know"}) == 1
        assert _flags("${crop} = 'dont_know'", {"crop": "maize"}) == 0
        assert _flags("selected(${crop}, 'dont_know')", {"crop": "dont_know"}) == 1
        assert _flags("selected(${crop}, 'maize')", {"crop": "dont_know"}) == 0
        assert _flags("not(selected(${crop}, 'maize'))", {"crop": "dont_know"}) == 0

    def test_xpath_backslashes_are_kept_verbatim(self):
        assert _flags(r"regex(${t}, '\bword\b')", {"t": "a word here"}) == 1
        assert _flags(r"regex(${t}, '\bword\b')", {"t": "swordfish"}) == 0
        assert _flags(r"contains(${t}, '\')", {"t": r"a\b"}) == 1

    def test_date_offsets_and_date_differences(self):
        assert _flags("${d} < today() - 7", {"d": "2026-12-01"}) == 1
        assert _flags("${d} < today() - 7", {"d": "2026-12-05"}) == 0
        assert _flags("${end} - ${start} > 30", {"start": "2026-01-01", "end": "2026-03-01"}) == 1

    def test_repeat_entry_omitted_fields_do_not_leak_sibling_entries(self):
        ctx = Context(
            dk_codes=[-99],
            dk_tokens={"dont_know"},
            repeat_questions=frozenset({"age", "role"}),
            question_repeats={"age": "members", "role": "members"},
        )
        submission = {
            "_attachments": [{"id": 999, "age": "500"}],
            "members": [
                {"members/role": "head"},  # age omitted
                {"members/age": "-99", "members/role": "spouse"},
            ],
        }
        assert _flags("${age} = ''", submission, roster="members", context=ctx) == 1
        assert _flags("coalesce(${age}, 0) = 0", submission, roster="members", context=ctx) == 1
        dk_run = _run("dont-know(${age})", submission, roster="members", context=ctx)
        assert [h.entry for h in dk_run.hits] == [2]
        msg_run = _run(
            "${role} = 'head'",
            submission,
            message="Age is ${age}",
            roster="members",
            context=ctx,
        )
        assert msg_run.hits[0].message == "Entry 1: Age is blank"
        assert msg_run.hits[0].values["age"] is None
        # sum() over a repeat with a DK entry is UNKNOWN, not a partial sum.
        assert _flags("sum(${age}) < 100", submission, context=ctx) == 0

    def test_if_short_circuits_and_message_braces_ignore_quotes(self):
        run = _run(
            "if(${ok} = 'yes', true(), regex(${a}, '(a|aa)+$'))",
            {"ok": "yes", "a": "a" * 60 + "b"},
            message="Brace: {if(contains(${ok}, '}'), 'has', 'none')}",
        )
        assert run.error is None and run.hits[0].message == "Brace: none"


def test_a_typed_dont_know_is_one_in_text_questions_only():
    context = Context(
        dk_text_answers={"ne sait pas"}, text_questions=frozenset({"why"}), today=date(2026, 12, 9)
    )
    answers = {"why": "Ne sait pas", "source": "ne sait pas"}
    assert _flags("dont-know(${why})", answers, context=context) == 1
    assert _flags("${why} != 'drought'", answers, context=context) == 0
    assert _flags("dont-know(${source})", answers, context=context) == 0
