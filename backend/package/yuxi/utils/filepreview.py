"""与存储和 HTTP 无关的文件预览渲染原语。"""

from __future__ import annotations

import asyncio
import io
import mimetypes
import os
import shutil
import struct
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from PIL import Image

MAX_BINARY_PREVIEW_SIZE_BYTES = 50 * 1024 * 1024
MAX_TEXT_PREVIEW_CHARS = 250_000
# 压缩包只解析中央目录：展示条目数有上限，中央目录的累计读取量另有硬预算，伪造 EOCD 也绕不过。
MAX_ARCHIVE_ENTRIES = 500
MAX_ARCHIVE_TOTAL_ENTRIES = 2000
MAX_ARCHIVE_DIRECTORY_BYTES = 2 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000

_MARKDOWN_EXTENSIONS = frozenset({".md", ".markdown", ".mdx"})
_PDF_EXTENSIONS = frozenset({".pdf"})
_HTML_EXTENSIONS = frozenset({".html", ".htm"})
_ARCHIVE_EXTENSIONS = frozenset({".zip"})
_TIFF_EXTENSIONS = frozenset({".tif", ".tiff"})
_OFFICE_PDF_PREVIEW_EXTENSIONS = frozenset({".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx"})
_OFFICE_MEDIA_TYPES = {
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".ppt": "application/vnd.ms-powerpoint",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
_TEXT_EXTENSIONS = frozenset(
    {
        ".txt",
        ".text",
        ".log",
        ".json",
        ".jsonl",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
        ".conf",
        ".csv",
        ".tsv",
        ".py",
        ".js",
        ".ts",
        ".jsx",
        ".tsx",
        ".vue",
        ".css",
        ".less",
        ".scss",
        ".xml",
        ".sql",
        ".sh",
        ".bash",
        ".zsh",
        ".fish",
        ".env",
        ".dockerfile",
        ".gitignore",
        ".weather",
    }
)
_IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".tif", ".tiff"})
_BINARY_SIGNATURES = (
    b"\x7fELF",
    b"MZ",
    b"%PDF-",
    b"PK\x03\x04",
    b"PK\x05\x06",
    b"PK\x07\x08",
    b"\x89PNG\r\n\x1a\n",
    b"\xff\xd8\xff",
    b"GIF87a",
    b"GIF89a",
    b"RIFF",
)
_EOCD_SIGNATURE = b"PK\x05\x06"
_EOCD_SIZE = 22
_EOCD_MAX_TAIL = _EOCD_SIZE + 65535
_ZIP64_LOCATOR_SIZE = 20
_ZIP64_LOCATOR_SIGNATURE = b"PK\x06\x07"
_TIFF_UNSUPPORTED_MESSAGE = f"TIFF 图片无法预览：文件损坏或分辨率超过 {MAX_IMAGE_PIXELS // 10_000} 万像素"
_ARCHIVE_DAMAGED_MESSAGE = "压缩包已损坏或不是有效的 ZIP 文件，暂不支持预览"


def _office_preview_timeout_seconds() -> int:
    raw = os.getenv("OFFICE_PREVIEW_TIMEOUT_SECONDS", "60")
    try:
        return int(raw)
    except ValueError:
        return 60


OFFICE_PREVIEW_TIMEOUT_SECONDS = _office_preview_timeout_seconds()


class OfficePreviewConversionError(RuntimeError):
    """Office 文件转换为 PDF 失败。"""


class _ArchiveDirectoryTooLarge(OSError):
    """压缩包中央目录超出读取预算。"""


@dataclass(frozen=True, slots=True)
class PreviewResult:
    """与存储和 HTTP 无关的文件预览结果。"""

    content: str | bytes | None
    preview_type: str
    supported: bool
    media_type: str | None = None
    filename: str | None = None
    message: str | None = None
    truncated: bool = False
    limit: int | None = None
    entries: tuple[dict, ...] | None = None

    def payload(self) -> dict:
        """返回文本或不支持预览使用的数据。"""
        payload = {
            "content": self.content if isinstance(self.content, str) else None,
            "preview_type": self.preview_type,
            "supported": self.supported,
            "message": self.message,
            "truncated": self.truncated,
            "limit": self.limit,
        }
        if self.entries is not None:
            payload["entries"] = list(self.entries)
        return payload


