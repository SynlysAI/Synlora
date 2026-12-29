import asyncio
import ipaddress
import socket
import typing
from dataclasses import dataclass
from urllib.parse import urljoin

import httpcore
import httpx
from httpcore._backends.base import SOCKET_OPTION, AsyncNetworkStream

from yuxi.knowledge.utils.url_validator import is_url_parsing_enabled, validate_public_url, validate_url
from yuxi.utils import logger

# 最大允许下载大小 (例如 10MB)
MAX_DOWNLOAD_SIZE = 10 * 1024 * 1024
# 允许的 Content-Type
ALLOWED_CONTENT_TYPES = ["text/html", "application/xhtml+xml"]

# DNS rebinding 防护：解析、校验与连接必须使用同一次解析结果。
# is_global 已排除 loopback/私网/链路本地等地址；云元数据服务所在的
# 特殊网段在此显式补充，不依赖 ipaddress 版本行为。
EXTRA_BLOCKED_ADDRESSES = frozenset(
    ipaddress.ip_address(ip)
    for ip in (
        "169.254.169.254",  # AWS/GCP/Azure metadata
        "100.100.200.200",  # Alibaba Cloud metadata (CGNAT 段)
        "fd00:ec2::254",  # AWS IPv6 metadata
    )
)

ResolvedAddresses = list[ipaddress.IPv4Address | ipaddress.IPv6Address]


@dataclass(frozen=True, slots=True)
class FetchedUrlDocument:
    """一次受限公网读取的最终结果。"""

    content: bytes
    final_url: str
    status_code: int
    content_type: str


async def resolve_hostname_addresses(hostname: str) -> ResolvedAddresses:
    """Resolve a hostname to deduped IP addresses, failing closed on errors."""
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, hostname, None)
    except Exception as e:
        raise ValueError(f"DNS resolution failed for {hostname}: {e}") from e

    addresses: ResolvedAddresses = []
    for info in infos:
        try:
            address = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if address not in addresses:
            addresses.append(address)

    if not addresses:
        raise ValueError(f"DNS resolution returned no usable address for {hostname}")
    return addresses


