from types import SimpleNamespace

import pytest

from server.routers.agent_router import _redact_private_agent_model

pytestmark = pytest.mark.unit


def test_agent_config_redacts_other_users_private_model_spec(monkeypatch):
    """共享 Agent 的配置不向无权用户暴露私有模型 spec。"""
    monkeypatch.setattr(
        "yuxi.models.providers.cache.model_cache",
        SimpleNamespace(get_model_info=lambda _spec: SimpleNamespace(owner_uid="user-a")),
    )
    config = {"context": {"model": "u-user-a-model:chat"}}

    redacted = _redact_private_agent_model(config, SimpleNamespace(uid="user-b"))

    assert redacted["context"]["model"] == ""
    assert config["context"]["model"] == "u-user-a-model:chat"


def test_agent_config_keeps_own_private_model_spec(monkeypatch):
    """所有者仍能看到自己的私有模型 spec。"""
    monkeypatch.setattr(
        "yuxi.models.providers.cache.model_cache",
        SimpleNamespace(get_model_info=lambda _spec: SimpleNamespace(owner_uid="user-a")),
    )
    config = {"context": {"model": "u-user-a-model:chat"}}

    redacted = _redact_private_agent_model(config, SimpleNamespace(uid="user-a"))

    assert redacted["context"]["model"] == "u-user-a-model:chat"


def test_agent_config_redacts_private_prefix_on_cache_miss(monkeypatch):
    """缓存未命中时，u- 私有命名空间仍按私有处理。"""
    monkeypatch.setattr(
        "yuxi.models.providers.cache.model_cache",
        SimpleNamespace(get_model_info=lambda _spec: None),
    )
    config = {"context": {"model": "u-user-a-model:chat"}}

    redacted = _redact_private_agent_model(config, SimpleNamespace(uid="user-b"))

    assert redacted["context"]["model"] == ""


def test_agent_config_keeps_global_spec_on_cache_miss(monkeypatch):
    """缓存未命中不影响全局 spec 的展示。"""
    monkeypatch.setattr(
        "yuxi.models.providers.cache.model_cache",
        SimpleNamespace(get_model_info=lambda _spec: None),
    )
    config = {"context": {"model": "global:chat"}}

    redacted = _redact_private_agent_model(config, SimpleNamespace(uid="user-b"))

    assert redacted["context"]["model"] == "global:chat"
