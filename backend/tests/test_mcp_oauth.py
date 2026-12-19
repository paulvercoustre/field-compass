"""OAuth for web connectors: registration, consent, codes with PKCE, tokens, refresh, revoke."""

import base64
import hashlib
import secrets
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from limits import parse

from database.models import Base, User
from tests.test_api_endpoints import (
    TEST_USER_ID,
    TestingSessionLocal,
    engine,
    override_current_user,
    override_get_db,
)

CALLBACK = "https://claude.ai/api/mcp/auth_callback"
HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.fixture
def client(monkeypatch):
    import mcp_server.oauth as oauth
    import mcp_server.tools as tools

    Base.metadata.create_all(bind=engine)
    oauth.reset_consent_limits()
    tools.reset_rate_limits()
    monkeypatch.setattr(oauth, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(tools, "SessionLocal", TestingSessionLocal)
    from main import app
    from services.auth import get_current_active_user
    from services.database import get_db

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_active_user] = override_current_user
    with TestClient(app, follow_redirects=False) as test_client:
        test_client.get("/api/users/me/assistant-tokens")  # creates the test user
        yield test_client
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)


def _pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    return verifier, challenge


def _register(client, redirect=CALLBACK):
    return client.post(
        "/api/oauth/register",
        json={
            "redirect_uris": [redirect],
            "client_name": "Claude",
            "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
        },
    )


def _consent_request(client, client_id, challenge, state="xyz"):
    response = client.get(
        "/api/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": CALLBACK,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
            "scope": "checks",
        },
    )
    assert response.status_code in (302, 307), response.text
    location = urlparse(response.headers["location"])
    assert location.path == "/connect-assistant"
    return parse_qs(location.query)["request"][0]


def _connect(client):
    """Register, consent and swap the code: the tokens a connector ends with."""
    client_id = _register(client).json()["client_id"]
    verifier, challenge = _pkce()
    request = _consent_request(client, client_id, challenge)
    redirect = client.post("/api/oauth/assistant/approve", json={"request": request}).json()[
        "redirect"
    ]
    code = parse_qs(urlparse(redirect).query)["code"][0]
    tokens = client.post(
        "/api/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": CALLBACK,
            "client_id": client_id,
            "code_verifier": verifier,
        },
    )
    assert tokens.status_code == 200, tokens.text
    return client_id, code, verifier, tokens.json()


def _refresh(client, client_id, refresh_token):
    return client.post(
        "/api/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": client_id,
        },
    )


def _age(refresh_token, seconds):
    """As if this refresh token had been replaced (or revoked) that long ago."""
    from database.models import ApiToken
    from services import api_tokens

    with TestingSessionLocal() as db:
        row = (
            db.query(ApiToken)
            .filter(ApiToken.token_hash == api_tokens.hash_token(refresh_token))
            .one()
        )
        row.revoked_at -= timedelta(seconds=seconds)
        db.commit()


def _tools(client, token, expect=200):
    response = client.post(
        "/api/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={**HEADERS, "Authorization": f"Bearer {token}"},
    )
    assert response.status_code == expect, response.text
    return response


class TestDiscovery:
    def test_the_resource_points_to_the_issuer_and_the_issuer_to_its_endpoints(self, client):
        resource = client.get("/.well-known/oauth-protected-resource/api/mcp").json()
        issuer = resource["authorization_servers"][0].rstrip("/")
        assert issuer.endswith("/api/oauth")
        metadata = client.get("/.well-known/oauth-authorization-server/api/oauth").json()
        assert metadata["issuer"].rstrip("/") == issuer
        for key, path in (
            ("authorization_endpoint", "/api/oauth/authorize"),
            ("token_endpoint", "/api/oauth/token"),
            ("registration_endpoint", "/api/oauth/register"),
            ("revocation_endpoint", "/api/oauth/revoke"),
        ):
            assert metadata[key].endswith(path)
        assert "S256" in metadata["code_challenge_methods_supported"]


class TestRegistration:
    def test_https_or_localhost_only(self, client):
        assert _register(client).status_code == 201
        assert _register(client, "http://localhost:33418/callback").status_code == 201
        refused = _register(client, "http://evil.example/callback")
        assert refused.status_code == 400 and refused.json()["error"] == "invalid_redirect_uri"


