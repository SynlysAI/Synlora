"""共享执行 Sandbox 执行器协议：脚本注入、轮询、超时与容器回收。"""

from __future__ import annotations

import asyncio
import base64
import json
import threading
from types import SimpleNamespace

import httpx
import pytest

from yuxi.agents.backends.sandbox.shared_executor import (
    OUTPUT_TAIL_BYTES,
    RUN_EXIT_PATH,
    RUN_OUTPUT_PATH,
    RUN_SCRIPT_PATH,
    SHARED_WORKSPACE_MOUNT_PATH,
    SharedExecutionRequest,
    SharedSandboxExecutor,
    _normalize_cwd,
)

PROVISIONER_TOKEN = "unit-test-provisioner-token-0123456789"


class _SuspendingMockTransport(httpx.AsyncBaseTransport):
    """应答前真正挂起一次，保证 deadline 取消能被事件循环送达。"""

    def __init__(self, handler):
        self._handler = handler

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0)
        return self._handler(request)


class FakeProvisionerClient:
    """记录 create/delete 调用的 provisioner 替身。"""

    def __init__(self, *, create_error: Exception | None = None, delete_error: Exception | None = None):
        self.create_calls: list[dict] = []
        self.delete_calls: list[tuple] = []
        self._create_error = create_error
        self._delete_error = delete_error

    def create(self, sandbox_id, thread_id, uid, env=None, *, workdir_path=None, inherit_env=True, shared_mounts=None):
        self.create_calls.append(
            {
                "sandbox_id": sandbox_id,
                "thread_id": thread_id,
                "uid": uid,
                "inherit_env": inherit_env,
                "shared_mounts": shared_mounts,
            }
        )
        if self._create_error is not None:
            raise self._create_error
        return SimpleNamespace(
            sandbox_id=sandbox_id,
            sandbox_url=f"http://provisioner/api/sandboxes/{sandbox_id}/proxy",
            status="running",
            generation="generation-1",
            workdir_path=None,
        )

    def delete(self, sandbox_id, *, expected_generation=None):
        self.delete_calls.append((sandbox_id, expected_generation))
        if self._delete_error is not None:
            raise self._delete_error


def _sandbox_api(exit_status: str | None, output: bytes, *, keep_running: bool = False):
    """构造按 Sandbox shell/file API 协议应答的 mock transport 与请求记录。"""
    calls: dict[str, list] = {"write": [], "exec": [], "wait": [], "download": []}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/v1/file/write"):
            calls["write"].append(json.loads(request.content))
            return httpx.Response(200, json={"success": True})
        if path.endswith("/v1/shell/exec"):
            calls["exec"].append(json.loads(request.content))
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": {"session_id": "session-1", "command": "bash", "status": "running"},
                },
            )
        if path.endswith("/v1/shell/wait"):
            calls["wait"].append(json.loads(request.content))
            status = "running" if keep_running else "completed"
            return httpx.Response(200, json={"success": True, "data": {"status": status}})
        if path.endswith("/v1/file/download"):
            requested = request.url.params.get("path")
            calls["download"].append(requested)
            if requested == RUN_EXIT_PATH:
                if exit_status is None:
                    return httpx.Response(404, json={"detail": "not found"})
                return httpx.Response(200, content=exit_status.encode("ascii"))
            if requested == RUN_OUTPUT_PATH:
                return httpx.Response(200, content=output)
        return httpx.Response(404, json={"detail": "not found"})

    # 自定义异步 transport 保证每次请求真正挂起，deadline 取消才能被事件循环送达。
    return _SuspendingMockTransport(handler), calls


def _request(**overrides) -> SharedExecutionRequest:
    values = {
        "execution_id": "rws-" + "a" * 64,
        "workspace_path": "/srv/rws/copies/a/workspace",
        "assets_path": "/srv/rws/assets/a",
        "argv": ("/bin/sh", "-c", "cat /assets/data/a.csv > /workspace/out/result.txt"),
        "cwd": ".",
        "timeout_s": 30.0,
    }
    values.update(overrides)
    return SharedExecutionRequest(**values)


def _executor(monkeypatch, transport, client: FakeProvisionerClient) -> SharedSandboxExecutor:
    monkeypatch.setenv("SANDBOX_PROVISIONER_TOKEN", PROVISIONER_TOKEN)
    return SharedSandboxExecutor(
        client=client,
        http_client_factory=lambda: httpx.AsyncClient(transport=transport, timeout=10),
    )


