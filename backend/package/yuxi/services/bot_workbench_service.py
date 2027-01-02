"""常驻 Bot 工作台的只读投影：身份展示、入口适用性、设置模块与能力目录。"""

from __future__ import annotations

from typing import Any

from yuxi.agents.bot_manifest import BOT_ROLE_LABELS, BOT_TOOL_TIERS, BOT_TOOL_TIER_LABELS
from yuxi.services.bot_capability_runtime import CapabilityCatalog, negotiate_declared_capabilities
from yuxi.storage.postgres.models_business import BotInstance

_DISPATCH_FORM_ROLES = {"research.weekly_report": "weekly_report"}
_AUTOMATION_PRESENTATION = {
    "none": ("仅人工派发", "muted", "当前只接收人工派发。"),
    "pending_approval": ("自动化待批准", "warning", "自动化尚未获得批准，仍可人工派发。"),
    "blocked": ("自动化不可用", "warning", "自动化在当前配置下不可用，仍可人工派发。"),
    "approved": ("可自动化", "accent", "可按已配置的周期或事件运行。"),
}
_SETTINGS_MODULES = (
    ("profile", "基本资料", "名称、头像与职责"),
    ("availability", "可见与可用", "可见范围、谁能问与工作区上下架"),
    ("capabilities", "能力与默认目标", "可用能力、目标要求与确认方式"),
    ("automation", "自动化与限额", "自动化、无人值守与运行上限"),
    ("notifications", "通知与升级", "收件人、升级与频率"),
    ("advanced", "高级运行", "模型、步数与上下文限额"),
    ("lifecycle", "实例管理", "暂停、恢复与移除"),
)
_CATALOG_REASONS = {
    "catalog_not_loaded_for_batch": "批量投影不读取能力目录。",
    "catalog_unavailable": "能力目录暂时无法读取。",
    "management_required": "其他设置仅对启用者开放。",
    "plane_workspace_not_bound": "实例尚未接入 Plane 工作区。",
    "workspace_management_only": "工作区实例的其他设置仅对实时管理员开放。",
}
_CAPABILITY_REASONS = {
    "adapter_missing": "执行适配器未安装。",
    "capability_unavailable": "能力当前不可用。",
    "protocol_unsupported": "能力协议版本不受支持。",
    "rule_missing": "强制确认规则未安装。",
}


def build_workbench_projection(
    instance: BotInstance,
    *,
    automation_state: str,
    requires_plane_workspace: bool,
    has_plane_capabilities: bool,
    approval_mode: str,
    can_manage: bool,
    catalog: CapabilityCatalog | None,
    catalog_reason_code: str = "",
) -> dict[str, Any]:
    """把实例事实、目录元数据与服务端展示词表组装为工作台投影。"""
    snapshot = instance.manifest_snapshot or {}
    capabilities = snapshot.get("capabilities") if isinstance(snapshot.get("capabilities"), dict) else {}
    roles = _labelled_items(capabilities.get("roles"), BOT_ROLE_LABELS)
    tools = _labelled_items(capabilities.get("requires_tools"), BOT_TOOL_TIER_LABELS)
    automation = _automation_projection(
        instance,
        automation_state=automation_state,
        requires_plane_workspace=requires_plane_workspace,
    )
    catalog_projection = _catalog_projection(catalog, catalog_reason_code)
    return {
        "instance_id": str(instance.id),
        "can_manage": bool(can_manage),
        "identity": {
            "requires_plane_workspace": bool(requires_plane_workspace),
            "has_plane_capabilities": bool(has_plane_capabilities),
            "roles": roles,
            "tools": tools,
            "capability_items": _capability_items(tools, roles),
        },
        "navigation": _navigation(automation["entry"]),
        "automation": automation,
        "chat": {
            "dispatch_form": _dispatch_form(roles),
        },
        "memory": _memory_projection(
            instance,
            automation_state=automation_state,
            can_manage=can_manage,
        ),
        "settings": _settings_projection(
            instance=instance,
            can_manage=can_manage,
            automation=automation,
            approval_mode=approval_mode,
            catalog=catalog_projection,
            roles=roles,
            tools=tools,
        ),
    }


