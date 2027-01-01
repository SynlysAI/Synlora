"""Yuxi Schema 版本事实在真实 PostgreSQL 上的集成测试。"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from yuxi.storage.postgres.models_business import Agent, BotAutomation, BotInstance, BotItem, User
from yuxi.storage.postgres.manager import (
    BOT_AUTOMATION_TABLES,
    BOT_COLLABORATION_TABLES,
    BOT_CONTINUITY_TABLES,
    BOT_DEFINITION_TABLES,
    BOT_LEDGER_TABLES,
    BOT_M5_TABLES,
    BUSINESS_SCHEMA_VERSION,
    KNOWLEDGE_SCHEMA_VERSION,
    MARKET_TABLES,
    PostgresManager,
)
from yuxi.storage.postgres.models_knowledge import KnowledgeBase
from yuxi.utils.datetime_utils import utc_now_naive

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

LEGACY_TASK_TABLE_SQL = """
CREATE TABLE tasks (
    id VARCHAR(32) PRIMARY KEY,
    name VARCHAR(255) NOT NULL,
    type VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL,
    progress DOUBLE PRECISION NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    payload JSONB,
    result JSONB,
    error TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW(),
    started_at TIMESTAMP WITHOUT TIME ZONE,
    completed_at TIMESTAMP WITHOUT TIME ZONE
)
"""


@pytest.fixture(scope="session", autouse=True)
def ensure_live_api_schema():
    """本文件自行创建隔离 Schema，不依赖运行中的 API。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_knowledge_resources():
    """隔离 Schema 测试没有 HTTP 资源需要清理。"""
    yield


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_sandboxes():
    """隔离 Schema 测试没有 Sandbox 资源需要清理。"""
    yield


def _scoped_manager(engine) -> PostgresManager:
    """创建不触碰进程单例的隔离 manager。"""
    manager = object.__new__(PostgresManager)
    PostgresManager.__init__(manager)
    manager.async_engine = engine
    manager._initialized = True
    return manager


async def _create_isolated_manager(prefix: str):
    """创建位于独立 PostgreSQL Schema 的 manager 与清理句柄。"""
    schema = f"{prefix}_{uuid.uuid4().hex[:16]}"
    admin_engine = create_async_engine(os.environ["POSTGRES_URL"], pool_pre_ping=True)
    async with admin_engine.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    scoped_engine = create_async_engine(
        os.environ["POSTGRES_URL"],
        pool_pre_ping=True,
        connect_args={"server_settings": {"search_path": schema}},
    )
    return schema, admin_engine, scoped_engine, _scoped_manager(scoped_engine)


async def _drop_isolated_schema(schema: str, admin_engine, scoped_engine) -> None:
    """释放隔离 Schema 及其 engine。"""
    await scoped_engine.dispose()
    async with admin_engine.begin() as connection:
        await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
    await admin_engine.dispose()


async def test_schema_migration_lock_serializes_real_postgres_sessions() -> None:
    """两个 migrator 竞争同一 advisory lock 时只允许一个进入临界区。"""
    engine = create_async_engine(os.environ["POSTGRES_URL"], pool_pre_ping=True)
    manager = _scoped_manager(engine)
    first_entered = asyncio.Event()
    release_first = asyncio.Event()
    second_entered = asyncio.Event()

    async def first_migrator() -> None:
        async with manager.schema_migration_lock():
            first_entered.set()
            await release_first.wait()

    async def second_migrator() -> None:
        await first_entered.wait()
        async with manager.schema_migration_lock():
            second_entered.set()

    first_task = asyncio.create_task(first_migrator())
    second_task = asyncio.create_task(second_migrator())
    try:
        await asyncio.wait_for(first_entered.wait(), timeout=2)
        await asyncio.sleep(0.1)
        assert second_entered.is_set() is False
        release_first.set()
        await asyncio.wait_for(asyncio.gather(first_task, second_task), timeout=2)
        assert second_entered.is_set() is True
    finally:
        release_first.set()
        for task in (first_task, second_task):
            if not task.done():
                task.cancel()
        await asyncio.gather(first_task, second_task, return_exceptions=True)
        await engine.dispose()