def is_office_pdf_preview_file(path: str) -> bool:
    return PurePosixPath(path).suffix.lower() in _OFFICE_PDF_PREVIEW_EXTENSIONS


def preview_too_large() -> PreviewResult:
    return PreviewResult(
        content=None,
        preview_type="unsupported",
        supported=False,
        message="文件过大，当前仅支持 50 MB 以内的文件预览",
        limit=MAX_BINARY_PREVIEW_SIZE_BYTES,
    )


def _office_converter_executable() -> str:
    executable = shutil.which("soffice") or shutil.which("libreoffice")
    if not executable:
        raise OfficePreviewConversionError("Office PDF 预览依赖 LibreOffice，请先安装 soffice/libreoffice")
    return executable


def _convert_office_to_pdf_sync(filename: str, content: bytes) -> bytes:
    suffix = PurePosixPath(filename).suffix.lower()
    if suffix not in _OFFICE_PDF_PREVIEW_EXTENSIONS:
        raise OfficePreviewConversionError("当前文件类型不支持转换为 PDF 预览")

    executable = _office_converter_executable()
    with tempfile.TemporaryDirectory(prefix="yuxi-office-preview-") as temp_dir:
        temp_path = Path(temp_dir)
        input_path = temp_path / f"source{suffix}"
        output_path = temp_path / "source.pdf"
        profile_path = temp_path / "lo-profile"
        profile_path.mkdir(parents=True, exist_ok=True)
        input_path.write_bytes(content)

        command = [
            executable,
            "--headless",
            "--nologo",
            "--nofirststartwizard",
            "--nodefault",
            "--nolockcheck",
            f"-env:UserInstallation={profile_path.resolve().as_uri()}",
            "--convert-to",
            "pdf",
            "--outdir",
            str(temp_path),
            str(input_path),
        ]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                timeout=OFFICE_PREVIEW_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise OfficePreviewConversionError(
                f"Office 文件转换 PDF 超时（{OFFICE_PREVIEW_TIMEOUT_SECONDS} 秒）"
            ) from exc
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).decode("utf-8", errors="ignore").strip()
            raise OfficePreviewConversionError(f"Office 文件转换 PDF 失败: {detail or 'LibreOffice 执行失败'}")
        if not output_path.exists():
            detail = (result.stderr or result.stdout).decode("utf-8", errors="ignore").strip()
            raise OfficePreviewConversionError(f"Office 文件转换 PDF 失败: 未生成 PDF 文件。{detail}")

        pdf_content = output_path.read_bytes()
        if not pdf_content.startswith(b"%PDF-"):
            raise OfficePreviewConversionError("Office 文件转换 PDF 失败: 输出文件不是有效 PDF")
        return pdf_content


async def convert_office_to_pdf(filename: str, content: bytes) -> bytes:
    """把受支持的 Office 文件字节转换为 PDF。"""
    return await asyncio.to_thread(_convert_office_to_pdf_sync, filename, content)


def detect_preview_type(path: str, raw_content: bytes) -> tuple[str, bool, str | None]:
    suffix = PurePosixPath(path).suffix.lower()
    mime_type, _encoding = mimetypes.guess_type(path)
    head = raw_content[:1024]

    if suffix in _ARCHIVE_EXTENSIONS:
        return "archive", True, None
    if suffix in _IMAGE_EXTENSIONS or (mime_type and mime_type.startswith("image/")):
        return "image", True, None
    if suffix in _PDF_EXTENSIONS or mime_type == "application/pdf" or head.startswith(b"%PDF-"):
        return "pdf", True, None
    if suffix in _MARKDOWN_EXTENSIONS:
        return "markdown", True, None
    if suffix in _HTML_EXTENSIONS:
        return "html", True, None
    if suffix in _TEXT_EXTENSIONS:
        return "text", True, None
    if b"\x00" in head:
        return "unsupported", False, "当前文件是二进制文件，暂不支持预览"
    if any(head.startswith(signature) for signature in _BINARY_SIGNATURES):
        if head.startswith(b"RIFF") and b"WEBP" in head[:16]:
            return "image", True, None
        return "unsupported", False, "当前文件格式暂不支持预览"
    if mime_type:
        if mime_type.startswith("text/"):
            return "text", True, None
        if mime_type in {"application/json", "application/xml", "application/javascript"}:
            return "text", True, None
        if mime_type.startswith("application/"):
            return "unsupported", False, "当前文件格式暂不支持预览"
    if not raw_content:
        return "text", True, None
    try:
        raw_content.decode("utf-8")
        return "text", True, None
    except UnicodeDecodeError:
        return "unsupported", False, "当前文件不是可读文本，暂不支持预览"


