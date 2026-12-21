"""智能体市场：能力摘要、申请上架、审核、安装与列表过滤。"""

from __future__ import annotations

from sqlalchemy import func, select

from test_plane_agent_manifest_api import integration  # noqa: F401  pytest fixture
from yuxi.storage.postgres.models_business import OperationLog

MEMBER_UID = "manifest-member"


async def _json(response):
    """读 JSON 并断言 2xx，失败时把响应体带进断言信息。"""
    body = response.json()
    assert 200 <= response.status_code < 300, (response.status_code, body)
    return body


async def _create(client, headers, slug, *, name=None, public=False, market=None):
    """建一个自建主智能体；market 直接写进 config_json。"""
    config = {"context": {"tools": [], "skills": [], "subagents": []}}
    if market:
        config["market"] = market
    payload = {"name": name or slug, "slug": slug, "config_json": config}
    if public:
        payload["share_config"] = {"version": 2, "read_scope": {"access_level": "global"}}
    response = await client.post("/api/agent", headers=headers, json=payload)
    assert response.status_code == 200, response.text
    return response.json()["agent"]


async def _market(client, headers, **params):
    response = await client.get("/api/agent/market", headers=headers, params=params or None)
    return (await _json(response))["items"]


async def test_directory_carries_capability_summary_and_market(integration):
    """目录每条带 capability_summary 与 market；默认未上架；缺省选择按后端默认值展开。"""
    item = await _create(integration.client, integration.admin, "cap-probe")
    assert item["market"] == {"status": "private", "category": "general"}
    summary = item["capability_summary"]
    assert summary["tools"] == [] and summary["skills"] == [] and summary["subagents"] == []
    assert [t["slug"] for t in summary["base_tools"]] == ["ls", "read_file", "glob", "grep"]
    # 没有本地工具与技能的主智能体：运行时只拿到 Plane 注入的只读工具，标只读
    assert summary["readonly"] is True
    directory = (await _json(await integration.client.get("/api/agent", headers=integration.admin)))["agents"]
    default = next(a for a in directory if a["slug"] == "default-chatbot")
    default_summary = default["capability_summary"]
    # 默认助手没有保存 tools / subagents：按 ChatBotContext 默认（"all" / ["general-purpose"]）展开
    assert default_summary["tools"] and all({"slug", "name", "tags"} <= set(t) for t in default_summary["tools"])
    assert [s["slug"] for s in default_summary["subagents"]] == ["general-purpose"]
    assert default_summary["subagents"][0]["description"]


async def test_market_rejects_user_written_status(integration):
    """普通用户通过 PUT 直接写 status=published 被拒绝；改分类可以，状态保持 private。"""
    await _create(integration.client, integration.member, "forged-publish")
    forged = await integration.client.put(
        "/api/agent/forged-publish",
        headers=integration.member,
        json={"config_json": {"market": {"status": "published", "category": "research"}}},
    )
    assert forged.status_code == 422, forged.text
    assert all(item["slug"] != "forged-publish" for item in await _market(integration.client, integration.member))
    recat = await integration.client.put(
        "/api/agent/forged-publish",
        headers=integration.member,
        json={"config_json": {"market": {"category": "research"}}},
    )
    assert recat.status_code == 200, recat.text
    assert recat.json()["agent"]["market"] == {"status": "private", "category": "research"}


