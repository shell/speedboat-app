from app.http_utils.sse import SseParser


def test_split_chunks():
    p = SseParser()
    assert p.feed(b'data: {"a"') == []
    assert p.feed(b':1}\n\ndata: [DONE]\n\n') == ['{"a":1}', "[DONE]"]


def test_crlf():
    assert SseParser().feed(b"data: x\r\n\r\n") == ["x"]


def test_crlf_split_across_chunks():
    p = SseParser()
    assert p.feed(b"data: x\r\n\r") == []
    assert p.feed(b"\n") == ["x"]


def test_ignores_event_lines():
    assert SseParser().feed(b"event: log\ndata: y\n\n") == ["y"]


def test_ignores_comments_and_dataless_events():
    assert SseParser().feed(b": keepalive\n\nid: 1\n\ndata: z\n\n") == ["z"]


def test_multibyte_utf8_split_across_chunks():
    raw = "data: héllo\n\n".encode()
    p = SseParser()
    assert p.feed(raw[:8]) == []
    assert p.feed(raw[8:]) == ["héllo"]
