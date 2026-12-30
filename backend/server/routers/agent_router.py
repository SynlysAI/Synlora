from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.agents.buildin import AgentBackendNotFoundError, get_agent_backend, list_agent_backend_info
from yuxi.agents.context import filter_declared_config
from yuxi.repositories.agent_repository import (
    AgentRepository,
    is_builtin_agent,
    is_published_template,
    published_manifest,
    user_can_access_agent,
    user_can_manage_agent,
)
from yuxi.repositories.bot_repository import BotRepository
from yuxi.repositories.conversation_repository import ConversationRepository
from yuxi.repositories.market_repository import MarketRepository
from yuxi.services.agent_request_queue_service import (
    cancel_queued_request as cancel_queued_request_svc,
    continue_thread_queue,
    finalize_dispatch,
    get_request as get_request_svc,
    get_thread_queue_snapshot,
    steer_queued_request,
    stream_request_events,
)
from yuxi.services.agent_config_service import prepare_agent_config_write
from yuxi.services.conversation_service import require_writable_conversation
from yuxi.services.agent_run_service import (
    cancel_agent_run_view,
    create_resume_run_view,
    get_active_run_by_thread,
    get_agent_run_langfuse_link,
    get_agent_run_result,
    get_agent_run_view,
    stream_agent_run_events,
)
from yuxi.services.input_message_service import build_chat_input_message
from yuxi.services.market_service import sync_official_template_source
from yuxi.services.agent_request_service import RunOrigin, AgentRequestInput, submit_agent_request
from yuxi.storage.postgres.manager import pg_manager
from yuxi.storage.postgres.models_business import User

from server.utils.auth_middleware import (
    get_admin_user,
    get_db,
    get_required_directory_user,
    get_required_user,
    get_superadmin_user,
)

agent_router = APIRouter(prefix="/agent", tags=["agent"])


class AgentCreate(BaseModel):
    name: str
    backend_id: str = "ChatbotAgent"
    slug: str | None = None
    description: str | None = None
    icon: str | None = None
    pics: list[str] | None = None
    config_json: dict | None = None
    share_config: dict | None = None
    is_subagent: bool | None = None
    set_default: bool = False


class AgentUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    icon: str | None = None
    pics: list[str] | None = None
    config_json: dict | None = None
    share_config: dict | None = None
    is_subagent: bool | None = None


class AgentRunCreate(BaseModel):
    query: str | None = Field(None, description="用户输入的问题")
    agent_slug: str = Field(..., description="智能体 slug")
    thread_id: str = Field(..., description="会话线程 ID")
    meta: dict = Field(default_factory=dict, description="可选，请求追踪信息，例如 request_id")
    image_content: str | list[str] | None = Field(
        None, description="可选，base64 图片内容：单张传字符串，多张传数组（最多 10 张）"
    )
    model_spec: str | None = Field(None, description="可选，对话级模型覆盖，优先级高于智能体配置")
    tool_approval_mode: str | None = Field(None, description="可选，本次运行的工具审批模式覆盖")
    resume: Any | None = Field(None, description="可选，恢复时传给 LangGraph 的输入载荷，非布尔值")
    created_by_run_id: str | None = Field(None, description="可选，创建本 run 的父 run ID；resume 时为被恢复的 run ID")
    queue_policy: str = Field(
        "enqueue",
        description="排队策略：enqueue（默认排队）、reject（运行中拒绝）或 steer（优先接替）",
    )


def _filter_agent_config_json(backend_id: str, config_json: dict | None) -> dict:
    backend = get_agent_backend(backend_id)
    context_schema = backend.context_schema
    return filter_declared_config(config_json or {}, context_schema=context_schema)


async def _serialize_agent(
    repo: AgentRepository,
    item,
    user: User,
    *,
    include_configurable_items: bool = False,
    backend_info_cache: dict[tuple[str, bool, str], dict] | None = None,
) -> dict:
    try:
        data = await repo.serialize(
            item,
            user=user,
            include_configurable_items=include_configurable_items,
            backend_info_cache=backend_info_cache,
        )
        data["config_json"] = _redact_private_agent_model(
            _filter_agent_config_json(item.backend_id, data.get("config_json")), user
        )
    except AgentBackendNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return data


