from __future__ import annotations

import httpx
import pytest
from langchain_core.messages import ToolMessage

from yuxi.agents.toolkits.buildin import public_web
from yuxi.agents.toolkits.buildin import tools as buildin_tools
from yuxi.agents.toolkits.buildin.public_web import PublicWebFetchError, fetch_public_web_page
from yuxi.knowledge.utils import url_fetcher
from yuxi.knowledge.utils.url_fetcher import FetchedUrlDocument

pytestmark = pytest.mark.asyncio


async def test_fetch_public_web_page_extracts_html_and_bounds_output(monkeypatch):
    async def fake_fetch(_url, **kwargs):
        assert kwargs["require_whitelist"] is False
        return FetchedUrlDocument(
            content=(
                b"<html><head><title>Research Note</title></head><body>"
                b"<script>bad()</script><article><h1>Evidence</h1><p>Useful text.</p></article>"
                b"</body></html>"
            ),
            final_url="https://example.com/note",
            status_code=200,
            content_type="text/html",
        )

    monkeypatch.setattr(public_web, "fetch_url_document", fake_fetch)
    result = await fetch_public_web_page("https://example.com/note")

    assert result["ok"] is True
    assert result["title"] == "Research Note"
    assert "Useful text." in result["text"]
    assert "bad()" not in result["text"]
    assert result["truncated"] is False


async def test_fetch_public_web_page_rejects_credentials_without_network(monkeypatch):
    async def forbidden_fetch(*_args, **_kwargs):
        raise AssertionError("must not fetch")

    monkeypatch.setattr(public_web, "fetch_url_document", forbidden_fetch)
    with pytest.raises(PublicWebFetchError) as excinfo:
        await fetch_public_web_page("https://user:secret@example.com/private")

    assert excinfo.value.code == "invalid_url"


async def test_registered_web_fetch_returns_bound_error_tool_message(monkeypatch):
    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "doubao")
    monkeypatch.setenv("DOUBAO_SEARCH_API_KEY", "test-key")
    buildin_tools._register_web_search_tool()
    web_fetch_tool = next(tool for tool in buildin_tools._all_tool_instances if tool.name == "web_fetch")

    result = await web_fetch_tool.ainvoke(
        {
            "name": "web_fetch",
            "args": {"url": "https://user:pass@example.com/private"},
            "id": "call-invalid-url",
            "type": "tool_call",
        }
    )

    assert isinstance(result, ToolMessage)
    assert result.status == "error"
    assert result.tool_call_id == "call-invalid-url"
    assert "web_fetch 执行失败：invalid_url" in result.content


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (ValueError("Error fetching URL: Access to private IP addresses is forbidden"), "blocked_address"),
        (ValueError("Error fetching URL: Too many redirects"), "too_many_redirects"),
        (ValueError("Error fetching URL: Unsupported Content-Type: application/pdf"), "unsupported_content_type"),
        (ValueError("Error fetching URL: Content size exceeds limit"), "response_too_large"),
        (ValueError("Error fetching URL: timed out"), "fetch_timeout"),
    ],
)
async def test_fetch_public_web_page_maps_stable_errors(monkeypatch, error, code):
    async def fake_fetch(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(public_web, "fetch_url_document", fake_fetch)
    with pytest.raises(PublicWebFetchError) as excinfo:
        await fetch_public_web_page("https://example.com/page")

    assert excinfo.value.code == code


async def test_fetch_url_document_enforces_content_type_and_redirect_validation(monkeypatch):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(302, headers={"Location": "https://user:pass@example.com/final"})
        return httpx.Response(200, headers={"Content-Type": "application/pdf"}, content=b"%PDF")

    monkeypatch.setattr(url_fetcher, "SSRFGuardTransport", lambda: httpx.MockTransport(handler))

    with pytest.raises(ValueError, match="Redirected to invalid URL"):
        await url_fetcher.fetch_url_document(
            "https://example.com/start",
            require_whitelist=False,
            allowed_content_types=("text/html",),
        )
    assert len(requests) == 1


async def test_fetch_url_document_rejects_unsupported_media_type(monkeypatch):
    monkeypatch.setattr(
        url_fetcher,
        "SSRFGuardTransport",
        lambda: httpx.MockTransport(
            lambda _request: httpx.Response(
                200,
                headers={"Content-Type": "application/pdf"},
                content=b"%PDF",
            )
        ),
    )

    with pytest.raises(ValueError, match="Unsupported Content-Type"):
        await url_fetcher.fetch_url_document(
            "https://example.com/file.pdf",
            require_whitelist=False,
            allowed_content_types=("text/html",),
        )
