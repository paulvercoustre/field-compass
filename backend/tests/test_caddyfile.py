"""A deploy with a new Caddyfile replaces the Caddy container: its label holds the file's hash."""

import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_the_compose_file_names_this_caddyfile():
    caddyfile = (ROOT / "deploy" / "caddy" / "Caddyfile").read_bytes()
    expected = hashlib.sha256(caddyfile).hexdigest()[:12]
    label = re.search(
        r'org\.fieldcompass\.caddyfile: "(\w+)"', (ROOT / "docker-compose.prod.yml").read_text()
    )
    assert label and label.group(1) == expected, (
        f'The Caddyfile changed: set org.fieldcompass.caddyfile to "{expected}" in '
        "docker-compose.prod.yml, or the deploy keeps serving the old one."
    )