def is_blocked_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True for any non-public address, including known cloud metadata ranges."""
    return not address.is_global or address in EXTRA_BLOCKED_ADDRESSES


def assert_no_blocked_address(addresses: ResolvedAddresses) -> None:
    blocked = [str(address) for address in addresses if is_blocked_address(address)]
    if blocked:
        raise ValueError(f"Access to private IP addresses is forbidden: {', '.join(blocked)}")


class SSRFGuardBackend(httpcore.AsyncNetworkBackend):
    """Network backend that connects only to pre-validated public IPs.

    Resolution happens once inside connect_tcp; the same resolved IP is used
    for the connection, closing the DNS rebinding window. TLS SNI and
    certificate verification keep using the original hostname because
    httpcore takes the server_hostname from request extensions, not from the
    socket address.
    """

    def __init__(self, default_backend: httpcore.AsyncNetworkBackend | None = None):
        # httpcore 的默认 backend 未在公共 API 暴露，AutoBackend 是
        # AsyncConnectionPool 缺省使用的实现。
        self._default = default_backend or _create_default_backend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: typing.Iterable[SOCKET_OPTION] | None = None,
    ) -> AsyncNetworkStream:
        addresses = await resolve_hostname_addresses(host)
        assert_no_blocked_address(addresses)

        # 所有解析地址都已完成安全校验，按统一超时预算依次尝试，
        # 保留多地址（IPv6/IPv4、多 A 记录）的可用性回退。
        per_attempt_timeout = timeout / len(addresses) if timeout is not None else None
        last_error: OSError | None = None
        for address in addresses:
            try:
                return await self._default.connect_tcp(
                    str(address),
                    port,
                    timeout=per_attempt_timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except OSError as e:
                last_error = e

        assert last_error is not None
        raise last_error


def _create_default_backend() -> httpcore.AsyncNetworkBackend:
    from httpcore._backends.auto import AutoBackend

    return AutoBackend()


class SSRFGuardTransport(httpx.AsyncHTTPTransport):
    """httpx transport whose connection pool uses SSRFGuardBackend.

    httpx 0.28 不向 AsyncConnectionPool 暴露 network_backend 参数，这里在
    连接懒加载开始前替换 pool 的 backend 字段。
    """

    def __init__(self, backend: SSRFGuardBackend | None = None, **kwargs):
        super().__init__(**kwargs)
        self._pool._network_backend = backend or SSRFGuardBackend()


async def fetch_url_document(
    url: str,
    *,
    max_size: int = MAX_DOWNLOAD_SIZE,
    allowed_content_types: tuple[str, ...] = tuple(ALLOWED_CONTENT_TYPES),
    timeout_seconds: float = 30.0,
    max_redirects: int = 5,
    require_whitelist: bool = True,
) -> FetchedUrlDocument:
    """读取受限公网内容；默认沿用知识库 URL 白名单，关闭白名单时只允许公网地址。"""
    if require_whitelist and not is_url_parsing_enabled():
        raise ValueError("URL parsing feature is disabled")

    validator = validate_url if require_whitelist else validate_public_url
    is_valid, error_msg = validator(url)
    if not is_valid:
        raise ValueError(f"Invalid URL: {error_msg}")

    current_url = url
    redirect_count = 0

    # 手动跟随重定向以逐跳校验目标；DNS 只解析并校验一次，连接使用同一结果。
    try:
        # 总预算覆盖重定向与整个响应体下载，不能只依赖单次读操作超时。
        async with asyncio.timeout(timeout_seconds):
            async with httpx.AsyncClient(
                timeout=timeout_seconds,
                follow_redirects=False,
                trust_env=False,
                transport=SSRFGuardTransport(),
            ) as client:
                while True:
                    headers = {
                        "User-Agent": (
                            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/91.0.4472.124 "
                            "Safari/537.36"
                        )
                    }

                    async with client.stream("GET", current_url, headers=headers) as response:
                        if response.status_code in (301, 302, 303, 307, 308):
                            if redirect_count >= max_redirects:
                                raise ValueError("Too many redirects")

                            redirect_count += 1
                            location = response.headers.get("Location")
                            if not location:
                                raise ValueError("Redirect response missing Location header")

                            current_url = urljoin(current_url, location)

                            is_valid, error_msg = validator(current_url)
                            if not is_valid:
                                raise ValueError(f"Redirected to invalid URL: {error_msg}")

                            continue  # Start new request

                        response.raise_for_status()

                        content_type = response.headers.get("Content-Type", "").lower()
                        media_type = content_type.split(";", 1)[0].strip()
                        if not _content_type_allowed(media_type, allowed_content_types):
                            allowed = ", ".join(allowed_content_types)
                            raise ValueError(f"Unsupported Content-Type: {media_type or 'unknown'}. Allowed: {allowed}")

                        content = bytearray()
                        async for chunk in response.aiter_bytes():
                            content.extend(chunk)
                            if len(content) > max_size:
                                raise ValueError(f"Content size exceeds limit of {max_size} bytes")

                        return FetchedUrlDocument(
                            content=bytes(content),
                            final_url=current_url,
                            status_code=response.status_code,
                            content_type=media_type,
                        )

    except (TimeoutError, httpx.TimeoutException) as e:
        logger.warning(f"Public URL fetch timed out: {type(e).__name__}")
        raise ValueError("Fetch timed out") from e
    except httpx.HTTPError as e:
        logger.warning(f"HTTP error fetching public URL: {type(e).__name__}")
        raise ValueError(f"Failed to fetch URL: {e}")
    except Exception as e:
        raise ValueError(f"Error fetching URL: {str(e)}")


async def fetch_url_content(url: str, max_size: int = MAX_DOWNLOAD_SIZE) -> tuple[bytes, str]:
    """沿用既有白名单契约，返回下载内容和最终 URL。"""
    document = await fetch_url_document(url, max_size=max_size)
    return document.content, document.final_url


def _content_type_allowed(media_type: str, allowed_content_types: tuple[str, ...]) -> bool:
    """判断响应媒体类型是否在显式 allowlist 内。"""
    allowed = {item.lower() for item in allowed_content_types}
    return media_type in allowed or (media_type.endswith("+json") and "application/json" in allowed)