class TestConsent:
    def test_the_page_learns_who_asks(self, client):
        client_id = _register(client).json()["client_id"]
        request = _consent_request(client, client_id, _pkce()[1])
        described = client.post("/api/oauth/assistant/describe", json={"request": request}).json()
        assert described == {
            "client_name": "Claude",
            "redirect_host": "claude.ai",
            "scopes": ["checks"],
        }

    def test_a_forged_request_is_refused(self, client):
        assert (
            client.post("/api/oauth/assistant/approve", json={"request": "forged"}).status_code
            == 400
        )

    def test_deny_sends_access_denied_back(self, client):
        client_id = _register(client).json()["client_id"]
        request = _consent_request(client, client_id, _pkce()[1], state="s1")
        redirect = client.post("/api/oauth/assistant/deny", json={"request": request}).json()[
            "redirect"
        ]
        query = parse_qs(urlparse(redirect).query)
        assert (
            redirect.startswith(CALLBACK)
            and query["error"] == ["access_denied"]
            and query["state"] == ["s1"]
        )


class TestTokens:
    def test_the_full_flow_reaches_the_tools(self, client):
        _, _, _, tokens = _connect(client)
        assert tokens["token_type"].lower() == "bearer" and tokens["expires_in"] == 3600
        assert tokens["access_token"].startswith("fc_oat_") and tokens["refresh_token"].startswith(
            "fc_ort_"
        )
        assert _tools(client, tokens["access_token"]).json()["result"]["tools"]

    def test_a_code_works_once_and_only_with_its_verifier(self, client):
        client_id, code, verifier, _ = _connect(client)
        again = client.post(
            "/api/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": CALLBACK,
                "client_id": client_id,
                "code_verifier": verifier,
            },
        )
        assert again.status_code == 400 and again.json()["error"] == "invalid_grant"

        client_id = _register(client).json()["client_id"]
        _, challenge = _pkce()
        request = _consent_request(client, client_id, challenge)
        redirect = client.post("/api/oauth/assistant/approve", json={"request": request}).json()[
            "redirect"
        ]
        code = parse_qs(urlparse(redirect).query)["code"][0]
        wrong = client.post(
            "/api/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": CALLBACK,
                "client_id": client_id,
                "code_verifier": _pkce()[0],
            },
        )
        assert wrong.status_code == 400

    def test_refresh_replaces_the_refresh_token(self, client):
        client_id, _, _, tokens = _connect(client)
        refreshed = _refresh(client, client_id, tokens["refresh_token"])
        assert refreshed.status_code == 200, refreshed.text
        assert _tools(client, refreshed.json()["access_token"])
        _age(tokens["refresh_token"], 61)
        assert _refresh(client, client_id, tokens["refresh_token"]).status_code == 400

    def test_a_refresh_token_is_not_an_access_token(self, client):
        _, _, _, tokens = _connect(client)
        _tools(client, tokens["refresh_token"], expect=401)

    def test_revoking_the_app_in_settings_cuts_it_off(self, client):
        _, _, _, tokens = _connect(client)
        apps = client.get("/api/users/me/assistant-tokens").json()
        assert [(a["name"], a["connected_app"]) for a in apps] == [("Claude", True)]
        assert (
            client.delete(f"/api/users/me/assistant-tokens/{apps[0]['token_id']}").status_code
            == 200
        )
        _tools(client, tokens["access_token"], expect=401)

    def test_a_password_reset_cuts_it_off(self, client):
        from datetime import datetime, timedelta

        _, _, _, tokens = _connect(client)
        with TestingSessionLocal() as db:
            user = db.query(User).filter(User.user_id == TEST_USER_ID).one()
            user.sessions_valid_after = datetime.utcnow() + timedelta(seconds=1)
            db.commit()
        _tools(client, tokens["access_token"], expect=401)

    def test_personal_tokens_still_work(self, client):
        raw = client.post("/api/users/me/assistant-tokens", json={"name": "Laptop"}).json()["token"]
        assert _tools(client, raw).json()["result"]["tools"]


