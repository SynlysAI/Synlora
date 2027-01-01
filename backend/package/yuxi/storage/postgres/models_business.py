"""PostgreSQL 业务数据模型 - 用户、部门、对话等相关表"""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import declarative_base, relationship
from yuxi.storage.minio.client import normalize_public_minio_url
from yuxi.utils.datetime_utils import duration_ms, format_utc_datetime, utc_now, utc_now_naive

Base = declarative_base()

JSON_VALUE = JSON().with_variant(JSONB, "postgresql")

MAX_LOGIN_FAILED_ATTEMPTS = 5
LOGIN_LOCK_DURATION_SECONDS = 300
AGENT_RUN_TERMINAL_STATUSES = ("completed", "failed", "cancelled", "interrupted")
BOT_DECISION_KINDS = ("QUESTION", "TARGET", "DELIVERY", "REVIEWER", "PROPOSAL")
BOT_DECISION_STATUSES = ("PENDING", "ACCEPTED", "REJECTED", "EXPIRED", "CANCELLED", "SUPERSEDED")
BOT_RUN_TRIGGER_SOURCES = (
    "USER_TURN",
    "USER_DECISION",
    "AUTOMATION",
    "EVENT",
    "LOOK_AROUND",
    "MEMORY_UPKEEP",
    "RETRY",
    "RESULT",
)
BOT_BACKGROUND_TRIGGER_SOURCES = ("AUTOMATION", "EVENT", "LOOK_AROUND", "MEMORY_UPKEEP", "RETRY", "RESULT")
BOT_AUTOMATION_EVENT_STATUSES = ("PENDING", "RUNNING", "SUCCEEDED", "RETRYABLE", "FAILED", "CANCELLED")
MODEL_AUDIT_MESSAGE_TYPE = "model_audit"
TOOL_AUDIT_MESSAGE_TYPE = "tool_audit"
AUDIT_MESSAGE_TYPES = (MODEL_AUDIT_MESSAGE_TYPE, TOOL_AUDIT_MESSAGE_TYPE)
AGENT_RUN_SHAPE_CONSTRAINT_NAME = "ck_agent_runs_nonterminal_shape"
AGENT_RUN_SHAPE_CONSTRAINT_SQL = """
status IN ('completed', 'failed', 'cancelled', 'interrupted')
OR (
    runtime_scope_id <> ''
 AND conversation_thread_id <> ''
 AND ((run_type = 'chat'
     AND runtime_scope_id = conversation_thread_id
     AND created_by_run_id IS NULL
     AND subagent_thread_relation_id IS NULL)
 OR (run_type = 'resume'
     AND runtime_scope_id = conversation_thread_id
     AND created_by_run_id IS NOT NULL
     AND subagent_thread_relation_id IS NULL)
 OR (run_type = 'bot'
     AND runtime_scope_id = conversation_thread_id
     AND created_by_run_id IS NULL
     AND subagent_thread_relation_id IS NULL)
 OR (run_type = 'subagent'
     AND created_by_run_id IS NOT NULL
     AND subagent_thread_relation_id IS NOT NULL))
)
"""
AGENT_RUN_BOT_INTERACTION_CONSTRAINT_NAME = "ck_agent_runs_bot_interaction"
AGENT_RUN_BOT_INTERACTION_CONSTRAINT_SQL = """
bot_interaction_kind IS NULL
OR (
    bot_interaction_kind = 'TOOL_CONFIRMATION'
    AND bot_interaction_revision >= 1
    AND bot_interaction_expires_at IS NOT NULL
    AND bot_interaction_idempotency_key IS NOT NULL
    AND bot_interaction_payload IS NOT NULL
)
"""
PROJECT_STATUS_CONSTRAINT_NAME = "ck_projects_status"
PROJECT_STATUS_CONSTRAINT_SQL = "status IN ('active', 'deleted')"


# 新建线程的初始已查看标记，用于区分"尚无任何 Run"与"上线前的历史会话"，
# 避免 startup 回填把后续新产生的未读状态误清为已读。不会与真实 Run id 冲突。
UNVIEWED_RUN_MARKER = "__unviewed__"


def build_agent_run_timing(
    *,
    created_at: datetime | None,
    started_at: datetime | None,
    prepared_at: datetime | None,
    first_output_at: datetime | None,
    finished_at: datetime | None,
    first_model_request_at: datetime | None = None,
) -> dict[str, Any]:
    """从 AgentRun 权威时间点生成统一的阶段时延投影。"""
    return {
        "created_at": format_utc_datetime(created_at),
        "started_at": format_utc_datetime(started_at),
        "prepared_at": format_utc_datetime(prepared_at),
        "first_model_request_at": format_utc_datetime(first_model_request_at),
        "first_output_at": format_utc_datetime(first_output_at),
        "finished_at": format_utc_datetime(finished_at),
        "dispatch_latency_ms": duration_ms(created_at, started_at),
        "preparation_latency_ms": duration_ms(started_at, prepared_at),
        "first_model_request_latency_ms": duration_ms(created_at, first_model_request_at),
        "model_first_output_latency_ms": duration_ms(prepared_at, first_output_at),
        "first_output_latency_ms": duration_ms(created_at, first_output_at),
        "total_latency_ms": duration_ms(created_at, finished_at),
    }


class Project(Base):
    """用户项目及其 Workdir 绑定。"""

    __tablename__ = "projects"
    __table_args__ = (
        UniqueConstraint("id", "uid", name="uq_projects_id_uid"),
        UniqueConstraint("uid", "idempotency_key", name="uq_projects_uid_idempotency_key"),
        CheckConstraint("selection_status IN ('implicit', 'selectable')", name="ck_projects_selection_status"),
        CheckConstraint("directory_mode IN ('managed', 'linked')", name="ck_projects_directory_mode"),
        CheckConstraint(PROJECT_STATUS_CONSTRAINT_SQL, name=PROJECT_STATUS_CONSTRAINT_NAME),
    )

    id = Column(String(64), primary_key=True, comment="Project UUID")
    uid = Column(
        String(64),
        ForeignKey("users.uid", ondelete="CASCADE", name="fk_projects_uid_users"),
        nullable=False,
        index=True,
        comment="UID",
    )
    name = Column(String(255), nullable=True, comment="项目名称；implicit Project 可为空")
    selection_status = Column(String(20), nullable=False, index=True, comment="implicit/selectable")
    workdir_path = Column(String(512), nullable=False, comment="UserWorkspace-relative Workdir path")
    directory_mode = Column(String(20), nullable=False, comment="managed/linked")
    status = Column(String(20), nullable=False, default="active", server_default="active", index=True)
    deleted_at = Column(DateTime, nullable=True, comment="软删除时间")
    idempotency_key = Column(String(128), nullable=True, comment="幂等创建键")
    created_at = Column(DateTime, default=utc_now_naive, server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime, default=utc_now_naive, onupdate=utc_now_naive, server_default=func.now(), nullable=False
    )

    conversations = relationship("Conversation", back_populates="project")

    def to_dict(self) -> dict[str, Any]:
        """序列化项目公开字段。"""
        return {
            "id": self.id,
            "uid": self.uid,
            "name": self.name,
            "selection_status": self.selection_status,
            "workdir_path": self.workdir_path,
            "directory_mode": self.directory_mode,
            "status": self.status,
            "deleted_at": format_utc_datetime(self.deleted_at),
            "created_at": format_utc_datetime(self.created_at),
            "updated_at": format_utc_datetime(self.updated_at),
        }


class Department(Base):
    """部门模型"""

    __tablename__ = "departments"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(50), nullable=False, unique=True, index=True)
    description = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=utc_now_naive)

    # 关联关系
    users = relationship("User", back_populates="department", cascade="all, delete-orphan")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "created_at": format_utc_datetime(self.created_at),
        }


class User(Base):
    """用户模型"""

    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String, nullable=False, unique=True, index=True)  # 显示名称
    uid = Column(String, nullable=False, unique=True, index=True)  # 登录标识
    phone_number = Column(String, nullable=True, unique=True, index=True)  # 手机号
    avatar = Column(String, nullable=True)  # 头像URL
    password_hash = Column(String, nullable=False)
    role = Column(String, nullable=False, default="user")  # 角色: superadmin, admin, user
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=True)  # 部门ID
    created_at = Column(DateTime, default=utc_now_naive)
    last_login = Column(DateTime, nullable=True)

    # 登录失败限制相关字段
    login_failed_count = Column(Integer, nullable=False, default=0)  # 登录失败次数
    last_failed_login = Column(DateTime, nullable=True)  # 最后一次登录失败时间
    login_locked_until = Column(DateTime, nullable=True)  # 锁定到什么时候

    # 软删除相关字段
    is_deleted = Column(Integer, nullable=False, default=0, index=True)  # 是否已删除：0=否，1=是
    deleted_at = Column(DateTime, nullable=True)  # 删除时间

    # 关联操作日志
    operation_logs = relationship("OperationLog", back_populates="user", cascade="all, delete-orphan")

    # 关联部门
    department = relationship("Department", back_populates="users")

    # 关联 API Keys
    api_keys = relationship("APIKey", back_populates="user", cascade="all, delete-orphan")

    agent_env = relationship("AgentEnv", back_populates="user", cascade="all, delete-orphan", uselist=False)
    user_config = relationship("UserConfig", back_populates="user", cascade="all, delete-orphan", uselist=False)

    def to_dict(self, include_password: bool = False) -> dict[str, Any]:
        result = {
            "id": self.id,
            "username": self.username,
            "uid": self.uid,
            "phone_number": self.phone_number,
            "avatar": normalize_public_minio_url(self.avatar),
            "role": self.role,
            "department_id": self.department_id,
            "created_at": format_utc_datetime(self.created_at),
            "last_login": format_utc_datetime(self.last_login),
            "login_failed_count": self.login_failed_count,
            "last_failed_login": format_utc_datetime(self.last_failed_login),
            "login_locked_until": format_utc_datetime(self.login_locked_until),
            "is_deleted": self.is_deleted,
            "deleted_at": format_utc_datetime(self.deleted_at),
        }
        if include_password:
            result["password_hash"] = self.password_hash
        return result

    def is_login_locked(self) -> bool:
        """检查用户是否处于登录锁定状态"""
        if self.login_locked_until is None:
            return False
        return utc_now_naive() < self.login_locked_until

    def get_remaining_lock_time(self) -> int:
        """获取剩余锁定时间（秒）"""
        if self.login_locked_until is None:
            return 0
        remaining = int((self.login_locked_until - utc_now_naive()).total_seconds())
        return max(0, remaining)

    def increment_failed_login(self):
        """增加登录失败计数，并在达到阈值后锁定登录"""
        self.login_failed_count += 1
        self.last_failed_login = utc_now_naive()
        if self.login_failed_count >= MAX_LOGIN_FAILED_ATTEMPTS:
            self.login_locked_until = self.last_failed_login + timedelta(seconds=LOGIN_LOCK_DURATION_SECONDS)

    def reset_failed_login(self):
        """重置登录失败相关字段"""
        self.login_failed_count = 0
        self.last_failed_login = None
        self.login_locked_until = None


class AgentEnv(Base):
    """用户级 Agent 沙盒环境变量"""

    __tablename__ = "agent_envs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    uid = Column(String, ForeignKey("users.uid"), nullable=False, unique=True, index=True)
    env = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, default=utc_now_naive)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive)

    user = relationship("User", back_populates="agent_env")

    def to_dict(self) -> dict[str, Any]:
        return {
            "uid": self.uid,
            "env": self.env or {},
            "created_at": format_utc_datetime(self.created_at),
            "updated_at": format_utc_datetime(self.updated_at),
        }


class UserConfig(Base):
    """用户级配置"""

    __tablename__ = "user_config"

    id = Column(Integer, primary_key=True, autoincrement=True)
    uid = Column(String, ForeignKey("users.uid"), nullable=False, unique=True, index=True)
    enable_memory = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=utc_now_naive)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive)

    user = relationship("User", back_populates="user_config")

    def to_dict(self) -> dict[str, Any]:
        return {
            "uid": self.uid,
            "enable_memory": bool(self.enable_memory),
            "created_at": format_utc_datetime(self.created_at),
            "updated_at": format_utc_datetime(self.updated_at),
        }


