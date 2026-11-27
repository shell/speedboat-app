import pytest

from app.parasail import Pricing
from app.parasail.stream import Chunk, parse_chunk


@pytest.mark.parametrize("payload,expected", [
    ('{"choices":[{"delta":{"content":"Hi"}}]}', Chunk(content="Hi")),
    ('{"choices":[{"delta":{"role":"assistant","content":""}}]}', Chunk()),
    ('{"choices":[],"usage":{"prompt_tokens":5,"completion_tokens":3}}',
     Chunk(usage={"prompt_tokens": 5, "completion_tokens": 3})),
    ('{"error":{"code":503,"message":"x"}}', Chunk(error={"code": 503, "message": "x"})),
])
def test_parse_chunk(payload, expected):
    assert parse_chunk(payload) == expected


@pytest.mark.parametrize("payload", ["not json", "[1,2]", '"str"'])
def test_parse_chunk_non_object_is_none(payload):
    assert parse_chunk(payload) is None


def test_pricing_cost_is_per_million_tokens():
    assert Pricing(0.40, 0.80).cost_usd(10, 20) == pytest.approx(2e-5)
