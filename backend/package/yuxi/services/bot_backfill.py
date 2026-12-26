"""存量智能体的 Bot 声明回填与结果报告。"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.agents.bot_manifest import (
    BOT_CATEGORIES,
    BOT_DEFAULT_AVATARS,
    BOT_SCHEMA_ID,
    BUILTIN_AVATAR_KEYS,
    BUILTIN_ROLE_PREFIXES,
    BotDeclarationError,
    parse_bot_declaration,
)
from yuxi.agents.manifest import AgentManifest, AgentManifestError, parse_agent_manifest
from yuxi.agents.presets import get_agent_preset
from yuxi.repositories.agent_repository import AgentRepository, trusted_preset_bot
from yuxi.storage.minio.client import normalize_public_minio_url
from yuxi.storage.postgres.models_business import Agent
from yuxi.utils.datetime_utils import utc_now_naive

_CATEGORY_KEYWORDS = (
    ("review", ("review", "judge", "审查", "评审", "判定", "核验")),
    ("patrol", ("patrol", "watch", "巡检", "预警", "监测")),
    ("data", ("data", "analyst", "数据", "分析")),
    ("research", ("research", "academic", "研究", "学术", "论文", "文献")),
    ("admin", ("admin", "管理", "系统")),
)


@dataclass(frozen=True)
class BotBackfillDecision:
    """单个智能体的回填结论；``declaration`` 为 None 时需人工处理。"""

    declaration: dict[str, Any] | None
    added_fields: tuple[str, ...]
    reason_code: str = ""


def plan_agent_backfill(agent: Agent) -> BotBackfillDecision:
    """为单个智能体计算只补缺口的 Bot 声明，不修改原对象。"""
    config = agent.config_json
    if not isinstance(config, dict):
        return BotBackfillDecision(None, (), "config_invalid")

    existing = config.get("bot")
    if existing is not None and not isinstance(existing, dict):
        return BotBackfillDecision(None, (), "existing_declaration_invalid")

    legacy_manifest, manifest_error = _legacy_manifest(agent)
    if manifest_error:
        return BotBackfillDecision(None, (), manifest_error)

    base = copy.deepcopy(existing) if isinstance(existing, dict) else {}
    before = set(base)
    source = "existing"
    if not base:
        code_bot = trusted_preset_bot(agent)
        if code_bot is not None:
            base = code_bot.persisted()
            source = "preset"
        else:
            base = _derive_declaration(agent, legacy_manifest)
            source = "preset" if _is_preset(agent) else "derived"

    _fill_missing_fields(agent, base, legacy_manifest)
    added = tuple(sorted(set(base) - before))
    try:
        parse_bot_declaration(base)
    except BotDeclarationError:
        return BotBackfillDecision(None, (), "existing_declaration_invalid")

    if source != "existing" and base.get("capabilities"):
        roles = (base.get("capabilities") or {}).get("roles") or []
        if not _is_preset(agent) and any(str(role).startswith(BUILTIN_ROLE_PREFIXES) for role in roles):
            return BotBackfillDecision(None, (), "reserved_role")
    return BotBackfillDecision(base, added)


def _legacy_manifest(agent: Agent) -> tuple[AgentManifest | None, str]:
    """读取代码预置或存量 v1 清单；没有清单返回空，损坏清单要求人工处理。"""
    preset = get_agent_preset(agent.slug)
    if (
        preset is not None
        and agent.created_by is None
        and agent.backend_id == preset.backend_id
        and not agent.is_subagent
    ):
        return preset.manifest, ""
    config = agent.config_json if isinstance(agent.config_json, dict) else {}
    raw = config.get("manifest")
    if raw is None:
        return None, ""
    if not isinstance(raw, dict):
        return None, "manifest_invalid"
    try:
        return parse_agent_manifest(raw), ""
    except AgentManifestError:
        return None, "manifest_invalid"


def _derive_declaration(agent: Agent, manifest: AgentManifest | None) -> dict[str, Any]:
    """从存量名称、描述、图标与 v1 清单派生完整的最小 v2 声明。"""
    purpose, purpose_pending = _purpose_value(agent)
    category = _infer_category(agent, manifest)
    declaration: dict[str, Any] = {
        "schema": BOT_SCHEMA_ID,
        "purpose": purpose,
        "avatar": _derive_avatar(agent.icon, category),
        "category": category,
        "surfaces": _derive_surfaces(manifest),
    }
    if purpose_pending:
        declaration["purpose_pending"] = True
    capabilities = _derive_capabilities(manifest)
    if capabilities is not None:
        declaration["capabilities"] = capabilities
    automation_defaults = _derive_automation_defaults(manifest)
    if automation_defaults is not None:
        declaration["automation_defaults"] = automation_defaults
    if _is_preset(agent):
        declaration["unattended_approved"] = True
        declaration["template"] = {"is_template": True, "version": "1.0.0"}
    elif manifest is not None and manifest.schedule is not None and manifest.schedule.approved:
        declaration["unattended_approved"] = True
    return declaration


def _fill_missing_fields(agent: Agent, declaration: dict[str, Any], manifest: AgentManifest | None) -> None:
    """仅补齐缺失字段；已有字段保持原值，交给最终声明校验判断是否可落库。"""
    if not declaration:
        declaration.update(_derive_declaration(agent, manifest))
        return
    if "schema" not in declaration:
        declaration["schema"] = BOT_SCHEMA_ID
    if "category" not in declaration:
        declaration["category"] = _infer_category(agent, manifest)
    category = declaration.get("category") if declaration.get("category") in BOT_CATEGORIES else "general"
    if "avatar" not in declaration:
        declaration["avatar"] = _derive_avatar(agent.icon, str(category))
    if "purpose" not in declaration:
        purpose, purpose_pending = _purpose_value(agent)
        if purpose:
            declaration["purpose"] = purpose
            if purpose_pending:
                declaration.setdefault("purpose_pending", True)
    if "surfaces" not in declaration:
        declaration["surfaces"] = _derive_surfaces(manifest)
    if "capabilities" not in declaration:
        capabilities = _derive_capabilities(manifest)
        if capabilities is not None:
            declaration["capabilities"] = capabilities
    if "automation_defaults" not in declaration:
        defaults = _derive_automation_defaults(manifest)
        if defaults is not None:
            declaration["automation_defaults"] = defaults
    if _is_preset(agent) and "template" not in declaration:
        declaration["template"] = {"is_template": True, "version": "1.0.0"}
    if (
        _is_preset(agent)
        and "unattended_approved" not in declaration
        and "automation" in (declaration.get("surfaces") or [])
    ):
        declaration["unattended_approved"] = True


def _is_preset(agent: Agent) -> bool:
    """预置智能体由启动登记拥有，自建与已安装副本都有创建者。"""
    return agent.created_by is None


def _purpose_value(agent: Agent) -> tuple[str, bool]:
    """从描述或名称取得有界 purpose；截断或空描述都标记待补。"""
    description = str(agent.description or "").strip()
    raw = description or str(agent.name or agent.slug or "").strip()
    return raw[:200], not description or len(raw) > 200


def _infer_category(agent: Agent, manifest: AgentManifest | None) -> str:
    """优先按内置任务角色、其次按名称和描述选择模板分类。"""
    roles = list((manifest.task.roles if manifest is not None and manifest.task is not None else []) or [])
    joined_roles = " ".join(roles).lower()
    if any(role.startswith("research_alert.") or role.startswith("reagent.") for role in roles):
        return "review"
    if any(role.startswith(("research.topic_patrol", "research.experiment_watch")) for role in roles):
        return "patrol"
    haystack = " ".join(str(value or "") for value in (agent.slug, agent.name, agent.description)).lower()
    if "plane-data-analyst" in joined_roles or "plane-data-analyst" in haystack:
        return "data"
    for category, keywords in _CATEGORY_KEYWORDS:
        if any(keyword in haystack for keyword in keywords):
            return category
    return "general"


def _derive_avatar(icon: str | None, category: str) -> dict[str, str]:
    """把可确定的存量图标转成内置头像或公开 URL，否则回落到分类默认头像。"""
    raw = str(icon or "").strip()
    if raw in BUILTIN_AVATAR_KEYS:
        return {"kind": "builtin", "key": raw}
    normalized = normalize_public_minio_url(raw) or raw
    if normalized.startswith(("http://", "https://")):
        parts = urlsplit(normalized)
        if parts.netloc and len(normalized) <= 2048:
            return {"kind": "upload", "url": normalized}
    if normalized:
        base = (os.getenv("SYNLORA_PUBLIC_URL") or os.getenv("PUBLIC_BASE_URL") or "").strip().rstrip("/")
        if base.startswith(("http://", "https://")) and urlsplit(base).netloc:
            url = f"{base}/{normalized.lstrip('/')}"
            if len(url) <= 2048:
                return {"kind": "upload", "url": url}
    return {"kind": "builtin", "key": BOT_DEFAULT_AVATARS.get(category, BOT_DEFAULT_AVATARS["general"])}


def _derive_surfaces(manifest: AgentManifest | None) -> list[str]:
    """把 v1 chat/schedule 入口映射为 v2 dispatch/automation；无清单保留派发。"""
    if manifest is None:
        return ["dispatch"]
    surfaces: list[str] = []
    if "chat" in manifest.surfaces:
        surfaces.append("dispatch")
    if "schedule" in manifest.surfaces:
        surfaces.append("automation")
    return surfaces or ["dispatch"]


def _derive_capabilities(manifest: AgentManifest | None) -> dict[str, Any] | None:
    """从 v1 task 派生 v2 capabilities。"""
    if manifest is None or manifest.task is None:
        return None
    result: dict[str, Any] = {
        "roles": list(manifest.task.roles),
        "requires_tools": list(manifest.task.requires_tools),
        "result_kind": manifest.task.result_kind,
    }
    if manifest.task.output_schema is not None:
        result["output_schema"] = copy.deepcopy(manifest.task.output_schema)
    return result


def _derive_automation_defaults(manifest: AgentManifest | None) -> dict[str, Any] | None:
    """从 v1 schedule 派生新实例的自动化预填值。"""
    if manifest is None or manifest.schedule is None:
        return None
    schedule = manifest.schedule.default
    derived_schedule: dict[str, Any] = {
        "every": schedule.every,
        "at": schedule.at,
        "timezone": schedule.timezone,
    }
    if schedule.every == "weekly":
        derived_schedule["weekdays"] = [schedule.weekday]
    result: dict[str, Any] = {"schedule": derived_schedule}
    if manifest.schedule.params_schema is not None:
        result["params_schema"] = copy.deepcopy(manifest.schedule.params_schema)
    return result


async def run_backfill(
    db: AsyncSession,
    *,
    dry_run: bool = True,
    limit: int | None = None,
) -> dict[str, Any]:
    """执行回填并返回逐项报告；dry-run 只读，apply 仅写缺失字段。"""
    repository = AgentRepository(db)
    agents = await repository.list_main_for_bot_backfill(limit=limit, lock=not dry_run)
    items: list[dict[str, Any]] = []
    updated = unchanged = needs_attention = 0
    for agent in agents:
        decision = plan_agent_backfill(agent)
        installed_from = (
            (agent.config_json or {}).get("installed_from") if isinstance(agent.config_json, dict) else None
        )
        if decision.declaration is None:
            needs_attention += 1
            items.append(
                {
                    "agent_id": str(agent.slug),
                    "action": "needs_attention",
                    "reason_code": decision.reason_code,
                    "installed_from": installed_from,
                }
            )
            continue
        if not decision.added_fields:
            unchanged += 1
            items.append(
                {
                    "agent_id": str(agent.slug),
                    "action": "unchanged",
                    "installed_from": installed_from,
                }
            )
            continue
        updated += 1
        items.append(
            {
                "agent_id": str(agent.slug),
                "action": "updated" if not dry_run else "would_update",
                "added_fields": list(decision.added_fields),
                "purpose_pending": bool(decision.declaration.get("purpose_pending")),
                "template": decision.declaration.get("template"),
                "installed_from": installed_from,
            }
        )
        if not dry_run:
            config = copy.deepcopy(agent.config_json or {})
            config["bot"] = decision.declaration
            agent.config_json = config
            agent.updated_at = utc_now_naive()
    if not dry_run:
        try:
            await db.commit()
        except Exception:
            await db.rollback()
            raise
    return {
        "mode": "dry_run" if dry_run else "apply",
        "summary": {
            "scanned": len(agents),
            "updated": updated,
            "unchanged": unchanged,
            "needs_attention": needs_attention,
        },
        "items": items,
    }


def _report_path(value: str | None) -> Path | None:
    """忽略 stdout 标记，返回可选报告文件路径。"""
    if not value or value == "-":
        return None
    return Path(value).expanduser()


async def _run_cli(options: argparse.Namespace) -> int:
    """在独立数据库会话中执行 CLI 并输出 JSON 报告。"""
    from yuxi.storage.postgres.manager import pg_manager

    pg_manager.initialize()
    try:
        async with pg_manager.get_async_session_context() as db:
            report = await run_backfill(db, dry_run=not options.apply, limit=options.limit)
    finally:
        await pg_manager.close()
    serialized = json.dumps(report, ensure_ascii=False, indent=2)
    path = _report_path(options.report)
    if path is None:
        print(serialized)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(serialized + "\n", encoding="utf-8")
        print(
            json.dumps(
                {"mode": report["mode"], "summary": report["summary"], "report": str(path)},
                ensure_ascii=False,
            )
        )
    return 0


def main() -> None:
    """命令行入口：默认 dry-run，显式 ``--apply`` 才写库。"""
    parser = argparse.ArgumentParser(description="回填存量智能体的 Bot 声明")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="只读并输出待补字段（默认）")
    mode.add_argument("--apply", action="store_true", help="落库缺失字段")
    parser.add_argument("--limit", type=int, default=None, help="最多扫描的主智能体数量")
    parser.add_argument("--report", default="-", help="JSON 报告文件；- 表示标准输出")
    options = parser.parse_args()
    if options.limit is not None and options.limit < 1:
        parser.error("--limit 必须是正整数")
    raise SystemExit(asyncio.run(_run_cli(options)))


if __name__ == "__main__":
    main()
