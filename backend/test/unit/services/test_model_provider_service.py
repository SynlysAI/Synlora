import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("OPENAI_API_KEY", "test-key")

from yuxi.knowledge.utils.url_fetcher import SSRFGuardTransport
from yuxi.models.providers.builtin import BUILTIN_PROVIDERS
from yuxi.models.providers.repository import ModelProviderActor
from yuxi.models.providers.service import (
    _normalize_payload,
    _normalize_remote_model,
    _validate_request_body_overrides_scope,
    check_credential_status,
    create_provider_config,
    fetch_remote_models,
    update_provider_config,
)
from yuxi.models.providers.service import (
    test_model_status_by_spec as model_status_by_spec,
)

_ACTOR = ModelProviderActor(uid="tester", is_admin=True)


def test_normalize_payload_accepts_enabled_chat_model():
    payload = _normalize_payload(
        {
            "provider_id": "openrouter-local",
            "display_name": "OpenRouter Local",
            "base_url": "https://openrouter.ai/api/v1",
            "enabled_models": [{"id": "anthropic/claude-sonnet-4.5", "type": "chat"}],
        }
    )

    assert payload["provider_id"] == "openrouter-local"
    assert payload["provider_type"] == "openai"
    assert "models_endpoint" not in payload
    assert "embedding_models_endpoint" not in payload
    assert payload["enabled_models"][0]["display_name"] == "anthropic/claude-sonnet-4.5"
    assert payload["enabled_models"][0]["source"] == "remote"


@pytest.mark.parametrize("include_user_uid", [True, False])
def test_normalize_payload_normalizes_include_user_uid(include_user_uid):
    """uid 头开关按布尔值读写，非 partial 缺省为 false。"""
    payload = _normalize_payload(
        {
            "provider_id": "uid-provider",
            "display_name": "UID Provider",
            "base_url": "https://api.example.com/v1",
            "include_user_uid": include_user_uid,
        }
    )

    assert payload["include_user_uid"] is include_user_uid

    defaulted = _normalize_payload(
        {
            "provider_id": "uid-provider-default",
            "display_name": "UID Provider Default",
            "base_url": "https://api.example.com/v1",
        }
    )

    assert defaulted["include_user_uid"] is False


@pytest.mark.parametrize("value", ["true", 1, None, []])
def test_normalize_payload_rejects_non_boolean_include_user_uid(value):
    """字符串等易被 truthiness 误判的输入显式拒绝，partial 更新同样校验。"""
    data = {
        "provider_id": "uid-provider",
        "display_name": "UID Provider",
        "base_url": "https://api.example.com/v1",
        "include_user_uid": value,
    }

    with pytest.raises(ValueError, match="include_user_uid 必须是布尔值"):
        _normalize_payload(data)
    with pytest.raises(ValueError, match="include_user_uid 必须是布尔值"):
        _normalize_payload({"include_user_uid": value}, partial=True)


@pytest.mark.asyncio
async def test_create_provider_config_rejects_uid_header_without_signature_secret(monkeypatch):
    """开启 UID 头但签名密钥缺失时拒绝创建，并给出环境变量与文档指引。"""
    monkeypatch.delenv("YUXI_UID_SIGNATURE_SECRET", raising=False)

    async def fake_get_model_provider(db, provider_id):
        del db, provider_id
        return None

    async def fail_write(*args, **kwargs):
        pytest.fail("不应在签名密钥缺失时写入 provider")

    monkeypatch.setattr("yuxi.models.providers.service.get_model_provider", fake_get_model_provider)
    monkeypatch.setattr("yuxi.models.providers.service.create_model_provider", fail_write)

    with pytest.raises(ValueError, match="YUXI_UID_SIGNATURE_SECRET"):
        await create_provider_config(
            None,
            {
                "provider_id": "uid-provider",
                "display_name": "UID Provider",
                "base_url": "https://api.example.com/v1",
                "include_user_uid": True,
            },
            "tester",
        )


@pytest.mark.asyncio
async def test_create_provider_config_rejects_gemini_uid_header(monkeypatch):
    """创建 Gemini provider 时不接受无法生效的 UID 请求头选项。"""
    async def missing_provider(db, provider_id):
        del db, provider_id
        return None

    async def fail_write(*args, **kwargs):
        pytest.fail("Gemini 不支持 UID 头时不应写入 provider")

    monkeypatch.setattr("yuxi.models.providers.service.get_model_provider", missing_provider)
    monkeypatch.setattr("yuxi.models.providers.service.create_model_provider", fail_write)

    with pytest.raises(ValueError, match="Gemini.*不支持"):
        await create_provider_config(
            None,
            {
                "provider_id": "uid-gemini",
                "display_name": "UID Gemini",
                "base_url": "https://generativelanguage.googleapis.com/v1beta",
                "provider_type": "gemini",
                "include_user_uid": True,
            },
            "tester",
        )


@pytest.mark.asyncio
async def test_update_provider_config_checks_effective_uid_header_flag(monkeypatch):
    """partial 更新不传开关时按 DB 现值校验：已开启的 provider 在密钥缺失时同样禁止保存。"""
    monkeypatch.delenv("YUXI_UID_SIGNATURE_SECRET", raising=False)

    async def existing_provider(db, provider_id, *, actor):
        del db, provider_id
        return SimpleNamespace(
            owner_uid=None, include_user_uid=True, provider_type="openai", enabled_models=[]
        )

    async def fail_write(*args, **kwargs):
        pytest.fail("不应在签名密钥缺失时写入 provider")

    monkeypatch.setattr("yuxi.models.providers.service.get_accessible_model_provider", existing_provider)
    monkeypatch.setattr("yuxi.models.providers.service.update_model_provider", fail_write)

    with pytest.raises(ValueError, match="YUXI_UID_SIGNATURE_SECRET"):
        await update_provider_config(
            None, "uid-provider", {"display_name": "UID Provider"}, "tester", actor=_ACTOR
        )


