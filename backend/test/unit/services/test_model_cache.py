from __future__ import annotations

import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
import yuxi.models.providers.cache as cache_module
from yuxi.models.providers.cache import REDIS_CACHE_KEY, ModelCache, ModelInfo

pytestmark = pytest.mark.unit


class _FakeRedis:
    def __init__(self):
        self.data: dict[str, str] = {}
        self.get_calls = 0

    def get(self, key: str) -> str | None:
        self.get_calls += 1
        return self.data.get(key)

    def set(self, key: str, value: str) -> bool:
        self.data[key] = value
        return True


def _patch_redis(monkeypatch: pytest.MonkeyPatch, redis: _FakeRedis) -> None:
    @contextmanager
    def fake_sync_redis_client(*args, **kwargs):
        del args, kwargs
        yield redis

    monkeypatch.setattr(cache_module, "sync_redis_client", fake_sync_redis_client)


def test_model_cache_prefers_model_base_url_override(monkeypatch):
    saved_cache = {}

    class Provider:
        is_enabled = True
        provider_id = "alibaba-cn"
        api_key = "sk-test"
        api_key_env = None
        provider_type = "openai"
        base_url = "https://dashscope.aliyuncs.com/compatible-mode/v1"
        embedding_base_url = "https://dashscope.aliyuncs.com/compatible-mode/v1/embeddings"
        rerank_base_url = "https://dashscope.aliyuncs.com/compatible-api/v1/reranks"
        headers_json = {}
        extra_json = {}
        include_user_uid = True
        enabled_models = [
            {
                "id": "qwen3-rerank",
                "type": "rerank",
                "display_name": "Qwen3 Rerank",
                "base_url_override": "https://invalid.example/rerank",
            }
        ]

    cache = ModelCache()
    monkeypatch.setattr(cache, "_save_cache", lambda data: saved_cache.update(data))

    cache.rebuild([Provider()])

    assert saved_cache["alibaba-cn:qwen3-rerank"].base_url == "https://invalid.example/rerank"
    assert saved_cache["alibaba-cn:qwen3-rerank"].include_user_uid is True


def test_model_cache_rebuild_preserves_private_owner(monkeypatch):
    saved_cache = {}

    class Provider:
        is_enabled = True
        provider_id = "u-user-a-model"
        api_key = "sk-private"
        api_key_env = None
        provider_type = "openai"
        base_url = "https://example.com/v1"
        embedding_base_url = None
        rerank_base_url = None
        headers_json = {}
        extra_json = {}
        include_user_uid = False
        owner_uid = "user-a"
        enabled_models = [{"id": "private-chat", "type": "chat"}]

    cache = ModelCache()
    monkeypatch.setattr(cache, "_save_cache", lambda data: saved_cache.update(data))

    cache.rebuild([Provider()])

    assert saved_cache["u-user-a-model:private-chat"].owner_uid == "user-a"


def test_model_cache_rebuild_preserves_context_length(monkeypatch):
    saved_cache = {}

    class Provider:
        is_enabled = True
        provider_id = "glm"
        api_key = "sk-test"
        api_key_env = None
        provider_type = "openai"
        base_url = "https://example.com/v1"
        embedding_base_url = None
        rerank_base_url = None
        headers_json = {}
        extra_json = {}
        include_user_uid = False
        enabled_models = [{"id": "glm-5.4", "type": "chat", "context_length": 1048576}]

    cache = ModelCache()
    monkeypatch.setattr(cache, "_save_cache", lambda data: saved_cache.update(data))

    cache.rebuild([Provider()])

    info = saved_cache["glm:glm-5.4"]
    assert info.context_length == 1048576
    assert ModelInfo.from_dict(info.to_dict()).context_length == 1048576


def test_model_cache_loads_from_redis_and_uses_local_ttl(monkeypatch: pytest.MonkeyPatch):
    redis = _FakeRedis()
    _patch_redis(monkeypatch, redis)
    redis.data[REDIS_CACHE_KEY] = json.dumps(
        {
            "provider:chat": {
                "provider_id": "provider",
                "model_id": "chat",
                "model_type": "chat",
                "display_name": "Chat",
                "api_key": "sk-test",
                "base_url": "https://example.com/v1",
                "provider_type": "openai",
                "request_body_overrides": {"enable_thinking": False},
            }
        }
    )
    cache = ModelCache()

    info = cache.get_model_info("provider:chat")
    cached_info = cache.get_model_info("provider:chat")

    assert info is not None
    assert cached_info is info
    assert info.base_url == "https://example.com/v1"
    assert info.request_body_overrides == {"enable_thinking": False}
    assert redis.get_calls == 1


