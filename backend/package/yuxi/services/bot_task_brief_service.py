"""Bot 任务简报表单的只读目录投影与领域解析。

Plane 拥有范围、目标、交付和能力目录；本模块把它们收窄为无凭据、带稳定原因的
表单投影。预览只读，不创建运行、自动化或任何持久化事实。
"""

from __future__ import annotations

import asyncio
import math
import re
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.services import bot_collaboration_client
from yuxi.services.bot_capability_runtime import (
    CapabilityCatalog,
    CapabilityDescriptor,
    negotiate_declared_capabilities,
)
from yuxi.services.bot_collaboration_contract import collaboration_digest
from yuxi.services.bot_errors import BotError
from yuxi.services.bot_run_contract_service import (
    CURRENT_THREAD_ARTIFACT_OBJECT_ID,
    collaboration_requires_plane_contract,
    normalize_collaboration_request,
)
from yuxi.storage.postgres.models_business import BotInstance, User

MAX_TARGET_KINDS = 8
MAX_TARGET_CHOICES = 40
MAX_SCOPE_OBJECTS = 100
MAX_CAPABILITIES = 100
MAX_PARAMS = 50
_SAFE_CODE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_UUID_TEXT = re.compile(r"^[A-Za-z0-9-]{1,128}$")
_HOST_PATH = re.compile(
    r"(?:^|[\\/])(?:home|tmp|private|var|etc|mnt|opt|Users)(?:[\\/]|$)",
    re.IGNORECASE,
)
_PATH_BOUNDARY = r"(?:^|[\s:：,，。;；()（）\[\]【】《》「」『』{}“”‘’'\"=<>|`！？、])"
_ABSOLUTE_PATH_TOKEN = re.compile(_PATH_BOUNDARY + r"(?:/(?![/])|~[\\/]|[A-Za-z]:[\\/]|/{3,})")
_UNC_PATH_TOKEN = re.compile(
    r"(?:^|[\s：,，。;；()（）\[\]【】《》「」『』{}“”‘’'\"=<>|`！？、])(?://)[^/\s]+[\\/][^/\s]+"
)
_UNC_BACKSLASH_PATH_TOKEN = re.compile(
    r"(?:^|[\s:：,，。;；()（）\[\]【】《》「」『』{}“”‘’'\"=<>|`！？、])(?:\\\\)[^/\s]+"
)
_LOCAL_FILE_URI = re.compile(_PATH_BOUNDARY + r"file:/", re.IGNORECASE)

_SCOPE_OPTIONS = (
    {"key": "responsible", "label": "我负责", "description": "由我负责的对象。"},
    {"key": "mentor", "label": "我指导", "description": "当前有效指导关系中的对象。"},
    {"key": "member", "label": "我参与", "description": "我作为成员参与的对象。"},
    {"key": "viewer", "label": "我可查看", "description": "当前权限允许查看的对象。"},
)
_DELIVERY_KIND_LABELS = {
    "THREAD_ARTIFACT": ("当前对话产物", "保存为本次持续对话的产物。"),
    "PROJECT_FILE": ("项目文件", "写入项目工作副本并回读提交版本。"),
    "DOMAIN_OBJECT": ("已有业务对象", "交付到已解析的领域对象。"),
}
_CATALOG_REASONS = {
    "catalog_not_loaded_for_batch": "批量投影不读取能力目录。",
    "catalog_unavailable": "能力目录暂时无法读取。",
    "plane_workspace_not_bound": "实例尚未接入 Plane 工作区。",
    "management_required": "该表单仅对实例启用者开放。",
}
_CAPABILITY_REASONS = {
    "adapter_missing": "执行适配器未安装。",
    "capability_unavailable": "能力当前不可用。",
    "protocol_unsupported": "能力协议版本不受支持。",
    "rule_missing": "强制确认规则未安装。",
}
_POLICY_LABELS = {
    "dispatch": {
        "default": "接受提案后执行",
    },
    "automation": {
        "allowed": "可按无人值守边界执行",
        "approval_required": "获得平台批准后自动执行，否则只生成提案",
        "forbidden": "必须由人工确认后执行",
    },
}


def build_task_brief_directory(
    instance: BotInstance,
    catalog: CapabilityCatalog | None,
    *,
    surface: str,
    catalog_reason_code: str = "",
) -> dict[str, Any]:
    """组装五节目录表单；外部解析结果由调用方补充。"""
    code = "" if catalog is not None else (catalog_reason_code or "catalog_unavailable")
    reason = _CATALOG_REASONS.get(code, "能力目录暂时无法读取。")
    return {
        "instance_id": str(instance.id),
        "surface": surface,
        "available": catalog is not None,
        "reason_code": code,
        "reason": "" if catalog is not None else reason,
        "catalog_revision": _safe_public_label(catalog.catalog_revision, 128) if catalog is not None else "",
        "scope": {
            "available": catalog is not None,
            "reason_code": code,
            "reason": "" if catalog is not None else reason,
            "options": [dict(item) for item in _SCOPE_OPTIONS],
            "resolved": None,
        },
        "target": {
            "available": False,
            "reason_code": code,
            "reason": reason,
            "required": False,
            "groups": [],
            "truncated": False,
            "selected": None,
            "errors": [],
        },
        "delivery": {
            "available": False,
            "reason_code": code,
            "reason": reason,
            "required": False,
            "kinds": [],
            "resolved": None,
        },
        "time_window": _params_projection(instance),
        "write_policy": {
            "available": catalog is not None,
            "reason_code": code,
            "reason": "" if catalog is not None else reason,
            "items": _capability_form_items(catalog, surface=surface) if catalog is not None else [],
        },
        "selection": normalize_task_brief_draft(None),
        "can_submit": True,
        "errors": [],
    }


