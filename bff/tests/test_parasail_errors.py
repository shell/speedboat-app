import pytest

from app.parasail.errors import normalize_stream_error, normalize_upstream_error, transport_error


@pytest.mark.parametrize("status,body,type_,code,retryable", [
    (400, b'{"detail":{"error":{"type":"invalid_argument","message":"bad thing"}}}', "invalid_request", 400, False),
    (422, b'{"detail":[{"msg":"Field required"}]}', "invalid_request", 400, False),
    (401, b'{"error":{"type":"unauthorized","code":401,"message":"x"}}', "upstream_unauthorized", 502, False),
    (401, b"Unauthorized", "upstream_unauthorized", 502, False),  # real API: short text body
    (403, b"", "upstream_unauthorized", 502, False),
    (404, b'{"detail":{"error":{"type":"model_not_found","message":"Model \'x\' was not found."}}}', "model_not_found", 404, False),
    (404, b'{"error":{"type":"simulated_error","code":404,"message":"s"}}', "not_found", 404, False),
    (429, b'{"error":{"type":"simulated_error","code":429,"message":"s"}}', "rate_limited", 429, True),
    (500, b'{"error":{}}', "upstream_unavailable", 502, True),
    (503, b"<html>", "upstream_unavailable", 503, True),
])
def test_normalize(status, body, type_, code, retryable):
    e = normalize_upstream_error(status, body)
    assert (e.type, e.status, e.retryable) == (type_, code, retryable)


def test_invalid_request_keeps_upstream_message():
    assert "bad thing" in normalize_upstream_error(400, b'{"detail":{"error":{"message":"bad thing"}}}').message
    assert "Field required" in normalize_upstream_error(422, b'{"detail":[{"msg":"Field required"}]}').message


def test_unauthorized_does_not_echo_upstream():
    assert normalize_upstream_error(401, b"secret detail").message == "Upstream rejected the server's API key."


def test_transport_error():
    e = transport_error()
    assert (e.type, e.status, e.retryable) == ("upstream_unreachable", 504, True)


@pytest.mark.parametrize("error,type_,code", [
    ({"code": 429, "message": "slow down"}, "rate_limited", 429),
    ({"code": "503", "message": "x"}, "upstream_unavailable", 503),
    ({"code": True, "message": "x"}, "upstream_unavailable", 502),
    ({"code": 200, "message": "x"}, "upstream_unavailable", 502),
    ({"code": 401, "message": "x"}, "upstream_unauthorized", 502),
])
def test_normalize_stream_error(error, type_, code):
    e = normalize_stream_error(error)
    assert (e.type, e.status) == (type_, code)