async def test_submit_review_and_listing_flow(integration):
    """申请 → 管理员通过 → 进市场且共享范围变全局；拒绝退回并留原因；每步写 OperationLog。"""
    await _create(integration.client, integration.member, "lit-helper", market={"category": "research"})
    await _create(integration.client, integration.member, "bad-helper")

    # 管理员看不到成员的私有智能体：按不存在处理，不泄漏存在性
    assert (await integration.client.post("/api/agent/lit-helper/market/submit", headers=integration.admin)).status_code == 404
    # 同样 403 的路径用管理员自己建、再让成员去申请
    await _create(integration.client, integration.admin, "admin-owned", public=True)
    assert (await integration.client.post("/api/agent/admin-owned/market/submit", headers=integration.member)).status_code == 403
    assert (await integration.client.post("/api/agent/default-chatbot/market/submit", headers=integration.admin)).status_code == 422
    first = await integration.client.post("/api/agent/lit-helper/market/submit", headers=integration.member)
    assert first.status_code == 200, first.text
    assert first.json()["agent"]["market"]["status"] == "pending"
    assert (await integration.client.post("/api/agent/lit-helper/market/submit", headers=integration.member)).status_code == 409
    assert (await integration.client.post("/api/agent/bad-helper/market/submit", headers=integration.member)).status_code == 200

    assert (await integration.client.get("/api/agent/market/pending", headers=integration.member)).status_code == 403
    pending = (await _json(await integration.client.get("/api/agent/market/pending", headers=integration.admin)))["items"]
    assert {item["slug"] for item in pending} == {"lit-helper", "bad-helper"}
    assert all(item["slug"] != "lit-helper" for item in await _market(integration.client, integration.admin))

    assert (await integration.client.post("/api/agent/lit-helper/market/approve", headers=integration.member)).status_code == 403
    approved = await integration.client.post("/api/agent/lit-helper/market/approve", headers=integration.admin)
    assert approved.status_code == 200, approved.text
    assert approved.json()["agent"]["market"]["status"] == "published"
    assert approved.json()["agent"]["share_config"]["read_scope"]["access_level"] == "global"
    assert (await integration.client.post("/api/agent/lit-helper/market/approve", headers=integration.admin)).status_code == 409

    assert (await integration.client.post("/api/agent/bad-helper/market/reject", headers=integration.admin, json={})).status_code == 422
    refused = await integration.client.post(
        "/api/agent/bad-helper/market/reject", headers=integration.admin, json={"reason": "描述与能力不符"}
    )
    assert refused.status_code == 200, refused.text
    assert refused.json()["agent"]["market"]["status"] == "rejected"
    assert refused.json()["agent"]["config_json"]["market"]["rejection_reason"] == "描述与能力不符"

    market = await _market(integration.client, integration.member)
    slugs = {item["slug"] for item in market}
    assert "lit-helper" in slugs and "bad-helper" not in slugs
    lit = next(item for item in market if item["slug"] == "lit-helper")
    assert lit["category"] == "research" and lit["installs"] == 0 and "capability_summary" in lit
    assert await _market(integration.client, integration.member, category="writing") == []
    assert [i["slug"] for i in await _market(integration.client, integration.member, q="lit")] == ["lit-helper"]

    async with integration.db() as db:
        ops = (await db.execute(select(OperationLog.operation, func.count()).group_by(OperationLog.operation))).all()
    counts = dict(ops)
    assert counts.get("agent.market.submit") == 2
    assert counts.get("agent.market.approve") == 1
    assert counts.get("agent.market.reject") == 1


