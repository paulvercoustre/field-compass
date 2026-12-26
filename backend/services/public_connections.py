"""
Connections that only reach addresses the server may call.

An address someone typed is checked by name when it is saved and before each
request (services/ai_endpoints.py, services/kobo_servers.py). These connect to
the address that was checked: the name is looked up once, every address it has
is checked, and the connection goes to one of those. The certificate is still
checked against the name.

Through an outgoing proxy (HTTPS_PROXY), the proxy looks names up and connects,
so its own rules apply. Hosts in NO_PROXY are connected to directly, and checked.
"""

from __future__ import annotations

import socket
from collections.abc import Callable, Iterable
from typing import Any

import httpcore
import httpx
from httpx._utils import get_environment_proxies
from urllib3 import HTTPSConnectionPool
from urllib3.connection import HTTPSConnection
from urllib3.exceptions import ConnectTimeoutError, NewConnectionError

# The addresses a host may be called at, in the order to try them. Raises a
# ValueError when it has one the server must not call.
Lookup = Callable[[str, int], list[str]]


def https_pool(lookup: Lookup) -> type[HTTPSConnectionPool]:
    """A urllib3 pool class (what requests connects with) that connects through ``lookup``."""

    class CheckedConnection(HTTPSConnection):
        def _new_conn(self) -> socket.socket:
            if self.proxy:
                return super()._new_conn()
            host = self._dns_host
            failure: Exception | None = None
            try:
                for address in lookup(host, self.port):
                    # Where it connects. The certificate is checked against
                    # the name, put back before connect() reads it.
                    self._dns_host = address
                    try:
                        return super()._new_conn()
                    except (NewConnectionError, ConnectTimeoutError) as exc:
                        failure = exc
            finally:
                self._dns_host = host
            raise failure or NewConnectionError(self, f"Could not find {host}.")

    class CheckedPool(HTTPSConnectionPool):
        ConnectionCls = CheckedConnection  # type: ignore[assignment]

    return CheckedPool


class _CheckedBackend(httpcore.NetworkBackend):
    def __init__(self, lookup: Lookup) -> None:
        self._lookup = lookup
        self._sockets = httpcore.SyncBackend()

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.NetworkStream:
        try:
            addresses = self._lookup(host, port)
        except ValueError as exc:
            raise httpcore.ConnectError(str(exc)) from exc
        failure: Exception | None = None
        for address in addresses:
            try:
                return self._sockets.connect_tcp(
                    address, port, timeout, local_address, socket_options
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                failure = exc
        raise failure or httpcore.ConnectError(f"Could not find {host}.")

    def sleep(self, seconds: float) -> None:
        self._sockets.sleep(seconds)


def httpx_connections(lookup: Lookup) -> dict[str, Any]:
    """
    The ``transport`` and ``mounts`` of an httpx client that connects through
    ``lookup``, except where the environment names a proxy. A client given a
    transport ignores those, so they are mounted here, and a host NO_PROXY
    leaves out is connected to directly, through ``lookup``.
    """
    transport = httpx.HTTPTransport()
    # httpx has no option for it; httpcore, underneath, does.
    transport._pool = httpcore.ConnectionPool(
        ssl_context=httpx.create_ssl_context(),
        max_connections=100,
        max_keepalive_connections=20,
        keepalive_expiry=5.0,
        network_backend=_CheckedBackend(lookup),
    )
    mounts = {
        pattern: httpx.HTTPTransport(proxy=proxy) if proxy else None
        for pattern, proxy in get_environment_proxies().items()
    }
    return {"transport": transport, "mounts": mounts}
