from careerpilot.identity.application.services import AuthService
from careerpilot.shared.api.auth import Principal


class SessionAuthenticator:
    """Adapts AuthService to the shared `Authenticator` protocol used by every router."""

    def __init__(self, auth: AuthService) -> None:
        self._auth = auth

    async def authenticate(self, session_token: str) -> Principal | None:
        user = await self._auth.resolve(session_token)
        if user is None:
            return None
        return Principal(
            user_id=user.user_id,
            session_id=user.session_id,
            email=user.email,
            display_name=user.display_name,
            locale=user.locale,
            role=user.role.value,
            csrf_hash=user.csrf_hash,
            reauth_at=user.reauth_at,
        )
