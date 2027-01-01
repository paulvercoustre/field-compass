"""
OCHA's P-codes, the codes humanitarian organisations share for administrative
areas, down to the third level.

From the Global P-code List, UN OCHA, CC BY-IGO:
https://data.humdata.org/dataset/global-pcodes (``scripts/build_pcodes.py``).
In December 2026 the list took on new codes (``AFG.001.002``) and kept each
area's earlier one beside it (``AF0102``). Forms use either, so both count.
"""

import re
import zipfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

_LIST = Path(__file__).resolve().parent / "data" / "pcodes.zip"
# The new codes, and the earlier ones: a country's letters, then digits.
_NEW = re.compile(r"([A-Z]{3})(?:\.\w+){1,3}")
_EARLIER = re.compile(r"([A-Z]{2,3})\d[\w.-]*")


@dataclass(frozen=True)
class Area:
    code: str  # the new one, which starts with that of the area it is in
    name: str

    def is_in(self, other: "Area") -> bool:
        return self.code.startswith(f"{other.code}.")


@lru_cache(maxsize=1)
def _countries() -> tuple[dict[str, str], frozenset[str]]:
    """The country of each earlier prefix, and the countries on the list."""
    with zipfile.ZipFile(_LIST) as bundle:
        rows = bundle.read("prefixes").decode().splitlines()
        names = frozenset(bundle.namelist()) - {"ABOUT", "prefixes"}
    return dict(row.split("\t") for row in rows), names


# A form is about one country or a few.
@lru_cache(maxsize=8)
def _areas(country: str) -> dict[str, Area]:
    areas: dict[str, Area] = {}
    with zipfile.ZipFile(_LIST) as bundle:
        for row in bundle.read(country).decode().split("\n"):
            code, earlier, name = row.split("\t")
            area = Area(code, name)
            areas[code] = area
            if earlier:
                areas.setdefault(earlier, area)
    return areas


def looks_like_one(code: str) -> bool:
    """Whether a code has the shape, on OCHA's list or not: it may be older, or a deeper level."""
    code = code.strip().upper()
    prefixes, countries = _countries()
    if found := _NEW.fullmatch(code):
        return found[1] in countries
    return bool((found := _EARLIER.fullmatch(code)) and found[1] in prefixes)


def area_of(code: str) -> Area | None:
    """The area a P-code stands for, or None when OCHA's list doesn't have it."""
    code = code.strip().upper()
    prefixes, countries = _countries()
    if found := _NEW.fullmatch(code):
        country = found[1]
    elif found := _EARLIER.fullmatch(code):
        country = prefixes.get(found[1], "")
    else:
        return None
    return _areas(country).get(code) if country in countries else None
