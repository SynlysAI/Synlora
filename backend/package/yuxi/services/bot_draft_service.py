"""对话式创建草稿：不落库，只存 Redis，刷新即消失。"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from yuxi.agents.bot_manifest import (
    BUILTIN_AVATAR_KEYS,
    BOT_CATEGORIES,
    BOT_EVENT_KEYS,
    BOT_SCHEMA_ID,
    BOT_TOOL_TIERS,
    BotDeclarationError,
    parse_bot_declaration,
)
from yuxi.services.bot_errors import BotError
from yuxi.services.run_queue_service import get_redis_client
from yuxi.utils.datetime_utils import format_utc_datetime, utc_now_naive

DRAFT_TTL_SECONDS = 30 * 60
CATEGORY_AVATARS = {
    "patrol": "patrol-owl",
    "review": "review-fox",
    "data": "data-octopus",
    "research": "research-rabbit",
    "admin": "admin-penguin",
    "general": "general-bot",
}


def _slugify(value: str) -> str:
    base = re.sub(r"[^a-zA-Z0-9_-]+", "-", value.strip().lower()).strip("-")
    return base[:56] or f"bot-{uuid.uuid4().hex[:12]}"


def build_declaration(payload: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """按草稿输入组装并校验 Bot 声明。

    Returns:
        ``(声明, 提示)``；未知头像 key 回落到 ``general-bot`` 并给出提示。

    Raises:
        BotError: 声明不合法（``bot_manifest_invalid``）。
    """
    notes: list[str] = []
    category = str(payload.get("category") or "general")
    if category not in BOT_CATEGORIES:
        raise BotError("bot_manifest_invalid", f"未知分类：{category}")
    avatar = payload.get("avatar") if isinstance(payload.get("avatar"), dict) else {}
    if str(avatar.get("kind") or "builtin") == "builtin":
        key = str(avatar.get("key") or CATEGORY_AVATARS[category])
        if key not in BUILTIN_AVATAR_KEYS:
            notes.append(f"未知头像 key {key}，已回落到 general-bot")
            key = "general-bot"
        avatar = {"kind": "builtin", "key": key}
    surfaces = [str(item) for item in (payload.get("surfaces") or ["dispatch"])]
    surfaces = [item for item in surfaces if item in ("dispatch", "automation")]
    capabilities = payload.get("capabilities") if isinstance(payload.get("capabilities"), dict) else {}
    tiers = [str(item) for item in (capabilities.get("requires_tools") or ["research.read"])]
    unknown_tiers = [tier for tier in tiers if tier not in BOT_TOOL_TIERS]
    if unknown_tiers:
        raise BotError("bot_manifest_invalid", f"未登记的工具档位：{', '.join(unknown_tiers)}")
    declaration: dict[str, Any] = {
        "schema": BOT_SCHEMA_ID,
        "purpose": str(payload.get("purpose") or "").strip(),
        "avatar": avatar,
        "category": category,
        "surfaces": surfaces,
        "capabilities": {
            "roles": [str(role) for role in (capabilities.get("roles") or [])],
            "requires_tools": tiers,
            "result_kind": str(capabilities.get("result_kind") or "report"),
        },
        "approval": str(payload.get("approval") or "default"),
    }
    defaults = payload.get("automation_defaults") if isinstance(payload.get("automation_defaults"), dict) else {}
    if defaults:
        events = [str(item) for item in (defaults.get("events") or []) if str(item) in BOT_EVENT_KEYS]
        automation_defaults: dict[str, Any] = {}
        if isinstance(defaults.get("schedule"), dict):
            automation_defaults["schedule"] = defaults["schedule"]
        if events:
            automation_defaults["events"] = events
        if automation_defaults:
            declaration["automation_defaults"] = automation_defaults
    if "automation" in surfaces and "automation_defaults" not in declaration:
        declaration["automation_defaults"] = {
            "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"}
        }
    memory = payload.get("memory_enabled")
    if memory is not None:
        declaration["memory"] = {"enabled": bool(memory)}
    try:
        parsed = parse_bot_declaration(declaration)
    except BotDeclarationError as exc:
        raise BotError("bot_manifest_invalid", f"声明不合法：{exc}") from exc
    return parsed.persisted(), notes


async def create_draft(*, user, payload: dict[str, Any]) -> dict[str, Any]:
    """生成创建草稿（名称、头像建议、职责、能力档位、默认自动化、可见性、记忆开关）。"""
    name = str(payload.get("name") or "").strip()
    if not name or len(name) > 120:
        raise BotError("bot_invalid_request", "name 不能为空且不超过 120 字")
    declaration, notes = build_declaration(payload)
    visibility = str(payload.get("visibility") or "personal")
    if visibility not in ("personal", "team", "workspace"):
        raise BotError("bot_invalid_request", "visibility 只能是 personal、team 或 workspace")
    draft_id = str(uuid.uuid4())
    draft = {
        "draft_id": draft_id,
        "name": name,
        "slug_suggestion": _slugify(payload.get("slug") or name),
        "purpose": declaration["purpose"],
        "category": declaration["category"],
        "avatar": declaration["avatar"],
        "surfaces": declaration["surfaces"],
        "capabilities": declaration.get("capabilities") or {},
        "automation_defaults": declaration.get("automation_defaults") or {},
        "visibility": visibility,
        "memory_enabled": bool((declaration.get("memory") or {}).get("enabled", False)),
        "declaration": declaration,
        "notes": notes,
        "created_by": str(user.uid),
        "expires_at": format_utc_datetime(utc_now_naive()),
        # 应用草稿仍走既有接口：先建带声明的自建智能体，再启用实例。
        "agent_create_payload": {
            "name": name,
            "slug": _slugify(payload.get("slug") or name),
            "description": declaration["purpose"],
            "backend_id": "ChatbotAgent",
            "config_json": {"bot": declaration},
        },
        "instance_create_payload": {
            "bot_slug": _slugify(payload.get("slug") or name),
            "visibility": visibility,
            "memory_enabled": bool((declaration.get("memory") or {}).get("enabled", False)),
        },
    }
    redis = await get_redis_client()
    await redis.set(f"bot:draft:{draft_id}", json.dumps(draft, ensure_ascii=False), ex=DRAFT_TTL_SECONDS)
    return draft


async def get_draft(draft_id: str) -> dict[str, Any]:
    """读取草稿；不存在或已过期时按 ``bot_draft_not_found`` 处理。"""
    redis = await get_redis_client()
    raw = await redis.get(f"bot:draft:{str(draft_id)}")
    if not raw:
        raise BotError("bot_draft_not_found", "草稿不存在或已过期")
    try:
        draft = json.loads(raw)
    except (TypeError, ValueError):
        raise BotError("bot_draft_not_found", "草稿不存在或已过期") from None
    if not isinstance(draft, dict):
        raise BotError("bot_draft_not_found", "草稿不存在或已过期")
    return draft
