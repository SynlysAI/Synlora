"""工具结果淘汰时的消息装配：与 deepagents `_message_eviction` 保持同一文本格式。

上游没有公开自定义落盘文件名的钩子，仓库约定也不导入其他模块的下划线标识；这里保留
最小必要的装配逻辑，由单测钉住替换消息的格式与身份字段。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from deepagents.backends.utils import format_content_with_line_numbers
from deepagents.middleware.filesystem import TOO_LARGE_TOOL_MSG
from langchain_core.messages import BaseMessage, ToolMessage

if TYPE_CHECKING:
    from langchain_core.messages.content import ContentBlock


LARGE_TOOL_RESULT_MESSAGE = (
    "Tool result too large, the result of this tool call {tool_call_id} was saved at: {file_path}\n\n"
    'Use `read_tool_result(result_ref="{result_ref}")` to read it in bounded pages. Do not use execute,\n'
    "Python, or the original tool to parse this saved result. For JSON, read_tool_result returns records\n"
    "or object entries and exposes child_path when a value needs narrower inspection.\n\n"
    "Here is a preview of the head and tail:\n\n"
    "{content_sample}\n"
)


def extract_text_from_message(message: BaseMessage) -> str:
    """拼接消息中的全部文本块，忽略图片等非文本块。"""
    return "\n".join(block["text"] for block in message.content_blocks if block["type"] == "text")


def create_content_preview(content_str: str, *, head_lines: int = 5, tail_lines: int = 5) -> str:
    """生成首尾各若干行、带行号与省略标记的预览。"""
    lines = content_str.splitlines()
    if len(lines) <= head_lines + tail_lines:
        return format_content_with_line_numbers([line[:1000] for line in lines], start_line=1)
    head_sample = format_content_with_line_numbers([line[:1000] for line in lines[:head_lines]], start_line=1)
    truncation_notice = f"\n... [{len(lines) - head_lines - tail_lines} lines truncated] ...\n"
    tail_start = len(lines) - tail_lines + 1
    tail_sample = format_content_with_line_numbers([line[:1000] for line in lines[-tail_lines:]], start_line=tail_start)
    return head_sample + truncation_notice + tail_sample


def build_evicted_content(message: ToolMessage, replacement_text: str) -> str | list[ContentBlock]:
    """构造淘汰后的消息内容：纯文本直接替换，混合内容保留非文本块。"""
    if isinstance(message.content, str):
        return replacement_text
    media_blocks = [block for block in message.content_blocks if block["type"] != "text"]
    if not media_blocks:
        return replacement_text
    return [cast("ContentBlock", {"type": "text", "text": replacement_text}), *media_blocks]


def build_evicted_tool_message(message: ToolMessage, evicted_content: str | list[ContentBlock]) -> ToolMessage:
    """用淘汰内容构造新 ToolMessage，并保留原消息的身份与元数据字段。"""
    return ToolMessage(
        content=cast("str | list[str | dict]", evicted_content),
        tool_call_id=message.tool_call_id,
        name=message.name,
        id=message.id,
        artifact=message.artifact,
        status=message.status,
        additional_kwargs=dict(message.additional_kwargs),
        response_metadata=dict(message.response_metadata),
    )


__all__ = [
    "LARGE_TOOL_RESULT_MESSAGE",
    "TOO_LARGE_TOOL_MSG",
    "build_evicted_content",
    "build_evicted_tool_message",
    "create_content_preview",
    "extract_text_from_message",
]