def _redact_private_agent_model(config_json: dict | None, user: User) -> dict | None:
    """共享 Agent 的配置不向无权用户暴露私有模型 spec。"""
    if not isinstance(config_json, dict):
        return config_json
    context = config_json.get("context")
    if not isinstance(context, dict):
        return config_json
    model_spec = context.get("model")
    if not isinstance(model_spec, str) or not model_spec.strip():
        return config_json
    from yuxi.models.providers.cache import model_cache

    info = model_cache.get_model_info(model_spec.strip())
    if info is None:
        # u- 前缀是保留给私有模型的命名空间；缓存未命中时也按私有处理。
        if model_spec.strip().startswith("u-"):
            return {**config_json, "context": {**context, "model": ""}}
        return config_json
    if info.owner_uid is not None and info.owner_uid != str(user.uid):
        return {**config_json, "context": {**context, "model": ""}}
    return config_json


@agent_router.get("/backends")
async def list_agent_backends(current_user: User = Depends(get_required_user)):
    infos = await list_agent_backend_info()
    return {"backends": [{**info, "type": "agent_backend"} for info in infos]}


@agent_router.get("/backends/{backend_id}")
async def get_agent_backend_detail(
    backend_id: str,
    current_user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        backend = get_agent_backend(backend_id)
    except AgentBackendNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    info = await backend.get_info(user_role=current_user.role, db=db, user=current_user)
    return {**info, "backend_id": backend_id, "type": "agent_backend"}


@agent_router.get("")
async def list_agents(
    include_subagents: bool = Query(False),
    current_user: User = Depends(get_required_directory_user),
    db: AsyncSession = Depends(get_db),
):
    """列出可见主智能体；Plane 系统委托身份也可读取目录，用于按清单角色匹配。"""
    repo = AgentRepository(db)
    await repo.ensure_default_agent()
    items = await repo.list_visible(user=current_user, include_subagent_definitions=include_subagents)
    backend_info_cache: dict[tuple[str, bool, str], dict] = {}
    agents = [await _serialize_agent(repo, item, current_user, backend_info_cache=backend_info_cache) for item in items]
    return {"agents": agents}


@agent_router.get("/default")
async def get_default_agent(current_user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    repo = AgentRepository(db)
    item = await repo.ensure_default_agent()
    if not item or not user_can_access_agent(current_user, item):
        raise HTTPException(status_code=404, detail="默认智能体不可访问")
    return {"agent": await _serialize_agent(repo, item, current_user, include_configurable_items=True)}


@agent_router.post("")
async def create_agent(
    payload: AgentCreate, current_user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)
):
    try:
        backend = get_agent_backend(payload.backend_id)
    except AgentBackendNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if payload.set_default:
        raise HTTPException(status_code=422, detail="默认智能体已固定为内置智能助手")

    repo = AgentRepository(db)
    try:
        config_json, config_resource_access = await prepare_agent_config_write(
            payload.config_json or {},
            context_schema=backend.context_schema,
            db=db,
            user=current_user,
        )
        item = await repo.create(
            name=payload.name,
            slug=payload.slug,
            backend_id=payload.backend_id,
            description=payload.description,
            icon=payload.icon,
            pics=payload.pics,
            config_json=config_json,
            config_resource_access=config_resource_access,
            share_config=payload.share_config,
            is_default=payload.set_default,
            is_subagent=payload.is_subagent,
            created_by=str(current_user.uid),
            creator=current_user,
        )
        if is_published_template(item):
            await sync_official_template_source(db, item.slug)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"agent": await _serialize_agent(repo, item, current_user, include_configurable_items=True)}


def _market_retired() -> JSONResponse:
    """旧智能体市场已退场；显式返回 410 并带弃用标记。"""
    return JSONResponse(
        status_code=410,
        content={
            "error": "agent_market_retired",
            "message": "旧智能体市场已下线；请使用工作区市场或继续管理已安装的 Bot。",
        },
        headers={"Deprecation": "true", "X-Retired-Api": "agent-market"},
    )


