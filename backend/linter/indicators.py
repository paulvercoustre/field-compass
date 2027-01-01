"""
Standard indicator modules in a form: the Food Consumption Score (FCS) and the
reduced Coping Strategies Index (rCSI), as WFP defines them.

A module is recognised only when most of its questions are there, count days,
and say what they are: by their names or a heading, or by asking on how many
days something was eaten or done. A team may well ask about food in its own way,
and that is no mistake.

Sources:
- FCS: WFP, Food Consumption Score guidance note, April 2024
  https://docs.wfp.org/api/documents/WFP-0000158062/download
- rCSI: WFP indicator compendium, indicator 3, August 2023
  https://docs.wfp.org/api/documents/WFP-0000147697/download
"""

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from forms.schema import FormSchema, Question
from linter.questions import NUMERIC_TYPES, has_vocabulary, iter_answerable, normalize_text


@dataclass(frozen=True)
class Part:
    """One question of a standard: what it is about and its weight in the score."""

    key: str
    label: str
    weight: float
    # How it is named in the standard's own forms, letters and digits only.
    names: tuple[str, ...]
    # How its label puts it.
    words: tuple[str, ...]


@dataclass(frozen=True)
class Standard:
    key: str
    title: str
    source: str
    titles: tuple[str, ...]  # how a heading names it
    doing: tuple[str, ...]  # what its questions count the days of
    parts: tuple[Part, ...]
    # Of the scored parts, how many make it this module and not another.
    at_least: int

    @property
    def scored(self) -> tuple[Part, ...]:
        return tuple(part for part in self.parts if part.weight)


FCS = Standard(
    "fcs",
    "Food Consumption Score",
    "WFP, Food Consumption Score guidance note, 2024",
    ("food consumption score", "score de consommation alimentaire", "puntaje de consumo de alimentos"),
    ("eat", "ate", "eaten", "consume", "consumed", "consumption", "mange", "manger", "consomme", "consommation", "comio", "comieron", "consumio", "consumo"),
    (
        Part("staples", "cereals, roots and tubers", 2, ("stap", "cereal", "grain", "starch"), ("cereal", "cereals", "grain", "grains", "staple", "staples", "tuber", "tubers", "rice", "bread", "maize", "cereales", "tubercules", "tuberculos")),
        Part("pulses", "pulses and nuts", 3, ("puls", "legum", "bean"), ("pulse", "pulses", "legume", "legumes", "beans", "lentils", "nuts", "legumineuses", "haricots", "noix", "legumbres", "frijoles", "leguminosas")),
        Part("dairy", "milk and dairy products", 4, ("dairy", "milk"), ("milk", "dairy", "yogurt", "yoghurt", "lait", "laitiers", "leche", "lacteos")),
        Part("protein", "meat, fish and eggs", 4, ("fcspr", "meat", "protein"), ("meat", "fish", "eggs", "poultry", "viande", "poisson", "oeufs", "carne", "pescado", "huevos")),
        Part("vegetables", "vegetables", 1, ("veg",), ("vegetable", "vegetables", "legumes verts", "feuilles", "verduras", "hortalizas")),
        Part("fruit", "fruit", 1, ("frui",), ("fruit", "fruits", "fruta", "frutas")),
        Part("oil", "oils and fats", 0.5, ("fcsfat", "oil", "fats"), ("oil", "oils", "fat", "fats", "butter", "ghee", "huile", "huiles", "graisse", "beurre", "aceite", "grasa", "mantequilla")),
        Part("sugar", "sugar and sweets", 0.5, ("sugar", "sweet"), ("sugar", "sugary", "sweets", "honey", "sucre", "sucreries", "azucar", "dulces")),
        Part("condiments", "condiments", 0, ("cond", "spice"), ("condiment", "condiments", "spice", "spices", "epices", "condimentos", "especias")),
    ),
    6,
)  # fmt: skip

