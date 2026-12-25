"""常驻 Bot M3 头像目录与上传校验。"""

from io import BytesIO

import pytest
from PIL import Image
from starlette.requests import Request
from yuxi.agents.bot_manifest import BUILTIN_AVATAR_KEYS
from yuxi.services import bot_avatar_service
from yuxi.services.bot_errors import BotError

pytestmark = pytest.mark.unit


def test_builtin_avatar_catalog_has_complete_set():
    catalog = bot_avatar_service.list_avatars()
    keys = [item["key"] for item in catalog["avatars"]]
    assert len(keys) == 24
    assert set(keys) == set(BUILTIN_AVATAR_KEYS)
    assert {item["category"] for item in catalog["avatars"]} == {
        "patrol",
        "review",
        "data",
        "research",
        "admin",
        "general",
    }
    assert {"id": "all", "label": "全部"} in catalog["categories"]


def test_validate_avatar_accepts_builtin_and_upload():
    assert bot_avatar_service.validate_avatar({"kind": "builtin", "key": "patrol-owl"}) == {
        "kind": "builtin",
        "key": "patrol-owl",
    }
    uploaded = {"kind": "upload", "url": "https://cdn.example.com/a.png"}
    assert bot_avatar_service.validate_avatar(uploaded) == uploaded
    with pytest.raises(BotError) as unknown:
        bot_avatar_service.validate_avatar({"kind": "builtin", "key": "missing"})
    assert unknown.value.code == "bot_avatar_unknown"
    with pytest.raises(BotError) as invalid:
        bot_avatar_service.validate_avatar({"kind": "upload", "url": "/relative.png"})
    assert invalid.value.code == "bot_avatar_invalid"


def test_detect_image_accepts_png_and_rejects_script_svg():
    buffer = BytesIO()
    Image.new("RGB", (16, 16), color=(120, 160, 200)).save(buffer, format="PNG")
    assert bot_avatar_service._detect_image(buffer.getvalue(), "image/png") == "png"

    valid_svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
        b'<rect width="64" height="64" fill="#e0c088"/><circle cx="32" cy="32" r="16" fill="#2b3440"/>'
        b"</svg>"
    )
    assert bot_avatar_service._detect_image(valid_svg, "image/svg+xml") == "svg"

    with pytest.raises(ValueError):
        bot_avatar_service._detect_image(
            b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
            "image/svg+xml",
        )
    with pytest.raises(ValueError):
        bot_avatar_service._detect_image(
            b'<svg xmlns="http://www.w3.org/2000/svg"><image href="https://evil.example/x.png"/></svg>',
            "image/svg+xml",
        )
    with pytest.raises(ValueError):
        bot_avatar_service._detect_image(b"<!DOCTYPE svg><svg></svg>", "image/svg+xml")
    with pytest.raises(ValueError):
        bot_avatar_service._detect_image(
            b'<?xml-stylesheet href="https://evil.example/x.css"?><svg xmlns="http://www.w3.org/2000/svg"></svg>',
            "image/svg+xml",
        )
    with pytest.raises(ValueError):
        bot_avatar_service._detect_image(
            b'<svg xmlns="http://www.w3.org/2000/svg">'
            b'<rect fill="u\\72l(https://evil.example/x)" width="1" height="1"/></svg>',
            "image/svg+xml",
        )


def test_absolute_public_url_uses_browser_origin_across_dev_proxy(monkeypatch):
    monkeypatch.delenv("SYNLORA_PUBLIC_URL", raising=False)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "scheme": "http",
            "server": ("api", 5050),
            "path": "/api/bots/avatar",
            "headers": [
                (b"host", b"api:5050"),
                (b"origin", b"https://synlora.example.com"),
            ],
        }
    )
    assert (
        bot_avatar_service._absolute_public_url("/minio/public/avatars/a.png", request)
        == "https://synlora.example.com/minio/public/avatars/a.png"
    )


def test_absolute_public_url_prefers_configured_public_base(monkeypatch):
    monkeypatch.setenv("SYNLORA_PUBLIC_URL", "https://assets.example.com/")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://ignored.example.com")
    assert (
        bot_avatar_service._absolute_public_url("/minio/public/avatars/a.png", None)
        == "https://assets.example.com/minio/public/avatars/a.png"
    )
