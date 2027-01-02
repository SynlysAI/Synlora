"""策略迁移的真实 HTTP 边界：固定种类与四处看看开关不再新建，记忆维护计划不出现在业务自动化。"""

# ruff: noqa: F811

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from test_plane_agent_manifest_api import WORKSPACE, integration  # noqa: F401
from yuxi.repositories.bot_repository import BotRepository
from yuxi.storage.postgres.models_business import BotAutomation, BotInstance, User
from yuxi.utils.datetime_utils import utc_now_naive

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


@pytest.fixture(scope="session", autouse=True)
def ensure_live_api_schema():
    """本文件使用 Agent 清单 API 的隔离 Schema。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_knowledge_resources():
    """本文件不创建知识库资源。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_sandboxes():
    """本文件不创建运行沙盒。"""


@pytest.fixture
async def strategy(integration):
    """一个已接入工作区、开启记忆维护并已有维护计划的个人实例。"""
    instance_id = str(uuid.uuid4())
    plan_id = str(uuid.uuid4())
    async with integration.db() as db:
        member = await db.scalar(select(User).where(User.uid == "manifest-member"))
        db.add(
            BotInstance(
                id=instance_id,
                bot_slug="plane-topic-patrol",
                manifest_revision="rev",
                manifest_snapshot={},
                visibility="personal",
                scope_key=f"user:{member.uid}:{instance_id}",
                owner_uid=str(member.uid),
                plane_workspace_id=WORKSPACE,
                plane_workspace_key=WORKSPACE,
                plane_workspace_slug="lab",
                plane_ask_scope="",
                approval_mode="always_trust",
                status="ACTIVE",
                memory_enabled=True,
                memory_upkeep_enabled=True,
                creation_request_id=f"create-{uuid.uuid4().hex}",
                creation_intent_hash="intent",
            )
        )
        await db.flush()
        now = utc_now_naive()
        db.add(
            BotAutomation(
                id=plan_id,
                instance_id=instance_id,
                kind="MEMORY_UPKEEP",
                schedule={"every": "daily", "at": "03:00", "timezone": "Asia/Shanghai"},
                params={},
                events=[],
                enabled=True,
                revision=1,
                creation_request_id=f"plan-{uuid.uuid4().hex}",
                created_at=now,
                updated_at=now,
            )
        )
        await db.commit()
    try:
        yield SimpleNamespace(
            client=integration.client,
            member=integration.member,
            instance_id=instance_id,
            plan_id=plan_id,
        )
    finally:
        async with integration.db() as db:
            instance = await BotRepository(db).get_instance(instance_id)
            if instance is not None:
                await db.delete(instance)
            await db.commit()


async def test_retired_kinds_and_look_around_toggle_are_rejected(strategy):
    """固定种类与四处看看开关在真实 HTTP 入口被拒绝。"""
    for kind in ("LOOK_AROUND", "MEMORY_UPKEEP"):
        created = await strategy.client.post(
            f"/api/bots/{strategy.instance_id}/automations",
            headers=strategy.member,
            json={
                "request_id": f"retired-{uuid.uuid4().hex[:16]}",
                "kind": kind,
                "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
            },
        )
        assert created.status_code == 422, created.text
        assert created.json()["code"] == "bot_automation_kind_retired"

    patched = await strategy.client.patch(
        f"/api/bots/{strategy.instance_id}",
        headers=strategy.member,
        json={"request_id": f"look-{uuid.uuid4().hex[:16]}", "look_around_enabled": True},
    )
    assert patched.status_code == 422, patched.text
    assert patched.json()["code"] == "bot_setting_retired"


async def test_automation_write_rejects_unresolved_plane_delivery(strategy):
    """自动化写入口不能持久化客户端自报的项目文件引用。"""
    target = {
        "provider": "plane",
        "kind": "periodic_report",
        "object_id": str(uuid.uuid4()),
        "version": "report-v1",
    }
    created = await strategy.client.post(
        f"/api/bots/{strategy.instance_id}/automations",
        headers=strategy.member,
        json={
            "request_id": f"forged-{uuid.uuid4().hex[:16]}",
            "kind": "SCHEDULE",
            "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
            "collaboration": {
                "intent": "伪造交付",
                "target": target,
                "delivery": {
                    "provider": "plane",
                    "kind": "PROJECT_FILE",
                    "object_id": "forged-file",
                    "version": "commit-1",
                },
                "unattended": True,
            },
        },
    )
    assert created.status_code == 409, created.text
    assert created.json()["code"] == "bot_collaboration_delivery_unverified"


async def test_memory_maintenance_plan_is_hidden_and_read_only(strategy, integration):
    """维护计划不出现在业务自动化列表，自动化接口不能修改、删除或立即运行它。"""
    listed = await strategy.client.get(
        f"/api/bots/{strategy.instance_id}/automations",
        headers=strategy.member,
    )
    assert listed.status_code == 200, listed.text
    assert listed.json() == {"automations": []}

    patched = await strategy.client.patch(
        f"/api/bots/{strategy.instance_id}/automations/{strategy.plan_id}",
        headers=strategy.member,
        json={"request_id": f"plan-{uuid.uuid4().hex[:16]}", "enabled": False},
    )
    assert patched.status_code == 422, patched.text
    assert patched.json()["code"] == "bot_automation_kind_retired"

    deleted = await strategy.client.delete(
        f"/api/bots/{strategy.instance_id}/automations/{strategy.plan_id}",
        headers=strategy.member,
    )
    assert deleted.status_code == 422, deleted.text
    assert deleted.json()["code"] == "bot_automation_kind_retired"

    ran = await strategy.client.post(
        f"/api/bots/{strategy.instance_id}/automations/{strategy.plan_id}/run-now",
        headers=strategy.member,
        json={"request_id": f"run-{uuid.uuid4().hex[:16]}"},
    )
    assert ran.status_code == 422, ran.text
    assert ran.json()["code"] == "bot_automation_kind_retired"

    async with integration.db() as db:
        plan = await BotRepository(db).get_automation(strategy.plan_id)
        assert plan is not None and plan.enabled is True
        assert await BotRepository(db).list_items(instance_ids=[strategy.instance_id], limit=50) == []