async def test_v072_business_converges_current_schema_idempotently() -> None:
    """v0.7.2 发布结构一次补齐当前字段与约束，重复执行保持幂等。"""
    schema, admin_engine, scoped_engine, manager = await _create_isolated_manager("pytest_task_schema")

    try:
        await manager.create_business_tables()
        async with scoped_engine.begin() as connection:
            # v0.7.2 tag 没有这些字段，不能用当前 ORM 预建它们来证明迁移。
            for column in ("prepared_at", "first_output_at", "first_model_request_at"):
                await connection.execute(text(f"ALTER TABLE agent_runs DROP COLUMN {column}"))
            await connection.execute(text("ALTER TABLE model_providers DROP COLUMN include_user_uid"))
            await connection.execute(text("ALTER TABLE agent_runs ADD COLUMN last_event_id VARCHAR(64)"))
            await connection.execute(text("DROP TABLE scheduled_agent_runs"))
            await connection.execute(text("DROP TABLE scheduled_agent_jobs"))
            await connection.execute(text("DROP TABLE tasks"))
            await connection.execute(text(LEGACY_TASK_TABLE_SQL))
            await connection.execute(
                text(
                    "INSERT INTO tasks (id, name, type, status) "
                    "VALUES ('legacy-running', 'legacy', 'knowledge_parse', 'running')"
                )
            )

        await manager.ensure_business_schema()
        await manager.ensure_business_schema()

        async with scoped_engine.connect() as connection:
            task_columns = set(
                (
                    await connection.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_schema = :schema AND table_name = 'tasks'"
                        ),
                        {"schema": schema},
                    )
                ).scalars()
            )
            run_columns = set(
                (
                    await connection.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_schema = :schema AND table_name = 'agent_runs'"
                        ),
                        {"schema": schema},
                    )
                ).scalars()
            )
            provider_columns = set(
                (
                    await connection.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_schema = :schema AND table_name = 'model_providers'"
                        ),
                        {"schema": schema},
                    )
                ).scalars()
            )
            row = (
                await connection.execute(
                    text("SELECT status, error, handler_version, attempt_count FROM tasks WHERE id = 'legacy-running'")
                )
            ).one()
            scheduled_tables = set(
                (
                    await connection.execute(
                        text(
                            "SELECT table_name FROM information_schema.tables "
                            "WHERE table_schema = :schema "
                            "AND table_name IN ('scheduled_agent_jobs', 'scheduled_agent_runs')"
                        ),
                        {"schema": schema},
                    )
                ).scalars()
            )
            scheduled_columns = {
                (row.table_name, row.column_name)
                for row in (
                    await connection.execute(
                        text(
                            "SELECT table_name, column_name FROM information_schema.columns "
                            "WHERE table_schema = :schema "
                            "AND table_name IN ('scheduled_agent_jobs', 'scheduled_agent_runs')"
                        ),
                        {"schema": schema},
                    )
                )
            }
            scheduled_constraints = {
                row.conname: row.definition
                for row in (
                    await connection.execute(
                        text(
                            """
                            SELECT con.conname, pg_get_constraintdef(con.oid) AS definition
                            FROM pg_constraint AS con
                            JOIN pg_namespace AS ns ON ns.oid = con.connamespace
                            WHERE ns.nspname = :schema
                              AND con.conname IN (
                                  'fk_scheduled_agent_jobs_project_uid',
                                  'uq_scheduled_agent_jobs_uid_creation_request',
                                  'scheduled_agent_runs_job_id_fkey',
                                  'uq_scheduled_agent_runs_job_occurrence',
                                  'uq_scheduled_agent_runs_request',
                                  'uq_scheduled_agent_runs_thread'
                              )
                            """
                        ),
                        {"schema": schema},
                    )
                )
            }
            scheduled_indexes = set(
                (
                    await connection.execute(
                        text(
                            "SELECT indexname FROM pg_indexes "
                            "WHERE schemaname = :schema "
                            "AND tablename IN ('scheduled_agent_jobs', 'scheduled_agent_runs')"
                        ),
                        {"schema": schema},
                    )
                ).scalars()
            )

        assert {
            "handler_version",
            "dedupe_key",
            "attempt_count",
            "worker_id",
            "heartbeat_at",
            "lease_expires_at",
            "timeout_seconds",
        } <= task_columns
        assert {"prepared_at", "first_output_at", "first_model_request_at"} <= run_columns
        assert {"include_user_uid"} <= provider_columns
        assert "last_event_id" not in run_columns
        assert tuple(row) == ("running", None, 0, 0)
        assert scheduled_tables == {"scheduled_agent_jobs", "scheduled_agent_runs"}
        assert {
            ("scheduled_agent_jobs", "creation_request_id"),
            ("scheduled_agent_jobs", "creation_intent_hash"),
            ("scheduled_agent_jobs", "model_spec"),
            ("scheduled_agent_runs", "model_spec"),
        }.issubset(scheduled_columns)
        assert "ON DELETE CASCADE" in scheduled_constraints["fk_scheduled_agent_jobs_project_uid"]
        assert "ON DELETE CASCADE" in scheduled_constraints["scheduled_agent_runs_job_id_fkey"]
        assert (
            "UNIQUE (uid, creation_request_id)" in scheduled_constraints["uq_scheduled_agent_jobs_uid_creation_request"]
        )
        assert {
            "uq_scheduled_agent_runs_job_occurrence",
            "uq_scheduled_agent_runs_request",
            "uq_scheduled_agent_runs_thread",
        }.issubset(scheduled_constraints)
        assert {
            "ix_scheduled_agent_jobs_due",
            "ix_scheduled_agent_runs_job_created",
            "ix_scheduled_agent_runs_dispatching",
        }.issubset(scheduled_indexes)
        async with scoped_engine.connect() as connection:
            assert await connection.scalar(text("SELECT to_regclass('plane_account_links') IS NOT NULL"))
    finally:
        await _drop_isolated_schema(schema, admin_engine, scoped_engine)


async def test_release_upgrade_adds_audit_columns_idempotently() -> None:
    """发布版缺失的 Trace 与 Message 审计列由完整升级补齐，且可安全重放。"""
    schema, admin_engine, scoped_engine, manager = await _create_isolated_manager("pytest_audit_schema")
    try:
        await manager.create_business_tables()
        async with scoped_engine.begin() as connection:
            await connection.execute(text("ALTER TABLE agent_runs DROP COLUMN langfuse_trace_id"))
            audit_columns = (
                "operation_id",
                "started_at",
                "finished_at",
                "duration_ms",
                "sequence",
                "execution_status",
                "usage",
            )
            for column in audit_columns:
                await connection.execute(text(f"ALTER TABLE messages DROP COLUMN {column}"))

        await manager.ensure_business_schema()
        async with scoped_engine.begin() as connection:
            await connection.execute(text("DROP INDEX uq_messages_run_role_operation_id"))
            await connection.execute(
                text(
                    "CREATE UNIQUE INDEX uq_messages_run_operation_id "
                    "ON messages(run_id, operation_id) WHERE operation_id IS NOT NULL"
                )
            )
        await manager.ensure_business_schema()

        async with scoped_engine.connect() as connection:
            columns = set(
                (
                    await connection.execute(
                        text(
                            "SELECT table_name, column_name FROM information_schema.columns "
                            "WHERE table_schema = :schema AND table_name IN ('agent_runs', 'messages')"
                        ),
                        {"schema": schema},
                    )
                ).all()
            )
            audit_indexes = {
                name: definition
                for name, definition in (
                    await connection.execute(
                        text(
                            "SELECT indexname, indexdef FROM pg_indexes "
                            "WHERE schemaname = :schema AND tablename = 'messages' "
                            "AND indexname LIKE 'uq_messages_run%operation_id'"
                        ),
                        {"schema": schema},
                    )
                ).all()
            }
        assert ("agent_runs", "langfuse_trace_id") in columns
        assert {("messages", column) for column in audit_columns} <= columns
        assert "uq_messages_run_operation_id" not in audit_indexes
        assert "(run_id, role, operation_id)" in audit_indexes["uq_messages_run_role_operation_id"]
    finally:
        await _drop_isolated_schema(schema, admin_engine, scoped_engine)