RCSI = Standard(
    "rcsi",
    "reduced Coping Strategies Index",
    "WFP, indicator compendium, rCSI, 2023",
    ("reduced coping strategies index", "reduced coping strategy index", "rcsi", "indice reduit des strategies de survie"),
    ("rely", "borrow", "limit", "reduce", "restrict", "cope", "emprunter", "reduire", "limiter", "reducir", "limitar", "pedir"),
    (
        Part("adults", "adults eating less so that children can eat", 3, ("mealadult", "adult"), ("adult", "adults", "adultes", "adultos")),
        Part("meals", "fewer meals in a day", 1, ("mealnb", "mealnum", "nbmeal"), ("number of meals", "fewer meals", "nombre de repas", "numero de comidas")),
        Part("portions", "smaller portions", 1, ("mealsize", "portion"), ("portion", "portions", "size of meals", "meal size", "porciones")),
        Part("borrowing", "borrowing food or relying on help", 2, ("borrow",), ("borrow", "borrowed", "emprunter", "emprunte", "prestado", "prestados")),
        Part("cheaper", "less preferred and less expensive food", 1, ("lessq", "lesspref", "lessexp"), ("less preferred", "less expensive", "cheaper", "moins preferes", "moins chers", "moins couteux", "menos preferidos", "mas baratos", "menos costosos")),
    ),
    4,
)  # fmt: skip

STANDARDS = (FCS, RCSI)

# An FCS-N question, asked after its food group: "of which, eggs".
_SUBGROUP = re.compile(r"fcsn(?:pr|veg|frui)")
_DAYS = ("day", "days", "jour", "jours", "dia", "dias")
_UNITS = {
    **dict.fromkeys(("hour", "hours", "heure", "heures", "hora", "horas"), 1 / 24),
    **dict.fromkeys(_DAYS, 1.0),
    **dict.fromkeys(("week", "weeks", "semaine", "semaines", "semana", "semanas"), 7.0),
    **dict.fromkeys(("month", "months", "mois", "mes", "meses"), 30.0),
}
_LAST = r"(?:last|past|previous|derniers|dernieres|ultimos|ultimas)"
# "last 7 days", "7 derniers jours", "past month", "semaine derniere".
_RECALL = re.compile(
    rf"(?:{_LAST} (?P<n1>\d+) |(?P<n2>\d+) {_LAST} |(?:last|past|previous) )(?P<unit>{'|'.join(_UNITS)})\b"
    rf"|(?P<unit2>semaine|mois|semana|mes) (?:derniere|dernier|pasada|pasado)\b"
)


@dataclass
class Module:
    """A standard as a form asks it."""

    standard: Standard
    questions: dict[str, Question] = field(default_factory=dict)  # by part
    # It says so, by name: not only by what it asks.
    named: bool = False
    # Questions among its own that couldn't be placed.
    unplaced: bool = False
    texts: list[str] = field(default_factory=list)

    @property
    def first(self) -> Question:
        return next(iter(self.questions.values()))

    def recalls(self) -> set[float]:
        """The recall periods its wording names, in days."""
        found = set()
        for text in self.texts:
            for match in _RECALL.finditer(text):
                count = float(match["n1"] or match["n2"] or 1)
                found.add(round(count * _UNITS[match["unit"] or match["unit2"]], 2))
        return found


