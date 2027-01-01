"""
Builds linter/data/pcodes.zip from OCHA's Global P-code List, for the form check
(linter/pcodes.py). Run it when OCHA updates the list, about once a year:

    python scripts/build_pcodes.py global_pcodes.csv

Get global_pcodes.csv from https://data.humdata.org/dataset/global-pcodes
(Creative Commons Attribution for Intergovernmental Organisations, CC BY-IGO).

One file a country, so that only the countries of a form are read. Each line is
an area's P-code, its earlier P-code and its name.
"""

import csv
import re
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

TARGET = Path(__file__).resolve().parent.parent / "linter" / "data" / "pcodes.zip"
# Below it, lists are long and seldom in a form.
DEEPEST = 3
ABOUT = (
    "Global P-code List, UN OCHA, https://data.humdata.org/dataset/global-pcodes\n"
    "Creative Commons Attribution for Intergovernmental Organisations (CC BY-IGO).\n"
    "Changed: administrative levels 1 to 3 only, one file a country, fewer columns.\n"
)


def _add(bundle: zipfile.ZipFile, name: str, text: str) -> None:
    # A fixed date: the same list gives the same file.
    entry = zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0))
    bundle.writestr(entry, text, zipfile.ZIP_DEFLATED, 9)


def main(source: str) -> None:
    lines: dict[str, list[str]] = defaultdict(list)
    letters: dict[str, Counter[str]] = defaultdict(Counter)
    with open(source, encoding="utf-8-sig", newline="") as file:
        for row in csv.DictReader(file):
            if int(row["Admin Level"]) > DEEPEST:
                continue
            country, earlier = row["Location"], row["Legacy P-Code"].strip()
            name = re.sub(r"\s+", " ", row["Name"]).strip()
            lines[country].append(f"{row['P-Code']}\t{earlier}\t{name}")
            if prefix := re.match(r"[A-Z]{2,3}(?=\d)", earlier):
                letters[prefix[0]][country] += 1
    prefixes = {prefix: found.most_common(1)[0][0] for prefix, found in letters.items()}
    TARGET.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(TARGET, "w") as bundle:
        _add(bundle, "ABOUT", ABOUT)
        _add(bundle, "prefixes", "\n".join(f"{p}\t{c}" for p, c in sorted(prefixes.items())))
        for country in sorted(lines):
            _add(bundle, country, "\n".join(sorted(lines[country])))


if __name__ == "__main__":
    main(sys.argv[1])
