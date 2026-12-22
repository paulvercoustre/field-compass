"""The MCP endpoint: assistant tokens, and what an assistant can read and write."""

import json
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from database.models import (
    ApiToken,
    Base,
    SubmissionCurrent,
    SurveyAccess,
    SurveyConfig,
    User,
    ValidationRule,
)
from services import api_tokens
from tests.market_actors_form import BASE, MARKET_ACTORS
from tests.test_api_endpoints import (
    TEST_USER_ID,
    TestingSessionLocal,
    _ensure_test_user,
    engine,
    override_current_user,
    override_get_db,
)

HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
CONFIG = {
    "core_identifiers": {"uuid": "_uuid", "enumerator": "enumerator_id"},
    "special_values": {"dk_value": [-99], "dk_string_value": ["dont_know"]},
    "kobo_tool": MARKET_ACTORS,
}
PROCESSOR = "${sampling_category} = 'processor' and not(selected(${activities}, 'distil'))"


@pytest.fixture
def client(monkeypatch):
    import mcp_server.oauth as oauth
    import mcp_server.tools as tools

    Base.metadata.create_all(bind=engine)
    tools.reset_rate_limits()
    monkeypatch.setattr(oauth, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(tools, "SessionLocal", TestingSessionLocal)
    from main import app
    from services.auth import get_current_active_user
    from services.database import get_db

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_active_user] = override_current_user
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)


def _token(**kwargs) -> str:
    with TestingSessionLocal() as db:
        user = _ensure_test_user(db)
        _, raw = api_tokens.issue(db, user, name="Claude Code", **kwargs)
        db.commit()
        return raw


def _survey(level="owner", submissions=()) -> str:
    with TestingSessionLocal() as db:
        _ensure_test_user(db)
        owner = TEST_USER_ID
        if level != "owner":
            owner = uuid4()
            db.add(
                User(
                    user_id=owner,
                    email=f"{owner}@example.invalid",
                    username=str(owner),
                    password_hash="x",
                    is_active=True,
                )
            )
        survey = SurveyConfig(
            survey_id=uuid4(),
            survey_name="Market actors",
            user_id=owner,
            kobo_asset_id="aMarket",
            config_data=CONFIG,
        )
        db.add(survey)
        db.flush()
        if level not in ("owner", "none"):
            db.add(
                SurveyAccess(
                    survey_id=survey.survey_id, user_id=TEST_USER_ID, permission_level=level
                )
            )
        for index, answers in enumerate(submissions, start=1):
            when = datetime(2026, 12, 1) + timedelta(hours=index)
            db.add(
                SubmissionCurrent(
                    _id=index,
                    survey_id=survey.survey_id,
                    _uuid=str(uuid4()),
                    _submission_time=when,
                    end=when,
                    submission_data=answers,
                    qa_status="PENDING_APPROVAL",
                )
            )
        db.commit()
        return str(survey.survey_id)


def rpc(client, token, method, params=None, expect=200):
    response = client.post(
        "/api/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            **({"params": params} if params else {}),
        },
        headers={**HEADERS, **({"Authorization": f"Bearer {token}"} if token else {})},
    )
    assert response.status_code == expect, response.text
    return response.json() if expect == 200 else response


def call(client, token, tool, **arguments):
    result = rpc(client, token, "tools/call", {"name": tool, "arguments": arguments})["result"]
    if result.get("isError"):
        return {"error": result["content"][0]["text"]}
    return result.get("structuredContent") or json.loads(result["content"][0]["text"])


