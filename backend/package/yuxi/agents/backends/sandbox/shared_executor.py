"""Plane RWS 共享执行 Sandbox：一次性容器内运行固定 argv 并保证容器回收。

Sandbox 只持有两个宿主挂载（由 provisioner 在允许根内校验后绑定）：WorkingCopy
读写挂载在 ``/workspace``、只读资产挂载在 ``/assets``。argv、stdin、输出与退出码
都经 Sandbox 私有文件传递，不经交互式终端捕获，保证字节级输出与精确退出码；
进程终止以容器删除为准（Sandbox 网络为内部网络，命令期间无可信域外出网）。
"""

from __future__ import annotations

import asyncio
import base64
import shlex
from collections.abc import Callable, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

import httpx

from .provider import build_provisioner_client, sandbox_id_for_thread, sandbox_provisioner_token
from .provisioner_client import ProvisionerClient

# 容器内固定路径与 docker/sandbox_provisioner/app.py 的共享挂载契约保持一致。
SHARED_WORKSPACE_MOUNT_PATH = "/workspace"
SHARED_UID = "plane-rws"
RUN_SCRIPT_PATH = "/home/gem/.plane-rws-run.sh"
RUN_EXIT_PATH = "/home/gem/.plane-rws-exit"
RUN_OUTPUT_PATH = "/home/gem/.plane-rws-output"
# 与老平台 RWS 运行时一致：合并输出保留尾部 64KiB。
OUTPUT_TAIL_BYTES = 65_536
WAIT_POLL_SECONDS = 10
HTTP_TIMEOUT_SECONDS = WAIT_POLL_SECONDS + 60
_RUNNING_STATUSES = frozenset({"running", "no_change_timeout"})


class _SharedExecutionTimeout(Exception):
    """执行超过 deadline，进程由容器删除终止。"""


def _normalize_cwd(cwd: str) -> str:
    """校验 WorkingCopy 内相对工作目录；非法路径直接拒绝，不进入脚本。"""
    text = str(cwd or ".").replace("\\", "/") or "."
    pure = PurePosixPath(text)
    if pure.is_absolute() or any(part in {"", ".."} for part in pure.parts):
        raise ValueError("cwd 必须是工作区内的相对路径")
    return pure.as_posix()


def _render_run_script(argv: Sequence[str], cwd: str) -> str:
    """生成一次性执行脚本：stdin 关闭、输出保留尾部、退出码精确透传。"""
    workspace_cwd = SHARED_WORKSPACE_MOUNT_PATH if cwd == "." else f"{SHARED_WORKSPACE_MOUNT_PATH}/{cwd}"
    pipeline = f"{shlex.join(list(argv))} </dev/null 2>&1 | tail -c {OUTPUT_TAIL_BYTES} >{shlex.quote(RUN_OUTPUT_PATH)}"
    change_dir = (
        f"mkdir -p -- {shlex.quote(workspace_cwd)} && cd -- {shlex.quote(workspace_cwd)} "
        f"|| {{ printf 127 >{shlex.quote(RUN_EXIT_PATH)}; exit 127; }}"
    )
    return "\n".join(
        [
            "#!/bin/bash",
            "# 由 Synlora 生成：在 Plane 共享 WorkingCopy 中执行固定 argv。",
            "set +e",
            f"rm -f -- {shlex.quote(RUN_EXIT_PATH)} {shlex.quote(RUN_OUTPUT_PATH)}",
            change_dir,
            pipeline,
            "status=${PIPESTATUS[0]}",
            f"printf '%s' \"$status\" >{shlex.quote(RUN_EXIT_PATH)}",
            'exit "$status"',
            "",
        ]
    )


@dataclass(frozen=True)
class SharedExecutionRequest:
    """一次共享执行请求（宿主路径由 Runner 返回并原样转交 provisioner 校验）。"""

    execution_id: str
    workspace_path: str
    assets_path: str
    argv: tuple[str, ...]
    cwd: str = "."
    timeout_s: float = 1800.0


@dataclass(frozen=True)
class SharedExecutionResult:
    """统一执行结果；ok 仅由退出码决定。"""

    ok: bool
    content: str
    exit_code: int | None = None
    timed_out: bool = False