@pytest.mark.asyncio
async def test_execute_runs_argv_with_script_poll_and_tail_output(monkeypatch):
    transport, calls = _sandbox_api("0", b"shared output\n")
    client = FakeProvisionerClient()
    executor = _executor(monkeypatch, transport, client)

    result = await executor.execute(_request())

    assert result.ok is True
    assert result.exit_code == 0
    assert result.content == "shared output\n"
    assert calls["write"][0]["file"] == RUN_SCRIPT_PATH
    script = base64.b64decode(calls["write"][0]["content"]).decode("utf-8")
    assert "/bin/sh -c 'cat /assets/data/a.csv > /workspace/out/result.txt'" in script
    assert f"tail -c {OUTPUT_TAIL_BYTES}" in script
    assert "</dev/null" in script
    assert calls["exec"][0]["exec_dir"] == SHARED_WORKSPACE_MOUNT_PATH
    assert calls["exec"][0]["strict"] is True
    assert calls["exec"][0]["async_mode"] is True
    assert calls["wait"][0]["id"] == "session-1"
    assert calls["download"] == [RUN_EXIT_PATH, RUN_OUTPUT_PATH]
    assert client.create_calls[0]["inherit_env"] is False
    assert client.create_calls[0]["shared_mounts"] == {
        "workspace_path": "/srv/rws/copies/a/workspace",
        "assets_path": "/srv/rws/assets/a",
    }


@pytest.mark.asyncio
async def test_execute_reports_nonzero_exit_code(monkeypatch):
    transport, _calls = _sandbox_api("3", b"boom")
    executor = _executor(monkeypatch, transport, FakeProvisionerClient())

    result = await executor.execute(_request())

    assert result.ok is False
    assert result.exit_code == 3
    assert result.content == "boom"


@pytest.mark.asyncio
async def test_execute_missing_exit_file_reports_failure(monkeypatch):
    transport, _calls = _sandbox_api(None, b"partial")
    executor = _executor(monkeypatch, transport, FakeProvisionerClient())

    result = await executor.execute(_request())

    assert result.ok is False
    assert result.content == "沙箱未返回退出状态"


@pytest.mark.asyncio
async def test_execute_deadline_exceeded_returns_timed_out(monkeypatch):
    transport, calls = _sandbox_api("0", b"ignored", keep_running=True)
    executor = _executor(monkeypatch, transport, FakeProvisionerClient())

    result = await executor.execute(_request(timeout_s=0.05))

    assert result.ok is False
    assert result.timed_out is True
    assert "执行超时" in result.content
    assert len(calls["wait"]) >= 1


@pytest.mark.asyncio
async def test_execute_spawn_failure_returns_failed_result(monkeypatch):
    transport, _calls = _sandbox_api("0", b"unused")
    client = FakeProvisionerClient(create_error=RuntimeError("failed to create sandbox sbx: 400 bad mounts"))
    executor = _executor(monkeypatch, transport, client)

    result = await executor.execute(_request())

    assert result.ok is False
    assert result.content.startswith("沙箱容器启动失败")


@pytest.mark.asyncio
async def test_confirm_stopped_deletes_sandbox_with_generation(monkeypatch):
    transport, _calls = _sandbox_api("0", b"ok")
    client = FakeProvisionerClient()
    executor = _executor(monkeypatch, transport, client)
    request = _request()

    await executor.execute(request)
    await executor.confirm_stopped(request.execution_id)

    (sandbox_id, generation), *_ = client.delete_calls
    assert sandbox_id == client.create_calls[0]["sandbox_id"]
    assert client.create_calls[0]["thread_id"] == request.execution_id
    assert generation == "generation-1"


@pytest.mark.asyncio
async def test_confirm_stopped_raises_when_delete_fails(monkeypatch):
    transport, _calls = _sandbox_api("0", b"ok")
    client = FakeProvisionerClient(delete_error=RuntimeError("delete failed"))
    executor = _executor(monkeypatch, transport, client)
    request = _request()

    await executor.execute(request)
    with pytest.raises(RuntimeError, match="沙箱尚未停止"):
        await executor.confirm_stopped(request.execution_id)


@pytest.mark.asyncio
async def test_execute_cancellation_waits_for_create_and_reraises(monkeypatch):
    transport, _calls = _sandbox_api("0", b"unused")
    client = FakeProvisionerClient()
    create_entered = threading.Event()
    release_create = threading.Event()

    def slow_create(*args, **kwargs):
        create_entered.set()
        release_create.wait(timeout=5)
        return FakeProvisionerClient.create(client, *args, **kwargs)

    client.create = slow_create  # type: ignore[method-assign]
    monkeypatch.setenv("SANDBOX_PROVISIONER_TOKEN", PROVISIONER_TOKEN)
    executor = SharedSandboxExecutor(
        client=client,
        http_client_factory=lambda: httpx.AsyncClient(transport=transport, timeout=10),
    )

    task = asyncio.create_task(executor.execute(_request()))
    assert await asyncio.to_thread(create_entered.wait, 2)
    task.cancel()
    await asyncio.sleep(0.05)  # 让取消先进入等待创建线程的路径
    release_create.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    # 取消已等待创建线程收尾：容器记录就绪，删除交给 confirm_stopped。
    assert client.create_calls
    await executor.confirm_stopped(_request().execution_id)
    assert client.delete_calls


@pytest.mark.parametrize("cwd", ["..", "/etc", "a/../b"])
def test_normalize_cwd_rejects_traversal_and_absolute_paths(cwd):
    with pytest.raises(ValueError):
        _normalize_cwd(cwd)


def test_normalize_cwd_normalizes_empty_and_double_slash():
    assert _normalize_cwd("") == "."
    assert _normalize_cwd("a//b/") == "a/b"
