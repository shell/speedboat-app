from .constants import AUTHORIZATION_HEADER


def bearer_auth(token: str) -> dict[str, str]:
    """`Authorization: Bearer <token>` as a headers dict."""
    return {AUTHORIZATION_HEADER: f"Bearer {token}"}
