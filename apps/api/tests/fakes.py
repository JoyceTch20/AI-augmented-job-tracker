"""Test doubles for external systems."""

import json
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx

from careerpilot.documents.application.ports import ScannerUnavailableError
from careerpilot.documents.domain.documents import ScanResult, ScanStatus
from careerpilot.extraction.application.ports import ExtractorError
from careerpilot.extraction.domain.model import Candidate, LlmUsage
from careerpilot.identity.application.services import pkce_challenge
from careerpilot.identity.domain.model import ExternalIdentity
from careerpilot.shared.errors import AuthenticationError
from tests.samples import EICAR_MARKER


class FakeOidcProvider:
    """Stands in for Google: `identities` maps an authorization code to the identity it yields.

    It also checks what a real provider checks: the nonce and the PKCE verifier must match the
    ones from the authorization request.
    """

    name = "google"

    def __init__(self) -> None:
        self.identities: dict[str, ExternalIdentity] = {}
        self.challenges: dict[str, str] = {}  # nonce -> code_challenge
        self.reauth_requests = 0

    def authorization_url(
        self, *, state: str, nonce: str, code_challenge: str, reauth: bool
    ) -> str:
        self.challenges[nonce] = code_challenge
        self.reauth_requests += int(reauth)
        return "https://idp.example/authorize?" + urlencode({"state": state, "nonce": nonce})

    async def exchange(self, *, code: str, code_verifier: str, nonce: str) -> ExternalIdentity:
        challenge = self.challenges.pop(nonce, None)
        identity = self.identities.get(code)
        if identity is None or challenge != pkce_challenge(code_verifier):
            raise AuthenticationError("Google sign-in failed", code="OIDC_FAILED")
        return identity


class FakeScanner:
    """Stands in for ClamAV: files containing the test marker are infected; can be made to fail."""

    def __init__(self) -> None:
        self.fail = False
        self.unavailable = False
        self.scanned = 0

    async def scan(self, content: bytes) -> ScanResult:
        self.scanned += 1
        if self.unavailable:
            raise ScannerUnavailableError("test")
        if self.fail:
            return ScanResult(ScanStatus.FAILED, "fake")
        if EICAR_MARKER in content:
            return ScanResult(ScanStatus.INFECTED, "fake", "Test.Marker")
        return ScanResult(ScanStatus.CLEAN, "fake")


class FakeFactExtractor:
    """Stands in for Claude: returns preset candidates, or raises a preset error."""

    model = "claude-opus-5-5"
    max_output_tokens = 16_000

    def __init__(self, candidates: list[Candidate] | None = None) -> None:
        self.candidates = candidates or []
        self.error: ExtractorError | None = None
        self.texts: list[str] = []

    async def extract(self, cv_text: str) -> "FakeExtraction":
        self.texts.append(cv_text)
        if self.error is not None:
            raise self.error
        return FakeExtraction(
            list(self.candidates), LlmUsage(self.model, input_tokens=3_000, output_tokens=1_000)
        )


@dataclass(frozen=True)
class FakeExtraction:
    candidates: list[Candidate]
    usage: LlmUsage


class FakeJobWeb:
    """Stands in for the internet when reading job sources: URL -> (status, content type, body).

    Requests to unknown URLs get a 404; URLs in `down` fail to connect. `requests` records every
    URL asked for.
    """

    def __init__(self) -> None:
        self.pages: dict[str, tuple[int, str, bytes, dict[str, str]]] = {}
        self.down: set[str] = set()
        self.requests: list[str] = []

    def add(
        self,
        url: str,
        body: object,
        *,
        status: int = 200,
        content_type: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        if isinstance(body, bytes | str):
            data = body.encode() if isinstance(body, str) else body
            kind = content_type or "text/html; charset=utf-8"
        else:
            data = json.dumps(body).encode()
            kind = content_type or "application/json"
        self.pages[url] = (status, kind, data, headers or {})

    def handle(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.requests.append(url)
        if url in self.down:
            raise httpx.ConnectError("connection refused", request=request)
        status, kind, data, headers = self.pages.get(url, (404, "text/plain", b"not found", {}))
        return httpx.Response(status, headers={"content-type": kind, **headers}, content=data)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handle), follow_redirects=False)
