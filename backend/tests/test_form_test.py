"""The "Test your form" page: a form that is not a survey, tested without an account."""

import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from database.models import AIUsage, Base, SurveyConfig
from pretest import writer
from routers import form_test
from services.ai_service import ai_service
from services.rate_limit import limiter
from tests.lint_forms import HEALTHY, _choice, _q, form
from tests.test_api_endpoints import (
    TestingSessionLocal,
    engine,
    override_current_user,
    override_get_db,
)
from tests.test_pretest import _AI, _reply


@pytest.fixture
def visitor():
    """Someone with no account."""
    Base.metadata.create_all(bind=engine)
    from main import app
    from services.database import get_db

    limiter.reset()
    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()
    limiter.reset()
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def member(visitor):
    from main import app
    from services.auth import get_current_active_user

    app.dependency_overrides[get_current_active_user] = override_current_user
    return visitor


def _test(client, source, path="/api/form-test"):
    return client.post(path, json={"form": source})


BROKEN = form(
    _q("integer", "age"),
    _q("text", "why", relevant="${age} > 5 and ${age} < 3"),
)


class TestWithoutAnAccount:
    def test_the_form_check_and_the_interviews(self, visitor):
        reply = _test(visitor, BROKEN)
        assert reply.status_code == 200, reply.text
        body = reply.json()
        assert "unbounded_numeric" in {f["check_id"] for f in body["lint"]["findings"]}
        assert [f["kind"] for f in body["pretest"]["findings"]] == ["never_shown"]
        assert body["pretest"]["checks"] == []

    def test_nothing_is_stored(self, visitor):
        assert _test(visitor, HEALTHY).status_code == 200
        with TestingSessionLocal() as db:
            assert db.query(SurveyConfig).count() == 0

    def test_ai_respondents_need_an_account(self, visitor):
        assert _test(visitor, HEALTHY, "/api/form-test/people").status_code == 401

    def test_a_sheet_with_no_questions_is_said_so(self, visitor):
        reply = _test(visitor, {"survey": [{"title": "not a form"}]})
        assert reply.status_code == 422 and "No questions" in reply.json()["detail"]

    @pytest.mark.parametrize(
        "rows",
        [
            [_q("text", f"q{n}", relevant="1" * 1000) for n in range(500)],
            [_q("text", "q", relevant="1" * 20_000)],
            [_q("text", "q", relevant="(" * 60 + "1" + ")" * 60)],
            [{"type": "begin_group", "name": f"g{n}"} for n in range(60)] + [_q("text", "q")],
        ],
        ids=["all its logic", "one condition", "brackets", "groups"],
    )
    def test_a_form_too_large_is_refused(self, visitor, rows):
        assert _test(visitor, form(*rows)).status_code == 413

    def test_only_a_few_at_once(self, visitor):
        with (
            patch.object(form_test, "_WAIT", 0.01),
            patch.object(form_test, "_running", SimpleNamespace(acquire=lambda timeout: False)),
        ):
            assert _test(visitor, HEALTHY).status_code == 503

    @pytest.mark.parametrize(
        "rows",
        [
            # Each reads the next two: worked out afresh, twice as much at every step.
            [_q("text", "a", relevant="${c0} != 'x'")]
            + [
                _q("calculate", f"c{n}", calculation=f"concat(${{c{n + 1}}}, ${{c{n + 2}}}, 'x')")
                for n in range(60)
            ],
            # Repeats in repeats.
            [{"type": "begin_repeat", "name": f"r{n}"} for n in range(40)]
            + [_q("text", "deep")]
            + [{"type": "end_repeat"} for _ in range(40)],
        ],
        ids=["calculations", "repeats"],
    )
    def test_an_endless_interview_is_stopped(self, visitor, rows):
        with patch.object(form_test, "_STOP_AFTER", 0.5), patch.object(form_test, "_SECONDS", 0.3):
            started = time.monotonic()
            reply = _test(visitor, form(*rows))
        assert reply.status_code == 200, reply.text
        assert reply.json()["lint"]["question_count"] > 0
        assert reply.json()["pretest"] is None
        assert time.monotonic() - started < 10


class TestWithAiRespondents:
    def ask(self, client, *, remaining=30, source=HEALTHY):
        ai = _AI(_reply("a farmer", consent="yes", age="150"))
        with (
            patch.object(ai_service, "ai", ai),
            patch.object(ai_service, "is_available", return_value=True),
            patch("routers.ai.rule_requests_remaining", return_value=remaining),
            patch("pretest.writer.operator_provider", return_value=SimpleNamespace()),
        ):
            return ai, _test(client, source, "/api/form-test/people")

    def test_they_are_interviewed_and_count_as_one_request(self, member):
        _, reply = self.ask(member)
        assert reply.status_code == 200, reply.text
        assert "answer_refused" in {p["kind"] for p in reply.json()["problems"]}
        with TestingSessionLocal() as db:
            row = db.query(AIUsage).one()
            assert row.survey_id is None and row.user_id is not None
            assert row.billed_user_id == row.user_id
            assert row.output_tokens == 2000 * len(writer.KINDS)

    def test_not_past_the_monthly_limit(self, member):
        ai, reply = self.ask(member, remaining=0)
        assert reply.status_code == 429 and "resets on 1 " in reply.json()["detail"]
        assert ai.calls == []

    def test_a_form_too_long_for_the_ai_is_refused_before_it_is_asked(self, member):
        rows = [_q("text", f"q{n}") for n in range(form_test.MAX_AI_QUESTIONS + 1)]
        ai, reply = self.ask(member, source=form(*rows))
        assert reply.status_code == 413 and ai.calls == []


def test_a_choice_list_is_read(visitor):
    source = form(
        _q("select_one yn", "ok"), choices=[_choice("yn", "1", "Yes"), _choice("yn", "2", "No")]
    )
    assert _test(visitor, source).json()["pretest"]["questions_reached"] == 1