@pytest.mark.asyncio
async def test_update_provider_config_rejects_gemini_when_uid_header_is_enabled(monkeypatch):
    """把已启用 UID 头的供应商改成 Gemini 时拒绝保存无效组合。"""
    async def existing_provider(db, provider_id, *, actor):
        del db, provider_id
        return SimpleNamespace(
            owner_uid=None, include_user_uid=True, provider_type="openai", enabled_models=[]
        )

    async def fail_write(*args, **kwargs):
        pytest.fail("切换到 Gemini 后不应保留不生效的 UID 头设置")

    monkeypatch.setattr("yuxi.models.providers.service.get_accessible_model_provider", existing_provider)
    monkeypatch.setattr("yuxi.models.providers.service.update_model_provider", fail_write)

    with pytest.raises(ValueError, match="Gemini.*不支持"):
        await update_provider_config(
            None, "uid-provider", {"provider_type": "gemini"}, "tester", actor=_ACTOR
        )


@pytest.mark.asyncio
async def test_provider_uid_header_save_passes_when_signature_secret_present(monkeypatch):
    """密钥就绪时，开启 UID 头的创建与更新正常落库。"""
    monkeypatch.setenv("YUXI_UID_SIGNATURE_SECRET", "unit-test-signing-secret")
    writes = {}

    async def missing_provider(db, provider_id):
        del db, provider_id
        return None

    async def existing_provider(db, provider_id, *, actor):
        del db, provider_id
        return SimpleNamespace(
            owner_uid=None, include_user_uid=True, provider_type="openai", enabled_models=[]
        )

    async def fake_create_model_provider(db, payload):
        del db
        writes["create"] = payload
        return SimpleNamespace(**payload)

    async def fake_update_model_provider(db, provider, data):
        del db, provider
        writes["update"] = data
        return SimpleNamespace(include_user_uid=True)

    monkeypatch.setattr("yuxi.models.providers.service.get_model_provider", missing_provider)
    monkeypatch.setattr("yuxi.models.providers.service.create_model_provider", fake_create_model_provider)

    await create_provider_config(
        None,
        {
            "provider_id": "uid-provider",
            "display_name": "UID Provider",
            "base_url": "https://api.example.com/v1",
            "include_user_uid": True,
        },
        "tester",
    )

    assert writes["create"]["include_user_uid"] is True

    monkeypatch.setattr("yuxi.models.providers.service.get_accessible_model_provider", existing_provider)
    monkeypatch.setattr("yuxi.models.providers.service.update_model_provider", fake_update_model_provider)

    await update_provider_config(
        None, "uid-provider", {"display_name": "UID Provider 2"}, "tester", actor=_ACTOR
    )

    assert writes["update"]["display_name"] == "UID Provider 2"


def test_normalize_payload_accepts_allowed_model_request_body_overrides():
    overrides = {
        "enable_thinking": True,
        "thinking_budget": 1024,
        "thinking": {"type": "enabled"},
        "reasoning": {"future_provider_option": {"enabled": True}},
        "reasoning_effort": "high",
    }
    payload = _normalize_payload(
        {
            "provider_id": "siliconflow-local",
            "display_name": "SiliconFlow Local",
            "base_url": "https://api.siliconflow.cn/v1",
            "enabled_models": [
                {
                    "id": "Qwen/Qwen3-8B",
                    "type": "chat",
                    "request_body_overrides": overrides,
                }
            ],
        }
    )

    assert payload["enabled_models"][0]["request_body_overrides"] == overrides


@pytest.mark.asyncio
async def test_create_private_provider_generates_id_and_forces_chat(monkeypatch):
    """私有 provider 由服务端生成 u- 前缀标识，并只保留 chat 能力。"""
    writes = {}

    async def missing_provider(db, provider_id):
        del db, provider_id
        return None

    async def fake_create(db, payload):
        del db
        writes["create"] = payload
        return SimpleNamespace(**payload)

    monkeypatch.setattr("yuxi.models.providers.service.get_model_provider", missing_provider)
    monkeypatch.setattr("yuxi.models.providers.service.create_model_provider", fake_create)
    async def public_addresses(hostname):
        del hostname
        return ["8.8.8.8"]

    def allow_addresses(addresses):
        del addresses
        return None

    monkeypatch.setattr("yuxi.models.providers.service.resolve_hostname_addresses", public_addresses)
    monkeypatch.setattr("yuxi.models.providers.service.assert_no_blocked_address", allow_addresses)

    provider = await create_provider_config(
        None,
        {
            "provider_id": "ignored-by-user",
            "display_name": "My Private Model",
            "base_url": "https://8.8.8.8/v1",
            "api_key": "sk-private",
            "capabilities": ["chat"],
            "enabled_models": [{"id": "private-chat", "type": "chat", "source": "manual"}],
            "is_builtin": False,
            "api_key_env": None,
        },
        "tester",
        owner_uid="user-a",
    )

    assert provider.provider_id.startswith("u-")
    assert provider.provider_id != "ignored-by-user"
    assert provider.owner_uid == "user-a"
    assert provider.is_builtin is False
    assert provider.api_key_env is None
    assert provider.capabilities == ["chat"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"api_key_env": "YUXI_UID_SIGNATURE_SECRET"}, "api_key_env"),
        ({"capabilities": ["chat", "embedding"]}, "仅支持 chat 能力"),
        ({"is_builtin": True}, "内置"),
        ({"embedding_base_url": "https://8.8.8.8/embeddings"}, "仅支持 chat"),
    ],
)
async def test_create_private_provider_rejects_unsafe_fields(monkeypatch, payload, message):
    """私有 provider 拒绝环境变量密钥、非 chat 能力与内置标记。"""
    async def missing_provider(db, provider_id):
        del db, provider_id
        return None

    monkeypatch.setattr("yuxi.models.providers.service.get_model_provider", missing_provider)

    with pytest.raises(ValueError, match=message):
        await create_provider_config(
            None,
            {
                "display_name": "My Private Model",
                "base_url": "https://8.8.8.8/v1",
                "api_key": "sk-private",
                **payload,
            },
            "tester",
            owner_uid="user-a",
        )