def render_preview(path: str, raw_content: bytes) -> PreviewResult:
    """把文件字节渲染为中立 Preview 结果。"""
    preview_type, supported, message = detect_preview_type(path, raw_content)
    if preview_type == "archive":
        return _render_archive_listing(path, raw_content)
    if preview_type == "image" and PurePosixPath(path).suffix.lower() in _TIFF_EXTENSIONS:
        return _render_tiff_as_png(path, raw_content)
    if preview_type in {"image", "pdf"}:
        return PreviewResult(
            content=raw_content,
            preview_type=preview_type,
            supported=True,
            media_type=detect_media_type(path, raw_content),
            filename=PurePosixPath(path).name or "preview",
        )
    if not supported:
        return PreviewResult(
            content=None,
            preview_type=preview_type,
            supported=supported,
            message=message,
        )

    try:
        content = raw_content.decode("utf-8")
    except UnicodeDecodeError:
        return PreviewResult(
            content=None,
            preview_type="unsupported",
            supported=False,
            message="当前文件不是 UTF-8 文本，暂不支持预览",
        )

    truncated = len(content) > MAX_TEXT_PREVIEW_CHARS
    if truncated:
        content = content[:MAX_TEXT_PREVIEW_CHARS]
    return PreviewResult(
        content=content,
        preview_type=preview_type,
        supported=True,
        message=message,
        truncated=truncated,
        limit=MAX_TEXT_PREVIEW_CHARS,
    )


def detect_media_type(path: str, raw_content: bytes | None = None) -> str:
    """优先按文件签名识别响应媒体类型。"""
    head = (raw_content or b"")[:512]
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"GIF87a") or head.startswith(b"GIF89a"):
        return "image/gif"
    if head.startswith(b"RIFF") and b"WEBP" in head[:16]:
        return "image/webp"
    if head.startswith(b"BM"):
        return "image/bmp"
    if head.startswith(b"%PDF-"):
        return "application/pdf"

    stripped_head = head.lstrip()
    if stripped_head.startswith(b"<svg") or stripped_head.startswith(b"<?xml"):
        suffix = PurePosixPath(path).suffix.lower()
        if suffix == ".svg" or b"<svg" in stripped_head[:256]:
            return "image/svg+xml"

    suffix = PurePosixPath(path).suffix.lower()
    if suffix in _OFFICE_MEDIA_TYPES:
        return _OFFICE_MEDIA_TYPES[suffix]
    return mimetypes.guess_type(path)[0] or "application/octet-stream"


def _render_archive_listing(path: str, raw_content: bytes) -> PreviewResult:
    """只读 zip 中央目录生成文件清单；不解压任何条目。"""
    reason = _archive_rejection(raw_content)
    if reason:
        return _unsupported_archive(reason)
    try:
        with zipfile.ZipFile(_BoundedReader(raw_content, MAX_ARCHIVE_DIRECTORY_BYTES)) as archive:
            infos = archive.infolist()
    except _ArchiveDirectoryTooLarge:
        return _unsupported_archive("压缩包目录过大，暂不支持预览")
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError, EOFError, struct.error):
        return _unsupported_archive(_ARCHIVE_DAMAGED_MESSAGE)
    truncated = len(infos) > MAX_ARCHIVE_ENTRIES
    return PreviewResult(
        content=None,
        preview_type="archive",
        supported=True,
        filename=PurePosixPath(path).name or "preview",
        entries=tuple(_archive_entry(info) for info in infos[:MAX_ARCHIVE_ENTRIES]),
        truncated=truncated,
        limit=MAX_ARCHIVE_ENTRIES,
    )