class TestTokens:
    def test_a_token_is_shown_once_and_listed_by_its_hint(self, client):
        created = client.post("/api/users/me/assistant-tokens", json={"name": "Laptop", "days": 30})
        assert created.status_code == 201
        body = created.json()
        assert body["token"].startswith("fc_pat_") and body["hint"] == body["token"][-4:]
        listed = client.get("/api/users/me/assistant-tokens").json()
        assert [t["name"] for t in listed] == ["Laptop"]
        assert "token" not in listed[0] and body["token"] not in json.dumps(listed)
        with TestingSessionLocal() as db:
            stored = db.query(ApiToken).one()
            assert stored.token_hash != body["token"] and body["token"] not in stored.token_hash

    def test_only_offered_lifetimes(self, client):
        assert (
            client.post("/api/users/me/assistant-tokens", json={"name": "x", "days": 7}).status_code
            == 422
        )

    def test_a_revoked_token_stops_working(self, client):
        raw = client.post("/api/users/me/assistant-tokens", json={"name": "x"}).json()
        assert rpc(client, raw["token"], "tools/list")["result"]["tools"]
        assert client.delete(f"/api/users/me/assistant-tokens/{raw['token_id']}").status_code == 200
        rpc(client, raw["token"], "tools/list", expect=401)
        assert client.get("/api/users/me/assistant-tokens").json() == []

    def test_expired_and_reset_tokens_stop_working(self, client):
        expired = _token(lifetime=timedelta(seconds=-1))
        rpc(client, expired, "tools/list", expect=401)
        raw = _token(lifetime=timedelta(days=30))
        with TestingSessionLocal() as db:
            user = db.query(User).filter(User.user_id == TEST_USER_ID).one()
            user.sessions_valid_after = datetime.utcnow() + timedelta(seconds=1)  # a password reset
            db.commit()
        rpc(client, raw, "tools/list", expect=401)

    def test_a_refresh_token_is_not_an_access_token(self, client):
        rpc(client, _token(kind=api_tokens.OAUTH_REFRESH, client_id="c1"), "tools/list", expect=401)

    def test_no_or_wrong_token_says_where_to_authenticate(self, client):
        response = rpc(client, None, "tools/list", expect=401)
        assert "resource_metadata=" in response.headers["www-authenticate"]
        rpc(client, "fc_pat_not-a-token", "tools/list", expect=401)
        metadata = client.get("/.well-known/oauth-protected-resource/api/mcp").json()
        assert metadata["resource"].endswith("/api/mcp")

    def test_first_use_is_noted(self, client):
        raw = _token()
        rpc(client, raw, "tools/list")
        with TestingSessionLocal() as db:
            assert db.query(ApiToken).one().last_used_at is not None


class TestReading:
    def test_tools_are_listed_with_hints(self, client):
        tools = {t["name"]: t for t in rpc(client, _token(), "tools/list")["result"]["tools"]}
        assert {
            "list_surveys",
            "get_form",
            "get_data_summary",
            "list_checks",
            "test_check",
            "get_check_syntax",
            "create_checks",
            "update_check",
            "set_check_active",
            "delete_check",
        } <= set(tools)
        assert tools["get_form"]["annotations"]["readOnlyHint"] is True
        assert tools["delete_check"]["annotations"]["destructiveHint"] is True
        # Claude's connectors directory refuses a tool without a title.
        for tool in tools.values():
            assert tool["title"] and tool["annotations"]["title"] == tool["title"], tool["name"]
        assert tools["set_check_active"]["title"] == "Turn a check on or off"

    def test_every_parameter_says_its_type(self, client):
        """
        In its own place, not only where a $ref leads: Claude's connectors
        directory asks for it. Walks into sections, lists and alternatives.
        """

        def untyped(schema, path):
            found = []
            if "anyOf" in schema:
                for option in schema["anyOf"]:
                    found += untyped(option, path)
            elif "type" not in schema:
                found.append(path)
            if "items" in schema:
                found += untyped(schema["items"], f"{path}[]")
            for name, part in schema.get("properties", {}).items():
                found += untyped(part, f"{path}.{name}")
            return found

        for tool in rpc(client, _token(), "tools/list")["result"]["tools"]:
            schema = tool["inputSchema"]
            missing = untyped(schema, tool["name"])
            for name, part in schema.get("$defs", {}).items():
                missing += untyped(part, f"{tool['name']}:{name}")
            assert missing == []

    def test_only_surveys_you_can_open(self, client):
        mine, shared, other = _survey(), _survey("viewer"), _survey("none")
        surveys = call(client, _token(), "list_surveys")["surveys"]
        assert {(s["survey_id"], s["your_access"]) for s in surveys} == {
            (mine, "owner"),
            (shared, "viewer"),
        }
        assert "error" in call(client, _token(), "get_form", survey_id=other)

    def test_the_form(self, client):
        form = call(client, _token(), "get_form", survey_id=_survey())
        questions = {q["name"]: q for q in form["questions"]}
        assert {c["name"] for c in questions["activities"]["choices"]} >= {"grow", "distil"}
        assert questions["buyer_share_pct"]["roster_name"] == "buyers"
        assert form["repeats"] == ["buyers"] and form["dont_know_codes"]["numeric"] == [-99]

    def test_the_summary_has_no_text_answers(self, client):
        survey = _survey(
            submissions=[BASE, {**BASE, "revenue_2026": "1000", "activities": "trade"}]
        )
        summary = call(client, _token(), "get_data_summary", survey_id=survey)
        questions = summary["questions"]
        assert summary["submissions"] == 2
        assert questions["revenue_2026"]["numbers"]["min"] == 1000
        assert questions["activities"]["choices"] == {"grow": 1, "distil": 1, "trade": 1}
        text = json.dumps(summary)
        assert BASE["value_addition"] not in text and BASE["backcheck_phone"] not in text
        assert questions["value_addition"]["average_length"] > 0

    def test_the_guide(self, client):
        assert (
            "selected(${q}, 'code')"
            in rpc(client, _token(), "tools/call", {"name": "get_check_syntax", "arguments": {}})[
                "result"
            ]["content"][0]["text"]
        )


