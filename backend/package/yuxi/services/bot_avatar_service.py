"""常驻 Bot 的内置头像目录与自定义头像上传。"""

from __future__ import annotations

import os
import re
import uuid
import warnings
from io import BytesIO
from typing import Any
from urllib.parse import urlsplit
from xml.etree import ElementTree

from fastapi import Request, UploadFile
from PIL import Image, UnidentifiedImageError
from yuxi.agents.bot_manifest import BUILTIN_AVATAR_KEYS
from yuxi.services.bot_errors import BotError
from yuxi.storage.minio import aupload_file_to_minio
from yuxi.storage.minio.client import normalize_public_minio_url
from yuxi.utils.upload_utils import read_upload_with_limit

MAX_AVATAR_SIZE_BYTES = 1024 * 1024

AVATAR_CATEGORIES = (
    {"id": "all", "label": "全部"},
    {"id": "patrol", "label": "巡检"},
    {"id": "review", "label": "审查"},
    {"id": "data", "label": "数据"},
    {"id": "research", "label": "科研"},
    {"id": "admin", "label": "管理"},
    {"id": "general", "label": "通用"},
)

AVATAR_NAMES = {
    "patrol-owl": "巡检猫头鹰",
    "patrol-hound": "巡检猎犬",
    "patrol-cat": "巡检猫",
    "patrol-fox": "巡检狐",
    "review-fox": "审查狐",
    "review-owl": "审查猫头鹰",
    "review-badger": "审查獾",
    "review-magpie": "审查喜鹊",
    "data-octopus": "数据章鱼",
    "data-beaver": "数据河狸",
    "data-otter": "数据水獭",
    "data-turtle": "数据海龟",
    "research-rabbit": "科研兔",
    "research-deer": "科研鹿",
    "research-whale": "科研鲸",
    "research-hedgehog": "科研刺猬",
    "admin-penguin": "管理企鹅",
    "admin-elephant": "管理象",
    "admin-bear": "管理熊",
    "admin-goat": "管理羊",
    "general-bot": "通用机器人",
    "general-duck": "通用鸭",
    "general-cat": "通用猫",
    "general-panda": "通用熊猫",
}

_SVG_TAGS = {
    "svg",
    "g",
    "path",
    "circle",
    "ellipse",
    "rect",
    "line",
    "polyline",
    "polygon",
    "title",
    "desc",
}
_SVG_ATTRIBUTES = {
    "viewBox",
    "xmlns",
    "width",
    "height",
    "fill",
    "stroke",
    "stroke-width",
    "stroke-linecap",
    "stroke-linejoin",
    "cx",
    "cy",
    "r",
    "rx",
    "ry",
    "x",
    "y",
    "d",
    "points",
    "transform",
    "opacity",
    "fill-opacity",
    "stroke-opacity",
    "id",
    "class",
    "aria-hidden",
    "role",
    "focusable",
}
_SVG_ALLOWED_ATTRS = {name.lower() for name in _SVG_ATTRIBUTES}
_SAFE_PAINT_RE = re.compile(
    r"^(?:none|currentColor|transparent|[a-zA-Z]+|#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})"
    r"|(?:rgb|rgba|hsl|hsla)\([0-9.,%+\-\s/]+\))$"
)


def list_avatars() -> dict[str, Any]:
    """返回内置头像目录与分类。"""
    avatars = []
    for key in BUILTIN_AVATAR_KEYS:
        category = key.split("-", 1)[0]
        avatars.append(
            {
                "key": key,
                "name": AVATAR_NAMES.get(key, key),
                "category": category,
            }
        )
    return {"avatars": avatars, "categories": list(AVATAR_CATEGORIES)}


