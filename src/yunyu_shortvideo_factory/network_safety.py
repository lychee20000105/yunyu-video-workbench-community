"""Outbound URL validation shared by model and local-service integrations."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3 import PoolManager
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import NewConnectionError


BLOCKED_HOSTNAMES = {
    "169.254.169.254",
    "metadata.google.internal",
    "metadata.azure.internal",
    "metadata.amazonaws.com",
    "instance-data.ec2.internal",
}


def validate_outbound_url(value: str, *, resolve_host: bool = True) -> str:
    """Return a normalized HTTP URL or raise ValueError for unsafe input.

    Private and loopback addresses are intentionally allowed because the
    product supports local Ollama and LAN model gateways. The request caller
    must still disable redirects so a safe-looking endpoint cannot redirect
    into a different origin.
    """

    raw = str(value or "").strip()
    if not raw:
        raise ValueError("模型服务地址不能为空。")
    try:
        parsed = urlparse(raw)
        scheme = parsed.scheme.lower()
        hostname = (parsed.hostname or "").strip().lower().rstrip(".")
        port = parsed.port
    except ValueError as exc:
        raise ValueError("模型服务地址格式无效。") from exc
    if scheme not in {"http", "https"}:
        raise ValueError("模型服务地址只允许使用 HTTP 或 HTTPS。")
    if not hostname or parsed.username or parsed.password:
        raise ValueError("模型服务地址不能包含用户名或密码。")
    if parsed.query or parsed.fragment:
        raise ValueError("模型服务地址不能包含查询参数或片段。")
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("模型服务端口无效。")
    if _looks_like_ambiguous_ip(hostname) and not _is_ip_literal(hostname):
        raise ValueError("模型服务地址必须使用标准 IP 或域名格式。")
    if _blocked_hostname(hostname):
        raise ValueError("模型服务地址指向被禁止的元数据或特殊地址。")

    addresses = _resolve_addresses(hostname, port or (443 if scheme == "https" else 80)) if resolve_host else []
    if _is_ip_literal(hostname) and _forbidden_ip(hostname):
        raise ValueError("模型服务地址指向未指定、组播或链路本地地址。")
    if any(_forbidden_ip(address) for address in addresses):
        raise ValueError("模型服务主机解析到了未指定、组播或链路本地地址。")
    return parsed._replace(scheme=scheme).geturl().rstrip("/")


def assert_safe_outbound_url(value: str, *, resolve_host: bool = True) -> str:
    return validate_outbound_url(value, resolve_host=resolve_host)


def safe_outbound_session() -> requests.Session:
    """Create a no-proxy session that validates the peer after connect.

    A hostname can resolve safely during validation and resolve again to a
    forbidden address while urllib3 opens the TCP connection. The adapter
    below retains the hostname for HTTP Host and HTTPS SNI, then validates the
    address the socket actually reached before any request bytes are sent.
    """

    session = _SafeOutboundSession()
    session.trust_env = False
    adapter = _PeerValidatingAdapter(pool_connections=4, pool_maxsize=4, max_retries=0)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


class _SafeOutboundSession(requests.Session):
    """Reject unsafe targets and redirects even when a caller forgets flags."""

    def request(self, method, url, **kwargs):  # type: ignore[no-untyped-def]
        validate_outbound_url(str(url))
        if kwargs.get("proxies"):
            raise ValueError("outbound proxies are disabled")
        kwargs["allow_redirects"] = False
        return super().request(method, url, **kwargs)

    def send(self, request, **kwargs):  # type: ignore[no-untyped-def]
        validate_outbound_url(str(request.url))
        if kwargs.get("proxies"):
            raise ValueError("outbound proxies are disabled")
        kwargs["allow_redirects"] = False
        return super().send(request, **kwargs)


class _PeerValidatingHTTPConnection(HTTPConnection):
    def _new_conn(self):  # type: ignore[no-untyped-def]
        return _validate_connected_socket(self, super()._new_conn())


class _PeerValidatingHTTPSConnection(HTTPSConnection):
    def _new_conn(self):  # type: ignore[no-untyped-def]
        return _validate_connected_socket(self, super()._new_conn())


class _PeerValidatingHTTPConnectionPool(HTTPConnectionPool):
    ConnectionCls = _PeerValidatingHTTPConnection


class _PeerValidatingHTTPSConnectionPool(HTTPSConnectionPool):
    ConnectionCls = _PeerValidatingHTTPSConnection


class _PeerValidatingAdapter(HTTPAdapter):
    def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):  # type: ignore[no-untyped-def]
        self._pool_connections = connections
        self._pool_maxsize = maxsize
        self._pool_block = block
        self.poolmanager = PoolManager(num_pools=connections, maxsize=maxsize, block=block, **pool_kwargs)
        self.poolmanager.pool_classes_by_scheme = {
            "http": _PeerValidatingHTTPConnectionPool,
            "https": _PeerValidatingHTTPSConnectionPool,
        }


def _validate_connected_socket(connection, sock):  # type: ignore[no-untyped-def]
    try:
        peer = str(sock.getpeername()[0])
        if _forbidden_ip(peer):
            raise ValueError("connected peer is a forbidden address")
    except (OSError, ValueError) as exc:
        try:
            sock.close()
        finally:
            raise NewConnectionError(connection, "refused unsafe connected peer") from exc
    return sock


def _blocked_hostname(hostname: str) -> bool:
    return hostname in BLOCKED_HOSTNAMES or hostname.endswith(".metadata.google.internal")


def _is_ip_literal(hostname: str) -> bool:
    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        return False


def _looks_like_ambiguous_ip(hostname: str) -> bool:
    """Reject decimal, hexadecimal, and octal IP spellings before requests parses them."""
    lowered = hostname.lower()
    if lowered.isdigit() or lowered.startswith("0x"):
        return True
    labels = lowered.split(".")
    if len(labels) != 4:
        return False
    return all(label.isdigit() or label.startswith("0x") for label in labels)


def _forbidden_ip(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    if address.is_unspecified or address.is_multicast or address.is_link_local:
        return True
    return address in ipaddress.ip_network("0.0.0.0/8")


def _resolve_addresses(hostname: str, port: int) -> list[str]:
    if _is_ip_literal(hostname):
        return [hostname]
    try:
        records = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        # Custom model gateways may only resolve inside the runtime network.
        # The actual request will still fail closed on connection errors.
        return []
    result: list[str] = []
    for record in records:
        address = str(record[4][0])
        if address not in result:
            result.append(address)
    return result
