import httpx
import pytest
from decimal import Decimal
from evidence import current
from metrics import bounds, passes
from runtime import Runtime
from routing import headroom
from usage import aggregate

def test_corrupt_cache(tmp_path):
    runtime = Runtime(tmp_path)
    runtime.put("item", {"a": 3})
    runtime.db.execute("UPDATE cache SET data=replace(data,'\"a\":3','\"a\":7')")
    assert runtime.get("item") is None
