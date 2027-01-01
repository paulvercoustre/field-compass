"""
Humanitarian standards: indicators asked and scored as they are defined, and
P-codes for administrative areas.

Each finding names the standard it goes by. What a team chose to do differently
on purpose is theirs to keep, so nothing here guesses: a module or a code is
recognised, or nothing is said (``linter/indicators.py``).
"""

import re
from collections.abc import Iterable
from datetime import date

from forms.schema import Choice, FormSchema, Question
from linter.dk import classify_choice
from linter.expressions import referenced_names
from linter.indicators import Module, asked_somewhere, modules, parts_in, weights
from linter.models import LintContext, LintFinding, finding_for
from linter.pcodes import area_of, looks_like_one, not_on_list
from linter.questions import (
    has_vocabulary,
    iter_answerable,
    normalize_text,
    question_search_text,
)
from linter.registry import lint_check

_LISTED = 8


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _some(items: list[str]) -> str:
    extra = len(items) - _LISTED
    return ", ".join(items[:_LISTED]) + (f" (+{extra} more)" if extra > 0 else "")


def _severity(module: Module) -> str:
    """Sure of a module that gives its name, less so of one known by its questions."""
    return "error" if module.named else "warning"


@lint_check("indicator_part_missing", severity="error", tags=("standards",))
def check_indicator_part_missing(schema: FormSchema, ctx: LintContext) -> Iterable[LintFinding]:
    del ctx
    for module in modules(schema):
        standard = module.standard
        missing = [
            part
            for part in standard.scored
            if part.key not in module.questions and not asked_somewhere(schema, standard, part)
        ]
        if not missing or module.unplaced:
            continue
        together = [
            f"`{question.name}` asks about {_and([asked[0].label, *(p.label for p in also)])} together."
            for question in module.questions.values()
            if (asked := parts_in(standard, question))
            and (also := [part for part in asked[1:] if part in missing])
        ]
        names = _and([part.label for part in missing])
        yield finding_for(
            "indicator_part_missing",
            _severity(module),
            question=module.first,
            message=f"The {standard.title} has no question of its own on {names}",
            details=" ".join(together) or None,
            why_it_matters=(
                f"The {standard.title} is worked out from {len(standard.scored)} questions, each "
                f"with its own weight. Without one, the score can't be calculated or compared "
                f"with other surveys. Source: {standard.source}."
            ),
            suggested_fix=(
                f"Ask separately on how many of the last 7 days: {names}."
                if together
                else f"Add a question for the last 7 days on {names}."
            ),
        )


@lint_check("indicator_recall", severity="error", tags=("standards",))
def check_indicator_recall(schema: FormSchema, ctx: LintContext) -> Iterable[LintFinding]:
    del ctx
    for module in modules(schema):
        recalls = module.recalls()
        if not recalls or 7 in recalls:
            continue
        said = _and([f"{days:g} days" if days > 1 else "24 hours" for days in sorted(recalls)])
        yield finding_for(
            "indicator_recall",
            _severity(module),
            question=module.first,
            message=f"The {module.standard.title} doesn't ask about the last 7 days",
            details=f"The questions or their heading mention {said}.",
            why_it_matters=(
                f"The {module.standard.title} counts days out of the last 7. Its cut-offs mean "
                f"nothing for another period. Source: {module.standard.source}."
            ),
            suggested_fix="Ask about the last 7 days.",
        )


@lint_check("indicator_days_over_7", severity="error", tags=("standards",))
def check_indicator_days(schema: FormSchema, ctx: LintContext) -> Iterable[LintFinding]:
    """A limit that lets more than 7 days through. No limit at all is ``unbounded_numeric``."""
    from pretest.expressions import Unreadable, holds, names_read

    del ctx
    for module in modules(schema):
        open_ended = []
        for question in module.questions.values():
            rule = question.constraint
            if not rule or question.type == "select_one" or names_read(rule):
                continue
            try:
                # An 8 is next to the 0 on many keypads.
                lets_through = holds(rule, lambda name: "", today=date.today(), current="8")
            except Unreadable:
                continue
            if lets_through:
                open_ended.append(question)
        if not open_ended:
            continue
        yield finding_for(
            "indicator_days_over_7",
            _severity(module),
            question=open_ended[0],
            message=f"The {module.standard.title} accepts more than 7 days",
            details=f"An answer of 8 passes in {_some([f'`{q.name}`' for q in open_ended])}.",
            why_it_matters=(
                f"The {module.standard.title} counts days out of the last 7, so a higher number is "
                f"a typing slip that inflates the score. Source: {module.standard.source}."
            ),
            suggested_fix=". >= 0 and . <= 7",
        )


