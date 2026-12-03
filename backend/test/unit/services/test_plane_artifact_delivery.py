from __future__ import annotations

import hashlib

import pytest

from yuxi.services import plane_artifact_delivery as delivery


def _workspace(tmp_path, monkeypatch):
    """Create one user workspace and point the delivery resolver at it."""
    uid_dir = tmp_path / "shared" / "uid-x"
    project = uid_dir / "workspace" / "projects" / "p1"
    (project / "outputs").mkdir(parents=True)
    target = project / "outputs" / "report.md"
    target.write_text("# chat report\n", encoding="utf-8")
    monkeypatch.setattr(delivery, "global_user_data_dir", lambda _uid: uid_dir)
    return target


def test_resolve_host_file_accepts_absolute_and_relative_paths(tmp_path, monkeypatch):
    target = _workspace(tmp_path, monkeypatch)
    absolute = delivery.resolve_host_file(
        "plane:user", "projects/p1", "/home/gem/user-data/projects/p1/outputs/report.md"
    )
    relative = delivery.resolve_host_file("plane:user", "projects/p1", "outputs/report.md")
    assert absolute == target.resolve() == relative


def test_resolve_host_file_rejects_escape_and_missing_files(tmp_path, monkeypatch):
    _workspace(tmp_path, monkeypatch)
    with pytest.raises(delivery.ArtifactDeliveryError):
        delivery.resolve_host_file("plane:user", "projects/p1", "/home/gem/user-data/projects/other/outputs/report.md")
    with pytest.raises(delivery.ArtifactDeliveryError):
        delivery.resolve_host_file("plane:user", "projects/p1", "outputs/missing.md")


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
