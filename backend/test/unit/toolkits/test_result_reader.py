from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import ToolMessage

from yuxi.agents.backends.paths import tool_result_filename
from yuxi.agents.toolkits.buildin import result_reader
from yuxi.agents.toolkits.buildin.result_reader import read_tool_result

pytestmark = pytest.mark.asyncio


def _fake_download(monkeypatch: pytest.MonkeyPatch, content: bytes) -> list[str]:
    paths: list[str] = []

    async def download(relative_path: str, _runtime, *, max_bytes: int):
        del max_bytes
        paths.append(relative_path)
        return content, relative_path.rsplit("/", 1)[-1]

    monkeypatch.setattr(result_reader, "download_workspace_file", download)
    return paths


async def test_text_result_pages_by_line_with_opaque_cursor(monkeypatch):
    paths = _fake_download(monkeypatch, b"one\ntwo\nthree\nfour\n")

    first = await read_tool_result.coroutine(
        result_ref="plane_list_tasks--call-1.txt",
        runtime=SimpleNamespace(),
        tool_call_id="read-1",
        limit=2,
    )

    assert paths == ["outputs/large_tool_results/plane_list_tasks--call-1.txt"]
    assert first["ok"] is True
    assert first["content"] == "1: one\n2: two"
    assert first["total_lines"] == 4
    assert first["next_cursor"]

    second = await read_tool_result.coroutine(
        result_ref="plane_list_tasks--call-1.txt",
        runtime=SimpleNamespace(),
        tool_call_id="read-2",
        cursor=first["next_cursor"],
        limit=2,
    )
    assert second["content"] == "3: three\n4: four"
    assert second["next_cursor"] is None


async def test_json_result_pages_records_and_nested_path(monkeypatch):
    payload = {"results": [{"id": i, "name": f"item-{i}"} for i in range(3)]}
    _fake_download(monkeypatch, json.dumps(payload).encode())

    first = await read_tool_result.coroutine(
        result_ref="plane_list_tasks--call-2.json",
        runtime=SimpleNamespace(),
        tool_call_id="read-3",
        json_path="results",
        limit=2,
    )
    assert first["kind"] == "json_list"
    assert first["total_items"] == 3
    assert [item["value"]["id"] for item in first["items"]] == [0, 1]
    assert first["items"][0]["child_path"] == "/results/0"

    second = await read_tool_result.coroutine(
        result_ref="plane_list_tasks--call-2.json",
        runtime=SimpleNamespace(),
        tool_call_id="read-4",
        cursor=first["next_cursor"],
        json_path="results",
        limit=2,
    )
    assert [item["value"]["id"] for item in second["items"]] == [2]
    assert second["next_cursor"] is None


async def test_json_object_entries_expose_child_path(monkeypatch):
    _fake_download(monkeypatch, json.dumps({"a": 1, "b": {"nested": [1, 2]}}).encode())

    result = await read_tool_result.coroutine(
        result_ref="tool--call-3.json",
        runtime=SimpleNamespace(),
        tool_call_id="read-5",
        limit=1,
    )

    assert result["kind"] == "json_object"
    assert result["entries"][0]["key"] == "a"
    assert result["entries"][0]["child_path"] == "/a"
    assert result["next_cursor"]


async def test_result_reader_rejects_path_escape_and_invalid_cursor(monkeypatch):
    paths = _fake_download(monkeypatch, b"ok")

    escaped = await read_tool_result.coroutine(
        result_ref="../secret.txt",
        runtime=SimpleNamespace(),
        tool_call_id="read-6",
    )
    broken_cursor = await read_tool_result.coroutine(
        result_ref="tool--call-4.txt",
        runtime=SimpleNamespace(),
        tool_call_id="read-7",
        cursor="not-a-cursor",
    )

    assert isinstance(escaped, ToolMessage)
    assert escaped.status == "error"
    assert escaped.tool_call_id == "read-6"
    assert "invalid_result_ref" in escaped.content
    assert isinstance(broken_cursor, ToolMessage)
    assert broken_cursor.status == "error"
    assert "invalid_cursor" in broken_cursor.content
    assert paths == []


async def test_long_single_line_resumes_without_losing_characters(monkeypatch):
    original = "x" * 2500
    _fake_download(monkeypatch, original.encode())

    cursor = None
    chunks: list[str] = []
    saw_truncated = False
    page = None
    while True:
        page = await read_tool_result.coroutine(
            result_ref="execute--call-long.txt",
            runtime=SimpleNamespace(),
            tool_call_id="read-long",
            cursor=cursor,
            limit=1,
        )
        assert page["ok"] is True
        saw_truncated = saw_truncated or page["truncated"]
        body = page["content"].split(": ", 1)[1].removesuffix(" …")
        chunks.append(body)
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert "".join(chunks) == original
    assert saw_truncated is True


async def test_large_json_string_pages_by_character_offset(monkeypatch):
    original = "a" * 25_000
    _fake_download(monkeypatch, json.dumps({"text": original}).encode())

    cursor = None
    chunks: list[str] = []
    page = None
    while True:
        page = await read_tool_result.coroutine(
            result_ref="web_fetch--call-text.json",
            runtime=SimpleNamespace(),
            tool_call_id="read-text",
            cursor=cursor,
            json_path=None if cursor else "text",
        )
        assert page["ok"] is True
        assert page["kind"] == "json_string"
        chunks.append(page["content"])
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert "".join(chunks) == original
    assert page["offset"] + len(page["content"]) == 25_000