async def test_knowledge_v1_to_v2_adds_file_attempt_owner_idempotently() -> None:
    """知识 schema 相邻升级为文件中间态增加 Task attempt fencing。"""
    schema, admin_engine, scoped_engine, manager = await _create_isolated_manager("pytest_knowledge_schema")
    try:
        async with scoped_engine.begin() as connection:
            await connection.execute(
                text(
                    "CREATE TABLE knowledge_files ("
                    "id SERIAL PRIMARY KEY, file_id VARCHAR(64) NOT NULL, status VARCHAR(32), "
                    "error_message TEXT, updated_at TIMESTAMPTZ)"
                )
            )
            await connection.execute(
                text("INSERT INTO knowledge_files (file_id, status) VALUES ('legacy-file', 'parsing')")
            )

        await manager.upgrade_knowledge_schema_v1_to_v2()
        await manager.upgrade_knowledge_schema_v1_to_v2()

        async with scoped_engine.connect() as connection:
            columns = set(
                (
                    await connection.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_schema = :schema AND table_name = 'knowledge_files'"
                        ),
                        {"schema": schema},
                    )
                ).scalars()
            )
            legacy = (
                await connection.execute(
                    text("SELECT status, error_message FROM knowledge_files WHERE file_id = 'legacy-file'")
                )
            ).one()
        assert {"processing_task_id", "processing_owner"} <= columns
        assert tuple(legacy) == (
            "error_parsing",
            "service_interrupted: 旧执行实例中断，处理结果未知，请重试",
        )
        assert KNOWLEDGE_SCHEMA_VERSION == 2
    finally:
        await _drop_isolated_schema(schema, admin_engine, scoped_engine)


async def test_knowledge_timestamp_defaults_match_database_clock_in_non_utc_session() -> None:
    """带时区字段不依赖 PostgreSQL 会话时区解释无时区 UTC。"""
    schema, admin_engine, scoped_engine, manager = await _create_isolated_manager("pytest_knowledge_clock")
    try:
        await manager.create_knowledge_tables()
        session_factory = async_sessionmaker(scoped_engine, expire_on_commit=False)
        async with session_factory.begin() as session:
            await session.execute(text("SET TIME ZONE 'Asia/Shanghai'"))
            database = KnowledgeBase(kb_id="clock-kb", name="clock", kb_type="milvus")
            session.add(database)
            await session.flush()
            database_now = await session.scalar(text("SELECT clock_timestamp()"))

        async with session_factory() as verify_session:
            await verify_session.execute(text("SET TIME ZONE 'UTC'"))
            persisted_at = await verify_session.scalar(
                text("SELECT created_at FROM knowledge_bases WHERE kb_id = 'clock-kb'")
            )

        assert persisted_at.tzinfo is not None
        assert abs((persisted_at - database_now).total_seconds()) < 2
    finally:
        await _drop_isolated_schema(schema, admin_engine, scoped_engine)


async def test_unversioned_knowledge_baseline_adds_timestamp_before_owner_convergence() -> None:
    """未版本化的旧表缺少 updated_at 时仍能收敛中间态。"""
    schema, admin_engine, scoped_engine, manager = await _create_isolated_manager("pytest_knowledge_baseline")
    try:
        await manager.create_knowledge_tables()
        async with scoped_engine.begin() as connection:
            await connection.execute(
                text("INSERT INTO knowledge_bases (kb_id, name, kb_type) VALUES ('legacy-kb', 'legacy', 'milvus')")
            )
            await connection.execute(
                text(
                    "INSERT INTO knowledge_files (file_id, kb_id, filename, status) "
                    "VALUES ('legacy-file', 'legacy-kb', 'legacy.txt', 'indexing')"
                )
            )
            await connection.execute(text("ALTER TABLE knowledge_files DROP COLUMN processing_task_id"))
            await connection.execute(text("ALTER TABLE knowledge_files DROP COLUMN processing_owner"))
            await connection.execute(text("ALTER TABLE knowledge_files DROP COLUMN updated_at"))

        await manager.create_knowledge_tables()
        await manager.ensure_knowledge_schema()

        async with scoped_engine.connect() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT status, error_message, updated_at, processing_task_id, processing_owner "
                        "FROM knowledge_files WHERE file_id = 'legacy-file'"
                    )
                )
            ).one()
        assert row.status == "error_indexing"
        assert row.error_message == "service_interrupted: 旧执行实例中断，处理结果未知，请重试"
        assert row.updated_at is not None
        assert row.processing_task_id is None
        assert row.processing_owner is None
    finally:
        await _drop_isolated_schema(schema, admin_engine, scoped_engine)


async def test_unversioned_baseline_repairs_existing_legacy_task_table() -> None:
    """未版本化数据库的 create_all + ensure 路径必须补齐旧 tasks 表。"""
    schema, admin_engine, scoped_engine, manager = await _create_isolated_manager("pytest_task_baseline")

    try:
        await manager.create_business_tables()
        async with scoped_engine.begin() as connection:
            await connection.execute(text("DROP TABLE tasks"))
            await connection.execute(text(LEGACY_TASK_TABLE_SQL))
            await connection.execute(
                text(
                    "INSERT INTO tasks (id, name, type, status) "
                    "VALUES ('legacy-pending', 'legacy', 'knowledge_parse', 'pending')"
                )
            )

        await manager.ensure_business_schema()

        async with scoped_engine.connect() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT status, error, handler_version, lease_expires_at FROM tasks WHERE id = 'legacy-pending'"
                    )
                )
            ).one()
        assert tuple(row) == ("pending", None, 0, None)
    finally:
        await _drop_isolated_schema(schema, admin_engine, scoped_engine)


