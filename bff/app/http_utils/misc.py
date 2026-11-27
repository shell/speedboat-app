from .constants import AUTHORIZATION_HEADER, HTTP_ERROR_MAX, HTTP_ERROR_MIN


def bearer_auth(token: str) -> dict[str, str]:
    """`Authorization: Bearer <token>` as a headers dict."""
    return {AUTHORIZATION_HEADER: f"Bearer {token}"}

def is_error_status(code: object) -> bool:
    """True for an int (not bool) in the 4xx/5xx range."""
    return isinstance(code, int) and not isinstance(code, bool) and HTTP_ERROR_MIN <= code <= HTTP_ERROR_MAX
