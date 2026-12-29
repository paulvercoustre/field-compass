"""The form check says what is wrong with a form, and nothing else (``form_corpus.py``)."""

from datetime import date

import pytest

from forms.schema import load_form_schema
from linter.engine import run_lint
from linter.form_source import schema_from_payload
from pretest.report import Pretest
from services.kobo_form import stored_form
from tests.form_corpus import ALL, Case
from tests.test_api_endpoints import TestingSessionLocal
from tests.test_mcp_server import client  # noqa: F401 -- fixture
from tests.test_pretest import _survey

# Many days: a date in the calendar should not decide what is found.
TODAY = date(2026, 12, 21)


def found(source):
    schema = schema_from_payload(source)
    lint = run_lint(schema)
    assert lint.checks_failed == []
    with TestingSessionLocal() as db:
        report = Pretest(db, _survey(db, source), schema, today=TODAY).run()
    assert report.complete
    read = {(f.check_id, (f.question_path or "").rsplit("/", 1)[-1]) for f in lint.findings}
    met = {(f.kind, name) for f in report.findings for name in f.questions}
    return read | met


@pytest.mark.usefixtures("client")
@pytest.mark.parametrize("case", ALL, ids=lambda case: case.name)
class TestTheCorpus:
    def test_an_uploaded_form(self, case: Case):
        assert found(case.form) == case.expected

    def test_the_same_form_as_a_survey_stores_it(self, case: Case):
        stored = {**stored_form(load_form_schema(case.form)), "has_audit": True}
        assert found(stored) == case.expected
