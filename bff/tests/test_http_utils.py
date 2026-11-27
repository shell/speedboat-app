import pytest

from app.http_utils.asgi import get_header, with_header
from app.http_utils.auth import bearer_auth
from app.http_utils.sse import SseParser, encode_data_event
from app.http_utils.status import is_error_status


def test_encode_single_line():
    assert encode_data_event('{"a":1}') == b'data: {"a":1}\n\n'


def test_encode_multiline_round_trips_through_parser():
    payload = "line one\nline two"
    assert encode_data_event(payload) == b"data: line one\ndata: line two\n\n"
    assert SseParser().feed(encode_data_event(payload)) == [payload]


def test_get_header_is_case_insensitive():
    scope = {"headers": [(b"x-request-id", b"abc12345")]}
    assert get_header(scope, "X-Request-ID") == "abc12345"
    assert get_header(scope, "X-Missing") is None
    assert get_header({}, "X-Request-ID") is None


def test_with_header_replaces_existing_value():
    msg = {"type": "http.response.start", "status": 200,
           "headers": [(b"content-type", b"text/plain"), (b"x-request-id", b"old")]}
    out = with_header(msg, "X-Request-ID", "new")
    assert out["headers"] == [(b"content-type", b"text/plain"), (b"x-request-id", b"new")]
    assert msg["headers"][1] == (b"x-request-id", b"old")  # original untouched


def test_bearer_auth():
    assert bearer_auth("psk-a-b") == {"Authorization": "Bearer psk-a-b"}


@pytest.mark.parametrize("code,expected", [
    (400, True), (599, True), (399, False), (600, False), (None, False), (True, False), ("500", False),
])
def test_is_error_status(code, expected):
    assert is_error_status(code) is expected