async def test_schema_version_is_persisted_and_runtime_validation_fails_closed() -> None:
    """版本表缺失、错误和正确三种状态必须形成精确启动结论。"""
    schema, admin_engine, scoped_engine, manager = await _create_isolated_manager("pytest_schema_version")

    try:
        with pytest.raises(RuntimeError, match="business=missing"):
            await manager.require_current_schema()

        await manager.create_schema_version_table()
        await manager.record_schema_version("business", BUSINESS_SCHEMA_VERSION + 1)
        with pytest.raises(RuntimeError, match=f"business={BUSINESS_SCHEMA_VERSION + 1}"):
            await manager.require_current_schema()

        await manager.record_schema_version("business", BUSINESS_SCHEMA_VERSION)
        with pytest.raises(RuntimeError, match="knowledge=missing"):
            await manager.require_current_schema()

        await manager.record_schema_version("knowledge", KNOWLEDGE_SCHEMA_VERSION)
        await manager.require_current_schema()
        assert await manager.get_schema_versions() == {
            "business": BUSINESS_SCHEMA_VERSION,
            "knowledge": KNOWLEDGE_SCHEMA_VERSION,
        }
    finally:
        await _drop_isolated_schema(schema, admin_engine, scoped_engine)


@pytest.mark.parametrize("column_type", ["json", "jsonb"])
@pytest.mark.parametrize("fail_version_write", [False, True])
async def test_resource_selection_migration_is_atomic_and_does_not_repeat(fail_version_write, column_type):
    """真实 PostgreSQL 保留旧配置语义，版本失败回滚且重试不改新空数组。"""
    schema, admin_engine, engine, manager = await _create_isolated_manager("resource_selection")
    try:
        await manager.create_schema_version_table()
        await manager.record_schema_version("business", 8)
        async with engine.begin() as conn:
            await conn.execute(text(f"CREATE TABLE agents (id integer PRIMARY KEY, config_json {column_type})"))
            await conn.execute(
                text("INSERT INTO agents (id, config_json) VALUES (:id, CAST(:config AS jsonb))"),
                [
                    {"id": index, "config": json.dumps(config)}
                    for index, config in enumerate(
                        [
                            {
                                "context": {
                                    "tools": None,
                                    "knowledges": None,
                                    "skills": None,
                                    "subagents": [],
                                    "mcps": None,
                                    "preload_skills": None,
                                },
                                "extra": 42,
                            },
                            {"context": {"tools": [], "skills": ["fixed"], "subagents": ["fixed"]}},
                            {"context": {}},
                            {"context": {"subagents": None}},
                        ],
                        start=1,
                    )
                ],
            )
            if fail_version_write:
                await conn.execute(
                    text("ALTER TABLE yuxi_schema_migrations ADD CONSTRAINT reject_v9 CHECK (version < 9)")
                )
        if fail_version_write:
            from sqlalchemy.exc import IntegrityError

            with pytest.raises(IntegrityError):
                await manager.upgrade_agent_resource_selection()
            async with engine.connect() as conn:
                old = await conn.scalar(text("SELECT config_json FROM agents WHERE id = 1"))
            assert old["context"]["subagents"] == []
            assert old["context"]["tools"] is None
            assert await manager.get_schema_versions() == {"business": 8}
            return
        await manager.upgrade_agent_resource_selection()
        async with engine.begin() as conn:
            rows = dict((await conn.execute(text("SELECT id, config_json FROM agents"))).all())
            assert rows[1] == {
                "context": {
                    "tools": "all",
                    "knowledges": "all",
                    "skills": "all",
                    "subagents": "all",
                    "mcps": [],
                    "preload_skills": [],
                },
                "extra": 42,
            }
            assert rows[2] == {"context": {"tools": [], "skills": ["fixed"], "subagents": ["fixed"]}}
            assert rows[3] == {"context": {}}
            assert rows[4] == {"context": {"subagents": "all"}}
            await conn.execute(text("""UPDATE agents SET config_json = '{"context":{"subagents":[]}}' WHERE id = 1"""))
        await manager.upgrade_agent_resource_selection()
        async with engine.connect() as conn:
            assert await conn.scalar(text("SELECT config_json FROM agents WHERE id = 1")) == {
                "context": {"subagents": []}
            }
        assert await manager.get_schema_versions() == {"business": 9}
    finally:
        await _drop_isolated_schema(schema, admin_engine, engine)


@pytest.mark.parametrize("initial_version", [None, 9, 10, 11, 12, 13])
async def test_plane_compat_schema_upgrade_is_idempotent(initial_version: int | None) -> None:
    """Plane 兼容层建表在未版本化与 v9~v13 存量库上幂等收敛到 v14。"""
    schema, admin_engine, scoped_engine, manager = await _create_isolated_manager("plane_compat")

    try:
        await manager.create_schema_version_table()
        async with scoped_engine.begin() as connection:
            await connection.execute(text("CREATE TABLE users (id SERIAL PRIMARY KEY)"))
            await connection.execute(text("INSERT INTO users (id) VALUES (1)"))
        if initial_version is not None:
            await manager.record_schema_version("business", initial_version)

        await manager.upgrade_plane_compat_schema()
        async with scoped_engine.connect() as connection:
            assert await connection.scalar(text("SELECT to_regclass('plane_account_links') IS NOT NULL"))
            assert await connection.scalar(text("SELECT to_regclass('plane_rws_runs') IS NOT NULL"))
            assert await connection.scalar(text("SELECT to_regclass('plane_artifact_deliveries') IS NOT NULL"))
            assert (
                await connection.scalar(text("SELECT version FROM yuxi_schema_migrations WHERE domain = 'business'"))
                == 14
            )
        async with scoped_engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO plane_account_links (account_link_id, plane_user_id, synlora_user_id)"
                    " VALUES ('link-1', 'p1', 1)"
                )
            )

        await manager.upgrade_plane_compat_schema()
        async with scoped_engine.connect() as connection:
            assert await connection.scalar(text("SELECT count(*) FROM plane_account_links")) == 1
        assert await manager.get_schema_versions() == {"business": 14}
    finally:
        await _drop_isolated_schema(schema, admin_engine, scoped_engine)


