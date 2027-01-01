"""
Forms with the findings each should give, written down by hand.

The form check is only worth having when what it says is right, so
``test_form_corpus.py`` compares everything it reports on these with
``expected``: a finding too many fails as much as one too few. They are written
the way survey teams write them (standard modules, coded answers, other
languages, logic through calculations), because that is where it went wrong.

When a finding on a real form turns out to be wrong, add the pattern here
first, in made-up questions: never a real survey's form.
"""

from dataclasses import dataclass, field
from typing import Any

from tests.lint_forms import _choice as c
from tests.lint_forms import _q as q

# What every form here has, so that only its own subject is reported.
START = [q("start", "start"), q("end", "end"), q("today", "today"), q("audit", "audit")]
TEAM = [c("team", f"E0{n}", f"Enumerator {n}") for n in range(1, 4)]
YES_NO = [c("yn", "yes", "Yes"), c("yn", "no", "No")]
WHO = q("select_one team", "enumerator_id", label="Enumerator ID", required="yes")
CONSENT = q("select_one yn", "consent", label="Do you agree to take part?", required="yes")
AGREED = "${consent} = 'yes'"


def group(name: str, *rows: Any, **more: Any) -> list[dict[str, Any]]:
    return [q("begin_group", name, **more), *rows, {"type": "end_group"}]


def repeat(name: str, *rows: Any, **more: Any) -> list[dict[str, Any]]:
    return [q("begin_repeat", name, **more), *rows, {"type": "end_repeat"}]


@dataclass(frozen=True)
class Case:
    name: str
    survey: list[dict[str, Any]]
    choices: list[dict[str, Any]] = field(default_factory=list)
    # (kind, question): the kinds of the form check and of the interviews.
    expected: frozenset[tuple[str, str]] = frozenset()

    @property
    def form(self) -> dict[str, Any]:
        return {"survey": self.survey, "choices": self.choices, "has_audit": True}


def interview(name: str, *rows: Any, choices: Any = (), expected: Any = ()) -> Case:
    """A form that asks for the enumerator and for consent, then ``rows``."""
    return Case(
        name,
        [*START, WHO, CONSENT, *group("main", *rows, relevant=AGREED)],
        [*TEAM, *YES_NO, *choices],
        frozenset(expected),
    )


_DAYS = "(. >= 0 and . <= 7) or . = -99"
_FOODS = {
    "cereal": 2,
    "pulses": 3,
    "dairy": 4,
    "meat": 4,
    "vegetables": 1,
    "fruit": 1,
    "oil": 0.5,
    "sugar": 0.5,
}