def _unsupported_archive(message: str) -> PreviewResult:
    return PreviewResult(content=None, preview_type="archive", supported=False, message=message)


def _archive_rejection(raw_content: bytes) -> str | None:
    """按 EOCD 快速给出 ZIP64 与超大目录的准确原因；条目数可伪造，内存边界由 `_BoundedReader` 保证。"""
    tail = raw_content[-_EOCD_MAX_TAIL:]
    index = tail.rfind(_EOCD_SIGNATURE)
    if index < _ZIP64_LOCATOR_SIZE or index + _EOCD_SIZE > len(tail):
        return None
    if tail[index - _ZIP64_LOCATOR_SIZE : index - 16] == _ZIP64_LOCATOR_SIGNATURE:
        return "ZIP64 压缩包暂不支持预览"
    total = struct.unpack_from("<H", tail, index + 10)[0]
    if total > MAX_ARCHIVE_TOTAL_ENTRIES:
        return f"压缩包内文件超过 {MAX_ARCHIVE_TOTAL_ENTRIES} 个，暂不支持预览"
    return None


def _archive_entry(info: zipfile.ZipInfo) -> dict:
    """把中央目录条目投影为前端需要的名称、原始大小与目录标记。"""
    return {"name": _archive_entry_name(info), "size": info.file_size, "is_dir": info.is_dir()}


def _archive_entry_name(info: zipfile.ZipInfo) -> str:
    """还原 Windows 下未打 UTF-8 标志的中文名；无法还原时保留 zipfile 的解码结果。"""
    if info.flag_bits & 0x800:
        return info.filename
    try:
        return info.filename.encode("cp437").decode("gb18030")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return info.filename


def _render_tiff_as_png(path: str, raw_content: bytes) -> PreviewResult:
    """把 TIFF 首帧编码为浏览器可渲染的 PNG；解码失败或像素超限时提示不支持。"""
    try:
        with Image.open(io.BytesIO(raw_content)) as image:
            if image.format != "TIFF" or image.width * image.height > MAX_IMAGE_PIXELS:
                raise ValueError("not a previewable TIFF image")
            buffer = io.BytesIO()
            _png_frame(image).save(buffer, format="PNG")
    except Exception:
        # Pillow 的解码错误类型繁杂，统一收敛为不支持，不把内部细节交给调用方。
        return PreviewResult(
            content=None, preview_type="unsupported", supported=False, message=_TIFF_UNSUPPORTED_MESSAGE
        )
    return PreviewResult(
        content=buffer.getvalue(),
        preview_type="image",
        supported=True,
        media_type="image/png",
        filename=f"{PurePosixPath(path).stem or 'preview'}.png",
    )


def _png_frame(image: Image.Image) -> Image.Image:
    """把首帧统一成 8 位 RGB/RGBA：16 位整型按 1/256 线性压缩，浮点按 0..1 区间放大。"""
    if image.mode in {"1", "L", "P", "LA", "RGB", "RGBA", "CMYK", "YCbCr", "HSV"}:
        return image.convert("RGBA" if image.mode in {"P", "LA", "RGBA"} else "RGB")
    if image.mode == "I" or image.mode.startswith("I;16"):
        return image.convert("I").point(lambda value: value / 256).convert("L").convert("RGB")
    if image.mode == "F":
        return image.point(lambda value: value * 255).convert("L").convert("RGB")
    return image.convert("L").convert("RGB")


class _BoundedReader:
    """给 zipfile 提供可定位的字节视图并限制累计读取量，条目数或目录大小被伪造时仍能兜底。"""

    closed = False

    def __init__(self, content: bytes, max_bytes: int):
        self._source = io.BytesIO(content)
        self._remaining = max_bytes

    def read(self, size=-1):
        if size > self._remaining:
            raise _ArchiveDirectoryTooLarge("archive directory exceeds its read budget")
        data = self._source.read(self._remaining + 1) if size is None or size < 0 else self._source.read(size)
        self._remaining -= len(data)
        if self._remaining < 0:
            raise _ArchiveDirectoryTooLarge("archive directory exceeds its read budget")
        return data

    def seek(self, offset, whence=io.SEEK_SET):
        return self._source.seek(offset, whence)

    def tell(self):
        return self._source.tell()

    def seekable(self):
        return True