@agent_router.get("/market")
async def list_market_agents(
    current_user: User = Depends(get_required_user),
):
    """旧市场列表已下线。"""
    del current_user
    return _market_retired()


@agent_router.get("/market/pending")
async def list_market_pending(
    current_user: User = Depends(get_admin_user),
):
    """旧市场待审列表已下线。"""
    del current_user
    return _market_retired()


@agent_router.post("/{agent_id}/market/submit")
async def submit_market_review(
    agent_id: str,
    current_user: User = Depends(get_required_user),
):
    """旧市场申请入口已下线。"""
    del agent_id, current_user
    return _market_retired()


@agent_router.post("/{agent_id}/market/approve")
async def approve_market_review(
    agent_id: str,
    current_user: User = Depends(get_admin_user),
):
    """旧市场审核入口已下线。"""
    del agent_id, current_user
    return _market_retired()


@agent_router.post("/{agent_id}/market/reject")
async def reject_market_review(
    agent_id: str,
    current_user: User = Depends(get_admin_user),
):
    """旧市场驳回入口已下线。"""
    del agent_id, current_user
    return _market_retired()


@agent_router.post("/{agent_id}/install")
async def install_market_agent(
    agent_id: str,
    current_user: User = Depends(get_required_user),
):
    """旧市场安装入口已下线。"""
    del agent_id, current_user
    return _market_retired()


@agent_router.get("/{agent_id}")
async def get_agent(agent_id: str, current_user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)):
    repo = AgentRepository(db)
    agent_slug = agent_id  # 兼容既有路径参数名；这里实际是 Agent.slug。
    item = await repo.get_visible_by_slug(
        slug=agent_slug,
        user=current_user,
        kind="any",
    )
    if not item:
        raise HTTPException(status_code=404, detail="智能体不存在")
    return {"agent": await _serialize_agent(repo, item, current_user, include_configurable_items=True)}


@agent_router.put("/{agent_id}")
async def update_agent(
    agent_id: str,
    payload: AgentUpdate,
    current_user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
):
    repo = AgentRepository(db)
    agent_slug = agent_id  # 兼容既有路径参数名；这里实际是 Agent.slug。
    item = await repo.get_visible_by_slug(
        slug=agent_slug,
        user=current_user,
        kind="any",
        for_update=True,
    )
    if not item:
        raise HTTPException(status_code=404, detail="智能体不存在")
    if not user_can_manage_agent(current_user, item):
        raise HTTPException(status_code=403, detail="不能编辑非自己创建的智能体")
    was_template = is_published_template(item)

    try:
        backend = get_agent_backend(item.backend_id)
        fields_set = payload.model_fields_set
        if "description" in fields_set and payload.description is None:
            item.description = None
        if "icon" in fields_set and payload.icon is None:
            item.icon = None

        config_json = None
        config_resource_access = None
        if payload.config_json is not None:
            config_json, config_resource_access = await prepare_agent_config_write(
                payload.config_json,
                context_schema=backend.context_schema,
                db=db,
                user=current_user,
            )

        updated = await repo.update(
            item,
            name=payload.name,
            description=payload.description,
            icon=payload.icon,
            pics=payload.pics,
            config_json=config_json,
            config_resource_access=config_resource_access,
            share_config=payload.share_config,
            is_subagent=payload.is_subagent,
            updated_by=str(current_user.uid),
            updater=current_user,
        )
        if was_template or is_published_template(updated):
            await sync_official_template_source(db, updated.slug)
    except AgentBackendNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"agent": await _serialize_agent(repo, updated, current_user, include_configurable_items=True)}


