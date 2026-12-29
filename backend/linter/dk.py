"""
Don't-know / refused / not-applicable / none detection.

The codes a form uses for these answers are what the DK rate is computed from
(``etl/dk_utils.py``), so the linter has to recognise them without being told
what they are. Recognition runs in three layers, cheapest first:

1. **Keywords** — ``dont know``, ``ne sais pas``, ``refused`` anywhere on token
   boundaries; short codes like ``dk`` and ``na`` only as the whole value,
   because matched anywhere they fire on ``national`` and ``nap time``.
2. **Abbreviation edges** — a leading or trailing ``dk`` token, so ``dk_smtg``
   and ``hh_size_dk`` are found rather than missed for not matching exactly.
3. **Fuzzy match** — catches typos (``refusd``, ``dont knwo``) at a threshold
   high enough that near-neighbours of real answers (``refugee``, ``no one``)
   do not match.

The four meanings are kept apart. A ``none`` option and a ``dk`` option are
different answers, and treating them as one convention reported every form
that had both as inconsistently coded.
"""

import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache

from forms.schema import Choice, FormSchema, Question
from linter.questions import SELECT_TYPES, normalize_text

DONT_KNOW = "dont_know"
REFUSED = "refused"
NOT_APPLICABLE = "not_applicable"
NONE = "none"

# Report order, and the wording used in findings.
CATEGORY_LABELS: dict[str, str] = {
    DONT_KNOW: "don't know",
    REFUSED: "refused",
    NOT_APPLICABLE: "not applicable",
    NONE: "none",
}

# Numeric sentinels. #32 asks that a form mixing these be reported, so they all
# read as don't-know rather than being split across categories by code.
NUMERIC_CONVENTIONS = frozenset({"-99", "99", "98", "-98", "999", "-999", "9999"})

# Words and word sequences, matched anywhere on token boundaries in the choice
# name or any of its labels: "no" never matches inside "none", and "not know"
# matches "does not know".
_PHRASES: dict[str, tuple[str, ...]] = {
    DONT_KNOW: (
        "dont know",
        "do not know",
        "not know",
        "doesnt know",
        "does not know",
        "unknown",
        "no sabe",
        "ne sais pas",
    ),
    REFUSED: (
        "refused",
        "refuse",
        "refusal",
        "no answer",
        "no response",
        "prefer not to say",
        "prefer not to answer",
        "declined",
        "declined to answer",
    ),
    NOT_APPLICABLE: (
        "not applicable",
        "does not apply",
    ),
    NONE: (
        "none",
        "none of the above",
        "none of these",
        "nothing",
    ),
}

# Short codes, matched only as the whole value. Allowed to appear anywhere,
# `na` would fire on "national" and `nap` on "nap time".
_ABBREVIATIONS: dict[str, str] = {
    "dk": DONT_KNOW,
    "dnk": DONT_KNOW,
    "nsp": DONT_KNOW,
    "na": NOT_APPLICABLE,
    "n a": NOT_APPLICABLE,
    "nap": NOT_APPLICABLE,
}

# The subset specific enough to still count when glued to a question name:
# `dk_smtg`, `hh_size_dk`. `rf` was left out — `rf_maize` is rainfed maize.
_EDGE_ABBREVIATIONS: dict[str, str] = {
    "dk": DONT_KNOW,
    "dnk": DONT_KNOW,
    "nsp": DONT_KNOW,
    "na": NOT_APPLICABLE,
}

# Where one answer ends and its gloss begins.
_PARTS = re.compile(r"[/,;:.()\[\]\u2013\u2014|]|\s-\s|\bor\b", re.I)

# Words that add nothing to "refused", "none" or "don't know".
_FILLER = frozenset(
    """
    i we he she they it you respondent participant person to the a an of at all any this that
    these those above them answer answers answered answering respond say said tell question
    is was be has have had does do did not or and option options apply applies applicable
    know dont doesnt wants want sure provide give given information data mentioned listed
    selected other others specify
    """.split()  # noqa: SIM905 -- words, read as words
)
# Phrases that stay what they are with something after them.
_OPENINGS = frozenset({"dont know", "do not know", "doesnt know", "does not know"})

# Above `refused`/`refugee` (0.857) and `none`/`no one` (0.8), below the
# distance an actual typo introduces.
_FUZZY_THRESHOLD = 0.88

# Shorter than this, an edit is as likely to be a different word as a typo.
_FUZZY_MIN_LENGTH = 4


@dataclass(frozen=True)
class SpecialOccurrence:
    """One choice that means don't-know, refused, not-applicable, or none."""

    category: str
    convention: str
    question_path: str
    list_name: str
    choice_name: str


def _is_numeric_sentinel(name: str) -> bool:
    return name.strip() in NUMERIC_CONVENTIONS


