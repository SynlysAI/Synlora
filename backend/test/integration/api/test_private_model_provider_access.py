"""通过真实 HTTP 与 PostgreSQL 验证私有模型供应商的可见性与授权边界。"""

from __future__ import annotations

import os
import uuid
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from yuxi.models.providers.cache import ModelInfo
from yuxi.models.providers.repository import get_model_provider
from yuxi.storage.postgres.manager import PostgresManager
from yuxi.storage.postgres.models_business import ModelProvider, User

from server.main import app
from server.routers import chat_router, model_provider_router
from server.utils.auth_middleware import get_admin_user, get_db, get_required_user

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


class _FakeModelCache:
    """用内存目录替代 Redis 缓存，只验证路由过滤与运行时授权。"""

    def __init__(self):
        self.infos: list[ModelInfo] = []

    def get_model_info(self, spec: str) -> ModelInfo | None:
        return next((info for info in self.infos if info.spec == spec), None)

    def get_specs_grouped_by_provider(
        self, model_type: str, *, uid: str | None = None, include_private: bool = False
    ) -> dict[str, list[ModelInfo]]:
        grouped: dict[str, list[ModelInfo]] = {}
        for info in self.infos:
            if info.model_type != model_type:
                continue
            if info.owner_uid is not None and (not include_private or info.owner_uid != uid):
                continue
            grouped.setdefault(info.provider_id, []).append(info)
        return grouped


@pytest.fixture
async def private_model_env(monkeypatch):
    """创建隔离 Schema、两个用户与可控模型缓存。"""
    schema = f"pytest_private_model_{uuid.uuid4().hex[:16]}"
    admin_engine = create_async_engine(os.environ["POSTGRES_URL"], pool_pre_ping=True)
    async with admin_engine.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    scoped_engine = create_async_engine(
        os.environ["POSTGRES_URL"],
        pool_pre_ping=True,
        connect_args={"server_settings": {"search_path": schema}},
    )
    manager = object.__new__(PostgresManager)
    PostgresManager.__init__(manager)
    manager.async_engine = scoped_engine
    manager._initialized = True
    session_factory = async_sessionmaker(scoped_engine, expire_on_commit=False)
    await manager.create_business_tables()

    async with session_factory() as session:
        session.add_all(
            [
                User(username="admin", uid="admin", password_hash="test", role="admin", department_id=None),
                User(username="user-a", uid="user-a", password_hash="test", role="user", department_id=None),
                ModelProvider(
                    provider_id="global-provider",
                    display_name="Global Provider",
                    provider_type="openai",
                    base_url="https://8.8.8.8/v1",
                    api_key="sk-global-test",
                    capabilities=["chat"],
                    enabled_models=[
                        {
                            "id": "global-chat",
                            "type": "chat",
                            "source": "manual",
                            "display_name": "Global chat",
                        }
                    ],
                    is_enabled=True,
                ),
            ]
        )
        await session.commit()

    current_user = {}

    async def provide_db():
        async with session_factory() as session:
            yield session

    async def provide_user():
        return current_user["user"]

    fake_cache = _FakeModelCache()
    previous_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = provide_db
    app.dependency_overrides[get_required_user] = provide_user

    async def no_cache_refresh():
        return None

    monkeypatch.setattr(model_provider_router, "_refresh_model_cache", no_cache_refresh)
    monkeypatch.setattr("yuxi.models.providers.cache.model_cache", fake_cache)
    monkeypatch.setattr("yuxi.services.agent_run_service.model_cache", fake_cache)

    async def public_addresses(hostname):
        del hostname
        return ["8.8.8.8"]

    def allow_addresses(addresses):
        del addresses
        return None

    monkeypatch.setattr("yuxi.models.providers.service.resolve_hostname_addresses", public_addresses)
    monkeypatch.setattr("yuxi.models.providers.service.assert_no_blocked_address", allow_addresses)

    async def fake_options_get(db):
        del db
        return {"default_model": "global:chat"}

    monkeypatch.setattr(type(chat_router.system_options), "get", staticmethod(fake_options_get))

    admin = SimpleNamespace(username="admin", uid="admin", role="admin", department_id=1)
    user_a = SimpleNamespace(username="user-a", uid="user-a", role="user", department_id=1)

    try:
        yield SimpleNamespace(
            admin=admin,
            user_a=user_a,
            current_user=current_user,
            session_factory=session_factory,
            fake_cache=fake_cache,
            provide_user=provide_user,
        )
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)
        await scoped_engine.dispose()
        async with admin_engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin_engine.dispose()


