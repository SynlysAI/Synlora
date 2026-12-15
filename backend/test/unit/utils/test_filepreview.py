from __future__ import annotations

import shutil
import struct
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
from docx import Document
from PIL import Image

from yuxi.utils.filepreview import (
    MAX_ARCHIVE_ENTRIES,
    MAX_ARCHIVE_TOTAL_ENTRIES,
    MAX_TEXT_PREVIEW_CHARS,
    convert_office_to_pdf,
    detect_preview_type,
    is_office_pdf_preview_file,
    render_preview,
)

FIXTURES = Path(__file__).parents[2] / "data"


def _build_docx_bytes(text: str) -> bytes:
    document = Document()
    document.add_paragraph(text)
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("renderer", "expected_third"),
    [
        (detect_preview_type, "当前文件是二进制文件，暂不支持预览"),
        (render_preview, None),
    ],
)
def test_docx_is_not_treated_as_markdown_preview(renderer, expected_third):
    result = renderer("demo.docx", _build_docx_bytes("Docx preview"))

    if isinstance(result, tuple):
        preview_type, supported, third = result
    else:
        preview_type, supported, third = result.preview_type, result.supported, result.content

    assert preview_type == "unsupported"
    assert supported is False
    assert third == expected_third


def test_render_preview_truncates_long_markdown():
    result = render_preview("note.md", ("x" * (MAX_TEXT_PREVIEW_CHARS + 1)).encode("utf-8"))

    assert result.preview_type == "markdown"
    assert result.supported is True
    assert result.truncated is True
    assert result.limit == MAX_TEXT_PREVIEW_CHARS
    assert len(result.content) == MAX_TEXT_PREVIEW_CHARS


def test_render_preview_returns_complete_binary_result_from_signature():
    content = b"%PDF-1.4\npreview"

    result = render_preview("report.bin", content)

    assert result.content == content
    assert result.preview_type == "pdf"
    assert result.supported is True
    assert result.media_type == "application/pdf"
    assert result.filename == "report.bin"


def test_render_preview_keeps_unsupported_binary_content_hidden():
    result = render_preview("archive.bin", b"\x00binary")

    assert result.content is None
    assert result.preview_type == "unsupported"
    assert result.supported is False


def test_office_pdf_preview_scope_includes_legacy_office():
    for name in ("demo.doc", "demo.xls", "demo.ppt", "demo.docx", "demo.xlsx", "demo.pptx", "SLIDES.PPTX"):
        assert is_office_pdf_preview_file(name) is True
    assert is_office_pdf_preview_file("demo.opju") is False
    assert is_office_pdf_preview_file("demo.docm") is False


def _build_zip(entries: dict[str, bytes | None]) -> bytes:
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data or b"")
    return buffer.getvalue()


def _build_gbk_named_zip(name: str, data: bytes) -> bytes:
    """手工拼一个未打 UTF-8 标志、文件名为 GBK 的 zip，模拟 Windows 资源管理器打包结果。"""
    encoded = name.encode("gb18030")
    local = struct.pack("<4s5H3I2H", b"PK\x03\x04", 20, 0, 0, 0, 0, 0, 0, len(data), len(encoded), 0)
    central = struct.pack(
        "<4s6H3I5H2I", b"PK\x01\x02", 20, 20, 0, 0, 0, 0, 0, len(data), len(data), len(encoded), 0, 0, 0, 0, 0, 0
    )
    central_offset = len(local) + len(encoded) + len(data)
    end = struct.pack("<4s4H2IH", b"PK\x05\x06", 0, 0, 1, 1, len(central) + len(encoded), central_offset, 0)
    return local + encoded + data + central + encoded + end


def _build_tiff(image: Image.Image, **save_kwargs) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format="TIFF", **save_kwargs)
    return buffer.getvalue()


def test_render_preview_lists_archive_entries_without_extracting(monkeypatch):
    content = _build_zip({"材料/run.csv": b"a,b\n1,2\n", "README.md": b"# hi", "empty/": None})
    monkeypatch.setattr(
        "zipfile.ZipFile.read",
        lambda *_args, **_kwargs: pytest.fail("archive listing must not extract entries"),
    )

    result = render_preview("materials.zip", content)

    assert result.preview_type == "archive"
    assert result.supported is True
    assert result.content is None
    assert result.truncated is False
    assert result.limit == MAX_ARCHIVE_ENTRIES
    assert result.filename == "materials.zip"
    assert result.entries == (
        {"name": "材料/run.csv", "size": 8, "is_dir": False},
        {"name": "README.md", "size": 4, "is_dir": False},
        {"name": "empty/", "size": 0, "is_dir": True},
    )
    assert result.payload()["entries"] == list(result.entries)
    assert "entries" not in render_preview("note.txt", b"plain text").payload()
    assert detect_preview_type("materials.zip", content) == ("archive", True, None)


def test_render_preview_restores_gbk_archive_entry_names():
    result = render_preview("materials.zip", _build_gbk_named_zip("原始数据.txt", b"hello"))

    assert result.supported is True
    assert result.entries == ({"name": "原始数据.txt", "size": 5, "is_dir": False},)


def test_render_preview_truncates_archive_listing_and_rejects_oversized_or_broken_archives():
    many = _build_zip({f"f{i}.txt": b"" for i in range(MAX_ARCHIVE_ENTRIES + 1)})
    result = render_preview("many.zip", many)
    assert result.supported is True
    assert result.truncated is True
    assert len(result.entries) == MAX_ARCHIVE_ENTRIES
    assert result.limit == MAX_ARCHIVE_ENTRIES

    for broken in (b"", b"PK\x03\x04broken", many[:-5], b"\x00" * 64):
        result = render_preview("broken.zip", broken)
        assert result.preview_type == "archive"
        assert result.supported is False
        assert result.content is None
        assert result.entries is None
        assert result.message == "压缩包已损坏或不是有效的 ZIP 文件，暂不支持预览"