async def test_model_provider_owner_schema_upgrade_from_v14() -> None:
    """v14 存量库补 owner_uid、索引与外键并收敛到当前 business 版本。"""
    schema, admin_engine, scoped_engine, manager = await _create_isolated_manager("model_provider_owner")

    try:
        await manager.create_schema_version_table()
        async with scoped_engine.begin() as connection:
            await connection.execute(
                text("CREATE TABLE users (id SERIAL PRIMARY KEY, uid VARCHAR(64) NOT NULL UNIQUE)")
            )
            await connection.execute(text("INSERT INTO users (uid) VALUES ('owner-a')"))
            await connection.execute(
                text(
                    """
                    CREATE TABLE model_providers (
                        id SERIAL PRIMARY KEY,
                        provider_id VARCHAR(100) NOT NULL UNIQUE,
                        display_name VARCHAR(100) NOT NULL,
                        base_url VARCHAR(500) NOT NULL,
                        is_enabled BOOLEAN NOT NULL DEFAULT TRUE,
                        is_builtin BOOLEAN NOT NULL DEFAULT FALSE
                    )
                    """
                )
            )
            await connection.execute(
                text(
                    "INSERT INTO model_providers (provider_id, display_name, base_url) "
                    "VALUES ('legacy-provider', 'Legacy', 'https://example.com/v1')"
                )
            )
        await manager.record_schema_version("business", 14)

        await manager.upgrade_model_provider_owner_schema()

        async with scoped_engine.connect() as connection:
            assert (
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM information_schema.columns "
                        "WHERE table_schema = current_schema() "
                        "AND table_name = 'model_providers' AND column_name = 'owner_uid'"
                    )
                )
                == 1
            )
            assert await connection.scalar(text("SELECT to_regclass('ix_model_providers_owner_uid') IS NOT NULL"))
            assert (
                await connection.scalar(text("SELECT version FROM yuxi_schema_migrations WHERE domain = 'business'"))
                == 15
            )
            assert (
                await connection.scalar(
                    text("SELECT owner_uid FROM model_providers WHERE provider_id = 'legacy-provider'")
                )
                is None
            )

        async with scoped_engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO model_providers (provider_id, display_name, base_url, owner_uid) "
                    "VALUES ('private-provider', 'Private', 'https://example.com/v1', 'owner-a')"
                )
            )
        async with scoped_engine.connect() as connection:
            with pytest.raises(IntegrityError):
                await connection.execute(
                    text(
                        "INSERT INTO model_providers (provider_id, display_name, base_url, owner_uid) "
                        "VALUES ('bad-provider', 'Bad', 'https://example.com/v1', 'missing-owner')"
                    )
                )
            await connection.rollback()

        await manager.upgrade_model_provider_owner_schema()
        assert await manager.get_schema_versions() == {"business": 15}
    finally:
        await _drop_isolated_schema(schema, admin_engine, scoped_engine)


async def test_bot_notification_schema_upgrade_from_v16() -> None:
    """v16 存量库补 notification_config 列并收敛到 v17，重复执行幂等。"""
    schema, admin_engine, scoped_engine, manager = await _create_isolated_manager("bot_notification")

    try:
        await manager.create_schema_version_table()
        async with scoped_engine.begin() as connection:
            await connection.execute(text("CREATE TABLE bot_instances (id VARCHAR(64) PRIMARY KEY)"))
        await manager.record_schema_version("business", 16)

        await manager.upgrade_bot_notification_schema()

        async with scoped_engine.connect() as connection:
            assert (
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM information_schema.columns "
                        "WHERE table_schema = current_schema() "
                        "AND table_name = 'bot_instances' AND column_name = 'notification_config'"
                    )
                )
                == 1
            )
            assert (
                await connection.scalar(text("SELECT version FROM yuxi_schema_migrations WHERE domain = 'business'"))
                == 17
            )

        await manager.upgrade_bot_notification_schema()
        assert await manager.get_schema_versions() == {"business": 17}
    finally:
        await _drop_isolated_schema(schema, admin_engine, scoped_engine)