@pytest.mark.asyncio
async def test_create_global_provider_rejects_private_prefix(monkeypatch):
    """全局 provider 不能占用私有模型的 u- 命名空间。"""
    async def missing_provider(db, provider_id):
        del db, provider_id
        return None

    monkeypatch.setattr("yuxi.models.providers.service.get_model_provider", missing_provider)

    with pytest.raises(ValueError, match="u- 前缀"):
        await create_provider_config(
            None,
            {
                "provider_id": "u-user-model",
                "display_name": "Impersonation",
                "base_url": "https://8.8.8.8/v1",
            },
            "tester",
        )


@pytest.mark.asyncio
async def test_create_private_provider_blocks_private_network_endpoint(monkeypatch):
    """私有 endpoint 默认拒绝非公网解析结果。"""
    async def missing_provider(db, provider_id):
        del db, provider_id
        return None

    async def private_addresses(hostname):
        del hostname
        return ["10.0.0.1"]

    def blocked(addresses):
        del addresses
        raise ValueError("Access to private IP addresses is forbidden: 10.0.0.1")

    monkeypatch.setattr("yuxi.models.providers.service.get_model_provider", missing_provider)
    monkeypatch.setattr("yuxi.models.providers.service.resolve_hostname_addresses", private_addresses)
    monkeypatch.setattr("yuxi.models.providers.service.assert_no_blocked_address", blocked)
    monkeypatch.delenv("YUXI_PRIVATE_MODEL_ALLOW_PRIVATE_NETWORK", raising=False)

    with pytest.raises(ValueError, match="内网、回环或云元数据"):
        await create_provider_config(
            None,
            {
                "display_name": "My Private Model",
                "base_url": "http://10.0.0.1/v1",
                "api_key": "sk-private",
            },
            "tester",
            owner_uid="user-a",
        )


@pytest.mark.asyncio
async def test_create_private_provider_blocks_whitespace_prefixed_models_endpoint(monkeypatch):
    """models_endpoint 先 strip 再校验，前导空白不能绕过 SSRF guard。"""
    async def missing_provider(db, provider_id):
        del db, provider_id
        return None

    async def private_addresses(hostname):
        return ["8.8.8.8"] if hostname == "8.8.8.8" else ["169.254.169.254"]

    def blocked(addresses):
        if any(address != "8.8.8.8" for address in addresses):
            raise ValueError("Access to private IP addresses is forbidden")

    monkeypatch.setattr("yuxi.models.providers.service.get_model_provider", missing_provider)
    monkeypatch.setattr("yuxi.models.providers.service.resolve_hostname_addresses", private_addresses)
    monkeypatch.setattr("yuxi.models.providers.service.assert_no_blocked_address", blocked)
    monkeypatch.delenv("YUXI_PRIVATE_MODEL_ALLOW_PRIVATE_NETWORK", raising=False)

    with pytest.raises(ValueError, match="内网、回环或云元数据"):
        await create_provider_config(
            None,
            {
                "display_name": "My Private Model",
                "base_url": "https://8.8.8.8/v1",
                "models_endpoint": " http://169.254.169.254/latest/meta-data/",
                "api_key": "sk-private",
            },
            "tester",
            owner_uid="user-a",
        )


@pytest.mark.asyncio
async def test_create_private_provider_blocks_private_base_url_override(monkeypatch):
    """enabled_models[].base_url_override 必须通过同一套公网校验。"""
    async def missing_provider(db, provider_id):
        del db, provider_id
        return None

    async def private_addresses(hostname):
        return ["8.8.8.8"] if hostname == "8.8.8.8" else ["169.254.169.254"]

    def blocked(addresses):
        if any(address != "8.8.8.8" for address in addresses):
            raise ValueError("Access to private IP addresses is forbidden")

    monkeypatch.setattr("yuxi.models.providers.service.get_model_provider", missing_provider)
    monkeypatch.setattr("yuxi.models.providers.service.resolve_hostname_addresses", private_addresses)
    monkeypatch.setattr("yuxi.models.providers.service.assert_no_blocked_address", blocked)
    monkeypatch.delenv("YUXI_PRIVATE_MODEL_ALLOW_PRIVATE_NETWORK", raising=False)

    with pytest.raises(ValueError, match="base_url_override"):
        await create_provider_config(
            None,
            {
                "display_name": "My Private Model",
                "base_url": "https://8.8.8.8/v1",
                "api_key": "sk-private",
                "enabled_models": [
                    {
                        "id": "private-chat",
                        "type": "chat",
                        "base_url_override": "http://169.254.169.254/latest/meta-data/",
                    }
                ],
            },
            "tester",
            owner_uid="user-a",
        )


