from prometheus_client import CollectorRegistry

from app.obs.metrics import Metrics, upstream_result_hook


def sample(reg, endpoint, status):
    return reg.get_sample_value("upstream_requests_total", {"endpoint": endpoint, "status": status})


def duration(reg, endpoint, suffix):
    return reg.get_sample_value(f"upstream_request_duration_seconds_{suffix}", {"endpoint": endpoint})


def test_precreates_series_and_counts_one_result():
    reg = CollectorRegistry()
    hook = upstream_result_hook(Metrics(reg), ("a", "b"), ("200", "429"))
    for e in ("a", "b"):
        for s in ("200", "429"):
            assert sample(reg, e, s) == 0
        assert duration(reg, e, "count") == 0
    hook("a", "429", 0.25)
    assert sample(reg, "a", "429") == 1
    assert sample(reg, "a", "200") == 0
    assert sample(reg, "b", "429") == 0
    assert duration(reg, "a", "count") == 1 and duration(reg, "a", "sum") == 0.25
    assert duration(reg, "b", "count") == 0


def test_transport_error_counts_but_records_no_response_time():
    reg = CollectorRegistry()
    hook = upstream_result_hook(Metrics(reg), ("chat",), ("error",))
    hook("chat", "error", None)
    assert sample(reg, "chat", "error") == 1
    assert duration(reg, "chat", "count") == 0