async def test_bot_m5_schema_upgrade_from_v17_is_idempotent() -> None:
    """v17 存量库创建迁移与观测表并记录 v18，重复执行不重建或丢数据。"""
    schema, admin_engine, scoped_engine, manager = await _create_isolated_manager("bot_m5")
    tables = (
        "bot_plan_import_requests",
        "bot_plan_imports",
        "bot_dispatch_samples",
        "bot_alert_states",
    )

    try:
        await manager.create_schema_version_table()
        await manager.create_business_tables()
        instance_id = "11111111-1111-4111-8111-111111111111"
        uid = "migration-pending-user"
        pending_since = utc_now_naive() - timedelta(hours=2)
        session_factory = async_sessionmaker(scoped_engine, expire_on_commit=False)
        async with session_factory() as session:
            session.add(
                User(
                    username=uid,
                    uid=uid,
                    password_hash="unused",
                    role="user",
                    created_at=pending_since,
                )
            )
            await session.flush()
            session.add(
                BotInstance(
                    id=instance_id,
                    bot_slug="migration-bot",
                    manifest_revision="a" * 64,
                    manifest_snapshot={},
                    visibility="personal",
                    scope_key=f"user:{uid}",
                    owner_uid=uid,
                    team_department_ids=[],
                    team_user_uids=[],
                    plane_workspace_id=None,
                    plane_workspace_key="",
                    plane_workspace_slug="",
                    plane_ask_scope="",
                    plane_ask_user_ids=[],
                    status="PENDING_BINDING",
                    invalid_reason="",
                    memory_enabled=False,
                    look_around_enabled=False,
                    memory_upkeep_enabled=False,
                    concurrency_limit=2,
                    daily_unattended_limit=20,
                    display_name="migration",
                    display_avatar={},
                    notification_config={},
                    revision=1,
                    creation_request_id="migration-pending-request",
                    creation_intent_hash="hash",
                    created_at=pending_since,
                    updated_at=pending_since,
                )
            )
            await session.commit()
        async with scoped_engine.begin() as connection:
            await connection.execute(text("ALTER TABLE bot_instances DROP COLUMN IF EXISTS pending_binding_since"))
            for table in tables:
                await connection.execute(text(f"DROP TABLE {table}"))
        await manager.record_schema_version("business", 17)

        await manager.upgrade_bot_m5_schema()
        await manager.upgrade_bot_m5_schema()

        async with scoped_engine.connect() as connection:
            existing = {
                row[0]
                for row in (
                    await connection.execute(
                        text("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")
                    )
                ).all()
                if row[0] in tables
            }
            assert existing == set(tables)
            assert (
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM information_schema.columns "
                        "WHERE table_schema = current_schema() "
                        "AND table_name = 'bot_instances' "
                        "AND column_name = 'pending_binding_since'"
                    )
                )
                == 1
            )
            assert await connection.scalar(
                text("SELECT pending_binding_since FROM bot_instances WHERE id = :instance_id"),
                {"instance_id": instance_id},
            ) == pending_since.replace(tzinfo=None)
        assert await manager.get_schema_versions() == {"business": 18}
    finally:
        await _drop_isolated_schema(schema, admin_engine, scoped_engine)


async def test_business_v15_upgrades_to_current_with_bot_and_market_tables() -> None:
    """93 等价 v15 基线：无 Bot 与市场表，逐级升到当前版本且重复执行幂等。"""
    schema, admin_engine, scoped_engine, manager = await _create_isolated_manager("bot_v15_upgrade")
    try:
        await manager.create_schema_version_table()
        await manager.create_business_tables()
        session_factory = async_sessionmaker(scoped_engine, expire_on_commit=False)
        async with session_factory() as session:
            session.add(
                Agent(
                    slug="p0-baseline-agent",
                    backend_id="ChatbotAgent",
                    name="P0 基线智能体",
                    description="用于 v15 升级演练",
                    icon=None,
                    pics=[],
                    config_json={"context": {}},
                    share_config={
                        "version": 2,
                        "read_scope": {"access_level": "user", "department_ids": [], "user_uids": []},
                    },
                    is_default=False,
                    is_subagent=False,
                    created_by=None,
                )
            )
            await session.commit()
        async with scoped_engine.begin() as connection:
            for table in (
                *BOT_LEDGER_TABLES,
                *BOT_M5_TABLES,
                *BOT_DEFINITION_TABLES,
                *MARKET_TABLES,
                *BOT_COLLABORATION_TABLES,
                *BOT_CONTINUITY_TABLES,
            ):
                await connection.execute(text(f"DROP TABLE IF EXISTS {table} CASCADE"))
        await manager.record_schema_version("business", 15)

        await manager.upgrade_bot_ledger_schema()
        await manager.upgrade_bot_notification_schema()
        await manager.upgrade_bot_m5_schema()
        await manager.upgrade_bot_item_outcome_schema()
        await manager.upgrade_bot_item_outcome_schema()
        await manager.upgrade_bot_item_start_error_schema()
        await manager.upgrade_bot_item_start_error_schema()
        await manager.upgrade_bot_lifecycle_schema()
        await manager.upgrade_bot_lifecycle_schema()
        await manager.upgrade_bot_definition_revisions_schema()
        await manager.upgrade_bot_definition_revisions_schema()
        await manager.upgrade_bot_workspace_operation_schema()
        await manager.upgrade_bot_workspace_operation_schema()
        await manager.upgrade_market_schema()
        await manager.upgrade_market_schema()
        # 先把范围治理的列与表删掉，证明它们确实由本次迁移补齐而不是由当前 ORM 预建。
        async with scoped_engine.begin() as connection:
            await connection.execute(text("DROP TABLE IF EXISTS bot_scope_approval_requests CASCADE"))
            for column in (
                "team_org_unit_ids",
                "team_all_workspace",
                "team_member_uids",
                "scope_revision",
                "scope_refreshed_at",
                "scope_pending",
            ):
                await connection.execute(text(f"ALTER TABLE bot_instances DROP COLUMN IF EXISTS {column}"))
        await manager.upgrade_bot_scope_governance_schema()
        await manager.upgrade_bot_scope_governance_schema()
        await manager.upgrade_bot_findings_schema()
        await manager.upgrade_bot_collaboration_schema()
        await manager.upgrade_bot_collaboration_schema()
        async with scoped_engine.begin() as connection:
            for column in (
                "bot_interaction_kind",
                "bot_interaction_revision",
                "bot_interaction_expires_at",
                "bot_interaction_idempotency_key",
                "bot_interaction_payload",
            ):
                await connection.execute(text(f"ALTER TABLE agent_runs DROP COLUMN IF EXISTS {column} CASCADE"))
            await connection.execute(text("ALTER TABLE bot_items DROP COLUMN IF EXISTS bot_thread_id CASCADE"))
        await manager.upgrade_bot_continuity_schema()
        await manager.upgrade_bot_continuity_schema()
        await manager.upgrade_bot_automation_schema()
        await manager.upgrade_bot_automation_schema()

        async with scoped_engine.connect() as connection:
            tables = {
                row[0]
                for row in (
                    await connection.execute(
                        text("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")
                    )
                ).all()
            }
            assert {*BOT_LEDGER_TABLES, *BOT_M5_TABLES, *BOT_DEFINITION_TABLES} <= tables
            assert set(BOT_COLLABORATION_TABLES) <= tables
            assert set(BOT_CONTINUITY_TABLES) <= tables
            assert set(BOT_AUTOMATION_TABLES) <= tables
            assert (
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM information_schema.columns "
                        "WHERE table_schema = current_schema() "
                        "AND table_name = 'agent_runs' "
                        "AND column_name IN ("
                        "'bot_interaction_kind', 'bot_interaction_revision', 'bot_interaction_expires_at', "
                        "'bot_interaction_idempotency_key', 'bot_interaction_payload')"
                    )
                )
                == 5
            )
            assert (
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM information_schema.columns "
                        "WHERE table_schema = current_schema() "
                        "AND table_name = 'bot_items' "
                        "AND column_name IN ('done_means', 'close_note', 'start_error_code')"
                    )
                )
                == 3
            )
            assert (
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM information_schema.columns "
                        "WHERE table_schema = current_schema() "
                        "AND table_name = 'bot_instances' "
                        "AND column_name IN ('archived_at', 'binding_error')"
                    )
                )
                == 2
            )
            assert (
                await connection.scalar(text("SELECT version FROM yuxi_schema_migrations WHERE domain = 'business'"))
                == BUSINESS_SCHEMA_VERSION
            )
            assert (
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM information_schema.columns "
                        "WHERE table_schema = current_schema() "
                        "AND table_name = 'bot_instances' "
                        "AND column_name IN ('team_org_unit_ids', 'team_all_workspace', 'team_member_uids', "
                        "'scope_revision', 'scope_refreshed_at', 'scope_pending')"
                    )
                )
                == 6
            )
            assert "bot_scope_approval_requests" in tables
            assert (
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM pg_indexes "
                        "WHERE schemaname = current_schema() "
                        "AND indexname = 'uq_bot_scope_approval_requests_pending'"
                    )
                )
                == 1
            )
            assert MARKET_TABLES[0] in tables and MARKET_TABLES[1] in tables
            assert await connection.scalar(text("SELECT count(*) FROM agents")) == 1
    finally:
        await _drop_isolated_schema(schema, admin_engine, scoped_engine)


