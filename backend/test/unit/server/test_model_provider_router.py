from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from yuxi.models.providers.cache import ModelInfo

from server.routers import model_provider_router
from server.routers.model_provider_router import ModelProviderPayload


@pytest.mark.parametrize("value", ["true", "false", 1, 0])
def test_model_provider_payload_rejects_non_boolean_uid_header_values(value):
    with pytest.raises(ValueError):
        ModelProviderPayload(include_user_uid=value)


@pytest.mark.parametrize("value", [True, False])
def test_model_provider_payload_accepts_boolean_uid_header_values(value):
    assert ModelProviderPayload(include_user_uid=value).include_user_uid is value


def test_model_provider_payload_accepts_only_known_visibility_values():
    assert ModelProviderPayload(visibility="private").visibility == "private"
    assert ModelProviderPayload(visibility="global").visibility == "global"
    with pytest.raises(ValueError):
        ModelProviderPayload(visibility="other")


def test_model_provider_payload_accepts_embedding_and_rerank_urls():
    payload = ModelProviderPayload(
        provider_id="mixed-provider",
        display_name="Mixed Provider",
        base_url="https://api.example.com/v1",
        embedding_base_url="https://api.example.com/v1/embeddings",
        rerank_base_url="https://api.example.com/v1/rerank",
        capabilities=["chat", "embedding", "rerank"],
    )

    data = payload.model_dump(exclude_none=True)

    assert data["embedding_base_url"] == "https://api.example.com/v1/embeddings"
    assert data["rerank_base_url"] == "https://api.example.com/v1/rerank"


@pytest.mark.asyncio
async def test_update_provider_commits_before_refreshing_cache(monkeypatch):
    calls = []

    class Db:
        async def commit(self):
            calls.append("commit")

    class User:
        username = "admin"
        uid = "admin-uid"
        role = "admin"

    class Provider:
        def to_dict(self):
            return {"provider_id": "alibaba"}

    async def fake_update_provider_config(db, provider_id, data, username, **kwargs):
        calls.append("update")
        return Provider()

    async def fake_refresh_model_cache():
        calls.append("refresh")

    monkeypatch.setattr(model_provider_router, "update_provider_config", fake_update_provider_config)
    monkeypatch.setattr(model_provider_router, "_refresh_model_cache", fake_refresh_model_cache)

    result = await model_provider_router.update_provider(
        "alibaba",
        ModelProviderPayload(enabled_models=[]),
        current_user=User(),
        db=Db(),
    )

    assert result == {"success": True, "data": {"provider_id": "alibaba"}}
    assert calls == ["update", "commit", "refresh"]


class _FakeContextModelCache:
    def __init__(self, *models: ModelInfo):
        self.models = list(models)

    def get_model_info(self, spec: str) -> ModelInfo | None:
        return next((info for info in self.models if info.spec == spec), None)

    def get_specs_grouped_by_provider(self, model_type, **_kwargs):
        return {
            provider_id: [
                info
                for info in self.models
                if info.provider_id == provider_id and info.model_type == model_type
            ]
            for provider_id in {info.provider_id for info in self.models if info.model_type == model_type}
        }


def _chat_model(
    *,
    model_id: str = "glm-5.4",
    context_length: int | None = None,
    model_type: str = "chat",
    owner_uid: str | None = None,
) -> ModelInfo:
    return ModelInfo(
        provider_id="provider-a",
        model_id=model_id,
        model_type=model_type,
        display_name=model_id,
        api_key="sk-test",
        base_url="https://8.8.8.8/v1",
        provider_type="openai",
        context_length=context_length,
        owner_uid=owner_uid,
    )


@pytest.mark.asyncio
async def test_get_v2_models_exposes_effective_context_and_trigger(monkeypatch):
    monkeypatch.setattr(
        "yuxi.models.providers.cache.model_cache",
        _FakeContextModelCache(_chat_model(context_length=1_000_000)),
    )
    monkeypatch.setattr(
        model_provider_router,
        "list_visible_model_provider_names",
        AsyncMock(return_value={"provider-a": "Provider A"}),
    )

    result = await model_provider_router.get_v2_models(
        model_type="chat",
        include_private=False,
        _current_user=SimpleNamespace(uid="user-a", role="admin"),
        db=object(),
    )

    model = result["data"]["provider-a"]["models"][0]
    assert model["context_length"] == 1_000_000
    assert model["context_length_source"] == "configured"
    assert model["auto_summary_trigger_tokens"] == 799_744
    assert model["auto_summary_trigger_source"] == "auto"


@pytest.mark.asyncio
async def test_get_v2_models_reports_default_context_and_null_for_non_chat(monkeypatch):
    monkeypatch.setattr(
        "yuxi.models.providers.cache.model_cache",
        _FakeContextModelCache(
            _chat_model(model_id="unknown-model"),
            _chat_model(model_id="embedding-model", model_type="embedding"),
        ),
    )
    monkeypatch.setattr(
        model_provider_router,
        "list_visible_model_provider_names",
        AsyncMock(return_value={"provider-a": "Provider A"}),
    )

    result = await model_provider_router.get_v2_models(
        model_type="chat",
        include_private=False,
        _current_user=SimpleNamespace(uid="user-a", role="admin"),
        db=object(),
    )

    default_model = result["data"]["provider-a"]["models"][0]
    assert default_model["context_length"] == 100 * 1024
    assert default_model["context_length_source"] == "default"
    assert default_model["auto_summary_trigger_tokens"] == 100 * 1024

    embedding_result = await model_provider_router.get_v2_models(
        model_type="embedding",
        include_private=False,
        _current_user=SimpleNamespace(uid="user-a", role="admin"),
        db=object(),
    )
    embedding_model = embedding_result["data"]["provider-a"]["models"][0]
    assert embedding_model["context_length"] is None
    assert embedding_model["context_length_source"] is None
    assert embedding_model["auto_summary_trigger_tokens"] is None
    assert embedding_model["auto_summary_trigger_source"] is None


@pytest.mark.asyncio
async def test_get_model_context_returns_candidates_and_guards_private_model(monkeypatch):
    monkeypatch.setattr(
        "yuxi.models.providers.cache.model_cache",
        _FakeContextModelCache(_chat_model(model_id="glm-5.4")),
    )

    result = await model_provider_router.get_model_context(
        "provider-a:glm-5.4",
        current_user=SimpleNamespace(uid="user-a"),
    )

    assert result["data"]["context_window"] == 1_000_000
    assert result["data"]["context_source"] == "catalog"
    assert result["data"]["auto_summary_trigger_tokens"] == 799_744
    assert result["data"]["candidates"]["catalog_global"] == 1_000_000

    private = _chat_model(model_id="private-model", owner_uid="other-user")
    monkeypatch.setattr(
        "yuxi.models.providers.cache.model_cache",
        _FakeContextModelCache(private),
    )
    with pytest.raises(HTTPException) as error:
        await model_provider_router.get_model_context(
            "provider-a:private-model",
            current_user=SimpleNamespace(uid="user-a"),
        )
    assert error.value.status_code == 404