def _private_payload(**overrides):
    payload = {
        "visibility": "private",
        "display_name": "Pytest Private Model",
        "provider_type": "openai",
        "base_url": "https://8.8.8.8/v1",
        "api_key": "sk-private-test",
        "capabilities": ["chat"],
        "enabled_models": [
            {"id": "private-chat", "type": "chat", "source": "manual", "display_name": "Private chat"}
        ],
        "is_enabled": True,
    }
    payload.update(overrides)
    return payload


def _spec_set(response_json: dict) -> set[str]:
    return {
        model["spec"]
        for provider in response_json["data"].values()
        for model in provider["models"]
    }


async def test_private_provider_is_only_visible_and_usable_by_owner(private_model_env, monkeypatch):
    """普通用户的私有 provider 不进入管理员视野，也不能被他人按 ID 访问。"""
    env = private_model_env
    env.current_user["user"] = env.user_a

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        created = await client.post("/api/system/model-providers", json=_private_payload())
        assert created.status_code == 200, created.text
        provider = created.json()["data"]
        provider_id = provider["provider_id"]
        spec = f"{provider_id}:private-chat"

        assert provider["visibility"] == "private"
        assert provider["owner_uid"] == "user-a"
        assert provider_id.startswith("u-")

        async with env.session_factory() as session:
            provider_row = await get_model_provider(session, provider_id)
        assert provider_row is not None
        env.fake_cache.infos = [
            ModelInfo(
                provider_id="global-provider",
                model_id="global-chat",
                model_type="chat",
                display_name="Global chat",
                api_key="sk-global-test",
                base_url="https://8.8.8.8/v1",
                provider_type="openai",
            ),
            ModelInfo(
                provider_id=provider_id,
                model_id="private-chat",
                model_type="chat",
                display_name="Private chat",
                api_key="sk-private-test",
                base_url="https://8.8.8.8/v1",
                provider_type="openai",
                owner_uid="user-a",
            )
        ]

        owner_list = await client.get("/api/system/model-providers")
        assert owner_list.status_code == 200
        assert provider_id in {item["provider_id"] for item in owner_list.json()["data"]}

        owner_v2 = await client.get(
            "/api/system/model-providers/models/v2?model_type=chat&include_private=true"
        )
        assert owner_v2.status_code == 200
        assert spec in _spec_set(owner_v2.json())
        private_model = next(
            model
            for provider_data in owner_v2.json()["data"].values()
            for model in provider_data["models"]
            if model["spec"] == spec
        )
        assert private_model["is_private"] is True
        assert private_model["context_length"] == 100 * 1024
        assert private_model["context_length_source"] == "default"
        assert private_model["auto_summary_trigger_tokens"] == 100 * 1024
        assert private_model["auto_summary_trigger_source"] == "default"
        assert owner_v2.json()["data"]["global-provider"]["provider_display_name"] == "Global Provider"

        default_v2 = await client.get("/api/system/model-providers/models/v2?model_type=chat")
        assert spec not in _spec_set(default_v2.json())

        env.current_user["user"] = env.admin
        admin_list = await client.get("/api/system/model-providers")
        assert admin_list.status_code == 200
        assert provider_id not in {item["provider_id"] for item in admin_list.json()["data"]}

        admin_v2 = await client.get(
            "/api/system/model-providers/models/v2?model_type=chat&include_private=true"
        )
        assert spec not in _spec_set(admin_v2.json())

        app.dependency_overrides[get_admin_user] = env.provide_user
        try:
            debug_context = await client.get(
                "/api/system/model-providers/models/context?spec=global-provider:global-chat"
            )
            assert debug_context.status_code == 200, debug_context.text
            debug_data = debug_context.json()["data"]
            assert debug_data["context_window"] == 100 * 1024
            assert debug_data["context_source"] == "default"
            assert debug_data["auto_summary_trigger_tokens"] == 100 * 1024
            assert debug_data["candidates"]["default"] == 100 * 1024
        finally:
            app.dependency_overrides.pop(get_admin_user, None)

        assert (await client.get(f"/api/system/model-providers/{provider_id}")).status_code == 404
        assert (
            await client.put(
                f"/api/system/model-providers/{provider_id}",
                json={"display_name": "Should Not Update"},
            )
        ).status_code == 404
        assert (await client.delete(f"/api/system/model-providers/{provider_id}")).status_code == 404
        assert (
            await client.get(f"/api/system/model-providers/{provider_id}/remote-models")
        ).status_code == 404
        assert (
            await client.get(f"/api/system/model-providers/models/status?spec={spec}")
        ).status_code == 404

        chat_call = await client.post(
            "/api/chat/call",
            json={"query": "hello", "meta": {"model_spec": spec, "request_id": "private-model-denied"}},
        )
        assert chat_call.status_code == 422, chat_call.text
        assert chat_call.json()["detail"]["code"] == "model_not_accessible"

        env.current_user["user"] = env.user_a
        assert (
            await client.get(f"/api/system/model-providers/{provider_id}")
        ).status_code == 200

        selected_specs = []

        class FakeModel:
            async def call(self, query):
                return SimpleNamespace(content="ok")

        def fake_select_model(*, model_spec):
            selected_specs.append(model_spec)
            return FakeModel()

        monkeypatch.setattr(chat_router, "select_model", fake_select_model)
        owner_call = await client.post(
            "/api/chat/call",
            json={"query": "hello", "meta": {"model_spec": spec, "request_id": "private-model-allowed"}},
        )
        assert owner_call.status_code == 200, owner_call.text
        assert selected_specs == [spec]

        deleted = await client.delete(f"/api/system/model-providers/{provider_id}")
        assert deleted.status_code == 200, deleted.text