@lint_check("indicator_weights", severity="error", tags=("standards",))
def check_indicator_weights(schema: FormSchema, ctx: LintContext) -> Iterable[LintFinding]:
    """A score worked out in the form with other weights than the standard's."""
    del ctx
    for module in modules(schema):
        standard = module.standard
        wrong: set[str] = set()
        for question in schema.questions:
            if question.type != "calculate" or not question.calculation or not question.name:
                continue
            if wrong & set(referenced_names(question.calculation)):
                wrong.add(question.name)
                continue  # what is wrong with the one it reads
            found = weights(schema, module, question.name)
            if found is None:
                continue
            due = {part.key: part.weight for part in standard.parts if part.key in found}
            name = question.name.lower()
            is_score = "score" in name or re.sub(r"[^a-z]", "", name) == standard.key
            # A plain total is often there to check that anything was answered.
            if len({weight for key, weight in found.items() if due[key]}) == 1 and not is_score:
                continue
            scale = sum(found.values()) / sum(due.values())
            off = [
                part
                for part in standard.parts
                if part.key in found
                and abs(found[part.key] - due[part.key]) > 1e-6
                and abs(found[part.key] - scale * due[part.key]) > 1e-6
            ]
            if not off:
                continue
            wrong.add(question.name)
            yield finding_for(
                "indicator_weights",
                "error" if is_score or module.named else "warning",
                question=question,
                message=f"The {standard.title} isn't calculated with its standard weights",
                details=" ".join(
                    f"{part.label[0].upper()}{part.label[1:]}: {found[part.key]:g} instead of "
                    f"{part.weight:g}."
                    for part in off
                ),
                why_it_matters=(
                    f"The weights are the same in every country, so that scores can be compared. "
                    f"Source: {standard.source}."
                ),
                suggested_fix=" + ".join(
                    f"${{{module.questions[part.key].name}}} * {part.weight:g}"
                    for part in standard.scored
                    if part.key in module.questions
                ),
            )


# --- P-codes -------------------------------------------------------------------

_PCODE_SOURCE = "OCHA, Global P-code List"
_AREAS = (
    "admin1", "admin2", "admin3", "admin4", "adm1", "adm2", "adm3", "adm4", "admin 1", "admin 2",
    "admin 3", "admin 4", "region", "province", "governorate", "state", "district", "county",
    "subcounty", "sub county", "woreda", "zone", "commune", "departement", "department",
    "municipality", "subdistrict", "sub district", "ward", "upazila", "union", "prefecture",
    "cercle", "wilaya", "provincia", "departamento", "municipio", "distrito", "estado",
)  # fmt: skip
_MOSTLY = 0.8
_ENOUGH = 3


def _areas(schema: FormSchema, question: Question) -> list[Choice]:
    """Its options, without "other" and "don't know"."""
    return [
        choice
        for choice in schema.choices_for(question)
        if not classify_choice(choice) and choice.name.lower() not in ("other", "autre", "otro")
    ]


def _goes_by_pcodes(codes: list[str]) -> bool:
    """Whether nearly all of a list is on OCHA's. One that isn't may be older, or a team's own."""
    known = sum(area_of(code) is not None for code in codes)
    return known >= max(_ENOUGH, _MOSTLY * len(codes))


def _asked_areas(schema: FormSchema) -> list[Question]:
    return [
        question
        for question in iter_answerable(schema)
        if question.type == "select_one"
        and question.list_name
        and has_vocabulary(question_search_text(question), _AREAS)
    ]


