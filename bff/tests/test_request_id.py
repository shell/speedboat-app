import re

import pytest

from app.obs.request_id import resolve_request_id


def test_valid_id_kept():
    assert resolve_request_id("abcDEF_12-3") == "abcDEF_12-3"


@pytest.mark.parametrize("bad", [None, "", "short", "has space!x", "x" * 65])
def test_invalid_id_replaced(bad):
    rid = resolve_request_id(bad)
    assert re.fullmatch(r"[0-9a-f]{32}", rid)
