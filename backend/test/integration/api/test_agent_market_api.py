"""智能体市场退场后的接口、数据保留与独立副本回归。"""

# ruff: noqa: F811

from __future__ import annotations

import pytest
from sqlalchemy import select

from test_plane_agent_manifest_api import integration  # noqa: F401  pytest fixture
from yuxi.storage.postgres.models_business import Agent


@pytest.fixture(scope="session", autouse=True)
def ensure_live_api_schema():
    """本文件使用 Agent 清单 API 的隔离 Schema。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_knowledge_resources():
    """本文件不创建知识库资源。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_sandboxes():
    """本文件不创建沙盒。"""


async def _create(client, headers, slug):
    """建一个自建主智能体，供退场回归使用。"""
    response = await client.post(
        "/api/agent",
        headers=headers,
        json={"name": slug, "slug": slug, "config_json": {"context": {}}},
    )
    assert response.status_code == 200, response.text
    return response.json()["agent"]


async def test_market_endpoints_are_retired_with_deprecation_headers(integration):
    """旧市场读写与安装接口统一返回稳定 410，并声明接口已弃用。"""
    await _create(integration.client, integration.member, "market-retired-probe")
    requests = [
        ("get", "/api/agent/market", integration.member, None),
        ("get", "/api/agent/market/pending", integration.admin, None),
        ("post", "/api/agent/market-retired-probe/market/submit", integration.member, {}),
        ("post", "/api/agent/market-retired-probe/market/approve", integration.admin, {}),
        ("post", "/api/agent/market-retired-probe/market/reject", integration.admin, {"reason": "x"}),
        ("post", "/api/agent/market-retired-probe/install", integration.member, {}),
    ]
    for method, path, headers, body in requests:
        response = await getattr(integration.client, method)(
            path,
            headers=headers,
            **({"json": body} if body is not None else {}),
        )
        assert response.status_code == 410, (path, response.text)
        assert response.json()["error"] == "agent_market_retired"
        assert response.headers["deprecation"] == "true"
        assert response.headers["x-retired-api"] == "agent-market"


async def test_catalog_hides_market_and_template_list_excludes_independent_copy(integration):
    """目录不消费 market；模板库只含官方基座，已安装副本仍有独立来源与编辑能力。"""
    copy = await _create(integration.client, integration.member, "installed-copy-probe")
    declaration = {
        "schema": "synlora-bot-manifest.v2",
        "purpose": "副本自己的职责",
        "avatar": {"kind": "builtin", "key": "general-bot"},
        "category": "general",
        "surfaces": ["dispatch"],
        "template": {"is_template": True, "version": "1.0.0"},
    }
    async with integration.db() as db:
        row = await db.scalar(select(Agent).where(Agent.slug == copy["slug"]))
        row.config_json = {
            **(row.config_json or {}),
            "bot": declaration,
            "market": {"status": "published", "category": "general"},
            "installed_from": "plane-topic-patrol",
        }
        await db.commit()

    detail = await integration.client.get(f"/api/agent/{copy['slug']}", headers=integration.member)
    assert detail.status_code == 200
    payload = detail.json()["agent"]
    assert "market" not in payload
    assert "market" not in payload["config_json"]
    assert payload["installed_from"] == "plane-topic-patrol"

    templates = await integration.client.get("/api/bots/templates", headers=integration.member)
    assert templates.status_code == 200, templates.text
    template_slugs = {item["slug"] for item in templates.json()["templates"]}
    assert copy["slug"] not in template_slugs
    assert "plane-topic-patrol" in template_slugs

    changed = await integration.client.put(
        f"/api/agent/{copy['slug']}",
        headers=integration.member,
        json={"name": "独立副本", "config_json": {"bot": {**declaration, "purpose": "更新后的职责"}}},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["agent"]["installed_from"] == "plane-topic-patrol"
    assert changed.json()["agent"]["bot"]["purpose"] == "更新后的职责"

    async with integration.db() as db:
        row = await db.scalar(select(Agent).where(Agent.slug == copy["slug"]))
        assert row.config_json["market"] == {"status": "published", "category": "general"}
        assert row.config_json["installed_from"] == "plane-topic-patrol"


async def test_retired_market_cannot_be_recreated_through_agent_save(integration):
    """普通 Agent 保存不能重新写入或改写已退场市场状态。"""
    created = await integration.client.post(
        "/api/agent",
        headers=integration.member,
        json={
            "name": "market-write-probe",
            "slug": "market-write-probe",
            "config_json": {
                "context": {},
                "market": {"status": "published", "category": "research"},
            },
        },
    )
    assert created.status_code == 422
    assert "市场已下线" in created.json()["detail"]