@pytest.mark.asyncio
async def test_create_private_provider_normalizes_blank_base_url_override(monkeypatch):
    """空白 base_url_override 规范化为 null，不能落成空格串。"""
    writes = {}

    async def missing_provider(db, provider_id):
        del db, provider_id
        return None

    async def public_addresses(hostname):
        del hostname
        return ["8.8.8.8"]

    def allow_addresses(addresses):
        del addresses
        return None

    async def fake_create(db, payload):
        del db
        writes["create"] = payload
        return SimpleNamespace(**payload)

    monkeypatch.setattr("yuxi.models.providers.service.get_model_provider", missing_provider)
    monkeypatch.setattr("yuxi.models.providers.service.create_model_provider", fake_create)
    monkeypatch.setattr("yuxi.models.providers.service.resolve_hostname_addresses", public_addresses)
    monkeypatch.setattr("yuxi.models.providers.service.assert_no_blocked_address", allow_addresses)

    provider = await create_provider_config(
        None,
        {
            "display_name": "My Private Model",
            "base_url": "https://8.8.8.8/v1",
            "api_key": "sk-private",
            "enabled_models": [
                {
                    "id": "private-chat",
                    "type": "chat",
                    "source": "manual",
                    "base_url_override": "   ",
                }
            ],
        },
        "tester",
        owner_uid="user-a",
    )

    assert provider.enabled_models[0]["base_url_override"] is None


@pytest.mark.asyncio
async def test_create_private_provider_rejects_non_list_enabled_models(monkeypatch):
    """enabled_models 类型错误返回业务错误，不在模型字段访问处 500。"""
    async def missing_provider(db, provider_id):
        del db, provider_id
        return None

    monkeypatch.setattr("yuxi.models.providers.service.get_model_provider", missing_provider)

    with pytest.raises(ValueError, match="enabled_models 必须是对象列表"):
        await create_provider_config(
            None,
            {
                "display_name": "My Private Model",
                "base_url": "https://8.8.8.8/v1",
                "api_key": "sk-private",
                "enabled_models": {"id": "private-chat"},
            },
            "tester",
            owner_uid="user-a",
        )


@pytest.mark.asyncio
async def test_create_private_provider_allows_private_network_when_enabled(monkeypatch):
    """显式设置环境变量时允许内网模型网关。"""
    writes = {}

    async def missing_provider(db, provider_id):
        del db, provider_id
        return None

    async def fake_create(db, payload):
        del db
        writes["create"] = payload
        return SimpleNamespace(**payload)

    monkeypatch.setattr("yuxi.models.providers.service.get_model_provider", missing_provider)
    monkeypatch.setattr("yuxi.models.providers.service.create_model_provider", fake_create)
    monkeypatch.setenv("YUXI_PRIVATE_MODEL_ALLOW_PRIVATE_NETWORK", "true")

    provider = await create_provider_config(
        None,
        {
            "display_name": "My Private Model",
            "base_url": "http://10.0.0.1/v1",
            "api_key": "sk-private",
        },
        "tester",
        owner_uid="user-a",
    )

    assert provider.owner_uid == "user-a"


@pytest.mark.asyncio
async def test_update_private_provider_rejects_api_key_env_and_visibility_change(monkeypatch):
    """私有 provider 更新时同样禁止环境变量密钥与可见范围变更。"""
    provider = SimpleNamespace(
        owner_uid="user-a",
        include_user_uid=False,
        provider_type="openai",
        enabled_models=[],
        capabilities=["chat"],
        provider_id="u-user-a-model",
    )

    async def existing_provider(db, provider_id, *, actor):
        del db, provider_id, actor
        return provider

    monkeypatch.setattr("yuxi.models.providers.service.get_accessible_model_provider", existing_provider)

    with pytest.raises(ValueError, match="api_key_env"):
        await update_provider_config(
            None,
            "u-user-a-model",
            {"api_key_env": "SECRET"},
            "tester",
            actor=ModelProviderActor(uid="user-a", is_admin=False),
        )

    with pytest.raises(ValueError, match="不可修改"):
        await update_provider_config(
            None,
            "u-user-a-model",
            {"visibility": "global"},
            "tester",
            actor=ModelProviderActor(uid="user-a", is_admin=False),
        )


@pytest.mark.asyncio
async def test_update_private_provider_normalizes_blank_base_url_override(monkeypatch):
    """私有 provider 更新时同样把空白覆盖值规范化为 null。"""
    provider = SimpleNamespace(
        owner_uid="user-a",
        include_user_uid=False,
        provider_type="openai",
        enabled_models=[],
        capabilities=["chat"],
        provider_id="u-user-a-model",
    )
    writes = {}

    async def existing_provider(db, provider_id, *, actor):
        del db, provider_id, actor
        return provider

    async def public_addresses(hostname):
        del hostname
        return ["8.8.8.8"]

    def allow_addresses(addresses):
        del addresses
        return None

    async def fake_update(db, provider, data):
        del db
        writes["update"] = data
        return provider

    monkeypatch.setattr("yuxi.models.providers.service.get_accessible_model_provider", existing_provider)
    monkeypatch.setattr("yuxi.models.providers.service.resolve_hostname_addresses", public_addresses)
    monkeypatch.setattr("yuxi.models.providers.service.assert_no_blocked_address", allow_addresses)
    monkeypatch.setattr("yuxi.models.providers.service.update_model_provider", fake_update)

    await update_provider_config(
        None,
        "u-user-a-model",
        {
            "enabled_models": [
                {
                    "id": "private-chat",
                    "type": "chat",
                    "source": "manual",
                    "base_url_override": "   ",
                }
            ]
        },
        "tester",
        actor=ModelProviderActor(uid="user-a", is_admin=False),
    )

    assert writes["update"]["enabled_models"][0]["base_url_override"] is None