def test_render_preview_rejects_oversized_or_forged_archive_directories():
    """EOCD 条目数只用于给出准确原因，目录读取预算才是内存边界：伪造条目数也会被拦下。"""
    huge = _build_zip({f"f{i}.txt": b"" for i in range(MAX_ARCHIVE_TOTAL_ENTRIES + 1)})
    result = render_preview("huge.zip", huge)
    assert result.supported is False
    assert str(MAX_ARCHIVE_TOTAL_ENTRIES) in result.message

    # 5 万条目的中央目录约 2.8 MB，超过 2 MiB 预算；把 EOCD 条目数改成 1 仍必须被拒绝。
    forged = bytearray(_build_zip({f"f{i}.txt": b"" for i in range(50_000)}))
    end = forged.rfind(b"PK\x05\x06")
    forged[end + 10 : end + 12] = (1).to_bytes(2, "little")
    result = render_preview("forged.zip", bytes(forged))
    assert result.supported is False
    assert result.message == "压缩包目录过大，暂不支持预览"

    # 中央目录声明 extract version 255 时 zipfile 抛 NotImplementedError，不能逃出渲染层。
    unsupported_version = bytearray(_build_zip({"a.txt": b"a"}))
    central = unsupported_version.find(b"PK\x01\x02")
    unsupported_version[central + 6 : central + 8] = (255).to_bytes(2, "little")
    result = render_preview("v255.zip", bytes(unsupported_version))
    assert result.supported is False
    assert "ZIP" in result.message

    zip64 = _build_zip({f"{i:06d}.txt": b"" for i in range(65_536)})
    assert zip64.rfind(b"PK\x06\x07") > 0
    result = render_preview("zip64.zip", zip64)
    assert result.supported is False
    assert result.message == "ZIP64 压缩包暂不支持预览"


def test_render_preview_accepts_archive_comments_and_trailing_bytes_like_zipfile():
    commented = BytesIO()
    with ZipFile(commented, "w") as archive:
        archive.writestr("a.txt", b"x")
        archive.comment = b"zipfile comment"
    for name, content in (
        ("comment.zip", commented.getvalue()),
        ("trailing.zip", _build_zip({"a.txt": b"x"}) + b"trailing"),
    ):
        result = render_preview(name, content)
        assert result.supported is True, result.message
        assert [entry["name"] for entry in result.entries] == ["a.txt"]


def test_render_preview_converts_tiff_first_frame_to_png():
    palette = Image.new("P", (4, 4), 1)
    palette.putpalette([0, 0, 0, 200, 10, 10] + [0] * (256 * 3 - 6))
    cases = [
        (Image.new("RGB", (4, 4), (200, 10, 10)), (200, 10, 10)),
        (Image.new("I;16", (4, 4), 30000), (117, 117, 117)),
        (Image.new("I;16B", (4, 4), 30000), (117, 117, 117)),
        (Image.new("F", (4, 4), 0.5), (127, 127, 127)),
        (palette, (200, 10, 10)),
    ]
    for image, expected_pixel in cases:
        tiff = _build_tiff(image)
        with Image.open(BytesIO(tiff)) as probe:
            saved_mode = probe.mode
        result = render_preview(f"scan.{saved_mode}.tif", tiff)

        assert result.preview_type == "image"
        assert result.supported is True
        assert result.media_type == "image/png"
        assert result.filename == f"scan.{saved_mode}.png"
        with Image.open(BytesIO(result.content)) as png:
            assert png.format == "PNG"
            assert png.size == (4, 4)
            assert png.convert("RGB").getpixel((1, 1)) == expected_pixel

    second = Image.new("RGB", (4, 4), (10, 10, 200))
    pages = _build_tiff(Image.new("RGB", (4, 4), (200, 10, 10)), save_all=True, append_images=[second])
    result = render_preview("multi.tiff", pages)
    with Image.open(BytesIO(result.content)) as png:
        assert png.convert("RGB").getpixel((1, 1)) == (200, 10, 10)


def test_render_preview_rejects_broken_or_oversized_tiff(monkeypatch):
    png = BytesIO()
    Image.new("RGB", (2, 2)).save(png, format="PNG")
    truncated = _build_tiff(Image.new("RGB", (64, 64), (1, 2, 3)))[:-2048]
    with Image.open(BytesIO(truncated)) as probe:
        probe.verify()
    for content in (b"", b"II*\x00" + b"\x00" * 64, png.getvalue(), truncated):
        result = render_preview("scan.tiff", content)
        assert result.preview_type == "unsupported"
        assert result.supported is False
        assert result.content is None
        assert "TIFF" in result.message

    monkeypatch.setattr("yuxi.utils.filepreview.MAX_IMAGE_PIXELS", 15)
    result = render_preview("scan.tiff", _build_tiff(Image.new("RGB", (4, 4))))
    assert result.supported is False
    assert "TIFF" in result.message


@pytest.mark.asyncio
@pytest.mark.skipif(
    shutil.which("soffice") is None and shutil.which("libreoffice") is None,
    reason="需要 LibreOffice 才能验证真实旧版 Word 转换",
)
async def test_convert_office_to_pdf_renders_legacy_word_document():
    legacy = (FIXTURES / "测试旧文档.doc").read_bytes()

    pdf = await convert_office_to_pdf("测试旧文档.doc", legacy)

    assert pdf.startswith(b"%PDF-")
