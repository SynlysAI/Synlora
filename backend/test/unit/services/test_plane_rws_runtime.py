"""Plane RWS 共享执行运行时：绑定复验、撤销监测、清理确认与回执装配。"""

from __future__ import annotations

import asyncio
import hashlib
from types import SimpleNamespace

import pytest

from yuxi.agents.backends.sandbox.shared_executor import SharedExecutionResult
from yuxi.services import plane_rws_runtime as runtime_module
from yuxi.services.plane_auth_service import PlaneConfig
from yuxi.services.plane_rws_runtime import PlaneRwsRuntime, PlaneRwsRuntimeError

TOKEN = "short-term-token-value"


class FakeResponse:
    """轻量 HTTP 响应。"""

    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        """返回预设 JSON。"""
        return self._payload


class FakeHTTPClient:
    """按路径返回 Plane / Runner 契约响应。"""

    def __init__(self, workspace_root: str, assets_root: str, verify_status=200, finalize_status=200):
        self.calls = []
        self.verify_status = verify_status
        self.finalize_status = finalize_status
        self.workspace_root = workspace_root
        self.assets_root = assets_root

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return None

    async def post(self, url, *, json=None, headers=None):
        """记录调用并返回固定控制面结果。"""
        self.calls.append({"url": url, "json": json, "headers": headers})
        if url.endswith("/verify/"):
            if self.verify_status != 200:
                return FakeResponse(401)
            return FakeResponse(
                payload={
                    "data": {
                        "run_id": "run-1",
                        "study_id": "study-1",
                        "working_copy_id": "copy-1",
                        "grant_id": "grant-1",
                        "branch": "agent/run-1",
                        "capabilities": ["files.read", "files.write", "run.execute", "assets.read"],
                        "asset_manifest_digest": "a" * 64,
                        "asset_items": [{"path": "data/a.csv", "sha256": "b" * 64, "size": 3}],
                    }
                }
            )
        if url.endswith("/binding.resolve"):
            return FakeResponse(
                payload={
                    "ok": True,
                    "data": {"grant_id": "grant-1", "workspace_path": self.workspace_root},
                }
            )
        if url.endswith("/binding.execution-start") or url.endswith("/binding.execution-finish"):
            return FakeResponse(payload={"ok": True, "data": {"started": True}})
        if url.endswith("/assets.materialize"):
            assert json["items"][0]["path"] == "data/a.csv"
            return FakeResponse(payload={"ok": True, "data": {"assets_path": self.assets_root}})
        if url.endswith("/finalize/"):
            if self.finalize_status != 200:
                return FakeResponse(self.finalize_status)
            return FakeResponse(payload={"data": {"run": {"run_id": "run-1", "status": "SUCCEEDED"}}})
        raise AssertionError(f"未知测试 URL: {url}")


class FakeExecutor:
    """记录执行请求的共享 Sandbox 执行器替身。"""

    def __init__(self):
        self.requests = []
        self.stopped = []
        self.stop_error = None

    async def execute(self, request):
        """返回成功结果并保留执行请求。"""
        self.requests.append(request)
        return SharedExecutionResult(ok=True, content="shared output", exit_code=0)

    async def confirm_stopped(self, execution_id):
        """记录停止确认。"""
        self.stopped.append(execution_id)
        if self.stop_error is not None:
            raise self.stop_error


def _config(**overrides) -> PlaneConfig:
    values = {
        "plane_rws_api_url": "http://plane",
        "plane_rws_runner_url": "http://runner",
        "plane_rws_runner_token": "runner-service-token",
        "plane_request_timeout_seconds": 3.0,
    }
    values.update(overrides)
    return PlaneConfig(**values)


def _runtime(executor, http, **config_overrides) -> PlaneRwsRuntime:
    return PlaneRwsRuntime(
        config=_config(**config_overrides),
        executor=executor,
        http_client_factory=lambda **_kwargs: http,
    )


def _binding_calls_by_action(http: FakeHTTPClient) -> dict[str, list[dict]]:
    return {call["url"].rsplit("/", 1)[-1] or call["url"]: call for call in http.calls}


