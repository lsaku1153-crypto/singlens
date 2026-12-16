from __future__ import annotations

import json

from web import config_store

DEFAULTS = {
    "feedback": {"ai_comment": True, "show_jargon": False, "guide_volume": 0.8},
    "privacy": {"used_bytes": 0, "sample_count": 0, "audio_local_only": True},
}


def test_roundtrip(tmp_path):
    p = str(tmp_path / "config.json")
    cfg = {
        "feedback": {"ai_comment": False, "show_jargon": True},
        "privacy": {"audio_local_only": False, "used_bytes": 999},
    }
    assert config_store.save(cfg, p) is True
    loaded = config_store.load(DEFAULTS, p)
    assert loaded["feedback"] == {"ai_comment": False, "show_jargon": True}
    # 运行时统计不落盘
    assert loaded["privacy"] == {"audio_local_only": False}


def test_missing_file_is_empty(tmp_path):
    assert config_store.load(DEFAULTS, str(tmp_path / "nope.json")) == {}


def test_malformed_file_is_empty(tmp_path):
    p = tmp_path / "config.json"
    p.write_text("{oops", encoding="utf-8")
    assert config_store.load(DEFAULTS, str(p)) == {}


def test_ignores_unknown_keys_and_groups(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({
        "feedback": {"nope": 1, "show_jargon": "yes"},
        "unknown_group": {"x": 1},
    }), encoding="utf-8")
    assert config_store.load(DEFAULTS, str(p)) == {}


def test_bool_is_not_int(tmp_path):
    """`ai_comment` 默认是 bool；写个 1 进去不能当成 True。"""
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"feedback": {"ai_comment": 1}}), encoding="utf-8")
    assert config_store.load(DEFAULTS, str(p)) == {}


def test_save_does_not_write_runtime_fields(tmp_path):
    p = tmp_path / "config.json"
    config_store.save({"privacy": {"used_bytes": 123, "sample_count": 4,
                                   "audio_local_only": True}}, str(p))
    raw = json.loads(p.read_text(encoding="utf-8"))
    assert raw["privacy"] == {"audio_local_only": True}
