"""Tự kiểm bộ sinh dữ liệu: python data/test_generate_seed.py (hoặc pytest)."""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(__file__))
from generate_seed import SEGMENT_CAP_VND, generate, to_sql  # noqa: E402


def test_deterministic():
    assert to_sql(generate(28)) == to_sql(generate(28))
    assert to_sql(generate(28)) != to_sql(generate(29))


def test_spec_rules():
    for seed in (28, 1, 12345):
        d = generate(seed)
        acc, orders, reqs = d["accounts"], d["orders"], d["credit_requests"]
        assert (len(acc), len(orders), len(reqs)) == (200, 2000, 300)
        ids = {a["id"] for a in acc}
        assert len(ids) == 200 and len({a["display_name"] for a in acc}) == 200
        assert len({a["region"] for a in acc}) == 8
        for a in acc:
            assert 0 <= a["credit_vnd"] <= SEGMENT_CAP_VND[a["segment"]]
            assert a["credit_vnd"] % 1_000_000 == 0
        for o in orders:
            assert o["account_id"] in ids and o["amount_vnd"] % 1_000_000 == 0 and re.fullmatch(r"O-\d+", o["id"])
        assert len({r["idempotency_key"] for r in reqs}) == 300
        for r in reqs:
            assert r["account_id"] in ids and 0 < r["requested_vnd"] <= 5_000_000_000
            assert r["requested_vnd"] % 1_000_000 == 0 and re.fullmatch(r"R-\d+", r["id"])


if __name__ == "__main__":
    test_deterministic()
    test_spec_rules()
    print("OK")