class TestRetriedRefresh:
    """An app that never got the reply, or that refreshed twice at once, asks again."""

    def test_a_retry_within_a_minute_keeps_the_app_connected(self, client):
        client_id, _, _, tokens = _connect(client)
        first = _refresh(client, client_id, tokens["refresh_token"])
        _age(tokens["refresh_token"], 50)
        second = _refresh(client, client_id, tokens["refresh_token"])
        assert (first.status_code, second.status_code) == (200, 200), second.text
        for pair in (first.json(), second.json()):
            assert _tools(client, pair["access_token"])
        # Whichever reply the app kept, it goes on.
        for pair in (first.json(), second.json()):
            assert _refresh(client, client_id, pair["refresh_token"]).status_code == 200
        # One connected app in Account Settings, and disconnecting it ends all of it.
        apps = client.get("/api/users/me/assistant-tokens").json()
        assert [app["name"] for app in apps] == ["Claude"]
        client.delete(f"/api/users/me/assistant-tokens/{apps[0]['token_id']}")
        for pair in (first.json(), second.json()):
            _tools(client, pair["access_token"], expect=401)

    def test_not_once_the_user_disconnected_the_app(self, client):
        client_id, _, _, tokens = _connect(client)
        assert _refresh(client, client_id, tokens["refresh_token"]).status_code == 200
        apps = client.get("/api/users/me/assistant-tokens").json()
        client.delete(f"/api/users/me/assistant-tokens/{apps[0]['token_id']}")
        assert _refresh(client, client_id, tokens["refresh_token"]).status_code == 400

    def test_not_once_the_password_was_reset(self, client):
        client_id, _, _, tokens = _connect(client)
        assert _refresh(client, client_id, tokens["refresh_token"]).status_code == 200
        with TestingSessionLocal() as db:
            user = db.query(User).filter(User.user_id == TEST_USER_ID).one()
            user.sessions_valid_after = datetime.utcnow() + timedelta(seconds=1)
            db.commit()
        assert _refresh(client, client_id, tokens["refresh_token"]).status_code == 400

    @pytest.mark.parametrize("disconnected, status", [(False, 200), (True, 400)])
    def test_two_refreshes_at_once(self, client, monkeypatch, disconnected, status):
        """The second read the token as live before the first replaced it, or the user revoked it."""
        import mcp_server.oauth as oauth

        client_id, _, _, tokens = _connect(client)
        if disconnected:
            apps = client.get("/api/users/me/assistant-tokens").json()
            client.delete(f"/api/users/me/assistant-tokens/{apps[0]['token_id']}")
        else:
            assert _refresh(client, client_id, tokens["refresh_token"]).status_code == 200
        real = oauth._refreshable
        stale_reads = iter([True, True])  # at the load, then at the exchange
        monkeypatch.setattr(oauth, "_refreshable", lambda *a: next(stale_reads, None) or real(*a))
        assert _refresh(client, client_id, tokens["refresh_token"]).status_code == status


def test_an_app_a_user_allowed_can_reconnect_long_after(client):
    from database.models import OAuthClient
    from services.retention_worker import delete_finished_tokens

    allowed, _, _, _ = _connect(client)
    _register(client)  # nobody allowed this one
    apps = client.get("/api/users/me/assistant-tokens").json()
    client.delete(f"/api/users/me/assistant-tokens/{apps[0]['token_id']}")
    with TestingSessionLocal() as db:
        db.query(OAuthClient).update({OAuthClient.created_at: datetime(2020, 1, 1)})
        db.commit()
        delete_finished_tokens(db)
        assert [c.client_id for c in db.query(OAuthClient)] == [allowed]
    _, challenge = _pkce()
    assert _consent_request(client, allowed, challenge)


def test_used_and_expired_codes_are_deleted(client):
    from database.models import OAuthCode
    from services.retention_worker import delete_finished_tokens

    _connect(client)  # one code, used
    with TestingSessionLocal() as db:
        assert db.query(OAuthCode).count() == 1
        delete_finished_tokens(db)
        assert db.query(OAuthCode).count() == 0