@agent_router.delete("/{agent_id}")
async def delete_agent(
    agent_id: str, current_user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)
):
    repo = AgentRepository(db)
    agent_slug = agent_id  # 兼容既有路径参数名；这里实际是 Agent.slug。
    item = await repo.get_visible_by_slug(
        slug=agent_slug,
        user=current_user,
        kind="any",
        for_update=True,
    )
    if not item:
        raise HTTPException(status_code=404, detail="智能体不存在")
    if not user_can_manage_agent(current_user, item):
        raise HTTPException(status_code=403, detail="不能删除非自己创建的智能体")
    if is_builtin_agent(item):
        raise HTTPException(status_code=409, detail="内置智能体不能删除")
    if await BotRepository(db).has_instances_for_bot_slug(item.slug):
        raise HTTPException(status_code=409, detail="该智能体仍被常驻 Bot 实例引用，不能删除")
    if await MarketRepository(db).has_active_official_source(item.slug):
        raise HTTPException(status_code=409, detail="该智能体仍被官方市场作品引用，不能删除")
    await repo.delete(agent=item)
    return {"success": True}


@agent_router.post("/{agent_id}/set_default")
async def set_agent_default(
    agent_id: str,
    current_user: User = Depends(get_admin_user),
    db: AsyncSession = Depends(get_db),
):
    repo = AgentRepository(db)
    agent_slug = agent_id  # 兼容既有路径参数名；这里实际是 Agent.slug。
    item = await repo.get_by_slug(agent_slug)
    if not item:
        raise HTTPException(status_code=404, detail="智能体不存在")
    try:
        updated = await repo.set_default(agent=item, updated_by=str(current_user.uid))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"agent": await _serialize_agent(repo, updated, current_user, include_configurable_items=True)}


@agent_router.post("/runs")
async def create_agent_run(
    payload: AgentRunCreate,
    current_user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
):
    origin = RunOrigin(source="chat", channel="web")
    if payload.thread_id:
        conversation = await require_writable_conversation(
            ConversationRepository(db),
            str(payload.thread_id),
            str(current_user.uid),
        )
        if getattr(conversation, "agent_id", None) == "passport-meeting":
            if payload.agent_slug != conversation.agent_id:
                raise HTTPException(status_code=404, detail="对话线程不存在")
            plane = (conversation.extra_metadata or {}).get("plane") or {}
            if plane.get("surface") != "schedule" or payload.resume is not None:
                raise HTTPException(status_code=403, detail="会议会话仅支持只读追问")
            agent = await AgentRepository(db).get_visible_by_slug(slug=conversation.agent_id, user=current_user)
            if not agent or "schedule" not in published_manifest(agent).surfaces:
                raise HTTPException(status_code=403, detail="会议助手当前不可用")
            # Only inherit the restricted tool surface. Never forward the meeting's
            # Plane credentials, research grants, or client-selected runtime metadata.
            origin = RunOrigin(source="chat", channel="web", metadata={"plane": {"surface": "schedule"}})
            payload = payload.model_copy(update={
                "meta": {"request_id": payload.meta.get("request_id")},
                "model_spec": None,
                "tool_approval_mode": None,
            })
    # resume 路径：恢复已有 LangGraph 状态，跳过 request 入队与派发，直接新建 run。
    if payload.resume is not None:
        if payload.queue_policy != "enqueue":
            raise HTTPException(status_code=422, detail="queue_policy 仅支持普通 Chat 请求")
        return await create_resume_run_view(
            agent_slug=payload.agent_slug,
            thread_id=payload.thread_id,
            meta=dict(payload.meta or {}),
            current_uid=str(current_user.uid),
            db=db,
            resume=payload.resume,
            created_by_run_id=payload.created_by_run_id,
        )

    # 普通 chat 路径：写入 request + message，立即派发或入队等待。
    meta = dict(payload.meta or {})
    request_id = meta.get("request_id") or str(uuid.uuid4())
    meta["request_id"] = request_id

    try:
        input_message = build_chat_input_message(payload.query or "", payload.image_content)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return await submit_agent_request(
        request_input=AgentRequestInput(
            agent_slug=payload.agent_slug,
            thread_id=payload.thread_id,
            request_id=request_id,
            input_message=input_message,
            origin=origin,
            request_metadata={**meta, "tool_approval_mode": payload.tool_approval_mode},
            model_spec=payload.model_spec,
            tool_approval_mode=payload.tool_approval_mode,
            queue_policy=payload.queue_policy,
        ),
        current_user=current_user,
        db=db,
    )


