"""OAuth for web connectors: registration, consent, codes with PKCE, tokens, refresh, revoke."""

import base64
import hashlib
import secrets
from datetime import datetime
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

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
        refreshed = client.post(
            "/api/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": tokens["refresh_token"],
                "client_id": client_id,
            },
        )
        assert refreshed.status_code == 200, refreshed.text
        assert _tools(client, refreshed.json()["access_token"])
        reused = client.post(
            "/api/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": tokens["refresh_token"],
                "client_id": client_id,
            },
        )
        assert reused.status_code == 400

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


class TestRace:
    def test_a_refresh_token_is_consumed_once_even_if_both_read_it_live(self, client, monkeypatch):
        """Two refreshes racing: the second read the token as live before the first revoked it."""
        import mcp_server.oauth as oauth
        from database.models import ApiToken
        from services import api_tokens

        client_id, _, _, tokens = _connect(client)
        with TestingSessionLocal() as db:
            row = (
                db.query(ApiToken)
                .filter(ApiToken.token_hash == api_tokens.hash_token(tokens["refresh_token"]))
                .one()
            )
            row.revoked_at = datetime.utcnow()  # the first refresh got there first
            db.commit()
        # The second request's read happened before that: to it, the token looked live.
        monkeypatch.setattr(oauth.api_tokens, "is_live", lambda *args, **kwargs: True)
        refused = client.post(
            "/api/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": tokens["refresh_token"],
                "client_id": client_id,
            },
        )
        assert refused.status_code == 400 and refused.json()["error"] == "invalid_grant"


def test_used_and_expired_codes_are_deleted(client):
    from database.models import OAuthClient, OAuthCode
    from services.retention_worker import delete_finished_tokens

    _connect(client)  # one code, used
    with TestingSessionLocal() as db:
        assert db.query(OAuthCode).count() == 1
        # Recent or in-use client stays; 31-day-old unused client is removed
        stale = OAuthClient(
            client_id="abandoned-old-client",
            client_info={"client_id": "abandoned-old-client", "redirect_uris": [CALLBACK]},
            created_at=datetime.utcnow() - __import__("datetime").timedelta(days=31),
        )
        db.add(stale)
        db.commit()
        delete_finished_tokens(db)
        assert db.query(OAuthCode).count() == 0
        assert (
            db.query(OAuthClient).filter(OAuthClient.client_id == "abandoned-old-client").first()
            is None
        )
        assert db.query(OAuthClient).count() == 1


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

    # Replaying first (already-rotated) refresh token fails AND revokes second's grant!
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