def validate_avatar(value: Any) -> dict[str, Any]:
    """校验并规范化实例头像：内置 key 或公开的 http(s) URL。"""
    if not isinstance(value, dict):
        raise BotError("bot_avatar_invalid", "头像必须是对象")
    kind = str(value.get("kind") or "")
    if kind == "builtin":
        key = str(value.get("key") or "")
        if key not in BUILTIN_AVATAR_KEYS:
            raise BotError("bot_avatar_unknown", f"未知头像 key：{key}")
        return {"kind": "builtin", "key": key}
    if kind == "upload":
        url = str(value.get("url") or "")
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc or len(url) > 2048:
            raise BotError("bot_avatar_invalid", "上传头像必须是公开的 http(s) URL")
        return {"kind": "upload", "url": url}
    raise BotError("bot_avatar_invalid", "头像 kind 只能是 builtin 或 upload")


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _validate_svg(content: bytes) -> None:
    """只允许静态基本图形，拒绝脚本、外部引用与实体展开。"""
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("SVG 头像必须是 UTF-8 文本") from exc
    upper = text.upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise ValueError("SVG 头像不能包含 DOCTYPE 或实体声明")
    if re.search(r"<\?(?!xml(?:\s|\?>))", text, re.IGNORECASE):
        raise ValueError("SVG 头像不能包含 XML 处理指令")
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as exc:
        raise ValueError("SVG 头像解析失败") from exc
    if _local_name(root.tag) != "svg":
        raise ValueError("上传的 SVG 根节点必须是 svg")
    for element in root.iter():
        tag = _local_name(element.tag)
        if tag not in _SVG_TAGS:
            raise ValueError(f"SVG 头像包含不支持的标签：{tag}")
        for raw_key, raw_value in element.attrib.items():
            key = _local_name(raw_key)
            lowered = key.lower()
            value = str(raw_value).lower()
            if lowered.startswith("on") or lowered not in _SVG_ALLOWED_ATTRS:
                raise ValueError(f"SVG 头像包含不支持的属性：{key}")
            if lowered != "xmlns" and any(
                token in value for token in ("javascript:", "url(", "expression(", "http:", "https:", "data:", "//")
            ):
                raise ValueError("SVG 头像不能包含脚本或外部引用")
            if any(token in value for token in ("\\", ";", "@", "{", "}", "<", ">", "/*", "*/")):
                raise ValueError("SVG 头像不能包含 CSS 转义或脚本字符")
            if lowered in {"fill", "stroke"} and not _SAFE_PAINT_RE.fullmatch(str(raw_value).strip()):
                raise ValueError("SVG 头像的填充与描边只支持纯色")


def _detect_image(content: bytes, content_type: str) -> str:
    """识别并校验上传格式，返回文件扩展名。"""
    if "svg" in content_type or content.lstrip().startswith(b"<svg") or b"<svg" in content[:512]:
        _validate_svg(content)
        return "svg"
    allowed_formats = {"PNG": "png", "JPEG": "jpg"}
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(content)) as image:
                extension = allowed_formats.get(image.format or "")
                if extension is None:
                    raise ValueError("头像只支持 PNG、SVG 或 JPG")
                image.load()
                if image.width > 4096 or image.height > 4096:
                    raise ValueError("头像尺寸不能超过 4096×4096")
                return extension
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        UnidentifiedImageError,
        OSError,
        SyntaxError,
    ) as exc:
        raise ValueError("头像只支持 PNG、SVG 或 JPG") from exc


def _absolute_public_url(url: str, request: Request | None) -> str:
    normalized = normalize_public_minio_url(url) or ""
    if normalized.startswith(("http://", "https://")):
        return normalized
    base = (os.getenv("SYNLORA_PUBLIC_URL") or os.getenv("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    if not base and request is not None:
        origin = (request.headers.get("origin") or "").strip().rstrip("/")
        parsed_origin = urlsplit(origin)
        if (
            parsed_origin.scheme in ("http", "https")
            and parsed_origin.netloc
            and not parsed_origin.username
            and not parsed_origin.password
            and parsed_origin.path in ("", "/")
            and not parsed_origin.query
            and not parsed_origin.fragment
        ):
            base = origin
        else:
            base = str(request.base_url).rstrip("/")
    if not normalized or not base:
        return normalized
    return f"{base}/{normalized.lstrip('/')}"


async def upload_avatar(file: UploadFile, *, user, request: Request | None = None) -> dict[str, Any]:
    """上传 PNG/SVG/JPG 头像（≤1 MB）到公开存储，返回可用 URL。"""
    try:
        content = await read_upload_with_limit(
            file,
            max_size_bytes=MAX_AVATAR_SIZE_BYTES,
            too_large_message="头像大小不能超过 1 MB",
        )
    except ValueError as exc:
        raise BotError("bot_avatar_invalid", str(exc)) from exc
    if not content:
        raise BotError("bot_avatar_invalid", "头像文件为空")
    try:
        extension = _detect_image(content, str(file.content_type or ""))
    except ValueError as exc:
        raise BotError("bot_avatar_invalid", str(exc)) from exc
    object_name = f"avatars/{user.uid}/{uuid.uuid4()}.{extension}"
    try:
        url = await aupload_file_to_minio("public", object_name, content)
    except Exception as exc:  # noqa: BLE001 - 存储不可用按 502 返回稳定错误
        raise BotError("bot_avatar_upload_failed", "头像上传失败，请稍后重试") from exc
    absolute = _absolute_public_url(url, request)
    avatar = {"kind": "upload", "url": absolute}
    return {"avatar": avatar, "url": absolute}
