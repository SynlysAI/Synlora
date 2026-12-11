from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from server.routers import system_router

pytestmark = pytest.mark.unit


def test_system_model_values_reject_private_model(monkeypatch):
    """系统默认/快速模型必须是全局模型，避免影响其他用户。"""
    monkeypatch.setattr(
        system_router.model_cache,
        "get_model_info",
        lambda _spec: SimpleNamespace(owner_uid="user-a"),
    )

    with pytest.raises(ValueError, match="只能使用全局模型"):
        system_router._validate_system_model_values({"default_model": "u-user-a-model:chat"})


def test_system_model_values_allow_global_model_and_non_model_field(monkeypatch):
    """全局模型可以写入系统配置，非模型字段不受影响。"""
    monkeypatch.setattr(
        system_router.model_cache,
        "get_model_info",
        lambda spec: SimpleNamespace(owner_uid=None) if spec == "global:chat" else None,
    )

    system_router._validate_system_model_values(
        {"default_model": "global:chat", "default_ocr_engine": "rapid_ocr"}
    )


def test_system_model_values_reject_unknown_model(monkeypatch):
    """缓存未命中时不能确认归属，系统配置 fail-closed。"""
    monkeypatch.setattr(
        system_router.model_cache,
        "get_model_info",
        lambda _spec: None,
    )

    with pytest.raises(ValueError, match="只能使用已启用的全局模型"):
        system_router._validate_system_model_values({"default_model": "missing:chat"})


@pytest.mark.asyncio
async def test_put_config_option_rejects_internal_system_options_key():
    """通用配置接口不能绕过系统配置校验直接写 system_options。"""
    with pytest.raises(HTTPException) as exc:
        await system_router.put_config_option(
            "system_options",
            system_router.ConfigOptionValuePayload(value={}),
            current_user=SimpleNamespace(username="admin"),
            db=object(),
        )

    assert exc.value.status_code == 400
