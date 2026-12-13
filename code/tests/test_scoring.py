import httpx
import pytest
from decimal import Decimal
from evidence import current
from metrics import bounds, passes
from runtime import Runtime
from routing import headroom
from usage import aggregate, ledger

def test_reservations_and_accounting(tmp_path):
    rt = Runtime(tmp_path)
    rt.config.update(GROQ_RPD=100,GROQ_TPD=5000)
    rt.reserve("groq","case_a",1000)
    assert headroom(rt,"groq") == (99,4000)
    calls = ledger(rt,1)
    assert aggregate(calls) == (1,0,0,0,1)
    assert aggregate(calls+[dict(input=44,output=55,total=99)]) == (2,44,55,99,1)