def test_registration_rejects_empty_fragments_userinfo_and_oversized_bodies(client):
    from mcp.server.auth.provider import RegistrationError
    from mcp.shared.auth import OAuthClientInformationFull

    import mcp_server.oauth as oauth

    with pytest.raises(RegistrationError):
        oauth.check_redirect_uris(
            OAuthClientInformationFull.model_construct(client_id="c1", redirect_uris=[])
        )

    empty = client.post(
        "/api/oauth/register",
        json={
            "redirect_uris": [],
            "client_name": "Bad",
            "token_endpoint_auth_method": "none",
        },
    )
    assert empty.status_code == 400 and empty.json()["error"] in (
        "invalid_redirect_uri",
        "invalid_client_metadata",
    )

    for bad_uri in (
        "https://claude.ai/cb#fragment",
        "https://evil@claude.ai/cb",
        "https://user:pass@claude.ai/cb",
    ):
        res = _register(client, bad_uri)
        assert res.status_code == 400 and res.json()["error"] == "invalid_redirect_uri"

    huge = client.post(
        "/api/oauth/register",
        content=b'{"redirect_uris":["https://claude.ai/cb"],"client_name":"'
        + (b"a" * 33_000)
        + b'"}',
        headers={"Content-Type": "application/json"},
    )
    assert huge.status_code == 413


def test_confidential_client_secret_encrypted_and_basic_auth_works(client):
    from database.models import OAuthClient

    reg = client.post(
        "/api/oauth/register",
        json={
            "redirect_uris": [CALLBACK],
            "client_name": "Confidential\u202eApp\n",
            "token_endpoint_auth_method": "client_secret_basic",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
        },
    )
    assert reg.status_code == 201, reg.text
    creds = reg.json()
    cid = creds["client_id"]
    csecret = creds["client_secret"]

    with TestingSessionLocal() as db:
        row = db.query(OAuthClient).filter(OAuthClient.client_id == cid).one()
        assert "client_secret" not in row.client_info
        assert "client_secret_encrypted" in row.client_info

    verifier, challenge = _pkce()
    req_token = _consent_request(client, cid, challenge)
    described = client.post("/api/oauth/assistant/describe", json={"request": req_token}).json()
    assert described["client_name"] == "Confidential App"
    assert "\u202e" not in described["client_name"]

    redirect = client.post("/api/oauth/assistant/approve", json={"request": req_token}).json()[
        "redirect"
    ]
    code = parse_qs(urlparse(redirect).query)["code"][0]
    basic = base64.b64encode(f"{cid}:{csecret}".encode()).decode()

    # Basic auth WITHOUT client_id in form body succeeds!
    tokens = client.post(
        "/api/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": CALLBACK,
            "code_verifier": verifier,
        },
        headers={"Authorization": f"Basic {basic}"},
    )
    assert tokens.status_code == 200, tokens.text
    assert _tools(client, tokens.json()["access_token"]).json()["result"]["tools"]

    # RFC 7009 revoke via Basic auth (no client_id in form) revokes refresh + access
    rev = client.post(
        "/api/oauth/revoke",
        data={"token": tokens.json()["refresh_token"]},
        headers={"Authorization": f"Basic {basic}"},
    )
    assert rev.status_code == 200
    _tools(client, tokens.json()["access_token"], expect=401)


def test_public_client_revoke_and_cross_client_isolation(client):
    cid_a, _, _, tokens_a = _connect(client)
    cid_b, _, _, tokens_b = _connect(client)

    # Client B cannot revoke Client A's token
    cross = client.post(
        "/api/oauth/revoke",
        data={"token": tokens_a["refresh_token"], "client_id": cid_b},
    )
    assert cross.status_code == 200
    assert _tools(client, tokens_a["access_token"]).json()["result"]["tools"]

    # Public client A revokes its own refresh token without client_secret
    own = client.post(
        "/api/oauth/revoke",
        data={"token": tokens_a["refresh_token"], "client_id": cid_a},
    )
    assert own.status_code == 200
    _tools(client, tokens_a["access_token"], expect=401)
    # Client B remains unaffected
    assert _tools(client, tokens_b["access_token"]).json()["result"]["tools"]


