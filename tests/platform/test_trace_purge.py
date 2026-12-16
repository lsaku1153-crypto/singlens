from __future__ import annotations

import json
import os
import time

from analysis.agent import trace


def _rows(dirpath: str) -> list[dict]:
    out = []
    for name in os.listdir(dirpath):
        if not name.endswith(".jsonl"):
            continue
        with open(os.path.join(dirpath, name), encoding="utf-8") as f:
            out += [json.loads(x) for x in f if x.strip()]
    return out


def test_purge_one_session_keeps_others(tmp_path, monkeypatch):
    monkeypatch.setattr(trace, "DIR", str(tmp_path))
    trace.write("r1", "A", "q1", {"mode": "agent"})
    trace.write("r2", "B", "q2", {"mode": "agent"})
    assert trace.purge("A") == 1
    left = _rows(str(tmp_path))
    assert [r["run_id"] for r in left] == ["r2"]
    assert trace.read("r1") is None
    assert trace.read("r2")["uid"] == "B"


def test_purge_all(tmp_path, monkeypatch):
    monkeypatch.setattr(trace, "DIR", str(tmp_path))
    trace.write("r1", "A", "q1", {})
    trace.write("r2", "B", "q2", {})
    assert trace.purge(None) == 2
    assert _rows(str(tmp_path)) == []


def test_cleanup_removes_old_files_only(tmp_path, monkeypatch):
    monkeypatch.setattr(trace, "DIR", str(tmp_path))
    trace.write("r1", "A", "q1", {})
    # 同一会写进"今天"的文件；先改名成旧日期，再写新的，才有两个文件
    first = os.path.join(str(tmp_path), os.listdir(tmp_path)[0])
    old_path = os.path.join(str(tmp_path), "2026-01-01.jsonl")
    os.replace(first, old_path)
    old = time.time() - 8 * 86400
    os.utime(old_path, (old, old))
    trace.write("r2", "B", "q2", {})
    assert trace.cleanup(7) == 1
    assert [r["run_id"] for r in _rows(str(tmp_path))] == ["r2"]