@pytest.mark.parametrize(
    ("value", "error"),
    [
        (["enable_thinking"], "必须是 JSON 对象"),
        ({"messages": []}, "包含不支持的 extra_body 字段"),
        ({"thinking_budget": float("nan")}, "只能包含合法 JSON 值"),
    ],
)
def test_normalize_request_body_overrides_rejects_invalid_values(value, error):
    data = {
        "provider_id": "siliconflow-local",
        "display_name": "SiliconFlow Local",
        "base_url": "https://api.siliconflow.cn/v1",
        "enabled_models": [
            {
                "id": "Qwen/Qwen3-8B",
                "type": "chat",
                "request_body_overrides": value,
            }
        ],
    }
    with pytest.raises(ValueError, match=error):
        _normalize_payload(data)


@pytest.mark.parametrize(
    ("provider_type", "model_type", "error"),
    [
        ("anthropic", "chat", "仅支持 OpenAI 兼容供应商"),
        ("openai", "rerank", "仅支持 chat 模型"),
    ],
)
def test_request_body_overrides_require_openai_chat_model(provider_type, model_type, error):
    model = {
        "id": "model",
        "type": model_type,
        "request_body_overrides": {"thinking_budget": 1024},
    }
    with pytest.raises(ValueError, match=error):
        _validate_request_body_overrides_scope([model], provider_type)


@pytest.mark.asyncio
async def test_update_provider_config_rejects_provider_type_change_with_existing_overrides(monkeypatch):
    provider = SimpleNamespace(
        provider_id="openai-local",
        owner_uid=None,
        provider_type="openai",
        capabilities=["chat"],
        enabled_models=[
            {
                "id": "chat-model",
                "type": "chat",
                "request_body_overrides": {"enable_thinking": False},
            }
        ],
    )

    async def fake_get_model_provider(db, provider_id, *, actor):
        del db
        return provider if provider_id == "openai-local" else None

    async def fail_update_model_provider(db, provider, data):
        pytest.fail("不应在非法 request_body_overrides 范围下写入 provider")

    monkeypatch.setattr("yuxi.models.providers.service.get_accessible_model_provider", fake_get_model_provider)
    monkeypatch.setattr("yuxi.models.providers.service.update_model_provider", fail_update_model_provider)

    with pytest.raises(ValueError, match="仅支持 OpenAI 兼容供应商"):
        await update_provider_config(
            None, "openai-local", {"provider_type": "anthropic"}, "tester", actor=_ACTOR
        )


def test_normalize_payload_accepts_anthropic_provider_type():
    payload = _normalize_payload(
        {
            "provider_id": "xiaomi-token-plan",
            "display_name": "Xiaomi Token Plan",
            "provider_type": "anthropic",
            "base_url": "https://token-plan-cn.xiaomimimo.com/anthropic",
            "capabilities": ["chat"],
            "enabled_models": [{"id": "mimo-v2.5-pro", "type": "chat", "source": "manual"}],
        }
    )

    assert payload["provider_type"] == "anthropic"
    assert payload["enabled_models"][0]["id"] == "mimo-v2.5-pro"


def test_normalize_payload_rejects_unknown_enabled_model_type():
    with pytest.raises(ValueError, match="type 必须是"):
        _normalize_payload(
            {
                "provider_id": "openrouter-local",
                "display_name": "OpenRouter Local",
                "base_url": "https://openrouter.ai/api/v1",
                "enabled_models": [{"id": "unknown-model", "type": "unknown"}],
            }
        )


def test_normalize_payload_allows_embedding_without_dimension():
    """embedding 模型的 dimension 是可选字段，不提供也不会报错。"""
    payload = _normalize_payload(
        {
            "provider_id": "embedding-local",
            "display_name": "Embedding Local",
            "base_url": "https://example.com/v1",
            "capabilities": ["embedding"],
            "embedding_base_url": "https://example.com/v1/embeddings",
            "enabled_models": [{"id": "text-embedding", "type": "embedding"}],
        }
    )
    assert payload["provider_id"] == "embedding-local"
    assert payload["enabled_models"][0].get("dimension") is None


def test_normalize_remote_model_preserves_detailed_model_config():
    model = _normalize_remote_model(
        {
            "id": "xiaomi/mimo-v2-omni",
            "name": "Xiaomi: MiMo-V2-Omni",
            "context_length": 262144,
            "architecture": {
                "input_modalities": ["text", "audio", "image", "video"],
                "output_modalities": ["text"],
            },
            "top_provider": {"max_completion_tokens": 65536},
            "supported_parameters": ["temperature", "tools"],
        }
    )

    assert model["id"] == "xiaomi/mimo-v2-omni"
    assert model["display_name"] == "Xiaomi: MiMo-V2-Omni"
    assert model["type"] == "chat"
    assert model["input_modalities"] == ["text", "audio", "image", "video"]
    assert model["max_completion_tokens"] == 65536
    assert model["raw_metadata"]["supported_parameters"] == ["temperature", "tools"]


def test_normalize_remote_model_uses_endpoint_model_type():
    model = _normalize_remote_model({"id": "BAAI/bge-m3", "object": "model"}, "embedding")

    assert model["id"] == "BAAI/bge-m3"
    assert model["type"] == "embedding"