class TestChecks:
    def test_test_check_reports_errors_and_redacted_examples(self, client):
        survey = _survey(submissions=[BASE, {**BASE, "activities": "trade"}])
        bad = call(
            client,
            _token(),
            "test_check",
            survey_id=survey,
            formula="selected(${activities}, 'distill')",
        )
        assert bad["ok"] is False and "Did you mean 'distil'?" in bad["errors"][0]["message"]
        good = call(
            client,
            _token(),
            "test_check",
            survey_id=survey,
            formula=PROCESSOR,
            message="Does ${activities}; says ${value_addition}",
        )
        assert good["flagged"] == 1 and good["submissions"] == 2
        example = good["examples"][0]
        assert example["values"] == {
            "sampling_category": "processor",
            "activities": "trade",
            "value_addition": f"(text, {len(BASE['value_addition'])} characters)",
        }
        assert BASE["value_addition"] not in example["message"]

    def test_create_saves_the_good_and_returns_what_is_wrong_with_the_rest(self, client):
        survey = _survey()
        result = call(
            client,
            _token(),
            "create_checks",
            survey_id=survey,
            checks=[
                {
                    "name": "Processor that doesn't distil",
                    "formula": PROCESSOR,
                    "message": "Check activities",
                },
                {"name": "Typo", "formula": "${revenue_2027} > 0"},
            ],
        )
        assert [c["name"] for c in result["saved"]] == ["Processor that doesn't distil"]
        assert "revenue_2026" in result["refused"][0]["errors"][0]["message"]
        with TestingSessionLocal() as db:
            rule = db.query(ValidationRule).one()
            assert rule.is_active and rule.rule_data["source"] == "assistant"
            assert rule.rule_data["created_by"] == str(TEST_USER_ID)
        listed = call(client, _token(), "list_checks", survey_id=survey)["checks"]
        assert listed[0]["written_by"] == "assistant" and listed[0]["formula"] == PROCESSOR

    def test_viewers_cannot_write(self, client):
        survey = _survey("viewer")
        result = call(
            client,
            _token(),
            "create_checks",
            survey_id=survey,
            checks=[{"name": "x", "formula": PROCESSOR}],
        )
        assert "editor access" in result["error"]

    def test_editors_change_switch_and_delete(self, client):
        survey = _survey("editor")
        token = _token()
        check_id = call(
            client,
            token,
            "create_checks",
            survey_id=survey,
            checks=[{"name": "A", "formula": PROCESSOR}],
        )["saved"][0]["check_id"]
        assert (
            call(
                client,
                token,
                "update_check",
                survey_id=survey,
                check_id=check_id,
                formula="${nope} > 1",
            )["ok"]
            is False
        )
        assert (
            call(
                client,
                token,
                "update_check",
                survey_id=survey,
                check_id=check_id,
                name="B",
                message="Now with a message",
            )["ok"]
            is True
        )
        assert call(
            client, token, "set_check_active", survey_id=survey, check_id=check_id, active=False
        ) == {"check_id": check_id, "active": False}
        with TestingSessionLocal() as db:
            rule = db.query(ValidationRule).filter(ValidationRule.rule_id == UUID(check_id)).one()
            assert (rule.rule_name, rule.rule_data["issue"], rule.is_active) == (
                "B",
                "Now with a message",
                False,
            )
        assert call(client, token, "delete_check", survey_id=survey, check_id=check_id) == {
            "deleted": "B"
        }


