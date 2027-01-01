"""
Pytest configuration and fixtures for backend tests.
"""

import ipaddress
import socket
from uuid import uuid4

import pytest
from sqlalchemy.orm import sessionmaker

from database.models import Base, SurveyConfig
from services import auth, email_confirmation, kobo_servers
from tests.sqlite_compat import sqlite_engine

# example.com's address: public, so the address check lets it through.
PUBLIC_IP = "93.184.216.34"

# The tests make hundreds of accounts, and bcrypt is slow on purpose. Its lowest
# cost, for the tests only: same algorithm, same code.
auth.pwd_context.update(bcrypt__rounds=4)


def resolve_publicly(host, port, **_):
    """An address is itself and localhost is local; any other name is public."""
    try:
        address = str(ipaddress.ip_address(host))
    except ValueError:
        address = "127.0.0.1" if host == "localhost" else PUBLIC_IP
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]


@pytest.fixture(autouse=True)
def kobo_hosts_resolve_publicly(monkeypatch):
    """
    The made-up Kobo servers the tests name (kobo.example...) resolve to a
    public address, and no test looks a name up on the network. Tests of the
    address check give their own resolver.
    """
    monkeypatch.setattr(kobo_servers, "resolve_host", resolve_publicly)


@pytest.fixture(autouse=True)
def ai_without_confirmed_email(request, monkeypatch):
    """
    Accounts made by the tests have no confirmed address, and the tests run
    in development, where email is on: AI would wait for every one of them
    (services/email_confirmation.py). Tests that ask for
    ``email_confirmation_required`` keep that rule; the rest go without it.
    """
    if "email_confirmation_required" not in request.fixturenames:
        monkeypatch.setattr(email_confirmation, "unconfirmed", lambda user: False)


class SentRechecks:
    """Stands in for services.rechecks.recheck_task: what was sent, and when for."""

    def __init__(self):
        self.sent: list[tuple[str, float]] = []

    def apply_async(self, args=None, countdown=0, **_):
        self.sent.append((args[0], countdown))

    @property
    def surveys(self) -> list[str]:
        return [survey_id for survey_id, _ in self.sent]


@pytest.fixture(autouse=True)
def rechecks_sent(monkeypatch):
    """
    Re-checks a save asks for (services/rechecks.py) are kept here, not sent
    to a broker the tests don't run. Tests run them with rechecks.recheck().
    """
    from services import rechecks

    sent = SentRechecks()
    monkeypatch.setattr(rechecks, "recheck_task", sent)
    return sent


@pytest.fixture
def email_confirmation_required():
    """AI waits for a confirmed address, as on a server that sends email."""


@pytest.fixture(scope="function")
def test_db():
    """
    A session on a fresh in-memory SQLite database (see tests/sqlite_compat.py).
    """
    engine = sqlite_engine()

    # Create all tables
    Base.metadata.create_all(bind=engine)

    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine)


@pytest.fixture
def test_survey_config(test_db):
    """Create a test survey configuration."""
    survey = SurveyConfig(
        survey_id=uuid4(),
        survey_name="Test Survey",
        kobo_asset_id="test_asset_123",
        config_data={
            "core_identifiers": {
                "uuid": "_uuid",
                "enumerator": "enumerator_id",
                "date_interview": "today",
                "start_time": "start",
                "end_time": "end",
            },
            "special_values": {"dk_value": -99, "dk_string_value": "dk"},
            "global_parameters": {
                "data_collection_start_date": "2023-01-01",
                "data_collection_end_date": "2023-12-31",
                "min_survey_duration_minutes": 10,
                "max_survey_duration_minutes": 120,
            },
        },
    )
    test_db.add(survey)
    test_db.commit()
    test_db.refresh(survey)
    return survey


@pytest.fixture
def sample_kobo_submission():
    """Sample Kobo API submission data for testing."""
    return {
        "_id": 1001,
        "_uuid": "test-uuid-001",
        "_submission_time": "2023-10-26T10:00:00Z",
        "end": "2023-10-26T10:15:00Z",
        "_validation_status": {
            "timestamp": 1698321600,
            "uid": "validation_status_approved",
            "by_whom": "test_user",
            "label": "Approved",
        },
        "enumerator_id": "ENUM001",
        "today": "2023-10-26",
        "start": "2023-10-26T10:00:00Z",
        "age": 25,
        "income": 50000,
    }


@pytest.fixture
def sample_kobo_submission_flagged():
    """Sample Kobo API submission with validation status 'Not Approved'."""
    return {
        "_id": 1002,
        "_uuid": "test-uuid-002",
        "_submission_time": "2023-10-26T11:00:00Z",
        "end": "2023-10-26T11:15:00Z",
        "_validation_status": {
            "timestamp": 1698325200,
            "uid": "validation_status_not_approved",
            "by_whom": "test_user",
            "label": "Not Approved",
        },
        "enumerator_id": "ENUM002",
        "today": "2023-10-26",
        "start": "2023-10-26T11:00:00Z",
        "age": 25,
        "income": 50000,
    }
