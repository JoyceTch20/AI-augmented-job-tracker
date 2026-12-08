"""Test doubles for external systems."""

import json
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx

from careerpilot.builder.application.ports import CompileError, CompileResult
from careerpilot.documents.application.ports import ScannerUnavailableError
from careerpilot.documents.domain.documents import ScanResult, ScanStatus
from careerpilot.extraction.application.ports import ExtractorError
from careerpilot.extraction.domain.model import Candidate, LlmUsage
from careerpilot.identity.application.services import pkce_challenge
from careerpilot.identity.domain.model import ExternalIdentity
from careerpilot.mail.application.ports import Grant, Refreshed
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


class FakeCompiler:
    """Stands in for Tectonic in API tests: a real (tiny) PDF whose text is the document's
    words, so the PDF checks run. Real compilation is tested in test_latex_compile.py."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.fail_next: str | None = None

    async def compile(self, tex: str) -> CompileResult:
        self.calls.append(tex)
        if self.fail_next:
            code, self.fail_next = self.fail_next, None
            raise CompileError(code, "The PDF could not be built.", "! fake failure")
        body = tex.split("\\begin{document}", 1)[-1]
        return CompileResult(pdf=text_pdf(_plain(body)), log="")


def _plain(tex: str) -> str:
    text = re.sub(r"\\[a-zA-Z]+", " ", tex)  # commands
    text = re.sub(r"[{}\\\[\]]", " ", text)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", text)


def text_pdf(text: str, per_page: int = 8000) -> bytes:
    """A minimal valid PDF (Helvetica) holding `text`, wrapped in 90-character lines."""
    chunks = [text[i : i + per_page] for i in range(0, max(len(text), 1), per_page)] or [""]
    objects: list[bytes] = []
    kids = []
    page_ids = []
    font_id = 3
    next_id = 4
    contents = []
    for chunk in chunks:
        lines = [chunk[i : i + 90] for i in range(0, len(chunk), 90)]
        ops = ["BT /F1 9 Tf 40 800 Td 11 TL"]
        for line in lines:
            safe = line.replace("\\", "").replace("(", "").replace(")", "")
            ops.append(f"({safe}) Tj T*")
        ops.append("ET")
        stream = "\n".join(ops).encode("latin-1", "replace")
        contents.append((next_id, stream))
        page_ids.append(next_id + 1)
        next_id += 2
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{p} 0 R" for p in page_ids)
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for (content_id, stream), _page_id in zip(contents, page_ids, strict=True):
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {content_id} 0 R >>".encode()
        )
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


class FakeGmail:
    """Google OAuth and the Gmail API, in memory. Records every call; never logs a token."""

    def __init__(self) -> None:
        self.account = "dana.martin@gmail.com"
        self.challenges: dict[str, str] = {}  # state -> code_challenge
        self.grant_scopes = [
            "openid",
            "email",
            "https://www.googleapis.com/auth/gmail.compose",
        ]
        self.refresh_revoked = False
        self.expires_in: int | None = 3600
        self.refreshes = 0
        self.revoked: list[str] = []
        self.rejected_access: set[str] = set()
        self.drafts: list[tuple[str, bytes]] = []
        self.sent: list[tuple[str, bytes]] = []
        self._n = 0

    # --- OAuthClient ---
    def authorization_url(self, *, state: str, code_challenge: str, login_hint: str | None) -> str:
        self.challenges[state] = code_challenge
        return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({"state": state})

    async def exchange(self, *, code: str, code_verifier: str) -> Grant:
        from careerpilot.mail.application.ports import MailProviderError

        if pkce_challenge(code_verifier) not in self.challenges.values():
            raise MailProviderError("bad verifier", code="OAUTH_CODE_REFUSED")
        if code != "good-code":
            raise MailProviderError("refused", code="OAUTH_CODE_REFUSED")
        self._n += 1
        return Grant(
            access_token=f"access-{self._n}",
            refresh_token=f"refresh-{self._n}",
            expires_in=self.expires_in,
            scopes=list(self.grant_scopes),
            email=self.account,
        )

    async def refresh(self, refresh_token: str) -> Refreshed:
        from careerpilot.mail.application.ports import TokenRevokedError

        if self.refresh_revoked:
            raise TokenRevokedError
        self.refreshes += 1
        return Refreshed(access_token=f"refreshed-{self.refreshes}", expires_in=3600)

    async def revoke(self, token: str) -> None:
        self.revoked.append(token)

    # --- MailApi ---
    async def create_draft(self, access_token: str, raw: bytes) -> str:
        self._check(access_token)
        self.drafts.append((access_token, raw))
        return f"draft-{len(self.drafts)}"

    async def send(self, access_token: str, raw: bytes) -> str:
        self._check(access_token)
        self.sent.append((access_token, raw))
        return f"msg-{len(self.sent)}"

    def _check(self, access_token: str) -> None:
        from careerpilot.mail.application.ports import AccessTokenRejectedError

        if access_token in self.rejected_access:
            raise AccessTokenRejectedError
