from __future__ import annotations

import hashlib

import pytest

from yuxi.services import plane_artifact_delivery as delivery


def _workspace(tmp_path, monkeypatch):
    """Create one user workspace and point the Workspace boundary at it."""
    project = tmp_path / "shared" / "uid-x" / "workspace" / "projects" / "p1"
    (project / "outputs").mkdir(parents=True)
    target = project / "outputs" / "report.md"
    target.write_text("# chat report\n", encoding="utf-8")
    monkeypatch.setenv("YUXI_USER_DATA_DIR", str(tmp_path))
    return target


def test_stage_artifact_accepts_absolute_and_relative_paths(tmp_path, monkeypatch):
    target = _workspace(tmp_path, monkeypatch)
    # 目标文件须预先存在：Workspace 边界只覆盖写入，不创建目标
    staged = tmp_path / "staged.bin"
    staged.touch()
    size = delivery.stage_artifact(
        "uid-x", "projects/p1", "/home/gem/user-data/projects/p1/outputs/report.md", str(staged)
    )
    assert size == target.stat().st_size == staged.stat().st_size
    assert staged.read_bytes() == target.read_bytes()
    staged.write_bytes(b"stale")
    size = delivery.stage_artifact("uid-x", "projects/p1", "outputs/report.md", str(staged))
    assert size == target.stat().st_size
    assert staged.read_bytes() == target.read_bytes()


def test_stage_artifact_rejects_escape_missing_symlink_and_oversized_files(tmp_path, monkeypatch):
    target = _workspace(tmp_path, monkeypatch)
    staged = tmp_path / "staged.bin"
    staged.touch()
    with pytest.raises(delivery.ArtifactDeliveryError) as exc:
        delivery.stage_artifact(
            "uid-x", "projects/p1", "/home/gem/user-data/projects/other/outputs/report.md", str(staged)
        )
    assert exc.value.code == "file_not_found"
    with pytest.raises(delivery.ArtifactDeliveryError) as exc:
        delivery.stage_artifact("uid-x", "projects/p1", "/home/gem/skills/report.md", str(staged))
    assert exc.value.code == "invalid_path"
    with pytest.raises(delivery.ArtifactDeliveryError) as exc:
        delivery.stage_artifact("uid-x", "projects/p1", "outputs/missing.md", str(staged))
    assert exc.value.code == "file_not_found"
    with pytest.raises(delivery.ArtifactDeliveryError) as exc:
        delivery.stage_artifact("uid-x", "projects/p1", "outputs", str(staged))
    assert exc.value.code == "invalid_path"
    link = target.parent / "link.md"
    link.symlink_to(target)
    with pytest.raises(delivery.ArtifactDeliveryError) as exc:
        delivery.stage_artifact("uid-x", "projects/p1", "outputs/link.md", str(staged))
    assert exc.value.code == "invalid_path"
    monkeypatch.setattr(delivery, "ARTIFACT_MAX_BYTES", 4)
    with pytest.raises(delivery.ArtifactDeliveryError) as exc:
        delivery.stage_artifact("uid-x", "projects/p1", "outputs/report.md", str(staged))
    assert exc.value.code == "file_too_large"


async def test_staged_artifact_cleans_up_temp_file(tmp_path, monkeypatch):
    _workspace(tmp_path, monkeypatch)
    async with delivery.staged_artifact("uid-x", "projects/p1", "outputs/report.md") as (host, size):
        assert host.is_file()
        assert size == host.stat().st_size
        assert host.read_text(encoding="utf-8") == "# chat report\n"
        staged_path = host
    assert not staged_path.exists()
    with pytest.raises(delivery.ArtifactDeliveryError):
        async with delivery.staged_artifact("uid-x", "projects/p1", "outputs/missing.md"):
            pass


def test_sha256_file_and_kind_and_content_type(tmp_path):
    path = tmp_path / "report.html"
    path.write_bytes(b"<html></html>")
    digest = delivery.sha256_file(path)
    assert digest == hashlib.sha256(b"<html></html>").hexdigest()
    assert len(digest) == 64
    assert delivery.kind_for("report.md") == "report"
    assert delivery.kind_for("data.csv") == "data"
    assert delivery.kind_for("figure.png") == "figure"
    assert delivery.kind_for("archive.zip") == "other"
    assert delivery.content_type_for("report.md") == "text/markdown"


def test_parse_mcp_json_raises_on_error_envelope():
    with pytest.raises(delivery.ArtifactDeliveryError) as exc:
        delivery.parse_mcp_json('{"error_code": "delivery_disabled", "message": "off"}')
    assert exc.value.code == "delivery_disabled"
    with pytest.raises(delivery.ArtifactDeliveryError):
        delivery.parse_mcp_json("not-json")
    assert delivery.parse_mcp_json('{"business_published": true}') == {"business_published": True}