class Agent(Base):
    """用户可管理、可授权、可切换的智能体。"""

    __tablename__ = "agents"

    id = Column(Integer, primary_key=True, autoincrement=True)
    slug = Column(String(80), nullable=False, unique=True, index=True)
    backend_id = Column(String(64), nullable=False, index=True)

    name = Column(String(100), nullable=False)
    description = Column(Text, nullable=True)
    icon = Column(String(255), nullable=True)

    pics = Column(JSON, nullable=False, default=list)
    config_json = Column(JSON, nullable=False, default=dict)
    share_config = Column(JSON_VALUE, nullable=False)

    is_default = Column(Boolean, nullable=False, default=False, index=True)
    is_subagent = Column(Boolean, nullable=False, default=False, index=True)

    created_by = Column(String(64), nullable=True, index=True)
    updated_by = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=utc_now_naive)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive)

    __table_args__ = (
        Index(
            "uq_agents_default",
            "is_default",
            unique=True,
            postgresql_where=is_default.is_(True),
            sqlite_where=is_default.is_(True),
        ),
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "slug": self.slug,
            "agent_id": self.slug,
            "backend_id": self.backend_id,
            "name": self.name,
            "description": self.description,
            "icon": normalize_public_minio_url(self.icon),
            "pics": [normalize_public_minio_url(pic) for pic in (self.pics or [])],
            "config_json": self.config_json or {},
            "share_config": self.share_config or {},
            "is_default": bool(self.is_default),
            "is_subagent": bool(self.is_subagent),
            "created_by": self.created_by,
            "updated_by": self.updated_by,
            "created_at": format_utc_datetime(self.created_at),
            "updated_at": format_utc_datetime(self.updated_at),
        }


class Skill(Base):
    """Skill 元数据模型（内容存文件系统，索引存数据库）"""

    __tablename__ = "skills"

    id = Column(Integer, primary_key=True, autoincrement=True)
    slug = Column(String(128), nullable=False, unique=True, index=True, comment="技能唯一标识（目录名）")
    name = Column(String(128), nullable=False, comment="技能名称（来自 SKILL.md frontmatter.name）")
    description = Column(Text, nullable=False, comment="技能描述（来自 SKILL.md frontmatter.description）")
    source_type = Column(
        String(32), nullable=False, default="upload", index=True, comment="来源: builtin/upload/remote"
    )
    tool_dependencies = Column(JSON, nullable=False, default=list, comment="依赖的内置工具名列表")
    mcp_dependencies = Column(JSON, nullable=False, default=list, comment="依赖的 MCP 服务名列表")
    skill_dependencies = Column(JSON, nullable=False, default=list, comment="依赖的其他 skill slug 列表")
    dir_path = Column(String(512), nullable=False, comment="共享技能目录路径（相对 Skill 数据根目录）")
    version = Column(String(64), nullable=True, comment="技能版本（内置 skill 使用语义化版本）")
    content_hash = Column(String(128), nullable=True, comment="技能目录内容哈希（内置 skill 安装时计算）")
    share_config = Column(JSON_VALUE, nullable=False, comment="共享权限配置")
    enabled = Column(Boolean, nullable=False, default=True, comment="是否启用")
    created_by = Column(String(64), nullable=True)
    updated_by = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=utc_now_naive)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "slug": self.slug,
            "name": self.name,
            "description": self.description,
            "source_type": self.source_type,
            "tool_dependencies": self.tool_dependencies or [],
            "mcp_dependencies": self.mcp_dependencies or [],
            "skill_dependencies": self.skill_dependencies or [],
            "dir_path": self.dir_path,
            "version": self.version,
            "content_hash": self.content_hash,
            "share_config": self.share_config or {},
            "enabled": bool(self.enabled),
            "created_by": self.created_by,
            "updated_by": self.updated_by,
            "created_at": format_utc_datetime(self.created_at),
            "updated_at": format_utc_datetime(self.updated_at),
        }


class MarketListing(Base):
    """工作区内可发现的作品条目；执行定义属于不可变修订。"""

    __tablename__ = "market_listings"
    __table_args__ = (
        UniqueConstraint("source_slug", "asset_type", name="uq_market_listing_source_type"),
        Index("ix_market_listings_status_updated", "status", "updated_at"),
        Index("ix_market_listings_author_status", "author_uid", "status"),
    )

    id = Column(String(64), primary_key=True, comment="作品 UUID")
    asset_type = Column(String(16), nullable=False)
    source_slug = Column(String(80), nullable=False)
    title = Column(String(120), nullable=False)
    description = Column(Text, nullable=False)
    example_prompt = Column(Text, nullable=False, default="")
    author_uid = Column(String(64), nullable=True, index=True)
    author_name = Column(String(128), nullable=False)
    read_scope = Column(JSON_VALUE, nullable=False, default=dict)
    status = Column(String(16), nullable=False, default="active", index=True)
    current_version = Column(Integer, nullable=False, default=1)
    official = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=utc_now_naive)
    updated_at = Column(DateTime, nullable=False, default=utc_now_naive, onupdate=utc_now_naive)


class MarketRevision(Base):
    """市场作品的一份不可变执行快照。"""

    __tablename__ = "market_revisions"
    __table_args__ = (
        UniqueConstraint("listing_id", "version", name="uq_market_revision_version"),
        Index("ix_market_revisions_listing_version", "listing_id", "version"),
    )

    id = Column(String(64), primary_key=True, comment="修订 UUID")
    listing_id = Column(
        String(64),
        ForeignKey("market_listings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version = Column(Integer, nullable=False)
    snapshot_hash = Column(String(64), nullable=False)
    snapshot = Column(JSON_VALUE, nullable=False, default=dict)
    summary = Column(JSON_VALUE, nullable=False, default=dict)
    published_by = Column(String(64), nullable=True)
    published_at = Column(DateTime, nullable=False, default=utc_now_naive)


class Conversation(Base):
    """Conversation table - 对话表"""

    __tablename__ = "conversations"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="Primary key")
    thread_id = Column(String(64), unique=True, index=True, nullable=False, comment="Thread ID (UUID)")
    creation_request_id = Column(String(64), nullable=True, comment="新建 Conversation 幂等请求 ID")
    uid = Column(String(64), index=True, nullable=False, comment="UID")
    # 历史字段名，实际保存的是 Agent.slug。
    agent_id = Column(String(64), index=True, nullable=False, comment="Agent slug (legacy column name: agent_id)")
    title = Column(String(255), nullable=True, comment="Conversation title")
    status = Column(String(20), default="active", comment="Status: active/archived/deleted")
    is_pinned = Column(Boolean, default=False, nullable=False, index=True, comment="Is pinned to top")
    last_viewed_run_id = Column(String(64), nullable=True, comment="Latest top-level run id viewed by user")
    project_id = Column(String(64), nullable=False, index=True, comment="Conversation 绑定的 Project ID")
    created_at = Column(DateTime, default=utc_now_naive, comment="Creation time")
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, comment="Update time")
    extra_metadata = Column(JSON, nullable=True, comment="Additional metadata")

    # Relationships
    messages = relationship("Message", back_populates="conversation", cascade="all, delete-orphan")
    stats = relationship(
        "ConversationStats", back_populates="conversation", uselist=False, cascade="all, delete-orphan"
    )
    project = relationship("Project", back_populates="conversations")

    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "uid"],
            ["projects.id", "projects.uid"],
            name="fk_conversations_project_uid",
        ),
        UniqueConstraint("uid", "creation_request_id", name="uq_conversations_uid_creation_request_id"),
    )

    def to_dict(self) -> dict[str, Any]:
        metadata = self.extra_metadata or {}
        return {
            "id": self.id,
            "thread_id": self.thread_id,
            "creation_request_id": self.creation_request_id,
            "uid": self.uid,
            "agent_id": self.agent_id,
            "title": self.title,
            "status": self.status,
            "is_pinned": bool(self.is_pinned),
            "project_id": self.project_id,
            "created_at": format_utc_datetime(self.created_at),
            "updated_at": format_utc_datetime(self.updated_at),
            "metadata": metadata,
        }


class SubagentThread(Base):
    """SubagentThread table - 子智能体长期线程归属关系表"""

    __tablename__ = "subagent_threads"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="Primary key")
    uid = Column(String(64), index=True, nullable=False, comment="UID")
    parent_conversation_id = Column(
        Integer, ForeignKey("conversations.id"), nullable=False, index=True, comment="Parent conversation ID"
    )
    child_conversation_id = Column(
        Integer,
        ForeignKey("conversations.id"),
        nullable=False,
        unique=True,
        index=True,
        comment="Child conversation ID",
    )
    child_thread_id = Column(String(64), nullable=False, unique=True, index=True, comment="Child thread ID")
    subagent_slug = Column(String(64), nullable=False, index=True, comment="Subagent slug")
    created_by_run_id = Column(String(64), nullable=False, index=True, comment="Run that created this subagent thread")
    created_at = Column(DateTime, default=utc_now_naive, comment="Creation time")
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, comment="Update time")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "uid": self.uid,
            "parent_conversation_id": self.parent_conversation_id,
            "child_conversation_id": self.child_conversation_id,
            "child_thread_id": self.child_thread_id,
            "subagent_slug": self.subagent_slug,
            "created_by_run_id": self.created_by_run_id,
            "created_at": format_utc_datetime(self.created_at),
            "updated_at": format_utc_datetime(self.updated_at),
        }


class Message(Base):
    """Message table - 消息表"""

    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint(
            "execution_status IS NULL OR execution_status IN "
            "('running', 'completed', 'failed', 'interrupted', 'abandoned')",
            name="ck_messages_execution_status",
        ),
        Index(
            "uq_messages_run_role_operation_id",
            "run_id",
            "role",
            "operation_id",
            unique=True,
            postgresql_where=text("operation_id IS NOT NULL"),
            sqlite_where=text("operation_id IS NOT NULL"),
        ),
        Index(
            "ix_messages_run_sequence",
            "run_id",
            "sequence",
            postgresql_where=text("sequence IS NOT NULL"),
            sqlite_where=text("sequence IS NOT NULL"),
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True, comment="Primary key")
    conversation_id = Column(
        Integer, ForeignKey("conversations.id"), nullable=False, index=True, comment="Conversation ID"
    )
    role = Column(String(20), nullable=False, comment="Message role: user/assistant/system/tool")
    content = Column(Text, nullable=False, comment="Message content")
    message_type = Column(String(30), default="text", comment="Message type: text/tool_call/tool_result")
    created_at = Column(DateTime, default=utc_now_naive, comment="Creation time")
    token_count = Column(Integer, nullable=True, comment="Token count (optional)")
    extra_metadata = Column(JSON, nullable=True, comment="Additional metadata (complete message dump)")
    image_content = Column(Text, nullable=True, comment="Base64 encoded image content for multimodal messages")
    run_id = Column(String(64), ForeignKey("agent_runs.id"), nullable=True, index=True, comment="Agent run ID")
    request_id = Column(String(64), nullable=True, index=True, comment="Request ID for idempotency")
    delivery_status = Column(String(32), nullable=False, default="complete", comment="Message status")
    operation_id = Column(String(128), nullable=True, comment="同一 Run 内的 Model/Tool 稳定来源键")
    started_at = Column(DateTime, nullable=True, comment="Yuxi 观察到操作开始的 wall-clock 时间")
    finished_at = Column(DateTime, nullable=True, comment="Yuxi 观察到操作结束的 wall-clock 时间")
    duration_ms = Column(BigInteger, nullable=True, comment="本进程 monotonic clock 计算的操作耗时")
    sequence = Column(BigInteger, nullable=True, comment="LangGraph 根 StreamMux 事件顺序")
    execution_status = Column(String(32), nullable=True, comment="Model/Tool 执行状态")
    usage = Column(JSON_VALUE, nullable=True, comment="Provider 返回的单次可靠 usage")

    # Relationships
    conversation = relationship("Conversation", back_populates="messages")
    tool_calls = relationship("ToolCall", back_populates="message", cascade="all, delete-orphan")
    feedbacks = relationship("MessageFeedback", back_populates="message", cascade="all, delete-orphan")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "conversation_id": self.conversation_id,
            "role": self.role,
            "content": self.content,
            "message_type": self.message_type,
            "created_at": format_utc_datetime(self.created_at),
            "token_count": self.token_count,
            "metadata": self.extra_metadata or {},
            "image_content": self.image_content,
            "run_id": self.run_id,
            "request_id": self.request_id,
            "status": self.delivery_status,
            "operation_id": self.operation_id,
            "started_at": format_utc_datetime(self.started_at),
            "finished_at": format_utc_datetime(self.finished_at),
            "duration_ms": self.duration_ms,
            "sequence": self.sequence,
            "execution_status": self.execution_status,
            "usage": self.usage,
            "tool_calls": [tc.to_dict() for tc in self.tool_calls] if self.tool_calls else [],
        }

    def to_simple_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "content": self.content,
        }


