"""Shared question classification used by several checks."""

import unicodedata
from collections.abc import Iterator
from re import compile as re_compile

from forms.schema import GROUP_CLOSE_TYPES, GROUP_OPEN_TYPES, FormSchema, Question

# Rows that are never answered. Metadata types are filled by Collect itself.
STRUCTURAL_TYPES = GROUP_OPEN_TYPES | GROUP_CLOSE_TYPES
METADATA_TYPES = frozenset(
    {
        "start",
        "end",
        "today",
        "audit",
        "deviceid",
        "subscriberid",
        "simserial",
        "phonenumber",
        "username",
        "email",
        "start-geopoint",
        "background-audio",
        "calculate",
        "note",
        "acknowledge",
        "hidden",
    }
)
NUMERIC_TYPES = frozenset({"integer", "decimal"})
SELECT_TYPES = frozenset({"select_one", "select_multiple", "rank"})
DATE_TYPES = frozenset({"date", "datetime", "today"})

_WORD = re_compile(r"[a-z0-9]+")


def normalize_text(value: str | None) -> str:
    """Lowercase, no accents, punctuation to spaces — for vocabulary matching."""
    if not value:
        return ""
    if not value.isascii():
        letters = unicodedata.normalize("NFKD", value.replace("\u2019", "'"))
        value = "".join(letter for letter in letters if not unicodedata.combining(letter))
    return " ".join(_WORD.findall(value.lower().replace("'", "")))


def question_search_text(question: Question) -> str:
    """Name, path tail, and every label, normalized into one string."""
    parts = [question.name, question.path.rsplit("/", 1)[-1], *question.label.values()]
    return " ".join(normalize_text(part) for part in parts if part)


def has_vocabulary(text: str, tokens: tuple[str, ...]) -> bool:
    """True when any token appears as a whole word (or multi-word phrase)."""
    if not text:
        return False
    padded = f" {text} "
    return any(f" {normalize_text(token)} " in padded for token in tokens if token)


# Who conducts the interview, in the languages forms come in most.
_ENUMERATOR = (
    "enumerator",
    "enum",
    "interviewer",
    "surveyor",
    "data collector",
    "field officer",
    "field agent",
    "field worker",
    "fieldworker",
    "enqueteur",
    "enquetrice",
    "encuestador",
    "encuestadora",
    "entrevistador",
    "entrevistadora",
    "inquiridor",
)
# What a question addressed to the enumerator, or about them, asks for instead of who they are.
_NOT_WHO = (
    "comment",
    "comments",
    "note",
    "notes",
    "observation",
    "observations",
    "observe",
    "remark",
    "remarks",
    "feedback",
    "impression",
    "impressions",
    "opinion",
    "describe",
    "write",
    "saw",
    "gender",
    "sex",
    "age",
    "phone",
    "commentaire",
    "commentaires",
    "remarque",
    "remarques",
    "comentario",
    "comentarios",
    "observacion",
    "observaciones",
    "observacoes",
    "sexe",
    "sexo",
)

_NOTES = ("comment", "comments", "note", "notes", "observation", "observations", "remark", "remarks",
    "commentaire", "commentaires", "remarque", "remarques", "comentario", "comentarios",
    "observacion", "observaciones", "observacoes")  # fmt: skip
_MAX_NOTES_LABEL = 3  # words, as in "Any other comments"


def asks_for_enumerator(question: Question) -> bool:
    """Whether a question records who conducts the interview, not something they noticed."""
    text = question_search_text(question)
    return has_vocabulary(text, _ENUMERATOR) and not has_vocabulary(text, _NOT_WHO)


def is_for_enumerator(question: Question) -> bool:
    """
    Whether a question is the enumerator's to answer: who they are, or their notes.
    "Comments" alone is a box for notes. "What is your opinion of ..." is not, nor is
    "What comments do you have on the services you received?".
    """
    if has_vocabulary(question_search_text(question), _ENUMERATOR):
        return True
    labels = [normalize_text(label) for label in question.label.values() if label]
    return (
        question.type == "text"
        and not question.required
        and any(has_vocabulary(label, _NOTES) for label in labels or [question.name])
        and all(len(label.split()) <= _MAX_NOTES_LABEL for label in labels)
    )


def is_answerable(question: Question) -> bool:
    """A row a respondent (or enumerator) actually fills in."""
    if not question.name or question.is_structural:
        return False
    return question.type not in METADATA_TYPES and question.type not in STRUCTURAL_TYPES


def iter_answerable(schema: FormSchema) -> Iterator[Question]:
    for question in schema.questions:
        if is_answerable(question):
            yield question


def is_valid_rule_identifier(name: str) -> bool:
    """simpleeval can only bind names that are valid Python identifiers."""
    return bool(name) and name.isidentifier()


def _raw_list(value: object) -> list[str]:
    """A stored column that may hold a list or a single string."""
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item or "").strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _path_prefixes(group_path: str) -> list[str]:
    parts = [part for part in group_path.split("/") if part]
    return ["/".join(parts[: index + 1]) for index in range(len(parts))]


def enclosing_relevants(schema: FormSchema, question: Question) -> list[str]:
    """
    ``relevant`` expressions of every group and repeat around ``question``.

    A form gated on consent usually puts the condition on a group, not on each
    question inside it. Read from the group rows when the schema has them (an
    API payload), and from the ``group_relevant`` column the create/settings
    screens store, because the stored sheet rows drop group markers.
    """
    relevants = _raw_list((question.raw or {}).get("group_relevant"))
    if question.group_path:
        prefixes = set(_path_prefixes(question.group_path))
        for row in schema.questions:
            if (
                row.type in GROUP_OPEN_TYPES
                and row.path in prefixes
                and row.relevant
                and row.relevant not in relevants
            ):
                relevants.append(row.relevant)
    return relevants


def container_names(schema: FormSchema) -> set[str]:
    """
    Names of groups and repeats, which ``${...}`` may legitimately reference.

    ``count(${hh_roster})`` names a repeat, not a question. Stored sheet rows
    have no group markers, so the names are also recovered from the
    ``roster_name`` and ``group_path`` columns written alongside each row.
    """
    names: set[str] = set()
    for question in schema.questions:
        raw = question.raw or {}
        if question.type in GROUP_OPEN_TYPES and question.name:
            names.add(question.name)
        if question.repeat_name:
            names.add(question.repeat_name)
        names.update(_raw_list(raw.get("roster_name")))
        for group_path in (question.group_path, *_raw_list(raw.get("group_path"))):
            names.update(part for part in (group_path or "").split("/") if part)
    return names


def headline_label(question: Question, language: str | None = None, limit: int = 60) -> str:
    """A question's label in ``language``, shortened to fit a finding headline."""
    label = " ".join(question.label_for(language).split())
    return label if len(label) <= limit else label[: limit - 1].rstrip() + "…"