@pytest.mark.parametrize(
    ("context_length", "expected"),
    [
        (1048576, 1048576),
        (1048576.0, 1048576),
        (None, None),
        ("", None),
    ],
)
def test_normalize_payload_accepts_valid_context_length(context_length, expected):
    payload = _normalize_payload(
        {
            "provider_id": "context-provider",
            "display_name": "Context Provider",
            "base_url": "https://example.com/v1",
            "enabled_models": [{"id": "chat-model", "type": "chat", "context_length": context_length}],
        }
    )

    assert payload["enabled_models"][0]["context_length"] == expected


@pytest.mark.parametrize("context_length", ["1048576", True, 0, -1, 1.5])
def test_normalize_payload_rejects_invalid_context_length(context_length):
    with pytest.raises(ValueError, match="context_length 必须是正整数"):
        _normalize_payload(
            {
                "provider_id": "context-provider",
                "display_name": "Context Provider",
                "base_url": "https://example.com/v1",
                "enabled_models": [{"id": "chat-model", "type": "chat", "context_length": context_length}],
            }
        )


def test_normalize_remote_model_drops_invalid_context_length():
    model = _normalize_remote_model({"id": "glm-5.4", "context_length": "not-a-number"})

    assert "context_length" not in model


def test_normalize_remote_model_falls_back_to_top_provider_context():
    model = _normalize_remote_model(
        {
            "id": "glm-5.4",
            "context_length": "not-a-number",
            "top_provider": {"context_length": 1048576},
        }
    )

    assert model["context_length"] == 1048576


@pytest.mark.asyncio
async def test_fetch_remote_models_loads_embedding_only_when_capability_enabled(monkeypatch):
    calls = []

    async def fake_fetch(client, provider, headers, endpoint, model_type):
        calls.append((endpoint, model_type))
        return [{"id": f"{model_type}-model", "type": model_type}]

    monkeypatch.setattr("yuxi.models.providers.service._fetch_models_from_endpoint", fake_fetch)

    class Provider:
        base_url = "https://example.com/v1"
        api_key = None
        api_key_env = None
        headers_json = {}
        capabilities = ["chat", "embedding", "rerank"]
        models_endpoint = "/models"
        embedding_models_endpoint = "/embeddings/models"
        rerank_models_endpoint = None

    models = await fetch_remote_models(Provider())

    assert calls == [("/models", "chat"), ("/embeddings/models", "embedding")]
    assert [model["type"] for model in models] == ["chat", "embedding"]


@pytest.mark.asyncio
@pytest.mark.parametrize("models_endpoint", ["", None, "   "])
async def test_fetch_remote_models_defaults_chat_endpoint_to_base_models(monkeypatch, models_endpoint):
    """models_endpoint 留空时回退到 base_url + /models，而不是静默返回空列表。"""
    calls = []

    async def fake_fetch(client, provider, headers, endpoint, model_type):
        calls.append((provider.base_url, endpoint, model_type))
        return [{"id": "chat-model", "type": "chat"}]

    monkeypatch.setattr("yuxi.models.providers.service._fetch_models_from_endpoint", fake_fetch)

    provider = SimpleNamespace(
        base_url="https://example.com/v1",
        api_key=None,
        api_key_env=None,
        headers_json={},
        capabilities=["chat"],
        models_endpoint=models_endpoint,
        embedding_models_endpoint=None,
        rerank_models_endpoint=None,
    )

    models = await fetch_remote_models(provider)

    assert calls == [("https://example.com/v1", "/models", "chat")]
    assert [model["id"] for model in models] == ["chat-model"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("capabilities", "expected_calls"),
    [
        (["embedding"], [("/embeddings/models", "embedding")]),
        (["rerank"], [("/rerank/models", "rerank")]),
        ([], [("/models", "chat")]),
    ],
)
async def test_fetch_remote_models_only_defaults_chat_endpoint_for_chat_capable_providers(
    monkeypatch, capabilities, expected_calls
):
    """embedding/rerank-only 供应商不因 chat 端点默认值而多拉一次 /models；空能力旧数据仍回退。"""
    calls = []

    async def fake_fetch(client, provider, headers, endpoint, model_type):
        calls.append((endpoint, model_type))
        return [{"id": f"{model_type}-model", "type": model_type}]

    monkeypatch.setattr("yuxi.models.providers.service._fetch_models_from_endpoint", fake_fetch)

    provider = SimpleNamespace(
        base_url="https://example.com/v1",
        api_key=None,
        api_key_env=None,
        headers_json={},
        capabilities=capabilities,
        models_endpoint="",
        embedding_models_endpoint="/embeddings/models",
        rerank_models_endpoint="/rerank/models",
    )

    models = await fetch_remote_models(provider)

    assert calls == expected_calls
    assert len(models) == len(expected_calls)


@pytest.mark.asyncio
async def test_fetch_remote_models_keeps_explicit_absolute_models_endpoint(monkeypatch):
    """显式配置的绝对 models_endpoint 保持原样，不被默认值替换。"""
    calls = []

    async def fake_fetch(client, provider, headers, endpoint, model_type):
        calls.append((endpoint, model_type))
        return [{"id": "chat-model", "type": "chat"}]

    monkeypatch.setattr("yuxi.models.providers.service._fetch_models_from_endpoint", fake_fetch)

    provider = SimpleNamespace(
        base_url="https://example.com/v1",
        api_key=None,
        api_key_env=None,
        headers_json={},
        capabilities=["chat"],
        models_endpoint="https://models.example/v1/models",
        embedding_models_endpoint=None,
        rerank_models_endpoint=None,
    )

    await fetch_remote_models(provider)

    assert calls == [("https://models.example/v1/models", "chat")]