class ToolCall(Base):
    """ToolCall table - 工具调用表"""

    __tablename__ = "tool_calls"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="Primary key")
    message_id = Column(Integer, ForeignKey("messages.id"), nullable=False, index=True, comment="Message ID")
    langgraph_tool_call_id = Column(String(100), nullable=True, index=True, comment="LangGraph tool_call_id")
    tool_name = Column(String(100), nullable=False, comment="Tool name")
    tool_input = Column(JSON, nullable=True, comment="Tool input parameters")
    tool_output = Column(Text, nullable=True, comment="Tool execution result")
    status = Column(String(20), default="pending", comment="Status: pending/success/error")
    error_message = Column(Text, nullable=True, comment="Error message if failed")
    created_at = Column(DateTime, default=utc_now_naive, comment="Creation time")

    # Relationships
    message = relationship("Message", back_populates="tool_calls")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "message_id": self.message_id,
            "langgraph_tool_call_id": self.langgraph_tool_call_id,
            "tool_name": self.tool_name,
            "tool_input": self.tool_input or {},
            "tool_output": self.tool_output,
            "status": self.status,
            "error_message": self.error_message,
            "created_at": format_utc_datetime(self.created_at),
        }


class ConversationStats(Base):
    """ConversationStats table - 对话统计表"""

    __tablename__ = "conversation_stats"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="Primary key")
    conversation_id = Column(
        Integer, ForeignKey("conversations.id"), unique=True, nullable=False, comment="Conversation ID"
    )
    message_count = Column(Integer, default=0, comment="Total message count")
    total_tokens = Column(Integer, default=0, comment="Total tokens used")
    model_used = Column(String(100), nullable=True, comment="Model used")
    user_feedback = Column(JSON, nullable=True, comment="User feedback")
    created_at = Column(DateTime, default=utc_now_naive, comment="Creation time")
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, comment="Update time")

    # Relationships
    conversation = relationship("Conversation", back_populates="stats")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "conversation_id": self.conversation_id,
            "message_count": self.message_count,
            "total_tokens": self.total_tokens,
            "model_used": self.model_used,
            "user_feedback": self.user_feedback or {},
            "created_at": format_utc_datetime(self.created_at),
            "updated_at": format_utc_datetime(self.updated_at),
        }


class OperationLog(Base):
    """操作日志模型"""

    __tablename__ = "operation_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    operation = Column(String, nullable=False)
    details = Column(Text, nullable=True)
    ip_address = Column(String, nullable=True)
    timestamp = Column(DateTime, default=utc_now_naive)

    # 关联用户
    user = relationship("User", back_populates="operation_logs")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "operation": self.operation,
            "details": self.details,
            "ip_address": self.ip_address,
            "timestamp": format_utc_datetime(self.timestamp),
        }


class MessageFeedback(Base):
    """Message feedback table - 消息反馈表"""

    __tablename__ = "message_feedbacks"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="Primary key")
    message_id = Column(
        Integer, ForeignKey("messages.id"), nullable=False, index=True, comment="Message ID being rated"
    )
    uid = Column(String(64), nullable=False, index=True, comment="UID who provided feedback")
    rating = Column(String(10), nullable=False, comment="Feedback rating: like or dislike")
    reason = Column(Text, nullable=True, comment="Optional reason for dislike feedback")
    created_at = Column(DateTime, default=utc_now_naive, comment="Feedback creation time")

    # Relationships
    message = relationship("Message", back_populates="feedbacks")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "message_id": self.message_id,
            "uid": self.uid,
            "rating": self.rating,
            "reason": self.reason,
            "created_at": format_utc_datetime(self.created_at),
        }


class MCPServer(Base):
    """MCP 服务器配置模型"""

    __tablename__ = "mcp_servers"

    id = Column(Integer, primary_key=True, autoincrement=True)
    slug = Column(String(100), nullable=False, unique=True, index=True, comment="稳定标识")
    name = Column(String(100), nullable=False, comment="展示名称")
    description = Column(String(500), nullable=True, comment="描述")

    # 连接配置
    transport = Column(String(20), nullable=False, comment="传输类型：sse/streamable_http")
    url = Column(String(500), nullable=True, comment="服务器 URL（sse/streamable_http）")
    # 历史 stdio 字段仅供管理员迁移旧配置，不参与运行时连接。
    command = Column(String(500), nullable=True, comment="历史 stdio 命令")
    args = Column(JSON, nullable=True, comment="命令参数数组（stdio）")
    env = Column(JSON, nullable=True, comment="环境变量（stdio）")
    headers = Column(JSON, nullable=True, comment="HTTP 请求头")
    timeout = Column(Integer, nullable=True, comment="HTTP 超时时间（秒）")
    sse_read_timeout = Column(Integer, nullable=True, comment="SSE 读取超时（秒）")

    # UI 增强字段
    tags = Column(JSON, nullable=True, comment="标签数组")
    icon = Column(String(50), nullable=True, comment="图标（emoji）")

    # 状态字段
    enabled = Column(Integer, nullable=False, default=1, comment="是否启用：1=是，0=否")
    disabled_tools = Column(JSON, nullable=True, comment="禁用的工具名称列表")

    # 用户追踪
    created_by = Column(String(100), nullable=False, comment="创建人用户名")
    updated_by = Column(String(100), nullable=False, comment="修改人用户名")

    # 时间戳
    created_at = Column(DateTime, default=utc_now_naive, comment="创建时间")
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, comment="更新时间")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "slug": self.slug,
            "name": self.name,
            "description": self.description,
            "transport": self.transport,
            "url": self.url,
            "command": self.command,
            "args": self.args or [],
            "env": self.env or {},
            "headers": self.headers or {},
            "timeout": self.timeout,
            "sse_read_timeout": self.sse_read_timeout,
            "tags": self.tags or [],
            "icon": self.icon,
            "enabled": bool(self.enabled),
            "disabled_tools": self.disabled_tools or [],
            "created_by": self.created_by,
            "updated_by": self.updated_by,
            "created_at": format_utc_datetime(self.created_at),
            "updated_at": format_utc_datetime(self.updated_at),
        }

    def to_mcp_config(self) -> dict[str, Any]:
        """生成远程 MCP 连接配置。"""
        import json

        if self.transport not in ("sse", "streamable_http"):
            raise ValueError("MCP 仅支持 sse 或 streamable_http，不支持 stdio 等其他 transport")
        config = {"transport": self.transport}
        if self.transport in ("sse", "streamable_http") and self.url:
            config["url"] = self.url
        # headers 只用于 sse/streamable_http 传输类型
        if self.transport in ("sse", "streamable_http") and self.headers:
            if isinstance(self.headers, dict):
                config["headers"] = self.headers
            elif isinstance(self.headers, str):
                try:
                    config["headers"] = json.loads(self.headers)
                except json.JSONDecodeError:
                    pass
        if self.timeout is not None:
            config["timeout"] = self.timeout
        if self.sse_read_timeout is not None:
            config["sse_read_timeout"] = self.sse_read_timeout
        if self.disabled_tools:
            config["disabled_tools"] = self.disabled_tools
        return config


class ModelProvider(Base):
    """模型供应商配置，存储 provider 基础信息、模型端点和可用模型。"""

    __tablename__ = "model_providers"

    id = Column(Integer, primary_key=True, autoincrement=True)
    provider_id = Column(String(100), nullable=False, unique=True, index=True, comment="供应商稳定标识")
    display_name = Column(String(100), nullable=False, comment="展示名称")
    provider_type = Column(String(32), nullable=False, default="openai", comment="供应商适配类型，默认 openai")

    default_protocol = Column(String(64), nullable=True, comment="默认协议，如 openai_compatible")
    base_url = Column(String(500), nullable=False, comment="API 基础 URL")
    embedding_base_url = Column(String(500), nullable=True, comment="Embedding 模型请求基础 URL")
    rerank_base_url = Column(String(500), nullable=True, comment="Rerank 模型请求基础 URL")
    models_endpoint = Column(String(200), nullable=True, comment="聊天/通用模型列表端点")
    embedding_models_endpoint = Column(String(200), nullable=True, comment="Embedding 模型列表端点")
    rerank_models_endpoint = Column(String(200), nullable=True, comment="Rerank 模型列表端点")
    api_key_env = Column(String(128), nullable=True, comment="API Key 环境变量名")
    api_key = Column(String(500), nullable=True, comment="直接配置的 API Key")

    capabilities = Column(JSON, nullable=False, default=list, comment="支持能力：chat/embedding/rerank")
    enabled_models = Column(JSON, nullable=False, default=list, comment="已启用模型配置对象")
    headers_json = Column(JSON, nullable=True, comment="额外请求头")
    extra_json = Column(JSON, nullable=True, comment="扩展配置")

    is_enabled = Column(Boolean, nullable=False, default=True, index=True, comment="供应商是否启用")
    is_builtin = Column(Boolean, nullable=False, default=False, comment="是否内置")
    include_user_uid = Column(Boolean, nullable=False, default=False, comment="聊天模型请求是否注入带签名的用户 UID 头")
    owner_uid = Column(
        String(64),
        ForeignKey("users.uid", ondelete="CASCADE", name="fk_model_providers_owner_uid_users"),
        nullable=True,
        index=True,
        comment="私有模型所有者 UID；NULL 表示全局模型",
    )

    created_by = Column(String(100), nullable=True)
    updated_by = Column(String(100), nullable=True)
    created_at = Column(DateTime, default=utc_now_naive, comment="创建时间")
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, comment="更新时间")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "provider_id": self.provider_id,
            "display_name": self.display_name,
            "provider_type": self.provider_type,
            "default_protocol": self.default_protocol,
            "base_url": self.base_url,
            "embedding_base_url": self.embedding_base_url,
            "rerank_base_url": self.rerank_base_url,
            "models_endpoint": self.models_endpoint,
            "embedding_models_endpoint": self.embedding_models_endpoint,
            "rerank_models_endpoint": self.rerank_models_endpoint,
            "api_key_env": self.api_key_env,
            "api_key": self.api_key,
            "capabilities": self.capabilities or [],
            "enabled_models": self.enabled_models or [],
            "headers_json": self.headers_json or {},
            "extra_json": self.extra_json or {},
            "is_enabled": bool(self.is_enabled),
            "is_builtin": bool(self.is_builtin),
            "include_user_uid": bool(self.include_user_uid),
            "owner_uid": self.owner_uid,
            "visibility": "private" if self.owner_uid else "global",
            "created_by": self.created_by,
            "updated_by": self.updated_by,
            "created_at": format_utc_datetime(self.created_at),
            "updated_at": format_utc_datetime(self.updated_at),
        }


class ConfigOption(Base):
    """系统定义、管理员维护值的通用配置项。"""

    __tablename__ = "config_options"

    id = Column(Integer, primary_key=True, autoincrement=True)
    key = Column(String(100), nullable=False, unique=True, index=True)
    name = Column(String(100), nullable=False)
    description = Column(Text, nullable=False, default="")
    params = Column(JSON, nullable=False, default=dict)
    value = Column(JSON, nullable=False, default=dict)
    created_by = Column(String(100), nullable=True)
    updated_by = Column(String(100), nullable=True)
    created_at = Column(DateTime, default=utc_now_naive)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive)


class TaskRecord(Base):
    __tablename__ = "tasks"
    __table_args__ = (
        UniqueConstraint("type", "dedupe_key", name="uq_tasks_active_dedupe"),
        Index("ix_tasks_status_lease_expires", "status", "lease_expires_at"),
    )

    id = Column(String(32), primary_key=True)
    name = Column(String(255), nullable=False)
    type = Column(String(64), nullable=False, index=True)
    status = Column(String(32), nullable=False, default="pending", index=True)
    progress = Column(Float, nullable=False, default=0.0)
    message = Column(Text, nullable=False, default="")
    payload = Column(JSON, nullable=True)
    result = Column(JSON, nullable=True)
    error = Column(Text, nullable=True)
    cancel_requested = Column(Integer, nullable=False, default=0)
    handler_version = Column(Integer, nullable=False, default=1)
    dedupe_key = Column(String(64), nullable=True)
    attempt_count = Column(Integer, nullable=False, default=0)
    worker_id = Column(String(128), nullable=True)
    heartbeat_at = Column(DateTime, nullable=True)
    lease_expires_at = Column(DateTime, nullable=True)
    timeout_seconds = Column(Float, nullable=False, default=21600.0)
    created_at = Column(DateTime, default=utc_now_naive, index=True)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "type": self.type,
            "status": self.status,
            "progress": self.progress,
            "message": self.message,
            "created_at": format_utc_datetime(self.created_at),
            "updated_at": format_utc_datetime(self.updated_at),
            "started_at": format_utc_datetime(self.started_at),
            "completed_at": format_utc_datetime(self.completed_at),
            "payload": self.payload or {},
            "result": self.result,
            "error": self.error,
            "cancel_requested": bool(self.cancel_requested),
            "handler_version": int(self.handler_version if self.handler_version is not None else 1),
            "dedupe_key": self.dedupe_key,
            "attempt_count": int(self.attempt_count or 0),
            "worker_id": self.worker_id,
            "heartbeat_at": format_utc_datetime(self.heartbeat_at),
            "lease_expires_at": format_utc_datetime(self.lease_expires_at),
            "timeout_seconds": float(self.timeout_seconds or 0),
        }

    def to_summary_dict(self) -> dict[str, Any]:
        data = self.to_dict()
        data.pop("payload", None)
        data.pop("result", None)
        return data