async def test_install_copies_without_market_or_schedule(integration):
    """安装复制到我名下：私有、无 market、剥掉 schedule 与 task；对未上架的 404；计数按源 slug 聚合。"""
    source = await _create(
        integration.client,
        integration.superadmin,
        "sched-source",
        public=True,
        market={"status": "published", "category": "general"},
    )
    # 源带经平台管理员批准的定时清单（task + schedule）：副本必须一并剥掉，否则清单校验会拒绝
    manifest = {
        "schema": "synlora-agent-manifest.v1",
        "surfaces": ["chat", "schedule"],
        "task": {"roles": [], "requires_tools": ["research.read"], "result_kind": "report"},
        "schedule": {"scope": "workspace", "default": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"}},
    }
    with_manifest = await integration.client.put(
        "/api/agent/sched-source", headers=integration.superadmin, json={"config_json": {"manifest": manifest}}
    )
    assert with_manifest.status_code == 200, with_manifest.text
    assert "schedule" in with_manifest.json()["agent"]["manifest"]["surfaces"]
    await _create(integration.client, integration.member, "not-published")
    assert (await integration.client.post("/api/agent/not-published/install", headers=integration.member)).status_code == 404

    installed = await integration.client.post("/api/agent/sched-source/install", headers=integration.member)
    assert installed.status_code == 200, installed.text
    copy = installed.json()["agent"]
    assert copy["slug"] != "sched-source" and copy["slug"].startswith("sched-source")
    assert copy["created_by"] == MEMBER_UID
    assert copy["market"] == {"status": "private", "category": "general"}
    assert "market" not in copy["config_json"]
    assert copy["config_json"]["installed_from"] == "sched-source"
    assert copy["manifest"]["surfaces"] == ["chat"]
    assert "task" not in copy["config_json"].get("manifest", {}) and "schedule" not in copy["config_json"].get("manifest", {})
    assert copy["share_config"]["read_scope"]["access_level"] == "user"
    assert copy["can_manage"] is True
    second = await integration.client.post("/api/agent/sched-source/install", headers=integration.admin)
    assert second.status_code == 200, second.text
    market = await _market(integration.client, integration.member)
    source_card = next(item for item in market if item["slug"] == "sched-source")
    assert source_card["installs"] == 2
    # member 装过：卡片标已安装并指向副本；admin 是第二次安装者；superadmin（源的创建者）没装过
    assert source_card["installed"] is True and source_card["installed_slug"] == copy["slug"]
    admin_market = await _market(integration.client, integration.admin)
    assert next(item for item in admin_market if item["slug"] == "sched-source")["installed"] is True
    super_market = await _market(integration.client, integration.superadmin)
    assert next(item for item in super_market if item["slug"] == "sched-source")["installed"] is False
    assert all(item["slug"] != copy["slug"] for item in market)


async def test_market_state_cannot_be_forged_or_bypassed(integration):
    """普通用户不能伪造安装来源、不能通过删 market 键或收回共享范围绕过状态机。"""
    await _create(integration.client, integration.member, "guard-probe")
    # 伪造 installed_from：顶层键只读
    forged = await integration.client.put(
        "/api/agent/guard-probe", headers=integration.member, json={"config_json": {"installed_from": "someone-else"}}
    )
    assert forged.status_code == 422, forged.text
    # 未知顶层键一律拒绝
    junk = await integration.client.put(
        "/api/agent/guard-probe", headers=integration.member, json={"config_json": {"whatever": 1}}
    )
    assert junk.status_code == 422, junk.text
    # 申请后删掉 market 键：状态必须保留为 pending，管理员仍能审核
    assert (await integration.client.post("/api/agent/guard-probe/market/submit", headers=integration.member)).status_code == 200
    dropped = await integration.client.put("/api/agent/guard-probe", headers=integration.member, json={"config_json": {"market": None}})
    assert dropped.status_code == 200, dropped.text
    assert dropped.json()["agent"]["market"]["status"] == "pending"
    assert (await integration.client.post("/api/agent/guard-probe/market/approve", headers=integration.admin)).status_code == 200
    # 已上架后 owner 收回共享范围：拒绝；不传 share_config 的普通保存不受影响
    shrink = await integration.client.put(
        "/api/agent/guard-probe",
        headers=integration.member,
        json={"share_config": {"version": 2, "read_scope": {"access_level": "user"}}},
    )
    assert shrink.status_code == 422, shrink.text
    rename = await integration.client.put("/api/agent/guard-probe", headers=integration.member, json={"name": "guard-probe-2"})
    assert rename.status_code == 200, rename.text
    assert "guard-probe" in {item["slug"] for item in await _market(integration.client, integration.member)}


async def test_capability_summary_hides_subagents_invisible_to_viewer(integration):
    """摘要的子智能体按请求者可见范围过滤：member 看不到 admin 私有的子智能体。"""
    # admin 建一个私有子智能体，和一个引用它的主智能体（全局）
    sub = await integration.client.post(
        "/api/agent",
        headers=integration.admin,
        json={
            "name": "admin-private-sub",
            "slug": "admin-private-sub",
            "backend_id": "SubAgentBackend",
            "is_subagent": True,
            "config_json": {"context": {"tools": [], "skills": [], "subagents": []}},
        },
    )
    assert sub.status_code == 200, sub.text
    owner = await integration.client.post(
        "/api/agent",
        headers=integration.admin,
        json={
            "name": "owner-of-private-sub",
            "slug": "owner-of-private-sub",
            "config_json": {"context": {"tools": [], "skills": [], "subagents": ["admin-private-sub", "general-purpose"]}},
            "share_config": {"version": 2, "read_scope": {"access_level": "global"}},
        },
    )
    assert owner.status_code == 200, owner.text
    admin_view = owner.json()["agent"]["capability_summary"]["subagents"]
    assert [item["slug"] for item in admin_view] == ["admin-private-sub", "general-purpose"]
    member_directory = (await _json(await integration.client.get("/api/agent", headers=integration.member)))[
        "agents"
    ]
    member_view = next(a for a in member_directory if a["slug"] == "owner-of-private-sub")["capability_summary"]
    assert [item["slug"] for item in member_view["subagents"]] == ["general-purpose"]