def _private_remote_provider() -> SimpleNamespace:
    return SimpleNamespace(
        owner_uid="user-a",
        base_url="https://example.com/v1",
        api_key=None,
        api_key_env=None,
        headers_json={},
        capabilities=["chat"],
        models_endpoint="/models",
        embedding_models_endpoint=None,
        rerank_models_endpoint=None,
    )


@pytest.mark.asyncio
async def test_fetch_remote_models_private_provider_uses_ssrf_guard_by_default(monkeypatch):
    """私有 provider 默认通过 SSRF guard 连接远端模型端点。"""
    captured = {}

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    async def fake_fetch(*args, **kwargs):
        del args, kwargs
        return []

    monkeypatch.setattr("yuxi.models.providers.service.httpx.AsyncClient", FakeAsyncClient)
    monkeypatch.setattr("yuxi.models.providers.service._fetch_models_from_endpoint", fake_fetch)
    monkeypatch.delenv("YUXI_PRIVATE_MODEL_ALLOW_PRIVATE_NETWORK", raising=False)

    await fetch_remote_models(_private_remote_provider())

    assert isinstance(captured["transport"], SSRFGuardTransport)


@pytest.mark.asyncio
async def test_fetch_remote_models_private_provider_allows_private_network_when_enabled(monkeypatch):
    """显式放行内网时不再挂 SSRF guard，与保存时校验语义一致。"""
    captured = {}

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    async def fake_fetch(*args, **kwargs):
        del args, kwargs
        return []

    monkeypatch.setattr("yuxi.models.providers.service.httpx.AsyncClient", FakeAsyncClient)
    monkeypatch.setattr("yuxi.models.providers.service._fetch_models_from_endpoint", fake_fetch)
    monkeypatch.setenv("YUXI_PRIVATE_MODEL_ALLOW_PRIVATE_NETWORK", "true")

    await fetch_remote_models(_private_remote_provider())

    assert "transport" not in captured


def test_normalize_payload_rejects_ollama_provider_type():
    with pytest.raises(ValueError, match="provider_type 必须是"):
        _normalize_payload(
            {
                "provider_id": "ollama-local",
                "display_name": "Ollama Local",
                "provider_type": "ollama",
                "base_url": "http://localhost:11434",
            }
        )


def test_builtin_provider_templates_default_to_openai_provider_type():
    provider_types = {
        _normalize_payload(
            {
                "provider_id": provider["provider_id"],
                "display_name": provider["display_name"],
                "base_url": provider["base_url"],
                "provider_type": provider.get("provider_type"),
            }
        )["provider_type"]
        for provider in BUILTIN_PROVIDERS
    }
    assert provider_types == {"openai"}
    assert all("ollama" not in provider["provider_id"] for provider in BUILTIN_PROVIDERS)


@pytest.mark.parametrize(
    ("is_enabled", "api_key", "api_key_env", "expected"),
    [
        (False, None, None, "ok"),
        (True, "sk-test", None, "ok"),
        (True, None, "TEST_API_KEY", "ok"),
        (True, None, "MISSING_KEY", "warning"),
        (True, None, None, "warning"),
    ],
)
def test_check_credential_status(monkeypatch, is_enabled, api_key, api_key_env, expected):
    """check_credential_status 依据启用状态与凭证配置返回 ok / warning。"""
    if api_key_env == "TEST_API_KEY":
        monkeypatch.setenv(api_key_env, "exists")
    elif api_key_env == "MISSING_KEY":
        monkeypatch.delenv(api_key_env, raising=False)

    provider = SimpleNamespace(is_enabled=is_enabled, api_key=api_key, api_key_env=api_key_env)

    assert check_credential_status(provider) == expected


# ==================== 手动添加模型 / source 字段 ====================


def test_normalize_payload_accepts_manual_source():
    """source=manual 表示管理员手动添加的模型，规范化保留该标签。"""
    payload = _normalize_payload(
        {
            "provider_id": "custom-local",
            "display_name": "Custom Local",
            "base_url": "https://example.com/v1",
            "capabilities": ["chat"],
            "enabled_models": [{"id": "my-chat-model", "type": "chat", "source": "manual"}],
        }
    )

    assert payload["enabled_models"][0]["source"] == "manual"


def test_normalize_payload_rejects_invalid_source():
    """source 仅允许 manual 或 remote，其他取值视为非法。"""
    with pytest.raises(ValueError, match="source 必须是"):
        _normalize_payload(
            {
                "provider_id": "custom-local",
                "display_name": "Custom Local",
                "base_url": "https://example.com/v1",
                "enabled_models": [{"id": "x", "type": "chat", "source": "custom"}],
            }
        )


def test_normalize_payload_rejects_model_type_not_in_capabilities():
    """provider 仅声明 chat 能力时，不允许写入 embedding 类型的模型。"""
    with pytest.raises(ValueError, match="不在 provider 能力"):
        _normalize_payload(
            {
                "provider_id": "chat-only",
                "display_name": "Chat Only",
                "base_url": "https://example.com/v1",
                "capabilities": ["chat"],
                "enabled_models": [{"id": "rogue-embedding", "type": "embedding", "dimension": 1024}],
            }
        )