def test_refresh_replay_revokes_entire_client_grant(client):
    client_id, _, _, first = _connect(client)
    rotated = client.post(
        "/api/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": first["refresh_token"],
            "client_id": client_id,
        },
    )
    assert rotated.status_code == 200
    second = rotated.json()
    assert _tools(client, second["access_token"]).json()["result"]["tools"]

    # Replaying first (already-rotated) refresh token, later than a retry would,
    # fails AND revokes second's grant!
    _age(first["refresh_token"], 61)
    replay = client.post(
        "/api/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": first["refresh_token"],
            "client_id": client_id,
        },
    )
    assert replay.status_code == 400
    _tools(client, second["access_token"], expect=401)


def test_consent_request_works_once_and_rejects_wrong_resource(client):
    client_id = _register(client).json()["client_id"]
    _, challenge = _pkce()

    wrong_res = client.get(
        "/api/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": CALLBACK,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": "https://other.example/api/mcp",
        },
    )
    assert wrong_res.status_code in (302, 307, 400)
    if "location" in wrong_res.headers:
        err = parse_qs(urlparse(wrong_res.headers["location"]).query)
        assert err["error"] == ["invalid_target"]

    req_token = _consent_request(client, client_id, challenge)
    assert (
        client.post("/api/oauth/assistant/describe", json={"request": req_token}).status_code == 200
    )
    assert (
        client.post("/api/oauth/assistant/approve", json={"request": req_token}).status_code == 200
    )
    # Replaying approve, deny, or describe with the spent request fails
    assert (
        client.post("/api/oauth/assistant/approve", json={"request": req_token}).status_code == 400
    )
    assert client.post("/api/oauth/assistant/deny", json={"request": req_token}).status_code == 400
    assert (
        client.post("/api/oauth/assistant/describe", json={"request": req_token}).status_code == 400
    )


def test_last_used_at_is_tracked_on_oauth_refresh_and_preserved(client):
    client_id, _, _, first = _connect(client)
    assert _tools(client, first["access_token"]).json()["result"]["tools"]
    listed = client.get("/api/users/me/assistant-tokens").json()
    assert listed[0]["last_used_at"] is not None

    rotated = client.post(
        "/api/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": first["refresh_token"],
            "client_id": client_id,
        },
    )
    assert rotated.status_code == 200
    listed_after = client.get("/api/users/me/assistant-tokens").json()
    assert listed_after[0]["last_used_at"] is not None


def test_non_local_http_skips_oauth_with_warning_and_keeps_pat_working(monkeypatch, caplog):
    import logging

    import mcp_server.oauth as oauth
    import mcp_server.tools as tools
    from main import app
    from services.auth import get_current_active_user
    from services.database import get_db

    Base.metadata.create_all(bind=engine)
    oauth.reset_consent_limits()
    tools.reset_rate_limits()
    monkeypatch.setattr(oauth, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(tools, "SessionLocal", TestingSessionLocal)
    monkeypatch.setenv("API_URL", "http://demo.example.org")
    monkeypatch.setenv("APP_URL", "http://demo.example.org")
    caplog.set_level(logging.WARNING)
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_active_user] = override_current_user
    try:
        with TestClient(app, follow_redirects=False) as http_client:
            assert "Skipping MCP OAuth" in caplog.text
            assert http_client.post("/api/oauth/register", json={}).status_code == 404
            pat = http_client.post("/api/users/me/assistant-tokens", json={"name": "Demo"}).json()[
                "token"
            ]
            assert _tools(http_client, pat).json()["result"]["tools"]
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(bind=engine)


def test_safe_next_and_decode_access_token_hardening():
    from datetime import timedelta

    from services.auth import decode_access_token
    from services.sign_in import safe_next, seal

    assert safe_next("/dashboard") == "/dashboard"
    assert safe_next("/\t//evil.com") == "/"
    assert safe_next("/\\evil.com") == "/"
    sealed = seal({"sub": str(TEST_USER_ID)}, timedelta(minutes=5), "mcp_authorize")
    assert decode_access_token(sealed) is None