@pytest.mark.asyncio
async def test_rws_run_uses_verified_shared_workspace_and_assets():
    """绑定复验、共享挂载、资产物化、finalize 与停止确认全链路闭环。"""
    http = FakeHTTPClient("/srv/rws/copies/run-1/workspace", "/srv/rws/assets/grant-1")
    executor = FakeExecutor()
    runtime = _runtime(executor, http)

    result = await runtime.execute(
        run_id="run-1",
        token=TOKEN,
        argv=["/bin/sh", "-c", "cat /assets/data/a.csv > /workspace/out/result.txt"],
        cwd=".",
        changed_paths=["out/result.txt"],
        outputs={"result_path": "out/result.txt"},
        request_id="receipt-1",
    )

    assert result["ok"] is True
    assert result["branch"] == "agent/run-1"
    assert result["execution_workspace"] == "/srv/rws/copies/run-1/workspace"
    assert result["execution_assets"] == "/srv/rws/assets/grant-1"
    assert result["plane_receipt"]["run"]["status"] == "SUCCEEDED"
    request = executor.requests[0]
    assert request.execution_id == f"rws-{hashlib.sha256(b'run-1').hexdigest()}"
    assert request.workspace_path == "/srv/rws/copies/run-1/workspace"
    assert request.assets_path == "/srv/rws/assets/grant-1"
    assert request.argv == ("/bin/sh", "-c", "cat /assets/data/a.csv > /workspace/out/result.txt")
    assert executor.stopped == [request.execution_id]
    runner_calls = [call for call in http.calls if "runner" in call["url"]]
    assert [call["url"].rsplit("/", 1)[-1] for call in runner_calls] == [
        "binding.execution-start",
        "binding.resolve",
        "assets.materialize",
        "binding.execution-finish",
    ]
    assert runner_calls[0]["headers"]["Authorization"] == "Bearer runner-service-token"
    assert TOKEN not in str(result)
    finalize = next(call for call in http.calls if call["url"].endswith("/finalize/"))
    assert finalize["json"]["changed_paths"] == ["out/result.txt"]
    assert finalize["json"]["exit_status"] == 0


@pytest.mark.asyncio
async def test_rws_run_defaults_changed_paths_and_request_id():
    """未提供 changed_paths/request_id 时按老平台口径补默认值。"""
    http = FakeHTTPClient("/srv/rws/copies/run-1/workspace", "/srv/rws/assets/grant-1")
    runtime = _runtime(FakeExecutor(), http)

    result = await runtime.execute(run_id="run-1", token=TOKEN, argv=["/bin/true"])

    finalize = next(call for call in http.calls if call["url"].endswith("/finalize/"))
    assert finalize["json"]["changed_paths"] == ["outputs/synlora-result.txt"]
    assert finalize["json"]["request_id"].startswith("synlora-run-1-")
    assert result["ok"] is True


@pytest.mark.asyncio
async def test_invalid_plane_binding_never_reaches_sandbox():
    """Plane 复验失败时直接失败，不解析共享目录、不执行沙箱。"""
    http = FakeHTTPClient("/must/not/exist", "/must/not/exist", verify_status=401)
    executor = FakeExecutor()
    runtime = _runtime(executor, http)

    with pytest.raises(PlaneRwsRuntimeError, match="binding 失效"):
        await runtime.execute(run_id="run-1", token=TOKEN, argv=["/bin/true"])

    assert executor.requests == []
    assert executor.stopped == []
    assert len(http.calls) == 1


@pytest.mark.asyncio
async def test_capability_mismatch_is_rejected_before_runner_calls():
    """缺少 run.execute 能力时拒绝执行。"""
    http = FakeHTTPClient("/srv/rws/copies/run-1/workspace", "/srv/rws/assets/grant-1")
    executor = FakeExecutor()
    runtime = _runtime(executor, http)

    async def fake_post(url, *, json=None, headers=None):
        http.calls.append({"url": url, "json": json, "headers": headers})
        assert url.endswith("/verify/")
        return FakeResponse(
            payload={"data": {"run_id": "run-1", "grant_id": "grant-1", "capabilities": ["files.read"]}}
        )

    http.post = fake_post  # type: ignore[method-assign]

    with pytest.raises(PlaneRwsRuntimeError, match="capability"):
        await runtime.execute(run_id="run-1", token=TOKEN, argv=["/bin/true"])
    assert executor.requests == []


