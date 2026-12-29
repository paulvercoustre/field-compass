"""
Skip-logic and flow checks.

Whether the form's own logic holds together: questions that can still be
reached after an answer that should have ended the interview.
"""

from collections.abc import Iterable
from datetime import date

from forms.schema import Choice, FormSchema, Question
from linter.models import LintContext, LintFinding, finding_for
from linter.questions import (
    has_vocabulary,
    is_for_enumerator,
    iter_answerable,
    normalize_text,
    question_search_text,
)
from linter.registry import lint_check

CONSENT_TOKENS = (
    "consent",
    "consent given",
    "informed consent",
    "respondent consent",
    "consentement",
    "consentimiento",
    "consentimento",
)

_MEDIA_TOKENS = ("photo", "picture", "image", "recording", "record", "recorded", "audio", "video")
# Asked of someone who refused, or of no one: why, thanks, and where the enumerator stood.
_AFTERWARDS_TOKENS = ("refus", "refuse", "refused", "refusal", "reason", "why", "end of interview")

# Types that collect something substantive even without `required`.
_SUBSTANTIVE_TYPES = frozenset({"text", "integer", "decimal"})

_AGREES = frozenset(
    {"yes", "y", "oui", "si", "sim", "1", "true", "agree", "agreed", "agrees", "accept", "accepts"}
)

_SAMPLE_LIMIT = 6


def _consent_question(schema: FormSchema) -> Question | None:
    for question in iter_answerable(schema):
        text = question_search_text(question)
        if (
            question.type == "select_one"
            and has_vocabulary(text, CONSENT_TOKENS)
            and not has_vocabulary(text, _MEDIA_TOKENS)
        ):
            return question
    return None


def _means_yes(choice: Choice) -> bool:
    words = [normalize_text(text).split() for text in (choice.name, *choice.label.values())]
    return any(said and said[0] in _AGREES for said in words) or any(
        said[:2] == ["i", "agree"] for said in words
    )


def _asked_after(schema: FormSchema, consent: Question, answer: str) -> set[str]:
    """
    The questions still asked when consent gets this answer and nothing else is
    answered: an interview, so that logic through calculations counts too.
    """
    # Here, not above: the pre-test reads the linter's modules.
    from pretest.interview import Form, Interviewer
    from pretest.respondents import Played

    interviewer = Interviewer(Form(schema), date.today())
    shown = interviewer.run(Played({consent.name: answer})).shown
    return shown - {name for name, _ in interviewer.unreadable}


@lint_check("consent_does_not_gate", severity="error", tags=("flow", "consent", "form_logic"))
def check_consent_does_not_gate(schema: FormSchema, ctx: LintContext) -> Iterable[LintFinding]:
    """
    Questions asked whatever the answer to the consent question.

    Only questions after it are considered, and only the ones a refusal would
    leave standing: required items, and free-text or numeric items that collect
    something substantive regardless. The enumerator's own notes don't count.
    """
    del ctx
    consent = _consent_question(schema)
    if consent is None:
        return []
    codes = list(dict.fromkeys(choice.name for choice in schema.choices_for(consent)))
    if len(codes) < 2:
        return []  # there is no way to refuse
    names = [question.name for question in iter_answerable(schema)]
    later = set(names[names.index(consent.name) + 1 :])
    about_them = [
        question
        for question in iter_answerable(schema)
        if question.name in later
        and (question.required or question.type in _SUBSTANTIVE_TYPES)
        and question.type not in ("geopoint", "image", "photo")
        and not is_for_enumerator(question)
        and not has_vocabulary(question_search_text(question), _AFTERWARDS_TOKENS)
    ]
    # Whichever option means no: a gate leaves less standing after that one.
    ungated = min(
        (
            [question for question in about_them if question.name in shown]
            for shown in (_asked_after(schema, consent, code) for code in codes)
        ),
        key=len,
    )
    if not ungated:
        return []

    agrees = next((c.name for c in schema.choices_for(consent) if _means_yes(c)), None)
    condition = f"`relevant` = `${{{consent.name}}} = '{agrees}'`" if agrees else "a `relevant`"
    sample = ", ".join(question.name for question in ungated[:_SAMPLE_LIMIT])
    extra = "" if len(ungated) <= _SAMPLE_LIMIT else f" (+{len(ungated) - _SAMPLE_LIMIT} more)"
    return [
        finding_for(
            "consent_does_not_gate",
            "error",
            question=consent,
            message="Questions still appear after consent is refused",
            details=(
                f"Consent (`{consent.name}`) does not gate later questions. "
                f"A refusal still leaves these required or substantive: {sample}{extra}."
            ),
            why_it_matters=(
                "If consent is refused the interview should stop. Questions that "
                "keep appearing collect data the respondent did not agree to give, "
                "and the consent check Field Compass runs cannot tell a clean "
                "refusal from an interview that continued."
            ),
            suggested_fix=(
                f"Add {condition} to the questions that follow, or to a group holding those "
                "questions."
            ),
        )
    ]