@lint_check("pcode_inconsistent", severity="warning", tags=("standards", "pcodes"))
def check_pcode_inconsistent(schema: FormSchema, ctx: LintContext) -> Iterable[LintFinding]:
    """In a list that goes by P-codes, what doesn't match OCHA's."""
    done = set()
    for question in _asked_areas(schema):
        if question.list_name in done:
            continue
        done.add(question.list_name)
        areas = _areas(schema, question)
        if not _goes_by_pcodes([choice.name for choice in areas]):
            continue
        labels: dict[str, set[str]] = {}
        for choice in areas:
            labels.setdefault(choice.name, set()).add(choice.label_for(ctx.language))
        problems = [
            f"{what}: {_some(codes)}."
            for what, codes in (
                ("Not on OCHA's list", [f"`{c}`" for c in not_on_list(list(labels))]),
                (
                    "Used for several areas",
                    [f"`{code}`" for code, names in labels.items() if len(names) > 1],
                ),
                ("Code of another area", _swapped(areas)),
                ("In another area on OCHA's list", _strays(areas)),
            )
            if codes
        ]
        if problems:
            yield finding_for(
                "pcode_inconsistent",
                "warning",
                question=question,
                message="Some P-codes look wrong",
                details=" ".join([f"In the list `{question.list_name}`.", *problems]),
                why_it_matters=(
                    "P-codes join survey data to maps, population figures and other surveys. An "
                    f"area with a wrong code is lost in the join. Source: {_PCODE_SOURCE}."
                ),
                suggested_fix=(
                    "Compare these options with the P-code list on HDX: "
                    "https://data.humdata.org/dataset/global-pcodes"
                ),
            )


def _swapped(areas: list[Choice]) -> list[str]:
    """
    Options labelled with the name of another area of the same list. A name that is
    only spelled differently says nothing.
    """
    on_list = {choice.name: area for choice in areas if (area := area_of(choice.name))}
    called: dict[str, set[str]] = {}
    for code, area in on_list.items():
        called.setdefault(normalize_text(area.name), set()).add(code)
    found = []
    for choice in areas:
        if choice.name not in on_list or not on_list[choice.name].name:
            continue
        names = {normalize_text(label) for label in choice.label.values()} - {""}
        if normalize_text(on_list[choice.name].name) in names:
            continue
        # Two areas can share a name: then it can't be told which is meant.
        meant = {code for name in names for code in called.get(name, ())}
        if len(meant) == 1:
            found.append(f"`{choice.name}` ({choice.label_for()} is `{meant.pop()}`)")
    return found


def _strays(areas: list[Choice]) -> list[str]:
    """Areas the form lists under one area and OCHA under another."""
    found = {}
    for choice in areas:
        area = area_of(choice.name)
        for value in choice.columns().values():
            parent = area_of(value)
            if (
                area
                and parent
                and parent.code.count(".") < area.code.count(".")
                and not area.is_in(parent)
            ):
                found[choice.name] = f"`{choice.name}` under `{value}`"
    return list(found.values())


@lint_check("no_pcodes", severity="info", tags=("standards", "pcodes"))
def check_no_pcodes(schema: FormSchema, ctx: LintContext) -> Iterable[LintFinding]:
    """Administrative levels chosen one within the other, with codes of the team's own."""
    del ctx
    asked = {question.name: question for question in _asked_areas(schema)}
    cascade: dict[str, Question] = {}
    for question in asked.values():
        for name in referenced_names(str(question.raw.get("choice_filter") or "")):
            if parent := asked.get(name.rsplit("/", 1)[-1]):
                cascade |= {parent.name: parent, question.name: question}
    if not cascade:
        return
    areas = [choice for question in cascade.values() for choice in _areas(schema, question)]
    # Digits may be the statistics office's own codes, and a column may carry the P-codes.
    if (
        not areas
        or sum(choice.name.isdigit() for choice in areas) > len(areas) / 2
        or any(looks_like_one(choice.name) for choice in areas)
        or any("pcode" in re.sub(r"[^a-z]", "", key.lower()) for c in areas for key in c.columns())
        or any("pcode" in name.lower().replace("_", "") for name in _names(schema))
    ):
        return
    first = next(iter(cascade.values()))
    yield finding_for(
        "no_pcodes",
        "info",
        question=first,
        message="Administrative areas have no P-codes",
        details=f"Asked in {_and([f'`{name}`' for name in cascade])}.",
        why_it_matters=(
            "P-codes are the codes humanitarian organisations share for administrative areas. They "
            "join survey data to maps, population figures and other surveys without matching "
            f"spellings. Source: {_PCODE_SOURCE}."
        ),
        suggested_fix=(
            "Where the country has them, use the P-codes on HDX as the option names: "
            "https://data.humdata.org/dataset/global-pcodes"
        ),
    )


def _names(schema: FormSchema) -> Iterable[str]:
    return (question.name for question in schema.questions if question.name)