def _labelled_items(values: Any, labels: dict[str, str]) -> list[dict[str, str]]:
    """按原顺序把声明标识投影为服务端展示名，未知标识保持原样。"""
    if not isinstance(values, list):
        return []
    items: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw in values:
        key = str(raw or "").strip()
        if not key or key in seen:
            continue
        seen.add(key)
        items.append({"key": key, "label": labels.get(key, key)})
    return items


def _capability_items(
    tools: list[dict[str, str]],
    roles: list[dict[str, str]],
) -> list[dict[str, str]]:
    """保持既有摘要口径：有工具档位时只显示工具档位，否则显示声明角色。"""
    source = tools or roles
    return [{"key": item["key"], "label": item["label"]} for item in source]


def _dispatch_form(roles: list[dict[str, str]]) -> dict[str, str] | None:
    """由服务端声明是否挂载现有领域派发表单，前端不再识别角色。"""
    for item in roles:
        kind = _DISPATCH_FORM_ROLES.get(item["key"])
        if kind:
            return {"kind": kind}
    return None


def _automation_projection(
    instance: BotInstance,
    *,
    automation_state: str,
    requires_plane_workspace: bool,
) -> dict[str, Any]:
    """投影自动化入口、创建与运行阻塞原因，避免前端从状态字符串推断。"""
    state = automation_state if automation_state in _AUTOMATION_PRESENTATION else "blocked"
    label, tone, description = _AUTOMATION_PRESENTATION[state]
    entry = (
        {
            "available": False,
            "reason_code": "automation_not_declared",
            "reason": "该 Bot 仅支持人工派发，不提供自动化。",
        }
        if state == "none"
        else {"available": True, "reason_code": "", "reason": ""}
    )
    create_reason = _automation_create_reason(
        instance,
        state=state,
        requires_plane_workspace=requires_plane_workspace,
    )
    run_reason = _automation_run_reason(
        instance,
        state=state,
        requires_plane_workspace=requires_plane_workspace,
    )
    return {
        "state": state,
        "badge": {"label": label, "tone": tone},
        "summary": {"label": label, "description": description},
        "entry": entry,
        "create": create_reason,
        "run_block": run_reason,
    }


def _automation_create_reason(
    instance: BotInstance,
    *,
    state: str,
    requires_plane_workspace: bool,
) -> dict[str, Any]:
    """说明当前实例为何不能新建自动化；可用时返回空原因。"""
    if getattr(instance, "archived_at", None):
        return _availability(False, "bot_instance_archived", "该 Bot 已移除，不能新建自动化。")
    if instance.status != "ACTIVE":
        return _availability(False, "instance_not_active", "实例当前不可运行，暂停或失效时不能新建或修改自动化。")
    if state == "none":
        return _availability(False, "automation_not_declared", "该 Bot 仅支持人工派发，不提供自动化。")
    if state == "blocked":
        return _availability(False, "automation_blocked", "这个 Bot 的自动化在当前配置下不可用。")
    if state != "approved":
        return _availability(False, "automation_not_approved", "这个 Bot 的自动化尚未获得批准，暂时不能新建。")
    if requires_plane_workspace and not instance.plane_workspace_id:
        return _availability(False, "plane_binding_required", "自动化需要先接入 Plane 工作区。")
    return _availability(True)


def _automation_run_reason(
    instance: BotInstance,
    *,
    state: str,
    requires_plane_workspace: bool,
) -> dict[str, Any]:
    """说明已有自动化当前为何不能运行；可用时返回空原因。"""
    if instance.status != "ACTIVE":
        if instance.status == "PENDING_BINDING":
            return _availability(False, "instance_not_active", "等待接入 Plane")
        return _availability(False, "instance_not_active", "实例当前不可运行")
    if state == "none":
        return _availability(False, "automation_not_declared", "该 Bot 仅支持人工派发，不提供自动化。")
    if state == "blocked":
        return _availability(False, "automation_blocked", "这个 Bot 的自动化在当前配置下不可用。")
    if state != "approved":
        return _availability(False, "automation_not_approved", "无值守尚未获批准")
    if requires_plane_workspace and not instance.plane_workspace_id:
        return _availability(False, "plane_binding_required", "等待接入 Plane")
    return _availability(True)