async def test_standard_user_cannot_create_global_or_unsafe_private_provider(
    private_model_env, monkeypatch
):
    """普通用户创建全局模型返回 403，私有模型拒绝环境变量密钥与非 chat 能力。"""
    env = private_model_env
    env.current_user["user"] = env.user_a

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        global_attempt = await client.post(
            "/api/system/model-providers", json=_private_payload(visibility="global")
        )
        assert global_attempt.status_code == 403, global_attempt.text

        env_attempt = await client.post(
            "/api/system/model-providers",
            json=_private_payload(api_key_env="YUXI_UID_SIGNATURE_SECRET"),
        )
        assert env_attempt.status_code == 400, env_attempt.text
        assert "api_key_env" in env_attempt.json()["detail"]

        embedding_attempt = await client.post(
            "/api/system/model-providers",
            json=_private_payload(capabilities=["chat", "embedding"]),
        )
        assert embedding_attempt.status_code == 400, embedding_attempt.text


async def test_chat_call_rejects_non_string_model_spec(private_model_env):
    """meta.model_spec 不是字符串时返回 422，而不是缓存查找抛 500。"""
    env = private_model_env
    env.current_user["user"] = env.user_a

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/api/chat/call",
            json={
                "query": "hello",
                "meta": {"model_spec": ["not", "a", "string"], "request_id": "bad-model-spec"},
            },
        )

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "chat_model_not_found"


async def test_model_status_hides_global_diagnostics_for_non_admin(private_model_env, monkeypatch):
    """普通用户检查全局模型状态时不回显内部 Base URL，管理员仍可诊断。"""
    env = private_model_env
    env.fake_cache.infos = [
        ModelInfo(
            provider_id="global-provider",
            model_id="global-chat",
            model_type="chat",
            display_name="Global chat",
            api_key="sk-global-test",
            base_url="https://8.8.8.8/v1",
            provider_type="openai",
        )
    ]

    class FailingModel:
        async def call(self, messages, stream=False):
            raise Exception("Error calling model: boom, URL: https://internal.example/v1")

    monkeypatch.setattr("yuxi.models.chat.select_model", lambda **_kwargs: FailingModel())

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        env.current_user["user"] = env.user_a
        user_response = await client.get("/api/system/model-providers/models/status?spec=global-provider:global-chat")
        assert user_response.status_code == 200, user_response.text
        user_message = user_response.json()["data"]["message"]
        assert user_message == "模型连接失败"
        assert "internal.example" not in user_message

        env.current_user["user"] = env.admin
        admin_response = await client.get("/api/system/model-providers/models/status?spec=global-provider:global-chat")
        assert admin_response.status_code == 200, admin_response.text
        admin_message = admin_response.json()["data"]["message"]
        assert "internal.example" in admin_message


async def test_admin_can_create_own_private_provider(private_model_env):
    """管理员可以创建仅自己可见的私有模型，且它出现在管理员列表中。"""
    env = private_model_env
    env.current_user["user"] = env.admin

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        created = await client.post(
            "/api/system/model-providers", json=_private_payload(display_name="Admin Private")
        )
        assert created.status_code == 200, created.text
        provider = created.json()["data"]
        assert provider["visibility"] == "private"
        assert provider["provider_id"].startswith("u-")

        listed = await client.get("/api/system/model-providers")
        assert provider["provider_id"] in {item["provider_id"] for item in listed.json()["data"]}

        deleted = await client.delete(f"/api/system/model-providers/{provider['provider_id']}")
        assert deleted.status_code == 200, deleted.text
