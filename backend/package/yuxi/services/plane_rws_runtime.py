"""Plane Research Workspace（RWS）共享执行运行时。

按老平台口径闭合一次共享执行：Plane verify 复验绑定 → Runner execution-start →
binding.resolve → assets.materialize → 共享 Sandbox 执行（2s 轮询撤销）→ 容器删除
确认 → execution-finish → Plane finalize（回执与候选提交）→ 写 plane_rws_runs
回执投影。短期令牌只在内存中传递，不落库、不写日志；任何一步失败都 fail-closed，
绝不回落个人工作区。
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.agents.backends.sandbox.shared_executor import (
    SharedExecutionRequest,
    SharedExecutionResult,
    SharedSandboxExecutor,
)
from yuxi.repositories.plane_rws_run_repository import PlaneRwsRunRepository
from yuxi.services.plane_auth_service import PlaneConfig, plane_config
from yuxi.utils.logging_config import logger

REVOCATION_POLL_SECONDS = 2.0
# 控制面（Plane/Runner）共享一个客户端超时：覆盖长执行后的 finalize。
CONTROL_TIMEOUT_MARGIN_SECONDS = 600.0
DEFAULT_CHANGED_PATHS = ["outputs/synlora-result.txt"]


class PlaneRwsRuntimeError(RuntimeError):
    """Plane/Runner 绑定失效或执行失败；调用方不得回落个人工作区。"""


class PlaneRwsRuntime:
    """用短期 grant 驱动一次与 Plane 共享的 Sandbox 执行。"""

    def __init__(
        self,
        *,
        config: PlaneConfig,
        executor: SharedSandboxExecutor,
        http_client_factory: Any = httpx.AsyncClient,
    ) -> None:
        """保存依赖；不在构造期发起网络请求或创建 Sandbox。

        Args:
            config: Plane 集成配置（含 RWS API 与 Runner 地址）。
            executor: 提供共享 Sandbox 执行与停止确认的执行器。
            http_client_factory: 测试注入的控制面 HTTP client 工厂。
        """
        self._config = config
        self._executor = executor
        self._http_client_factory = http_client_factory

    async def execute(
        self,
        *,
        run_id: str,
        token: str,
        argv: list[str],
        cwd: str = ".",
        timeout_s: float = 1800.0,
        changed_paths: list[str] | None = None,
        outputs: dict | None = None,
        request_id: str = "",
    ) -> dict:
        """执行一个已由 Plane 签发的 agent run，返回不含令牌的运行回执。"""
        changed_paths = list(changed_paths or [])
        outputs = dict(outputs or {})
        request_id = request_id or f"synlora-{run_id}-{int(time.time())}"
        execution_id = f"rws-{hashlib.sha256(run_id.encode()).hexdigest()}"
        if not (self._config.plane_rws_api_url or "").strip():
            raise PlaneRwsRuntimeError("Plane RWS API 未配置")
        if (
            not (self._config.plane_rws_runner_url or "").strip()
            or not (self._config.plane_rws_runner_token or "").strip()
        ):
            raise PlaneRwsRuntimeError("Workspace Runner 未配置")
        control_timeout = max(
            float(self._config.plane_request_timeout_seconds),
            float(timeout_s) + CONTROL_TIMEOUT_MARGIN_SECONDS,
        )
        async with self._http_client_factory(timeout=control_timeout) as client:
            binding = await self._verify_plane_binding(client, run_id, token)
            identity = {"grant_id": binding["grant_id"], "token": token}
            await self._runner_request(client, "binding.execution-start", identity)
            try:
                runner_binding = await self._resolve_runner_binding(client, binding, token)
                assets_path = await self._materialize_assets(
                    client, runner_binding, binding.get("asset_items") or [], token
                )
                request = SharedExecutionRequest(
                    execution_id=execution_id,
                    workspace_path=str(runner_binding["workspace_path"]),
                    assets_path=assets_path,
                    argv=tuple(argv),
                    cwd=cwd,
                    timeout_s=float(timeout_s),
                )
                result = await self._execute_monitored(client, request, binding, token)
            finally:
                # 先等待执行器完成取消与容器删除确认，再向 Runner 确认停止；
                # 清理失败时禁止转交目录，占用登记由 Runner 持久保留。
                async def confirm_stopped():
                    """确认容器已删除后才撤销不可转交的执行占用。"""
                    await self._executor.confirm_stopped(execution_id)
                    await self._runner_request(client, "binding.execution-finish", identity)

                cleanup = asyncio.create_task(confirm_stopped())
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    await cleanup
                    raise
            finalize = await self._finalize_plane_run(
                client, run_id, token, request_id, 0 if result.ok else 1, changed_paths, outputs
            )
        return {
            "run_id": run_id,
            "study_id": binding.get("study_id", ""),
            "working_copy_id": binding.get("working_copy_id", ""),
            "grant_id": binding.get("grant_id", ""),
            "branch": binding.get("branch", ""),
            "execution_workspace": str(runner_binding["workspace_path"]),
            "execution_assets": assets_path,
            "ok": bool(result.ok),
            "content": result.content,
            "changed_paths": changed_paths,
            "outputs": outputs,
            "plane_receipt": finalize,
        }

    async def _execute_monitored(
        self, client, request: SharedExecutionRequest, binding: dict, token: str
    ) -> SharedExecutionResult:
        """监测撤销或到期，并等待执行器停止后才结束当前任务。"""
        task = asyncio.create_task(self._executor.execute(request))
        try:
            while True:
                done, _ = await asyncio.wait({task}, timeout=REVOCATION_POLL_SECONDS)
                if done:
                    return await task
                await self._resolve_runner_binding(client, binding, token)
        finally:
            if not task.done():
                task.cancel()
            stopped = asyncio.gather(task, return_exceptions=True)
            try:
                await asyncio.shield(stopped)
            except asyncio.CancelledError:
                await stopped
                raise

    async def _verify_plane_binding(self, client, run_id: str, token: str) -> dict:
        """向 Plane 复验 binding，绝不信任请求方传入的绑定对象。"""
        base = self._config.plane_rws_api_url.rstrip("/")
        try:
            response = await client.post(
                f"{base}/api/research/rws/agent-runs/{run_id}/verify/",
                headers={"Authorization": f"Bearer {token}"},
            )
        except httpx.HTTPError as exc:
            raise PlaneRwsRuntimeError(f"Plane 请求失败: {type(exc).__name__}") from exc
        if response.status_code != 200:
            raise PlaneRwsRuntimeError("Plane run binding 失效")
        binding = response.json().get("data") or {}
        if (
            not isinstance(binding, dict)
            or binding.get("run_id") != run_id
            or "run.execute" not in (binding.get("capabilities") or [])
        ):
            raise PlaneRwsRuntimeError("Plane run capability 不匹配")
        return binding

    async def _runner_request(self, client, action: str, payload: dict) -> dict:
        """调用固定 Runner action，并要求服务级 bearer 认证。"""
        base = self._config.plane_rws_runner_url.rstrip("/")
        service_token = self._config.plane_rws_runner_token
        try:
            response = await client.post(
                f"{base}/{action}",
                json=payload,
                headers={"Authorization": f"Bearer {service_token}"},
            )
            body = response.json()
        except httpx.HTTPError as exc:
            raise PlaneRwsRuntimeError(f"Workspace Runner 请求失败: {type(exc).__name__}") from exc
        except ValueError as exc:
            raise PlaneRwsRuntimeError("Workspace Runner 响应不是 JSON") from exc
        if response.status_code != 200 or not body.get("ok"):
            raise PlaneRwsRuntimeError(body.get("message") or "Workspace Runner 拒绝执行")
        return body.get("data") or {}

    async def _resolve_runner_binding(self, client, binding: dict, token: str) -> dict:
        """解析当前授权的物理 WorkingCopy 挂载路径。"""
        result = await self._runner_request(
            client, "binding.resolve", {"grant_id": binding["grant_id"], "token": token}
        )
        if not result.get("workspace_path"):
            raise PlaneRwsRuntimeError("Runner 未返回授权工作区")
        return result

    async def _materialize_assets(self, client, runner_binding: dict, items: list, token: str) -> str:
        """按需下载并二次校验只读资产，失败即中止运行。"""
        result = await self._runner_request(
            client,
            "assets.materialize",
            {"grant_id": runner_binding["grant_id"], "token": token, "items": items},
        )
        if not result.get("assets_path"):
            raise PlaneRwsRuntimeError("Runner 资产物化失败")
        return str(result["assets_path"])

    async def _finalize_plane_run(
        self,
        client,
        run_id: str,
        token: str,
        request_id: str,
        exit_status: int,
        changed_paths: list[str],
        outputs: dict,
    ) -> dict:
        """把委托人、输出与候选改动回传 Plane。"""
        base = self._config.plane_rws_api_url.rstrip("/")
        try:
            response = await client.post(
                f"{base}/api/research/rws/agent-runs/{run_id}/finalize/",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "request_id": request_id,
                    "exit_status": exit_status,
                    "changed_paths": changed_paths or DEFAULT_CHANGED_PATHS,
                    "outputs": outputs,
                },
            )
        except httpx.HTTPError as exc:
            raise PlaneRwsRuntimeError(f"Plane 请求失败: {type(exc).__name__}") from exc
        if response.status_code != 200:
            raise PlaneRwsRuntimeError("Plane run receipt 保存失败")
        data = response.json().get("data")
        return data if isinstance(data, dict) else {}


class PlaneRwsRunService:
    """RWS 共享执行用例：编排运行时并把不含令牌的回执写入 PostgreSQL。"""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.runs = PlaneRwsRunRepository(db)

    async def execute(
        self,
        *,
        run_id: str,
        token: str,
        argv: list[str],
        cwd: str = ".",
        timeout_s: float = 1800.0,
        changed_paths: list[str] | None = None,
        outputs: dict | None = None,
        request_id: str = "",
    ) -> dict:
        """执行一次共享 run 并持久化回执；执行失败不落回执（老平台口径）。"""
        runtime = PlaneRwsRuntime(config=plane_config, executor=SharedSandboxExecutor())
        started = time.time()
        try:
            projection = await runtime.execute(
                run_id=run_id,
                token=token,
                argv=argv,
                cwd=cwd,
                timeout_s=timeout_s,
                changed_paths=changed_paths,
                outputs=outputs,
                request_id=request_id,
            )
        except PlaneRwsRuntimeError as exc:
            logger.warning(f"plane rws run failed: run={run_id} message={exc}")
            raise
        logger.info(f"plane rws run finished: run={run_id} ok={projection['ok']} duration={time.time() - started:.1f}s")
        row = await self.runs.upsert(projection)
        await self.db.commit()
        return row.to_dict()