class TestRetention:
    def test_tokens_that_stopped_working_are_deleted_and_the_rest_kept(self, client):
        from services.retention_worker import delete_finished_tokens

        live = _token(lifetime=timedelta(days=30))
        _token(lifetime=timedelta(seconds=-1))  # expired
        revoked = client.post("/api/users/me/assistant-tokens", json={"name": "Old laptop"}).json()
        client.delete(f"/api/users/me/assistant-tokens/{revoked['token_id']}")
        with TestingSessionLocal() as db:
            assert db.query(ApiToken).count() == 3
            assert delete_finished_tokens(db) == 2
            assert db.query(ApiToken).count() == 1
        assert rpc(client, live, "tools/list")["result"]["tools"]

    def test_tokens_made_before_a_password_reset_are_deleted(self, client):
        from services.retention_worker import delete_finished_tokens

        _token(lifetime=timedelta(days=30))
        with TestingSessionLocal() as db:
            user = db.query(User).filter(User.user_id == TEST_USER_ID).one()
            user.sessions_valid_after = datetime.utcnow() + timedelta(seconds=1)
            db.commit()
            assert delete_finished_tokens(db) == 1


def test_test_check_examples_carry_no_submission_time(client):
    survey = _survey(submissions=[{**BASE, "activities": "trade"}])
    result = call(client, _token(), "test_check", survey_id=survey, formula=PROCESSOR)
    example = result["examples"][0]
    assert "submitted_at" not in example and example["submission_id"] == 1


def test_blank_name_and_20_token_cap_are_refused(client):
    assert (
        client.post("/api/users/me/assistant-tokens", json={"name": "   ", "days": 90}).status_code
        == 400
    )
    for _ in range(20):
        _token()
    over = client.post("/api/users/me/assistant-tokens", json={"name": "21st", "days": 90})
    assert over.status_code == 400 and "20 active tokens" in over.json()["detail"]


def test_changing_password_revokes_assistant_tokens(client):
    from services.auth import get_password_hash

    with TestingSessionLocal() as db:
        user = _ensure_test_user(db)
        user.password_hash = get_password_hash("OldPass123!")
        db.commit()

    raw = _token()
    assert rpc(client, raw, "tools/list")["result"]["tools"]

    res = client.put(
        "/api/users/me/password",
        json={"current_password": "OldPass123!", "new_password": "NewPassword456!"},
    )
    assert res.status_code == 200, res.text
    rpc(client, raw, "tools/list", expect=401)


def test_staff_admins_only_see_owned_and_explicitly_shared_surveys(client):
    mine, shared, unshared = _survey("owner"), _survey("viewer"), _survey("none")
    with TestingSessionLocal() as db:
        user = _ensure_test_user(db)
        user.is_admin = True
        db.commit()

    surveys = call(client, _token(), "list_surveys")["surveys"]
    assert {(s["survey_id"], s["your_access"]) for s in surveys} == {
        (mine, "owner"),
        (shared, "viewer"),
    }
    err = call(client, _token(), "get_form", survey_id=unshared)
    assert "error" in err and "access" in err["error"].lower()


def test_viewers_cannot_test_checks_but_editors_can(client):
    viewer_survey = _survey("viewer", submissions=[{**BASE, "activities": "trade"}])
    refused = call(client, _token(), "test_check", survey_id=viewer_survey, formula=PROCESSOR)
    assert "error" in refused and "editor access" in refused["error"]

    editor_survey = _survey("editor", submissions=[{**BASE, "activities": "trade"}])
    allowed = call(client, _token(), "test_check", survey_id=editor_survey, formula=PROCESSOR)
    assert allowed["flagged"] == 1