def normalize_task_brief_draft(payload: Any) -> dict[str, Any]:
    """校验表单草稿；只允许已建模的协作字段与标量参数。"""
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise BotError("bot_collaboration_invalid_request", "任务简报表单必须是对象")
    allowed = {"scope", "target", "delivery", "declared_capabilities", "params"}
    if set(payload) - allowed:
        raise BotError("bot_collaboration_invalid_request", "任务简报表单含未知字段")

    raw_scope = payload.get("scope")
    scope: dict[str, Any] = {}
    if raw_scope not in (None, {}):
        if not isinstance(raw_scope, dict) or set(raw_scope) - {"relation_modes", "object_ids"}:
            raise BotError("bot_collaboration_invalid_request", "scope 只接受关系模式和对象引用")
        if raw_scope.get("relation_modes"):
            scope["relation_modes"] = raw_scope.get("relation_modes")
        if raw_scope.get("object_ids"):
            scope["object_ids"] = raw_scope.get("object_ids")
    normalized_scope = normalize_collaboration_request({"scope": scope})["scope"] if scope else {}
    if any(_has_host_path(item) for item in normalized_scope.get("object_ids") or []):
        raise BotError("bot_collaboration_invalid_request", "范围对象引用不能包含宿主机路径")

    target = normalize_collaboration_request({"target": payload.get("target")})["target"]
    if target is not None and _safe_resource_ref(target) is None:
        raise BotError("bot_collaboration_invalid_request", "目标引用不合法")
    declared = normalize_collaboration_request({"declared_capabilities": payload.get("declared_capabilities") or []})[
        "declared_capabilities"
    ]
    if any(
        _has_host_path(str(item.get("capability_id") or "")) or _has_host_path(str(item.get("version") or ""))
        for item in declared
    ):
        raise BotError("bot_collaboration_invalid_request", "能力声明不能包含宿主机路径")
    delivery = _normalize_delivery_selection(payload.get("delivery"))
    params = _normalize_params(payload.get("params"))
    return {
        "scope": normalized_scope,
        "target": target,
        "delivery": delivery,
        "declared_capabilities": declared,
        "params": params,
    }


