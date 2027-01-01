"""把运行契约中的精确能力装配成模型工具面。

能力工具只创建不可变领域提案，不直接提交业务写入；高后果动作的规则由执行层
中间件单独拦截，不能随实例的普通工具确认默认值关闭。
"""

from __future__ import annotations

import json
from typing import Any

from langchain_core.tools import StructuredTool
from sqlalchemy import select
from yuxi.repositories.bot_repository import BotRepository
from yuxi.services import bot_collaboration_service
from yuxi.services.bot_capability_runtime import (
    EXECUTION_MODE_AUTO,
    EXECUTION_MODE_PROPOSAL_ONLY,
    build_capability_args_schema,
    validate_capability_input,
)
from yuxi.services.bot_errors import BotError
from yuxi.storage.postgres.manager import pg_manager
from yuxi.storage.postgres.models_business import User


def build_capability_tools(context, collaboration: dict[str, Any]) -> list[StructuredTool]:
    """为运行契约中的每项有效能力装配一个提案工具。"""
    tools: list[StructuredTool] = []
    for raw_spec in collaboration.get("capability_descriptors") or []:
        if not isinstance(raw_spec, dict):
            continue
        spec = dict(raw_spec)
        tools.append(_build_tool(context=context, collaboration=collaboration, spec=spec))
    return tools


def _build_tool(*, context, collaboration: dict[str, Any], spec: dict[str, Any]) -> StructuredTool:
    """构造单能力工具：输入经过目录 Schema，提交只产生 Plane 提案。"""
    capability_id = str(spec.get("capability_id") or "")
    version = str(spec.get("version") or "")
    name = str(spec.get("name") or "")
    if not capability_id or not version or not name:
        raise BotError("bot_collaboration_adapter_missing", "能力工具描述不完整")
    rules = [str(item) for item in spec.get("required_confirmation_rules") or []]
    execution_mode = str(spec.get("execution_mode") or EXECUTION_MODE_PROPOSAL_ONLY)
    auto_execute = execution_mode == EXECUTION_MODE_AUTO
    if auto_execute:
        description = (
            f"{spec.get('title') or capability_id}（{capability_id}@{version}）。"
            f"{spec.get('description') or ''} "
            "该命令已获无人值守批准：提案创建后自动进入执行，无需用户确认。"
        )
    else:
        description = (
            f"{spec.get('title') or capability_id}（{capability_id}@{version}）。"
            f"{spec.get('description') or ''} "
            "该工具只创建不可变提案，不会直接写入；用户接受提案后由执行器提交。"
        )
    if rules:
        description += f" 强制确认规则：{', '.join(rules)}。"
    args_schema = build_capability_args_schema(spec)

    async def _create_proposal(**kwargs: Any) -> str:
        """校验工具参数并创建当前运行契约内的领域提案。"""
        input_value = {key: value for key, value in kwargs.items() if value is not None}
        validate_capability_input(spec.get("input_schema") or {}, input_value)
        async with pg_manager.get_async_session_context() as db:
            instance = await BotRepository(db).get_instance(str(collaboration.get("instance_id") or ""))
            item = await BotRepository(db).get_item(str(collaboration.get("item_id") or ""))
            user = await db.scalar(
                select(User).where(User.uid == str(getattr(context, "uid", "") or ""), User.is_deleted == 0)
            )
            if instance is None or item is None or user is None:
                raise BotError("bot_collaboration_invalid_request", "协作运行的执行上下文已不可用")
            row = await bot_collaboration_service.create_proposal_for_run(
                db,
                instance=instance,
                item=item,
                user=user,
                run_id=str(collaboration.get("run_id") or ""),
                capability_id=capability_id,
                capability_version=version,
                input_value=input_value,
            )
            return json.dumps(
                {
                    "proposal_id": row.proposal_id,
                    "proposal_version": row.proposal_version,
                    "capability": {"capability_id": capability_id, "version": version},
                    "action_key": row.action_key,
                    "status": row.status,
                    "diff": row.diff,
                    "risk": row.risk,
                    "reversible": row.reversible,
                    "required_confirmation_rules": list(row.required_rules or []),
                    "expires_at": row.expires_at.isoformat() + "Z",
                    "execution_mode": execution_mode,
                    "message": (
                        "提案已创建并按无人值守批准自动进入执行。"
                        if auto_execute
                        else "提案已创建，等待用户确认后执行；当前没有写入业务数据。"
                    ),
                },
                ensure_ascii=False,
            )

    return StructuredTool.from_function(
        coroutine=_create_proposal,
        name=name,
        description=description[:4000],
        args_schema=args_schema,
    )


__all__ = ["build_capability_tools"]