def test_model_cache_save_writes_redis_json(monkeypatch: pytest.MonkeyPatch):
    redis = _FakeRedis()
    _patch_redis(monkeypatch, redis)
    cache = ModelCache()
    info = ModelInfo(
        provider_id="provider",
        model_id="chat",
        model_type="chat",
        display_name="Chat",
        api_key="sk-test",
        base_url="https://example.com/v1",
        provider_type="openai",
        request_body_overrides={"enable_thinking": True},
        include_user_uid=True,
    )

    cache._save_cache({info.spec: info})

    payload = json.loads(redis.data[REDIS_CACHE_KEY])
    assert payload[info.spec]["base_url"] == "https://example.com/v1"
    assert payload[info.spec]["request_body_overrides"] == {"enable_thinking": True}
    assert payload[info.spec]["include_user_uid"] is True

    reloaded = ModelCache()
    assert reloaded.get_model_info("provider:chat").include_user_uid is True


def test_model_cache_round_trips_owner_uid(monkeypatch: pytest.MonkeyPatch):
    redis = _FakeRedis()
    _patch_redis(monkeypatch, redis)
    cache = ModelCache()
    info = ModelInfo(
        provider_id="u-user-a-model",
        model_id="private-chat",
        model_type="chat",
        display_name="Private chat",
        api_key="sk-test",
        base_url="https://example.com/v1",
        provider_type="openai",
        owner_uid="user-a",
    )

    cache._save_cache({info.spec: info})

    assert cache.get_model_info(info.spec).owner_uid == "user-a"


def test_redact_model_spec_for_log_redacts_private_prefix_on_cache_miss(monkeypatch: pytest.MonkeyPatch):
    """缓存未命中时仍按 u- 私有命名空间脱敏，全局 spec 原样保留。"""
    monkeypatch.setattr(
        cache_module,
        "model_cache",
        SimpleNamespace(get_model_info=lambda _spec: None),
    )

    assert cache_module.redact_model_spec_for_log("u-user-a-model:private-chat") == "<private-model>"
    assert cache_module.redact_model_spec_for_log("global:chat") == "global:chat"


def test_get_specs_grouped_by_provider_filters_private_models(monkeypatch: pytest.MonkeyPatch):
    redis = _FakeRedis()
    _patch_redis(monkeypatch, redis)
    cache = ModelCache()
    global_info = ModelInfo(
        provider_id="global",
        model_id="chat",
        model_type="chat",
        display_name="Global chat",
        api_key="sk-global",
        base_url="https://example.com/v1",
        provider_type="openai",
    )
    private_info = ModelInfo(
        provider_id="u-user-a-model",
        model_id="private-chat",
        model_type="chat",
        display_name="Private chat",
        api_key="sk-private",
        base_url="https://example.com/v1",
        provider_type="openai",
        owner_uid="user-a",
    )
    cache._save_cache({global_info.spec: global_info, private_info.spec: private_info})

    default_grouped = cache.get_specs_grouped_by_provider("chat", uid="user-a")
    other_user_grouped = cache.get_specs_grouped_by_provider(
        "chat", uid="user-b", include_private=True
    )
    owner_grouped = cache.get_specs_grouped_by_provider(
        "chat", uid="user-a", include_private=True
    )

    assert set(default_grouped) == {"global"}
    assert set(other_user_grouped) == {"global"}
    assert set(owner_grouped) == {"global", "u-user-a-model"}
    assert owner_grouped["u-user-a-model"][0].owner_uid == "user-a"


def test_model_cache_defaults_include_user_uid_to_false(monkeypatch: pytest.MonkeyPatch):
    """存量 Redis 缓存缺省该字段时按关闭处理，不因 KeyError 中断模型加载。"""
    redis = _FakeRedis()
    _patch_redis(monkeypatch, redis)
    redis.data[REDIS_CACHE_KEY] = json.dumps(
        {
            "provider:chat": {
                "provider_id": "provider",
                "model_id": "chat",
                "model_type": "chat",
                "display_name": "Chat",
                "api_key": "sk-test",
                "base_url": "https://example.com/v1",
                "provider_type": "openai",
            }
        }
    )

    info = ModelCache().get_model_info("provider:chat")
    assert info.include_user_uid is False