def _navigation(automation_entry: dict[str, Any]) -> list[dict[str, Any]]:
    """返回固定顺序的五个主入口及其服务端适用性。"""
    return [
        {"id": "conversation", "label": "对话", **_availability(True)},
        {"id": "tasks", "label": "任务", **_availability(True)},
        {"id": "automations", "label": "自动化", **automation_entry},
        {"id": "memory", "label": "记忆与资料", **_availability(True)},
        {"id": "settings", "label": "设置", **_availability(True)},
    ]


def _memory_projection(
    instance: BotInstance,
    *,
    automation_state: str,
    can_manage: bool,
) -> dict[str, Any]:
    """投影记忆内容能否维护以及夜间整理开关的可见条件。"""
    if getattr(instance, "archived_at", None):
        upkeep = _availability(False, "bot_instance_archived", "该 Bot 已移除，夜间整理保持关闭。")
    elif not instance.memory_enabled:
        upkeep = _availability(False, "memory_disabled", "实例记忆尚未开启。")
    elif automation_state == "none":
        upkeep = _availability(False, "automation_not_declared", "该 Bot 仅支持人工派发，没有夜间整理计划。")
    elif automation_state == "blocked":
        upkeep = _availability(False, "automation_blocked", "自动化当前不可用，夜间整理不会运行。")
    elif automation_state != "approved":
        upkeep = _availability(False, "automation_not_approved", "自动化尚未获得批准，夜间整理保持关闭。")
    else:
        upkeep = _availability(True)
    upkeep["enabled"] = bool(instance.memory_upkeep_enabled)
    upkeep["can_change"] = bool(can_manage and upkeep["available"])
    return {"enabled": bool(instance.memory_enabled), "upkeep": upkeep}


def _settings_projection(
    *,
    instance: BotInstance,
    can_manage: bool,
    automation: dict[str, Any],
    approval_mode: str,
    catalog: dict[str, Any],
    roles: list[dict[str, str]],
    tools: list[dict[str, str]],
) -> dict[str, Any]:
    """生成七组设置模块、字段数据与不适用原因。"""
    management_only = not can_manage
    management_reason_code = (
        "workspace_management_only" if instance.visibility == "workspace" else "management_required"
    )
    management_reason = (
        "工作区实例的其他设置仅对实时管理员开放。" if instance.visibility == "workspace" else "其他设置仅对启用者开放。"
    )
    modules: list[dict[str, Any]] = []
    for module_id, label, description in _SETTINGS_MODULES:
        if module_id == "lifecycle" and instance.visibility == "workspace":
            availability = _availability(False, "workspace_managed_access", "工作区实例由工作区管理上下架。")
        elif module_id == "notifications" and not instance.plane_workspace_id:
            availability = _availability(
                False,
                "plane_binding_required",
                "通知收件人与角色需要实例先接入 Plane 工作区。",
            )
        elif management_only and module_id != "availability":
            availability = _availability(
                False,
                management_reason_code,
                management_reason,
            )
        else:
            availability = _availability(True)
        modules.append(
            {
                "id": module_id,
                "label": label,
                "description": description,
                **availability,
            }
        )
    workspace_binding = (
        _availability(True)
        if instance.plane_workspace_id
        else _availability(False, "plane_workspace_not_bound", "实例尚未接入 Plane 工作区。")
    )
    lifecycle = next(module for module in modules if module["id"] == "lifecycle")
    settings = {
        "default_module": next((module["id"] for module in modules if module["available"]), "profile"),
        "modules": modules,
        "availability": {
            "workspace_binding": workspace_binding,
        },
        "lifecycle": {
            "available": lifecycle["available"],
            "reason_code": lifecycle["reason_code"],
            "reason": lifecycle["reason"],
        },
    }
    if management_only:
        return settings
    notifications = next(module for module in modules if module["id"] == "notifications")
    settings.update(
        {
            "capabilities": {
                "declaration": {
                    "roles": roles,
                    "tools": tools,
                    "available_tools": _tool_options(),
                },
                "catalog": catalog,
                "confirmation": _confirmation_projection(approval_mode, catalog),
                "default_target": _availability(
                    False,
                    "default_target_not_persisted",
                    "当前没有可持久化的默认目标与交付偏好。",
                ),
            },
            "automation": {
                "available": automation["entry"]["available"],
                "reason_code": automation["entry"]["reason_code"],
                "reason": automation["entry"]["reason"],
            },
            "limits": _availability(True),
            "notifications": _availability(
                notifications["available"],
                notifications["reason_code"],
                notifications["reason"],
            ),
            "advanced": _availability(True),
        }
    )
    return settings