def _compact(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _parent(question: Question) -> str:
    return question.path.rpartition("/")[0]


def _texts(question: Question | None) -> list[str]:
    """Its labels and hints, ready to search."""
    if question is None:
        return []
    hints = [v for k, v in question.raw.items() if str(k).startswith(("hint", "guidance_hint"))]
    flat = [t for hint in hints for t in (hint if isinstance(hint, list) else [hint]) if t]
    return [normalize_text(str(text)) for text in [*question.label.values(), *flat] if text]


def _counts_days(schema: FormSchema, question: Question) -> bool:
    if question.calculation:
        return False
    if question.type in NUMERIC_TYPES:
        return True
    codes = {choice.name for choice in schema.choices_for(question)}
    return question.type == "select_one" and {str(n) for n in range(8)} <= codes


# One word in two languages: French "légumes" are vegetables, and dry ones pulses.
_FRENCH = (
    (re.compile(r"légumes secs", re.I), "pulses"),
    (re.compile(r"légumes", re.I), "vegetables"),
)


def _heads(question: Question) -> list[str]:
    """Its labels without the examples in brackets: "Condiments (tea, fish powder)"."""
    heads = []
    for label in question.label.values():
        head = re.split(r"[(:\[]", label)[0]
        for french, plain in _FRENCH:
            head = french.sub(plain, head)
        heads.append(normalize_text(head))
    return heads


def parts_in(standard: Standard, question: Question) -> list[Part]:
    """The parts a question is about, the one it names first at the head."""
    name = _compact(question.name)
    by_name = [part for part in standard.parts if any(known in name for known in part.names)]
    where: dict[str, int] = {}
    for head in _heads(question):
        for part in standard.parts:
            places = [
                f" {head} ".find(f" {word} ")
                for word in part.words
                if has_vocabulary(head, (word,))
            ]
            if places:
                where[part.key] = min([where.get(part.key, len(head)), *places])
    by_label = sorted(
        (part for part in standard.parts if part.key in where), key=lambda part: where[part.key]
    )
    if len(by_name) == 1:
        return [*by_name, *(part for part in by_label if part is not by_name[0])]
    return by_label or by_name


def modules(schema: FormSchema) -> Iterator[Module]:
    """The standard modules in a form."""
    rows = [row for row in schema.questions if row.name]
    place = {id(row): n for n, row in enumerate(rows)}
    counting = [q for q in iter_answerable(schema) if _counts_days(schema, q)]
    for standard in STANDARDS:
        by_group: dict[str, Module] = {}
        for question in counting:
            if _SUBGROUP.search(_compact(question.name)):
                continue
            parts = parts_in(standard, question)
            if parts:
                module = by_group.setdefault(_parent(question), Module(standard))
                module.questions.setdefault(parts[0].key, question)
        for group, module in by_group.items():
            if sum(part.key in module.questions for part in standard.scored) < standard.at_least:
                continue
            asked = list(module.questions.values())
            places = [place[id(question)] for question in asked]
            module.texts = [
                *_texts(schema.get(group) if group else None),
                *(text for note in _notes_before(rows, min(places)) for text in _texts(note)),
                *(text for question in asked for text in _texts(question)),
            ]
            module.named = sum(standard.key in _compact(q.name) for q in asked) > len(
                asked
            ) / 2 or any(has_vocabulary(text, standard.titles) for text in module.texts)
            said = " ".join(module.texts)
            if not module.named and not (
                has_vocabulary(said, _DAYS) and has_vocabulary(said, standard.doing)
            ):
                continue
            known = {id(question) for question in asked}
            module.unplaced = any(
                id(question) not in known
                and min(places) - 1 <= place[id(question)] <= max(places) + 1
                and not _SUBGROUP.search(_compact(question.name))
                for question in counting
            )
            yield module


def _notes_before(rows: list[Question], first: int) -> Iterator[Question]:
    """The notes right above a module."""
    while first > 0 and rows[first - 1].type == "note":
        first -= 1
        yield rows[first]


def asked_somewhere(schema: FormSchema, standard: Standard, part: Part) -> bool:
    """Whether any question of the form is about a part, wherever it stands."""
    return any(
        part in parts_in(standard, question)[:1]
        for question in iter_answerable(schema)
        if _counts_days(schema, question)
    )


def day_questions(schema: FormSchema) -> set[str]:
    """Paths of the questions answered with a number of days out of seven."""
    return {question.path for module in modules(schema) for question in module.questions.values()}


def weights(schema: FormSchema, module: Module, name: str) -> Mapping[str, float] | None:
    """
    What each part counts for in a calculation, found by working it out. None when
    it isn't a weighted sum of most of the module's questions.
    """
    # Here, not above: the pre-test reads the linter's modules.
    from datetime import date

    from pretest.expressions import Unreadable, evaluate

    asked = {question.name: key for key, question in module.questions.items()}

    def value(answers: Mapping[str, float]) -> float:
        busy: set[str] = set()

        def lookup(wanted: str) -> Any:
            wanted = wanted.rsplit("/", 1)[-1]
            if wanted in asked:
                return f"{answers.get(asked[wanted], 0):g}"
            question = schema.get(wanted)
            if question is None or not question.calculation:
                return ""
            if wanted in busy:
                raise Unreadable("goes round in circles")
            busy.add(wanted)
            result = evaluate(question.calculation, lookup, today=date.today())
            busy.discard(wanted)
            return result if isinstance(result, str) else f"{float(result):g}"

        return float(lookup(name))

    keys = list(asked.values())
    try:
        found = {key: value({key: 1}) for key in keys}
        total = sum(found.values())
        adds_up = value({}) == 0 and all(
            abs(value(dict.fromkeys(keys, n)) - n * total) < 1e-6 for n in (1, 7)
        )
    except (Unreadable, TypeError, ValueError, OverflowError):
        return None
    counted = sum(1 for part in module.standard.parts if found.get(part.key))
    return found if adds_up and counted >= module.standard.at_least else None