SOUND = [
    interview(
        "food security: scores worked out by the form decide what is asked",
        q("integer", "hh_size", required="yes", constraint=". >= 1 and . <= 40"),
        *[q("integer", f"fcs_{f}", required="yes", constraint=_DAYS) for f in _FOODS],
        *[
            q("calculate", f"n_{f}", calculation=f"if(${{fcs_{f}}} = -99, 0, ${{fcs_{f}}})")
            for f in _FOODS
        ],
        q(
            "calculate",
            "fcs",
            calculation=" + ".join(f"(${{n_{f}}} * {w})" for f, w in _FOODS.items()),
        ),
        q(
            "calculate",
            "fcs_cat",
            calculation="if(${fcs} <= 21, 'poor', if(${fcs} <= 35, 'borderline', 'acceptable'))",
        ),
        q("text", "why_poor", relevant="${fcs_cat} = 'poor'"),
        q("text", "why_acceptable", relevant="${fcs_cat} = 'acceptable'"),
        q("text", "why_very_high", relevant="${fcs} >= 100"),
        q("select_one lcsi", "lcsi_sold", required="yes"),
        q("text", "sold_when", relevant="${lcsi_sold} = 'yes' or ${lcsi_sold} = 'no_exhausted'"),
        choices=[
            c("lcsi", "yes", "Yes"),
            c("lcsi", "no_had_no_need", "No, had no need to"),
            c("lcsi", "no_exhausted", "No, already did it and cannot continue"),
            c("lcsi", "not_applicable", "Not applicable"),
        ],
    ),
    Case(
        "a form in French",
        [
            *START,
            q("select_one equipe", "enqueteur", label="Nom de l'enquêteur", required="yes"),
            q(
                "select_one ouinon",
                "consentement",
                label="Acceptez-vous de participer ?",
                required="yes",
            ),
            *group(
                "menage",
                q(
                    "integer",
                    "taille",
                    label="Taille du ménage",
                    required="yes",
                    constraint=". >= 1 and . <= 40",
                ),
                q(
                    "select_multiple sources",
                    "eau",
                    label="D'où vient votre eau ?",
                    required="yes",
                    constraint="not(selected(., 'aucune')) or . = 'aucune'",
                ),
                q("text", "eau_autre", label="Précisez", relevant="selected(${eau}, 'autre')"),
                relevant="${consentement} = 'oui'",
            ),
        ],
        [
            c("equipe", "e1", "Equipe 1"),
            c("equipe", "e2", "Equipe 2"),
            c("ouinon", "oui", "Oui"),
            c("ouinon", "non", "Non"),
            c("sources", "puits", "Puits"),
            c("sources", "riviere", "Rivière"),
            c("sources", "aucune", "None"),
            c("sources", "autre", "Autre"),
        ],
    ),
    Case(
        "answers coded with numbers, and 99 for other",
        [
            *START,
            q("select_one team", "surveyor", label="Surveyor", required="yes"),
            q("select_one yn", "consent", label="Consent given?", required="yes"),
            *group(
                "main",
                q("select_one roof", "roof", required="yes"),
                q("text", "roof_other", relevant="${roof} = 99"),
                q("select_multiple fuel", "fuel", required="yes"),
                q("text", "fuel_other", relevant="selected(${fuel}, '99')"),
                q("integer", "rooms", required="yes", constraint=". > 0 and . < 30"),
                relevant="${consent} = 1",
            ),
        ],
        [
            *TEAM,
            c("yn", "1", "Yes"),
            c("yn", "0", "No"),
            c("roof", "1", "Thatch"),
            c("roof", "2", "Iron sheets"),
            c("roof", "99", "Other (specify)"),
            c("fuel", "1", "Wood"),
            c("fuel", "2", "Charcoal"),
            c("fuel", "99", "Other (specify)"),
        ],
    ),
    interview(
        "options that only look like don't know, refused or none",
        q("select_multiple actors", "who_did_it", required="yes"),
        q("select_multiple waste", "waste", required="yes"),
        q("select_multiple refusals", "border", required="yes"),
        choices=[
            c("actors", "police", "Police"),
            c("actors", "armed", "Unknown armed men"),
            c("actors", "neighbours", "Neighbours"),
            c("waste", "burnt", "Burn refuse in the yard"),
            c("waste", "dump", "Refuse dump"),
            c("refusals", "turned", "Refused entry at the border"),
            c("refusals", "silence", "No response from the authorities"),
            c("refusals", "delay", "Long wait"),
        ],
    ),
    Case(
        "consent and eligibility go through a calculation",
        [
            *START,
            WHO,
            CONSENT,
            q("integer", "age", relevant=AGREED, required="yes", constraint=". >= 0 and . <= 110"),
            q("calculate", "eligible", calculation=f"if({AGREED} and ${{age}} >= 18, 1, 0)"),
            *group(
                "main",
                q("integer", "rooms", required="yes", constraint=". > 0 and . < 30"),
                q("text", "needs", required="yes"),
                relevant="${eligible} = 1",
            ),
            q("text", "refusal_reason", relevant="${consent} = 'no'"),
            q("text", "enumerator_comments", label="Enumerator's comments on the interview"),
            q("geopoint", "gps", label="GPS of the interview"),
        ],
        [*TEAM, *YES_NO],
    ),
    interview(
        "logic on things only Kobo knows",
        q("text", "hh_code", required="yes"),
        q("calculate", "listed", calculation="pulldata('sample', 'name', 'code', ${hh_code})"),
        q("text", "listed_ok", relevant="${listed} != ''"),
        q("text", "not_listed", relevant="${listed} = ''"),
        q("calculate", "listed_size", calculation="number(${listed})"),
        q("integer", "members", required="yes", constraint=". > 0 and . <= ${listed_size}"),
        q("text", "many", relevant="${listed_size} > 5"),
        q("select_one_from_file villages.csv", "village", required="yes"),
        q("text", "far_village", relevant="${village} = 'v_far'"),
        q("select_one hamlets", "hamlet", required="yes", choice_filter="village = ${village}"),
        choices=[
            {**c("hamlets", "h1"), "village": "v_far"},
            {**c("hamlets", "h2"), "village": "v_near"},
        ],
    ),
    interview(
        "functions forms use every day",
        q("select_multiple crops", "crops", required="yes"),
        q("calculate", "first_crop", calculation="selected-at(${crops}, 0)"),
        q("calculate", "first_label", calculation="jr:choice-name(${first_crop}, '${crops}')"),
        q("calculate", "id", calculation="once(uuid())"),
        q(
            "calculate",
            "code",
            calculation="concat(substr(${id}, 0, 4), '-', format-date(today(), '%Y'))",
        ),
        q("text", "maize_first", relevant="${first_crop} = 'maize'"),
        q("text", "beans_label", relevant="${first_label} = 'Beans'"),
        q("text", "any", relevant="normalize-space(${crops}) != ''"),
        q("text", "coded", relevant="string-length(${code}) > 3"),
        choices=[
            c("crops", "maize", "Maize"),
            c("crops", "beans", "Beans"),
            c("crops", "rice", "Rice"),
        ],
    ),
    interview(
        "parts that must add up to a total",
        q("integer", "total", required="yes", constraint=". >= 1 and . <= 40"),
        q("integer", "men", required="yes", constraint=". >= 0 and . <= ${total}"),
        q("integer", "women", required="yes", constraint=". >= 0 and . <= ${total} - ${men}"),
        q(
            "integer",
            "boys",
            required="yes",
            constraint=". >= 0 and . <= ${total} - ${men} - ${women}",
        ),
        q(
            "integer",
            "girls",
            required="yes",
            constraint=". + ${men} + ${women} + ${boys} = ${total}",
        ),
    ),
    interview(
        "parts checked only at the last one",
        q("integer", "total", required="yes", constraint=". >= 1 and . <= 40"),
        q("integer", "adults", required="yes", constraint=". >= 0 and . <= ${total}"),
        q("integer", "children", required="yes", constraint=". >= 0 and . <= ${total}"),
        q(
            "integer",
            "elderly",
            required="yes",
            constraint=". + ${adults} + ${children} = ${total}",
        ),
    ),
    interview(
        "conditions that repeat what is already sure",
        q("select_multiple crops", "crops", required="yes"),
        q("text", "about_crops", relevant="count-selected(${crops}) > 0"),
        q("integer", "age", required="yes", constraint=". >= 18 and . <= 110"),
        q("text", "adult_only", relevant="${age} >= 18"),
        q("text", "agreed_again", relevant=AGREED),
        *group(
            "farm",
            q("text", "maize_kind", relevant="selected(${crops}, 'maize')"),
            relevant="selected(${crops}, 'maize')",
        ),
        choices=[c("crops", "maize", "Maize"), c("crops", "beans", "Beans")],
    ),
    interview(
        "dates, times, telephone numbers and places",
        q(
            "date",
            "arrived",
            label="When did you arrive?",
            required="yes",
            constraint=". <= today()",
        ),
        q(
            "date",
            "left",
            label="When did you leave home?",
            required="yes",
            constraint=". <= ${arrived}",
        ),
        q("calculate", "months_here", calculation="int((today() - ${arrived}) div 30.4)"),
        q("text", "recent", relevant="${months_here} < 3"),
        q("text", "long_ago", relevant="${months_here} > 24 and ${months_here} < 36"),
        q("time", "opens", required="yes", constraint=". >= '05:00' and . <= '12:00'"),
        q("time", "closes", required="yes", constraint=". > ${opens}"),
        q("text", "phone", required="yes", constraint="regex(., '^(07|01)[0-9]{8}$')"),
        q(
            "text",
            "email",
            constraint="regex(., '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+[.][A-Za-z]{2,4}')",
        ),
        q(
            "text",
            "plate",
            required="yes",
            constraint="regex(., '[A-Z]{3} ?[0-9]{3}[A-Z]') and string-length(.) <= 8",
        ),
        q("barcode", "tag", required="yes", constraint="regex(., 'HH-[0-9]{6}')"),
        q("geopoint", "home", required="yes", constraint="selected-at(., 3) < 10"),
    ),
    interview(
        "a roster, its head and its count",
        q("integer", "size", required="yes", constraint=". >= 1 and . <= 20"),
        *repeat(
            "member",
            q("text", "member_name", required="yes"),
            q("integer", "member_age", required="yes", constraint=". >= 0 and . <= 110"),
            q("select_one sex", "sex", required="yes"),
            q(
                "select_one yn",
                "pregnant",
                required="yes",
                relevant="${sex} = 'f' and ${member_age} >= 12 and ${member_age} <= 49",
            ),
            q(
                "select_one school",
                "school",
                required="yes",
                relevant="${member_age} >= 5 and ${member_age} <= 17",
            ),
            q("calculate", "is_child", calculation="if(${member_age} < 5, 1, 0)"),
            repeat_count="${size}",
        ),
        q("calculate", "children", calculation="sum(${is_child})"),
        q("calculate", "listed", calculation="count(${member})"),
        q("text", "about_children", relevant="${children} > 0"),
        q("text", "three_children", relevant="${children} >= 3"),
        q("text", "alone", relevant="${listed} = 1"),
        q("calculate", "head_age", calculation="indexed-repeat(${member_age}, ${member}, 1)"),
        q("text", "old_head", relevant="${head_age} > 60"),
        choices=[
            c("sex", "f", "Female"),
            c("sex", "m", "Male"),
            c("school", "yes", "Yes"),
            c("school", "no", "No"),
        ],
    ),
    interview(
        "options narrowed by an earlier answer",
        q("select_one regions", "region", required="yes"),
        q("select_one districts", "district", required="yes", choice_filter="region = ${region}"),
        q("select_multiple crops", "grown", required="yes"),
        q(
            "select_one crops",
            "main_crop",
            required="yes",
            choice_filter="selected(${grown}, name)",
        ),
        q("text", "why_maize", relevant="${main_crop} = 'maize'"),
        q(
            "select_multiple services",
            "used",
            required="yes",
            constraint="not(selected(., 'none') and count-selected(.) > 1)",
        ),
        q("text", "used_any", relevant="not(selected(${used}, 'none'))"),
        choices=[
            c("regions", "n", "North"),
            c("regions", "s", "South"),
            {**c("districts", "n1"), "region": "n"},
            {**c("districts", "s1"), "region": "s"},
            {**c("districts", "s2"), "region": "s"},
            c("crops", "maize", "Maize"),
            c("crops", "beans", "Beans"),
            c("services", "clinic", "Clinic"),
            c("services", "bank", "Bank"),
            c("services", "none", "None"),
        ],
        # A suggestion, not a fault.
        expected=[("no_pcodes", "region")],
    ),
    interview(
        "words that are not what they look like",
        q(
            "integer",
            "spent",
            label="How much did household members spend on food?",
            required="yes",
            constraint=". >= 0",
        ),
        q("text", "notes", label="Interviewer comments"),
        q("select_one yn", "photo_consent", label="Do you consent to a photo?"),
        q(
            "integer",
            "school_age",
            label="Number of children of school age",
            constraint=". >= 0 and . <= 20",
        ),
        q("text", "observations", label="Enumerator: write down what you saw"),
    ),
    interview(
        "a rare combination is what a constraint is for",
        q("integer", "years_married", required="yes", constraint=". >= 0 and . <= 80"),
        q("integer", "years_apart", required="yes", constraint=". >= 0 and . <= ${years_married}"),
        q("select_multiple crops", "crops", required="yes", constraint="count-selected(.) <= 3"),
        q(
            "integer",
            "n_sold",
            required="yes",
            constraint=". <= count-selected(${crops}) and . >= 0",
        ),
        q("range", "score", required="yes"),
        q("rank crops", "ranked", required="yes"),
        q("text", "first_maize", relevant="selected-at(${ranked}, 0) = 'maize'"),
        choices=[c("crops", f"c{n}", f"Crop {n}") for n in range(5)]
        + [c("crops", "maize", "Maize")],
    ),
]