@pytest.mark.asyncio
async def test_cancellation_waits_for_container_cleanup_before_releasing_pin():
    """取消执行时必须等容器删除确认结束，才向 Runner 确认停止。"""
    http = FakeHTTPClient("/srv/rws/copies/run-1/workspace", "/srv/rws/assets/grant-1")
    started = asyncio.Event()
    cleaned = asyncio.Event()

    class BlockingExecutor(FakeExecutor):
        async def execute(self, request):
            started.set()
            try:
                await asyncio.Future()
            finally:
                await asyncio.sleep(0)
                cleaned.set()
                raise asyncio.CancelledError

        async def confirm_stopped(self, execution_id):
            assert cleaned.is_set()
            assert not any(call["url"].endswith("/binding.execution-finish") for call in http.calls)
            await FakeExecutor.confirm_stopped(self, execution_id)

    runtime = _runtime(BlockingExecutor(), http)
    task = asyncio.create_task(
        runtime.execute(run_id="run-1", token=TOKEN, argv=["/bin/true"])
    )
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert cleaned.is_set()
    assert http.calls[-1]["url"].endswith("/binding.execution-finish")
    assert not any(call["url"].endswith("/finalize/") for call in http.calls)


@pytest.mark.asyncio
async def test_revoked_binding_stops_execution_and_confirms_cleanup():
    """控制面撤销授权后，监测循环取消沙箱并回报停止。"""
    http = FakeHTTPClient("/srv/rws/copies/run-1/workspace", "/srv/rws/assets/grant-1")
    original_post = http.post
    resolves = 0
    cancelled = asyncio.Event()

    async def revoke_after_start(url, **kwargs):
        """首次解析成功，后续轮询模拟授权撤销。"""
        nonlocal resolves
        if url.endswith("/binding.resolve"):
            resolves += 1
            if resolves > 1:
                return FakeResponse(403, {"ok": False, "message": "revoked"})
        return await original_post(url, **kwargs)

    http.post = revoke_after_start  # type: ignore[method-assign]

    class RevocableExecutor(FakeExecutor):
        async def execute(self, request):
            self.requests.append(request)
            try:
                await asyncio.Future()
            finally:
                cancelled.set()
                raise asyncio.CancelledError

    runtime = _runtime(RevocableExecutor(), http)
    with pytest.raises(PlaneRwsRuntimeError, match="revoked"):
        await runtime.execute(run_id="run-1", token=TOKEN, argv=["/bin/true"])
    assert cancelled.is_set()
    assert http.calls[-1]["url"].endswith("/binding.execution-finish")
    assert not any(call["url"].endswith("/finalize/") for call in http.calls)


@pytest.mark.asyncio
async def test_failed_run_still_finalizes_and_confirms_cleanup():
    """执行失败（ok=False）仍走 finalize（exit_status=1）与停止确认。"""
    http = FakeHTTPClient("/srv/rws/copies/run-1/workspace", "/srv/rws/assets/grant-1")

    class FailingExecutor(FakeExecutor):
        async def execute(self, request):
            self.requests.append(request)
            return SharedExecutionResult(ok=False, content="boom", exit_code=2)

    runtime = _runtime(FailingExecutor(), http)
    result = await runtime.execute(run_id="run-1", token=TOKEN, argv=["/bin/false"])

    finalize = next(call for call in http.calls if call["url"].endswith("/finalize/"))
    assert finalize["json"]["exit_status"] == 1
    assert result["ok"] is False
    assert result["content"] == "boom"


