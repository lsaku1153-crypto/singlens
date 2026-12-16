from __future__ import annotations

import json

from analysis.agent import registry

EXPECTED = {
    "get_report_overview",
    "list_phrases",
    "search_lyrics",
    "get_phrase",
    "get_beat_diagnosis",
    "get_practice_card",
    "get_profile",
    "get_recommendations",
    "propose_preference",
}


def test_all_tools_registered():
    """注册靠 import 副作用；少 import 一个工具模块，这条就会红。"""
    assert EXPECTED <= set(registry.names())


def test_no_duplicate_names():
    names = registry.names()
    assert len(names) == len(set(names))


def test_schemas_are_serializable():
    for schema in registry.schemas():
        assert schema["type"] == "function"
        assert schema["function"]["name"]
        json.dumps(schema)          # 必须能进请求体


def test_descriptions_are_instructions_not_labels():
    """描述是写给模型的指令，太短说明没写"什么时候用"。"""
    for spec in registry.TOOLS.values():
        assert len(spec.description) >= 20, spec.name
        assert "。" in spec.description, spec.name


def test_object_schemas_are_closed():
    """additionalProperties=false：模型不许编参数名。"""
    for spec in registry.TOOLS.values():
        params = spec.parameters
        if params.get("type") == "object":
            assert params["additionalProperties"] is False, spec.name
            assert isinstance(params["required"], list), spec.name


def test_every_parameter_has_description():
    for spec in registry.TOOLS.values():
        for key, prop in (spec.parameters.get("properties") or {}).items():
            assert prop.get("description"), f"{spec.name}.{key}"