class ScheduledAgentJob(Base):
    """用户自建 Agent 定时任务。"""

    __tablename__ = "scheduled_agent_jobs"
    __table_args__ = (
        UniqueConstraint(
            "uid",
            "creation_request_id",
            name="uq_scheduled_agent_jobs_uid_creation_request",
        ),
        ForeignKeyConstraint(
            ["project_id", "uid"],
            ["projects.id", "projects.uid"],
            name="fk_scheduled_agent_jobs_project_uid",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "tool_approval_mode IN ('default', 'always_trust')",
            name="ck_scheduled_agent_jobs_tool_approval_mode",
        ),
    )

    id = Column(String(64), primary_key=True)
    uid = Column(String(64), ForeignKey("users.uid", ondelete="CASCADE"), nullable=False, index=True)
    creation_request_id = Column(String(64), nullable=False)
    creation_intent_hash = Column(String(64), nullable=False)
    project_id = Column(String(64), nullable=False, index=True)
    agent_slug = Column(String(64), nullable=False)
    name = Column(String(255), nullable=False)
    prompt = Column(Text, nullable=False)
    tool_approval_mode = Column(String(32), nullable=False, default="default")
    model_spec = Column(String(512), nullable=True)
    cron_expression = Column(String(100), nullable=False)
    timezone = Column(String(64), nullable=False)
    enabled = Column(Boolean, nullable=False, default=True)
    deleted_at = Column(DateTime, nullable=True, index=True)
    next_run_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, nullable=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "uid": self.uid,
            "project_id": self.project_id,
            "agent_slug": self.agent_slug,
            "name": self.name,
            "prompt": self.prompt,
            "tool_approval_mode": self.tool_approval_mode,
            "model_spec": self.model_spec,
            "cron_expression": self.cron_expression,
            "timezone": self.timezone,
            "enabled": bool(self.enabled),
            "deleted_at": format_utc_datetime(self.deleted_at),
            "next_run_at": format_utc_datetime(self.next_run_at),
            "created_at": format_utc_datetime(self.created_at),
            "updated_at": format_utc_datetime(self.updated_at),
        }


class ScheduledAgentRun(Base):
    """一次定时或手动触发意图，保存配置快照并关联统一 Request。"""

    __tablename__ = "scheduled_agent_runs"
    __table_args__ = (
        UniqueConstraint("job_id", "occurrence_key", name="uq_scheduled_agent_runs_job_occurrence"),
        UniqueConstraint("request_id", name="uq_scheduled_agent_runs_request"),
        UniqueConstraint("thread_id", name="uq_scheduled_agent_runs_thread"),
        Index("ix_scheduled_agent_runs_job_created", "job_id", "created_at"),
        Index("ix_scheduled_agent_runs_dispatching", "status", "created_at"),
    )

    id = Column(String(64), primary_key=True)
    job_id = Column(
        String(64),
        ForeignKey("scheduled_agent_jobs.id", ondelete="CASCADE"),
        nullable=False,
    )
    request_id = Column(String(64), nullable=False)
    thread_id = Column(String(64), nullable=False)
    trigger = Column(String(16), nullable=False, default="scheduled")
    occurrence_key = Column(String(128), nullable=False)
    scheduled_for = Column(DateTime, nullable=False)
    project_id = Column(String(64), nullable=False)
    agent_slug = Column(String(64), nullable=False)
    conversation_title = Column(String(255), nullable=False)
    prompt = Column(Text, nullable=False)
    tool_approval_mode = Column(String(32), nullable=False)
    model_spec = Column(String(512), nullable=True)
    status = Column(String(32), nullable=False, default="dispatching")
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "job_id": self.job_id,
            "request_id": self.request_id,
            "thread_id": self.thread_id,
            "trigger": self.trigger,
            "scheduled_for": format_utc_datetime(self.scheduled_for),
            "status": self.status,
            "run_id": None,
            "error_message": self.error_message,
            "created_at": format_utc_datetime(self.created_at),
            "completed_at": None,
        }


class APIKey(Base):
    """API Key 模型"""

    __tablename__ = "api_keys"

    id = Column(Integer, primary_key=True, autoincrement=True)
    key_hash = Column(String(64), nullable=False, unique=True, index=True)
    key_prefix = Column(String(16), nullable=False)
    request_id = Column(String(64), nullable=True, unique=True, index=True)
    intent_hash = Column(String(64), nullable=True)
    name = Column(String(100), nullable=False)

    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=True, index=True)

    expires_at = Column(DateTime, nullable=True)
    is_enabled = Column(Boolean, nullable=False, default=True)
    revoked_at = Column(DateTime, nullable=True, index=True)
    last_used_at = Column(DateTime, nullable=True)

    created_by = Column(String(64), nullable=False)
    created_at = Column(DateTime, default=utc_now_naive)

    # 关联
    user = relationship("User", back_populates="api_keys")
    department = relationship("Department")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "key_prefix": self.key_prefix,
            "name": self.name,
            "user_id": self.user_id,
            "department_id": self.department_id,
            "expires_at": format_utc_datetime(self.expires_at),
            "is_enabled": bool(self.is_enabled),
            "last_used_at": format_utc_datetime(self.last_used_at),
            "created_by": self.created_by,
            "created_at": format_utc_datetime(self.created_at),
        }

    def is_valid(self) -> bool:
        """检查 Key 是否有效"""
        if not self.is_enabled:
            return False
        if self.revoked_at is not None:
            return False
        if self.expires_at and utc_now_naive() > self.expires_at:
            return False
        return True


class PlaneAccountLink(Base):
    """Plane(OpenEVA) 账户与本方账户的绑定记录。"""

    __tablename__ = "plane_account_links"

    id = Column(Integer, primary_key=True, autoincrement=True)
    # Plane 侧生成的稳定绑定 ID（如 "plane-{workspace}-{user}" 或 "plane-self-{pid}"）
    account_link_id = Column(String(128), nullable=False, unique=True, index=True)
    plane_workspace_id = Column(String(128), nullable=False, default="", index=True)
    plane_user_id = Column(String(128), nullable=False, index=True)
    synlora_user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    # 历史委托身份（如 "plane-ws-{ws}-user-{user}"），用于别名会话可见性
    delegated_subject = Column(String(255), nullable=False, default="")
    # 绑定核心方：ai4ms=OpenEVA 登录收敛到本方账户；plane=只合并会话可见性
    core = Column(String(16), nullable=False, default="ai4ms")
    plane_email = Column(String(255), nullable=True)
    synlora_username = Column(String(255), nullable=False, default="")
    # 记录来源：repair=Plane 补账命令；self=用户自服务绑定
    source = Column(String(16), nullable=False, default="repair")
    created_at = Column(DateTime, default=utc_now_naive)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive)

    user = relationship("User")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "account_link_id": self.account_link_id,
            "plane_workspace_id": self.plane_workspace_id,
            "plane_user_id": self.plane_user_id,
            "synlora_user_id": self.synlora_user_id,
            "delegated_subject": self.delegated_subject,
            "core": self.core,
            "plane_email": self.plane_email,
            "synlora_username": self.synlora_username,
            "source": self.source,
            "created_at": format_utc_datetime(self.created_at),
            "updated_at": format_utc_datetime(self.updated_at),
        }


class PlaneCompatRun(Base):
    """Plane 兼容层稳定 run 映射（v1 run id ↔ 当前内部 AgentRun）。"""

    __tablename__ = "plane_compat_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    # 兼容层对外稳定 run id（= 提交时的 request_id）；审批 resume 后内部 run 变化但对外不变
    v1_run_id = Column(String(64), nullable=False, unique=True, index=True)
    thread_id = Column(String(64), nullable=False, index=True)
    uid = Column(String(64), nullable=False, index=True)
    # Plane Agent Dock 的 run UUID（对账键，非 Plane 提交为空）
    external_run_id = Column(String(128), nullable=True)
    # 当前内部 AgentRun id；resume 后更新
    current_run_id = Column(String(64), nullable=True)
    label = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=utc_now_naive)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive)


class PlaneSessionEvent(Base):
    """Plane 兼容层会话事件 durable 投影（session 级单调 seq）。"""

    __tablename__ = "plane_session_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    thread_id = Column(String(64), nullable=False, index=True)
    seq = Column(BigInteger, nullable=False)
    event_type = Column(String(32), nullable=False)
    # v1 run id（跨内部 resume 保持稳定）
    run_id = Column(String(64), nullable=False)
    # 幂等源键（内部 run 事件 seq 或提交键），防并发投影重复落库
    source_key = Column(String(160), nullable=True)
    payload = Column(JSON, nullable=False, default=dict)
    ts = Column(DateTime(timezone=True), nullable=False, default=utc_now)

    __table_args__ = (Index("uq_plane_session_events_thread_seq", thread_id, seq, unique=True),)


class PlaneArtifactDelivery(Base):
    """Plane 课题 Workspace 交付幂等记录（不含文件字节）。"""

    __tablename__ = "plane_artifact_deliveries"

    id = Column(Integer, primary_key=True, autoincrement=True)
    thread_id = Column(String(64), nullable=False)
    run_id = Column(String(64), nullable=False)
    source_path = Column(String(1024), nullable=False)
    file_name = Column(String(255), nullable=False)
    size = Column(BigInteger, nullable=False)
    sha256 = Column(String(64), nullable=False)
    transfer_id = Column(String(64), nullable=True)
    state = Column(String(32), nullable=False, default="PENDING")
    result = Column(JSON_VALUE, nullable=False, default=dict)
    error_code = Column(String(128), nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=utc_now_naive)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive)

    __table_args__ = (
        Index("uq_plane_artifact_deliveries", "thread_id", "sha256", "source_path", unique=True),
        Index("ix_plane_artifact_deliveries_thread_state", "thread_id", "state"),
    )


class PlaneRwsRun(Base):
    """Plane RWS 共享执行回执投影（不含短期令牌）。"""

    __tablename__ = "plane_rws_runs"

    run_id = Column(String(128), primary_key=True)
    study_id = Column(String(64), nullable=False, default="")
    working_copy_id = Column(String(64), nullable=False, default="")
    grant_id = Column(String(160), nullable=False, default="")
    branch = Column(String(255), nullable=False, default="")
    execution_workspace = Column(Text, nullable=False, default="")
    execution_assets = Column(Text, nullable=False, default="")
    ok = Column(Boolean, nullable=False, default=False)
    content = Column(Text, nullable=False, default="")
    changed_paths = Column(JSON_VALUE, nullable=False, default=list)
    outputs = Column(JSON_VALUE, nullable=False, default=dict)
    plane_receipt = Column(JSON_VALUE, nullable=False, default=dict)
    created_at = Column(DateTime, default=utc_now_naive)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive)

    def to_dict(self) -> dict[str, Any]:
        """老平台口径的回执投影；时间字段为 epoch 秒。"""
        return {
            "run_id": self.run_id,
            "study_id": self.study_id,
            "working_copy_id": self.working_copy_id,
            "grant_id": self.grant_id,
            "branch": self.branch,
            "execution_workspace": self.execution_workspace,
            "execution_assets": self.execution_assets,
            "ok": bool(self.ok),
            "content": self.content,
            "changed_paths": self.changed_paths or [],
            "outputs": self.outputs or {},
            "plane_receipt": self.plane_receipt or {},
            "created_at": _naive_utc_epoch(self.created_at),
            "updated_at": _naive_utc_epoch(self.updated_at),
        }


def _naive_utc_epoch(value: datetime | None) -> float:
    """把 naive UTC 时间转为 epoch 秒；空值取当前时间。"""
    moment = value or utc_now_naive()
    return moment.replace(tzinfo=UTC).timestamp()