FAULTY = [
    interview(
        "skip logic on answers no one can give",
        q("select_one water", "water", required="yes"),
        q("text", "water_other", relevant="${water} = 'Other'"),
        q("text", "not_piped", relevant="${water} != 'pipe'"),
        q("text", "tautology", relevant="${water} != 'well' or ${water} != 'river'"),
        q("text", "contradiction", relevant="${water} = 'well' and ${water} = 'river'"),
        q("integer", "size", required="yes", constraint=". >= 1 and . <= 30"),
        q("text", "impossible", relevant="${size} > 5 and ${size} < 3"),
        q("text", "beyond", relevant="${size} > 50"),
        choices=[c("water", w, w.title()) for w in ("piped", "well", "river", "other")],
        expected=[
            ("never_shown", "water_other"),
            ("unreachable_question", "water_other"),
            ("always_shown", "not_piped"),
            ("condition_missing_choice", "not_piped"),
            ("always_shown", "tautology"),
            ("never_shown", "contradiction"),
            ("never_shown", "impossible"),
            ("never_shown", "beyond"),
        ],
    ),
    interview(
        "constraints the wrong way round, or on a question that can be blank",
        q("integer", "minutes", required="yes", constraint=". < 0 and . > 300"),
        q("integer", "size", constraint=". >= 1 and . <= 30"),
        q("integer", "under5", required="yes", constraint=". >= 0 and . <= ${size}"),
        q("integer", "adults", required="yes", constraint=". >= 0 and . <= 20"),
        q("integer", "women", required="yes", constraint=". > 0 and . <= ${adults}"),
        q("date", "born", required="yes", constraint=". > today() and . < date('2000-01-01')"),
        expected=[
            ("refuses_all", "minutes"),
            ("sometimes_refuses_all", "under5"),
            ("sometimes_refuses_all", "women"),
            ("refuses_all", "born"),
        ],
    ),
    interview(
        "lists that leave someone with nothing to choose",
        q("select_one regions", "region", required="yes"),
        q("select_one districts", "district", required="yes", choice_filter="region = ${region}"),
        q("select_multiple services", "needed", required="yes"),
        q(
            "select_multiple services",
            "missing",
            required="yes",
            relevant="not(selected(${needed}, 'none'))",
            choice_filter="selected(${needed}, name)",
        ),
        # `none` is never on the narrowed list, so this never skips.
        q("text", "impact", relevant="not(selected(${missing}, 'none'))"),
        choices=[
            c("regions", "n", "North"),
            c("regions", "s", "South"),
            c("regions", "e", "East"),
            {**c("districts", "n1"), "region": "n"},
            c("services", "clinic", "Clinic"),
            c("services", "bank", "Bank"),
            c("services", "none", "None"),
        ],
        expected=[
            ("no_options", "district"),
            ("no_pcodes", "region"),
            ("dk_not_exclusive", "needed"),
            ("always_shown", "impact"),
        ],
    ),
    Case(
        "consent that stops nothing",
        [
            *START,
            WHO,
            q("select_one agree", "consent", label="Do you consent?", required="yes"),
            q("integer", "rooms", required="yes", constraint=". > 0 and . < 30"),
            q("text", "needs", required="yes"),
        ],
        [*TEAM, c("agree", "1", "I agree"), c("agree", "0", "I do not agree")],
        frozenset({("consent_does_not_gate", "consent")}),
    ),
    interview(
        "don't know and none next to real answers",
        q("select_multiple foods", "foods", required="yes", constraint="count-selected(.) <= 3"),
        q(
            "select_multiple foods",
            "foods_ok",
            required="yes",
            constraint="not((selected(., 'dk') or selected(., 'nothing')) and count-selected(.) > 1)",
        ),
        q(
            "select_multiple foods",
            "foods_half",
            required="yes",
            constraint="not(selected(., 'dk') and count-selected(.) > 1)",
        ),
        q(
            "select_multiple foods",
            "foods_typo",
            required="yes",
            constraint="not((selected(., 'dont_know') or selected(., 'nothing')) and count-selected(.) > 1)",
        ),
        choices=[
            c("foods", "rice", "Rice"),
            c("foods", "beans", "Beans"),
            c("foods", "nothing", "None of these"),
            c("foods", "dk", "Don't know / not sure"),
        ],
        expected=[
            ("dk_not_exclusive", "foods"),
            ("dk_not_exclusive", "foods_half"),
            ("dk_not_exclusive", "foods_typo"),
        ],
    ),
    Case(
        "nothing the checks need",
        [
            q("text", "village", label="Village name"),
            q("integer", "age", label="How old are you?"),
            q("date", "back", label="When do you plan to go back?"),
        ],
        [],
        frozenset(
            {
                ("no_enumerator_field", ""),
                ("unbounded_numeric", "age"),
                ("unbounded_date", "back"),
            }
        ),
    ),
]

