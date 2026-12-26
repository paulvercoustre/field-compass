"""
A connection goes to the address that was checked (services/public_connections.py),
whatever the name resolves to a moment later.
"""

import socket

import httpcore
import httpx
import pytest
from urllib3.util import connection as urllib3_connection

from services import ai_client, ai_endpoints, kobo_servers
from services.ai_client import AIClient, ResolvedProvider
from services.kobo_servers import KoboAddressBlocked, kobo_session
from services.public_connections import httpx_connections
from tests.conftest import PUBLIC_IP


@pytest.fixture(autouse=True)
def no_proxy(monkeypatch):
    for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy", "NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)


def _answering(*answers):
    """A resolver giving each answer in turn, then the last one again."""
    left = list(answers)

    def resolve(host, port, **_):
        addresses = left.pop(0) if len(left) > 1 else left[0]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in addresses]

    return resolve


@pytest.fixture
def connected(monkeypatch):
    """The addresses connected to. Every connection is refused, so nothing leaves the test."""
    addresses = []

    def refuse(address, *args, **kwargs):
        addresses.append(address[0])
        raise ConnectionRefusedError("refused by the test")

    monkeypatch.setattr(urllib3_connection, "create_connection", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    return addresses


class TestKobo:
    def test_connects_to_the_checked_address(self, monkeypatch, connected):
        monkeypatch.setattr(kobo_servers, "resolve_host", _answering([PUBLIC_IP]))
        with pytest.raises(kobo_servers.requests.ConnectionError) as failed:
            kobo_session().get("https://kobo.example.org/api/v2/assets/")
        assert not isinstance(failed.value, KoboAddressBlocked)
        assert connected == [PUBLIC_IP]

    def test_a_name_that_turns_private_is_refused(self, monkeypatch, connected):
        monkeypatch.setattr(kobo_servers, "resolve_host", _answering([PUBLIC_IP], ["10.0.0.7"]))
        with pytest.raises(KoboAddressBlocked, match="private or local"):
            kobo_session().get("https://kobo.example.org/api/v2/assets/")
        assert connected == []

    def test_the_next_address_is_tried(self, monkeypatch, connected):
        monkeypatch.setattr(kobo_servers, "resolve_host", _answering([PUBLIC_IP, "1.1.1.1"]))
        with pytest.raises(kobo_servers.requests.ConnectionError):
            kobo_session().get("https://kobo.example.org/api/v2/assets/")
        assert connected == [PUBLIC_IP, "1.1.1.1"]


class TestAI:
    def test_connects_to_the_checked_address(self, connected):
        options = httpx_connections(lambda host, port: [PUBLIC_IP])
        with httpx.Client(**options) as client, pytest.raises(httpx.ConnectError):
            client.get("https://llm.example/v1/models")
        assert connected == [PUBLIC_IP]

    def test_a_name_that_turns_private_is_refused(self, monkeypatch, connected):
        monkeypatch.setattr(ai_endpoints.socket, "getaddrinfo", _answering(["169.254.169.254"]))
        options = httpx_connections(ai_endpoints.public_addresses)
        refused = pytest.raises(httpx.ConnectError, match="private or local")
        with httpx.Client(**options) as client, refused:
            client.get("https://llm.example/v1/models")
        assert connected == []

    def test_a_proxy_connects_except_for_the_hosts_it_leaves_out(self, monkeypatch, connected):
        monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:3128")
        monkeypatch.setenv("NO_PROXY", "direct.example")
        monkeypatch.setattr(ai_endpoints.socket, "getaddrinfo", _answering(["10.0.0.7"]))
        with httpx.Client(**httpx_connections(ai_endpoints.public_addresses)) as client:
            with pytest.raises(httpx.ConnectError, match="private or local"):
                client.get("https://direct.example/v1/models")
            assert connected == []
            with pytest.raises(httpx.ConnectError, match="refused by the test"):
                client.get("https://proxied.example/v1/models")
            assert connected == ["127.0.0.1"]

    def test_a_users_endpoint_is_called_through_it(self, monkeypatch):
        own = ResolvedProvider(api_key="k", model="m", connection_id="c1")  # type: ignore[arg-type]
        operators = ResolvedProvider(api_key="k", model="m")

        def checked(provider):
            with AIClient._http_client(provider) as client:
                pool = client._transport._pool  # type: ignore[attr-defined]
                return not isinstance(pool._network_backend, httpcore.SyncBackend)

        assert checked(own)
        assert not checked(operators)
        monkeypatch.setattr(ai_client, "private_endpoints_allowed", lambda: True)
        assert not checked(own)