async def test_cursor_is_bound_to_result_ref_and_content(monkeypatch):
    _fake_download(monkeypatch, b"one\ntwo\n")
    first = await read_tool_result.coroutine(
        result_ref="tool--call-a.txt",
        runtime=SimpleNamespace(),
        tool_call_id="read-a",
        limit=1,
    )
    cursor = first["next_cursor"]
    assert cursor

    mismatched = await read_tool_result.coroutine(
        result_ref="tool--call-b.txt",
        runtime=SimpleNamespace(),
        tool_call_id="read-b",
        cursor=cursor,
        limit=1,
    )
    assert isinstance(mismatched, ToolMessage)
    assert "cursor_result_mismatch" in mismatched.content

    _fake_download(monkeypatch, b"one\ntwo\nchanged\n")
    changed = await read_tool_result.coroutine(
        result_ref="tool--call-a.txt",
        runtime=SimpleNamespace(),
        tool_call_id="read-c",
        cursor=cursor,
        limit=1,
    )
    assert isinstance(changed, ToolMessage)
    assert "cursor_result_changed" in changed.content


async def test_json_object_keys_with_dot_and_pointer_escape_are_addressable(monkeypatch):
    payload = {"example.com": {"value": 42}, "a/b": {"~key": "ok"}}
    _fake_download(monkeypatch, json.dumps(payload).encode())

    top = await read_tool_result.coroutine(
        result_ref="tool--call-object.json",
        runtime=SimpleNamespace(),
        tool_call_id="read-top",
        limit=1,
    )
    assert top["entries"][0]["child_path"] == "/example.com"

    nested = await read_tool_result.coroutine(
        result_ref="tool--call-object.json",
        runtime=SimpleNamespace(),
        tool_call_id="read-nested",
        json_path=top["entries"][0]["child_path"],
    )
    assert nested["entries"][0]["child_path"] == "/example.com/value"

    second = await read_tool_result.coroutine(
        result_ref="tool--call-object.json",
        runtime=SimpleNamespace(),
        tool_call_id="read-second",
        limit=2,
    )
    escaped = await read_tool_result.coroutine(
        result_ref="tool--call-object.json",
        runtime=SimpleNamespace(),
        tool_call_id="read-escaped",
        json_path=second["entries"][1]["child_path"],
    )
    assert escaped["entries"][0]["key"] == "~key"
    assert escaped["entries"][0]["value"] == "ok"


async def test_large_and_top_level_json_are_named_with_json_extension():
    large_object = json.dumps({"items": ["x" * 1000 for _ in range(1100)]}, ensure_ascii=False)
    assert len(large_object) > 1024 * 1024
    assert tool_result_filename("tool", "call-big", large_object).endswith(".json")

    top_level_string = json.dumps("s" * 20_000, ensure_ascii=False)
    assert tool_result_filename("tool", "call-str", top_level_string).endswith(".json")

    assert tool_result_filename("tool", "call-log", "[INFO] not json\n" * 10).endswith(".txt")


async def test_large_json_object_still_pages_by_record(monkeypatch):
    payload = {"items": ["x" * 1000 for _ in range(1100)]}
    content = json.dumps(payload, ensure_ascii=False).encode()
    assert len(content) > 1024 * 1024
    _fake_download(monkeypatch, content)

    page = await read_tool_result.coroutine(
        result_ref="tool--call-big.json",
        runtime=SimpleNamespace(),
        tool_call_id="read-big",
        json_path="items",
        limit=1,
    )

    assert page["kind"] == "json_list"
    assert page["total_items"] == 1100
    assert page["items"][0]["child_path"] == "/items/0"
    assert page["items"][0]["value"] == "x" * 1000
    assert page["next_cursor"]


async def test_top_level_json_string_pages_and_legacy_txt_json_is_detected(monkeypatch):
    original = "s" * 25_000
    _fake_download(monkeypatch, json.dumps(original).encode())
    first = await read_tool_result.coroutine(
        result_ref="tool--call-str.json",
        runtime=SimpleNamespace(),
        tool_call_id="read-str-1",
    )
    assert first["kind"] == "json_string"
    assert first["content"] == original[:12_000]

    second = await read_tool_result.coroutine(
        result_ref="tool--call-str.json",
        runtime=SimpleNamespace(),
        tool_call_id="read-str-2",
        cursor=first["next_cursor"],
    )
    assert second["content"] == original[12_000:24_000]
    assert second["next_cursor"]

    third = await read_tool_result.coroutine(
        result_ref="tool--call-str.json",
        runtime=SimpleNamespace(),
        tool_call_id="read-str-3",
        cursor=second["next_cursor"],
    )
    assert third["content"] == original[24_000:]
    assert third["next_cursor"] is None

    _fake_download(monkeypatch, json.dumps({"items": [1, 2, 3]}).encode())
    legacy = await read_tool_result.coroutine(
        result_ref="legacy--call.txt",
        runtime=SimpleNamespace(),
        tool_call_id="read-legacy",
        json_path="items",
    )
    assert legacy["kind"] == "json_list"
    assert legacy["total_items"] == 3


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b"{not json\nline2\n", id="corrupted-json"),
        pytest.param(b'{"n": ' + b"9" * 5000 + b"}\nline2\n", id="huge-integer-json"),
    ],
)
async def test_invalid_json_falls_back_to_text_pages(monkeypatch, content):
    _fake_download(monkeypatch, content)

    page = await read_tool_result.coroutine(
        result_ref="tool--call-broken.json",
        runtime=SimpleNamespace(),
        tool_call_id="read-broken",
    )

    assert isinstance(page, dict)
    assert page["kind"] == "text"
    assert page["total_lines"] >= 1
    assert page["content"].startswith("1: ")