async def test_business_v27_to_v28_is_idempotent_and_preserves_legacy_relations() -> None:
    """v27 升级建立 canonical 事实层，重复执行不改旧事项，也不伪造历史关系。"""
    schema, admin_engine, scoped_engine, manager = await _create_isolated_manager("bot_v27_continuity")
    try:
        await manager.create_schema_version_table()
        await manager.create_business_tables()
        session_factory = async_sessionmaker(scoped_engine, expire_on_commit=False)
        uid = f"legacy-{uuid.uuid4().hex[:10]}"
        instance_id = str(uuid.uuid4())
        item_id = str(uuid.uuid4())
        async with session_factory() as session:
            session.add(User(username=uid, uid=uid, password_hash="unused", role="user"))
            await session.flush()
            session.add(
                BotInstance(
                    id=instance_id,
                    bot_slug="legacy-bot",
                    manifest_revision="rev",
                    manifest_snapshot={},
                    visibility="personal",
                    scope_key=f"user:{uid}",
                    owner_uid=uid,
                    status="ACTIVE",
                    creation_request_id=f"instance-{uuid.uuid4().hex}",
                    creation_intent_hash="intent",
                )
            )
            session.add(
                BotItem(
                    id=item_id,
                    instance_id=instance_id,
                    status="NEEDS_YOU",
                    source="DISPATCH",
                    title="旧事项",
                    intent="旧意图",
                    requester={"kind": "user", "uid": uid},
                    run_status="interrupted",
                    evidence_refs=[],
                    creation_request_id=f"item-{uuid.uuid4().hex}",
                )
            )
            await session.commit()
        async with scoped_engine.begin() as connection:
            for table in BOT_CONTINUITY_TABLES:
                await connection.execute(text(f"DROP TABLE IF EXISTS {table} CASCADE"))
            for column in (
                "bot_interaction_kind",
                "bot_interaction_revision",
                "bot_interaction_expires_at",
                "bot_interaction_idempotency_key",
                "bot_interaction_payload",
            ):
                await connection.execute(text(f"ALTER TABLE agent_runs DROP COLUMN IF EXISTS {column} CASCADE"))
            await connection.execute(text("ALTER TABLE bot_items DROP COLUMN IF EXISTS bot_thread_id CASCADE"))
        await manager.record_schema_version("business", 27)

        await manager.upgrade_bot_continuity_schema()
        await manager.upgrade_bot_continuity_schema()

        async with scoped_engine.connect() as connection:
            tables = set(
                (
                    await connection.execute(
                        text("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")
                    )
                ).scalars()
            )
            assert set(BOT_CONTINUITY_TABLES) <= tables
            assert (
                await connection.scalar(text("SELECT version FROM yuxi_schema_migrations WHERE domain = 'business'"))
                == 28
            )
            legacy = (
                await connection.execute(
                    text("SELECT run_status, bot_thread_id FROM bot_items WHERE id = :item_id"),
                    {"item_id": item_id},
                )
            ).one()
            assert legacy.run_status == "interrupted"
            assert legacy.bot_thread_id is None
            assert await connection.scalar(text("SELECT count(*) FROM bot_threads")) == 0
            assert await connection.scalar(text("SELECT count(*) FROM bot_turns")) == 0
            assert await connection.scalar(text("SELECT count(*) FROM bot_decisions")) == 0
            assert (
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM pg_proc "
                        "WHERE pronamespace = current_schema()::regnamespace "
                        "AND proname IN ('yuxi_reject_bot_fact_update', 'yuxi_require_finding_evidence')"
                    )
                )
                == 2
            )
    finally:
        await _drop_isolated_schema(schema, admin_engine, scoped_engine)