class CLIAuthSession(Base):
    """CLI 浏览器授权会话。"""

    __tablename__ = "cli_auth_sessions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    device_code_hash = Column(String(64), nullable=False, unique=True, index=True)
    user_code = Column(String(16), nullable=False, unique=True, index=True)
    status = Column(String(32), nullable=False, default="pending", index=True)
    key_name = Column(String(100), nullable=False)

    approved_user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    api_key_id = Column(Integer, ForeignKey("api_keys.id"), nullable=True, index=True)

    created_at = Column(DateTime, default=utc_now_naive, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    approved_at = Column(DateTime, nullable=True)
    consumed_at = Column(DateTime, nullable=True)

    approved_user = relationship("User")
    api_key = relationship("APIKey")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "user_code": self.user_code,
            "status": self.status,
            "key_name": self.key_name,
            "approved_user_id": self.approved_user_id,
            "api_key_id": self.api_key_id,
            "created_at": format_utc_datetime(self.created_at),
            "expires_at": format_utc_datetime(self.expires_at),
            "approved_at": format_utc_datetime(self.approved_at),
            "consumed_at": format_utc_datetime(self.consumed_at),
        }


class AgentRun(Base):
    """AgentRun table - 运行任务表"""

    __tablename__ = "agent_runs"

    id = Column(String(64), primary_key=True, comment="Run ID (UUID)")
    conversation_thread_id = Column(String(64), index=True, nullable=False, comment="Conversation thread ID snapshot")
    runtime_scope_id = Column(String(64), index=True, nullable=False, comment="Root conversation runtime scope")
    runtime_cleanup_pending = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
        index=True,
        comment="Root terminal Run still owns execution runtime cleanup",
    )
    agent_slug = Column(String(64), index=True, nullable=False, comment="Agent slug")
    uid = Column(String(64), index=True, nullable=False, comment="UID")
    status = Column(
        String(32),
        index=True,
        nullable=False,
        default="pending",
        comment="Run status: pending/running/completed/failed/cancel_requested/cancelled/interrupted",
    )
    request_id = Column(String(64), unique=True, index=True, nullable=False, comment="Idempotency request ID")
    source = Column(String(32), nullable=False, default="chat", comment="Run source snapshot")
    channel = Column(String(32), nullable=False, default="web", comment="Run channel snapshot")
    external_id = Column(String(128), nullable=True, index=True, comment="Source-specific external ID snapshot")
    origin_metadata = Column(JSON, nullable=False, default=dict, comment="Immutable origin metadata snapshot")
    conversation_id = Column(
        Integer, ForeignKey("conversations.id"), nullable=True, index=True, comment="Conversation ID"
    )
    created_by_run_id = Column(String(64), nullable=True, index=True, comment="Run that created this run")
    subagent_thread_relation_id = Column(
        Integer,
        ForeignKey("subagent_threads.id"),
        nullable=True,
        index=True,
        comment="Subagent thread relation record ID",
    )
    run_type = Column(
        String(32),
        nullable=False,
        default="chat",
        comment="Run type: chat/resume/subagent/bot",
    )
    input_message_id = Column(Integer, nullable=True, comment="Input message ID")
    output_message_id = Column(Integer, nullable=True, comment="Output message ID")
    input_payload = Column(JSON, nullable=False, default=dict, comment="Original input payload")
    token_usage = Column(JSON_VALUE, nullable=False, default=dict, comment="Run token usage grouped by model")
    langfuse_trace_id = Column(String(64), nullable=True, comment="Langfuse trace ID")
    error_type = Column(String(64), nullable=True, comment="Error type")
    error_message = Column(Text, nullable=True, comment="Error message")
    worker_id = Column(String(128), nullable=True, comment="稳定 worker identity 与 attempt UUID 组成的 owner token")
    heartbeat_at = Column(DateTime, nullable=True, comment="当前 owner 最近一次成功续租时间")
    lease_expires_at = Column(DateTime, nullable=True, comment="当前执行 ownership 的到期时间")
    manifest = Column(
        JSON_VALUE,
        nullable=True,
        comment="首次执行前固化的运行清单（脱敏）；NULL 表示历史 Run 未知，不从当前配置反推",
    )
    manifest_fingerprint = Column(String(64), nullable=True, comment="运行清单规范化 JSON 的 SHA-256 指纹")
    manifest_recorded_at = Column(DateTime, nullable=True, comment="运行清单固化时间")
    bot_interaction_kind = Column(String(32), nullable=True, comment="Run 自己拥有的待处理交互类型")
    bot_interaction_revision = Column(Integer, nullable=True, comment="Run 交互修订号")
    bot_interaction_expires_at = Column(DateTime, nullable=True, comment="Run 交互期限")
    bot_interaction_idempotency_key = Column(String(128), nullable=True, comment="Run 交互稳定幂等键")
    bot_interaction_payload = Column(
        JSON_VALUE,
        nullable=True,
        comment="与 Run 同源的交互载荷；不包含业务命令或 Provider 凭据",
    )
    started_at = Column(DateTime, nullable=True, comment="Start time")
    prepared_at = Column(DateTime, nullable=True, comment="当前 Run 首次完成模型调用前准备的时间")
    first_model_request_at = Column(DateTime, nullable=True, comment="当前 Run 首次进入模型供应商请求前的时间")
    first_output_at = Column(DateTime, nullable=True, comment="当前 Run 首次产生非空模型语义输出的时间")
    finished_at = Column(DateTime, nullable=True, comment="Finish time")
    created_at = Column(DateTime, default=utc_now_naive, comment="Creation time")
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, comment="Update time")

    __table_args__ = (
        CheckConstraint(
            AGENT_RUN_SHAPE_CONSTRAINT_SQL,
            name=AGENT_RUN_SHAPE_CONSTRAINT_NAME,
        ),
        CheckConstraint(
            AGENT_RUN_BOT_INTERACTION_CONSTRAINT_SQL,
            name=AGENT_RUN_BOT_INTERACTION_CONSTRAINT_NAME,
        ),
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "conversation_thread_id": self.conversation_thread_id,
            "runtime_scope_id": self.runtime_scope_id,
            "runtime_cleanup_pending": bool(self.runtime_cleanup_pending),
            "agent_slug": self.agent_slug,
            "uid": self.uid,
            "status": self.status,
            "request_id": self.request_id,
            "source": self.source,
            "channel": self.channel,
            "external_id": self.external_id,
            "origin_metadata": self.origin_metadata or {},
            "conversation_id": self.conversation_id,
            "created_by_run_id": self.created_by_run_id,
            "subagent_thread_relation_id": self.subagent_thread_relation_id,
            "run_type": self.run_type,
            "input_message_id": self.input_message_id,
            "output_message_id": self.output_message_id,
            "input_payload": self.input_payload or {},
            "token_usage": self.token_usage or {},
            "langfuse_trace_id": self.langfuse_trace_id,
            "error_type": self.error_type,
            "error_message": self.error_message,
            "manifest": self.manifest,
            "manifest_fingerprint": self.manifest_fingerprint,
            "started_at": format_utc_datetime(self.started_at),
            "prepared_at": format_utc_datetime(self.prepared_at),
            "first_model_request_at": format_utc_datetime(self.first_model_request_at),
            "first_output_at": format_utc_datetime(self.first_output_at),
            "finished_at": format_utc_datetime(self.finished_at),
            "created_at": format_utc_datetime(self.created_at),
            "updated_at": format_utc_datetime(self.updated_at),
            "timing": build_agent_run_timing(
                created_at=self.created_at,
                started_at=self.started_at,
                prepared_at=self.prepared_at,
                first_output_at=self.first_output_at,
                finished_at=self.finished_at,
                first_model_request_at=self.first_model_request_at,
            ),
        }


Index(
    "uq_agent_runs_one_active_per_thread",
    AgentRun.uid,
    AgentRun.agent_slug,
    AgentRun.conversation_thread_id,
    unique=True,
    postgresql_where=AgentRun.status.notin_(AGENT_RUN_TERMINAL_STATUSES),
    sqlite_where=AgentRun.status.notin_(AGENT_RUN_TERMINAL_STATUSES),
)
Index("ix_agent_runs_status_lease_expires", AgentRun.status, AgentRun.lease_expires_at)


class AgentRunAttempt(Base):
    """AgentRunAttempt table - 单次执行占有的不可变事实记录。

    每当 worker 取得 Run 执行所有权时创建一条记录，(run_id, attempt_no) 唯一约束
    保证同一 Run 内序号唯一。终止事实（outcome/error/finished_at）写入后不得改写；
    AgentRun 保存面向业务查询的聚合状态，本表是执行历史与失败事实的 Owner。
    """

    __tablename__ = "agent_run_attempts"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="Primary key")
    run_id = Column(
        String(64),
        ForeignKey("agent_runs.id", ondelete="CASCADE"),
        nullable=False,
        comment="Owning run ID（组合索引以 run_id 开头，无需独立索引）",
    )
    attempt_no = Column(Integer, nullable=False, comment="Run 内递增的执行序号")
    worker_id = Column(String(128), nullable=False, comment="取得执行所有权的 owner token")
    started_at = Column(DateTime, nullable=False, comment="取得执行所有权时间")
    heartbeat_at = Column(DateTime, nullable=True, comment="本 attempt 最近一次续租时间")
    lease_expires_at = Column(DateTime, nullable=True, comment="本 attempt 最近一次租约到期时间")
    finished_at = Column(DateTime, nullable=True, comment="执行占有结束时间；NULL 表示仍开放")
    outcome = Column(
        String(32),
        nullable=True,
        comment="终止事实: completed/failed/cancelled/interrupted/retry_released/lease_expired",
    )
    error_type = Column(String(64), nullable=True, comment="失败时的结构化错误分类")
    error_message = Column(Text, nullable=True, comment="失败时的错误摘要")
    created_at = Column(DateTime, default=utc_now_naive, comment="Creation time")
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, comment="Update time")

    __table_args__ = (
        UniqueConstraint("run_id", "attempt_no", name="uq_agent_run_attempts_run_attempt_no"),
        Index("ix_agent_run_attempts_open", "run_id", "finished_at"),
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "run_id": self.run_id,
            "attempt_no": self.attempt_no,
            "worker_id": self.worker_id,
            "started_at": format_utc_datetime(self.started_at),
            "heartbeat_at": format_utc_datetime(self.heartbeat_at),
            "lease_expires_at": format_utc_datetime(self.lease_expires_at),
            "finished_at": format_utc_datetime(self.finished_at),
            "outcome": self.outcome,
            "error_type": self.error_type,
            "error_message": self.error_message,
            "created_at": format_utc_datetime(self.created_at),
            "updated_at": format_utc_datetime(self.updated_at),
        }


class AgentRunRequest(Base):
    """AgentRunRequest table - 智能体线程请求队列表。

    表示一次用户/外部请求；派发后由对应 AgentRun 表达执行状态。
    外部统一以 request_id 作为幂等键引用；id 为自增主键，仅用于 FIFO 排序。
    """

    __tablename__ = "agent_run_requests"

    id = Column(Integer, primary_key=True, autoincrement=True, comment="Primary key")
    request_id = Column(String(64), unique=True, index=True, nullable=False, comment="幂等请求 ID")
    uid = Column(String(64), nullable=False, comment="UID")
    agent_slug = Column(String(64), nullable=False, comment="Agent slug")
    conversation_thread_id = Column(String(64), nullable=False, comment="Conversation thread ID")
    source = Column(String(32), nullable=False, default="chat", comment="请求来源: chat/agent_call/eval")
    channel = Column(String(32), nullable=False, default="web", comment="请求通道: web/api/im/internal")
    external_id = Column(String(128), nullable=True, index=True, comment="来源侧消息或调用 ID")
    origin_metadata = Column(JSON, nullable=False, default=dict, comment="来源 metadata 快照")
    queue_policy = Column(
        String(16),
        nullable=False,
        default="enqueue",
        comment="排队策略: enqueue/reject/steer",
    )
    status = Column(
        String(32),
        nullable=False,
        default="queued",
        comment="请求状态: queued/dispatched/cancelled/rejected/failed",
    )
    input_message_id = Column(Integer, ForeignKey("messages.id"), nullable=False, comment="关联输入消息 ID")
    dispatched_run_id = Column(String(64), ForeignKey("agent_runs.id"), nullable=True, comment="已派发的 AgentRun ID")
    input_payload = Column(
        JSON, nullable=False, default=dict, comment="接入时解析的模型与审批配置；消息由 input_message_id 关联"
    )
    error_message = Column(Text, nullable=True, comment="rejected/failed 时的错误信息")
    created_at = Column(DateTime, nullable=False, default=utc_now_naive, comment="创建时间")
    dispatched_at = Column(DateTime, nullable=True, comment="派发时间")
    updated_at = Column(
        DateTime,
        nullable=False,
        default=utc_now_naive,
        onupdate=utc_now_naive,
        comment="更新时间",
    )

    # Relationships
    input_message = relationship("Message", foreign_keys=[input_message_id])
    dispatched_run = relationship("AgentRun", foreign_keys=[dispatched_run_id])

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "uid": self.uid,
            "agent_slug": self.agent_slug,
            "thread_id": self.conversation_thread_id,
            "source": self.source,
            "channel": self.channel,
            "external_id": self.external_id,
            "origin_metadata": self.origin_metadata or {},
            "queue_policy": self.queue_policy,
            "status": self.status,
            "input_message_id": self.input_message_id,
            "dispatched_run_id": self.dispatched_run_id,
            "error_message": self.error_message,
            "created_at": format_utc_datetime(self.created_at),
            "dispatched_at": format_utc_datetime(self.dispatched_at),
            "updated_at": format_utc_datetime(self.updated_at),
        }


