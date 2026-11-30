"""共享执行 Sandbox 的宿主目录挂载边界（Plane RWS）。"""

from __future__ import annotations

import importlib.util
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

MODULE_NAME = "sandbox_provisioner_app_for_test"


def _find_module_path() -> Path:
    current = Path(__file__).resolve()
    for parent in current.parents:
        candidate = parent / "docker" / "sandbox_provisioner" / "app.py"
        if candidate.exists():
            return candidate
    raise FileNotFoundError("docker/sandbox_provisioner/app.py not found from test path")


MODULE_PATH = _find_module_path()


def _load_module():
    existing = sys.modules.get(MODULE_NAME)
    if existing is not None:
        return existing

    spec = importlib.util.spec_from_file_location(MODULE_NAME, MODULE_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module


def _shared_backend(module, run_container):
    backend = object.__new__(module.LocalContainerProvisionerBackend)
    backend._lock = threading.RLock()
    backend._sandbox_locks = {}
    backend._delete_slots = threading.BoundedSemaphore(4)
    backend._stop_timeout_seconds = 2
    backend._container_limits = module.sandbox_container_limits()
    backend._container_port = 8080
    backend._network_prefix = "yuxi-know-sandbox"
    backend._network_pool = None
    backend._sandbox_image = "sandbox-image"
    backend._container_prefix = "yuxi-sandbox"
    backend._sandbox_env = {}
    backend._health_timeout_seconds = 1
    backend._user_data_host_path = "/data/threads"
    backend._skill_projections_host_path = "/data/skill-projections"
    backend._user_data_container_path = Path("/data/threads")
    backend._skill_projections_container_path = Path("/data/skill-projections")
    backend._shared_root_host_path = None
    backend._client = SimpleNamespace(containers=SimpleNamespace(run=run_container))
    return backend


def _shared_layout(tmp_path: Path) -> tuple[Path, Path, Path]:
    root = tmp_path / "shared-root"
    workspace = root / "copies" / ("a" * 32) / "workspace"
    assets = root / "assets" / ("b" * 64)
    workspace.mkdir(parents=True, exist_ok=True)
    assets.mkdir(parents=True, exist_ok=True)
    return root, workspace, assets


def _prepare_create(monkeypatch, module, backend, root: Path):
    monkeypatch.setattr(module, "SHARED_MOUNT_ROOT_CONTAINER_PATH", root)
    monkeypatch.setattr(backend, "_get_container", lambda _sandbox_id: None)
    monkeypatch.setattr(
        backend,
        "_ensure_network",
        lambda sandbox_id, *, internal=False: (
            "network" if not internal else "internal-network"
        ),
    )
    monkeypatch.setattr(module, "wait_for_sandbox_ready", lambda _url, timeout_seconds: True)


class FakeContainer:
    name = "yuxi-sandbox-sandbox-1"
    status = "running"
    labels = {
        "thread-id": "thread-1",
        "uid": "plane-rws",
        "workdir-path": "",
        "storage-mode": "shared",
    }
    attrs = {
        "State": {"Status": "running"},
        "NetworkSettings": {"Networks": {"yuxi-know-sandbox-sandbox-1": {}}},
    }

    def reload(self):
        return None

    def stop(self, timeout):
        self.status = "exited"

    def remove(self, *, v, force):
        self.status = "removed"


@pytest.mark.parametrize(
    ("value", "expected_parts"),
    [
        ("/srv/rws/runner/copies/abc/workspace", ("copies", "abc", "workspace")),
        ("/srv/rws/runner/assets/abc", ("assets", "abc")),
    ],
)
def test_normalize_shared_mount_path_accepts_paths_inside_root(value, expected_parts):
    module = _load_module()

    path, parts = module.normalize_shared_mount_path(value, "/srv/rws/runner")

    assert path == value
    assert parts == expected_parts


@pytest.mark.parametrize(
    "value",
    [
        "/srv/rws/runner",
        "/srv/rws/other/workspace",
        "/srv/rws/runner/../runner/workspace",
        "srv/rws/runner/workspace",
        "/srv/rws/runner//workspace",
        "/srv/rws/runner/workspace/",
        "/srv/rws/runner/work\tspace",
        "/",
        "/srv/rws/runner/./workspace",
    ],
)
def test_normalize_shared_mount_path_rejects_invalid_paths(value):
    module = _load_module()

    with pytest.raises(ValueError):
        module.normalize_shared_mount_path(value, "/srv/rws/runner")


def test_docker_create_binds_shared_workspace_and_assets(monkeypatch, tmp_path):
    """共享执行 Sandbox 只挂 WorkingCopy 读写与资产只读，并对齐宿主属主。"""
    module = _load_module()
    captured = []
    backend = _shared_backend(
        module, lambda image, **kwargs: captured.append((image, kwargs)) or FakeContainer()
    )
    root, workspace, assets = _shared_layout(tmp_path)
    backend._shared_root_host_path = str(root)
    _prepare_create(monkeypatch, module, backend, root)

    record = backend.create(
        "sandbox-1",
        "thread-1",
        "plane-rws",
        None,
        inherit_env=False,
        shared_mounts=module.SharedMountsRequest(
            workspace_path=str(workspace), assets_path=str(assets)
        ),
    )

    assert record.sandbox_id == "sandbox-1"
    _image, run_kwargs = captured[0]
    assert run_kwargs["volumes"] == {
        str(workspace): {"bind": "/workspace", "mode": "rw"},
        str(assets): {"bind": "/assets", "mode": "ro"},
    }
    assert run_kwargs["working_dir"] == "/workspace"
    assert run_kwargs["labels"]["storage-mode"] == "shared"
    assert run_kwargs["environment"]["USER_UID"] == str(workspace.stat().st_uid)
    assert run_kwargs["environment"]["USER_GID"] == str(workspace.stat().st_gid)


def test_docker_create_shared_mounts_keep_default_user_for_root_owner(monkeypatch, tmp_path):
    """宿主属主为 root 时不向容器传 root 身份，维持镜像默认非 root 用户。"""
    module = _load_module()
    captured = []
    backend = _shared_backend(
        module, lambda image, **kwargs: captured.append((image, kwargs)) or FakeContainer()
    )
    root, workspace, assets = _shared_layout(tmp_path)
    monkeypatch.setattr(
        backend,
        "_validate_directory_without_symlinks",
        staticmethod(lambda root, parts, *, label: (0, 0)),
    )
    backend._shared_root_host_path = str(root)
    _prepare_create(monkeypatch, module, backend, root)

    backend.create(
        "sandbox-1",
        "thread-1",
        "plane-rws",
        None,
        inherit_env=False,
        shared_mounts=module.SharedMountsRequest(
            workspace_path=str(workspace), assets_path=str(assets)
        ),
    )

    environment = captured[0][1]["environment"]
    assert environment["USER_UID"] == "1000"
    assert environment["USER_GID"] == "1000"


@pytest.mark.parametrize(
    ("inherit_env", "workdir_path"),
    [(True, None), (False, "project/one")],
)
def test_docker_create_shared_mounts_reject_user_storage(
    monkeypatch, tmp_path, inherit_env, workdir_path
):
    module = _load_module()
    backend = _shared_backend(module, lambda image, **kwargs: pytest.fail("不应创建容器"))
    root, workspace, assets = _shared_layout(tmp_path)
    backend._shared_root_host_path = str(root)
    _prepare_create(monkeypatch, module, backend, root)

    with pytest.raises(ValueError, match="cannot be combined with user storage"):
        backend.create(
            "sandbox-1",
            "thread-1",
            "plane-rws",
            None,
            workdir_path=workdir_path,
            inherit_env=inherit_env,
            shared_mounts=module.SharedMountsRequest(
                workspace_path=str(workspace), assets_path=str(assets)
            ),
        )


def test_docker_create_shared_mounts_fail_closed_without_configured_root(monkeypatch, tmp_path):
    module = _load_module()
    backend = _shared_backend(module, lambda image, **kwargs: pytest.fail("不应创建容器"))
    root, workspace, assets = _shared_layout(tmp_path)
    backend._shared_root_host_path = None
    _prepare_create(monkeypatch, module, backend, root)

    with pytest.raises(ValueError, match="shared mount root is not configured"):
        backend.create(
            "sandbox-1",
            "thread-1",
            "plane-rws",
            None,
            inherit_env=False,
            shared_mounts=module.SharedMountsRequest(
                workspace_path=str(workspace), assets_path=str(assets)
            ),
        )


def test_docker_create_shared_mounts_reject_symlinked_workspace(monkeypatch, tmp_path):
    """symlink 组件不得成为挂载来源；失败请求不创建容器。"""
    module = _load_module()
    backend = _shared_backend(module, lambda image, **kwargs: pytest.fail("不应创建容器"))
    root, workspace, assets = _shared_layout(tmp_path)
    real_dir = tmp_path / "real-workspace"
    real_dir.mkdir()
    workspace.rmdir()
    workspace.symlink_to(real_dir, target_is_directory=True)
    backend._shared_root_host_path = str(root)
    _prepare_create(monkeypatch, module, backend, root)

    with pytest.raises(ValueError, match="shared workspace"):
        backend.create(
            "sandbox-1",
            "thread-1",
            "plane-rws",
            None,
            inherit_env=False,
            shared_mounts=module.SharedMountsRequest(
                workspace_path=str(workspace), assets_path=str(assets)
            ),
        )


def test_docker_create_shared_mounts_reject_path_outside_root(monkeypatch, tmp_path):
    module = _load_module()
    backend = _shared_backend(module, lambda image, **kwargs: pytest.fail("不应创建容器"))
    root, _workspace, assets = _shared_layout(tmp_path)
    outside = tmp_path / "outside" / "workspace"
    outside.mkdir(parents=True)
    backend._shared_root_host_path = str(root)
    _prepare_create(monkeypatch, module, backend, root)

    with pytest.raises(ValueError, match="outside the configured shared mount root"):
        backend.create(
            "sandbox-1",
            "thread-1",
            "plane-rws",
            None,
            inherit_env=False,
            shared_mounts=module.SharedMountsRequest(
                workspace_path=str(outside), assets_path=str(assets)
            ),
        )


def test_docker_create_shared_mounts_never_reuse_container_of_other_storage_mode(
    monkeypatch, tmp_path
):
    """共享挂载容器不得被普通请求复用，普通容器也不得转为共享执行。"""
    module = _load_module()
    for existing_mode in ("ephemeral", "persistent"):
        backend = _shared_backend(module, lambda image, **kwargs: pytest.fail("不应创建容器"))
        root, workspace, assets = _shared_layout(tmp_path)
        backend._shared_root_host_path = str(root)
        container = FakeContainer()
        container.labels = {**FakeContainer.labels, "storage-mode": existing_mode}
        monkeypatch.setattr(module, "SHARED_MOUNT_ROOT_CONTAINER_PATH", root)
        monkeypatch.setattr(backend, "_get_container", lambda _sandbox_id: container)

        with pytest.raises(ValueError, match="storage identity"):
            backend.create(
                "sandbox-1",
                "thread-1",
                "plane-rws",
                None,
                inherit_env=False,
                shared_mounts=module.SharedMountsRequest(
                    workspace_path=str(workspace), assets_path=str(assets)
                ),
            )


def test_docker_create_recreates_shared_sandbox_with_stale_mounts(monkeypatch, tmp_path):
    """既有共享容器的挂载与请求不一致时重建，绝不复用错误目录。"""
    module = _load_module()
    captured = []
    backend = _shared_backend(
        module, lambda image, **kwargs: captured.append((image, kwargs)) or FakeContainer()
    )
    root, workspace, assets = _shared_layout(tmp_path)
    backend._shared_root_host_path = str(root)
    monkeypatch.setattr(module, "SHARED_MOUNT_ROOT_CONTAINER_PATH", root)
    stale = FakeContainer()
    stale.labels = {**FakeContainer.labels}
    stale.attrs = {
        "State": {"Status": "running"},
        "NetworkSettings": {"Networks": {"yuxi-know-sandbox-sandbox-1": {}}},
        "Mounts": [
            {"Destination": "/workspace", "Source": "/srv/rws/other", "RW": True},
            {"Destination": "/assets", "Source": str(assets), "RW": False},
        ],
    }
    containers = [stale]
    monkeypatch.setattr(
        backend, "_get_container", lambda _sandbox_id: containers[0] if containers else None
    )
    monkeypatch.setattr(
        backend, "_is_on_expected_network", lambda _container, _sandbox_id: True
    )
    monkeypatch.setattr(
        backend,
        "_ensure_network",
        lambda sandbox_id, *, internal=False: "network" if not internal else "internal-network",
    )
    monkeypatch.setattr(module, "wait_for_sandbox_ready", lambda _url, timeout_seconds: True)
    monkeypatch.setattr(backend, "_delete_network", lambda _sandbox_id: containers.pop(0))
    removed = []
    stale.remove = lambda *, v, force: removed.append(True)
    stale.stop = lambda timeout: None

    record = backend.create(
        "sandbox-1",
        "thread-1",
        "plane-rws",
        None,
        inherit_env=False,
        shared_mounts=module.SharedMountsRequest(
            workspace_path=str(workspace), assets_path=str(assets)
        ),
    )

    assert record.sandbox_id == "sandbox-1"
    assert removed == [True]
    assert captured[0][1]["volumes"][str(workspace)]["mode"] == "rw"


def test_docker_discover_returns_shared_sandbox_without_user_data_checks(monkeypatch, tmp_path):
    """代理请求可以命中共享执行 Sandbox；共享形态不做 User Data 挂载校验。"""
    module = _load_module()
    backend = _shared_backend(module, lambda image, **kwargs: pytest.fail("不应创建容器"))
    root, workspace, assets = _shared_layout(tmp_path)
    container = FakeContainer()
    container.attrs = {
        "State": {"Status": "running"},
        "NetworkSettings": {"Networks": {"yuxi-know-sandbox-sandbox-1": {}}},
        "Mounts": [
            {"Destination": "/workspace", "Source": str(workspace), "RW": True},
            {"Destination": "/assets", "Source": str(assets), "RW": False},
        ],
    }
    monkeypatch.setattr(backend, "_get_container", lambda _sandbox_id: container)
    monkeypatch.setattr(
        backend, "_is_on_expected_network", lambda _container, _sandbox_id: True
    )
    monkeypatch.setattr(
        backend,
        "_ensure_network",
        lambda sandbox_id, *, internal=False: "network" if not internal else "internal-network",
    )
    monkeypatch.setattr(module, "wait_for_sandbox_ready", lambda _url, timeout_seconds: True)

    record = backend.discover("sandbox-1")

    assert record is not None
    assert record.sandbox_url.endswith(":8080")


def test_create_sandbox_route_rejects_shared_mounts_without_docker_backend(monkeypatch):
    module = _load_module()
    if module.backend_name != "memory":
        pytest.skip("共享挂载拒绝路径需要非 docker backend")
    monkeypatch.setenv("SANDBOX_PROVISIONER_TOKEN", "t" * 32)

    client = TestClient(module.app)
    response = client.post(
        "/api/sandboxes",
        json={
            "sandbox_id": "sandbox-1",
            "thread_id": "thread-1",
            "uid": "plane-rws",
            "inherit_env": False,
            "shared_mounts": {
                "workspace_path": "/srv/rws/copies/a/workspace",
                "assets_path": "/srv/rws/assets/a",
            },
        },
        headers={"Authorization": "Bearer " + "t" * 32},
    )

    assert response.status_code == 400
    assert "docker backend" in response.json()["detail"]
