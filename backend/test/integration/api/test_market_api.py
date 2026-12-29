"""工作区市场最小闭环：分享、发现、固定版本与独立使用。"""

# ruff: noqa: F811

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from test_plane_agent_manifest_api import integration  # noqa: F401
from yuxi.agents.buildin import AgentBackendNotFoundError
from yuxi.models.providers.cache import model_cache
from yuxi.services import market_service
from yuxi.services.market_service import sync_official_templates
from yuxi.storage.postgres.models_business import Agent, Department, MarketListing, MarketRevision, User
from yuxi.storage.postgres.models_knowledge import KnowledgeBase


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_knowledge_resources():
    """市场用例不创建外部知识库资源。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_sandboxes():
    """市场用例不创建运行沙盒。"""


async def _create_agent(
    integration,
    headers,
    slug: str,
    *,
    description: str,
    config: dict,
    share_config: dict | None = None,
) -> dict:
    payload = {
        "name": slug,
        "slug": slug,
        "description": description,
        "config_json": config,
    }
    if share_config is not None:
        payload["share_config"] = share_config
    response = await integration.client.post(
        "/api/agent",
        headers=headers,
        json=payload,
    )
    assert response.status_code == 200, response.text
    return response.json()["agent"]


def _bot_declaration(*, approved: bool = False) -> dict:
    return {
        "schema": "synlora-bot-manifest.v2",
        "purpose": "持续整理工作区里的研究记录。",
        "avatar": {"kind": "builtin", "key": "general-bot"},
        "category": "general",
        "surfaces": ["dispatch", "automation"],
        "capabilities": {
            "roles": ["custom.market-review"],
            "requires_tools": ["research.read"],
            "result_kind": "findings",
        },
        "automation_defaults": {
            "schedule": {"every": "daily", "at": "09:00", "timezone": "Asia/Shanghai"},
            "params_schema": {"type": "object", "additionalProperties": False, "properties": {}},
            "events": [],
        },
        "unattended_approved": approved,
        "memory": {"enabled": True},
        "notification_defaults": {"recipients": {"mode": "owner"}},
    }


async def test_agent_sharing_pins_versions_and_survives_unpublish(integration):
    """分享定义固定到修订；他人使用只得到独立副本，取消分享不收回现有副本。"""
    source = await _create_agent(
        integration,
        integration.admin,
        "market-agent-source",
        description="把零散研究记录整理成论证提纲。",
        config={"context": {"system_prompt": "第一版职责"}},
    )
    shareable = await integration.client.get("/api/market/shareable", headers=integration.admin)
    assert shareable.status_code == 200, shareable.text
    shareable_slugs = {item["slug"] for item in shareable.json()["sources"]}
    assert source["slug"] in shareable_slugs
    assert "plane-weekly-report" not in shareable_slugs
    forbidden = await integration.client.post(
        "/api/market/listings",
        headers=integration.member,
        json={
            "source_slug": source["slug"],
            "asset_type": "agent",
            "title": "论证提纲助手",
            "description": "整理研究记录。",
            "read_scope": {"access_level": "global"},
        },
    )
    assert forbidden.status_code in {403, 404}

    published = await integration.client.post(
        "/api/market/listings",
        headers=integration.admin,
        json={
            "source_slug": source["slug"],
            "asset_type": "agent",
            "title": "论证提纲助手",
            "description": "把零散研究记录整理成可讨论的论证提纲。",
            "example_prompt": "请把这三条记录整理成提纲。",
            "read_scope": {"access_level": "department", "department_ids": [1]},
        },
    )
    assert published.status_code == 200, published.text
    listing = published.json()["listing"]
    assert listing["version"] == 1

    directory = await integration.client.get(
        "/api/market/listings",
        headers=integration.member,
        params={"asset_type": "agent", "q": "论证"},
    )
    assert directory.status_code == 200, directory.text
    assert [item["id"] for item in directory.json()["listings"]] == [listing["id"]]
    detail = await integration.client.get(
        f"/api/market/listings/{listing['id']}",
        headers=integration.member,
    )
    assert detail.status_code == 200, detail.text
    assert "config" not in detail.text
    assert detail.json()["listing"]["capabilities"] == ["即时对话"]

    first_use = await integration.client.post(
        f"/api/market/listings/{listing['id']}/use",
        headers=integration.member,
    )
    assert first_use.status_code == 200, first_use.text
    copy_slug = first_use.json()["agent_slug"]
    second_use = await integration.client.post(
        f"/api/market/listings/{listing['id']}/use",
        headers=integration.member,
    )
    assert second_use.json()["agent_slug"] == copy_slug

    await integration.client.put(
        f"/api/agent/{source['slug']}",
        headers=integration.admin,
        json={"config_json": {"context": {"system_prompt": "第二版职责"}}},
    )
    unchanged = await integration.client.get(f"/api/agent/{copy_slug}", headers=integration.member)
    assert unchanged.json()["agent"]["config_json"]["context"]["system_prompt"] == "第一版职责"

    republished = await integration.client.post(
        "/api/market/listings",
        headers=integration.admin,
        json={
            "source_slug": source["slug"],
            "asset_type": "agent",
            "title": "论证提纲助手",
            "description": "把零散研究记录整理成可讨论的论证提纲。",
            "read_scope": {"access_level": "global"},
        },
    )
    assert republished.status_code == 200, republished.text
    assert republished.json()["listing"]["version"] == 2
    pinned = await integration.client.get(f"/api/agent/{copy_slug}", headers=integration.member)
    assert pinned.json()["agent"]["config_json"]["context"]["system_prompt"] == "第一版职责"
    next_use = await integration.client.post(
        f"/api/market/listings/{listing['id']}/use",
        headers=integration.member,
    )
    assert next_use.status_code == 200, next_use.text
    assert next_use.json()["agent_slug"] != copy_slug

    unpublished = await integration.client.post(
        f"/api/market/listings/{listing['id']}/unpublish",
        headers=integration.admin,
    )
    assert unpublished.status_code == 200, unpublished.text
    assert (
        await integration.client.get(
            f"/api/market/listings/{listing['id']}",
            headers=integration.member,
        )
    ).status_code == 404
    assert (
        await integration.client.post(
            f"/api/market/listings/{listing['id']}/use",
            headers=integration.member,
        )
    ).status_code == 404
    assert (await integration.client.get(f"/api/agent/{copy_slug}", headers=integration.member)).status_code == 200


async def test_bot_market_use_creates_empty_instance_without_inheriting_approval(integration):
    """Bot 使用时从快照创建新实例；运行数据与无人值守批准不被分享。"""
    source = await _create_agent(
        integration,
        integration.superadmin,
        "market-bot-source",
        description="每天整理工作区变化。",
        config={"context": {}, "bot": _bot_declaration(approved=True)},
    )
    published = await integration.client.post(
        "/api/market/listings",
        headers=integration.superadmin,
        json={
            "source_slug": source["slug"],
            "asset_type": "bot",
            "title": "研究记录整理 Bot",
            "description": "持续整理新增材料，整理结果需要人工确认。",
            "read_scope": {"access_level": "global"},
        },
    )
    assert published.status_code == 200, published.text
    listing_id = published.json()["listing"]["id"]
    assert "常驻执行" in published.json()["listing"]["capabilities"]
    direct = await integration.client.post(
        "/api/bots",
        headers=integration.superadmin,
        json={
            "request_id": "market-direct-shareable",
            "bot_slug": source["slug"],
            "visibility": "personal",
        },
    )
    assert direct.status_code == 201, direct.text
    owned_instances = await integration.client.get("/api/bots", headers=integration.superadmin)
    assert owned_instances.status_code == 200, owned_instances.text
    direct_payload = next(
        item for item in owned_instances.json()["instances"] if item["instance_id"] == direct.json()["instance_id"]
    )
    assert direct_payload["can_share"] is True

    used = await integration.client.post(
        f"/api/market/listings/{listing_id}/use",
        headers=integration.member,
    )
    assert used.status_code == 200, used.text
    instance_id = used.json()["instance_id"]
    repeated = await integration.client.post(
        f"/api/market/listings/{listing_id}/use",
        headers=integration.member,
    )
    assert repeated.json()["instance_id"] == instance_id

    renamed = await integration.client.post(
        "/api/market/listings",
        headers=integration.superadmin,
        json={
            "source_slug": source["slug"],
            "asset_type": "bot",
            "title": "研究记录整理 Bot（新版说明）",
            "description": "持续整理新增材料，整理结果需要人工确认。",
            "read_scope": {"access_level": "global"},
        },
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["listing"]["version"] == 1
    after_rename = await integration.client.post(
        f"/api/market/listings/{listing_id}/use",
        headers=integration.member,
    )
    assert after_rename.status_code == 200, after_rename.text
    assert after_rename.json()["instance_id"] == instance_id

    clone_slug = ""
    async with integration.db() as db:
        listing = await db.get(MarketListing, listing_id)
        revision = await db.scalar(
            select(MarketRevision).where(
                MarketRevision.listing_id == listing_id,
                MarketRevision.version == listing.current_version,
            )
        )
        assert revision is not None
        clones = list((await db.scalars(select(Agent).where(Agent.slug.like("market-%")))).all())
        clone = next(
            item for item in clones if (item.config_json or {}).get("installed_from") == f"market:{revision.id}"
        )
        assert revision.snapshot["config"]["bot"].get("unattended_approved") is None
        assert "notification_defaults" not in revision.snapshot["config"]["bot"]
        assert clone.created_by == "manifest-member"
        assert clone.config_json["installed_from"] == f"market:{revision.id}"
        assert clone.config_json["bot"].get("unattended_approved") is False
        clone_slug = clone.slug

    blocked_delete = await integration.client.delete(
        f"/api/agent/{clone_slug}",
        headers=integration.member,
    )
    assert blocked_delete.status_code == 409
    assert "常驻 Bot 实例" in blocked_delete.json()["detail"]

    instances = await integration.client.get("/api/bots", headers=integration.member)
    assert instances.status_code == 200, instances.text
    created = next(item for item in instances.json()["instances"] if item["instance_id"] == instance_id)
    assert created["visibility"] == "personal"
    assert created["memory_enabled"] is True


async def test_market_requires_selected_audience_and_keeps_legacy_market_retired(integration):
    """指定成员之外不可见，且新市场不重新开放旧市场接口。"""
    async with integration.db() as db:
        member_user = await db.scalar(select(User).where(User.uid == "manifest-member"))
        other_department = Department(name="market-other-department")
        db.add(other_department)
        await db.commit()
        await db.refresh(other_department)
        own_department_id = member_user.department_id
        other_department_id = other_department.id

    share_options = await integration.client.get(
        "/api/market/share-options",
        headers=integration.member,
    )
    assert share_options.status_code == 200, share_options.text
    option_uids = {item["uid"] for item in share_options.json()["users"]}
    assert "manifest-member" in option_uids
    assert all(item["id"] for item in share_options.json()["departments"])
    assert [item["id"] for item in share_options.json()["departments"]] == [own_department_id]
    admin_options = await integration.client.get(
        "/api/market/share-options",
        headers=integration.admin,
    )
    assert other_department_id in {item["id"] for item in admin_options.json()["departments"]}

    source = await _create_agent(
        integration,
        integration.member,
        "market-private-source",
        description="只与指定同事讨论。",
        config={"context": {}},
    )
    forbidden = await integration.client.post(
        "/api/market/listings",
        headers=integration.member,
        json={
            "source_slug": source["slug"],
            "asset_type": "agent",
            "title": "越权公开",
            "description": "普通用户不能直接向整个工作区分享。",
            "read_scope": {"access_level": "global"},
        },
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["code"] == "market_forbidden"
    published = await integration.client.post(
        "/api/market/listings",
        headers=integration.member,
        json={
            "source_slug": source["slug"],
            "asset_type": "agent",
            "title": "指定同事作品",
            "description": "仅一名同事可见。",
            "read_scope": {
                "access_level": "user",
                "user_uids": ["manifest-member"],
            },
        },
    )
    assert published.status_code == 200, published.text
    listing_id = published.json()["listing"]["id"]
    hidden = await integration.client.get(f"/api/market/listings/{listing_id}", headers=integration.admin)
    assert hidden.status_code == 404
    shared = await integration.client.post(
        "/api/market/listings",
        headers=integration.member,
        json={
            "source_slug": source["slug"],
            "asset_type": "agent",
            "title": "指定同事作品",
            "description": "仅一名同事可见。",
            "read_scope": {
                "access_level": "user",
                "user_uids": ["manifest-admin"],
            },
        },
    )
    assert shared.status_code == 200, shared.text
    visible = await integration.client.get(f"/api/market/listings/{listing_id}", headers=integration.admin)
    assert visible.status_code == 200, visible.text
    retired = await integration.client.get("/api/agent/market", headers=integration.member)
    assert retired.status_code == 410
    assert retired.json()["error"] == "agent_market_retired"


async def test_official_template_is_projected_once_and_versions_definition_changes(integration):
    """显式模板只投影为一份官方作品，收敛只在定义变化时追加版本。"""
    declaration = {
        **_bot_declaration(approved=False),
        "template": {"is_template": True, "version": "1.0.0"},
    }
    created = await integration.client.post(
        "/api/agent",
        headers=integration.admin,
        json={
            "name": "官方研究整理",
            "slug": "market-official-template",
            "description": "整理研究记录。",
            "config_json": {"context": {"system_prompt": "第一版职责"}, "bot": declaration},
            "share_config": {
                "version": 2,
                "read_scope": {"access_level": "global"},
                "manage_scope": None,
            },
        },
    )
    assert created.status_code == 200, created.text
    blocked_publish = await integration.client.post(
        "/api/market/listings",
        headers=integration.admin,
        json={
            "source_slug": "market-official-template",
            "asset_type": "bot",
            "title": "不可重复发布",
            "description": "显式模板只能由官方同步投影。",
            "read_scope": {"access_level": "global"},
        },
    )
    assert blocked_publish.status_code == 404
    assert blocked_publish.json()["code"] == "market_source_not_found"

    async with integration.db() as db:
        await sync_official_templates(db)
        await sync_official_templates(db)

    before_update = await integration.client.get(
        "/api/market/listings",
        headers=integration.member,
        params={"asset_type": "bot"},
    )
    listing_id = next(item["id"] for item in before_update.json()["listings"] if item["title"] == "官方研究整理")
    first_use = await integration.client.post(
        f"/api/market/listings/{listing_id}/use",
        headers=integration.member,
    )
    assert first_use.status_code == 200, first_use.text
    first_instance = await integration.client.get(
        f"/api/bots/{first_use.json()['instance_id']}",
        headers=integration.member,
    )
    first_slug = first_instance.json()["bot_slug"]
    assert first_slug.startswith("market-")

    updated = await integration.client.put(
        "/api/agent/market-official-template",
        headers=integration.admin,
        json={"config_json": {"context": {"system_prompt": "第二版职责"}}},
    )
    assert updated.status_code == 200, updated.text

    directory = await integration.client.get(
        "/api/market/listings",
        headers=integration.member,
        params={"asset_type": "bot"},
    )
    assert directory.status_code == 200, directory.text
    official = [item for item in directory.json()["listings"] if item["asset_type"] == "bot" and item["official"]]
    assert len([item for item in official if item["title"] == "官方研究整理"]) == 1
    assert official[0]["version"] == 2
    second_use = await integration.client.post(
        f"/api/market/listings/{official[0]['id']}/use",
        headers=integration.member,
    )
    assert second_use.status_code == 200, second_use.text
    assert second_use.json()["instance_id"] != first_use.json()["instance_id"]
    second_instance = await integration.client.get(
        f"/api/bots/{second_use.json()['instance_id']}",
        headers=integration.member,
    )
    second_slug = second_instance.json()["bot_slug"]
    async with integration.db() as db:
        first_copy = await db.scalar(select(Agent).where(Agent.slug == first_slug))
        second_copy = await db.scalar(select(Agent).where(Agent.slug == second_slug))
        assert first_copy.config_json["context"]["system_prompt"] == "第一版职责"
        assert second_copy.config_json["context"]["system_prompt"] == "第二版职责"
    blocked_delete = await integration.client.delete(
        "/api/agent/market-official-template",
        headers=integration.admin,
    )
    assert blocked_delete.status_code == 409
    assert "官方市场作品" in blocked_delete.json()["detail"]
    blocked_unpublish = await integration.client.post(
        f"/api/market/listings/{official[0]['id']}/unpublish",
        headers=integration.admin,
    )
    assert blocked_unpublish.status_code == 403
    assert blocked_unpublish.json()["code"] == "market_forbidden"


async def test_official_template_revocation_unpublishes_listing_and_unblocks_delete(integration):
    """模板撤销后官方作品停止分享，来源不再被市场引用而无法删除。"""
    declaration = {
        **_bot_declaration(approved=False),
        "template": {"is_template": True, "version": "1.0.0"},
    }
    created = await integration.client.post(
        "/api/agent",
        headers=integration.admin,
        json={
            "name": "可撤销官方模板",
            "slug": "market-revoked-template",
            "description": "用于验证目录同步收敛。",
            "config_json": {"context": {}, "bot": declaration},
            "share_config": {
                "version": 2,
                "read_scope": {"access_level": "global"},
                "manage_scope": None,
            },
        },
    )
    assert created.status_code == 200, created.text
    before = await integration.client.get(
        "/api/market/listings",
        headers=integration.member,
        params={"asset_type": "bot"},
    )
    assert any(item["title"] == "可撤销官方模板" for item in before.json()["listings"])

    revoked_declaration = {key: value for key, value in declaration.items() if key != "template"}
    revoked = await integration.client.put(
        "/api/agent/market-revoked-template",
        headers=integration.admin,
        json={"config_json": {"bot": revoked_declaration}},
    )
    assert revoked.status_code == 200, revoked.text
    after = await integration.client.get(
        "/api/market/listings",
        headers=integration.member,
        params={"asset_type": "bot"},
    )
    assert all(item["title"] != "可撤销官方模板" for item in after.json()["listings"])
    deleted = await integration.client.delete(
        "/api/agent/market-revoked-template",
        headers=integration.admin,
    )
    assert deleted.status_code == 200, deleted.text


async def test_revoked_official_template_can_be_reshared_as_personal_listing(integration):
    """撤销模板后作者可接管停用行，恢复为可管理的个人分享。"""
    declaration = {
        **_bot_declaration(approved=False),
        "template": {"is_template": True, "version": "1.0.0"},
    }
    created = await integration.client.post(
        "/api/agent",
        headers=integration.admin,
        json={
            "name": "可接管模板",
            "slug": "market-takeover-template",
            "description": "撤销模板后由作者重新分享。",
            "config_json": {"context": {}, "bot": declaration},
            "share_config": {
                "version": 2,
                "read_scope": {"access_level": "global"},
                "manage_scope": None,
            },
        },
    )
    assert created.status_code == 200, created.text
    before = await integration.client.get(
        "/api/market/listings",
        headers=integration.member,
        params={"asset_type": "bot"},
    )
    listing_id = next(item["id"] for item in before.json()["listings"] if item["title"] == "可接管模板")

    revoked_declaration = {key: value for key, value in declaration.items() if key != "template"}
    revoked = await integration.client.put(
        "/api/agent/market-takeover-template",
        headers=integration.admin,
        json={"config_json": {"bot": revoked_declaration}},
    )
    assert revoked.status_code == 200, revoked.text

    reshared = await integration.client.post(
        "/api/market/listings",
        headers=integration.admin,
        json={
            "source_slug": "market-takeover-template",
            "asset_type": "bot",
            "title": "重新个人分享",
            "description": "作者接管原官方行继续分享。",
            "read_scope": {"access_level": "global"},
        },
    )
    assert reshared.status_code == 200, reshared.text
    listing = reshared.json()["listing"]
    assert listing["id"] == listing_id
    assert listing["official"] is False
    assert listing["status"] == "active"
    assert listing["can_manage"] is True
    assert listing["source_slug"] == "market-takeover-template"
    assert listing["version"] == 2

    unpublished = await integration.client.post(
        f"/api/market/listings/{listing_id}/unpublish",
        headers=integration.admin,
    )
    assert unpublished.status_code == 200, unpublished.text


async def test_personal_listing_converts_to_official_when_source_becomes_template(integration):
    """个人 Bot 分享的来源升为显式模板时，同一作品收敛为官方且不再由作者管理。"""
    declaration = _bot_declaration(approved=False)
    created = await integration.client.post(
        "/api/agent",
        headers=integration.admin,
        json={
            "name": "来源升为模板",
            "slug": "market-promoted-template",
            "description": "从个人分享收敛为官方作品。",
            "config_json": {"context": {}, "bot": declaration},
            "share_config": {
                "version": 2,
                "read_scope": {"access_level": "global"},
                "manage_scope": None,
            },
        },
    )
    assert created.status_code == 200, created.text
    published = await integration.client.post(
        "/api/market/listings",
        headers=integration.admin,
        json={
            "source_slug": "market-promoted-template",
            "asset_type": "bot",
            "title": "个人 Bot 分享",
            "description": "升级为官方作品后作者不再单独管理。",
            "read_scope": {"access_level": "global"},
        },
    )
    assert published.status_code == 200, published.text
    listing_id = published.json()["listing"]["id"]
    assert published.json()["listing"]["official"] is False

    promoted = await integration.client.put(
        "/api/agent/market-promoted-template",
        headers=integration.admin,
        json={
            "config_json": {
                "bot": {
                    **declaration,
                    "template": {"is_template": True, "version": "1.0.0"},
                }
            }
        },
    )
    assert promoted.status_code == 200, promoted.text

    detail = await integration.client.get(
        f"/api/market/listings/{listing_id}",
        headers=integration.admin,
    )
    assert detail.status_code == 200, detail.text
    listing = detail.json()["listing"]
    assert listing["id"] == listing_id
    assert listing["official"] is True
    assert listing["can_manage"] is False
    assert listing["version"] == 2
    blocked_unpublish = await integration.client.post(
        f"/api/market/listings/{listing_id}/unpublish",
        headers=integration.admin,
    )
    assert blocked_unpublish.status_code == 403


async def test_official_template_with_missing_backend_is_deactivated_without_blocking(integration, monkeypatch):
    """遗留模板引用已移除后端时，同步跳过并收敛作品，不阻断启动流程。"""
    declaration = {
        **_bot_declaration(approved=False),
        "template": {"is_template": True, "version": "1.0.0"},
    }
    created = await integration.client.post(
        "/api/agent",
        headers=integration.admin,
        json={
            "name": "遗留后端模板",
            "slug": "market-missing-backend-template",
            "description": "验证移除后端的目录收敛。",
            "config_json": {"context": {}, "bot": declaration},
            "share_config": {
                "version": 2,
                "read_scope": {"access_level": "global"},
                "manage_scope": None,
            },
        },
    )
    assert created.status_code == 200, created.text

    def missing_backend(backend_id: str):
        raise AgentBackendNotFoundError(f"智能体后端 {backend_id} 不存在")

    monkeypatch.setattr(market_service, "get_agent_backend", missing_backend)
    async with integration.db() as db:
        await sync_official_templates(db)
    directory = await integration.client.get(
        "/api/market/listings",
        headers=integration.member,
        params={"asset_type": "bot"},
    )
    assert all(item["title"] != "遗留后端模板" for item in directory.json()["listings"])


async def test_builtin_presets_are_projected_and_used_without_cloning(integration):
    """首装后的官方预置可被发现并直接形成实例，不再复制内置角色或丢失自动化入口。"""
    directory = await integration.client.get(
        "/api/market/listings",
        headers=integration.member,
        params={"asset_type": "bot"},
    )
    assert directory.status_code == 200, directory.text
    official = {
        item["title"]: item for item in directory.json()["listings"] if item["official"] and item["asset_type"] == "bot"
    }
    weekly = official["个人周报"]
    alert = official["科研链预警判定"]
    assert weekly["automation_state"] == ""
    assert alert["automation_state"] == "approved"
    blocked_publish = await integration.client.post(
        "/api/market/listings",
        headers=integration.superadmin,
        json={
            "source_slug": "plane-weekly-report",
            "asset_type": "bot",
            "title": "不可重复发布",
            "description": "预置只能由官方同步投影。",
            "read_scope": {"access_level": "global"},
        },
    )
    assert blocked_publish.status_code == 404
    assert blocked_publish.json()["code"] == "market_source_not_found"

    weekly_use = await integration.client.post(
        f"/api/market/listings/{weekly['id']}/use",
        headers=integration.member,
    )
    assert weekly_use.status_code == 200, weekly_use.text
    weekly_instance = await integration.client.get(
        f"/api/bots/{weekly_use.json()['instance_id']}",
        headers=integration.member,
    )
    assert weekly_instance.status_code == 200, weekly_instance.text
    weekly_payload = weekly_instance.json()
    assert weekly_payload["bot_slug"] == "plane-weekly-report"
    assert weekly_payload["approval_mode"] == "default"
    assert "research.weekly_report" in weekly_payload["bot"]["capabilities"]["roles"]
    assert weekly_payload["can_share"] is False

    alert_use = await integration.client.post(
        f"/api/market/listings/{alert['id']}/use",
        headers=integration.member,
    )
    assert alert_use.status_code == 200, alert_use.text
    alert_instance = await integration.client.get(
        f"/api/bots/{alert_use.json()['instance_id']}",
        headers=integration.member,
    )
    assert alert_instance.status_code == 200, alert_instance.text
    assert alert_instance.json()["status"] == "ACTIVE"
    assert alert_instance.json()["automation_state"] == "approved"

    async with integration.db() as db:
        clones = list((await db.scalars(select(Agent).where(Agent.slug.like("market-%")))).all())
        for listing in (weekly, alert):
            listing_row = await db.get(MarketListing, listing["id"])
            assert listing_row is not None
            revision = await db.scalar(
                select(MarketRevision).where(
                    MarketRevision.listing_id == listing_row.id,
                    MarketRevision.version == listing_row.current_version,
                )
            )
            assert revision is not None
            assert all((agent.config_json or {}).get("installed_from") != f"market:{revision.id}" for agent in clones)


async def test_market_rejects_invalid_scope_before_persisting_listing(integration):
    """非法分享范围返回稳定 422，不泄漏权限规范化异常为 500。"""
    source = await _create_agent(
        integration,
        integration.member,
        "market-invalid-scope-source",
        description="验证范围解析。",
        config={"context": {}},
    )
    response = await integration.client.post(
        "/api/market/listings",
        headers=integration.member,
        json={
            "source_slug": source["slug"],
            "asset_type": "agent",
            "title": "非法范围",
            "description": "部门列表格式错误。",
            "read_scope": {"access_level": "department", "department_ids": ["not-an-id"]},
        },
    )
    assert response.status_code == 422
    assert response.json()["code"] == "market_invalid_request"


async def test_use_rechecks_private_resource_access_before_creating_a_copy(integration):
    """分享只保存资源引用；使用者无权访问时，源码定义的复制必须失败。"""
    async with integration.db() as db:
        db.add(
            KnowledgeBase(
                kb_id="market-private-kb",
                name="只供作者使用的研究库",
                kb_type="milvus",
                share_config={
                    "version": 2,
                    "read_scope": {
                        "access_level": "user",
                        "department_ids": [],
                        "user_uids": ["manifest-admin"],
                    },
                    "manage_scope": None,
                },
                created_by="manifest-admin",
            )
        )
        await db.commit()
    source = await _create_agent(
        integration,
        integration.admin,
        "market-private-resource-source",
        description="使用作者私有知识库。",
        config={"context": {"knowledges": ["market-private-kb"]}},
    )
    published = await integration.client.post(
        "/api/market/listings",
        headers=integration.admin,
        json={
            "source_slug": source["slug"],
            "asset_type": "agent",
            "title": "私有资料助手",
            "description": "作者有权使用资料，但同事没有。",
            "read_scope": {"access_level": "global"},
        },
    )
    assert published.status_code == 200, published.text
    used = await integration.client.post(
        f"/api/market/listings/{published.json()['listing']['id']}/use",
        headers=integration.member,
    )
    assert used.status_code == 409
    assert used.json()["code"] == "market_requirements_unavailable"
    async with integration.db() as db:
        created = await db.scalar(
            select(Agent.id).where(
                Agent.created_by == "manifest-member",
                Agent.slug.like("market-%"),
            )
        )
        assert created is None

    official_declaration = {
        **_bot_declaration(approved=False),
        "surfaces": ["dispatch"],
        "template": {"is_template": True, "version": "1.0.0"},
    }
    official_declaration.pop("automation_defaults", None)
    official_source = await _create_agent(
        integration,
        integration.admin,
        "market-official-private-resource-source",
        description="官方模板同样需要校验当前用户资源权限。",
        config={
            "context": {"knowledges": ["market-private-kb"]},
            "bot": official_declaration,
        },
        share_config={
            "version": 2,
            "read_scope": {"access_level": "global"},
            "manage_scope": None,
        },
    )
    directory = await integration.client.get(
        "/api/market/listings",
        headers=integration.member,
        params={"asset_type": "bot"},
    )
    official_listing = next(
        item for item in directory.json()["listings"] if item["official"] and item["title"] == official_source["name"]
    )
    official_used = await integration.client.post(
        f"/api/market/listings/{official_listing['id']}/use",
        headers=integration.member,
    )
    assert official_used.status_code == 409
    assert official_used.json()["code"] == "market_requirements_unavailable"


async def test_market_rejects_private_models_and_strips_schedule_from_snapshots(
    integration,
    monkeypatch,
):
    """个人模型不能进入快照，定时入口与内部批准不会随作品复制。"""
    monkeypatch.setattr(
        model_cache,
        "get_model_info",
        lambda _model: SimpleNamespace(model_type="chat", owner_uid="manifest-admin"),
    )
    private_source = await _create_agent(
        integration,
        integration.admin,
        "market-private-model-source",
        description="使用个人模型。",
        config={"context": {"model": "u-market-private"}},
    )
    rejected = await integration.client.post(
        "/api/market/listings",
        headers=integration.admin,
        json={
            "source_slug": private_source["slug"],
            "asset_type": "agent",
            "title": "个人模型作品",
            "description": "不应被分享。",
            "read_scope": {"access_level": "user", "user_uids": ["manifest-admin"]},
        },
    )
    assert rejected.status_code == 422
    assert rejected.json()["code"] == "market_private_model"

    manifest = {
        "schema": "synlora-agent-manifest.v1",
        "surfaces": ["schedule"],
        "task": {"requires_tools": ["research.read"]},
        "schedule": {"default": {"every": "daily", "at": "09:00", "timezone": "Asia/Shanghai"}},
    }
    scheduled = await integration.client.post(
        "/api/agent",
        headers=integration.superadmin,
        json={
            "name": "定时作品来源",
            "slug": "market-scheduled-source",
            "description": "验证定时入口不进入市场快照。",
            "backend_id": "ChatbotAgent",
            "config_json": {"manifest": manifest},
            "share_config": {
                "version": 2,
                "read_scope": {"access_level": "user", "user_uids": ["manifest-superadmin"]},
            },
        },
    )
    assert scheduled.status_code == 200, scheduled.text
    published = await integration.client.post(
        "/api/market/listings",
        headers=integration.superadmin,
        json={
            "source_slug": "market-scheduled-source",
            "asset_type": "agent",
            "title": "定时作品",
            "description": "只分享可复用的对话定义。",
            "read_scope": {"access_level": "user", "user_uids": ["manifest-superadmin"]},
        },
    )
    assert published.status_code == 200, published.text
    async with integration.db() as db:
        listing = await db.get(MarketListing, published.json()["listing"]["id"])
        revision = await db.scalar(
            select(MarketRevision).where(
                MarketRevision.listing_id == listing.id,
                MarketRevision.version == listing.current_version,
            )
        )
        persisted_manifest = revision.snapshot["config"]["manifest"]
        assert "schedule" not in persisted_manifest
        assert "task" not in persisted_manifest
        assert "schedule" not in persisted_manifest["surfaces"]
