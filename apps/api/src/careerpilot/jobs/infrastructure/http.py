"""Outbound HTTP for reading job sources on the user's behalf.

- Connections go only to public IP addresses. The check runs when the socket is opened, on the
  address actually used, so a DNS answer that changes between check and use (DNS rebinding)
  cannot reach an internal service.
- Redirects are followed by hand (at most 3), each target checked like the original URL.
- Bodies are size-capped while streaming; timeouts are short.
"""

import socket
from collections.abc import Iterable
from dataclasses import dataclass

import anyio
import httpcore
import httpx

from careerpilot.jobs.application.ports import SourceError
from careerpilot.jobs.domain.urls import UrlRefusedError, check_url, is_public_ip

USER_AGENT = "CareerPilot/0.1 (job search assistant; fetches pages a user asked for)"
NOT_PUBLIC = "address is not public"
MAX_REDIRECTS = 3


class PublicOnlyBackend(httpcore.AsyncNetworkBackend):
    def __init__(self, inner: httpcore.AsyncNetworkBackend | None = None) -> None:
        self._inner = inner or httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109 - the interface httpcore defines
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        try:
            infos = await anyio.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise httpcore.ConnectError(f"cannot resolve {host}") from exc
        addresses = [str(info[4][0]) for info in infos]
        if not addresses or not all(is_public_ip(a) for a in addresses):
            raise httpcore.ConnectError(NOT_PUBLIC)
        # Connect to the checked address; TLS still verifies the original host name.
        return await self._inner.connect_tcp(
            addresses[0], port, timeout, local_address, socket_options
        )

    async def connect_unix_socket(
        self, *args: object, **kwargs: object
    ) -> httpcore.AsyncNetworkStream:
        raise httpcore.ConnectError("unix sockets are not allowed")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def public_client(timeout: float = 10.0) -> httpx.AsyncClient:
    transport = httpx.AsyncHTTPTransport(retries=0)
    transport._pool = httpcore.AsyncConnectionPool(  # no public hook for a network backend
        ssl_context=httpx.create_ssl_context(),
        max_connections=10,
        network_backend=PublicOnlyBackend(),
    )
    return httpx.AsyncClient(
        transport=transport,
        follow_redirects=False,
        timeout=httpx.Timeout(timeout, connect=5.0),
        headers={"User-Agent": USER_AGENT},
    )


@dataclass(frozen=True, slots=True)
class Fetched:
    url: str  # after redirects
    status: int
    content_type: str
    body: bytes


def _refused(exc: UrlRefusedError) -> SourceError:
    return SourceError(exc.code, str(exc))


async def fetch(
    client: httpx.AsyncClient, url: str, *, max_bytes: int = 2_000_000, accept: str = "*/*"
) -> Fetched:
    """GET with checked redirects and a size cap. Network problems become SourceError."""
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        try:
            check_url(current)
        except UrlRefusedError as exc:
            raise _refused(exc) from exc
        try:
            async with client.stream("GET", current, headers={"Accept": accept}) as response:
                if response.is_redirect and "location" in response.headers:
                    current = str(response.url.join(response.headers["location"]))
                    continue
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > max_bytes:
                        raise SourceError("PAGE_TOO_LARGE", "This page is too large to read")
                return Fetched(
                    str(response.url),
                    response.status_code,
                    response.headers.get("content-type", "").split(";")[0].strip().lower(),
                    bytes(body),
                )
        except httpx.ConnectError as exc:
            if NOT_PUBLIC in str(exc):
                raise SourceError(
                    "URL_NOT_PUBLIC", "This address is not on the public internet"
                ) from exc
            raise SourceError("SOURCE_UNAVAILABLE", "The site could not be reached") from exc
        except httpx.TimeoutException as exc:
            raise SourceError("SOURCE_UNAVAILABLE", "The site took too long to answer") from exc
        except httpx.HTTPError as exc:
            raise SourceError("SOURCE_UNAVAILABLE", "The site could not be read") from exc
    raise SourceError("SOURCE_UNAVAILABLE", "Too many redirects")
