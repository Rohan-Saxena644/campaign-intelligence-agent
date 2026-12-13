import httpx
import pytest
from decimal import Decimal
from evidence import current
from metrics import bounds, passes
from runtime import Runtime
from routing import headroom
from usage import aggregate

def test_authority_order_future():
    signed = dict(reported_on="2026-01-03", measurement_definition="Signed review", count=4)
    dashboard = dict(reported_on="2026-01-04", measurement_definition="Operational dashboard", count=9)
    future = dict(signed, reported_on="2026-01-06", count=2)
    for rows in ([signed, dashboard, future], [future, dashboard, signed]):
        assert current(rows, "2026-01-04") == signed
        assert current(rows, "2026-01-06") == future
    assert current([dict(signed, effective_on="2026-01-05")], "2026-01-04") is None

def test_thresholds_and_bounds():
    assert passes(47, 50, ">=", 94)
    assert not passes(47, 50, ">=", Decimal("94.001"))
    assert passes(0, 20, "<=", 0)
    assert passes(1, 0, "<=", 5) is None
    assert bounds(0, 98, 100, "<=", 2)["meets_limit"] is True
    assert bounds(1, 98, 100, "<=", 2)["meets_limit"] is None
    assert bounds(3, 98, 100, "<=", 2)["meets_limit"] is False

def test_provider_stop_and_persistence(tmp_path, monkeypatch):
    runtime = Runtime(tmp_path)
    runtime.config["GROQ_API_KEY"] = "fixture"
    monkeypatch.setattr(httpx, "post", lambda *args, **kwargs: httpx.Response(401))
    with pytest.raises(RuntimeError, match="401"):
        runtime.generate("groq", "sample", "system", "prompt")
    assert len(runtime.calls) == 1
    runtime.put("test", {"valid": True})
    assert Runtime(tmp_path).get("test") == {"valid": True}

def test_daily_limit_and_throttle_stop(tmp_path, monkeypatch):
    runtime = Runtime(tmp_path)
    runtime.config.update(GROQ_API_KEY="fixture", GROQ_RPD="1")
    monkeypatch.setattr(httpx, "post", lambda *args, **kwargs:
                        httpx.Response(429, headers={"retry-after": "86400"}, text="daily limit"))
    with pytest.raises(RuntimeError, match="429"):
        runtime.generate("groq", "sample", "system", "prompt")
    with pytest.raises(RuntimeError, match="daily quota"):
        runtime.generate("groq", "sample", "system", "prompt")
    assert len(runtime.calls) == 1