def test_test_check_redacts_template_formulas_on_unsafe_answers(client):
    survey = _survey(submissions=[{**BASE, "activities": "trade"}])
    res = call(
        client,
        _token(),
        "test_check",
        survey_id=survey,
        formula=PROCESSOR,
        message=(
            "Phone {number(${backcheck_phone})} / "
            "{if(contains(${value_addition}, 'Organic'), 'secret_yes', 'secret_no')}"
        ),
    )
    msg = res["examples"][0]["message"]
    assert "(redacted)" in msg
    assert BASE["backcheck_phone"] not in msg
    assert "secret_yes" not in msg and "Organic" not in msg


def test_mcp_access_toggle_is_owner_only_and_hides_survey_when_off(client):
    mine, shared = _survey("owner"), _survey("editor")
    with TestingSessionLocal() as db:
        user = _ensure_test_user(db)
        user.is_admin = True
        db.commit()

    # Non-owner (even admin) cannot toggle mcp-access or overwrite it via update_survey
    assert (
        client.put(f"/api/surveys/{shared}/mcp-access", json={"enabled": False}).status_code == 403
    )
    upd = client.put(
        f"/api/surveys/{shared}",
        json={"config_data": {**CONFIG, "mcp_access_enabled": False}},
    )
    assert upd.status_code == 200
    assert upd.json()["config_data"].get("mcp_access_enabled") is not False

    # Owner disables MCP access on their own survey
    off = client.put(f"/api/surveys/{mine}/mcp-access", json={"enabled": False})
    assert off.status_code == 200 and off.json()["mcp_access_enabled"] is False

    token = _token()
    assert {s["survey_id"] for s in call(client, token, "list_surveys")["surveys"]} == {shared}
    assert "turned off" in call(client, token, "get_form", survey_id=mine)["error"]
    assert (
        "turned off"
        in call(client, token, "test_check", survey_id=mine, formula=PROCESSOR)["error"]
    )

    # Saving other settings on PUT /surveys/{id} preserves mcp_access_enabled=False
    saved = client.put(f"/api/surveys/{mine}", json={"config_data": CONFIG})
    assert saved.status_code == 200 and saved.json()["config_data"]["mcp_access_enabled"] is False

    # Owner re-enables MCP access
    on = client.put(f"/api/surveys/{mine}/mcp-access", json={"enabled": True})
    assert on.status_code == 200 and on.json()["mcp_access_enabled"] is True
    assert {s["survey_id"] for s in call(client, token, "list_surveys")["surveys"]} == {
        mine,
        shared,
    }


def test_summary_reports_truncated_flag_and_nested_repeat_answers(client):
    nested_form = {
        "survey": [
            {"type": "begin_repeat", "name": "households", "label::English (en)": "Households"},
            {"type": "begin_repeat", "name": "members", "label::English (en)": "Members"},
            {"type": "integer", "name": "member_age", "label::English (en)": "Age"},
            {"type": "end_repeat"},
            {"type": "end_repeat"},
        ],
        "choices": [],
    }
    with TestingSessionLocal() as db:
        _ensure_test_user(db)
        survey = SurveyConfig(
            survey_id=uuid4(),
            survey_name="Nested repeats",
            user_id=TEST_USER_ID,
            kobo_asset_id="aNested",
            config_data={"kobo_tool": nested_form},
        )
        db.add(survey)
        db.flush()
        db.add(
            SubmissionCurrent(
                _id=1,
                survey_id=survey.survey_id,
                _uuid=str(uuid4()),
                _submission_time=datetime(2026, 12, 1),
                end=datetime(2026, 12, 1),
                submission_data={
                    "households": [{"members": [{"member_age": "12"}, {"member_age": "34"}]}]
                },
                qa_status="PENDING_APPROVAL",
            )
        )
        db.commit()
        sid = str(survey.survey_id)

    summary = call(client, _token(), "get_data_summary", survey_id=sid)
    assert summary["truncated"] is False
    assert summary["questions"]["member_age"]["answered"] == 2
    assert summary["questions"]["member_age"]["numbers"]["min"] == 12
    assert summary["questions"]["member_age"]["numbers"]["max"] == 34


def test_mcp_and_discovery_cors_are_public_without_credentials(client):
    preflight = client.options(
        "/api/mcp",
        headers={
            "Origin": "https://claude.ai",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-origin") == "*"
    assert preflight.headers.get("access-control-allow-credentials") is None

    app_req = client.get("/api/surveys", headers={"Origin": "https://claude.ai"})
    assert app_req.headers.get("access-control-allow-origin") != "*"
