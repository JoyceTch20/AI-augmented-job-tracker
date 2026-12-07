"""Test doubles for external systems."""

from urllib.parse import urlencode

from careerpilot.documents.application.ports import ScannerUnavailableError
from careerpilot.documents.domain.documents import ScanResult, ScanStatus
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
