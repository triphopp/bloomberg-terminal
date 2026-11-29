"""memory_report: every TTLCache is listed, sized, and named by where it was made."""
import os

import numpy as np
import pandas as pd

import memory_report
from cache import TTLCache, all_caches


def test_cache_registers_with_origin():
    c = TTLCache(ttl=60, maxsize=4)
    assert c in all_caches()
    assert c.origin.startswith("tests/test_memory_report.py:")


def test_cache_sizes_ranks_by_bytes():
    small = TTLCache(ttl=60, maxsize=4)
    big = TTLCache(ttl=60, maxsize=4)
    small.set("a", {"x": 1})
    big.set("df", pd.DataFrame({"v": np.zeros(200_000)}))  # 1.6 MB of float64
    rows = {r["origin"]: r for r in memory_report.cache_sizes(top=300)["top"]}
    b, s = rows[big.origin], rows[small.origin]
    assert 1.5 < b["mb"] < 2.0
    assert b["largest_key"] == "df"
    assert s["mb"] < 0.01
    assert b["entries"] == 1 and b["maxsize"] == 4 and b["ttl_s"] == 60


def test_shared_object_counted_once():
    arr = np.zeros(131_072)  # 1 MB
    a = TTLCache(ttl=60)  # one per line: origin is file:line
    b = TTLCache(ttl=60)
    a.set("k", arr)
    b.set("k", arr)
    rows = {r["origin"]: r["mb"] for r in memory_report.cache_sizes(top=300)["top"]}
    assert round(rows[a.origin] + rows[b.origin], 1) == 1.0


def test_report_shape():
    r = memory_report.report(top=5)
    assert r["pid"] == os.getpid()
    assert set(r["process"]) == {"rss_mb", "private_mb"}
    assert r["process"]["rss_mb"] and r["process"]["rss_mb"] > 0
    assert len(r["ttl_caches"]["top"]) <= 5
    assert "OPENBLAS_NUM_THREADS" in r["blas_threads"]