def test_offline_access_scope_is_accepted(client):
    gemini_callback = "https://gemini.google.com/oauth/callback"
    registered = client.post(
        "/api/oauth/register",
        json={
            "redirect_uris": [gemini_callback],
            "client_name": "Gemini",
            "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "scope": "checks offline_access",
        },
    )
    assert registered.status_code == 201, registered.text
    client_id = registered.json()["client_id"]
    verifier, challenge = _pkce()
    auth = client.get(
        "/api/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": gemini_callback,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "g1",
            "scope": "checks offline_access",
        },
    )
    assert auth.status_code in (302, 307), auth.text
    request_token = parse_qs(urlparse(auth.headers["location"]).query)["request"][0]
    redirect = client.post("/api/oauth/assistant/approve", json={"request": request_token}).json()[
        "redirect"
    ]
    code = parse_qs(urlparse(redirect).query)["code"][0]
    tokens = client.post(
        "/api/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": gemini_callback,
            "client_id": client_id,
            "code_verifier": verifier,
        },
    )
    assert tokens.status_code == 200, tokens.text
    body = tokens.json()
    assert "checks" in body["scope"].split()
    assert _tools(client, body["access_token"]).json()["result"]["tools"]


class TestRateLimits:
    """Connectors call from their providers' servers: one address carries many people."""

    @pytest.fixture(autouse=True)
    def addresses(self, monkeypatch):
        """The caller's address, from a header, so a test can call from two."""
        import mcp_server.server as server

        monkeypatch.setattr(
            server, "_client_key", lambda request: request.headers.get("x-test-address", "a")
        )
        return server

    def test_each_token_has_its_own_allowance(self, client, addresses, monkeypatch):
        monkeypatch.setattr(addresses, "_MCP_TOKEN_LIMIT", parse("2/minute"))
        first = _connect(client)[3]["access_token"]
        second = _connect(client)[3]["access_token"]
        _tools(client, first)
        _tools(client, first)
        _tools(client, first, expect=429)
        _tools(client, second)

    def test_calls_without_a_token_count_against_the_address(self, client, addresses, monkeypatch):
        monkeypatch.setattr(addresses, "_MCP_IP_LIMIT", parse("2/minute"))
        token = _connect(client)[3]["access_token"]

        def anonymous(address="a"):
            return client.post(
                "/api/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                headers={**HEADERS, "x-test-address": address},
            ).status_code

        assert [anonymous(), anonymous(), anonymous()] == [401, 401, 429]
        assert anonymous("b") == 401
        _tools(client, token)

    def test_an_address_that_keeps_sending_bad_tokens_is_stopped(
        self, client, addresses, monkeypatch
    ):
        monkeypatch.setattr(addresses, "_FAILED_IP_LIMIT", parse("2/minute"))
        token = _connect(client)[3]["access_token"]
        _tools(client, "fc_oat_wrong-1", expect=401)
        _tools(client, "fc_oat_wrong-2", expect=401)
        _tools(client, "fc_oat_wrong-3", expect=429)
        _tools(client, token, expect=429)
        response = client.post(
            "/api/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={**HEADERS, "Authorization": f"Bearer {token}", "x-test-address": "b"},
        )
        assert response.status_code == 200, response.text

    def test_each_client_has_its_own_allowance_for_tokens(self, client, addresses, monkeypatch):
        monkeypatch.setattr(addresses, "_OAUTH_CLIENT_LIMIT", parse("2/minute"))
        first_id, _, _, first = _connect(client)
        second_id, _, _, second = _connect(client)
        refreshed = _refresh(client, first_id, first["refresh_token"])
        assert refreshed.status_code == 200, refreshed.text
        again = _refresh(client, first_id, refreshed.json()["refresh_token"])
        assert again.status_code == 429
        assert _refresh(client, second_id, second["refresh_token"]).status_code == 200

    def test_failed_token_requests_count_against_the_address(self, client, addresses, monkeypatch):
        monkeypatch.setattr(addresses, "_FAILED_IP_LIMIT", parse("2/minute"))
        client_id = _register(client).json()["client_id"]
        assert _refresh(client, client_id, "not-a-refresh-token").status_code == 400
        assert _refresh(client, "not-a-client", "not-a-refresh-token").status_code == 401
        assert _refresh(client, client_id, "not-a-refresh-token").status_code == 429

    def test_many_people_can_connect_through_one_assistant_in_an_hour(self, client):
        for _ in range(25):
            assert _register(client).status_code == 201