def _contains_phrase(text: str, phrase: str) -> bool:
    """Whole-token containment, so `no` does not match inside `none`."""
    return f" {phrase} " in f" {text} "


@lru_cache(maxsize=262144)
def _fuzzy_matches(text: str, phrase: str) -> bool:
    """
    Whether ``text`` is a typo of ``phrase``.

    A full ``ratio()`` is slow, and a form makes hundreds of thousands of
    these comparisons -- every option, in every language, against every
    phrase -- which made the form check take most of a minute. Words repeat
    across options, so results are cached; and almost all of
    them are settled by bounds that never undercount: the ratio cannot exceed
    what the two lengths allow, nor what the letters they share allow
    (``quick_ratio``). Only the few left get the full comparison, so the
    result is exactly what ``ratio()`` alone would give.
    """
    text_length, phrase_length = len(text), len(phrase)
    if text_length < _FUZZY_MIN_LENGTH or phrase_length < _FUZZY_MIN_LENGTH:
        return False
    total = text_length + phrase_length
    if 2 * min(text_length, phrase_length) / total < _FUZZY_THRESHOLD:
        return False
    text_letters = _letters(text)
    shared = sum(min(count, text_letters[letter]) for letter, count in _letters(phrase).items())
    if 2 * shared / total < _FUZZY_THRESHOLD:
        return False
    return SequenceMatcher(None, text, phrase).ratio() >= _FUZZY_THRESHOLD


@lru_cache(maxsize=65536)
def _letters(text: str) -> Counter[str]:
    """Letter counts, for the shared-letters bound (``quick_ratio``) above."""
    return Counter(text)


def classify_text(value: str | None) -> str | None:
    """
    The category ``value`` expresses, or None when it reads as a real answer.

    Cached: forms repeat the same options (yes, no, don't know) across many
    lists, and the checks, the DK suggestions and re-runs all classify them.
    """
    return _classify_text(value or "")


@lru_cache(maxsize=65536)
def _classify_text(value: str) -> str | None:
    """
    Uncached :func:`classify_text`.

    Categories are tested in :data:`CATEGORY_LABELS` order, so a label reading
    "Don't know / refused" is reported as don't-know.
    """
    # Tested before normalizing, which strips the sign that tells `-99` and
    # `99` apart.
    if _is_numeric_sentinel(value):
        return DONT_KNOW

    normalized = normalize_text(value)
    if not normalized:
        return None

    if normalized in _ABBREVIATIONS:
        return _ABBREVIATIONS[normalized]

    # "Don't know / not sure", "None, no mechanism used": one part saying it is enough.
    parts = [part for text in _PARTS.split(value) if (part := normalize_text(text))]
    parts.append(normalized)
    for category in CATEGORY_LABELS:
        if any(_says(part, phrase) for part in parts for phrase in _PHRASES[category]):
            return category

    # A code only: in a label, `na` is a word in several languages.
    if " " not in value.strip():
        tokens = normalized.split()
        # Both edges, settled in category order like everything above, so
        # `dk_na` is always don't-know. Iterating a set of the two edges let the
        # answer change from one server start to the next.
        edge_categories = {_EDGE_ABBREVIATIONS.get(tokens[0]), _EDGE_ABBREVIATIONS.get(tokens[-1])}
        for category in CATEGORY_LABELS:
            if category in edge_categories:
                return category

    matches: set[str] = set()
    for part in dict.fromkeys(parts):
        matches |= {p for p in _phrases_of_length(len(part)) if _fuzzy_matches(part, p)}
        # A misspelt word on its own, or with nothing but filler around it.
        words = [word for word in part.split() if word not in _FILLER]
        if len(words) == 1:
            matches |= _fuzzy_word_matches(words[0])
    for category in CATEGORY_LABELS:
        for phrase in _PHRASES[category]:
            if phrase in matches:
                return category

    return None


def _says(text: str, phrase: str) -> bool:
    """
    Whether a text says no more than a phrase. "Unknown armed men" is a real
    answer, and so are "Burn refuse" and "Refused entry at the border": the
    words around the phrase have to be filler.
    """
    if not _contains_phrase(text, phrase):
        return False
    around = f" {text} ".replace(f" {phrase} ", " ", 1).split()
    if all(word in _FILLER for word in around):
        return True
    # "Don't know the amount" says it too; a long sentence after it says more.
    return phrase in _OPENINGS and len(around) <= 2 and text.startswith((phrase, f"i {phrase}"))


_ALL_PHRASES = tuple(phrase for phrases in _PHRASES.values() for phrase in phrases)


