"""常驻 Bot 定义修订历史：记录、列表、读取、升级与回滚。"""

from __future__ import annotations

import os
import uuid
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from yuxi.services import bot_service
from yuxi.services.bot_errors import BotError
from yuxi.storage.postgres.models_business import (
    Agent,
    Base as BusinessBase,
    BotDefinitionRevision,
    BotInstance,
    User,
)

pytestmark = pytest.mark.integration


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_sandboxes():
    """本文件只用独立测试数据库，覆盖根 conftest 的在线沙箱清理。"""
    yield


DECLARATION = {
    "schema": "synlora-bot-manifest.v2",
    "purpose": "巡检回看窗口内有事件的研究链。",
    "avatar": {"kind": "builtin", "key": "patrol-owl"},
    "category": "patrol",
    "surfaces": ["dispatch"],
    "capabilities": {
        "roles": ["custom.review"],
        "requires_tools": ["research.read"],
        "result_kind": "findings",
    },
    "unattended_approved": True,
    "memory": {"enabled": False},
}


@pytest_asyncio.fixture
async def env():
    """真实数据库里的一个用户与一个带 Bot 声明的自建智能体。"""
    engine = create_async_engine(os.environ["POSTGRES_URL"], poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: BusinessBase.metadata.create_all(sync_conn, checkfirst=True))
    uid = f"def-user-{uuid.uuid4().hex[:12]}"
    slug = f"def-agent-{uuid.uuid4().hex[:8]}"

    async with factory() as db:
        user = User(username=uid, uid=uid, password_hash="test", role="user")
        db.add(user)
        await db.flush()
        db.add(
            Agent(
                slug=slug,
                backend_id="ChatbotAgent",
                name="版本 Bot",
                description="测试用 Bot",
                config_json={"context": {}, "bot": DECLARATION},
                share_config={
                    "version": 2,
                    "read_scope": {"access_level": "user", "department_ids": [], "user_uids": [uid]},
                    "manage_scope": None,
                },
                is_default=False,
                is_subagent=False,
                created_by=uid,
                updated_by=uid,
            )
        )
        await db.commit()

    try:
        yield SimpleNamespace(factory=factory, uid=uid, slug=slug)
    finally:
        async with factory() as db:
            await db.execute(delete(BotDefinitionRevision).where(BotDefinitionRevision.agent_slug == slug))
            await db.execute(delete(BotInstance).where(BotInstance.owner_uid == uid))
            await db.execute(delete(Agent).where(Agent.created_by == uid))
            await db.execute(delete(User).where(User.uid == uid))
            await db.commit()
        await engine.dispose()


async def _user(db, env) -> User:
    return await db.scalar(select(User).where(User.uid == env.uid))


async def _create_instance(db, env):
    user = await _user(db, env)
    return await bot_service.create_instance(
        db,
        user=user,
        payload={
            "request_id": f"create-{uuid.uuid4().hex[:16]}",
            "bot_slug": env.slug,
            "visibility": "personal",
            "memory_enabled": True,
            "concurrency_limit": 1,
        },
    )


@pytest.mark.asyncio
async def test_definition_revisions_are_recorded_listed_and_readable(env):
    async with env.factory() as db:
        user = await _user(db, env)
        listed = await bot_service.list_definition_revisions(db, user=user, bot_slug=env.slug)
        first_revision = listed["latest_revision"]
        assert first_revision
        assert listed["revisions"][0]["revision"] == first_revision
        assert listed["revisions"][0]["is_latest"] is True

        instance = await _create_instance(db, env)
        updated = await bot_service.update_bot_definition(
            db,
            user=user,
            instance=instance,
            payload={"request_id": f"def-{uuid.uuid4().hex[:8]}", "purpose": "更新后的职责"},
        )
        assert updated.manifest_revision != first_revision
        assert updated.manifest_snapshot["purpose"] == "更新后的职责"

        after = await bot_service.list_definition_revisions(db, user=user, bot_slug=env.slug)
        revisions = [row["revision"] for row in after["revisions"]]
        assert revisions == [updated.manifest_revision, first_revision]
        assert after["latest_revision"] == updated.manifest_revision
        assert after["revisions"][0]["is_latest"] is True
        assert after["revisions"][1]["is_latest"] is False

        old = await bot_service.get_definition_revision(db, user=user, bot_slug=env.slug, revision=first_revision)
        assert old["revision"]["declaration"]["purpose"] == DECLARATION["purpose"]
        assert old["revision"]["is_latest"] is False

        with pytest.raises(BotError) as missing:
            await bot_service.get_definition_revision(db, user=user, bot_slug=env.slug, revision="f" * 64)
        assert missing.value.code == "bot_definition_revision_not_found"


@pytest.mark.asyncio
async def test_instance_upgrade_rollback_and_pinned_flag(env):
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        first_revision = instance.manifest_revision
        updated = await bot_service.update_bot_definition(
            db,
            user=user,
            instance=instance,
            payload={"request_id": f"def-{uuid.uuid4().hex[:8]}", "purpose": "第二版职责"},
        )
        second_revision = updated.manifest_revision
        assert second_revision != first_revision

        detail = await bot_service.serialize_instance_detail(db, updated, user=user)
        assert detail["latest_manifest_revision"] == second_revision
        assert detail["definition_pinned"] is False
        instance_revision = updated.revision

        rolled = await bot_service.upgrade_instance_definition(
            db,
            user=user,
            instance=updated,
            payload={
                "request_id": "def-set-1",
                "revision": instance_revision,
                "target_revision": first_revision,
            },
        )
        assert rolled.manifest_revision == first_revision
        assert rolled.manifest_snapshot["purpose"] == DECLARATION["purpose"]
        assert rolled.revision == instance_revision + 1
        rolled_detail = await bot_service.serialize_instance_detail(db, rolled, user=user)
        assert rolled_detail["latest_manifest_revision"] == second_revision
        assert rolled_detail["definition_pinned"] is True

        replay = await bot_service.upgrade_instance_definition(
            db,
            user=user,
            instance=rolled,
            payload={
                "request_id": "def-set-1",
                "revision": instance_revision,
                "target_revision": first_revision,
            },
        )
        assert replay.revision == rolled.revision

        with pytest.raises(BotError) as stale:
            await bot_service.upgrade_instance_definition(
                db,
                user=user,
                instance=rolled,
                payload={
                    "request_id": "def-set-2",
                    "revision": instance_revision,
                    "target_revision": second_revision,
                },
            )
        assert stale.value.code == "bot_revision_conflict"

        with pytest.raises(BotError) as missing:
            await bot_service.upgrade_instance_definition(
                db,
                user=user,
                instance=rolled,
                payload={
                    "request_id": "def-set-3",
                    "revision": rolled.revision,
                    "target_revision": "f" * 64,
                },
            )
        assert missing.value.code == "bot_definition_revision_not_found"

        upgraded = await bot_service.upgrade_instance_definition(
            db,
            user=user,
            instance=rolled,
            payload={
                "request_id": "def-set-4",
                "revision": rolled.revision,
                "target_revision": second_revision,
            },
        )
        assert upgraded.manifest_revision == second_revision
        assert upgraded.manifest_snapshot["purpose"] == "第二版职责"