async def resolve_task_brief_form(
    db: AsyncSession,
    *,
    user: User,
    instance: BotInstance,
    surface: str,
    catalog: CapabilityCatalog | None,
    catalog_reason_code: str,
    payload: Any = None,
    saved_task_brief: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """解析当前草稿的范围、目标、交付、参数与写入策略，不产生写入。"""
    draft = normalize_task_brief_draft(payload)
    form = build_task_brief_directory(
        instance,
        catalog,
        surface=surface,
        catalog_reason_code=catalog_reason_code,
    )
    form["selection"] = draft
    errors: list[dict[str, str]] = []
    _validate_params(draft["params"], form["time_window"], errors)

    if catalog is None:
        if _has_collaboration_selection(draft):
            if _native_thread_only(draft):
                thread_section, thread_errors = _thread_artifact_delivery_section(
                    draft.get("delivery"),
                    _saved_delivery(saved_task_brief),
                )
                form["delivery"] = thread_section
                errors.extend(thread_errors)
            elif collaboration_requires_plane_contract(draft):
                errors.append(_error("collaboration", catalog_reason_code or form["reason_code"], form["reason"]))
            else:
                form["delivery"] = _thread_artifact_delivery_section(
                    draft.get("delivery"),
                    _saved_delivery(saved_task_brief),
                )[0]
        form["errors"] = _dedupe_errors(errors)
        form["can_submit"] = not form["errors"]
        return form

    workspace_id = str(instance.plane_workspace_id or "")
    descriptor_index = {(item.capability_id, item.version): item for item in catalog.capabilities}
    policy_items = form["write_policy"]["items"]
    available_keys = {(item["capability_id"], item["version"]) for item in policy_items if item.get("available")}
    selected_keys = {(str(item["capability_id"]), str(item["version"])) for item in draft["declared_capabilities"]}
    for capability_id, version in sorted(selected_keys - set(descriptor_index)):
        errors.append(
            _error(
                "write_policy",
                "capability_unavailable",
                f"所选能力不在当前目录中：{capability_id}@{version}",
            )
        )
    for item in policy_items:
        key = (item["capability_id"], item["version"])
        item["selected"] = key in selected_keys
        if item["selected"] and not item.get("available"):
            errors.append(
                _error(
                    "write_policy",
                    str(item.get("reason_code") or "capability_unavailable"),
                    str(item.get("reason") or "所选能力当前不可用。"),
                )
            )
    selected_descriptors = [
        descriptor_index[key] for key in selected_keys if key in descriptor_index and key in available_keys
    ]
    relevant_descriptors = (
        selected_descriptors
        if selected_keys
        else [descriptor_index[key] for key in available_keys if key in descriptor_index]
    )

    scope_result = await _resolve_scope(
        db,
        user=user,
        workspace_id=workspace_id,
        draft=draft,
    )
    form["scope"]["resolved"] = scope_result
    if draft["scope"] and not scope_result["available"]:
        errors.append(_error("scope", scope_result["reason_code"], scope_result["reason"]))

    target_section, target_errors = await _resolve_targets(
        db,
        user=user,
        workspace_id=workspace_id,
        descriptors=relevant_descriptors,
        selected=selected_descriptors,
        draft_target=draft["target"],
    )
    form["target"] = target_section
    errors.extend(target_errors)
    selected_target = target_section.get("selected")

    delivery_section, delivery_errors = await _resolve_delivery(
        db,
        user=user,
        workspace_id=workspace_id,
        descriptors=relevant_descriptors,
        selected=selected_descriptors,
        target_section=target_section,
        selection=draft["delivery"],
        saved_delivery=_saved_delivery(saved_task_brief),
        saved_target=_saved_target(saved_task_brief),
    )
    form["delivery"] = delivery_section
    errors.extend(delivery_errors)
    resolved_delivery = (delivery_section.get("resolved") or {}).get("delivery")

    if draft["target"] and not selected_target:
        if not any(item["section"] == "target" for item in errors):
            errors.append(
                _error(
                    "target",
                    "bot_collaboration_target_changed",
                    "所选目标已失效或版本已变化，请重新选择。",
                )
            )
    for descriptor in selected_descriptors:
        if descriptor.target_kinds and not selected_target:
            errors.append(_error("target", "target_required", "所选能力需要先确定目标。"))
        elif selected_target and selected_target["kind"] not in descriptor.target_kinds:
            errors.append(_error("target", "bot_collaboration_target_not_allowed", "所选目标不适用于当前能力。"))
        if descriptor.delivery_kinds and not resolved_delivery:
            errors.append(_error("delivery", "delivery_required", "所选能力需要先确定交付位置。"))
        elif resolved_delivery and resolved_delivery["kind"] not in descriptor.delivery_kinds:
            errors.append(
                _error(
                    "delivery",
                    "bot_collaboration_delivery_not_allowed",
                    "所选交付位置不适用于当前能力。",
                )
            )
    if (
        surface == "automation"
        and _has_collaboration_selection(draft)
        and not resolved_delivery
        and not any(item["section"] == "delivery" for item in errors)
    ):
        errors.append(_error("delivery", "delivery_required", "自动运行必须提前绑定交付位置。"))

    form["errors"] = _dedupe_errors(errors)
    form["can_submit"] = not form["errors"]
    return form


def resolved_task_brief_collaboration(
    form: dict[str, Any],
    *,
    intent: str,
) -> dict[str, Any]:
    """把已解析表单收窄为运行与自动化可持久化的协作请求。"""
    selection = form.get("selection") if isinstance(form.get("selection"), dict) else {}
    raw_scope = selection.get("scope") if isinstance(selection.get("scope"), dict) else {}
    scope = {
        key: list(raw_scope[key])
        for key in ("relation_modes", "object_ids")
        if isinstance(raw_scope.get(key), list) and raw_scope[key]
    }
    target = _safe_resource_ref((form.get("target") or {}).get("selected"))
    delivery = _safe_delivery_ref(((form.get("delivery") or {}).get("resolved") or {}).get("delivery"))
    capabilities = [
        {
            "capability_id": str(item.get("capability_id") or ""),
            "version": str(item.get("version") or ""),
        }
        for item in selection.get("declared_capabilities") or []
        if isinstance(item, dict)
    ]
    result: dict[str, Any] = {
        "scope": scope,
        "target": target,
        "delivery": delivery,
        "declared_capabilities": capabilities,
        "unattended": True,
    }
    intent_text = str(intent or "").strip()
    if intent_text:
        result["intent"] = intent_text
    return result


def _normalize_delivery_selection(value: Any) -> dict[str, Any] | None:
    """校验交付表单选择；最终交付引用必须由服务端解析产生。"""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise BotError("bot_collaboration_invalid_request", "delivery 选择必须是对象")
    allowed = {"kind", "object_kind", "object_id", "path", "working_copy_id", "delivery_ref"}
    if set(value) - allowed:
        raise BotError("bot_collaboration_invalid_request", "delivery 选择含未知字段")
    kind = str(value.get("kind") or "").strip()
    if kind not in _DELIVERY_KIND_LABELS:
        raise BotError("bot_collaboration_delivery_not_allowed", "交付类型不受支持")
    normalized: dict[str, Any] = {"kind": kind}
    limits = {
        "object_kind": 128,
        "object_id": 8192,
        "path": 1024,
        "working_copy_id": 128,
    }
    for field, limit in limits.items():
        raw = value.get(field)
        if raw in (None, ""):
            continue
        if not isinstance(raw, str) or len(raw) > limit:
            raise BotError("bot_collaboration_invalid_request", f"delivery.{field} 不合法")
        field_value = raw.strip()
        if field == "path":
            field_value = _safe_display_path(field_value)
            if not field_value:
                raise BotError("bot_collaboration_invalid_request", "delivery.path 必须是项目内相对路径")
        elif field == "working_copy_id" and not _UUID_TEXT.fullmatch(field_value):
            raise BotError("bot_collaboration_invalid_request", "delivery.working_copy_id 不合法")
        elif _has_host_path(field_value):
            raise BotError("bot_collaboration_invalid_request", f"delivery.{field} 不能包含宿主机路径")
        normalized[field] = field_value
    if value.get("delivery_ref") is not None:
        delivery_ref = normalize_collaboration_request({"delivery": value.get("delivery_ref")})["delivery"]
        safe_delivery = _safe_delivery_ref(delivery_ref)
        if safe_delivery is None:
            raise BotError("bot_collaboration_delivery_unverified", "交付引用不合法")
        normalized["delivery_ref"] = safe_delivery
    return normalized


def _normalize_params(value: Any) -> dict[str, Any]:
    """限制表单参数规模，只接收可直接序列化的标量值。"""
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > MAX_PARAMS:
        raise BotError("bot_automation_invalid", "参数必须是有限对象")
    normalized: dict[str, Any] = {}
    for key, item in value.items():
        name = str(key or "")
        if not name or len(name) > 128 or _has_host_path(name):
            raise BotError("bot_automation_invalid", "参数字段不合法")
        if not isinstance(item, (str, int, float, bool)) and item is not None:
            raise BotError("bot_automation_invalid", "表单参数只接受标量值")
        if isinstance(item, str) and len(item) > 4000:
            raise BotError("bot_automation_invalid", "表单参数过长")
        if isinstance(item, str) and _has_host_path(item):
            raise BotError("bot_automation_invalid", "表单参数不能包含宿主机路径")
        if isinstance(item, float) and not math.isfinite(item):
            raise BotError("bot_automation_invalid", "表单参数必须是有限数值")
        normalized[name] = item
    return normalized


def _params_projection(instance: BotInstance) -> dict[str, Any]:
    """把清单声明的运行参数投影为时间窗表单，缺失时给出稳定原因。"""
    declaration = instance.manifest_snapshot or {}
    defaults = declaration.get("automation_defaults")
    schema = defaults.get("params_schema") if isinstance(defaults, dict) else None
    fields = _schema_fields(schema, limit=MAX_PARAMS)
    if not fields:
        return {
            "available": False,
            "reason_code": "time_window_not_declared",
            "reason": "当前 Bot 没有声明时间窗或运行参数。",
            "fields": [],
        }
    return {
        "available": True,
        "reason_code": "",
        "reason": "",
        "fields": fields,
    }


def _capability_form_items(catalog: CapabilityCatalog, *, surface: str) -> list[dict[str, Any]]:
    """把目录能力投影为可选写入策略，不返回原始输入 Schema。"""
    declared = [{"capability_id": item.capability_id, "version": item.version} for item in catalog.capabilities]
    negotiation = negotiate_declared_capabilities(catalog, declared)
    rejected = {(item["capability_id"], item["version"]): item["reason"] for item in negotiation.rejected}
    items: list[dict[str, Any]] = []
    for descriptor in catalog.capabilities[:MAX_CAPABILITIES]:
        if _has_host_path(descriptor.capability_id) or _has_host_path(descriptor.version):
            continue
        target_kinds = [value for item in descriptor.target_kinds if (value := _safe_public_label(item, 128))]
        delivery_kinds = [value for item in descriptor.delivery_kinds if (value := _safe_public_label(item, 128))]
        confirmation_rules = [
            value for item in descriptor.required_confirmation_rules if (value := _safe_public_label(item, 128))
        ]
        reason_code = rejected.get((descriptor.capability_id, descriptor.version), "")
        if (
            len(target_kinds) != len(descriptor.target_kinds)
            or len(delivery_kinds) != len(descriptor.delivery_kinds)
            or len(confirmation_rules) != len(descriptor.required_confirmation_rules)
        ):
            reason_code = reason_code or "capability_unavailable"
        items.append(
            {
                "capability_id": descriptor.capability_id,
                "version": descriptor.version,
                "title": _safe_public_label(descriptor.title, 200) or descriptor.capability_id,
                "description": _safe_public_label(descriptor.description, 4000),
                "action_key": _safe_public_label(descriptor.action_key, 128),
                "target_kinds": target_kinds,
                "delivery_kinds": delivery_kinds,
                "required_confirmation_rules": confirmation_rules,
                "risk": descriptor.risk,
                "reversible": descriptor.reversible,
                "unattended_policy": descriptor.unattended_policy,
                "lifecycle": _safe_public_label(descriptor.lifecycle, 32),
                "available": not reason_code,
                "reason_code": reason_code,
                "reason": _CAPABILITY_REASONS.get(reason_code, ""),
                "policy": _policy_projection(descriptor, surface=surface),
                "input_fields": _schema_fields(
                    descriptor.input_schema,
                    limit=20,
                    allow_array=True,
                ),
                "selected": False,
            }
        )
    return items


def _policy_projection(descriptor: CapabilityDescriptor, *, surface: str) -> dict[str, str]:
    """说明目录能力的确认和无人值守边界；运行前仍由 Plane 重新授权。"""
    if surface == "dispatch":
        label = _POLICY_LABELS["dispatch"]["default"]
    elif descriptor.unattended_policy in _POLICY_LABELS["automation"]:
        label = _POLICY_LABELS["automation"][descriptor.unattended_policy]
    else:
        label = "必须由人工确认后执行"
    return {
        "label": label,
        "reason": (
            "仍需资源 Owner 授权；强制确认规则不能由普通工具确认替代。"
            if descriptor.required_confirmation_rules
            else "仍需资源 Owner 授权，页面不替代运行前授权。"
        ),
    }


def _schema_fields(schema: Any, *, limit: int, allow_array: bool = False) -> list[dict[str, Any]]:
    """只投影标量或枚举字段的安全约束，保留用于表单的展示信息。"""
    if not isinstance(schema, dict) or not isinstance(schema.get("properties"), dict):
        return []
    required = set(str(item) for item in schema.get("required") or [] if isinstance(item, str))
    fields: list[dict[str, Any]] = []
    for raw_key, raw_spec in schema["properties"].items():
        if len(fields) >= limit:
            break
        key = str(raw_key or "").strip()
        if not key or len(key) > 128 or _has_host_path(key) or not isinstance(raw_spec, dict):
            continue
        field_type = str(raw_spec.get("type") or "string")
        allowed_types = {"string", "integer", "number", "boolean"}
        if allow_array:
            allowed_types.add("array")
        if field_type not in allowed_types:
            continue
        enum = raw_spec.get("enum")
        choices = []
        if isinstance(enum, list):
            for item in enum[:50]:
                if isinstance(item, str):
                    safe_choice = _safe_public_label(item, 200)
                    if safe_choice or item == "":
                        choices.append(safe_choice)
                elif isinstance(item, (int, float, bool)) and item is not None:
                    choices.append(item)
        item = {
            "key": key,
            "label": _safe_public_label(raw_spec.get("title") or key, 200) or key,
            "description": _safe_public_label(raw_spec.get("description"), 400),
            "type": field_type,
            "required": key in required,
            "choices": choices,
        }
        for source, target, maximum in (
            ("default", "default", None),
            ("minimum", "minimum", None),
            ("maximum", "maximum", None),
            ("minLength", "min_length", None),
            ("maxLength", "max_length", None),
            ("minItems", "min_items", None),
            ("maxItems", "max_items", None),
        ):
            value = raw_spec.get(source)
            if value is None or (maximum is not None and value > maximum):
                continue
            if source == "default" and value is not None and not isinstance(value, (str, int, float, bool)):
                continue
            if source == "default" and isinstance(value, str) and len(value) > 400:
                continue
            if source == "default" and isinstance(value, str) and value and not _safe_public_label(value, 400):
                continue
            item[target] = value
        format_value = str(raw_spec.get("format") or "").strip()
        if format_value in {"uuid", "date", "date-time", "uri"}:
            item["format"] = format_value
        if field_type == "array" and isinstance(raw_spec.get("items"), dict):
            item_type = str(raw_spec["items"].get("type") or "")
            if item_type in {"string", "integer", "number", "boolean"}:
                item["item_type"] = item_type
            item_format = str(raw_spec["items"].get("format") or "").strip()
            if item_format in {"uuid", "date", "date-time", "uri"}:
                item["item_format"] = item_format
        fields.append(item)
    return fields


async def _resolve_scope(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    draft: dict[str, Any],
) -> dict[str, Any]:
    """读取 Plane 当前范围；不把截断结果展示成完整范围。"""
    request = draft["scope"] or {}
    try:
        response = await bot_collaboration_client.resolve_scope(
            db,
            user=user,
            workspace_id=workspace_id,
            payload=request,
        )
    except BotError as exc:
        return {
            "available": False,
            "reason_code": str(exc.code),
            "reason": exc.message,
            "relation_modes": [
                item
                for item in request.get("relation_modes") or []
                if isinstance(item, str) and item in {option["key"] for option in _SCOPE_OPTIONS}
            ][:10],
            "objects": [],
            "object_count": 0,
            "truncated": False,
            "next_cursor": None,
        }
    response_modes = response.get("relation_modes")
    modes = (
        [
            str(item)
            for item in response_modes
            if isinstance(item, str) and item in {option["key"] for option in _SCOPE_OPTIONS}
        ][:10]
        if isinstance(response_modes, list)
        else []
    )
    objects = []
    raw_objects = response.get("objects")
    for raw in raw_objects[:MAX_SCOPE_OBJECTS] if isinstance(raw_objects, list) else []:
        ref = _safe_resource_ref(raw)
        if ref is None:
            continue
        reasons = [
            reason
            for reason in (_safe_reason(item) for item in raw.get("reasons") or [] if isinstance(item, str))
            if reason
        ][:10]
        objects.append(
            {
                **ref,
                "key": collaboration_digest(ref)[:16],
                "reasons": reasons,
                "valid_until": _safe_optional_label(raw.get("valid_until"), 64),
            }
        )
    return {
        "available": True,
        "reason_code": "",
        "reason": "",
        "relation_modes": modes,
        "objects": objects,
        "object_count": len(objects),
        "truncated": bool(response.get("truncated")),
        "next_cursor": _safe_optional_label(response.get("next_cursor"), 2048),
    }


async def _resolve_targets(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    descriptors: list[CapabilityDescriptor],
    selected: list[CapabilityDescriptor],
    draft_target: dict[str, Any] | None,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """按能力目录要求读取可见目标候选，并核查已选目标版本。"""
    if not descriptors:
        return {
            "available": False,
            "reason_code": "capability_not_selected",
            "reason": "尚未选择需要目标的能力。",
            "required": False,
            "groups": [],
            "truncated": False,
            "selected": None,
            "errors": [],
        }, []
    kinds: list[str] = []
    labels: dict[str, str] = {}
    for descriptor in descriptors:
        for kind in descriptor.target_kinds:
            if kind not in kinds:
                kinds.append(kind)
                labels[kind] = _safe_public_label(descriptor.title, 200) or descriptor.capability_id
    if not kinds:
        return {
            "available": False,
            "reason_code": "target_not_required",
            "reason": "当前能力不要求目标。",
            "required": bool(selected),
            "groups": [],
            "truncated": False,
            "selected": None,
            "errors": [],
        }, []
    if len(kinds) > MAX_TARGET_KINDS:
        return {
            "available": False,
            "reason_code": "target_kinds_truncated",
            "reason": "目标类型超过当前表单可安全展示的数量。",
            "required": bool(selected),
            "groups": [],
            "truncated": False,
            "selected": None,
            "errors": [],
        }, [_error("target", "target_kinds_truncated", "目标类型超过当前表单可安全展示的数量。")]

    results = await asyncio.gather(
        *[
            _resolve_target_kind(
                db,
                user=user,
                workspace_id=workspace_id,
                kind=kind,
                label=labels[kind],
            )
            for kind in kinds
        ]
    )
    groups: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    remaining = MAX_TARGET_CHOICES
    truncated = False
    for group, group_error in results:
        if remaining <= 0:
            truncated = True
            break
        group["choices"] = group["choices"][:remaining]
        remaining -= len(group["choices"])
        truncated = truncated or bool(group.get("truncated"))
        groups.append(group)
        if group_error:
            errors.append(group_error)
    section = {
        "available": True,
        "reason_code": "",
        "reason": "",
        "required": bool(selected),
        "groups": groups,
        "truncated": truncated,
        "selected": None,
        "errors": [item for item in errors],
    }
    if draft_target is not None:
        try:
            response = await bot_collaboration_client.resolve_target(
                db,
                user=user,
                workspace_id=workspace_id,
                payload={
                    "kind": draft_target["kind"],
                    "object_id": draft_target["object_id"],
                },
            )
        except BotError as exc:
            return section, [_error("target", str(exc.code), exc.message)]
        resolved = _safe_resource_ref(response.get("target"))
        if response.get("status") != "resolved" or resolved != draft_target:
            return section, [
                _error(
                    "target",
                    "bot_collaboration_target_changed",
                    "所选目标已失效或版本已变化，请重新选择。",
                )
            ]
        section["selected"] = {
            **resolved,
            "key": collaboration_digest(resolved)[:16],
            "label": _selected_target_label(response, groups, resolved),
            "status": _safe_public_label(response.get("status"), 64),
        }
    return section, errors


async def _resolve_target_kind(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    kind: str,
    label: str,
) -> tuple[dict[str, Any], dict[str, str] | None]:
    """读取一种目标类型的候选；候选只含安全引用、显示名与状态。"""
    group: dict[str, Any] = {
        "kind": kind,
        "label": label,
        "choices": [],
        "truncated": False,
    }
    try:
        response = await bot_collaboration_client.resolve_target(
            db,
            user=user,
            workspace_id=workspace_id,
            payload={"kind": kind},
        )
    except BotError as exc:
        return group, _error("target", str(exc.code), exc.message)
    raw_candidates = response.get("candidates")
    if not isinstance(raw_candidates, list):
        return group, _error("target", "target_candidates_invalid", "目标候选响应不完整。")
    seen: set[tuple[str, str, str, str]] = set()
    for raw in raw_candidates[:20]:
        if not isinstance(raw, dict):
            continue
        ref = _safe_resource_ref(raw.get("ref"))
        if ref is None:
            continue
        identity = (ref["provider"], ref["kind"], ref["object_id"], ref["version"])
        if identity in seen:
            continue
        seen.add(identity)
        label_text = _safe_public_label(raw.get("label"), 200) or _safe_public_label(ref["object_id"], 64) or "目标对象"
        group["choices"].append(
            {
                **ref,
                "key": collaboration_digest(ref)[:16],
                "label": label_text,
                "status": _safe_public_label(raw.get("status"), 64),
            }
        )
    group["truncated"] = bool(response.get("truncated")) or len(raw_candidates) > 20
    return group, None


def _saved_delivery(task_brief: dict[str, Any] | None) -> dict[str, Any] | None:
    """只从当前自动化已保存的任务简报读取可沿用的交付引用。"""
    if not isinstance(task_brief, dict):
        return None
    delivery = task_brief.get("delivery")
    return dict(delivery) if isinstance(delivery, dict) else None


def _saved_target(task_brief: dict[str, Any] | None) -> dict[str, Any] | None:
    """读取当前自动化已保存的目标，用于判断旧交付引用能否原样沿用。"""
    if not isinstance(task_brief, dict):
        return None
    target = task_brief.get("target")
    return dict(target) if isinstance(target, dict) else None


def _same_resource_ref(left: Any, right: Any) -> bool:
    """按共享引用字段比较目标；任一侧无效或字段变化都视为不同。"""
    if left is None or right is None:
        return left is None and right is None
    left_ref = _safe_resource_ref(left)
    return left_ref is not None and left_ref == _safe_resource_ref(right)


def _thread_artifact_delivery_section(
    selection: dict[str, Any] | None,
    saved_delivery: dict[str, Any] | None,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """为没有 Plane 目录的原生对话产物提供可提交投影。"""
    section = {
        "available": True,
        "reason_code": "",
        "reason": "",
        "required": False,
        "kinds": [
            {
                "kind": "THREAD_ARTIFACT",
                "label": _DELIVERY_KIND_LABELS["THREAD_ARTIFACT"][0],
                "description": _DELIVERY_KIND_LABELS["THREAD_ARTIFACT"][1],
                "available": True,
                "reason_code": "",
                "reason": "",
                "fields": [],
            }
        ],
        "resolved": None,
        "selected_kind": "THREAD_ARTIFACT" if selection else "",
    }
    if not isinstance(selection, dict) or selection.get("kind") != "THREAD_ARTIFACT":
        return section, []
    delivery = _safe_delivery_ref(selection.get("delivery_ref"))
    if selection.get("delivery_ref") is not None and (delivery is None or delivery != saved_delivery):
        return section, [_error("delivery", "bot_collaboration_delivery_unverified", "当前对话产物引用不完整。")]
    if delivery is None:
        delivery = {
            "provider": "synlora",
            "kind": "THREAD_ARTIFACT",
            "object_id": CURRENT_THREAD_ARTIFACT_OBJECT_ID,
            "version": "1",
        }
    section["resolved"] = {
        "available": True,
        "reason_code": "",
        "reason": "",
        "delivery": delivery,
        "display_path": "",
        "exists": False,
        "binding_label": (
            "沿用已绑定的当前对话产物"
            if delivery["object_id"] != CURRENT_THREAD_ARTIFACT_OBJECT_ID
            else "运行创建后绑定当前持续对话"
        ),
    }
    return section, []


async def _resolve_delivery(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    descriptors: list[CapabilityDescriptor],
    selected: list[CapabilityDescriptor],
    target_section: dict[str, Any],
    selection: dict[str, Any] | None,
    saved_delivery: dict[str, Any] | None,
    saved_target: dict[str, Any] | None,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """按能力目录与目标解析交付位置，不自动改选目录或对象。"""
    allowed: list[str] = []
    for descriptor in descriptors:
        for kind in descriptor.delivery_kinds:
            if kind in _DELIVERY_KIND_LABELS and kind not in allowed:
                allowed.append(kind)
    existing_thread = (
        selection is not None
        and selection.get("kind") == "THREAD_ARTIFACT"
        and isinstance(selection.get("delivery_ref"), dict)
        and selection.get("delivery_ref") == saved_delivery
    )
    if "THREAD_ARTIFACT" not in allowed:
        allowed.append("THREAD_ARTIFACT")
    allowed.sort(key=lambda item: ("THREAD_ARTIFACT", "PROJECT_FILE", "DOMAIN_OBJECT").index(item))
    target = target_section.get("selected")
    kinds = []
    for kind in allowed:
        label, description = _DELIVERY_KIND_LABELS[kind]
        available = True
        reason_code = ""
        reason = ""
        fields: list[dict[str, Any]] = []
        if kind == "THREAD_ARTIFACT":
            available = True
        elif kind == "PROJECT_FILE":
            fields = [
                {
                    "key": "path",
                    "label": "项目内路径",
                    "type": "string",
                    "required": True,
                    "max_length": 1024,
                },
                {
                    "key": "working_copy_id",
                    "label": "工作副本（可选）",
                    "type": "string",
                    "required": False,
                    "max_length": 128,
                },
            ]
            if target is None:
                available = False
                reason_code = "target_required"
                reason = "项目文件需要先选择目标。"
        elif target is None:
            available = False
            reason_code = "target_required"
            reason = "领域对象交付需要先选择目标。"
        kinds.append(
            {
                "kind": kind,
                "label": label,
                "description": description,
                "available": available,
                "reason_code": reason_code,
                "reason": reason,
                "fields": fields,
            }
        )
    if not kinds:
        section = {
            "available": False,
            "reason_code": "delivery_not_required",
            "reason": "当前能力未声明写操作交付。",
            "required": False,
            "kinds": [],
            "resolved": None,
            "selected_kind": selection["kind"] if selection else "",
        }
        errors = (
            [_error("delivery", "bot_collaboration_delivery_not_allowed", "当前能力不允许选择交付位置。")]
            if selection
            else []
        )
        return section, errors

    section = {
        "available": True,
        "reason_code": "",
        "reason": "",
        "required": bool(selected),
        "kinds": kinds,
        "resolved": None,
        "selected_kind": selection["kind"] if selection else "",
    }
    if selection is None:
        return section, []
    selected_kind = next((item for item in kinds if item["kind"] == selection["kind"]), None)
    if selected_kind is None:
        return section, [_error("delivery", "bot_collaboration_delivery_not_allowed", "当前能力不允许所选交付类型。")]
    if selection.get("delivery_ref") is not None and selection.get("delivery_ref") != saved_delivery:
        return section, [
            _error(
                "delivery",
                "bot_collaboration_delivery_unverified",
                "交付引用不属于当前自动化，请重新选择位置。",
            )
        ]
    if selected_kind["kind"] == "THREAD_ARTIFACT":
        delivery = _safe_delivery_ref(selection.get("delivery_ref"))
        if delivery is None and selection.get("delivery_ref") is None:
            delivery = {
                "provider": "synlora",
                "kind": "THREAD_ARTIFACT",
                "object_id": CURRENT_THREAD_ARTIFACT_OBJECT_ID,
                "version": "1",
            }
        if (
            delivery is not None
            and delivery["provider"] == "synlora"
            and delivery["kind"] == "THREAD_ARTIFACT"
            and (selection.get("delivery_ref") is None or existing_thread)
        ):
            binding_label = (
                "沿用已绑定的当前对话产物"
                if existing_thread and delivery["object_id"] != CURRENT_THREAD_ARTIFACT_OBJECT_ID
                else "运行创建后绑定当前持续对话"
            )
            section["resolved"] = {
                "available": True,
                "reason_code": "",
                "reason": "",
                "delivery": delivery,
                "display_path": "",
                "exists": False,
                "binding_label": binding_label,
            }
            return section, []
        return section, [_error("delivery", "bot_collaboration_delivery_unverified", "当前对话产物引用不完整。")]
    if (
        selected_kind["kind"] == "PROJECT_FILE"
        and not selection.get("path")
        and selection.get("delivery_ref")
        and selection.get("delivery_ref") == saved_delivery
        and _same_resource_ref(target, saved_target)
    ):
        delivery = _safe_delivery_ref(selection.get("delivery_ref"))
        if delivery is not None and delivery["provider"] == "plane" and delivery["kind"] == "PROJECT_FILE":
            section["resolved"] = {
                "available": True,
                "reason_code": "",
                "reason": "",
                "delivery": delivery,
                "display_path": "",
                "exists": False,
                "binding_label": "沿用已绑定的项目文件位置",
            }
            return section, []
        return section, [_error("delivery", "bot_collaboration_delivery_unverified", "项目文件引用不完整。")]
    if target is None:
        return section, [_error("delivery", "target_required", "请先选择目标，再确定交付位置。")]

    resolved, errors = await _resolve_selected_delivery(
        db,
        user=user,
        workspace_id=workspace_id,
        selection=selection,
        target=target,
    )
    section["resolved"] = resolved
    return section, errors


async def _resolve_selected_delivery(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    selection: dict[str, Any],
    target: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """向 Plane 解析一次明确交付；已有引用变化时失败关闭。"""
    kind = selection["kind"]
    if kind == "DOMAIN_OBJECT":
        object_kind = selection.get("object_kind") or target["kind"]
        object_id = selection.get("object_id") or target["object_id"]
        payload = {
            "kind": "DOMAIN_OBJECT",
            "object_kind": object_kind,
            "object_id": object_id,
        }
    else:
        path = selection.get("path")
        if not path:
            return {
                "available": False,
                "reason_code": "delivery_path_required",
                "reason": "项目文件需要填写规范位置。",
                "delivery": None,
            }, [_error("delivery", "delivery_path_required", "项目文件需要填写规范位置。")]
        payload = {
            "kind": "PROJECT_FILE",
            "chain_id": target["object_id"],
            "path": path,
        }
        if selection.get("working_copy_id"):
            payload["working_copy_id"] = selection["working_copy_id"]
    try:
        response = await bot_collaboration_client.resolve_delivery(
            db,
            user=user,
            workspace_id=workspace_id,
            payload=payload,
        )
    except BotError as exc:
        return {
            "available": False,
            "reason_code": str(exc.code),
            "reason": exc.message,
            "delivery": None,
        }, [_error("delivery", str(exc.code), exc.message)]
    status = str(response.get("status") or "")
    if status == "resolved":
        delivery = _safe_delivery_ref(response.get("delivery"))
        if delivery is None:
            message = "交付位置响应不完整，不能作为可提交引用。"
            return {
                "available": False,
                "reason_code": "bot_collaboration_delivery_unverified",
                "reason": message,
                "delivery": None,
            }, [_error("delivery", "bot_collaboration_delivery_unverified", message)]
        if (
            delivery["provider"] != "plane"
            or delivery["kind"] != kind
            or (kind == "DOMAIN_OBJECT" and delivery["object_id"] != object_id)
        ):
            message = "交付位置响应与所选目标或交付类型不一致。"
            return {
                "available": False,
                "reason_code": "bot_collaboration_target_changed",
                "reason": message,
                "delivery": None,
            }, [_error("delivery", "bot_collaboration_target_changed", message)]
        previous = selection.get("delivery_ref")
        if previous is not None and previous != delivery:
            message = "交付位置版本已经变化，请重新核对。"
            return {
                "available": False,
                "reason_code": "bot_collaboration_target_changed",
                "reason": message,
                "delivery": None,
            }, [_error("delivery", "bot_collaboration_target_changed", message)]
        display_path = ""
        if kind == "PROJECT_FILE":
            display_path = _safe_display_path(response.get("display_path") or selection.get("path"))
            if not display_path:
                message = "交付位置不是项目内规范路径。"
                return {
                    "available": False,
                    "reason_code": "bot_collaboration_delivery_unverified",
                    "reason": message,
                    "delivery": None,
                }, [_error("delivery", "bot_collaboration_delivery_unverified", message)]
        return {
            "available": True,
            "reason_code": "",
            "reason": "",
            "delivery": delivery,
            "display_path": display_path,
            "exists": bool(response.get("exists")),
        }, []
    if status == "needs_selection":
        raw_choices = response.get("candidates")
        choices = []
        for raw in raw_choices[:20] if isinstance(raw_choices, list) else []:
            if not isinstance(raw, dict):
                continue
            working_copy_id = str(raw.get("working_copy_id") or "")
            if not _UUID_TEXT.match(working_copy_id):
                continue
            choices.append(
                {
                    "working_copy_id": working_copy_id,
                    "branch": _safe_public_label(raw.get("branch"), 200),
                }
            )
        reason_code = _safe_reason(response.get("reason")) or "delivery_selection_required"
        message = "需要选择一个可写工作副本。" if choices else "没有可写的工作副本。"
        return {
            "available": False,
            "reason_code": reason_code,
            "reason": message,
            "delivery": None,
            "candidates": choices,
        }, [_error("delivery", reason_code, message)]
    reason_code = _safe_reason(response.get("reason")) or "bot_collaboration_delivery_unavailable"
    message = "交付位置当前不可用或没有访问权限。"
    return {
        "available": False,
        "reason_code": reason_code,
        "reason": message,
        "delivery": None,
    }, [_error("delivery", reason_code, message)]


def _validate_params(
    params: dict[str, Any],
    projection: dict[str, Any],
    errors: list[dict[str, str]],
) -> None:
    """按已投影的清单字段核对表单参数，最终保存仍由既有 Owner 校验。"""
    fields = projection.get("fields") or []
    by_key = {item["key"]: item for item in fields}
    if params and not fields:
        errors.append(_error("time_window", "bot_automation_invalid", "当前 Bot 不接受运行参数。"))
        return
    for key in params:
        if key not in by_key:
            errors.append(_error("time_window", "bot_automation_invalid", f"参数不含已声明字段：{key}"))
    for field in fields:
        key = field["key"]
        if key not in params:
            if field.get("required") and "default" not in field:
                errors.append(_error("time_window", "bot_automation_invalid", f"缺少必填参数：{key}"))
            continue
        value = params[key]
        expected = field.get("type")
        if expected == "boolean" and not isinstance(value, bool):
            errors.append(_error("time_window", "bot_automation_invalid", f"参数 {key} 必须是布尔值"))
        elif expected == "integer" and (isinstance(value, bool) or not isinstance(value, int)):
            errors.append(_error("time_window", "bot_automation_invalid", f"参数 {key} 必须是整数"))
        elif expected == "number" and (isinstance(value, bool) or not isinstance(value, (int, float))):
            errors.append(_error("time_window", "bot_automation_invalid", f"参数 {key} 必须是数字"))
        elif expected == "string" and not isinstance(value, str):
            errors.append(_error("time_window", "bot_automation_invalid", f"参数 {key} 必须是文本"))
        choices = field.get("choices") or []
        if choices and value not in choices:
            errors.append(_error("time_window", "bot_automation_invalid", f"参数 {key} 不在允许取值内"))
        if isinstance(value, str):
            if field.get("min_length") is not None and len(value) < field["min_length"]:
                errors.append(_error("time_window", "bot_automation_invalid", f"参数 {key} 过短"))
            if field.get("max_length") is not None and len(value) > field["max_length"]:
                errors.append(_error("time_window", "bot_automation_invalid", f"参数 {key} 过长"))
        if expected in {"integer", "number"} and not isinstance(value, bool):
            if field.get("minimum") is not None and value < field["minimum"]:
                params[key] = field["minimum"]
            if field.get("maximum") is not None and value > field["maximum"]:
                params[key] = field["maximum"]


def _has_collaboration_selection(draft: dict[str, Any]) -> bool:
    """判断草稿是否要求创建协作运行契约。"""
    return bool(
        draft.get("scope") or draft.get("target") or draft.get("delivery") or draft.get("declared_capabilities")
    )


def _native_thread_only(draft: dict[str, Any]) -> bool:
    """判断表单草稿是否只选择运行时绑定的当前对话产物。"""
    delivery = draft.get("delivery")
    scope = draft.get("scope") if isinstance(draft.get("scope"), dict) else {}
    return bool(
        isinstance(delivery, dict)
        and delivery.get("kind") == "THREAD_ARTIFACT"
        and not draft.get("target")
        and not draft.get("declared_capabilities")
        and not scope.get("relation_modes")
        and not scope.get("object_ids")
    )


def _safe_resource_ref(value: Any) -> dict[str, str] | None:
    """白名单投影一个共享资源引用。"""
    if not isinstance(value, dict):
        return None
    ref: dict[str, str] = {}
    for field, limit in (
        ("provider", 64),
        ("kind", 128),
        ("object_id", 8192),
        ("version", 512),
    ):
        raw = value.get(field)
        if not isinstance(raw, str) or not raw.strip() or len(raw) > limit:
            return None
        ref[field] = raw.strip()
        if _has_host_path(ref[field]):
            return None
    return ref


def _safe_delivery_ref(value: Any) -> dict[str, str] | None:
    """白名单投影一个交付引用，并限制共享协议允许的交付类型。"""
    ref = _safe_resource_ref(value)
    if ref is None or ref.get("kind") not in _DELIVERY_KIND_LABELS:
        return None
    return ref


def _selected_target_label(
    response: dict[str, Any],
    groups: list[dict[str, Any]],
    selected: dict[str, str],
) -> str:
    """优先使用 Plane 候选中的显示名，避免前端从对象类型猜名称。"""
    for group in groups:
        for choice in group.get("choices") or []:
            if _safe_resource_ref(choice) == selected:
                return (
                    _safe_public_label(choice.get("label"), 200)
                    or _safe_public_label(selected["object_id"], 64)
                    or "目标对象"
                )
    candidates = response.get("candidates")
    if isinstance(candidates, list) and candidates and isinstance(candidates[0], dict):
        label = _safe_public_label(candidates[0].get("label"), 200)
        if label:
            return label
    return _safe_public_label(selected["object_id"], 64) or "目标对象"


def _safe_display_path(value: Any) -> str:
    """只保留项目内相对路径，拒绝宿主机绝对路径与越界片段。"""
    text = str(value or "").strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    if not text or len(text) > 1024 or _has_absolute_path(text):
        return ""
    parts = text.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        return ""
    return text


def _safe_reason(value: Any) -> str:
    """只接受协议约定的稳定原因标识。"""
    text = str(value or "")
    return text if _SAFE_CODE.match(text) else ""


def _bounded_text(value: Any, limit: int) -> str:
    """压缩到单行并限制长度，不返回内部对象。"""
    if value is None or isinstance(value, (dict, list, tuple)):
        return ""
    return " ".join(str(value).split())[:limit]


def _safe_public_label(value: Any, limit: int) -> str:
    """领域显示名不得回显宿主机路径，缺失时退回稳定引用。"""
    text = _bounded_text(value, limit)
    if not text or _has_host_path(text):
        return ""
    return text


def _safe_optional_label(value: Any, limit: int) -> str | None:
    """可选文本在空值或对象输入时返回 None。"""
    text = _safe_public_label(value, limit)
    return text or None


def _has_host_path(text: str) -> bool:
    """识别绝对路径、本地文件 URI 与常见宿主机目录。"""
    value = str(text or "")
    return _has_absolute_path(value) or bool(_HOST_PATH.search(value))


def _has_absolute_path(value: str) -> bool:
    """识别绝对路径、家目录、UNC、盘符与本地文件 URI。"""
    text = str(value or "")
    return bool(
        text.startswith(("/", "~", "\\\\"))
        or _ABSOLUTE_PATH_TOKEN.search(text)
        or _UNC_PATH_TOKEN.search(text)
        or _UNC_BACKSLASH_PATH_TOKEN.search(text)
        or _LOCAL_FILE_URI.search(text)
    )


def _error(section: str, code: str, message: str) -> dict[str, str]:
    """生成表单内稳定的字段错误。"""
    return {
        "section": section,
        "reason_code": str(code or "invalid")[:64],
        "reason": str(message or "表单当前不能提交。")[:300],
    }


def _dedupe_errors(errors: list[dict[str, str]]) -> list[dict[str, str]]:
    """按字段与原因去重，避免重复请求产生相同错误。"""
    result = []
    seen = set()
    for item in errors:
        key = (item["section"], item["reason_code"], item["reason"])
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


__all__ = [
    "build_task_brief_directory",
    "normalize_task_brief_draft",
    "resolve_task_brief_form",
    "resolved_task_brief_collaboration",
]