# --- standard indicators and P-codes ------------------------------------------

_WFP = {
    "FCSStap": "Cereals, grains, roots and tubers (rice, pasta, bread, potato)",
    "FCSPulse": "Pulses, legumes, nuts and seeds (beans, peanuts, lentils)",
    "FCSDairy": "Milk and other dairy products (yoghurt, cheese; not butter or milk in tea)",
    "FCSPr": "Meat, fish and eggs (goat, beef, chicken, fish, eggs)",
    "FCSVeg": "Vegetables and leaves (spinach, onion, tomatoes)",
    "FCSFruit": "Fruits (banana, apple, mango)",
    "FCSFat": "Oil, fat and butter (vegetable oil, ghee)",
    "FCSSugar": "Sugar, or sweets (sugar, honey, jam, sugary drinks)",
    "FCSCond": "Condiments and spices (tea, coffee, salt, fish powder, milk in tea)",
}
_WFP_WEIGHTS = dict(zip(_WFP, (2, 3, 4, 4, 1, 1, 0.5, 0.5), strict=False))
_COPING = {
    "rCSILessQlty": ("Rely on less preferred and less expensive food", 1),
    "rCSIBorrow": ("Borrow food or rely on help from a relative or friend", 2),
    "rCSIMealSize": ("Limit portion size of meals at mealtimes", 1),
    "rCSIMealAdult": ("Restrict consumption by adults so that small children can eat", 3),
    "rCSIMealNb": ("Reduce the number of meals eaten in a day", 1),
}