async def test_fresh_empty_business_schema_creates_v29_facts() -> None:
    """全新空库的 business 迁移链可建立 v29 表、列与触发器。"""
    schema, admin_engine, scoped_engine, manager = await _create_isolated_manager("bot_v28_fresh")
    try:
        await manager.create_schema_version_table()
        await manager.create_business_tables()
        await manager.upgrade_bot_continuity_schema()
        await manager.upgrade_bot_automation_schema()
        async with scoped_engine.connect() as connection:
            tables = set(
                (
                    await connection.execute(
                        text("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")
                    )
                ).scalars()
            )
            assert set(BOT_CONTINUITY_TABLES) <= tables
            assert set(BOT_AUTOMATION_TABLES) <= tables
            assert (
                await connection.scalar(text("SELECT version FROM yuxi_schema_migrations WHERE domain = 'business'"))
                == BUSINESS_SCHEMA_VERSION
            )
            assert (
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM information_schema.columns "
                        "WHERE table_schema = current_schema() "
                        "AND table_name = 'bot_items' AND column_name = 'bot_thread_id'"
                    )
                )
                == 1
            )
    finally:
        await _drop_isolated_schema(schema, admin_engine, scoped_engine)


async def test_business_v28_to_v29_is_idempotent_and_preserves_legacy_automations() -> None:
    """v28 升级建立事件快照/检查点表，不猜测历史自动化预绑定或事件关系。"""
    schema, admin_engine, scoped_engine, manager = await _create_isolated_manager("bot_v28_incremental")
    try:
        await manager.create_schema_version_table()
        await manager.create_business_tables()
        await manager.record_schema_version("business", 27)
        await manager.upgrade_bot_continuity_schema()
        session_factory = async_sessionmaker(scoped_engine, expire_on_commit=False)
        uid = f"legacy-auto-{uuid.uuid4().hex[:10]}"
        instance_id = str(uuid.uuid4())
        automation_id = str(uuid.uuid4())
        async with session_factory() as session:
            session.add(User(username=uid, uid=uid, password_hash="unused", role="user"))
            await session.flush()
            session.add(
                BotInstance(
                    id=instance_id,
                    bot_slug="legacy-automation-bot",
                    manifest_revision="rev",
                    manifest_snapshot={},
                    visibility="personal",
                    scope_key=f"user:{uid}",
                    owner_uid=uid,
                    status="ACTIVE",
                    creation_request_id=f"instance-{uuid.uuid4().hex}",
                    creation_intent_hash="intent",
                )
            )
            await session.flush()
            session.add(
                BotAutomation(
                    id=automation_id,
                    instance_id=instance_id,
                    kind="EVENT",
                    events=[{"event_key": "research_chain.task_updated", "filters": {}}],
                    enabled=True,
                    creation_request_id=f"automation-{uuid.uuid4().hex}",
                )
            )
            await session.commit()
        async with scoped_engine.begin() as connection:
            for table in BOT_AUTOMATION_TABLES:
                if table != "bot_automations":
                    await connection.execute(text(f"DROP TABLE IF EXISTS {table} CASCADE"))
            for column in ("bot_thread_id", "task_brief", "declared_capabilities"):
                await connection.execute(text(f"ALTER TABLE bot_automations DROP COLUMN IF EXISTS {column} CASCADE"))

        await manager.upgrade_bot_automation_schema()
        await manager.upgrade_bot_automation_schema()

        async with scoped_engine.connect() as connection:
            tables = set(
                (
                    await connection.execute(
                        text("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")
                    )
                ).scalars()
            )
            assert set(BOT_AUTOMATION_TABLES) <= tables
            assert (
                await connection.scalar(text("SELECT version FROM yuxi_schema_migrations WHERE domain = 'business'"))
                == BUSINESS_SCHEMA_VERSION
            )
            legacy = (
                await connection.execute(
                    text(
                        "SELECT bot_thread_id, task_brief, declared_capabilities "
                        "FROM bot_automations WHERE id = :automation_id"
                    ),
                    {"automation_id": automation_id},
                )
            ).one()
            assert legacy.bot_thread_id is None
            assert legacy.task_brief is None
            assert legacy.declared_capabilities == []
            assert (
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM information_schema.columns "
                        "WHERE table_schema = current_schema() "
                        "AND table_name = 'bot_automation_checkpoints' "
                        "AND column_name = 'initialized'"
                    )
                )
                == 1
            )
            assert await connection.scalar(text("SELECT count(*) FROM bot_event_snapshots")) == 0
            assert await connection.scalar(text("SELECT count(*) FROM bot_automation_checkpoints")) == 0
            assert await connection.scalar(text("SELECT count(*) FROM bot_automation_events")) == 0
            assert (
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM pg_trigger "
                        "WHERE tgname = 'trg_bot_event_snapshots_immutable' "
                        "AND tgrelid = 'bot_event_snapshots'::regclass"
                    )
                )
                == 1
            )
            index_definition = await connection.scalar(
                text(
                    "SELECT indexdef FROM pg_indexes "
                    "WHERE schemaname = current_schema() "
                    "AND indexname = 'uq_bot_decisions_resolution_request'"
                )
            )
            assert "(instance_id, resolution_request_id)" in index_definition
            assert "resolution_request_id IS NOT NULL" in index_definition
    finally:
        await _drop_isolated_schema(schema, admin_engine, scoped_engine)