Index(
    "ix_agent_run_requests_queue",
    AgentRunRequest.uid,
    AgentRunRequest.agent_slug,
    AgentRunRequest.conversation_thread_id,
    AgentRunRequest.status,
    AgentRunRequest.created_at,
    AgentRunRequest.id,
)


class BotInstance(Base):
    """一次「启用」：可见性、谁能问、开关与配额；事项、自动化与记忆都归实例所有。"""

    __tablename__ = "bot_instances"
    __table_args__ = (
        UniqueConstraint("bot_slug", "scope_key", "plane_workspace_key", name="uq_bot_instances_scope"),
        UniqueConstraint("creation_request_id", name="uq_bot_instances_creation_request"),
        Index("ix_bot_instances_owner_status", "owner_uid", "status"),
        Index("ix_bot_instances_workspace_status", "plane_workspace_id", "status"),
    )

    id = Column(String(64), primary_key=True, comment="实例 UUID")
    bot_slug = Column(String(64), nullable=False, index=True)
    manifest_revision = Column(String(64), nullable=False, default="")
    manifest_snapshot = Column(JSON_VALUE, nullable=False, default=dict)
    visibility = Column(String(16), nullable=False, comment="personal/team/workspace")
    # 唯一性作用域键：个人 user:<uid>、团队 team:<名单摘要>、工作区 workspace
    scope_key = Column(String(160), nullable=False)
    owner_uid = Column(String(64), ForeignKey("users.uid", ondelete="CASCADE"), nullable=False, index=True)
    team_department_ids = Column(JSON_VALUE, nullable=False, default=list)
    team_user_uids = Column(JSON_VALUE, nullable=False, default=list)
    team_org_unit_ids = Column(JSON_VALUE, nullable=False, default=list, comment="可见范围引用的 Plane 科研小组")
    team_all_workspace = Column(Boolean, nullable=False, default=False, comment="团队实例覆盖工作区全部活跃用户")
    team_member_uids = Column(JSON_VALUE, nullable=False, default=list, comment="范围快照：解析后的 Synlora uid 列表")
    scope_revision = Column(Integer, nullable=False, default=0, comment="范围快照版本")
    scope_refreshed_at = Column(DateTime, nullable=True, comment="范围快照最近刷新时间")
    scope_pending = Column(Boolean, nullable=False, default=False, comment="范围待审批生效，期间仅 owner 可见")
    plane_workspace_id = Column(String(64), nullable=True, index=True)
    plane_workspace_key = Column(String(64), nullable=False, default="")
    plane_workspace_slug = Column(String(128), nullable=False, default="")
    plane_ask_scope = Column(String(16), nullable=False, default="")
    plane_ask_user_ids = Column(JSON_VALUE, nullable=False, default=list)
    status = Column(String(24), nullable=False, default="PENDING_BINDING")
    pending_binding_since = Column(DateTime, nullable=True, comment="最近一次进入 PENDING_BINDING 的时间")
    invalid_reason = Column(String(32), nullable=False, default="")
    binding_error = Column(String(48), nullable=False, default="", comment="最近一次接入失败原因")
    archived_at = Column(DateTime, nullable=True, comment="用户移除实例的时间；历史与记忆继续保留")
    approval_mode = Column(String(24), nullable=True)
    memory_enabled = Column(Boolean, nullable=False, default=False)
    look_around_enabled = Column(Boolean, nullable=False, default=False)
    memory_upkeep_enabled = Column(Boolean, nullable=False, default=False)
    concurrency_limit = Column(Integer, nullable=False, default=2)
    daily_unattended_limit = Column(Integer, nullable=False, default=20)
    display_name = Column(String(255), nullable=False, default="")
    display_avatar = Column(JSON_VALUE, nullable=False, default=dict)
    # 实例级通知与升级覆盖值；声明默认值在序列化时合并。
    notification_config = Column(JSON_VALUE, nullable=False, default=dict)
    revision = Column(Integer, nullable=False, default=1)
    creation_request_id = Column(String(64), nullable=False)
    creation_intent_hash = Column(String(64), nullable=False, default="")
    # 最近一次设置变更的幂等键与载荷摘要：重放返回同一结果，复用键改载荷返回 409。
    last_request_id = Column(String(64), nullable=True)
    last_intent_hash = Column(String(64), nullable=False, default="")
    last_activity_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, nullable=False)


