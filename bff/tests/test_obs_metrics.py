from prometheus_client import CollectorRegistry

from app.obs.metrics import Metrics, upstream_result_counter


def sample(reg, endpoint, status):
    return reg.get_sample_value("upstream_requests_total", {"endpoint": endpoint, "status": status})


def test_precreates_series_and_counts_one_result():
    reg = CollectorRegistry()
    hook = upstream_result_counter(Metrics(reg), ("a", "b"), ("200", "429"))
    for e in ("a", "b"):
        for s in ("200", "429"):
            assert sample(reg, e, s) == 0
    hook("a", "429")
    assert sample(reg, "a", "429") == 1
    assert sample(reg, "a", "200") == 0
    assert sample(reg, "b", "429") == 0