def test_normalize_payload_allows_model_type_within_capabilities():
    """provider 同时声明 chat + embedding 时，两类模型均可正常写入。"""
    payload = _normalize_payload(
        {
            "provider_id": "multi-cap",
            "display_name": "Multi Cap",
            "base_url": "https://example.com/v1",
            "capabilities": ["chat", "embedding"],
            "embedding_base_url": "https://example.com/v1/embeddings",
            "embedding_models_endpoint": "/embeddings/models",
            "enabled_models": [
                {"id": "chat-1", "type": "chat", "source": "manual"},
                {
                    "id": "embed-1",
                    "type": "embedding",
                    "source": "manual",
                    "dimension": 1024,
                },
            ],
        }
    )

    types = [model["type"] for model in payload["enabled_models"]]
    sources = [model["source"] for model in payload["enabled_models"]]
    assert types == ["chat", "embedding"]
    assert sources == ["manual", "manual"]


class _FailingChatModel:
    """模拟模型调用失败，用于验证状态接口的错误回显范围。"""

    def __init__(self, message: str):
        self._message = message

    async def call(self, messages, stream=False):
        raise Exception(self._message)


@pytest.mark.asyncio
async def test_model_status_hides_global_diagnostics_for_non_admin(monkeypatch):
    """普通用户检查全局模型时只得到通用失败信息，不暴露内部 Base URL。"""
    info = SimpleNamespace(model_type="chat", owner_uid=None)
    monkeypatch.setattr(
        "yuxi.models.providers.cache.model_cache",
        SimpleNamespace(get_model_info=lambda _spec: info),
    )
    monkeypatch.setattr(
        "yuxi.models.chat.select_model",
        lambda **_kwargs: _FailingChatModel("Error calling model: boom, URL: https://internal.example/v1"),
    )

    result = await model_status_by_spec("global:chat", uid="user-a", include_diagnostics=False)

    assert result["status"] == "error"
    assert result["message"] == "模型连接失败"
    assert "internal.example" not in result["message"]


@pytest.mark.asyncio
async def test_model_status_keeps_global_diagnostics_for_admin(monkeypatch):
    """管理员仍保留全局模型的 URL 诊断。"""
    info = SimpleNamespace(model_type="chat", owner_uid=None)
    monkeypatch.setattr(
        "yuxi.models.providers.cache.model_cache",
        SimpleNamespace(get_model_info=lambda _spec: info),
    )
    monkeypatch.setattr(
        "yuxi.models.chat.select_model",
        lambda **_kwargs: _FailingChatModel("Error calling model: boom, URL: https://internal.example/v1"),
    )

    result = await model_status_by_spec("global:chat", uid="admin", include_diagnostics=True)

    assert result["status"] == "error"
    assert "URL: https://internal.example/v1" in result["message"]


@pytest.mark.asyncio
async def test_model_status_keeps_private_diagnostics_for_owner(monkeypatch):
    """私有模型所有者仍能看到诊断；适配器脱敏由 test_model_selectors 覆盖。"""
    info = SimpleNamespace(model_type="chat", owner_uid="user-a")
    monkeypatch.setattr(
        "yuxi.models.providers.cache.model_cache",
        SimpleNamespace(get_model_info=lambda _spec: info),
    )
    monkeypatch.setattr(
        "yuxi.models.chat.select_model",
        lambda **_kwargs: _FailingChatModel("Error calling private model (HTTP 429, code 1308)"),
    )

    result = await model_status_by_spec("u-user-a:chat", uid="user-a", include_diagnostics=False)

    assert result["status"] == "error"
    assert "HTTP 429" in result["message"]


class _FailingConnectionModel:
    """模拟 embedding/rerank 连接测试失败。"""

    async def test_connection(self):
        return False, "failed: URL https://internal.example/v1"


@pytest.mark.asyncio
@pytest.mark.parametrize("model_type", ["embedding", "rerank"])
async def test_model_status_hides_non_chat_global_diagnostics_for_non_admin(monkeypatch, model_type):
    """普通用户检查全局 embedding/rerank 模型时不回显内部 Base URL。"""
    info = SimpleNamespace(model_type=model_type, owner_uid=None)
    monkeypatch.setattr(
        "yuxi.models.providers.cache.model_cache",
        SimpleNamespace(get_model_info=lambda _spec: info),
    )
    if model_type == "embedding":
        monkeypatch.setattr("yuxi.models.embed.select_embedding_model", lambda _spec: _FailingConnectionModel())
    else:
        monkeypatch.setattr("yuxi.models.rerank.get_reranker", lambda _spec: _FailingConnectionModel())

    result = await model_status_by_spec(f"global:{model_type}", uid="user-a", include_diagnostics=False)

    assert result["status"] == "unavailable"
    assert result["message"] == "模型连接失败"
    assert "internal.example" not in result["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("model_type", ["embedding", "rerank"])
async def test_model_status_keeps_non_chat_global_diagnostics_for_admin(monkeypatch, model_type):
    """管理员仍保留全局 embedding/rerank 模型的失败诊断。"""
    info = SimpleNamespace(model_type=model_type, owner_uid=None)
    monkeypatch.setattr(
        "yuxi.models.providers.cache.model_cache",
        SimpleNamespace(get_model_info=lambda _spec: info),
    )
    if model_type == "embedding":
        monkeypatch.setattr("yuxi.models.embed.select_embedding_model", lambda _spec: _FailingConnectionModel())
    else:
        monkeypatch.setattr("yuxi.models.rerank.get_reranker", lambda _spec: _FailingConnectionModel())

    result = await model_status_by_spec(f"global:{model_type}", uid="admin", include_diagnostics=True)

    assert result["status"] == "unavailable"
    assert "internal.example" in result["message"]