@pytest.mark.asyncio
async def test_cleanup_failure_keeps_runner_occupation():
    """容器删除确认失败时不再向 Runner 确认停止，目录占用保留。"""
    http = FakeHTTPClient("/srv/rws/copies/run-1/workspace", "/srv/rws/assets/grant-1")
    executor = FakeExecutor()
    executor.stop_error = RuntimeError("delete failed")
    runtime = _runtime(executor, http)

    with pytest.raises(RuntimeError, match="delete failed"):
        await runtime.execute(run_id="run-1", token=TOKEN, argv=["/bin/true"])

    assert not any(call["url"].endswith("/binding.execution-finish") for call in http.calls)
    assert not any(call["url"].endswith("/finalize/") for call in http.calls)


@pytest.mark.asyncio
async def test_finalize_rejection_raises_runtime_error():
    """Plane finalize 失败显式报错，不静默吞掉回执。"""
    http = FakeHTTPClient(
        "/srv/rws/copies/run-1/workspace", "/srv/rws/assets/grant-1", finalize_status=500
    )
    runtime = _runtime(FakeExecutor(), http)

    with pytest.raises(PlaneRwsRuntimeError, match="receipt 保存失败"):
        await runtime.execute(run_id="run-1", token=TOKEN, argv=["/bin/true"])


@pytest.mark.asyncio
async def test_unconfigured_endpoints_fail_closed():
    """Plane API 或 Runner 未配置时直接失败，不触碰执行器。"""

    class _VerifyOnlyClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return None

        async def post(self, url, **kwargs):
            if url.endswith("/verify/"):
                return FakeResponse(
                    payload={"data": {"run_id": "run-1", "grant_id": "grant-1", "capabilities": ["run.execute"]}}
                )
            pytest.fail("verify 之外的请求不应发生")

    executor = FakeExecutor()
    cases = [
        (_config(plane_rws_api_url=""), lambda **_kwargs: pytest.fail("不应创建 HTTP client")),
        (_config(plane_rws_runner_token=""), lambda **_kwargs: _VerifyOnlyClient()),
    ]
    for config, factory in cases:
        runtime = PlaneRwsRuntime(config=config, executor=executor, http_client_factory=factory)
        with pytest.raises(PlaneRwsRuntimeError, match="未配置"):
            await runtime.execute(run_id="run-1", token=TOKEN, argv=["/bin/true"])
    assert executor.requests == []


@pytest.mark.asyncio
async def test_service_persists_receipt_without_token(monkeypatch):
    """用例层保存不含令牌的回执并提交事务；执行失败不落回执。"""
    persisted = {}
    committed = []

    class FakeRunsRepository:
        def __init__(self, _db):
            pass

        async def upsert(self, projection):
            persisted.update(projection)
            persisted["updated"] = True
            return SimpleNamespace(to_dict=lambda: {**projection, "created_at": 1.0, "updated_at": 2.0})

    class FakeDb:
        async def commit(self):
            committed.append(True)

    monkeypatch.setattr(runtime_module, "PlaneRwsRunRepository", FakeRunsRepository)
    http = FakeHTTPClient("/srv/rws/copies/run-1/workspace", "/srv/rws/assets/grant-1")
    monkeypatch.setattr(
        runtime_module,
        "PlaneRwsRuntime",
        lambda **_kwargs: _runtime(FakeExecutor(), http),
    )
    monkeypatch.setattr(
        runtime_module, "SharedSandboxExecutor", lambda: SimpleNamespace()
    )
    monkeypatch.setattr(runtime_module, "plane_config", _config())

    service = runtime_module.PlaneRwsRunService(FakeDb())
    receipt = await service.execute(run_id="run-1", token=TOKEN, argv=["/bin/true"])

    assert receipt["ok"] is True
    assert receipt["created_at"] == 1.0
    assert committed == [True]
    assert TOKEN not in str(persisted)
    assert persisted["grant_id"] == "grant-1"

    failing = FakeHTTPClient("/w", "/a", verify_status=401)
    monkeypatch.setattr(
        runtime_module,
        "PlaneRwsRuntime",
        lambda **_kwargs: _runtime(FakeExecutor(), failing),
    )
    persisted.clear()
    with pytest.raises(PlaneRwsRuntimeError):
        await service.execute(run_id="run-2", token=TOKEN, argv=["/bin/true"])
    assert persisted == {}