def _days(labels: dict[str, str], constraint: str = _DAYS, **instead: str) -> list[dict[str, Any]]:
    """A question on a number of days for each label. ``instead``: another label for some."""
    return [
        q("integer", name, label=label, required="yes", constraint=constraint)
        for name, label in {**labels, **instead}.items()
    ]


def _ask(days: str) -> dict[str, Any]:
    text = f"Over the last {days}, on how many days did your household eat the following foods?"
    return q("note", "ask_foods", label=text)


def _without(*names: str) -> dict[str, str]:
    return {name: label for name, label in _WFP.items() if name not in names}


def _sum(weights: dict[str, float]) -> str:
    return " + ".join(f"${{{name}}} * {weight}" for name, weight in weights.items())


def _own_names(labels: dict[str, str]) -> dict[str, str]:
    """The same questions, numbered by the team."""
    return {f"f{n}": label for n, label in enumerate(labels.values(), 1)}


def _places(*districts: tuple[str, str, str]) -> list[dict[str, Any]]:
    return [
        c("regions", "AF01", "Kabul"),
        c("regions", "AF02", "Kapisa"),
        *({**c("districts", code, name), "adm1": region} for code, name, region in districts),
    ]


_CASCADE = [
    q("select_one regions", "admin1", label="Province", required="yes"),
    q(
        "select_one districts",
        "admin2",
        label="District",
        required="yes",
        choice_filter="adm1 = ${admin1}",
    ),
]
# Public, from OCHA's P-code list. Spelled as a team would, here and there.
_DISTRICTS = [
    ("AF0101", "Kabul", "AF01"),
    ("AF0102", "Paghman", "AF01"),
    ("AF0103", "Char Asiab", "AF01"),
    ("AF0201", "Mahmud Raqi", "AF02"),
    ("AF0205", "Nijrab", "AF02"),
]