@lru_cache(maxsize=256)
def _phrases_of_length(length: int, one_word: bool = False) -> tuple[str, ...]:
    """
    The phrases a text of ``length`` could be a typo of.

    Two strings whose lengths differ too much cannot reach the threshold
    (the first bound in :func:`_fuzzy_matches`), so most phrases are never
    compared at all.
    """
    return tuple(
        phrase
        for phrase in _ALL_PHRASES
        if (not one_word or " " not in phrase)
        and 2 * min(length, len(phrase)) / (length + len(phrase)) >= _FUZZY_THRESHOLD
    )


@lru_cache(maxsize=65536)
def _fuzzy_word_matches(word: str) -> frozenset[str]:
    """The one-word phrases ``word`` is a typo of; cached, as words repeat."""
    return frozenset(
        phrase
        for phrase in _phrases_of_length(len(word), one_word=True)
        if _fuzzy_matches(word, phrase)
    )


def classify_choice(choice: Choice) -> str | None:
    """
    The category this choice expresses.

    The stored name is read first: it is what submissions contain, and it is
    the more deliberate of the two. Labels are the fallback for forms that
    code by number.

    A numeric sentinel is the exception: ``98`` is "refused" on some forms and
    "don't know" on others, and 99 is as often "Other": its label decides.
    Only an unlabelled sentinel defaults to don't-know.
    """
    if _is_numeric_sentinel(choice.name):
        for label in choice.label.values():
            category = classify_text(label)
            if category is not None:
                return category
        words = [text for text in map(normalize_text, choice.label.values()) if text]
        said = [text for text in words if text != normalize_text(choice.name)]
        return None if said else DONT_KNOW
    for value in (choice.name, *choice.label.values()):
        category = classify_text(value)
        if category is not None:
            return category
    return None


def exclusive_choices(schema: FormSchema, question: Question) -> list[Choice]:
    """
    Choices that should not be selectable alongside a real answer.

    All four categories qualify: "none of the above" ticked with a real option
    is as unusable a response as "don't know" ticked with one.
    """
    if question.type not in SELECT_TYPES:
        return []
    return [
        choice for choice in schema.choices_for(question) if classify_choice(choice) is not None
    ]


def convention_for(choice: Choice) -> str:
    """
    The code this choice is stored as — what a submission will actually carry.

    Numeric codes keep their sign and digits (``-99`` and ``999`` are different
    conventions). Names are lowercased. A choice matched on its label still
    reports the name, because that is the value the DK rate has to be told to
    look for.
    """
    name = choice.name.strip()
    if _is_numeric_sentinel(name):
        return name
    return name.lower()


def iter_special_occurrences(schema: FormSchema) -> Iterator[SpecialOccurrence]:
    """Every select choice in the form that carries one of the four meanings."""
    seen: set[tuple[str, str]] = set()
    for question in schema.questions:
        if question.type not in SELECT_TYPES or not question.list_name:
            continue
        for choice in schema.choices_for(question):
            category = classify_choice(choice)
            if category is None:
                continue
            key = (question.path, choice.name)
            if key in seen:
                continue
            seen.add(key)
            yield SpecialOccurrence(
                category=category,
                convention=convention_for(choice),
                question_path=question.path,
                list_name=question.list_name,
                choice_name=choice.name,
            )


def group_conventions(schema: FormSchema) -> dict[str, dict[str, list[SpecialOccurrence]]]:
    """Occurrences by category, then by the code they are stored as."""
    grouped: dict[str, dict[str, list[SpecialOccurrence]]] = {}
    for occurrence in iter_special_occurrences(schema):
        by_convention = grouped.setdefault(occurrence.category, {})
        by_convention.setdefault(occurrence.convention, []).append(occurrence)
    return grouped


@dataclass(frozen=True)
class DontKnowCode:
    """A stored code that means don't-know, and where the form offers it."""

    name: str
    label: str
    lists: tuple[str, ...]


def dont_know_codes(schema: FormSchema) -> list[DontKnowCode]:
    """
    Every don't-know code the form's questions offer, once each, in form order.

    This is what "Don't know — answer options" is pre-filled from, and it is
    built from the same occurrences ``inconsistent_dk_coding`` reads, so the
    two cannot disagree: every code that check lists is pre-selected, and
    nothing else is. Names are compared ignoring case, as the DK rate does.
    """
    found: dict[str, tuple[str, str, list[str]]] = {}
    for occurrence in iter_special_occurrences(schema):
        if occurrence.category != DONT_KNOW:
            continue
        key = occurrence.choice_name.strip().lower()
        if key not in found:
            choice = next(
                item
                for item in schema.choices_by_list.get(occurrence.list_name, [])
                if item.name == occurrence.choice_name
            )
            found[key] = (choice.name.strip(), choice.label_for(), [])
        lists = found[key][2]
        if occurrence.list_name not in lists:
            lists.append(occurrence.list_name)
    return [
        DontKnowCode(name=name, label=label, lists=tuple(lists))
        for name, label, lists in found.values()
    ]