def _tool_options() -> list[dict[str, str]]:
    """返回声明编辑可用的全部工具档位及服务端展示名。"""
    return [{"key": tier, "label": BOT_TOOL_TIER_LABELS.get(tier, tier)} for tier in BOT_TOOL_TIERS]


def _confirmation_projection(approval_mode: str, catalog: dict[str, Any]) -> dict[str, Any]:
    """分开说明普通工具确认与目录强制的必须确认操作。"""
    always_trust = approval_mode == "always_trust"
    ordinary = {
        "mode": "always_trust" if always_trust else "default",
        "label": "完全允许" if always_trust else "关键审批",
        "reason": (
            "普通可选工具默认不逐次确认；不授予业务权限，也不批准无人值守写入。"
            if always_trust
            else "产生影响的普通工具会先确认；不授予业务权限，也不批准无人值守写入。"
        ),
    }
    if not catalog["available"]:
        required = {
            "available": False,
            "reason_code": catalog["reason_code"],
            "reason": catalog["reason"],
            "items": [],
        }
    else:
        required = {
            "available": True,
            "reason_code": "",
            "reason": "",
            "items": [
                {
                    "capability_id": item["capability_id"],
                    "version": item["version"],
                    "title": item["title"],
                    "rules": item["required_confirmation_rules"],
                    "available": item["available"],
                    "reason_code": item["reason_code"],
                    "reason": item["reason"],
                }
                for item in catalog["items"]
                if item["available"] and item["required_confirmation_rules"]
            ],
        }
    return {"ordinary": ordinary, "required": required}


def _catalog_projection(
    catalog: CapabilityCatalog | None,
    reason_code: str,
) -> dict[str, Any]:
    """把已解析的 Plane 目录投影为无内部输入 Schema 的能力列表。"""
    if catalog is None:
        code = reason_code or "catalog_unavailable"
        return {
            "available": False,
            "reason_code": code,
            "reason": _CATALOG_REASONS.get(code, "能力目录暂时无法读取。"),
            "catalog_revision": "",
            "items": [],
        }
    declared = [{"capability_id": item.capability_id, "version": item.version} for item in catalog.capabilities]
    negotiation = negotiate_declared_capabilities(catalog, declared)
    rejected = {(item["capability_id"], item["version"]): item["reason"] for item in negotiation.rejected}
    items: list[dict[str, Any]] = []
    for descriptor in catalog.capabilities:
        rejection = rejected.get((descriptor.capability_id, descriptor.version), "")
        items.append(
            {
                "capability_id": descriptor.capability_id,
                "version": descriptor.version,
                "provider": descriptor.provider,
                "protocol_version": descriptor.protocol_version,
                "title": descriptor.title,
                "description": descriptor.description,
                "action_key": descriptor.action_key,
                "target_kinds": list(descriptor.target_kinds),
                "delivery_kinds": list(descriptor.delivery_kinds),
                "required_confirmation_rules": list(descriptor.required_confirmation_rules),
                "risk": descriptor.risk,
                "reversible": descriptor.reversible,
                "unattended_policy": descriptor.unattended_policy,
                "lifecycle": descriptor.lifecycle,
                "available": not rejection,
                "reason_code": rejection,
                "reason": _CAPABILITY_REASONS.get(rejection, ""),
            }
        )
    return {
        "available": True,
        "reason_code": "",
        "reason": "",
        "catalog_revision": catalog.catalog_revision,
        "items": items,
    }


def _availability(
    available: bool,
    reason_code: str = "",
    reason: str = "",
) -> dict[str, Any]:
    """构造统一的适用性与稳定原因对象。"""
    return {
        "available": bool(available),
        "reason_code": "" if available else reason_code,
        "reason": "" if available else reason,
    }


__all__ = ["build_workbench_projection"]