class BotScopeApprovalRequest(Base):
    """团队实例可见范围的审批申请：目标范围、理由与裁决。"""

    __tablename__ = "bot_scope_approval_requests"
    __table_args__ = (
        UniqueConstraint("request_id", name="uq_bot_scope_approval_requests_request"),
        Index("ix_bot_scope_approval_instance_status", "instance_id", "status"),
        Index(
            "uq_bot_scope_approval_requests_pending",
            "instance_id",
            unique=True,
            postgresql_where=text("status = 'PENDING'"),
        ),
    )

    id = Column(String(64), primary_key=True, comment="申请 UUID")
    request_id = Column(String(64), nullable=False, comment="幂等键：同键重放返回原申请")
    instance_id = Column(
        String(64),
        ForeignKey("bot_instances.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    requester_uid = Column(String(64), nullable=False)
    requested_org_unit_ids = Column(JSON_VALUE, nullable=False, default=list)
    requested_all_workspace = Column(Boolean, nullable=False, default=False)
    reason = Column(Text, nullable=False, default="")
    status = Column(
        String(16),
        nullable=False,
        default="PENDING",
        comment="PENDING/APPROVED/REJECTED/SUPERSEDED",
    )
    reviewer_uid = Column(String(64), nullable=True)
    decision_note = Column(Text, nullable=False, default="")
    decided_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, nullable=False)


class BotDefinitionRevision(Base):
    """Bot 定义（Agent 已发布声明）的一份修订快照，供实例钉住、升级与回滚。"""

    __tablename__ = "bot_definition_revisions"
    __table_args__ = (
        UniqueConstraint("agent_slug", "revision", name="uq_bot_definition_revision"),
        Index("ix_bot_definition_revision_slug_published", "agent_slug", "published_at"),
    )

    id = Column(String(64), primary_key=True, comment="修订记录 UUID")
    agent_slug = Column(String(64), nullable=False, index=True)
    revision = Column(String(64), nullable=False, comment="声明内容哈希")
    declaration = Column(JSON_VALUE, nullable=False, default=dict)
    source = Column(String(32), nullable=False, default="publish")
    published_by = Column(String(64), nullable=True)
    published_at = Column(DateTime, default=utc_now_naive, nullable=False)


class BotItem(Base):
    """实例的一本账：一次运行对应一条事项。"""

    __tablename__ = "bot_items"
    __table_args__ = (
        UniqueConstraint("creation_request_id", name="uq_bot_items_creation_request"),
        Index("ix_bot_items_instance_status_updated", "instance_id", "status", "updated_at"),
        Index("ix_bot_items_instance_dedup", "instance_id", "dedup_key", "created_at"),
        Index("ix_bot_items_run", "run_id"),
    )

    id = Column(String(64), primary_key=True, comment="事项 UUID")
    instance_id = Column(
        String(64),
        ForeignKey("bot_instances.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status = Column(String(16), nullable=False, default="PLANNED")
    source = Column(String(16), nullable=False, comment="DISPATCH/SCHEDULE/EVENT/LOOK_AROUND/MEMORY_UPKEEP")
    title = Column(String(255), nullable=False, default="")
    summary = Column(Text, nullable=True)
    intent = Column(Text, nullable=True)
    done_means = Column(Text, nullable=True, comment="完成标准：事项怎样才算做完")
    close_note = Column(Text, nullable=True, comment="关闭说明：取消、忽略或收尾时的人工备注")
    requester = Column(JSON_VALUE, nullable=False, default=dict)
    run_id = Column(String(64), nullable=True)
    thread_id = Column(String(64), nullable=True)
    bot_thread_id = Column(
        String(64),
        ForeignKey("bot_threads.id", ondelete="SET NULL", name="fk_bot_items_bot_thread_id"),
        nullable=True,
        index=True,
        comment="持续协作 Thread；旧 thread_id 继续保存执行会话标识",
    )
    run_status = Column(
        String(32),
        nullable=True,
        comment="DEPRECATED：仅保留旧响应兼容，新写入只来自 AgentRun 的派生投影",
    )
    decision = Column(JSON_VALUE, nullable=True)
    answer = Column(JSON_VALUE, nullable=True)
    result = Column(JSON_VALUE, nullable=True)
    evidence_refs = Column(JSON_VALUE, nullable=False, default=list)
    dedup_key = Column(String(190), nullable=True)
    creation_request_id = Column(String(64), nullable=False)
    closed_reason = Column(String(24), nullable=True)
    closed_at = Column(DateTime, nullable=True)
    start_error_code = Column(String(64), nullable=True, comment="运行创建失败的稳定错误码；成功起跑后为空")
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, nullable=False)


class BotItemEvent(Base):
    """事项事件流：全局单调 seq，追加只记；Plane 按 seq 消费。"""

    __tablename__ = "bot_item_events"
    __table_args__ = (
        Index("ix_bot_item_events_instance_seq", "instance_id", "seq"),
        Index("ix_bot_item_events_item_seq", "item_id", "seq"),
        UniqueConstraint("source_key", name="uq_bot_item_events_source_key"),
    )

    seq = Column(BigInteger, primary_key=True, autoincrement=True, comment="全局单调序号")
    item_id = Column(
        String(64),
        ForeignKey("bot_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    instance_id = Column(
        String(64),
        ForeignKey("bot_instances.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    type = Column(String(32), nullable=False)
    payload = Column(JSON_VALUE, nullable=False, default=dict)
    # 投影幂等源键；为空表示非投影写入（业务动作直接追加）。
    source_key = Column(String(190), nullable=True)
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)


class BotAutomation(Base):
    """实例的自动化：定时、事件、四处看看与夜间记忆整理。"""

    __tablename__ = "bot_automations"
    __table_args__ = (
        UniqueConstraint("creation_request_id", name="uq_bot_automations_creation_request"),
        Index("ix_bot_automations_due", "enabled", "next_run_at"),
        Index("ix_bot_automations_instance_kind", "instance_id", "kind"),
    )

    id = Column(String(64), primary_key=True, comment="自动化 UUID")
    instance_id = Column(
        String(64),
        ForeignKey("bot_instances.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    kind = Column(String(16), nullable=False, comment="SCHEDULE/EVENT/LOOK_AROUND/MEMORY_UPKEEP")
    schedule = Column(JSON_VALUE, nullable=True)
    params = Column(JSON_VALUE, nullable=False, default=dict)
    events = Column(JSON_VALUE, nullable=False, default=list)
    enabled = Column(Boolean, nullable=False, default=True)
    next_run_at = Column(DateTime, nullable=True)
    last_item_id = Column(String(64), nullable=True)
    last_status = Column(String(32), nullable=True)
    last_run_at = Column(DateTime, nullable=True)
    revision = Column(Integer, nullable=False, default=1)
    creation_request_id = Column(String(64), nullable=False)
    last_request_id = Column(String(64), nullable=True)
    last_intent_hash = Column(String(64), nullable=False, default="")
    bot_thread_id = Column(
        String(64),
        ForeignKey("bot_threads.id", ondelete="SET NULL", name="fk_bot_automations_bot_thread_id"),
        nullable=True,
        index=True,
        comment="自动化持续协作 Thread；旧自动化为空并在首次新运行时补建",
    )
    task_brief = Column(JSON_VALUE, nullable=True, comment="自动运行预绑定的规范 TaskBrief")
    declared_capabilities = Column(JSON_VALUE, nullable=False, default=list)
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, nullable=False)


class BotMemory(Base):
    """实例级记忆正文：每实例一行，每次写入产生新修订。"""

    __tablename__ = "bot_memories"

    instance_id = Column(
        String(64),
        ForeignKey("bot_instances.id", ondelete="CASCADE"),
        primary_key=True,
    )
    content = Column(Text, nullable=False, default="")
    revision = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, nullable=False)


class BotMemoryRevision(Base):
    """记忆修订历史：追加只记，可撤销到任一修订。"""

    __tablename__ = "bot_memory_revisions"
    __table_args__ = (
        UniqueConstraint("instance_id", "revision", name="uq_bot_memory_revisions_instance_revision"),
        Index("ix_bot_memory_revisions_instance_revision", "instance_id", "revision"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    instance_id = Column(
        String(64),
        ForeignKey("bot_instances.id", ondelete="CASCADE"),
        nullable=False,
    )
    revision = Column(Integer, nullable=False)
    content = Column(Text, nullable=False, default="")
    author_kind = Column(String(16), nullable=False, default="owner", comment="owner/upkeep/bot")
    author_uid = Column(String(64), nullable=True)
    # 写入幂等键：同一 request_id 重放返回同一修订。
    request_id = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)


class BotOutboxCall(Base):
    """Bot 持久异步动作：Plane 调用与容量受限后的排队运行启动。"""

    __tablename__ = "bot_outbox_calls"
    __table_args__ = (Index("ix_bot_outbox_calls_due", "next_attempt_at"),)

    id = Column(String(96), primary_key=True, comment="稳定调用键")
    kind = Column(String(24), nullable=False)
    payload = Column(JSON_VALUE, nullable=False, default=dict)
    attempts = Column(Integer, nullable=False, default=0)
    next_attempt_at = Column(DateTime, nullable=False)
    last_error = Column(String(255), nullable=False, default="")
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, nullable=False)


class BotWorkspaceOperation(Base):
    """工作区 Bot 生命周期操作：同一 request_id 跨 Plane 与 Synlora 追踪阶段。"""

    __tablename__ = "bot_workspace_operations"
    __table_args__ = (
        Index("ix_bot_workspace_operations_instance", "instance_id", "updated_at"),
        Index("ix_bot_workspace_operations_workspace_phase", "workspace_id", "phase"),
    )

    request_id = Column(String(64), primary_key=True)
    workspace_id = Column(String(64), nullable=False, index=True)
    instance_id = Column(String(64), nullable=True, index=True)
    action = Column(String(16), nullable=False)
    actor_uid = Column(String(64), nullable=False)
    expected_revision = Column(Integer, nullable=True)
    request_hash = Column(String(64), nullable=False)
    phase = Column(String(32), nullable=False, default="started")
    plane_revision = Column(Integer, nullable=True)
    last_error = Column(String(64), nullable=False, default="")
    result = Column(JSON_VALUE, nullable=False, default=dict)
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, nullable=False)


class BotPlanImportRequest(Base):
    """旧计划导入/回滚请求的幂等结果；重放相同载荷返回原结果。"""

    __tablename__ = "bot_plan_import_requests"

    request_id = Column(String(64), primary_key=True)
    operation = Column(String(16), nullable=False, comment="import/rollback")
    request_hash = Column(String(64), nullable=False)
    result = Column(JSON_VALUE, nullable=False, default=dict)
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)


class BotPlanImport(Base):
    """旧定时计划到个人实例与 SCHEDULE 自动化的稳定映射。"""

    __tablename__ = "bot_plan_imports"
    __table_args__ = (
        UniqueConstraint("plan_id", name="uq_bot_plan_imports_plan"),
        UniqueConstraint("idempotency_key", name="uq_bot_plan_imports_idempotency"),
        Index("ix_bot_plan_imports_workspace", "plane_workspace_id"),
    )

    id = Column(String(64), primary_key=True, comment="导入映射 UUID")
    plan_id = Column(String(64), nullable=False, comment="Plane 旧计划稳定 UUID")
    idempotency_key = Column(String(96), nullable=False)
    source_digest = Column(String(64), nullable=False, comment="规范化旧计划载荷 SHA-256")
    plane_workspace_id = Column(String(64), nullable=False)
    creator_plane_user_id = Column(String(64), nullable=False)
    synlora_user_uid = Column(String(64), nullable=False)
    instance_id = Column(
        String(64),
        ForeignKey("bot_instances.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    automation_id = Column(
        String(64),
        ForeignKey("bot_automations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    status = Column(String(16), nullable=False, default="IMPORTED", comment="IMPORTED/ROLLED_BACK")
    rolled_back_at = Column(DateTime, nullable=True)
    restored_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, nullable=False)


class BotDispatchSample(Base):
    """派发准确率的人工抽检样本；只存标识、标签和稳定原因码。"""

    __tablename__ = "bot_dispatch_samples"
    __table_args__ = (Index("ix_bot_dispatch_samples_created", "created_at"),)

    id = Column(String(64), primary_key=True, comment="样本 UUID")
    item_id = Column(
        String(64),
        ForeignKey("bot_items.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    instance_id = Column(String(64), nullable=False, index=True)
    reviewer_uid = Column(String(64), nullable=False)
    label = Column(String(16), nullable=False, comment="accurate/inaccurate")
    reason_code = Column(String(32), nullable=False)
    request_id = Column(String(64), nullable=False, unique=True)
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)


class BotAlertState(Base):
    """告警的当前状态与最近一次聚合值，用于只在触发和恢复时切换。"""

    __tablename__ = "bot_alert_states"

    code = Column(String(64), primary_key=True)
    status = Column(String(16), nullable=False, default="OK", comment="OK/FIRING")
    observed_value = Column(JSON_VALUE, nullable=False, default=dict)
    threshold = Column(JSON_VALUE, nullable=False, default=dict)
    firing_since = Column(DateTime, nullable=True)
    resolved_at = Column(DateTime, nullable=True)
    observed_at = Column(DateTime, default=utc_now_naive, nullable=False)
    changed_at = Column(DateTime, default=utc_now_naive, nullable=False)


class BotRunContractRevision(Base):
    """Collaboration Run 的追加式不可变安全上下文修订。"""

    __tablename__ = "bot_run_contract_revisions"
    __table_args__ = (
        UniqueConstraint("run_id", "revision", name="uq_bot_run_contract_revision"),
        Index("ix_bot_run_contract_run_revision", "run_id", "revision"),
        Index("ix_bot_run_contract_item_created", "item_id", "created_at"),
    )

    id = Column(String(64), primary_key=True, comment="修订记录 UUID")
    run_id = Column(String(64), nullable=False, index=True)
    item_id = Column(String(64), nullable=False, index=True)
    instance_id = Column(String(64), nullable=False, index=True)
    workspace_id = Column(String(64), nullable=False, default="")
    revision = Column(Integer, nullable=False)
    catalog_revision = Column(String(128), nullable=False)
    policy_revision = Column(String(128), nullable=False)
    authorization_ref = Column(String(128), nullable=False)
    contract_digest = Column(String(64), nullable=False)
    contract_payload = Column(JSON_VALUE, nullable=False, default=dict)
    unattended = Column(Boolean, nullable=False, default=False)
    capability_versions = Column(JSON_VALUE, nullable=False, default=list)
    capability_descriptors = Column(JSON_VALUE, nullable=False, default=list)
    installed_rules = Column(JSON_VALUE, nullable=False, default=list)
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)


class BotCollaborationProposal(Base):
    """Synlora 对 Plane 领域提案的引用、展示投影与接受状态。"""

    __tablename__ = "bot_collaboration_proposals"
    __table_args__ = (
        UniqueConstraint("workspace_id", "proposal_id", name="uq_bot_collaboration_proposal"),
        Index("ix_bot_collaboration_proposal_item_status", "item_id", "status"),
        Index("ix_bot_collaboration_proposal_run", "run_id"),
    )

    id = Column(String(64), primary_key=True, comment="本地提案引用 UUID")
    workspace_id = Column(String(64), nullable=False)
    instance_id = Column(String(64), nullable=False)
    item_id = Column(String(64), nullable=False)
    run_id = Column(String(64), nullable=False)
    contract_revision_id = Column(String(64), nullable=False)
    contract_revision = Column(Integer, nullable=False)
    proposal_id = Column(String(64), nullable=False)
    proposal_version = Column(Integer, nullable=False, default=1)
    capability_id = Column(String(128), nullable=False)
    capability_version = Column(String(32), nullable=False)
    action_key = Column(String(128), nullable=False)
    target = Column(JSON_VALUE, nullable=False, default=dict)
    delivery = Column(JSON_VALUE, nullable=False, default=dict)
    input_digest = Column(String(64), nullable=False)
    policy_revision = Column(String(128), nullable=False)
    catalog_revision = Column(String(128), nullable=False)
    rule_version = Column(String(128), nullable=False)
    required_rules = Column(JSON_VALUE, nullable=False, default=list)
    actor_uid = Column(String(64), nullable=False)
    diff = Column(JSON_VALUE, nullable=False, default=dict)
    risk = Column(String(16), nullable=False, default="")
    reversible = Column(Boolean, nullable=False, default=False)
    status = Column(String(24), nullable=False, default="PROPOSED")
    confirmation_digest = Column(String(64), nullable=False)
    expires_at = Column(DateTime, nullable=False)
    result = Column(JSON_VALUE, nullable=True)
    failure = Column(JSON_VALUE, nullable=True)
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, nullable=False)


class BotExecutionAttempt(Base):
    """一次已接受提案的持久执行尝试与稳定幂等引用。"""

    __tablename__ = "bot_execution_attempts"
    __table_args__ = (
        UniqueConstraint("workspace_id", "proposal_id", name="uq_bot_execution_attempt_proposal"),
        UniqueConstraint("operation_id", name="uq_bot_execution_attempt_operation"),
        Index("ix_bot_execution_attempt_due", "status", "next_attempt_at"),
        Index("ix_bot_execution_attempt_run", "run_id"),
    )

    id = Column(String(64), primary_key=True, comment="执行尝试 UUID")
    workspace_id = Column(String(64), nullable=False)
    instance_id = Column(String(64), nullable=False)
    item_id = Column(String(64), nullable=False)
    run_id = Column(String(64), nullable=False)
    proposal_row_id = Column(String(64), nullable=False)
    proposal_id = Column(String(64), nullable=False)
    operation_id = Column(String(96), nullable=False)
    operation_fingerprint = Column(String(64), nullable=False)
    accept_request_id = Column(String(128), nullable=False)
    status = Column(String(24), nullable=False, default="QUEUED")
    attempts = Column(Integer, nullable=False, default=0)
    lease_owner = Column(String(128), nullable=True)
    lease_expires_at = Column(DateTime, nullable=True)
    next_attempt_at = Column(DateTime, nullable=False)
    last_error = Column(String(128), nullable=False, default="")
    result = Column(JSON_VALUE, nullable=True)
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, nullable=False)


class BotThread(Base):
    """持续协作的稳定 Thread；执行会话和 runtime scope 由各 Run 自己拥有。"""

    __tablename__ = "bot_threads"
    __table_args__ = (
        UniqueConstraint(
            "instance_id",
            "owner_uid",
            "creation_request_id",
            name="uq_bot_threads_creation_request",
        ),
        Index("ix_bot_threads_instance_owner_updated", "instance_id", "owner_uid", "updated_at"),
    )

    id = Column(String(64), primary_key=True, comment="Thread UUID")
    instance_id = Column(
        String(64),
        ForeignKey("bot_instances.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    owner_uid = Column(String(64), nullable=False, index=True, comment="Thread 所属用户 UID")
    plane_workspace_id = Column(String(64), nullable=False, default="", comment="创建时的 Plane 工作区快照")
    title = Column(String(255), nullable=False, default="")
    status = Column(String(16), nullable=False, default="ACTIVE", comment="ACTIVE/ARCHIVED")
    creation_request_id = Column(String(190), nullable=False, comment="Thread 创建幂等键")
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, nullable=False)


class BotTurn(Base):
    """Thread 中的一次真实用户输入；后台结果不会创建 Turn。"""

    __tablename__ = "bot_turns"
    __table_args__ = (
        UniqueConstraint("thread_id", "sequence", name="uq_bot_turns_thread_sequence"),
        UniqueConstraint("thread_id", "request_id", name="uq_bot_turns_thread_request"),
        CheckConstraint("sequence >= 1", name="ck_bot_turns_sequence"),
    )

    id = Column(String(64), primary_key=True, comment="Turn UUID")
    thread_id = Column(
        String(64),
        ForeignKey("bot_threads.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sequence = Column(Integer, nullable=False, comment="Thread 内从 1 开始的 Turn 序号")
    actor_uid = Column(String(64), nullable=False, comment="真实发起该 Turn 的用户 UID")
    channel = Column(String(32), nullable=False, default="web")
    request_id = Column(String(190), nullable=False, comment="Turn 创建幂等键")
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)


class BotTaskBrief(Base):
    """Turn 的唯一任务简报；载荷遵循 bot-collaboration.v1 TaskBrief。"""

    __tablename__ = "bot_task_briefs"

    turn_id = Column(
        String(64),
        ForeignKey("bot_turns.id", ondelete="CASCADE"),
        primary_key=True,
    )
    schema_id = Column(String(64), nullable=False, default="synlora-bot-collaboration.v1")
    payload = Column(JSON_VALUE, nullable=False, comment="规范 TaskBrief JSON")
    digest = Column(String(64), nullable=False, comment="规范 TaskBrief SHA-256")
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)


class BotRunLink(Base):
    """Run 到 Thread、Turn、触发来源和可选业务任务的显式关联。"""

    __tablename__ = "bot_run_links"
    __table_args__ = (
        CheckConstraint(
            "trigger_source IN "
            "('USER_TURN', 'USER_DECISION', 'AUTOMATION', 'EVENT', "
            "'LOOK_AROUND', 'MEMORY_UPKEEP', 'RETRY', 'RESULT')",
            name="ck_bot_run_links_trigger_source",
        ),
        CheckConstraint(
            "NOT (trigger_source IN "
            "('AUTOMATION', 'EVENT', 'LOOK_AROUND', 'MEMORY_UPKEEP', 'RETRY', 'RESULT') "
            "AND turn_id IS NOT NULL)",
            name="ck_bot_run_links_background_has_no_turn",
        ),
        CheckConstraint(
            "trigger_source <> 'USER_TURN' OR turn_id IS NOT NULL",
            name="ck_bot_run_links_user_turn_has_turn",
        ),
        Index("ix_bot_run_links_thread_created", "thread_id", "created_at"),
        Index("ix_bot_run_links_turn", "turn_id"),
        Index("ix_bot_run_links_task", "task_id"),
    )

    run_id = Column(
        String(64),
        ForeignKey("agent_runs.id", ondelete="CASCADE"),
        primary_key=True,
    )
    thread_id = Column(
        String(64),
        ForeignKey("bot_threads.id", ondelete="CASCADE"),
        nullable=False,
    )
    turn_id = Column(
        String(64),
        ForeignKey("bot_turns.id", ondelete="SET NULL"),
        nullable=True,
    )
    task_id = Column(
        String(64),
        ForeignKey("bot_items.id", ondelete="SET NULL"),
        nullable=True,
    )
    trigger_source = Column(String(32), nullable=False)
    trigger_ref = Column(String(190), nullable=True, comment="事件、提案或请求的稳定引用")
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)


class BotFinding(Base):
    """发现是不可变结果，只引用主体与证据，不包含可执行命令。"""

    __tablename__ = "bot_findings"
    __table_args__ = (
        UniqueConstraint("instance_id", "idempotency_key", name="uq_bot_findings_instance_key"),
        Index("ix_bot_findings_thread_created", "thread_id", "created_at"),
        Index("ix_bot_findings_run", "run_id"),
    )

    id = Column(String(64), primary_key=True, comment="Finding UUID")
    instance_id = Column(
        String(64),
        ForeignKey("bot_instances.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    thread_id = Column(
        String(64),
        ForeignKey("bot_threads.id", ondelete="SET NULL"),
        nullable=True,
    )
    run_id = Column(
        String(64),
        ForeignKey("agent_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    idempotency_key = Column(String(190), nullable=False)
    subject = Column(JSON_VALUE, nullable=True, comment="规范 ResourceRef；旧模型缺结构化主体时为空")
    subject_ref = Column(String(255), nullable=True, comment="兼容读取的纯文本主体引用")
    evidence_refs = Column(JSON_VALUE, nullable=False, default=list)
    title = Column(String(255), nullable=False, default="")
    description = Column(Text, nullable=False, default="")
    category = Column(String(64), nullable=False, default="")
    confidence = Column(Float, nullable=True)
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)


class BotDecision(Base):
    """业务问题、目标、交付、审阅人与提案接受/拒绝的唯一交互 Owner。"""

    __tablename__ = "bot_decisions"
    __table_args__ = (
        UniqueConstraint("instance_id", "request_id", name="uq_bot_decisions_instance_request"),
        Index(
            "uq_bot_decisions_resolution_request",
            "instance_id",
            "resolution_request_id",
            unique=True,
            postgresql_where=text("resolution_request_id IS NOT NULL"),
            sqlite_where=text("resolution_request_id IS NOT NULL"),
        ),
        CheckConstraint(
            "interaction_kind IN ('QUESTION', 'TARGET', 'DELIVERY', 'REVIEWER', 'PROPOSAL')",
            name="ck_bot_decisions_kind",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'ACCEPTED', 'REJECTED', 'EXPIRED', 'CANCELLED', 'SUPERSEDED')",
            name="ck_bot_decisions_status",
        ),
        CheckConstraint("revision >= 1", name="ck_bot_decisions_revision"),
        CheckConstraint(
            "resolution_request_id IS NULL OR status <> 'PENDING'",
            name="ck_bot_decisions_resolution_terminal",
        ),
        Index(
            "uq_bot_decisions_pending_subject",
            "instance_id",
            "interaction_kind",
            "subject_kind",
            "subject_id",
            unique=True,
            postgresql_where=text("status = 'PENDING'"),
            sqlite_where=text("status = 'PENDING'"),
        ),
        Index("ix_bot_decisions_thread_created", "thread_id", "created_at"),
        Index("ix_bot_decisions_run_status", "run_id", "status"),
    )

    id = Column(String(64), primary_key=True, comment="Decision UUID")
    instance_id = Column(
        String(64),
        ForeignKey("bot_instances.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    thread_id = Column(
        String(64),
        ForeignKey("bot_threads.id", ondelete="CASCADE"),
        nullable=False,
    )
    run_id = Column(
        String(64),
        ForeignKey("agent_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    turn_id = Column(
        String(64),
        ForeignKey("bot_turns.id", ondelete="SET NULL"),
        nullable=True,
    )
    interaction_kind = Column(String(24), nullable=False)
    subject_kind = Column(String(32), nullable=False)
    subject_id = Column(String(128), nullable=False)
    status = Column(String(16), nullable=False, default="PENDING")
    revision = Column(Integer, nullable=False, default=1)
    required_actor_uid = Column(String(64), nullable=False)
    request_id = Column(String(190), nullable=False, comment="创建等待的幂等键")
    resolution_request_id = Column(String(190), nullable=True, comment="提交决定时的幂等键")
    payload = Column(JSON_VALUE, nullable=False, default=dict, comment="领域等待描述，不含可提交业务副本")
    resolution = Column(JSON_VALUE, nullable=True)
    resolved_by = Column(String(64), nullable=True)
    resolved_at = Column(DateTime, nullable=True)
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, nullable=False)


class BotActivity(Base):
    """Thread 的追加式活动引用；不保存可提交的业务正文或命令。"""

    __tablename__ = "bot_activities"
    __table_args__ = (
        UniqueConstraint("instance_id", "dedup_key", name="uq_bot_activities_instance_dedup"),
        Index("ix_bot_activities_thread_seq", "thread_id", "seq"),
        Index("ix_bot_activities_run_seq", "run_id", "seq"),
        Index("ix_bot_activities_task_seq", "task_id", "seq"),
    )

    seq = Column(BigInteger, primary_key=True, autoincrement=True, comment="全局追加序号")
    instance_id = Column(
        String(64),
        ForeignKey("bot_instances.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    thread_id = Column(
        String(64),
        ForeignKey("bot_threads.id", ondelete="CASCADE"),
        nullable=False,
    )
    run_id = Column(
        String(64),
        ForeignKey("agent_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    turn_id = Column(
        String(64),
        ForeignKey("bot_turns.id", ondelete="SET NULL"),
        nullable=True,
    )
    task_id = Column(
        String(64),
        ForeignKey("bot_items.id", ondelete="SET NULL"),
        nullable=True,
    )
    activity_type = Column(String(48), nullable=False)
    ref_kind = Column(String(32), nullable=False)
    ref_id = Column(String(128), nullable=False)
    related_refs = Column(JSON_VALUE, nullable=False, default=list)
    dedup_key = Column(String(190), nullable=False)
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)


class BotEventSnapshot(Base):
    """领域事件的不可变快照；按实例与稳定去重键只保存一次。"""

    __tablename__ = "bot_event_snapshots"
    __table_args__ = (
        UniqueConstraint("instance_id", "dedup_key", name="uq_bot_event_snapshots_instance_dedup"),
        Index("ix_bot_event_snapshots_instance_occurred", "instance_id", "occurred_at"),
        Index("ix_bot_event_snapshots_event", "instance_id", "event_key"),
    )

    id = Column(String(64), primary_key=True, comment="事件快照 UUID")
    instance_id = Column(
        String(64),
        ForeignKey("bot_instances.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    dedup_key = Column(String(190), nullable=False)
    event_key = Column(String(64), nullable=False)
    trigger_id = Column(String(128), nullable=False)
    target_kind = Column(String(32), nullable=False)
    target_id = Column(String(128), nullable=False)
    actor_ref = Column(String(128), nullable=True)
    occurred_at = Column(DateTime, nullable=False)
    payload = Column(JSON_VALUE, nullable=False, default=dict)
    source_cursor = Column(String(2048), nullable=True)
    content_digest = Column(String(64), nullable=False)
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)


class BotAutomationCheckpoint(Base):
    """自动化增量扫描的代际、提交游标与当前页游标。"""

    __tablename__ = "bot_automation_checkpoints"

    automation_id = Column(
        String(64),
        ForeignKey("bot_automations.id", ondelete="CASCADE"),
        primary_key=True,
    )
    generation = Column(Integer, nullable=False, default=1)
    subscription_digest = Column(String(64), nullable=False, default="")
    initialized = Column(Boolean, nullable=False, default=False, comment="是否已绑定首次补查水位")
    cursor = Column(String(2048), nullable=True, comment="已确认成功的领域检查点")
    scan_cursor = Column(String(2048), nullable=True, comment="当前已拉取但尚未全部确认的页尾游标")
    scan_id = Column(String(64), nullable=True, comment="当前扫描页 UUID")
    last_success_at = Column(DateTime, nullable=True)
    last_run_id = Column(String(64), nullable=True)
    last_error = Column(String(64), nullable=False, default="")
    next_poll_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, nullable=False)


class BotAutomationEvent(Base):
    """自动化对一份事件快照的独立处理状态与运行关联。"""

    __tablename__ = "bot_automation_events"
    __table_args__ = (
        UniqueConstraint(
            "automation_id",
            "snapshot_id",
            "generation",
            name="uq_bot_automation_events_snapshot_generation",
        ),
        UniqueConstraint(
            "automation_id",
            "generation",
            "scan_id",
            "scan_sequence",
            name="uq_bot_automation_events_scan_sequence",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'SUCCEEDED', 'RETRYABLE', 'FAILED', 'CANCELLED')",
            name="ck_bot_automation_events_status",
        ),
        Index("ix_bot_automation_events_due", "status", "next_attempt_at"),
        Index("ix_bot_automation_events_automation", "automation_id", "generation", "created_at"),
        Index("ix_bot_automation_events_run", "run_id"),
        Index("ix_bot_automation_events_item", "item_id"),
    )

    id = Column(String(64), primary_key=True, comment="自动化事件处理 UUID")
    automation_id = Column(
        String(64),
        ForeignKey("bot_automations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    instance_id = Column(
        String(64),
        ForeignKey("bot_instances.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    snapshot_id = Column(
        String(64),
        ForeignKey("bot_event_snapshots.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    generation = Column(Integer, nullable=False, default=1)
    status = Column(String(16), nullable=False, default="PENDING")
    scan_id = Column(String(64), nullable=True)
    scan_sequence = Column(Integer, nullable=True)
    cursor = Column(String(2048), nullable=True)
    request_id = Column(String(190), nullable=True)
    item_id = Column(
        String(64),
        ForeignKey("bot_items.id", ondelete="SET NULL"),
        nullable=True,
    )
    run_id = Column(
        String(64),
        ForeignKey("agent_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    attempts = Column(Integer, nullable=False, default=0)
    lease_expires_at = Column(DateTime, nullable=True)
    next_attempt_at = Column(DateTime, default=utc_now_naive, nullable=False)
    last_error = Column(String(64), nullable=False, default="")
    created_at = Column(DateTime, default=utc_now_naive, nullable=False)
    updated_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive, nullable=False)
