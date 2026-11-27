from .constants import HTTP_ERROR_MAX, HTTP_ERROR_MIN


def is_error_status(code: object) -> bool:
    """True for an int (not bool) in the 4xx/5xx range."""
    return isinstance(code, int) and not isinstance(code, bool) and HTTP_ERROR_MIN <= code <= HTTP_ERROR_MAX
