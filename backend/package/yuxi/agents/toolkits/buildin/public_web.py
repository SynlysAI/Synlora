from __future__ import annotations

from yuxi.knowledge.utils.url_fetcher import fetch_url_document
from yuxi.knowledge.utils.url_validator import validate_public_url

MAX_PUBLIC_FETCH_BYTES = 2 * 1024 * 1024
MAX_PUBLIC_FETCH_CHARS = 300_000
FETCH_TIMEOUT_SECONDS = 15.0
MAX_REDIRECTS = 3
ALLOWED_PUBLIC_CONTENT_TYPES = (
    "text/html",
    "application/xhtml+xml",
    "text/plain",
    "text/markdown",
    "text/xml",
    "application/xml",
    "application/json",
)


class PublicWebFetchError(Exception):
    """可返回给模型的稳定公网读取错误。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


async def fetch_public_web_page(url: str) -> dict:
    """读取公开网页并提取有界文本；错误按稳定类别返回。"""
    normalized_url = str(url or "").strip()
    is_valid, validation_error = validate_public_url(normalized_url)
    if not is_valid:
        raise PublicWebFetchError("invalid_url", validation_error)
    try:
        document = await fetch_url_document(
            normalized_url,
            max_size=MAX_PUBLIC_FETCH_BYTES,
            allowed_content_types=ALLOWED_PUBLIC_CONTENT_TYPES,
            timeout_seconds=FETCH_TIMEOUT_SECONDS,
            max_redirects=MAX_REDIRECTS,
            require_whitelist=False,
        )
    except ValueError as exc:
        raise _map_fetch_error(exc) from exc

    if document.content_type in {"text/html", "application/xhtml+xml"}:
        text, title = _extract_html(document.content)
    elif document.content_type == "application/json":
        text = _decode_content(document.content).strip()
        title = ""
    else:
        text = _decode_content(document.content).strip()
        title = ""

    truncated = len(text) > MAX_PUBLIC_FETCH_CHARS
    returned_text = text[:MAX_PUBLIC_FETCH_CHARS]
    return {
        "ok": True,
        "url": document.final_url,
        "status_code": document.status_code,
        "content_type": document.content_type,
        "title": title,
        "text": returned_text,
        "char_count": len(text),
        "truncated": truncated,
    }


def _map_fetch_error(exc: ValueError) -> PublicWebFetchError:
    """把底层网络错误归为稳定类别，不把原始地址或堆栈回给模型。"""
    message = str(exc).lower()
    if "private ip" in message or "forbidden" in message:
        return PublicWebFetchError("blocked_address", "目标地址不是可访问的公网地址")
    if "too many redirects" in message:
        return PublicWebFetchError("too_many_redirects", "重定向次数超过限制")
    if "unsupported content-type" in message:
        return PublicWebFetchError("unsupported_content_type", "响应类型不受支持")
    if "content size exceeds" in message:
        return PublicWebFetchError("response_too_large", "响应内容超过大小限制")
    if "dns resolution" in message:
        return PublicWebFetchError("dns_failed", "域名解析失败")
    if "invalid url" in message or "redirected to invalid url" in message:
        return PublicWebFetchError("invalid_url", "URL 或重定向目标不合法")
    if "timed out" in message or "timeout" in message:
        return PublicWebFetchError("fetch_timeout", "网页读取超时")
    return PublicWebFetchError("fetch_failed", "网页读取失败")


def _decode_content(content: bytes) -> str:
    """优先 UTF-8，失败时检测编码并使用替换字符兜底。"""
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        import chardet

        detected = chardet.detect(content).get("encoding")
        return content.decode(detected or "utf-8", errors="replace")


def _extract_html(content: bytes) -> tuple[str, str]:
    """提取正文和标题；Readability 失败时退回正文节点的纯文本。"""
    from bs4 import BeautifulSoup
    from readability import Document

    html = _decode_content(content)
    try:
        article = Document(html)
        title = str(article.short_title() or "").strip()
        summary = article.summary(html_partial=True)
        soup = BeautifulSoup(summary, "lxml")
    except Exception:  # noqa: BLE001 - 第三方 HTML 解析失败时使用确定性降级
        soup = BeautifulSoup(html, "lxml")
        title_node = soup.find("title")
        title = title_node.get_text(" ", strip=True) if title_node else ""

    for node in soup(["script", "style", "noscript", "svg", "form"]):
        node.decompose()
    lines = [line.strip() for line in soup.get_text("\n").splitlines()]
    text = "\n".join(line for line in lines if line)
    return text, title
