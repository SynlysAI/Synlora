"""常驻 Bot 的运行开关与共享常量。"""

from __future__ import annotations

import os

from yuxi.services.plane_auth_service import plane_config

# 事项状态与来源（与 Bot 协议 v1 一致）
ITEM_STATUSES = ("NEEDS_YOU", "IN_PROGRESS", "SUGGESTED", "PLANNED", "CLOSED")
ITEM_SOURCES = ("DISPATCH", "SCHEDULE", "EVENT", "LOOK_AROUND", "MEMORY_UPKEEP")
ITEM_EVENT_TYPES = (
    "item.created",
    "item.status_changed",
    "item.needs_you",
    "item.answered",
    "item.progress",
    "item.result",
    "item.proposal",
    "item.proposal.accepted",
    "item.proposal.executed",
    "item.proposal.failed",
    "item.proposal.invalidated",
    "item.proposal.expired",
    "item.proposal.rejected",
    "item.proposal.cancelled",
    "item.closed",
    "run.started",
    "run.completed",
    "run.failed",
    "run.cancelled",
    "memory.updated",
    "memory.reviewed",
)
# 可新建的业务自动化种类；LOOK_AROUND 与 MEMORY_UPKEEP 只保留为存量事实。
CREATABLE_AUTOMATION_KINDS = ("SCHEDULE", "EVENT")
RETIRED_AUTOMATION_KINDS = ("LOOK_AROUND", "MEMORY_UPKEEP")
RUN_KINDS = ("dispatch", "automation", "event", "look_around", "memory_upkeep")
# 无值守运行：只装配只读工具、不提问不审批、以启用者身份取授权。
UNATTENDED_RUN_KINDS = ("automation", "event", "look_around", "memory_upkeep")
UNATTENDED_ITEM_SOURCES = ("SCHEDULE", "EVENT", "LOOK_AROUND", "MEMORY_UPKEEP")
# 事件触发的目标类型（Bot 协议 v1 的 bot-trigger.v1 词表）。
TRIGGER_TARGET_TYPES = ("workspace", "chain", "chain_stage", "task", "issue", "reagent_alert", "project")

DECISION_TTL_HOURS = 24
DEDUP_WINDOW_HOURS = 24
DEFAULT_CONCURRENCY_LIMIT = 2
DEFAULT_USER_CONCURRENCY_LIMIT = 5
DEFAULT_DAILY_UNATTENDED_LIMIT = 20
MAX_ASK_INSTANCE_IDS = 50
MAX_SUBSCRIPTIONS = 200
MAX_PAGE_SIZE = 100
MAX_EVENT_PAGE_SIZE = 500

# 文本与负载上限（与协议一致）
TITLE_LIMIT = 200
SUMMARY_LIMIT = 2000
INTENT_LIMIT = 4000
DONE_MEANS_LIMIT = 2000
CLOSE_NOTE_LIMIT = 2000
EVIDENCE_REF_LIMIT = 500
PROGRESS_TEXT_LIMIT = 500
ERROR_MESSAGE_LIMIT = 500
MEMORY_CONTENT_LIMIT = 64 * 1024
EVENT_PAYLOAD_LIMIT = 32 * 1024
TRIGGER_PAYLOAD_LIMIT = 16 * 1024

# 授权与重试
AUTHORIZE_ASK_CACHE_SECONDS = 30
BIND_RETRY_SECONDS = 60
BIND_MAX_ATTEMPTS = 10
OUTBOX_MAX_ATTEMPTS = 10
OUTBOX_RETRY_SECONDS = 60
PLANE_BOT_TIMEOUT_SECONDS = 10.0

# 决策过期与投影
DECISION_SWEEP_LIMIT = 100
PROJECTION_LIMIT = 100
# 自动化事件增量：仅成功或连续成功前缀推进检查点，失败在页内保留重试。
INCREMENTAL_EVENT_LIMIT = 20
INCREMENTAL_POLL_SECONDS = 300
INCREMENTAL_RETRY_SECONDS = 60
INCREMENTAL_MAX_ATTEMPTS = 3
INCREMENTAL_LEASE_SECONDS = 300
# 记忆维护：单次检查在每个来源读取的已确认候选上限，超出部分留到下次检查。
MEMORY_CANDIDATE_LIMIT = 20

# M5 观测阈值；可由部署环境覆盖，测试直接传入显式阈值验证触发与恢复。
DEFAULT_OBSERVATION_WINDOW_HOURS = 24
DEFAULT_PENDING_BINDING_ALERT_SECONDS = 3600
DISPATCH_SAMPLE_LABELS = ("accurate", "inaccurate")
DISPATCH_SAMPLE_REASONS = (
    "correct_bot",
    "wrong_bot",
    "wrong_scope",
    "unclear_intent",
    "other",
)


def bots_enabled() -> bool:
    """常驻 Bot 总开关；关闭后不下发 ``bot``、不收触发、Bot 端点返回 404。"""
    raw = os.environ.get("SYNLORA_BOTS_ENABLED")
    if raw is None:
        return True
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def bot_trigger_secret() -> str:
    """Plane 事件推送的 HMAC 密钥；未单独配置时复用服务令牌。"""
    return (os.environ.get("PLANE_BOT_TRIGGER_SECRET") or plane_config.plane_service_token or "").strip()


def observation_window_hours() -> int:
    """返回指标聚合窗口小时数；非法配置回落 24 小时。"""
    return _positive_int_env("SYNLORA_BOT_OBSERVATION_WINDOW_HOURS", DEFAULT_OBSERVATION_WINDOW_HOURS)


def pending_binding_alert_seconds() -> int:
    """返回实例长期处于 PENDING_BINDING 的告警阈值。"""
    return _positive_int_env(
        "SYNLORA_BOT_PENDING_BINDING_ALERT_SECONDS",
        DEFAULT_PENDING_BINDING_ALERT_SECONDS,
    )


def _positive_int_env(name: str, default: int) -> int:
    """读取正整数环境变量；未配置或非法时使用默认值。"""
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = int(str(raw).strip())
    except ValueError:
        return default
    return value if value > 0 else default