STANDARDS = [
    interview(
        "the standard food and coping modules, scored as defined",
        _ask("7 days"),
        *_days(_WFP),
        q(
            "integer",
            "FCSNPrEggs",
            label="Of which, eggs",
            relevant="${FCSPr} > 0",
            constraint=_DAYS,
        ),
        q("calculate", "FCS", calculation=_sum(_WFP_WEIGHTS)),
        q("calculate", "fcs_any", calculation=_sum(dict.fromkeys(_WFP, 1))),
        q("note", "ask_coping", label="During the last 7 days, on how many days did you have to:"),
        *_days({name: label for name, (label, _) in _COPING.items()}),
        q("calculate", "rCSI", calculation=_sum({n: w for n, (_, w) in _COPING.items()})),
    ),
    interview(
        "the food module in French",
        q(
            "note",
            "intro",
            label="Combien de jours, au cours des 7 derniers jours, avez-vous mangé :",
        ),
        *_days(
            {
                "a1": "Céréales et tubercules",
                "a2": "Légumineuses et noix",
                "a3": "Légumes et feuilles",
                "a4": "Fruits",
                "a5": "Viande, poisson et œufs",
                "a6": "Lait et produits laitiers",
                "a7": "Huile, graisse et beurre",
                "a8": "Sucre et sucreries",
                "a9": "Condiments et épices",
            }
        ),
    ),
    interview(
        "food asked about in other ways",
        *[
            q("select_one yn", f"hdds_{n}", label=f"Yesterday, did anyone eat {label}")
            for n, label in enumerate(_WFP.values())
        ],
        *[
            q("decimal", f"price_{n}", label=f"Price of {label}", constraint=". >= 0")
            for n, label in enumerate(_WFP.values())
        ],
        q("note", "month", label="In the last 30 days, on how many days did you eat:"),
        *_days(
            {"m1": "Meat", "m2": "Fruit", "m3": "Milk", "m4": "Vegetables"}, ". >= 0 and . <= 30"
        ),
    ),
    interview(
        "a food group left out of the score",
        _ask("7 days"),
        *_days(_without("FCSDairy")),
        expected=[("indicator_part_missing", "FCSStap")],
    ),
    interview(
        "a food group asked in words the check doesn't know",
        _ask("7 days"),
        *_days(_own_names(_without("FCSDairy") | {"x": "Kefir and labneh"})),
    ),
    interview(
        "two food groups in one question, in a module that doesn't give its name",
        _ask("7 days"),
        *_days(_own_names(_without("FCSVeg", "FCSFruit") | {"both": "Vegetables and fruits"})),
        expected=[("indicator_part_missing", "f1")],
    ),
    interview(
        "foods eaten in the last month",
        _ask("30 days"),
        *_days(_WFP, ". >= 0 and . <= 30"),
        expected=[("indicator_recall", "FCSStap"), ("indicator_days_over_7", "FCSStap")],
    ),
    interview(
        "condiments counted in the score, and dairy and pulses swapped",
        _ask("7 days"),
        *_days(_WFP),
        q(
            "calculate",
            "fcs_score",
            calculation=_sum({**_WFP_WEIGHTS, "FCSDairy": 3, "FCSPulse": 4, "FCSCond": 1}),
        ),
        q("calculate", "fcs_share", calculation="${fcs_score} div 112"),
        expected=[("indicator_weights", "fcs_score")],
    ),
    interview(
        "every coping strategy counted the same",
        *_days({name: label for name, (label, _) in _COPING.items()}),
        q("calculate", "rcsi_score", calculation=_sum(dict.fromkeys(_COPING, 1))),
        expected=[("indicator_weights", "rcsi_score")],
    ),
    interview("districts that go by P-codes", *_CASCADE, choices=_places(*_DISTRICTS)),
    interview(
        "districts that go by the P-codes of December 2026",
        *_CASCADE,
        choices=_places(
            ("AFG.001.001", "Kabul", "AF01"),
            ("AFG.001.002", "Paghman", "AF01"),
            ("AFG.002.005", "Nijrab", "AF02"),
        ),
    ),
    interview(
        "a country whose P-codes don't all have its letters",
        q("select_one communes", "admin3", label="Commune", required="yes"),
        choices=[
            c("communes", "KH010201", "Banteay Neang"),
            c("communes", "KH010202", "Bat Trang"),
            c("communes", "KH010203", "Chamnaom"),
            c("communes", "KH010204", "Kouk Ballangk"),
            c("communes", "10509", "Ou Beichoan"),
        ],
    ),
    interview(
        "one P-code in the wrong province",
        *_CASCADE,
        choices=_places(*_DISTRICTS, ("AF0206", "Tagab", "AF01")),
        expected=[("pcode_inconsistent", "admin2")],
    ),
    interview(
        "P-codes that two areas share on OCHA's list",
        q("select_one townships", "admin3", label="Township", required="yes"),
        choices=[
            c("townships", "MMR001002", "Waingmaw"),
            c("townships", "MMR001003", "Injangyang"),
            c("townships", "MMR001004", "Tanai"),
        ],
    ),
    interview(
        "one P-code mistyped",
        *_CASCADE,
        choices=_places(*_DISTRICTS, ("AF0299", "Tagab", "AF02")),
        expected=[("pcode_inconsistent", "admin2")],
    ),
    interview(
        "two P-codes swapped",
        *_CASCADE,
        choices=_places(*_DISTRICTS, ("AF0206", "Alasay", "AF02"), ("AF0207", "Tagab", "AF02")),
        expected=[("pcode_inconsistent", "admin2")],
    ),
    interview(
        "codes of the team's own that look like P-codes",
        *_CASCADE,
        choices=[
            c("regions", "AR01", "North"),
            c("regions", "AR02", "South"),
            *({**c("districts", f"DS0{n}", f"Site {n}"), "adm1": "AR01"} for n in range(1, 5)),
            {**c("districts", "other_one", "Site 5"), "adm1": "AR02"},
        ],
    ),
    interview(
        "who is interviewed where comes from the sampling design",
        *_CASCADE,
        q(
            "select_one trades",
            "trade",
            label="Trade",
            required="yes",
            choice_filter="contains(districts, ${admin1})",
        ),
        q("text", "crops", relevant="${trade} = 'farmer'"),
        q("text", "goods", relevant="${trade} = 'trader'"),
        choices=[
            *_places(*_DISTRICTS),
            {**c("trades", "tailor", "Tailor"), "districts": "AF01 AF02"},
            {**c("trades", "farmer", "Farmer"), "districts": "AF01"},
            {**c("trades", "trader", "Trader"), "districts": "AF02"},
        ],
    ),
]

ALL = [*SOUND, *FAULTY, *STANDARDS]