class SharedSandboxExecutor:
    """为一次共享执行创建 Sandbox、在其中运行固定 argv 并确认容器回收。"""

    def __init__(
        self,
        *,
        client: ProvisionerClient | None = None,
        http_client_factory: Callable[[], httpx.AsyncClient] | None = None,
    ) -> None:
        """保存依赖；不在构造期创建 Sandbox 或网络连接。

        Args:
            client: provisioner 同步客户端（测试可注入替身）。
            http_client_factory: 访问 Sandbox 代理的 HTTP client 工厂（测试注入）。
        """
        self._client = client or build_provisioner_client()
        self._http_client_factory = http_client_factory or (
            lambda: httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS, trust_env=False)
        )
        self._generation: str | None = None

    async def execute(self, request: SharedExecutionRequest) -> SharedExecutionResult:
        """创建一次性共享 Sandbox 并执行 argv；容器回收由 confirm_stopped 闭合。"""
        create_task = asyncio.create_task(
            asyncio.to_thread(
                self._client.create,
                self._sandbox_id(request.execution_id),
                request.execution_id,
                SHARED_UID,
                None,
                inherit_env=False,
                shared_mounts={
                    "workspace_path": request.workspace_path,
                    "assets_path": request.assets_path,
                },
            )
        )
        try:
            record = await asyncio.shield(create_task)
        except asyncio.CancelledError:
            # 等待创建线程收尾后再放行取消；容器由 confirm_stopped 删除。
            try:
                await create_task
            except Exception:
                pass
            raise
        except Exception as exc:
            return SharedExecutionResult(ok=False, content=f"沙箱容器启动失败: {exc}")
        self._generation = record.generation

        async with self._http_client_factory() as http_client:
            client = self._build_sandbox_client(record.sandbox_url, http_client)
            try:
                return await self._run(client, request)
            except _SharedExecutionTimeout:
                return SharedExecutionResult(
                    ok=False,
                    content=f"执行超时（>{request.timeout_s:g}s），进程已终止。",
                    timed_out=True,
                )
            except Exception as exc:
                return SharedExecutionResult(ok=False, content=f"沙箱执行失败: {exc}")

    async def confirm_stopped(self, execution_id: str) -> None:
        """确认共享 Sandbox 容器已删除；失败时抛错，调用方不得释放 Runner 占用。"""
        try:
            await asyncio.to_thread(
                self._client.delete,
                self._sandbox_id(execution_id),
                expected_generation=self._generation,
            )
        except Exception as exc:
            raise RuntimeError(f"沙箱尚未停止，目录继续保留任务占用: {exc}") from exc

    def _sandbox_id(self, execution_id: str) -> str:
        return sandbox_id_for_thread(execution_id, uid=SHARED_UID)

    async def _run(self, client: Any, request: SharedExecutionRequest) -> SharedExecutionResult:
        """写入执行脚本并等待完成，deadline 内未结束按超时终止。"""
        script = _render_run_script(request.argv, _normalize_cwd(request.cwd))
        written = await client.file.write_file(
            file=RUN_SCRIPT_PATH,
            content=base64.b64encode(script.encode("utf-8")).decode("ascii"),
            encoding="base64",
        )
        if getattr(written, "success", None) is False:
            raise RuntimeError(getattr(written, "message", None) or "写入执行脚本失败")
        session = await client.shell.exec_command(
            command=f"bash {shlex.quote(RUN_SCRIPT_PATH)}",
            exec_dir=SHARED_WORKSPACE_MOUNT_PATH,
            strict=True,
            async_mode=True,
            truncate=False,
        )
        session_id = session.data.session_id
        try:
            async with asyncio.timeout(request.timeout_s):
                await self._wait_until_finished(client, session_id)
        except TimeoutError as exc:
            raise _SharedExecutionTimeout from exc
        exit_code, output = await self._collect_result(client)
        if exit_code is None:
            return SharedExecutionResult(ok=False, content="沙箱未返回退出状态")
        content = output.decode("utf-8", errors="replace") or "(无输出)"
        return SharedExecutionResult(ok=exit_code == 0, content=content, exit_code=exit_code)

    async def _wait_until_finished(self, client: Any, session_id: str) -> None:
        """轮询 shell 会话直到命令结束；每次轮询都刷新 provisioner 的活跃记录。"""
        while True:
            waited = await client.shell.wait_for_process(
                id=session_id,
                seconds=WAIT_POLL_SECONDS,
                max_wait_seconds=WAIT_POLL_SECONDS,
            )
            status = getattr(getattr(waited, "data", None), "status", None)
            if str(getattr(status, "value", status)) not in _RUNNING_STATUSES:
                return

    async def _collect_result(self, client: Any) -> tuple[int | None, bytes]:
        """读取 Sandbox 私有文件中的退出码与尾部输出；缺失按失败处理。"""
        exit_code: int | None = None
        try:
            exit_bytes = await self._download(client, RUN_EXIT_PATH)
            exit_code = int(exit_bytes.decode("ascii", errors="ignore").strip())
        except Exception:
            exit_code = None
        try:
            output = await self._download(client, RUN_OUTPUT_PATH)
        except Exception:
            output = b""
        return exit_code, output

    @staticmethod
    async def _download(client: Any, path: str) -> bytes:
        """按原始字节下载 Sandbox 私有文件。"""
        content = bytearray()
        chunks = client.file.download_file(path=path)
        async with aclosing(chunks):
            async for chunk in chunks:
                content.extend(chunk)
        return bytes(content)

    @staticmethod
    def _build_sandbox_client(sandbox_url: str, http_client: httpx.AsyncClient) -> Any:
        """通过 provisioner 代理构造 Sandbox 客户端；SDK 缺失显式失败。"""
        try:
            from agent_sandbox import AsyncSandbox
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(
                "agent-sandbox is required. Install dependency `agent-sandbox` in the docker image."
            ) from exc
        return AsyncSandbox(
            base_url=sandbox_url,
            headers={"Authorization": f"Bearer {sandbox_provisioner_token()}"},
            httpx_client=http_client,
        )