@agent_router.get("/requests/{request_id}")
async def get_request(
    request_id: str,
    current_user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
):
    result = await get_request_svc(db=db, request_id=request_id, uid=str(current_user.uid))
    if not result:
        raise HTTPException(status_code=404, detail="请求不存在")
    return {"request": result}


@agent_router.get("/thread/{thread_id}/requests")
async def list_thread_requests(
    thread_id: str,
    current_user: User = Depends(get_required_user),
    agent_slug: str = Query(..., description="智能体 slug"),
    db: AsyncSession = Depends(get_db),
):
    return await get_thread_queue_snapshot(
        db=db,
        uid=str(current_user.uid),
        agent_slug=agent_slug,
        thread_id=thread_id,
    )


@agent_router.post("/thread/{thread_id}/requests/continue")
async def continue_thread_requests(
    thread_id: str,
    current_user: User = Depends(get_required_user),
    agent_slug: str = Query(..., description="智能体 slug"),
    db: AsyncSession = Depends(get_db),
):
    dispatch = await continue_thread_queue(
        db=db,
        uid=str(current_user.uid),
        agent_slug=agent_slug,
        thread_id=thread_id,
    )
    await finalize_dispatch(db=db, dispatch=dispatch)
    return {"status": "dispatched", "request_id": dispatch.request_id, "run_id": dispatch.run_id}


@agent_router.post("/requests/{request_id}/cancel")
async def cancel_request(
    request_id: str,
    current_user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
):
    status = await cancel_queued_request_svc(request_id=request_id, current_uid=str(current_user.uid), db=db)
    await db.commit()
    return {"request_id": request_id, "status": status}


@agent_router.post("/requests/{request_id}/steer")
async def steer_request(
    request_id: str,
    current_user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
):
    result = await steer_queued_request(request_id=request_id, current_uid=str(current_user.uid), db=db)
    await db.commit()
    return result


@agent_router.get("/requests/{request_id}/events")
async def stream_request_events_route(
    request_id: str,
    current_user: User = Depends(get_required_user),
):
    return StreamingResponse(
        stream_request_events(
            request_id=request_id,
            uid=str(current_user.uid),
            db_session_factory=pg_manager.get_async_session_context,
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@agent_router.get("/runs/{run_id}")
async def get_agent_run(
    run_id: str, current_user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)
):
    return await get_agent_run_view(run_id=run_id, current_uid=str(current_user.uid), db=db)


@agent_router.get("/runs/{run_id}/result")
async def get_agent_run_result_route(
    run_id: str, current_user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)
):
    return await get_agent_run_result(run_id=run_id, current_uid=str(current_user.uid), db=db)


@agent_router.get("/runs/{run_id}/langfuse")
async def get_agent_run_langfuse_link_route(
    run_id: str, current_user: User = Depends(get_superadmin_user), db: AsyncSession = Depends(get_db)
):
    return await get_agent_run_langfuse_link(run_id=run_id, current_uid=str(current_user.uid), db=db)


@agent_router.post("/runs/{run_id}/cancel")
async def cancel_agent_run(
    run_id: str, current_user: User = Depends(get_required_user), db: AsyncSession = Depends(get_db)
):
    return await cancel_agent_run_view(run_id=run_id, current_uid=str(current_user.uid), db=db)


@agent_router.get("/runs/{run_id}/events")
async def stream_run_events(
    run_id: str,
    after_seq: str = "0-0",
    verbose: bool = Query(default=True, description="是否返回完整事件载荷；false 时仅返回 UI/客户端消费所需字段"),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    current_user: User = Depends(get_required_user),
):
    cursor = last_event_id or after_seq
    return StreamingResponse(
        stream_agent_run_events(run_id=run_id, after_seq=cursor, current_uid=str(current_user.uid), verbose=verbose),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@agent_router.get("/thread/{thread_id}/active_run")
async def get_thread_active_run(
    thread_id: str,
    current_user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
):
    return await get_active_run_by_thread(thread_id=thread_id, current_uid=str(current_user.uid), db=db)
